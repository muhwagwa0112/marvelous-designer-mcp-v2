"""Actual NativeSession -> signed queue -> SDK wrapper -> signed receipt chain."""
import importlib.util
import sys
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp.bundle import install_plugin_bundle
from marvd_mcp.native_runtime import NativeBridge, NativeJobBudget, NativeJobBudgetUncertain, NativeSession
from marvd_mcp.shared.codec import canonical_bytes, digest
from marvd_mcp.shared.protocol import InstanceIdentity, make_receipt

REPO = Path(__file__).resolve().parents[1]


def make_native_budget_session(tmp_path, monkeypatch, *, md_build="offline-native-budget"):
    """Fake SDK/UI delivery only; real session, preparation, journal and signatures."""
    calls = []
    state = {"path": str(tmp_path / "scene.zprj"), "withhold": False, "held": []}

    def native(name, function, signature):
        def invoke(*args):
            calls.append(name)
            return function(*args)
        invoke.__doc__ = signature
        return invoke

    modules = {
        "pattern_api": SimpleNamespace(GetPatternCount=native("patterns", lambda: 0, "GetPatternCount() -> int")),
        "fabric_api": SimpleNamespace(GetFabricCount=native("fabrics", lambda current=False: 0,
            "GetFabricCount(_bCurrentColorway: bool) -> int")),
        "utility_api": SimpleNamespace(
            GetProjectNameW=native("project", lambda: "scene", "GetProjectNameW() -> str"),
            GetProjectFilePathW=native("path", lambda: state["path"], "GetProjectFilePathW() -> str"),
            GetCLOVersion=native("version", lambda: md_build, "GetCLOVersion() -> str")),
        "ApiTypes": SimpleNamespace(),
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("marvd_mcp._native_session_budget_test", REPO / "plugin/marvd_mcp_v3.py")
    plugin = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, plugin)
    spec.loader.exec_module(plugin)
    bindings = {}
    for workflow in ("list_patterns", "list_fabrics"):
        row = {"profile_id": "core", "kind": "workflow", "module": None, "function": None,
               "workflow": workflow, "effects": ["scene_read"], "return_rule": "GetterValue",
               "required_postconditions": []}
        row["contract_sha256"] = digest(row)
        bindings["workflow."+workflow] = row
    row = {"profile_id": "core", "kind": "api", "module": "pattern_api", "function": "GetPatternCount",
        "workflow": None, "effects": ["scene_read"], "return_rule": "GetterValue",
        "signature": "GetPatternCount() -> int", "required_postconditions": []}
    row["contract_sha256"] = digest(row)
    bindings["api.pattern_api.GetPatternCount"] = row
    root = tmp_path / "state" / "v3"
    key = root / "secret-v3.bin"
    deployment = install_plugin_bundle(tmp_path / "bundles", sidecar_path=tmp_path / "bridge-v3.json", state_root=root,
        artifact_roots=[tmp_path / "artifacts"], secret_ref="file:"+str(key), source_root=REPO, native_bindings=bindings)
    root.mkdir(parents=True, exist_ok=True)
    key.write_bytes(b"native-session-budget-test-secret")
    deployment_path = tmp_path / "deployment.json"
    deployment_path.write_bytes(canonical_bytes(deployment))
    bridge = NativeBridge(deployment_path)
    identity = InstanceIdentity(4124, "2026-09-22T00:00:00+00:00", "b"*64, str(uuid.uuid4()))
    session = NativeSession(bridge, identity, {})
    from marvd_mcp.state import InstanceCoordinator, StateDatabase
    # Separate ports share durable state; host transport remains fail-fast.
    kernel_coordinator = InstanceCoordinator(StateDatabase(bridge.database.path, clock=time.time, busy_timeout=1))
    helpers = plugin._legacy_helpers(REPO / "plugin/marvd_mcp_dispatcher.py", bridge.config)
    helpers["V3_MD_BUILD"] = plugin._bootstrap_build({"pid": identity.pid,
        "process_created_at": identity.process_created_at, "executable_identity": identity.executable_identity})
    helpers["V3_PLUGIN_CODE_HASH"] = digest({path: checksum for path, checksum in bridge.manifest["files"].items()
                                           if path.endswith(".py")})
    # The transport wake is simulated input delivery. SDK dispatch still occurs
    # on this test's actual main thread, outside DispatcherClient's delivery thread.
    monkeypatch.setattr(session, "_require_background_pump", lambda timeout: {"state": "ready"})
    monkeypatch.setattr(session, "_pump_trigger", lambda request_id, timeout: None)
    original_write = plugin.DispatcherPortV3.write_result
    queue = plugin.QueuePaths(root / "queue", identity)

    def write_result(port, request_id, result):
        if state["withhold"]:
            receipt = make_receipt(port._request(request_id), result, port.secret)
            state["held"].append((port, request_id, result))
            return receipt
        return original_write(port, request_id, result)
    monkeypatch.setattr(plugin.DispatcherPortV3, "write_result", write_result)

    def invoke(callback):
        answer = {}
        def run():
            try:
                answer["result"] = callback()
            except BaseException as error:
                answer["error"] = error
        thread = threading.Thread(target=run)
        thread.start()
        deadline = time.monotonic() + 10
        while thread.is_alive() and time.monotonic() < deadline:
            if queue.inbox.exists() and any(queue.inbox.glob("*.json")):
                plugin.dispatch_one(config=bridge.config, instance=identity, secret=bridge.secret,
                    bindings=bridge.bindings, helpers=helpers, coordinator=kernel_coordinator)
            time.sleep(.001)
        thread.join(.1)
        assert not thread.is_alive(), "Fake SDK transport failed to finish"
        if "error" in answer:
            raise answer["error"]
        return answer["result"]

    manifest = invoke(lambda: session.read("runtime_manifest"))
    assert manifest["native_call_budget_contract"] == "actual_native_calls_v1"
    assert session._native_budget_advertisement["receipt_sha256"]
    calls.clear()  # Discovery happened before the accepted parent job.
    operation = {"kind": "api", "capability_id": "api.pattern_api.GetPatternCount", "module": "pattern_api",
                 "function": "GetPatternCount", "workflow": None, "args": [], "kwargs": {}}
    return SimpleNamespace(session=session, bridge=bridge, invoke=invoke, calls=calls, state=state,
        operation=operation, release=lambda: original_write(*state["held"].pop(0)))


def test_native_parent_budget_signed_counts_persist_and_unknown_only_observes(tmp_path, monkeypatch):
    fixture = make_native_budget_session(tmp_path, monkeypatch)
    session, bridge, invoke = fixture.session, fixture.bridge, fixture.invoke
    parent = str(uuid.uuid4())
    with bridge.job({"job_id": parent}):
        with session.native_job_budget(parent, 7) as budget:
            assert NativeJobBudget.require_active(session, job_id=parent, limit=7) is budget
            invoke(lambda: session.read("scene_info"))
            invoke(lambda: session.call(fixture.operation))
            assert budget.used == len(fixture.calls) == 6 and budget.remaining == 1
        with session.native_job_budget(parent, 7) as budget:
            assert budget.used == 6
            invoke(lambda: session.call(fixture.operation))
            assert budget.used == len(fixture.calls) == 7 and budget.remaining == 0
            no_budget = invoke(lambda: session.call(fixture.operation))
            assert no_budget["api_outcome"] == "not_called" and no_budget["native_call_budget"]["used"] == 0
            assert len(fixture.calls) == 7
        with pytest.raises(ValueError, match="IMMUTABLE_SCOPE_CHANGED"):
            with session.native_job_budget(parent, 8):
                pass
        # A new host session reauthenticates the original signed discovery;
        # it performs zero free SDK probes after parent acceptance.
        restored = NativeSession(bridge, session.instance, {})
        entered = len(fixture.calls)
        with restored.native_job_budget(parent, 7) as same:
            assert same.used == 7 and same.remaining == 0
            assert restored._native_budget_advertisement["receipt_sha256"]
            assert len(fixture.calls) == entered
    late_parent = str(uuid.uuid4())
    with bridge.job({"job_id": late_parent}):
        invoke(lambda: session.call(fixture.operation))
        with pytest.raises(ValueError, match="STARTED_LATE"):
            with session.native_job_budget(late_parent, 4):
                pass
    unknown_parent = str(uuid.uuid4())
    with bridge.job({"job_id": unknown_parent}):
        with session.native_job_budget(unknown_parent, 2) as budget:
            invoke(lambda: session.call(fixture.operation))
            assert budget.used == 1
            fixture.state["withhold"] = True
            uncertain = invoke(lambda: session.call(fixture.operation, timeout=.5))
            assert uncertain["transport_state"] == "uncertain" and budget.state == "unknown"
            entered = len(fixture.calls)
            with pytest.raises(NativeJobBudgetUncertain):
                invoke(lambda: session.call(fixture.operation))
            assert len(fixture.calls) == entered
            fixture.state["withhold"] = False
            fixture.release()  # The real delayed signed SDK receipt, not a canned result.
            settled = budget.reconcile()
            assert settled["used_confirmed"] == 2 and settled["remaining_confirmed"] == 0
            assert settled["state"] == "unknown" and settled["pending_request_id"] is None
            with pytest.raises(NativeJobBudgetUncertain):
                NativeJobBudget.require_active(session, job_id=unknown_parent, limit=2)
            assert len(fixture.calls) == entered
        with session.native_job_budget(unknown_parent, 2):
            with pytest.raises(NativeJobBudgetUncertain):
                NativeJobBudget.require_active(session, job_id=unknown_parent, limit=2)
