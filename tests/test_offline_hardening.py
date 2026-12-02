"""Targeted offline tests. Native modules and MCP registration are not certified here."""

from __future__ import annotations

import ast
import sys
import time
import types
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import pytest

from marvd_mcp.atomic import atomic_write_json, read_json
from marvd_mcp.callbacks import CallbackSubmissionStore, submit_callback
from marvd_mcp.ipc import DispatcherClient
from marvd_mcp.jobs import JobStore
from marvd_mcp.lock import InterProcessLock
from marvd_mcp.models import DispatchOperation, Risk
from marvd_mcp.planning import compile_edit_plan
from marvd_mcp.security import ConfirmationStore, load_or_create_secret, sign_mapping

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    monkeypatch.setenv("MARVD_MCP_STATE", str(tmp_path / "md-state"))
    tree = ast.parse((ROOT / "plugin/marvd_mcp_dispatcher.py").read_text(encoding="utf-8"))
    # Preserve all production functions; omit only the plugin-menu entrypoint call.
    assert isinstance(tree.body[-1], ast.Expr) and isinstance(tree.body[-1].value, ast.Call)
    assert tree.body[-1].value.func.id == "main"
    tree.body.pop()
    namespace = {
        "__name__": "offline_dispatcher",
        "__file__": str(ROOT / "plugin/marvd_mcp_dispatcher.py"),
    }
    exec(compile(tree, "dispatcher-under-test", "exec"), namespace)
    return namespace


def native(monkeypatch, name, **functions):
    module = types.ModuleType(name)
    module.__dict__.update(functions)
    monkeypatch.setitem(sys.modules, name, module)
    return module


def test_dispatcher_skips_expired_and_unreadable_requests(plugin):
    request_dir = plugin["REQUESTS_DIR"]
    request_dir.mkdir(parents=True)
    stale, corrupt, live = (str(uuid.uuid4()) for _ in range(3))
    deadline = datetime.now(UTC)
    atomic_write_json(
        request_dir / f"{stale}.json",
        {
            "request_id": stale,
            "deadline_at": (deadline - timedelta(minutes=1)).isoformat(),
        },
    )
    (request_dir / f"{corrupt}.json").write_text("{", encoding="utf-8")
    atomic_write_json(
        request_dir / f"{live}.json",
        {
            "request_id": live,
            "deadline_at": (deadline + timedelta(minutes=1)).isoformat(),
        },
    )
    for order, request_id in enumerate((stale, corrupt, live), 1):
        stamp = order * 1_000_000_000
        plugin["os"].utime(request_dir / f"{request_id}.json", ns=(stamp, stamp))
    claimed, request = plugin["_claim_request"]()
    assert request["request_id"] == live
    assert claimed.parent == plugin["PROCESSING_DIR"]
    assert {p.name for p in plugin["FAILED_DIR"].iterdir()} == {f"{stale}.json", f"{corrupt}.json"}


def test_option_field_validation_does_not_invoke_native_getter(plugin, monkeypatch):
    class NativeOption:
        @property
        def method(self):
            raise TypeError("Native enum getter has no Python binding")

        @method.setter
        def method(self, value):
            self.assigned = value

    native(monkeypatch, "ApiTypes", NativeOption=NativeOption)
    result = plugin["_decode"]({"$type": "NativeOption", "fields": {"method": 7}})
    assert result.assigned == 7


def test_pattern_getters_use_documented_modules(plugin, monkeypatch):
    native(
        monkeypatch, "pattern_api", GetPatternCount=lambda: 1, GetPatternPieceName=lambda i: "앞판"
    )
    native(monkeypatch, "fabric_api", GetFabricIndexForPattern=lambda i: 0)
    assert plugin["_workflow"]("list_patterns", {}) == [
        {"index": 0, "name": "앞판", "fabric_index": 0, "field_errors": {}}
    ]


def test_missing_pattern_field_is_explicit(plugin, monkeypatch):
    native(monkeypatch, "pattern_api", GetPatternCount=lambda: 1)
    native(monkeypatch, "fabric_api")
    row = plugin["_workflow"]("list_patterns", {})[0]
    assert row["name"] is None and row["field_errors"]["name"]
    assert row["fabric_index"] is None and row["field_errors"]["fabric_index"]


@pytest.mark.parametrize("returned", ["", None, False, 0, [], "relative.zprj"])
def test_invalid_export_return_rejected(plugin, returned):
    with pytest.raises(RuntimeError):
        plugin["_validate_saved_project"](returned)


def test_missing_zero_and_mismatched_exports_rejected(plugin, tmp_path):
    target = tmp_path / "x.zprj"
    with pytest.raises(RuntimeError):
        plugin["_validate_saved_project"](str(target))
    target.touch()
    with pytest.raises(RuntimeError):
        plugin["_validate_saved_project"](str(target))
    target.write_bytes(b"offline test bytes, not a real ZPRJ")
    with pytest.raises(RuntimeError):
        plugin["_validate_saved_project"](str(target), str(tmp_path / "other.zprj"))
    assert plugin["_validate_saved_project"](str(target), str(target)) == str(target)


def test_checkpoint_requires_new_file(plugin, tmp_path, monkeypatch):
    calls = []
    native(monkeypatch, "export_api", ExportZPrjW=lambda *args: calls.append(args))
    target = tmp_path / "already.zprj"
    target.write_bytes(b"old")
    with pytest.raises(ValueError, match="stale"):
        plugin["_workflow"]("checkpoint", {"path": str(target)})
    assert not calls


def test_export_typeerror_does_not_retry(plugin, tmp_path, monkeypatch):
    calls = []

    def export(*args):
        calls.append(args)
        raise TypeError("could be inside native code")

    native(monkeypatch, "export_api", ExportZPrjW=export, ExportZPrj=export)
    with pytest.raises(TypeError):
        plugin["_save_project"](str(tmp_path / "test.zprj"))
    assert len(calls) == 1


def test_checkpoint_success_is_presence_only(plugin, tmp_path, monkeypatch):
    def export(path, thumbnail):
        Path(path).write_bytes(b"not a native ZPRJ; presence fixture")
        return path

    native(monkeypatch, "export_api", ExportZPrjW=export)
    result = plugin["_workflow"]("checkpoint", {"path": str(tmp_path / "fresh.zprj")})
    assert result["validation"] == "artifact_presence" and not result["reopen_verified"]


def test_raw_export_also_validates_return(plugin, monkeypatch):
    native(monkeypatch, "export_api", ExportZPrjW=lambda *args: "")
    with pytest.raises(RuntimeError):
        plugin["_invoke_api"]({"module": "export_api", "function": "ExportZPrjW", "args": []})


@pytest.mark.parametrize("returned", [False, 0, 1, None])
def test_assignment_failure_not_reported_success(plugin, monkeypatch, returned):
    native(monkeypatch, "fabric_api", AssignFabricToPattern=lambda *args: returned)
    with pytest.raises(RuntimeError):
        plugin["_invoke_api"](
            {"module": "fabric_api", "function": "AssignFabricToPattern", "args": [0, 0, 1]}
        )


def test_false_getter_is_valid(plugin, monkeypatch):
    native(monkeypatch, "pattern_api", IsExample=lambda: False)
    assert plugin["_invoke_api"]({"module": "pattern_api", "function": "IsExample"}) is False


def test_untrusted_request_id_cannot_select_output_path(plugin):
    root = plugin["STATE_ROOT"]
    root.mkdir()
    plugin["SECRET_PATH"].write_bytes(b"k" * 32)
    plugin["REQUESTS_DIR"].mkdir()
    request_id = str(uuid.uuid4())
    request = {
        "request_id": "../outside",
        "protocol_version": 2,
        "deadline_at": (datetime.now(UTC) + timedelta(seconds=10)).isoformat(),
        "risk": "read_only",
        "operation": {"kind": "workflow", "workflow": "ping"},
    }
    request["signature"] = plugin["_sign"](request, b"k" * 32)
    atomic_write_json(plugin["REQUESTS_DIR"] / f"{request_id}.json", request)
    plugin["main"]()
    result = read_json(plugin["RESPONSES_DIR"] / f"{request_id}.json")
    assert result["status"] == "error" and not result["changed"]
    assert not (root / "outside.json").exists()


def test_malformed_request_quarantined(plugin):
    plugin["REQUESTS_DIR"].mkdir(parents=True)
    path = plugin["REQUESTS_DIR"] / f"{uuid.uuid4()}.json"
    path.write_text("broken JSON")
    assert plugin["_claim_request"]() is None
    assert (plugin["FAILED_DIR"] / path.name).exists()


class GuardedEngine:
    def __init__(self, root):
        self.confirmations = ConfirmationStore(root / "confirmations.json", secret=b"g" * 32)
        self.jobs = JobStore(root / "jobs")
        self.native_calls = 0
        self.arguments_seen = []
        self.raise_after_guard = False

    def workflow(self, workflow, arguments, **options):
        self.arguments_seen.append(arguments)
        cap = f"workflow.{workflow}"
        # Real guard store, signed token, and argument binding; native execution is simulated.
        operation = DispatchOperation(
            kind="workflow", capability_id=cap, workflow=workflow, kwargs=arguments
        )
        guarded_args = operation.model_dump(mode="json", exclude={"capability_id"})
        token = options.get("confirmation_token")
        if not token or not self.confirmations.consume(token, cap, guarded_args):
            confirmation = self.confirmations.issue(cap, guarded_args, "offline test approval")
            return {"status": "input_required", "confirmation_token": confirmation.token}
        self.native_calls += 1
        if self.raise_after_guard:
            raise RuntimeError("after possible submission")
        return {"status": "ok", "result": {"accepted": True}}


class NoRunExecutor:
    def __init__(self):
        self.calls = []

    def submit(self, *args):
        self.calls.append(args)


@pytest.fixture
def callback_case(tmp_path):
    return (
        GuardedEngine(tmp_path),
        CallbackSubmissionStore(tmp_path / "actions.sqlite3"),
        NoRunExecutor(),
    )


def submit(case, **changes):
    engine, store, executor = case
    params = dict(
        engine=engine,
        store=store,
        workflow="rest_callback_request",
        arguments={"request": {"url": "https://example.invalid/test"}},
        pid=123,
        timeout=5.0,
        confirmation_token=None,
        prepared_action_id=None,
        executor=executor,
        monitor=lambda *a: None,
        external_risk=Risk.EXTERNAL,
    )
    params.update(changes)
    return submit_callback(**params)


def test_approval_retry_reuses_identity_and_native_submission(callback_case):
    first = submit(callback_case)
    second = submit(callback_case, confirmation_token=first["confirmation_token"])
    third = submit(callback_case, confirmation_token=first["confirmation_token"])
    engine, _, executor = callback_case
    assert first["status"] == "input_required" and second["status"] == "working"
    assert third["reused_submission"] and engine.native_calls == 1
    assert engine.arguments_seen[0] == engine.arguments_seen[1]
    assert len(executor.calls) == 1


def test_prepared_arguments_cannot_change(callback_case):
    first = submit(callback_case)
    result = submit(
        callback_case,
        prepared_action_id=first["prepared_action_id"],
        confirmation_token=first["confirmation_token"],
        pid=124,
    )
    assert result["status"] == "precondition_failed"
    assert callback_case[0].native_calls == 0


def test_failed_native_submission_is_not_replayed(callback_case):
    first = submit(callback_case)
    callback_case[0].raise_after_guard = True
    failed = submit(callback_case, confirmation_token=first["confirmation_token"])
    replay = submit(callback_case, prepared_action_id=first["prepared_action_id"])
    assert failed["status"] == replay["status"] == "unknown_outcome"
    assert callback_case[0].native_calls == 1


def test_callback_claim_is_atomic_and_durable(tmp_path):
    path = tmp_path / "claims.sqlite3"
    store = CallbackSubmissionStore(path)
    action = store.prepare({"example": True})
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(lambda _: CallbackSubmissionStore(path).claim(action["id"]), range(8))
        )
    assert sum(results) == 1
    assert CallbackSubmissionStore(path).replay_result(action["id"])["status"] == "unknown_outcome"


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf"), True, "1"])
def test_bad_callback_timeout_rejected_before_guard(callback_case, timeout):
    result = submit(callback_case, arguments={"callback_timeout": timeout})
    assert result["status"] == "precondition_failed"
    assert not callback_case[0].arguments_seen


def test_monitor_failure_preserved_on_replay(callback_case):
    first = submit(callback_case)

    class BrokenExecutor:
        def submit(self, *args):
            raise RuntimeError("executor shut down")

    failed = submit(
        callback_case, confirmation_token=first["confirmation_token"], executor=BrokenExecutor()
    )
    replay = submit(callback_case, prepared_action_id=first["prepared_action_id"])
    assert failed["status"] == replay["status"] == "unknown_outcome"
    assert callback_case[0].native_calls == 1


def test_jobs_preserve_unknown_and_stale_writes(tmp_path):
    store = JobStore(tmp_path)
    job = store.create("example")
    assert store.start(job.id) and not store.start(job.id)
    stale = store.get(job.id)
    store.complete(job.id, {"status": "unknown_outcome"})
    store.put(stale)
    assert store.get(job.id).status == "unknown_outcome"


def test_cancel_observation_does_not_claim_remote_cancellation(tmp_path):
    store = JobStore(tmp_path)
    job = store.create("rest")
    job.status = "waiting_external"
    store.put(job)
    assert store.cancel(job.id).status == "cancel_requested"
    complete = store.complete(job.id, {"status": "ok"})
    assert complete.status == "completed" and complete.cancel_requested


def test_cancel_before_start_prevents_execution(tmp_path):
    store = JobStore(tmp_path)
    job = store.create("example")
    assert store.cancel(job.id).status == "cancelled"
    assert not store.start(job.id)


def test_lock_timeout_closes_handle(tmp_path):
    inner = InterProcessLock(timeout=0.01, directory=tmp_path)
    with InterProcessLock(directory=tmp_path):
        with pytest.raises(TimeoutError):
            inner.__enter__()
        assert inner._handle is None


def test_concurrent_secret_initialization_is_single_key(tmp_path):
    path = tmp_path / "secret.bin"
    with ThreadPoolExecutor(max_workers=4) as pool:
        keys = list(pool.map(lambda _: load_or_create_secret(path), range(8)))
    assert len(set(keys)) == 1 and keys[0] == path.read_bytes()


def ipc_case(tmp_path, responder):
    secret = b"i" * 32
    requests, responses = tmp_path / "requests", tmp_path / "responses"
    calls = []

    def trigger(request_id):
        calls.append(request_id)
        request = read_json(requests / f"{request_id}.json")
        response = {
            "status": "ok",
            "request_id": request_id,
            "capability_id": request["operation"]["capability_id"],
            "route": "workflow",
            "changed": False,
            "result": {"pong": True},
        }
        responder(response)
        response["signature"] = sign_mapping(response, secret)
        atomic_write_json(responses / f"{request_id}.json", response)

    return DispatcherClient(
        trigger, secret=secret, requests_dir=requests, responses_dir=responses
    ), calls


def ping():
    return DispatchOperation(kind="workflow", capability_id="workflow.ping", workflow="ping")


def test_valid_signed_response_accepted(tmp_path):
    client, calls = ipc_case(tmp_path, lambda r: None)
    # The budget must cover the delivery thread plus the witness poll on a loaded machine; the
    # property under test is that a valid signed response is accepted, not the 500ms latency.
    result = client.submit(ping(), Risk.READ_ONLY, timeout=2.0)
    assert result["status"] == "ok" and len(calls) == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("request_id", "other"),
        ("capability_id", "other"),
        ("route", "python_api"),
        ("protocol_version", 99),
    ],
)
def test_signed_wrong_response_is_rejected(tmp_path, field, value):
    # Rejected responses stay in place so md_request_status can still observe them (bad86c3).
    client, calls = ipc_case(tmp_path, lambda r: r.update({field: value}))
    result = client.submit(ping(), Risk.MUTATING, timeout=2.0)
    assert result["status"] == "unknown_outcome" and len(calls) == 1
    assert result["effect_state"] == "unknown" and "Response rejected" in result["error"]


def test_trigger_exception_not_treated_as_definitely_unsent(tmp_path):
    calls = []

    def trigger(request_id):
        calls.append(request_id)
        raise RuntimeError("could have clicked")

    client = DispatcherClient(
        trigger, secret=b"i" * 32, requests_dir=tmp_path / "req", responses_dir=tmp_path / "res"
    )
    result = client.submit(ping(), Risk.MUTATING, timeout=0.1)
    assert result["status"] == "unknown_outcome" and len(calls) == 1
    assert list((tmp_path / "req").glob("*.json"))


def snapshot():
    return {
        "document_id": "fixture-document",
        "patterns": [{"ref": "front", "index": 0, "name": "Front", "fabric_index": 0}],
        "fabrics": [{"ref": "cotton", "index": 0, "name": "Cotton"}],
    }


def test_plan_is_deterministic_not_approved_or_executed():
    edits = [
        {"kind": "rename", "pattern_ref": "front", "name": "앞판"},
        {
            "kind": "assign_fabric",
            "pattern_ref": "front",
            "fabric_ref": "cotton",
            "scope": "current_colorway",
        },
    ]
    first = compile_edit_plan(snapshot(), edits, output_path=r"D:\Output\new.zprj")
    second = compile_edit_plan(snapshot(), edits, output_path=r"D:\Output\new.zprj")
    assert first == second and not first["executable"]
    assert first["steps"][1]["call"]["args"] == [0, 0, 1]
    assert "runtime_unprobed" in first["blockers"]


@pytest.mark.parametrize(
    "path",
    [
        r"D:relative.zprj",
        "relative.zprj",
        r"D:\..\other.zprj",
        r"D:\CON.zprj",
        r"D:\file:stream.zprj",
        r"\\server\share\x.zprj",
        r"D:\file.obj",
    ],
)
def test_offline_windows_paths_reject_unsafe_syntax(path):
    with pytest.raises(ValueError):
        compile_edit_plan(snapshot(), [], output_path=path)


def test_boolean_index_rejected():
    scene = snapshot()
    scene["patterns"][0]["index"] = False
    with pytest.raises(ValueError):
        compile_edit_plan(scene, [])


def test_missing_target_and_duplicate_edits_rejected():
    with pytest.raises(ValueError):
        compile_edit_plan(snapshot(), [{"kind": "rename", "pattern_ref": "missing", "name": "x"}])
    edit = {"kind": "rename", "pattern_ref": "front", "name": "x"}
    with pytest.raises(ValueError):
        compile_edit_plan(snapshot(), [edit, edit])


def server_function(name, namespace):
    tree = ast.parse((ROOT / "src/marvd_mcp/server.py").read_text(encoding="utf-8"))
    # The server defines its tools inside a factory, so search the whole tree instead of only
    # the module body; executing the bare function node keeps this a wiring test.
    node = next(x for x in ast.walk(tree) if isinstance(x, ast.FunctionDef) and x.name == name)
    node.decorator_list = []
    ns = {"Any": Any, "Literal": Literal, **namespace}
    exec(
        compile(ast.Module(body=[node], type_ignores=[]), "server-function-under-test", "exec"), ns
    )
    return ns[name]


def test_mcp_workflow_function_wires_prepared_action(tmp_path):
    calls = []
    function = server_function(
        "md_workflow_execute",
        {
            "STATE_ROOT": tmp_path,
            "CallbackSubmissionStore": lambda p: "store",
            "submit_callback": lambda **kw: calls.append(kw) or {"status": "working"},
            "engine": object(),
            "callback_executor": object(),
            "_monitor_callback": object(),
            "Risk": Risk,
            # The function now branches on the v3 context; a bridge-less stub selects the legacy
            # submit_callback path this test asserts.
            "context": types.SimpleNamespace(bridge=None),
        },
    )
    result = function("rest_callback_request", as_job=True, prepared_action_id="id", pid=1)
    assert result["status"] == "working" and calls[0]["prepared_action_id"] == "id"


def test_mcp_plan_function_wires_compiler():
    function = server_function("md_edit_plan", {"compile_edit_plan": compile_edit_plan})
    assert not function(snapshot(), [])["executable"]


def test_callback_monitor_prefers_actual_receipt_over_cancel(tmp_path):
    engine = types.SimpleNamespace(jobs=JobStore(tmp_path / "jobs"))
    job = engine.jobs.create("rest")
    job.status = "waiting_external"
    engine.jobs.put(job)
    engine.jobs.cancel(job.id)
    callback_id, secret = str(uuid.uuid4()), b"z" * 32
    response = {"status": "ok", "callback_id": callback_id, "response": "fixture"}
    response["signature"] = sign_mapping(response, secret)
    atomic_write_json(tmp_path / f"{callback_id}.json", response)
    from marvd_mcp.security import verify_mapping

    function = server_function(
        "_monitor_callback",
        {
            "CALLBACKS_DIR": tmp_path,
            "STATE_ROOT": tmp_path,
            "load_or_create_secret": lambda path=None: secret,
            "time": time,
            "engine": engine,
            "read_json": read_json,
            "verify_mapping": verify_mapping,
        },
    )
    function(job.id, callback_id, 0.1)
    assert engine.jobs.get(job.id).status == "completed"
