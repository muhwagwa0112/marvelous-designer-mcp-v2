"""Offline tests: bounded native DTO serialization, JSON status rule, V2 bindings, dispatcher."""

from __future__ import annotations

import ast
import json
import sys
import types
from pathlib import Path

import pytest

from marvd_mcp.advanced_primitive_profiles import FAMILIES, advanced_primitive_bindings
from marvd_mcp.contracts.return_rules import evaluate_api_return
from marvd_mcp.manifest import CapabilityRegistry
from marvd_mcp.shared import native_dto

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ native_dto


def install_api_types(monkeypatch):
    class CloApiRgb:
        R = property(lambda self: 10)
        G = property(lambda self: 20)

        @property
        def B(self):
            raise RuntimeError("native getter failed")

        def __repr__(self):  # must never be invoked by serialization
            raise AssertionError("custom repr called")

    class CloApiGraphicPosition:
        x = property(lambda self: 1.5)
        y = property(lambda self: CloApiRgb())

    module = types.ModuleType("ApiTypes")
    module.CloApiRgb = CloApiRgb
    module.CloApiGraphicPosition = CloApiGraphicPosition
    monkeypatch.setitem(sys.modules, "ApiTypes", module)
    return module


def test_serialize_expands_only_exact_installed_dto(monkeypatch):
    api = install_api_types(monkeypatch)
    result = native_dto.serialize(api.CloApiGraphicPosition())
    assert result == {
        "$type": "CloApiGraphicPosition",
        "fields": {
            "x": 1.5,
            "y": {
                "$type": "CloApiRgb",
                "fields": {"R": 10, "G": 20},
                "$field_errors": {"B": "RuntimeError"},
            },
        },
    }

    class CloApiRgb:  # same spelling, different class: stays opaque
        R = property(lambda self: pytest.fail("getter read"))

    opaque = native_dto.serialize(CloApiRgb())
    assert opaque["$type"] == "CloApiRgb" and "fields" not in opaque


def test_public_data_fields_does_not_construct(monkeypatch):
    api = install_api_types(monkeypatch)
    api.CloApiRgb.__init__ = lambda self: pytest.fail("constructed")
    assert native_dto.public_data_fields(api.CloApiRgb) == ("B", "G", "R")


def test_serialize_scalars_bytes_and_containers():
    value = {"a": [1, 2.5, None, True, "x"], "b": (b"\x01\xff",), 3: {"n": {1, 2}}}
    result = native_dto.serialize(value)
    assert result["a"] == [1, 2.5, None, True, "x"]
    assert result["b"] == [{"$type": "bytes", "hex": "01ff"}]
    assert sorted(result["3"]["n"]) == [1, 2]
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize(
    "value,reason",
    [
        (float("nan"), "<non-finite float>"),
        (float("inf"), "<non-finite float>"),
        (1 << 3000, "<serialization integer limit>"),
        ("\ud800", "<invalid UTF-8 scalar>"),
    ],
)
def test_serialize_rejects_unwritable_scalars(value, reason):
    assert native_dto.serialize(value)["$repr"] == reason


def test_serialize_depth_cycle_and_item_bounds(monkeypatch):
    nested = current = []
    for _ in range(20):
        current.append([])
        current = current[0]
    text = json.dumps(native_dto.serialize(nested))
    assert "<serialization depth limit>" in text

    cyclic = []
    cyclic.append(cyclic)
    assert native_dto.serialize(cyclic) == [{"$type": "list", "$repr": "<serialization cycle>"}]

    monkeypatch.setattr(native_dto, "MAX_ITEMS", 10)
    assert native_dto.serialize(list(range(50)))["$repr"] == "<serialization item limit>"
    assert native_dto.serialize({str(i): i for i in range(20)})["$repr"] == (
        "<serialization item limit>"
    )
    monkeypatch.setattr(native_dto, "MAX_SCALAR_BYTES", 8)
    assert native_dto.serialize(["abcd", "efghij"])[1]["$repr"] == ("<serialization scalar limit>")
    assert native_dto.serialize(b"\x00" * 8)["$repr"] == "<serialization bytes limit>"


def test_serialize_unknown_objects_use_object_repr_only():
    class Hostile:
        def __repr__(self):
            raise AssertionError("custom repr called")

    result = native_dto.serialize(Hostile())
    assert result["$type"] == "Hostile" and result["$repr"].startswith("<")
    key_result = native_dto.serialize({Hostile(): 1})
    assert key_result["$repr"].startswith("<dictionary key rejected")


# ----------------------------------------------------------- JSONStatusSuccess


@pytest.mark.parametrize(
    "value,outcome",
    [
        ('{"status": "Success"}', "success"),
        ('{"status": "success", "message": "ok"}', "success"),
        ('{"status": "Failed"}', "failed"),
        ('{"status": "error"}', "failed"),
        ('{"status": "pending"}', "unknown"),
        ("Success", "unknown"),
        (True, "unknown"),
        (None, "unknown"),
    ],
)
def test_json_status_return_rule(value, outcome):
    assert evaluate_api_return(value, "JSONStatusSuccess").api_outcome == outcome


# --------------------------------------------------------- V2 placement binding


def synthetic_manifests(include_v2=True):
    official = json.loads(
        (ROOT / "src/marvd_mcp/data/official_api_manifest.json").read_text(encoding="utf-8")
    )
    runtime = {
        "md_build": "synthetic-test",
        "python_abi": "cpython-311",
        "plugin_hash": "a" * 64,
        "option_types": [],
        "modules": {},
    }
    for name, (arg_types, returns, _) in FAMILIES["graphic"].items():
        module, function = name.split(".")
        if function == "AddGraphicStyleToPatternV2" and not include_v2:
            continue
        params = ", ".join(f"arg{i}: {t}" for i, t in enumerate(arg_types))
        runtime["modules"].setdefault(module, {"functions": []})["functions"].append(
            {"name": function, "signatures": [f"{function}({params}) -> {returns}"]}
        )
    return official, runtime


def test_v2_placement_binding_uses_json_status_and_raw_face_range():
    bindings = advanced_primitive_bindings(*synthetic_manifests(), family="graphic")
    v2 = bindings["api.utility_api.AddGraphicStyleToPatternV2"]
    assert v2["return_rule"] == "JSONStatusSuccess"
    assert v2["postcondition_adapter"] == "graphic_item_added"
    assert {"argument": "arg6", "minimum": 0, "maximum": 2} in v2["validators"]
    legacy = bindings["api.utility_api.AddGraphicStyleToPattern"]
    assert legacy["return_rule"] == "BooleanSuccess"
    catalog = bindings["api.utility_api.GetGraphicStyleListWithIndex"]
    assert catalog["return_rule"] == "GetterValue"


def test_v2_placement_binding_is_optional_at_runtime():
    bindings = advanced_primitive_bindings(*synthetic_manifests(False), family="graphic")
    assert "api.utility_api.AddGraphicStyleToPatternV2" not in bindings
    assert "api.utility_api.AddGraphicStyleToPattern" in bindings


# -------------------------------------------------------------------- manifest


def test_registry_exposes_authoring_workflows_and_observed_notes(tmp_path):
    runtime = {
        "modules": {
            "import_api": {"functions": [{"name": "ImportTrim", "signatures": []}]},
            "utility_api": {
                "functions": [
                    {"name": "BrandNewFunction", "signatures": ["BrandNewFunction() -> int"]},
                    {"name": "_private", "signatures": []},
                ]
            },
            "ghost_api": {"available": False, "functions": [{"name": "Ghost"}]},
        }
    }
    runtime_path = tmp_path / "runtime.json"
    runtime_path.write_text(json.dumps(runtime), encoding="utf-8")
    registry = CapabilityRegistry(
        runtime_path=runtime_path,
        ui_path=tmp_path / "ui.json",
        runtime_ui_path=tmp_path / "runtime-ui.json",
        dependency_provider=lambda: {},
        verification_root=tmp_path,
    )
    ids = {cap.id for cap in registry.all()}
    for workflow in (
        "list_graphic_styles",
        "place_graphic",
        "import_obj_trim",
        "arrangement_context",
        "arrange_pattern",
    ):
        assert "workflow." + workflow in ids
    assert (
        "OBJ is unsupported by ImportTrim" in registry.get("api.import_api.ImportTrim").description
    )
    discovered = registry.get("api.utility_api.BrandNewFunction")
    assert discovered.support.value == "conditional"
    assert "api.utility_api._private" not in ids and "api.ghost_api.Ghost" not in ids
    assert any(cap.id == discovered.id for cap in registry.search("brandnewfunction() -> int"))


# ------------------------------------------------------------------ dispatcher


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    monkeypatch.setenv("MARVD_MCP_STATE", str(tmp_path / "md-state"))
    path = ROOT / "plugin/marvd_mcp_dispatcher.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    assert tree.body[-1].value.func.id == "main"
    tree.body.pop()
    namespace = {"__name__": "offline_authoring_dispatcher", "__file__": str(path)}
    exec(compile(tree, "dispatcher-under-test", "exec"), namespace)
    return namespace


def native(monkeypatch, name, **functions):
    module = types.ModuleType(name)
    module.__dict__.update(functions)
    monkeypatch.setitem(sys.modules, name, module)
    return module


@pytest.mark.parametrize(
    "operation",
    [
        {"args": ["C:/assets/boots.OBJ", False]},
        {"kwargs": {"arg0": "C:/assets/boots.obj", "arg1": False}},
    ],
)
def test_dispatcher_rejects_import_trim_on_obj_before_native(plugin, monkeypatch, operation):
    calls = []
    native(monkeypatch, "import_api", ImportTrim=lambda *a, **k: calls.append(a))
    entered = []
    with pytest.raises(plugin["NativeInputError"], match="import_obj_trim"):
        plugin["_invoke_api"](
            {"module": "import_api", "function": "ImportTrim", **operation},
            before_native=lambda: entered.append(True),
        )
    assert not calls and not entered


def test_dispatcher_allows_import_trim_on_other_formats(plugin, monkeypatch):
    calls = []
    native(monkeypatch, "import_api", ImportTrim=lambda *a: calls.append(a))
    plugin["_invoke_api"](
        {"module": "import_api", "function": "ImportTrim", "args": ["C:/t/a.trm", False]}
    )
    assert calls == [("C:/t/a.trm", False)]


def test_dispatcher_routes_authoring_workflows_to_shared_modules(plugin, monkeypatch):
    native(
        monkeypatch,
        "pattern_api",
        GetArrangementList=lambda: [{"ArrangementName": "Body", "ArrangementIndex": 0}],
    )
    native(monkeypatch, "export_api", GetAvatarCount=lambda: 0, GetAvatarNameList=lambda: [])
    native(
        monkeypatch,
        "utility_api",
        GetGraphicStyleListWithIndex=lambda: '[{"Index": 2, "Name": "Logo"}]',
    )
    context = plugin["_workflow"]("arrangement_context", {})
    assert context["status"] == "ok" and context["operation"] == "arrangement_context"
    styles = plugin["_workflow"]("list_graphic_styles", {})
    assert styles["result"]["styles"] == [{"index": 2, "name": "Logo"}]
    failed = plugin["_workflow"]("place_graphic", {})
    assert failed["status"] == "precondition_failed"
    assert failed["success_scope"] == "not_confirmed"


def test_dispatcher_serialize_is_bounded(plugin):
    assert plugin["_serialize"]({"v": float("nan")})["v"]["$repr"] == "<non-finite float>"


def test_dispatcher_refuses_read_only_label_on_native_mutation(plugin, monkeypatch, tmp_path):
    from marvd_mcp.shared.authoring_scope import validate_legacy_request

    request = {
        "protocol_version": 2,
        "request_id": "38487d89-f40f-45a3-bb41-c2b3e905391e",
        "session_id": "session",
        "created_at": "2026-11-15T00:00:00Z",
        "deadline_at": "2099-11-15T00:00:00Z",
        "risk": "read_only",
        "operation": {
            "kind": "api",
            "capability_id": "api.pattern_api.SetPatternLayer",
            "module": "pattern_api",
            "function": "SetPatternLayer",
            "args": [0, 1],
        },
    }
    secret = b"native-boundary-test-secret-32bytes"
    plugin["SECRET_PATH"].parent.mkdir(parents=True, exist_ok=True)
    plugin["SECRET_PATH"].write_bytes(secret)
    request["signature"] = plugin["_sign"](request, secret)
    path = tmp_path / (request["request_id"] + ".json")
    path.write_text("{}")
    calls = []
    native(monkeypatch, "pattern_api", SetPatternLayer=lambda *_: calls.append("mutation"))
    plugin["_claim_request"] = lambda **_: (path, request)
    plugin["_targets_process"] = lambda *_, **__: True
    plugin["_scene_fingerprint"] = lambda: "unchanged"
    result = plugin["_execute_one"](allow_legacy=False)
    assert result["status"] == "precondition_failed"
    assert result["native_started"] is False and result["effect_state"] == "none"
    assert result["error"] == "AUTHORING_RISK_UNDERSTATED" and calls == []
    request["operation"]["function"] = "GetPatternLayer"
    assert validate_legacy_request(request) is request
    request["unrecognized_ownership_extension"] = True
    with pytest.raises(ValueError, match="LEGACY_REQUEST_SCHEMA_INVALID"):
        validate_legacy_request(request)


def test_dispatcher_budget_counts_primary_and_envelope_calls_without_double_entry(
    plugin, monkeypatch, tmp_path
):
    from uuid import uuid4

    calls = []
    native(monkeypatch, "pattern_api", GetPatternCount=lambda: calls.append("pattern") or 0)
    native(
        monkeypatch,
        "utility_api",
        GetProjectNameW=lambda: calls.append("name") or "Untitled",
        GetProjectFilePathW=lambda: calls.append("path") or "",
        GetCLOVersion=lambda: "test",
    )
    native(monkeypatch, "fabric_api", GetFabricCount=lambda *_: calls.append("fabric") or 0)
    secret = b"native-budget-boundary-test-secret"
    plugin["SECRET_PATH"].parent.mkdir(parents=True, exist_ok=True)
    plugin["SECRET_PATH"].write_bytes(secret)
    plugin["_targets_process"] = lambda *_, **__: True
    for allowance in (1, 0, None, False):
        request = {
            "protocol_version": 2,
            "request_id": str(uuid4()),
            "session_id": "session",
            "created_at": "2026-11-15T00:00:00Z",
            "deadline_at": "2099-11-15T00:00:00Z",
            "risk": "read_only",
            "operation": {
                "kind": "api",
                "capability_id": "api.pattern_api.GetPatternCount",
                "module": "pattern_api",
                "function": "GetPatternCount",
                "args": [],
                "kwargs": {"_native_call_budget": allowance},
            },
        }
        request["signature"] = plugin["_sign"](request, secret)
        path = tmp_path / (request["request_id"] + ".json")
        path.write_text("{}")
        plugin["_claim_request"] = lambda path=path, request=request, **_: (path, request)
        response = plugin["_execute_one"](allow_legacy=False)
        if type(allowance) is not int:
            assert (
                response["status"] == "precondition_failed" and response["effect_state"] == "none"
            )
            assert response["error"] == "NATIVE_CALL_BUDGET_INVALID"
            assert "native_call_budget" not in response
            continue
        assert response["native_call_budget"]["used"] == allowance
        assert response["native_call_budget"]["remaining"] == 0
        if allowance:
            assert response["status"] == "ok" and response["result"] == 0
        else:
            assert (
                response["status"] == "precondition_failed" and response["native_started"] is False
            )
            assert response["reason_code"] == "NATIVE_CALL_BUDGET_INSUFFICIENT"
        assert "native_call_budget" not in plugin["_dispatch_state"]()
    assert calls == ["pattern"]  # No fingerprint call is allowed after the exact cap.


def test_journaled_budget_admission_counts_all_job_reads_and_never_replays_unknown(
    plugin, monkeypatch, tmp_path
):
    """Actual signed dispatcher + broker journal; simulated APIs, no native MD."""
    import os
    import time
    from copy import deepcopy
    from types import SimpleNamespace

    from marvd_mcp.atomic import read_json
    from marvd_mcp.broker import authoring
    from marvd_mcp.broker.store import JobStore, public_job_status
    from marvd_mcp.broker.worker import JobWorker
    from marvd_mcp.ipc import DispatcherClient
    from marvd_mcp.shared.authoring_refs import require_runtime_refs, validate_plan_refs
    from marvd_mcp.shared.authoring_scope import runtime_key
    from marvd_mcp.shared.codec import digest
    from marvd_mcp.shared.native_call_budget import remaining_ref, with_admission_stages

    root = tmp_path / "broker"
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(root))
    store = JobStore(root)
    runtime_root = plugin["STATE_ROOT"]
    secret = b"journaled-native-budget-only-test-secret"
    plugin["SECRET_PATH"].parent.mkdir(parents=True, exist_ok=True)
    plugin["SECRET_PATH"].write_bytes(secret)
    instance = {"pid": os.getpid(), "process_start_time": 123456, "nonce": "offline"}
    state = plugin["_dispatch_state"]()
    state.update(
        instance=instance, document_id="document", document_epoch=4, input_epoch_filter=True
    )
    plugin["_shared_generation"] = lambda: "offline-generation"
    plugin["_targets_process"] = lambda *_, **__: True
    calls, triggers, hidden = [], [], {}

    def getter(name, value):
        def call(*args):
            calls.append(name)
            return value

        return call

    count = getter("GetPatternCount", 0)
    count.__doc__ = "GetPatternCount() -> int"

    def export(path, options):
        calls.append("ExportOBJW")
        Path(path).write_text("v 0 0 0\n", encoding="utf-8")
        return [path]

    export.__doc__ = "ExportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]"
    native(monkeypatch, "pattern_api", GetPatternCount=count)
    native(
        monkeypatch,
        "utility_api",
        GetProjectNameW=getter("name", "Untitled"),
        GetProjectFilePathW=getter("path", ""),
        GetCLOVersion=getter("version", "offline-build"),
    )
    native(monkeypatch, "fabric_api", GetFabricCount=getter("fabric", 1))
    native(monkeypatch, "export_api", ExportOBJW=export)
    observed = plugin["_authoring_observation"]()  # Pre-submit discovery is outside the job.
    calls.clear()
    monkeypatch.setattr(authoring, "_trusted_root", lambda _: runtime_root)
    monkeypatch.setattr(
        authoring, "observe_authoring", lambda *_: pytest.fail("hidden unjournaled native probe")
    )

    def trigger(request_id):
        triggers.append(request_id)
        path = client.requests_dir / (request_id + ".json")
        request = read_json(path)
        plugin["_claim_request"] = lambda **_: (path, request)
        reply = plugin["_execute_one"](allow_legacy=False)
        assert reply is not None
        if hidden.get("next"):
            hidden["next"] = False
            receipt_path = client.responses_dir / (request_id + ".json")
            hidden.update(path=receipt_path, raw=receipt_path.read_bytes())
            receipt_path.unlink()  # Fault: the acknowledgement is temporarily unavailable.

    client = DispatcherClient(
        trigger,
        secret=secret,
        requests_dir=plugin["REQUESTS_DIR"],
        responses_dir=plugin["RESPONSES_DIR"],
        pid=os.getpid(),
    )
    monkeypatch.setattr(client, "_process_state", lambda *_: "alive")
    monkeypatch.setattr(
        authoring,
        "create_authoring_runtime",
        lambda _: SimpleNamespace(dispatcher_factory=lambda _: client, close=lambda: None),
    )

    def submit(label, limit, *, lose_ack=False):
        destination = str(tmp_path / (label + ".obj"))
        plan = with_admission_stages(
            {
                "stage_ids": ["count", "export"],
                "stage_phases": ["inspect", "export"],
                "capability_key": runtime_key(observed),
                "native_call_budget": {
                    "contract": "actual_native_calls_v1",
                    "limit": limit,
                    "scope": "authoring_job_native_calls",
                    "prepare_discovery_included": False,
                },
                "operations": [
                    {
                        "kind": "api",
                        "workflow": None,
                        "capability_id": "api.pattern_api.GetPatternCount",
                        "module": "pattern_api",
                        "function": "GetPatternCount",
                        "args": [],
                        "kwargs": {"_native_call_budget": limit},
                    },
                    {
                        "kind": "api",
                        "workflow": None,
                        "capability_id": "api.export_api.ExportOBJW",
                        "module": "export_api",
                        "function": "ExportOBJW",
                        "args": [destination, None],
                        "kwargs": {
                            "_native_call_budget": {
                                "$stage_ref": {
                                    "stage_id": "count",
                                    "path": ["native_call_budget", "remaining"],
                                }
                            }
                        },
                    },
                ],
            }
        )
        validate_plan_refs(plan)
        with pytest.raises(ValueError, match="BUDGET_CONTROL_CONTRACT_UNAVAILABLE"):
            require_runtime_refs(plan, {**observed, "native_call_budget_control_contract": None})
        with pytest.raises(ValueError, match="BUDGET_ADMISSION_CONTRACT_UNAVAILABLE"):
            require_runtime_refs(plan, {**observed, "native_call_budget_admission_contract": None})
        invalid = deepcopy(plan)
        invalid["operations"][-1]["args"][0] = remaining_ref("count")
        with pytest.raises(ValueError, match="BUDGET_REF_LOCATION_INVALID"):
            validate_plan_refs(invalid)
        grant = {
            "policy_type": "authoring_v1",
            "policy_id": "local_authoring_v1",
            "grant_id": label,
            "intent_id": label,
            "plan_sha256": digest(plan),
            "risk": "mutating",
            "instance": instance,
            "document_id": "document",
            "document_epoch": 4,
            "owner_generation": 1,
            "allowed_operations": plan["operations"],
            "allowed_output_roots": [str(tmp_path)],
            "expires_at": time.time() + 100,
            "runtime_root": str(runtime_root),
            "mutation": True,
        }
        request = {
            "runtime_root": str(runtime_root),
            "intent_id": label,
            "plan": plan,
            "grant_id": label,
            "approval_receipt": {},
            "timeout": 0.1 if lose_ack else 2,
            "checkpoint": False,
        }
        with store.connect() as db:
            db.execute(
                "INSERT INTO authoring_sessions VALUES(?,?,?,?,?,0)",
                (label, label, "local_authoring_v1", "{}", json.dumps(grant)),
            )
            db.execute(
                "INSERT OR REPLACE INTO authoring_owners VALUES(?,?,?,?,NULL)",
                (digest(instance), label, 1, "idle"),
            )
        job = store.submit_intent("authoring.operation", request, intent_id=label)
        hidden["next"] = lose_ack
        return job, destination

    worker = JobWorker(store)
    job, destination = submit("complete", 52)
    for _ in range(4):
        worker.run_once()
    completed = store.status(job["job_id"])
    assert completed["state"] == "completed", completed
    assert completed["result"]["result"] == [destination]
    assert len(calls) == 52 and calls.count("ExportOBJW") == 1
    assert completed["result"]["native_call_budget"]["used"] == 52
    assert completed["result"]["native_call_budget"]["remaining"] == 0
    assert public_job_status(completed)["result_summary"]["native_call_budget"]["used"] == 52

    calls.clear()
    job, destination = submit("limited", 14)
    worker.run_once()
    worker.run_once()
    limited = store.status(job["job_id"])
    assert limited["state"] == "failed", limited
    assert len(calls) == 14 and "ExportOBJW" not in calls and not Path(destination).exists()
    assert limited["result"]["native_call_budget"]["used"] == 14

    calls.clear()
    job, destination = submit("unknown", 52, lose_ack=True)
    before = len(triggers)
    worker.run_once()
    assert store.status(job["job_id"])["state"] == "unknown"
    assert len(calls) == 15 and len(triggers) == before + 1
    assert worker.run_once() is None and len(triggers) == before + 1
    store.cancel(job["job_id"])
    hidden["path"].write_bytes(hidden["raw"])
    authoring.reconcile_pending(store)
    assert store.status(job["job_id"])["state"] == "cancelled"
    assert len(calls) == 15 and worker.run_once() is None and not Path(destination).exists()


def test_owned_native_type_error_never_retries_an_alias(plugin, monkeypatch):
    state = plugin["_dispatch_state"]()
    state.update(
        document_id="doc",
        document_epoch=3,
        active_authoring_context={"document_id": "doc", "document_epoch": 3},
    )
    calls = []

    def first():
        calls.append("first")
        raise TypeError("native entered before raising")

    native(
        monkeypatch, "utility_api", NewProject=first, OtherAlias=lambda: calls.append("replayed")
    )
    with pytest.raises(TypeError, match="native entered"):
        plugin["_safe_call"]("utility_api", ("NewProject", "OtherAlias"))
    assert calls == ["first"] and state["authoring_native_entered"] is True
    state["document_epoch"] += 1
    with pytest.raises(plugin["NativeInputError"], match="AUTHORING_EXTERNAL_UI_INPUT"):
        plugin["_safe_call"]("utility_api", ("NewProject",))
    assert calls == ["first"]


@pytest.mark.parametrize("batch", [False, True])
def test_scene_replacing_import_requires_destructive_native_risk(batch):
    from marvd_mcp.shared.authoring_scope import validate_legacy_request

    call = {
        "module": "pattern_api",
        "function": "ImportPatternJSON",
        "args": ["C:/garment/patterns.json"],
    }
    operation = (
        {
            "kind": "workflow",
            "capability_id": "workflow.api_batch",
            "workflow": "api_batch",
            "kwargs": {"calls": [call]},
        }
        if batch
        else {"kind": "api", "capability_id": "api.pattern_api.ImportPatternJSON", **call}
    )
    request = {
        "protocol_version": 2,
        "request_id": "request",
        "session_id": "session",
        "created_at": "2026-11-15T00:00:00Z",
        "deadline_at": "2099-11-15T00:00:00Z",
        "operation": operation,
        "risk": "mutating",
        "signature": "signature",
    }
    with pytest.raises(ValueError, match="AUTHORING_RISK_UNDERSTATED"):
        validate_legacy_request(request)
    request["risk"] = "destructive"
    assert validate_legacy_request(request) is request


@pytest.mark.parametrize("observable", [True, False])
def test_project_change_requires_actual_readback_and_replaces_document_identity(
    plugin, monkeypatch, observable
):
    from marvd_mcp.shared.workflow_results import normalize_workflow_result

    state = plugin["_dispatch_state"]()
    state.update(
        document_id="old-document",
        document_epoch=4,
        active_authoring_context={"document_id": "old-document", "document_epoch": 4},
    )
    calls = []
    native(
        monkeypatch,
        "utility_api",
        NewProject=lambda: calls.append("new"),
        GetProjectNameW=lambda: "Untitled",
        GetProjectFilePathW=lambda: "" if observable else None,
        GetVersion=lambda: "synthetic",
    )
    native(monkeypatch, "pattern_api", GetPatternCount=lambda: 0)
    native(monkeypatch, "fabric_api", GetFabricCount=lambda: 1)
    native(monkeypatch, "export_api", GetAvatarCount=lambda: 0)
    value = plugin["_workflow"]("new_project", {})
    result = normalize_workflow_result("new_project", value, native_started=True)
    assert calls == ["new"]
    if observable:
        assert result["status"] == "ok" and result["postcondition_state"] == "passed"
        assert result["success_scope"] == "empty_scene_and_project_path_readback"
        assert state["document_id"] != "old-document" and state["document_epoch"] == 5
    else:
        assert result["status"] == "unknown_outcome" and result["effect_state"] == "unknown"
        assert state["document_id"] == "old-document" and state["document_epoch"] == 4


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize(
    "function", ["ImportPatternJSON", "ImportPatternCPX", "ConvertPatternJSONToCPX"]
)
def test_raw_pattern_json_import_invalidates_bindings_and_cannot_continue(
    plugin, monkeypatch, tmp_path, batch, function
):
    from contextlib import contextmanager

    from marvd_mcp.bootstrap import create_offline_runtime
    from marvd_mcp.engine import Engine
    from marvd_mcp.manifest import infer_risk
    from marvd_mcp.models import Capability, Risk, Route
    from marvd_mcp.path_policy import analyze_output_path
    from marvd_mcp.security import ConfirmationStore
    from marvd_mcp.shared.authoring_scope import validate_legacy_request

    engine = Engine(create_offline_runtime(state_root=tmp_path / "engine"))
    engine.confirmations = ConfirmationStore(tmp_path / "confirmations.json", secret=b"i" * 32)
    engine.context.mode = "windows_legacy"
    monkeypatch.setattr(engine, "_ensure_runtime_manifest", lambda *args, **kwargs: False)
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: object())
    assert infer_risk(function, "pattern_api") == Risk.DESTRUCTIVE
    # Even a cached pre-fix capability cannot downgrade a scene replacement.
    old_get = engine.registry.get
    stale = Capability(
        id=f"api.pattern_api.{function}",
        title=function,
        domain="pattern",
        route=Route.PYTHON_API,
        risk=Risk.MUTATING,
    )
    monkeypatch.setattr(
        engine.registry, "get", lambda key: stale if key == stale.id else old_get(key)
    )
    path = str(tmp_path / ("patterns.cpx" if function == "ImportPatternCPX" else "patterns.json"))
    args = [path] + (
        [str(tmp_path / "converted.cpx")] if function == "ConvertPatternJSONToCPX" else []
    )
    call_spec = {"module": "pattern_api", "function": function, "args": args}
    if batch:
        approval = engine.api_batch([call_spec], checkpoint=False)
        assert "entire-scene" in approval["confirmation_summary"]
    else:
        approval = engine.api_invoke("pattern_api", function, args, checkpoint=False)
        assert "entire-scene" in approval["result"]["arguments"]["scene_replacement_policy"]
    assert approval["status"] == "input_required"
    wire_operation = (
        {
            "kind": "workflow",
            "capability_id": "workflow.api_batch",
            "workflow": "api_batch",
            "kwargs": {"calls": [call_spec]},
        }
        if batch
        else {"kind": "api", "capability_id": stale.id, **call_spec}
    )
    request = {
        "protocol_version": 2,
        "request_id": "request",
        "session_id": "session",
        "created_at": "2026-11-15T00:00:00Z",
        "deadline_at": "2099-11-15T00:00:00Z",
        "operation": wire_operation,
        "risk": "mutating",
        "signature": "signature",
    }
    with pytest.raises(ValueError, match="AUTHORING_RISK_UNDERSTATED"):
        validate_legacy_request(request)
    assert validate_legacy_request({**request, "risk": "destructive"})
    if function == "ConvertPatternJSONToCPX":
        output = analyze_output_path(function, args, {}, roots=(tmp_path,))
        assert output.output_path == Path(args[1]) and output.error is None
        assert analyze_output_path(function, [path, "relative.cpx"], {}).error
        assert analyze_output_path(function, [path, {"$ref": "earlier"}], {}).error

    state = plugin["_dispatch_state"]()
    original_context = {"document_id": "before", "document_epoch": 4}
    state.update(
        document_id="before",
        document_epoch=4,
        mesh_epoch=8,
        active_authoring_context=original_context,
    )
    calls = []

    def importer(*paths):
        calls.append("import")
        return True

    importer.__doc__ = (
        function + "(" + ", ".join(f"arg{i}: str" for i in range(len(args))) + ") -> bool"
    )

    def later():
        calls.append("later")
        return 1

    later.__doc__ = "GetPatternCount() -> int"
    native(monkeypatch, "pattern_api", **{function: importer, "GetPatternCount": later})
    operation = {"kind": "api", **call_spec, "kwargs": {}}
    with pytest.raises(plugin["NativeInputError"], match="RAW_PATTERN_.*ONLY"):
        plugin["_invoke_api"]({**operation, "kwargs": {"preserve_existing": True}})
    assert calls == [] and state["document_id"] == "before" and state["mesh_epoch"] == 8
    if function == "ConvertPatternJSONToCPX":
        with pytest.raises(plugin["NativeInputError"], match="SOURCE_EQUALS_OUTPUT"):
            plugin["_invoke_api"]({**operation, "args": [path, path]})
        assert calls == [] and state["document_id"] == "before"

    @contextmanager
    def stable_input(path, **options):
        assert bool(options.get("binary")) is (function == "ImportPatternCPX")
        yield

    plugin["_native_json_input"] = stable_input
    if batch:
        result = plugin["_workflow"](
            "api_batch",
            {
                "calls": [
                    {key: value for key, value in operation.items() if key != "kind"},
                    {"module": "pattern_api", "function": "GetPatternCount"},
                ],
                "stop_on_error": False,
            },
        )
        assert result["status"] == "unknown_outcome" and result["executed"] == 1
        assert result["native_started"] is True and result["effect_state"] == "unknown"
        assert "next_index" not in result
    else:
        with pytest.raises(plugin["NativeInputError"], match="PATTERN_.*EFFECT_UNVERIFIED"):
            plugin["_invoke_api"](operation)
    assert calls == ["import"]
    engine.close()
    assert (
        state["document_id"] != "before"
        and state["document_epoch"] == 5
        and state["mesh_epoch"] == 9
    )
    assert (
        state["active_authoring_context"] is original_context
        and original_context["document_epoch"] == 4
    )
    with pytest.raises(plugin["NativeInputError"], match="AUTHORING_EXTERNAL_UI_INPUT"):
        plugin["_invoke_api"]({"module": "pattern_api", "function": "GetPatternCount"})
    assert calls == ["import"]
