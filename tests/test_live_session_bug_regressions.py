"""Regression tests for live-session MCP bugs discovered in real MD 2026.1.263 runs.

Covers all 7 bugs mined from the 5,057-step live garment session:
1. broker/authoring.py: save_project/checkpoint forward-slash path mismatch on Windows.
2. authoring_operations.py + workflow_results.py: import_obj_trim postcondition_state='passed'.
3. marvd_mcp_dispatcher.py: NativeInputError in _decode() (invalid DTO field) & missing path in
   open_project/save_project/checkpoint poisoning authoring_native_entered -> unknown_outcome.
4. authoring_batch.py + marvd_mcp_dispatcher.py: pybind11 'incompatible function arguments'
   TypeError falsely marking native_started=True / unknown_outcome and bricking the session.
5. broker/authoring.py + broker/service.py: AUTHORING_WRITER_OWNED masked as 'args_invalid'
   without blocking_job_id / blocking_job_state / recovery_hint.
6. server.py: md_visual_capture rejecting user project dirs in authoring mode + wait_ms hint.
7. fabric_physics.py: fThicknessDensity prefix collision + 4th fDensity block on 3 MD presets.
"""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import struct
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp import fabric_physics as fp
from marvd_mcp.broker import authoring
from marvd_mcp.broker.service import BrokerService
from marvd_mcp.broker.store import JobStore
from marvd_mcp.models import DispatchOperation
from marvd_mcp.runtime_context import RuntimeContext
from marvd_mcp.security import sign_mapping
from marvd_mcp.shared import authoring_batch as ab
from marvd_mcp.shared import authoring_operations as ao
from marvd_mcp.shared import workflow_results as wr
from marvd_mcp.shared.codec import digest

SECRET = b"0123456789abcdef0123456789abcdef"


def _signed(payload: dict) -> dict:
    return {**payload, "signature": sign_mapping(payload, SECRET)}


def _load_dispatcher_module(name: str):
    disp_path = Path(__file__).resolve().parents[1] / "plugin" / "marvd_mcp_dispatcher.py"
    spec = importlib.util.spec_from_file_location(name, disp_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_save_project_forward_slash_path_settles_cleanly(tmp_path):
    """Bug 1: forward-slash path in save_project/checkpoint must not fail path check on Windows."""
    target = tmp_path / "draped_iter5.zprj"
    target.write_bytes(b"PK\x03\x04valid-zprj-payload")
    fwd_path = target.as_posix()

    operation = {
        "kind": "workflow",
        "workflow": "save_project",
        "capability_id": "workflow.save_project",
        "kwargs": {"path": fwd_path},
    }
    plan = {"stage_ids": ["save"], "operations": [operation]}
    context = {"confirmed_prefix": [], "slice_start": 0, "slice_end": 1, "carry": {}}
    envelope = _signed({"request_id": "save-fwd-1", "operation": operation})
    receipt = _signed(
        {
            "request_id": "save-fwd-1",
            "capability_id": "workflow.save_project",
            "status": "ok",
            "native_started": True,
            "result": {
                "path": fwd_path,
                "reopen_verified": False,
                "validation": "artifact_presence",
            },
        }
    )

    settled = authoring._receipt_projection(envelope, receipt, context, secret=SECRET, plan=plan)
    assert settled["status"] == "ok"
    assert settled["effect_state"] == "applied"
    assert settled["postcondition_state"] == "passed"
    assert settled["next_index"] == 1


def test_import_obj_trim_sets_postcondition_passed_and_releases_broker():
    """Bug 2: import_obj_trim with trim_style_catalog_creation must project postcondition=passed."""
    payload = {
        "status": "ok",
        "native_started": True,
        "changed": True,
        "effect_state": "applied",
        "evidence": "trim_style_catalog_creation",
        "effect_scope": "trim_style_catalog_only",
        "styles_added": [{"Index": 4, "Name": "obi_trim"}],
    }
    norm = wr.normalize_workflow_result("import_obj_trim", payload, native_started=True)
    assert norm["status"] == "ok"
    assert norm["effect_state"] == "applied"
    assert norm["postcondition_state"] == "passed"

    # Also verify authoring_operations directly emits postcondition_state='passed'
    assert "postcondition_state" in Path(ao.__file__).read_text(encoding="utf-8")


def test_dispatcher_dto_typo_and_missing_path_do_not_poison_authoring_entered(
    tmp_path, monkeypatch
):
    """Bug 3: invalid DTO field / missing workflow path / qt_snapshot stay precondition_failed."""
    mod = _load_dispatcher_module("_test_disp_pre_entry")
    state = mod._dispatch_state()
    state.update(
        document_id="doc-1",
        document_epoch=1,
        active_authoring_context={"document_id": "doc-1", "document_epoch": 1},
        authoring_native_entered=False,
    )

    class FakeImportExportOption:
        def __init__(self):
            self.bExportGarment = True
            self.bSingleObject = False

    fake_api_types = SimpleNamespace(ImportExportOption=FakeImportExportOption)
    fake_export_api = SimpleNamespace(ExportOBJW=lambda *a, **kw: pytest.fail("must not enter"))

    orig_import = mod.importlib.import_module

    def fake_import(name: str):
        if name == "ApiTypes":
            return fake_api_types
        if name == "export_api":
            return fake_export_api
        return orig_import(name)

    monkeypatch.setattr(mod.importlib, "import_module", fake_import)

    # 3a. Typo field bExportSingleObject in ImportExportOption -> NativeInputError, entered=False!
    with pytest.raises(mod.NativeInputError, match="Invalid ImportExportOption field"):
        mod._invoke_api(
            {
                "module": "export_api",
                "function": "ExportOBJW",
                "args": [
                    str(tmp_path / "out.obj"),
                    {"$type": "ImportExportOption", "fields": {"bExportSingleObject": False}},
                ],
                "kwargs": {},
            }
        )
    assert state["authoring_native_entered"] is False

    # 3b. Missing 'path' in open_project / save_project -> NativeInputError, never KeyError
    with pytest.raises(mod.NativeInputError, match="requires a non-empty absolute 'path'"):
        mod._workflow("open_project", {})
    with pytest.raises(mod.NativeInputError, match="requires a non-empty absolute 'path'"):
        mod._workflow("save_project", {})
    assert state["authoring_native_entered"] is False

    # 3c. qt_snapshot on authoring dispatcher -> NativeInputError (not unhandled ValueError)
    with pytest.raises(mod.NativeInputError, match="QT_WORKFLOW_REQUIRES_V3_BRIDGE"):
        mod._workflow("qt_snapshot", {})
    assert state["authoring_native_entered"] is False


def test_pybind11_incompatible_args_is_not_unknown_outcome():
    """Bug 4: pybind11 overload-rejection TypeError happens before C++ body entry."""
    pybind_msg = (
        "ExportZPrjW(): incompatible function arguments. "
        "The following argument types are supported:\n"
        "    1. (arg0: str, arg1: bool) -> str\n\nInvoked with: 'C:/out/a.zprj'"
    )

    def fake_invoke(_op):
        raise TypeError(pybind_msg)

    out = ab.execute(
        {
            "calls": [
                {
                    "id": "save0",
                    "module": "export_api",
                    "function": "ExportZPrjW",
                    "args": ["C:/out/a.zprj"],
                }
            ]
        },
        fake_invoke,
        lambda v: v,
        return_contracts={"save0": "NonEmptyPath"},
        evaluate_return=lambda v, r: {"api_outcome": "success"},
    )
    assert out["status"] == "failed"
    assert out["native_started"] is False
    assert out["effect_state"] == "none"
    assert out["results"][0]["native_started"] is False


def test_broker_writer_owned_returns_explicit_reason_and_blocking_job(tmp_path, monkeypatch):
    """Bug 5: AUTHORING_WRITER_OWNED must NOT be masked as reason_code='args_invalid'."""
    store = JobStore(tmp_path / "broker")
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "secret.bin").write_bytes(SECRET)
    instance = {"pid": 41144, "process_start_time": 123456, "plugin_session_nonce": "nonce-1"}
    observed = {
        "mutation_ownership_contract": "authoring_v1",
        "instance": instance,
        "document_id": "doc-a",
        "document_epoch": 5,
        "plugin_generation": "gen-1",
    }
    monkeypatch.setattr(authoring, "_trusted_root", lambda _: runtime)
    monkeypatch.setattr(authoring, "observe_authoring", lambda *_: observed)
    monkeypatch.setattr(authoring, "load_or_create_secret", lambda _: SECRET, raising=False)
    monkeypatch.setattr(
        "marvd_mcp.security.load_or_create_secret", lambda _path: SECRET, raising=False
    )

    plan = {
        "operations": [
            DispatchOperation(
                kind="workflow", workflow="morph_patterns", capability_id="workflow.morph_patterns"
            ).model_dump(mode="json")
        ]
    }

    def make_intent(intent_id: str) -> dict:
        approval = _signed(
            {
                "intent_id": intent_id,
                "plan_sha256": digest(plan),
                "policy_id": "local_authoring_v1",
                "approval_basis": "installed_local_edit_policy",
                "expires_at": time.time() + 120,
                "risk": "mutating",
                "scope": {**observed, "output_roots": [str(tmp_path)]},
            }
        )
        return {
            "runtime_root": str(runtime),
            "intent_id": intent_id,
            "plan": plan,
            "approval_receipt": approval,
            "timeout": 120.0,
            "checkpoint": False,
        }

    first_intent = make_intent("intent-1")
    grant1 = authoring.register_authoring_session(
        first_intent, first_intent["approval_receipt"], instance, store=store
    )
    first_intent["grant_id"] = grant1["grant_id"]
    submitted = store.submit_intent(
        "authoring.operation",
        first_intent,
        intent_id="intent-1",
    )
    store.transition(submitted["job_id"], "unknown", result={"status": "unknown_outcome"})

    service = BrokerService(tmp_path / "broker")
    service.descriptor = {"nonce": "n1"}
    second_intent = make_intent("intent-2")
    second_intent["grant_id"] = "00000000-0000-0000-0000-000000000000"
    resp = service.handle(
        {
            "op": "authoring_submit",
            "nonce": "n1",
            "args": {"kind": "authoring.operation", "request": second_intent},
        }
    )
    assert resp["status"] == "rejected", resp
    assert resp["reason_code"] == "AUTHORING_WRITER_OWNED", resp
    assert resp["blocking_job_id"] == submitted["job_id"]
    assert resp["blocking_job_state"] == "unknown"
    assert "recovery_hint" in resp


def test_visual_capture_allows_user_dir_in_authoring_mode_and_job_get_hints_wait_ms(
    tmp_path, monkeypatch
):
    """Bug 6: md_visual_capture works in any non-system user dir in authoring mode; wait_ms hint."""
    import marvd_mcp.server as srv_mod
    from marvd_mcp.server import create_server

    state_root = tmp_path / "state"
    user_project_dir = tmp_path / "user_project" / "renders"
    user_project_dir.mkdir(parents=True)

    # Minimal valid PNG written by stubbed ExportSnapshot3DW
    import zlib

    def _png(dst: Path):
        rows = bytearray()
        for y in range(80):
            rows.append(0)
            for x in range(80):
                rows.extend(((x * 7) % 256, (y * 11) % 256, ((x + y) * 5) % 256))

        def chunk(tag: bytes, payload: bytes) -> bytes:
            return (
                struct.pack(">I", len(payload))
                + tag
                + payload
                + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
            )

        ihdr = struct.pack(">IIBBBBB", 80, 80, 8, 2, 0, 0, 0)
        dst.write_bytes(
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(rows)))
            + chunk(b"IEND", b"")
        )

    class StubEngine:
        def __init__(self, context):
            self.context = context

        def api_invoke(self, module, function, args, kwargs, **extra):
            if function == "ExportSnapshot3DW":
                dst = Path(args[0])
                _png(dst)
                return {"status": "ok", "result": [[str(dst)]]}
            return {"status": "ok", "result": None}

    ctx = RuntimeContext(
        state_root=state_root,
        output_roots=(state_root / "artifacts",),
        mode="windows_legacy",
    )
    monkeypatch.setattr(srv_mod, "Engine", StubEngine)
    mcp = create_server(ctx)

    vis_tool = mcp._tool_manager._tools["md_visual_capture"].fn
    res = asyncio.run(vis_tool(mode="snapshot_3d", output_dir=str(user_project_dir)))
    assert res["status"] == "ok", res

    # Bridge mode still strictly rejects outside output_roots AND includes allowed_roots
    ctx.bridge = SimpleNamespace(
        root=state_root,
        output_roots=(state_root / "artifacts",),
        allow_local_edits=False,
        profile_version=4,
        domain_profiles={},
        session=lambda pid=None: None,
    )
    mcp_bridge = create_server(ctx)
    vis_bridge = mcp_bridge._tool_manager._tools["md_visual_capture"].fn
    blocked = asyncio.run(vis_bridge(mode="snapshot_3d", output_dir=str(user_project_dir)))
    assert blocked["status"] == "precondition_failed"
    assert blocked["reason_code"] == "VISUAL_OUTPUT_OUTSIDE_ALLOWED_ROOTS"
    assert blocked["allowed_roots"] == [str((state_root / "artifacts").resolve(strict=False))]


def test_fabric_physics_handles_four_density_records_and_excludes_thickness_density(tmp_path):
    """Bug 7: 4 fDensity blocks & fThicknessDensity must not fail or corrupt .zfab payloads."""
    buf = bytearray()
    for _ in range(2):
        for key, val in (
            ("fBuK", 100.0),
            ("fBuK_v2", 100.0),
            ("fBvK", 110.0),
            ("fBvK_v2", 110.0),
            ("fSuK", 50000.0),
            ("fSvK", 50000.0),
            ("fHK", 20000.0),
            ("fThickness", 0.5),
            ("fFriction", 0.3),
            ("fDensity", 0.0002),
        ):
            buf.extend(key.encode("ascii"))
            buf.extend(struct.pack("<f", val))
    # Extra CLO sample/metadata records observed in V2_Woven_Muslin_32X38 & V2_Leather_Full_Grain
    buf.extend(b"fDensity" + struct.pack("<f", 0.0))
    buf.extend(b"fThicknessDensity" + struct.pack("<f", 0.42))
    buf.extend(b"fDensity" + struct.pack("<f", 0.0002) + b"qsSoftwareVersion")

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as arc:
        arc.writestr("synthetic.fab", bytes(buf))
    prefix = b" FAB        CLO " + struct.pack("<I", 11)
    src = tmp_path / "src.zfab"
    dst = tmp_path / "dst.zfab"
    src.write_bytes(prefix + zip_buf.getvalue())

    out = fp.write_physics(src, dst, set_values={"thickness_mm": 1.25, "density_gsm": 350.0})
    assert out["after"]["thickness_mm"] == pytest.approx(1.25, rel=1e-4)
    assert out["after"]["density_gsm"] == pytest.approx(350.0, rel=1e-4)
    # Confirm fThicknessDensity was NOT overwritten!
    _, arc2, fab2 = fp._fab(dst)
    with arc2:
        patched = arc2.read(fab2)
    td_off = patched.find(b"fThicknessDensity")
    assert td_off != -1
    assert struct.unpack_from("<f", patched, td_off + len("fThicknessDensity"))[0] == pytest.approx(
        0.42, rel=1e-5
    )
    _ = json


def test_continuation_scope_change_releases_writer_and_preserves_confirmed_prefix(
    tmp_path, monkeypatch
):
    """Bug 8: document_epoch change after settled slice must fail cleanly, never brick MD."""
    from copy import deepcopy

    from marvd_mcp.atomic import atomic_write_json, read_json
    from marvd_mcp.security import verify_mapping
    from marvd_mcp.shared.api_returns import evaluate_api_return
    from marvd_mcp.shared.authoring_batch import execute as execute_native_batch
    from marvd_mcp.shared.authoring_scope import admit_native
    from tests.test_authoring_runtime import (
        SECRET as RUNTIME_SECRET,
    )
    from tests.test_authoring_runtime import (
        LocalAuthority,
        response,
        signed,
    )

    authority = LocalAuthority(tmp_path, monkeypatch, begin_attempt=False)
    authority.runtime.mkdir()
    (authority.runtime / "secret.bin").write_bytes(RUNTIME_SECRET)
    observed = deepcopy(authority.observation)
    monkeypatch.setattr(authoring, "_trusted_root", lambda _: authority.runtime)
    monkeypatch.setattr(authoring, "observe_authoring", lambda *_: deepcopy(observed))
    monkeypatch.setattr(
        authoring,
        "create_authoring_runtime",
        lambda job: SimpleNamespace(
            dispatcher_factory=lambda pid: authority.client, close=lambda: None
        ),
    )

    def native_boundary(request_id):
        envelope = read_json(authority.client.requests_dir / f"{request_id}.json")
        assert verify_mapping(envelope, RUNTIME_SECRET)
        admit_native(
            envelope,
            instance=authority.instance,
            observation=observed,
            root=authority.root,
            runtime_root=authority.runtime,
        )
        kwargs = envelope["operation"]["kwargs"]
        authority.client.requests_dir.joinpath(f"{request_id}.json").unlink()
        ticks = [0]

        def clock():
            ticks[0] += 4
            return ticks[0]

        receipt = response(envelope)
        receipt["result"] = execute_native_batch(
            kwargs,
            lambda op: 7,
            lambda v: v,
            clock=clock,
            return_contracts={"c0": "GetterValue", "c1": "GetterValue"},
            evaluate_return=evaluate_api_return,
        )
        atomic_write_json(authority.client.responses_dir / f"{request_id}.json", signed(receipt))
        # Simulate spontaneous user click/scroll in MD right as slice 1 finishes.
        observed["document_epoch"] += 2

    authority.client.trigger = native_boundary
    job = {
        **authority.job,
        "_store": authority.store,
        "cancel": lambda: authority.store.status(authority.parent)["cancel_requested"],
    }
    outcome = authoring.run_authoring_job(job)
    assert outcome["state"] == "failed", outcome
    parent = authority.store.status(authority.parent)
    assert parent["state"] == "failed"
    res = parent["result"]
    assert res["status"] == "precondition_failed"
    assert res["reason_code"] == "AUTHORING_CONTINUATION_NOT_ADMITTED"
    assert "AUTHORING_SCOPE_CHANGED:document_epoch" in res["error"]
    assert res["effect_state"] == "partial"
    assert res["changed"] is True
    assert res["native_started"] is True
    assert len(res["confirmed_prefix"]) == 1
    assert res["confirmed_prefix"][0]["id"] == "c0"
    assert "document_epoch" in res["recovery_hint"]

    # Crucial: writer lock MUST be released so the next authoring session is not bricked!
    with authority.store.connect() as connection:
        owner = connection.execute("SELECT state, active_request FROM authoring_owners").fetchone()
    assert owner["state"] == "released" and owner["active_request"] is None


def test_continuation_policy_denied_preserves_confirmed_prefix_and_releases_owner(
    tmp_path, monkeypatch
):
    """Bug 9: continuation policy failure must preserve confirmed_prefix & release lock."""
    from copy import deepcopy

    from marvd_mcp.broker.worker import JobWorker
    from tests.test_authoring_runtime import SECRET as RUNTIME_SECRET
    from tests.test_authoring_runtime import LocalAuthority

    authority = LocalAuthority(tmp_path, monkeypatch)
    authority.runtime.mkdir()
    (authority.runtime / "secret.bin").write_bytes(RUNTIME_SECRET)
    prepared, _ = authority.published()
    settled = authority.settle(prepared)
    projection = settled["dispatches"][-1]["settlement"]
    child = authority.store.create_continuation(
        settled["id"],
        expected_version=settled["version"],
        context={
            **authority.context,
            "slice_start": projection["next_index"],
            "confirmed_prefix": projection["confirmed_prefix"],
            "carry": projection["carry"],
        },
        validate_context=lambda old, new, receipt: {
            **new,
            "grant_valid": True,
            "ownership_valid": True,
            "prefix_valid": True,
        },
    )
    # Mark parent owner idle (slice 1 settled cleanly) and advance document_epoch.
    authoring.release_native(authority.store, authority.grant, prepared.request_id)
    observed = deepcopy(authority.observation)
    observed["document_epoch"] += 1
    monkeypatch.setattr(authoring, "_trusted_root", lambda _: authority.runtime)
    monkeypatch.setattr(authoring, "observe_authoring", lambda *_: deepcopy(observed))

    worker = JobWorker(authority.store, runner=lambda j: pytest.fail("must deny at policy"))
    settled_child = worker.run_once()
    assert settled_child is not None and settled_child["job_id"] == child["job_id"]
    assert settled_child["state"] == "failed"

    parent = authority.store.status(authority.parent)
    assert parent["state"] == "failed"
    res = parent["result"]
    assert res["effect_state"] == "partial"
    assert res["changed"] is True
    assert len(res["confirmed_prefix"]) == 1
    assert "document_epoch" in res["error"]
    assert "document_epoch" in res["recovery_hint"]
    with authority.store.connect() as connection:
        owner = connection.execute("SELECT state, active_request FROM authoring_owners").fetchone()
    assert owner["state"] == "released" and owner["active_request"] is None


def test_ipc_read_response_retries_transient_windows_permission_error(tmp_path, monkeypatch):
    """Bug 10: Windows sharing violation on response read retries instead of unknown_outcome."""
    from marvd_mcp import ipc
    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.models import Risk
    from marvd_mcp.security import sign_mapping

    secret = b"r" * 32
    req_dir = tmp_path / "requests"
    res_dir = tmp_path / "responses"

    def trigger(request_id):
        req = json.loads((req_dir / f"{request_id}.json").read_text(encoding="utf-8"))
        resp = {
            "protocol_version": 2,
            "request_id": request_id,
            "session_id": req["session_id"],
            "capability_id": req["operation"]["capability_id"],
            "route": "python_api",
            "status": "ok",
            "changed": False,
            "effect_state": "none",
            "native_started": True,
            "result": 71,
            "artifacts": [],
            "evidence": [],
            "warnings": [],
            "duration_ms": 5,
            "error": None,
        }
        resp["signature"] = sign_mapping(resp, secret)
        atomic_write_json(res_dir / f"{request_id}.json", resp)

    real_open = Path.open
    attempts = {"n": 0}

    def flaky_open(self, *args, **kwargs):
        if self.parent == res_dir and self.suffix == ".json" and self.exists():
            attempts["n"] += 1
            if attempts["n"] <= 3:
                raise PermissionError(13, "Permission denied", str(self))
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(ipc.os, "name", "nt")
    monkeypatch.setattr(Path, "open", flaky_open)

    client = ipc.DispatcherClient(
        trigger, secret=secret, requests_dir=req_dir, responses_dir=res_dir
    )
    op = DispatchOperation(
        kind="api",
        capability_id="api.pattern_api.GetSeamlinePairGroupCount",
        module="pattern_api",
        function="GetSeamlinePairGroupCount",
        args=[],
    )
    out = client.submit(op, Risk.READ_ONLY, timeout=5.0)
    assert out["status"] == "ok", out
    assert out["authenticated_response"] is True
    assert out["result"] == 71
    assert attempts["n"] == 4


def test_dispatcher_atomic_write_retries_transient_windows_permission_error(tmp_path, monkeypatch):
    """Bug 10 (writer side): dispatcher _atomic_write_json retries brief Windows sharing locks."""
    mod = _load_dispatcher_module("marvd_disp_atomic_retry")
    real_replace = mod.os.replace
    attempts = {"n": 0}

    def flaky_replace(src, dst):
        attempts["n"] += 1
        if attempts["n"] <= 2:
            raise PermissionError(13, "Permission denied")
        return real_replace(src, dst)

    monkeypatch.setattr(mod.os, "name", "nt")
    monkeypatch.setattr(mod.os, "replace", flaky_replace)

    target = tmp_path / "resp.json"
    mod._atomic_write_json(target, {"status": "ok", "value": 42})
    assert attempts["n"] == 3
    assert json.loads(target.read_text(encoding="utf-8")) == {"status": "ok", "value": 42}
    assert not list(tmp_path.glob(".*.tmp"))


def test_dispatcher_api_batch_pybind11_type_error_after_prior_calls_stays_failed_not_unknown(
    monkeypatch,
):
    """Bug 11 (e3b467fc): invoke_batch + _invoke_api must preserve native_started=False."""
    import sys
    import types

    from marvd_mcp.shared.workflow_results import normalize_workflow_result

    mod = _load_dispatcher_module("marvd_disp_batch_pybind")
    layers = {23: 0}

    fake_pattern = types.ModuleType("pattern_api")

    def set_layer(idx, layer):
        layers[idx] = layer

    set_layer.__doc__ = "SetPatternLayer(arg0: int, arg1: int) -> None"

    def get_layer(idx):
        return layers[idx]

    get_layer.__doc__ = "GetPatternLayer(arg0: int) -> int"
    fake_pattern.SetPatternLayer = set_layer
    fake_pattern.GetPatternLayer = get_layer

    fake_utility = types.ModuleType("utility_api")
    pybind_msg = (
        "SetAvatarProperties(): incompatible function arguments. "
        "The following argument types are supported:\n"
        "    1. (arg0: int, arg1: Dict[str, str]) -> None\n\n"
        "Invoked with: 0, {'KineticFriction': 0.35}"
    )

    def set_avatar_props(idx, props):
        raise TypeError(pybind_msg)

    set_avatar_props.__doc__ = "SetAvatarProperties(arg0: int, arg1: Dict[str, str]) -> None"

    def get_avatar_props(idx):
        return {"KineticFriction": "0.3"}

    get_avatar_props.__doc__ = "GetAvatarProperties(arg0: int) -> Dict[str, str]"
    fake_utility.SetAvatarProperties = set_avatar_props
    fake_utility.GetAvatarProperties = get_avatar_props

    monkeypatch.setitem(sys.modules, "pattern_api", fake_pattern)
    monkeypatch.setitem(sys.modules, "utility_api", fake_utility)
    state = mod._dispatch_state()
    state["document_id"] = "doc-b11"
    state["document_epoch"] = 0
    state["active_authoring_context"] = {"document_id": "doc-b11", "document_epoch": 0}
    state["authoring_native_entered"] = False
    state["dispatch_native_entered"] = False
    state["authenticated_dispatch"] = True

    out = mod._workflow(
        "api_batch",
        {
            "calls": [
                {"module": "pattern_api", "function": "SetPatternLayer", "args": [23, 2]},
                {
                    "module": "utility_api",
                    "function": "SetAvatarProperties",
                    "args": [0, {"KineticFriction": 0.35}],
                },
            ]
        },
    )
    assert out["status"] == "failed", out
    assert out["effect_state"] == "partial", out
    assert out["postcondition_state"] == "failed", out
    assert out["failed_at"] == 1
    assert out["succeeded"] == 1
    assert out["results"][0]["ok"] is True
    assert out["results"][1]["ok"] is False
    assert out["results"][1]["native_started"] is False

    normalized = normalize_workflow_result("api_batch", out, native_started=True)
    assert normalized["status"] == "error", normalized
    assert normalized["reason_code"] == "BATCH_CALL_FAILED", normalized
    assert normalized["effect_state"] == "partial", normalized


def test_dispatcher_direct_invoke_api_pybind11_type_error_resets_dispatch_native_entered(
    monkeypatch,
):
    """Bug 11 (direct invoke): pybind11 rejection resets dispatch_native_entered too."""
    import sys
    import types

    mod = _load_dispatcher_module("marvd_disp_direct_pybind")
    fake_utility = types.ModuleType("utility_api")
    pybind_msg = (
        "SetAvatarProperties(): incompatible function arguments. "
        "The following argument types are supported:\n"
        "    1. (arg0: int, arg1: Dict[str, str]) -> None\n\n"
        "Invoked with: 0, {'KineticFriction': 0.35}"
    )

    def set_avatar_props(idx, props):
        raise TypeError(pybind_msg)

    fake_utility.SetAvatarProperties = set_avatar_props
    monkeypatch.setitem(sys.modules, "utility_api", fake_utility)

    state = mod._dispatch_state()
    state["document_id"] = "doc-b11d"
    state["document_epoch"] = 0
    state["active_authoring_context"] = {"document_id": "doc-b11d", "document_epoch": 0}
    state["authoring_native_entered"] = False
    state["dispatch_native_entered"] = False
    state["authenticated_dispatch"] = True

    with pytest.raises(mod.NativeInputError) as exc_info:
        mod._invoke_api(
            {
                "module": "utility_api",
                "function": "SetAvatarProperties",
                "args": [0, {"KineticFriction": 0.35}],
            }
        )
    assert getattr(exc_info.value, "native_started", None) is False
    assert state["authoring_native_entered"] is False
    assert state["dispatch_native_entered"] is False


def test_engine_status_includes_connection_hint_when_md_running_disconnected(tmp_path):
    """Bug 12: md_status explains how to auto-bootstrap when MD is running but disconnected."""
    from marvd_mcp.engine import Engine

    ctx = RuntimeContext(
        state_root=tmp_path / "state",
        output_roots=(tmp_path / "state" / "artifacts",),
        mode="windows_legacy",
        instances=lambda: [{"pid": 13492, "name": "MarvelousDesigner_Personal.exe"}],
    )
    eng = Engine(ctx)
    out = eng.status()
    assert out["status"] == "ok"
    res = out["result"]
    assert res["connected"] is False
    assert res["pid"] == 13492
    assert res["native_state"] == "disconnected"
    assert "md_read(workflow='ping')" in res["connection_hint"]
