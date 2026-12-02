"""Synthetic/offline host bridge cases. These never install, register or drive MD."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import threading
import time
import types
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from marvd_mcp.bundle import compute_server_bundle_digest, install_plugin_bundle
from marvd_mcp.ipc_v3 import QueuePaths
from marvd_mcp.shared.bootstrap import (
    BootstrapMismatch,
    bootstrap_probe,
    bootstrap_receipt_path,
    bootstrap_trigger_path,
    prepare_bootstrap_trigger,
    verify_bundle,
    write_bootstrap_receipt,
)
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes, loads
from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config, read_secret
from marvd_mcp.shared.protocol import InstanceIdentity, validate_marker, validate_receipt
from marvd_mcp.state import InstanceCoordinator, PreparedActionStore, StateDatabase
from marvd_mcp.ui_worker import UIWorkerClient, UIWorkerError

REPO = Path(__file__).resolve().parents[1]
SECRET = b"synthetic-bundle-test-secret-32-bytes"


def _identity() -> dict:
    return {
        "pid": 4123,
        "process_created_at": "2026-09-21T00:00:00+00:00",
        "executable_identity": "a" * 64,
        "plugin_session_nonce": str(uuid.uuid4()),
    }


@pytest.fixture
def deployment(tmp_path, monkeypatch):
    monkeypatch.delenv("MARVD_MCP_STATE", raising=False)
    monkeypatch.delenv("MARVD_MCP_V3_STATE", raising=False)
    state = tmp_path / "state" / "v3"
    result = install_plugin_bundle(
        tmp_path / "bundles",
        sidecar_path=tmp_path / "config" / "bridge-v3.json",
        state_root=state,
        artifact_roots=[tmp_path / "artifacts"],
        secret_ref="file:" + str(state / "secret-v3.bin"),
        source_root=REPO,
    )
    return result


def _write_receipt(deployment, identity):
    config = deployment["config"]
    key = Path(config["secret_ref"][5:])
    key.parent.mkdir(parents=True, exist_ok=True)
    key.write_bytes(SECRET)
    return write_bootstrap_receipt(
        deployment["sidecar_path"],
        config=config,
        instance=identity,
        wrapper_path=deployment["wrapper_path"],
        bundle_id=deployment["bundle_id"],
        md_build={"value": "synthetic", "source": "fixture", "observed": False},
        secret=SECRET,
    )


def _probe(deployment, identity):
    return bootstrap_probe(
        deployment["sidecar_path"],
        pid=identity["pid"],
        wrapper_path=deployment["wrapper_path"],
        bundle_id=deployment["bundle_id"],
        expected_instance=identity,
        observed_process=identity,
    )


def test_shipped_calibration_is_bound_to_bundle_and_changes_to_it_are_rejected(deployment):
    root = Path(deployment["bundle_root"])
    manifest = verify_bundle(root, deployment["bundle_id"])
    data_path = "shared/installed_physical_calibration.json"
    assert "shared/installed_physical_calibration.py" in manifest["files"]
    assert (root / data_path).read_bytes() == (REPO / "src" / "marvd_mcp" / data_path).read_bytes()
    original = loads((root / data_path).read_bytes())
    original["coordinates"]["axis_transform"][0][0] = -1
    (root / data_path).write_bytes(canonical_bytes(original))
    with pytest.raises(BootstrapMismatch, match="BUNDLE_FILE_MISMATCH"):
        verify_bundle(root, deployment["bundle_id"])


def test_bundle_is_self_contained_and_does_not_provision_state(deployment):
    config = deployment["config"]
    assert not Path(config["state_root"]).exists()
    with pytest.raises(FileNotFoundError):
        read_secret(config)
    manifest = verify_bundle(deployment["bundle_root"], deployment["bundle_id"])
    assert {
        "marvd_mcp_dispatcher.py",
        "marvd_mcp_v3.py",
        "shared/protocol.py",
        "shared/build_qualification.py",
        "ipc_v3.py",
        "state/db.py",
        "state/coordinator.py",
    } <= set(manifest["files"])
    assert manifest["server_bundle_sha256"] == compute_server_bundle_digest(REPO)
    assert manifest["build_source_pair"] == {
        "registry_module_sha256": manifest["files"]["shared/build_qualification.py"],
        "server_bundle_sha256": manifest["server_bundle_sha256"],
    }
    assert deployment["registration_performed"] is False

    # The native runtime manifest imports these fields inside the standalone bundle.
    bundle = Path(deployment["bundle_root"])
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import importlib, sys; sys.path.insert(0, sys.argv[1]); "
            "module = importlib.import_module(sys.argv[2] + '.presets.export_profiles'); "
            "assert module.EXPORT_FIELD_TYPES",
            str(bundle.parent),
            bundle.name,
        ],
        check=True,
    )


def test_existing_version_and_changed_sidecar_are_not_overwritten(deployment, tmp_path):
    original = Path(deployment["wrapper_path"]).read_bytes()
    with pytest.raises(FileExistsError):
        install_plugin_bundle(
            tmp_path / "bundles",
            sidecar_path=deployment["sidecar_path"],
            state_root=deployment["config"]["state_root"],
            artifact_roots=[tmp_path / "new-artifacts"],
            secret_ref=deployment["config"]["secret_ref"],
            source_root=REPO,
        )
    assert Path(deployment["wrapper_path"]).read_bytes() == original


def test_missing_probe_never_creates_a_key(deployment):
    identity = _identity()
    with pytest.raises(FileNotFoundError):
        _probe(deployment, identity)
    assert not Path(deployment["config"]["secret_ref"][5:]).exists()


def test_bootstrap_is_out_of_band_and_detects_wrong_queue_config(deployment, tmp_path):
    identity = _identity()
    receipt = _write_receipt(deployment, identity)
    assert _probe(deployment, identity) == receipt
    assert not Path(receipt["queue_root"]).exists()
    altered = dict(deployment["config"])
    altered["artifact_roots"] = [str(tmp_path / "different-artifacts")]
    Path(deployment["sidecar_path"]).write_bytes(canonical_bytes(altered))
    with pytest.raises(BootstrapMismatch, match="CONFIG_OR_BUNDLE") as error:
        _probe(deployment, identity)
    assert error.value.observed["queue_root"] == receipt["queue_root"]


def test_same_root_wrong_plugin_bytes_and_pid_reuse_block(deployment):
    identity = _identity()
    _write_receipt(deployment, identity)
    wrong = {**identity, "process_created_at": "2026-09-21T01:00:00+00:00"}
    with pytest.raises(BootstrapMismatch, match="INSTANCE_MISMATCH"):
        _probe(deployment, wrong)
    path = Path(deployment["bundle_root"]) / "marvd_mcp_v3.py"
    path.write_bytes(path.read_bytes() + b"\n# changed\n")
    with pytest.raises(BootstrapMismatch, match="BUNDLE_FILE_MISMATCH"):
        _probe(deployment, identity)


def test_probe_signature_and_freshness_are_required(deployment):
    identity = _identity()
    _write_receipt(deployment, identity)
    path = bootstrap_receipt_path(deployment["sidecar_path"], identity["pid"])
    receipt = loads(path.read_bytes())
    receipt["state_root"] = "tampered"
    path.write_bytes(canonical_bytes(receipt))
    with pytest.raises(BootstrapMismatch, match="SIGNATURE_INVALID"):
        _probe(deployment, identity)


def test_environment_never_silently_overrides_sidecar(deployment, tmp_path):
    with pytest.raises(ValueError, match="opt-in"):
        load_bridge_config(
            deployment["sidecar_path"], environ={"MARVD_MCP_STATE": str(tmp_path / "v3")}
        )
    with pytest.raises(ValueError, match="conflicts"):
        load_bridge_config(
            deployment["sidecar_path"],
            allow_development_overrides=True,
            environ={"MARVD_MCP_STATE": str(tmp_path / "v3")},
        )


def test_server_digest_changes_with_server_source_and_is_layout_independent(tmp_path):
    dev = tmp_path / "dev"
    package = dev / "src" / "marvd_mcp"
    package.mkdir(parents=True)
    (package / "engine.py").write_text("VALUE = 1\n")
    original = compute_server_bundle_digest(dev)
    (package / "plugin").mkdir()
    (package / "plugin" / "entry.py").write_text("wheel_resource = True\n")
    assert compute_server_bundle_digest(dev) == original
    (package / "engine.py").write_text("VALUE = 2\n")
    assert compute_server_bundle_digest(dev) != original


def test_packaged_resources_work_without_checkout_guessing(tmp_path, monkeypatch):
    # A resource-tree fixture, not a claim that a clean wheel was built/tested.
    packaged = tmp_path / "wheel" / "marvd_mcp"
    shutil.copytree(REPO / "src" / "marvd_mcp", packaged)
    (packaged / "plugin").mkdir(exist_ok=True)
    for name in ("marvd_mcp_v3.py", "marvd_mcp_dispatcher.py"):
        shutil.copyfile(REPO / "plugin" / name, packaged / "plugin" / name)
    monkeypatch.setattr("marvd_mcp.bundle.importlib.resources.files", lambda name: packaged)
    state = tmp_path / "state" / "v3"
    result = install_plugin_bundle(
        tmp_path / "out",
        sidecar_path=tmp_path / "config" / "bridge-v3.json",
        state_root=state,
        artifact_roots=[tmp_path / "artifacts"],
        secret_ref="file:" + str(state / "secret-v3.bin"),
    )
    verify_bundle(result["bundle_root"], result["bundle_id"])
    assert result["config"]["server_bundle_sha256"] == compute_server_bundle_digest(REPO)


def test_worker_timeout_kills_only_its_child_and_retains_uncertainty(monkeypatch):
    class Child:
        killed = False
        returncode = 0

        def communicate(self, input=None, timeout=None):
            if not self.killed:
                raise subprocess.TimeoutExpired("synthetic-child", timeout)
            return b"", None

        def kill(self):
            self.killed = True

    child = Child()
    commands = []

    def spawn(command, **kwargs):
        commands.append(command)
        return child

    monkeypatch.setattr("marvd_mcp.ui_worker.subprocess.Popen", spawn)
    client = UIWorkerClient(instance=_identity(), timeout=0.1)
    result = client.invoke_dispatcher(str(uuid.uuid4()))
    assert child.killed and len(commands) == 1
    assert commands[0][1:] == ["-m", "marvd_mcp.ui_worker", "--worker"]
    assert result["transport_state"] == "uncertain"
    assert result["effect_state"] == "unknown"
    assert result["reason_code"] == "UI_WORKER_TIMEOUT"
    assert result["action_verified"] is False


def test_worker_rejects_unbound_identity_selector_override_and_authentication_actions():
    with pytest.raises(UIWorkerError, match="BOOTSTRAP_REQUIRED"):
        UIWorkerClient(4123).invoke_dispatcher(str(uuid.uuid4()))
    client = UIWorkerClient(instance=_identity())
    for action, selector in (
        ("click", {"title": "Login"}),
        ("hotkey", {}),
        ("invoke_dispatcher", {"title": "some-other-plugin"}),
    ):
        with pytest.raises(UIWorkerError, match="NOT_APPROVED"):
            client.invoke(action, selector, {"request_id": str(uuid.uuid4())})


@pytest.fixture
def plugin(monkeypatch):
    name = "marvd_mcp._v3_bundle_plugin_test"
    spec = importlib.util.spec_from_file_location(name, REPO / "plugin" / "marvd_mcp_v3.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


def test_measured_solver_requires_exact_process_and_current_cpu_pair(plugin, monkeypatch):
    from types import SimpleNamespace

    from marvd_mcp.simulation_quality import MEASURED_EXECUTABLE

    binding = {
        "postcondition_adapter": "fixed_steps_completed",
        "max_call_steps": 1,
        "simulation_build_qualification": {"executable_sha256": MEASURED_EXECUTABLE},
    }
    operation = {
        "kind": "api",
        "module": "utility_api",
        "function": "Simulate",
        "args": [1],
        "kwargs": {},
    }
    helper = {"V3_EXECUTABLE_IDENTITY": MEASURED_EXECUTABLE}
    with pytest.raises(ValueError, match="SIMULATION_CONTROL_EXECUTABLE_MISMATCH"):
        plugin._prepare_postcondition(operation, binding, {}, helpers={})
    api = SimpleNamespace(GetSimulationQuality=lambda: (0, 1))
    monkeypatch.setattr(plugin, "_native_import", lambda name: api)
    with pytest.raises(ValueError, match="SIMULATION_QUALITY_CPU_SCOPE_REQUIRED"):
        plugin._prepare_postcondition(operation, binding, {}, helpers=helper)
    api.GetSimulationQuality = lambda: (0, 0)
    check = plugin._prepare_postcondition(operation, binding, {}, helpers=helper)
    assert check(True)["observation"]["completed_steps"] == 1
    with pytest.raises(ValueError, match="SIMULATION_STEP_BUDGET_INVALID"):
        plugin._prepare_postcondition(dict(operation, args=[2]), binding, {}, helpers=helper)


def _journal(deployment, *, operation, binding):
    identity = InstanceIdentity.from_mapping(_identity())
    database = StateDatabase(
        Path(deployment["config"]["state_root"]) / "state-v3.sqlite3", clock=time.time
    )
    coordinator = InstanceCoordinator(database)
    actions = PreparedActionStore(database)
    session = str(uuid.uuid4())
    token = coordinator.claim_instance(identity, session, lease_seconds=60)
    prepared = actions.prepare_action(
        instance=identity,
        document_id="synthetic-document",
        session_id=session,
        transaction_id=str(uuid.uuid4()),
        operation=operation,
        outputs=[],
        destination=None,
        plan_sha256="b" * 64,
        config_sha256=compute_config_digest(deployment["config"]),
        contract_sha256=binding["contract_sha256"],
        ttl=60,
    )
    approval = str(uuid.uuid4())
    actions.authorize_action(
        prepared.id,
        action_hash=prepared.action_hash,
        instance=identity,
        document_id="synthetic-document",
        approval_id=approval,
        approval_basis="local_policy",
    )
    assert actions.claim_action(
        prepared.id,
        action_hash=prepared.action_hash,
        approval_id=approval,
        instance=identity,
        document_id="synthetic-document",
    )
    request = prepared.request(
        deadline_at=(datetime.now(UTC) + timedelta(seconds=30)).isoformat(), secret=SECRET
    )
    assert coordinator.register_ready(request, token)
    assert coordinator.transition(
        request["request_id"],
        instance=identity,
        expected="ready",
        state="dispatching",
        owner_token=token,
    )
    paths = QueuePaths(Path(deployment["config"]["state_root"]) / "queue", identity)
    paths.ensure()
    paths.file("inbox", request["request_id"]).write_bytes(canonical_bytes(request))
    return coordinator, identity, request, paths


def test_native_call_uses_real_journal_marker_order_and_is_not_replayed(
    plugin, deployment, monkeypatch
):
    operation = {
        "kind": "api",
        "capability_id": "api.pattern_api.SyntheticRead",
        "module": "pattern_api",
        "function": "SyntheticRead",
        "workflow": None,
        "args": [],
        "kwargs": {},
    }
    binding = {
        "profile_id": "core",
        **{key: operation[key] for key in ("kind", "module", "function", "workflow")},
        "effects": ["scene_read"],
        "return_rule": "GetterValue",
        "contract_sha256": "c" * 64,
        "signature": "SyntheticRead () -> bool",
    }
    coordinator, identity, request, paths = _journal(
        deployment, operation=operation, binding=binding
    )
    calls = []

    def native():
        assert threading.current_thread() is threading.main_thread()
        row = coordinator.get_request(request["request_id"])
        assert row["state"] == "native_started"
        marker = loads(
            paths.file("markers", request["request_id"], ".native_started.json").read_bytes()
        )
        assert validate_marker(marker, request, SECRET)["stage"] == "native_started"
        calls.append(True)
        return False

    monkeypatch.setitem(sys.modules, "pattern_api", types.SimpleNamespace(SyntheticRead=native))
    kwargs = dict(
        config=deployment["config"],
        instance=identity,
        secret=SECRET,
        bindings={operation["capability_id"]: binding},
        helpers={},
        coordinator=coordinator,
    )
    receipt = plugin.dispatch_one(**kwargs)
    result = validate_receipt(receipt, request, SECRET)["operation_result"]
    assert result["result"] is False and result["api_outcome"] == "success"
    assert plugin.dispatch_one(**kwargs) is None
    assert calls == [True]


def test_signed_route_override_is_claimed_but_never_calls_native(plugin, deployment, monkeypatch):
    operation = {
        "kind": "api",
        "capability_id": "api.pattern_api.Approved",
        "module": "pattern_api",
        "function": "NotApproved",
        "workflow": None,
        "args": [],
        "kwargs": {},
    }
    binding = {
        "profile_id": "core",
        "kind": "api",
        "module": "pattern_api",
        "function": "Approved",
        "workflow": None,
        "effects": ["scene_write"],
        "return_rule": "BooleanSuccess",
        "contract_sha256": "c" * 64,
    }
    coordinator, identity, request, paths = _journal(
        deployment, operation=operation, binding=binding
    )
    calls = []
    monkeypatch.setitem(
        sys.modules, "pattern_api", types.SimpleNamespace(NotApproved=lambda: calls.append(1))
    )
    receipt = plugin.dispatch_one(
        config=deployment["config"],
        instance=identity,
        secret=SECRET,
        bindings={operation["capability_id"]: binding},
        helpers={},
        coordinator=coordinator,
    )
    assert receipt["operation_result"]["reason_code"] == "CAPABILITY_ROUTE_MISMATCH"
    assert receipt["operation_result"]["native_started"] is False
    assert not paths.file("markers", request["request_id"], ".native_started.json").exists()
    assert calls == []


def test_legacy_helper_loading_does_not_run_v2_entry_or_use_v2_paths(plugin, deployment):
    helpers = plugin._legacy_helpers(
        REPO / "plugin" / "marvd_mcp_dispatcher.py", deployment["config"]
    )
    assert "main" not in helpers and "_claim_request" not in helpers
    assert helpers["STATE_ROOT"] == Path(deployment["config"]["state_root"])
    assert helpers["SECRET_PATH"].name == "secret-v3.bin"
    assert not helpers["STATE_ROOT"].exists()


def test_void_mutation_requires_readback_and_cannot_claim_completion(plugin):
    request = {"request_id": str(uuid.uuid4()), "operation": {"kind": "api"}}
    result = plugin._evaluate_call(
        request,
        {"effects": ["scene_write"], "return_rule": "VoidReadback"},
        lambda: None,
        None,
        NativeCodec(),
    )
    assert result["api_outcome"] == "unknown"
    assert result["postcondition_state"] == "unavailable"
    assert result["effect_state"] == "unknown"


def test_bootstrap_ticket_has_no_session_nonce_and_main_skips_inbox(
    plugin, deployment, tmp_path, monkeypatch
):
    identity = _identity()
    _write_receipt(deployment, identity)
    registration = tmp_path / "registry.json"
    registration.write_bytes(
        canonical_bytes(
            {
                "plugins": [
                    {
                        "m_PlugInTitle": "MarvD MCP Dispatcher v3",
                        "m_SourceType": "script",
                        "m_SourcePath": deployment["wrapper_path"],
                    }
                ]
            }
        )
    )
    ticket = prepare_bootstrap_trigger(
        deployment["sidecar_path"],
        process=identity,
        wrapper_path=deployment["wrapper_path"],
        bundle_id=deployment["bundle_id"],
        expected_wrapper_sha256=deployment["wrapper_sha256"],
        registration_path=registration,
    )
    assert "plugin_session_nonce" not in ticket["process"]
    monkeypatch.setattr(
        plugin, "__file__", str(Path(deployment["bundle_root"]) / "marvd_mcp_v3.py")
    )
    monkeypatch.setattr(plugin, "observe_process_identity", lambda pid: identity)
    monkeypatch.setitem(
        sys.modules, "utility_api", types.SimpleNamespace(GetCLOVersion=lambda: "fixture-build")
    )

    def unexpected(**kwargs):
        raise AssertionError("Bootstrap-only invocation must not dispatch any inbox")

    monkeypatch.setattr(plugin, "dispatch_one", unexpected)
    assert (
        plugin.main(deployment["sidecar_path"], deployment["bundle_id"], deployment["wrapper_path"])
        is None
    )
    receipt = loads(
        bootstrap_receipt_path(deployment["sidecar_path"], identity["pid"]).read_bytes()
    )
    assert receipt["bootstrap_challenge"] == ticket["challenge"]
    assert receipt["md_build"] == {
        "value": "fixture-build",
        "source": "utility_api.GetCLOVersion",
        "observed": True,
    }
    assert not bootstrap_trigger_path(deployment["sidecar_path"], identity["pid"]).exists()
    assert not Path(receipt["state_database"]).exists()


def test_expired_bootstrap_intent_is_archived_and_the_entry_still_runs(
    plugin, deployment, tmp_path, monkeypatch
):
    """Regression: an expired intent wedged every ticket-free invocation of that instance.

    A click that never landed leaves a signed intent behind; once its expiry passed, no reader may
    consume it and read_bootstrap_trigger refuses it - which used to raise before any dispatch and
    left every later invocation of that instance dead (measured 2026-09-23). The kernel archives
    the expired intent and continues ticket-free; a live intent and every other refusal are
    unchanged.
    """
    identity = _identity()
    _write_receipt(deployment, identity)
    registration = tmp_path / "registry.json"
    registration.write_bytes(
        canonical_bytes(
            {
                "plugins": [
                    {
                        "m_PlugInTitle": "MarvD MCP Dispatcher v3",
                        "m_SourceType": "script",
                        "m_SourcePath": deployment["wrapper_path"],
                    }
                ]
            }
        )
    )
    prepare_bootstrap_trigger(
        deployment["sidecar_path"],
        process=identity,
        wrapper_path=deployment["wrapper_path"],
        bundle_id=deployment["bundle_id"],
        expected_wrapper_sha256=deployment["wrapper_sha256"],
        registration_path=registration,
        lifetime_seconds=0.05,
    )
    trigger = bootstrap_trigger_path(deployment["sidecar_path"], identity["pid"])
    assert trigger.is_file()
    time.sleep(0.2)
    monkeypatch.setattr(
        plugin, "__file__", str(Path(deployment["bundle_root"]) / "marvd_mcp_v3.py")
    )
    monkeypatch.setattr(plugin, "observe_process_identity", lambda pid: identity)
    monkeypatch.setitem(
        sys.modules, "utility_api", types.SimpleNamespace(GetCLOVersion=lambda: "fixture-build")
    )

    def unexpected(**kwargs):
        raise AssertionError("no state database exists, so nothing may be dispatched")

    monkeypatch.setattr(plugin, "dispatch_one_v4", unexpected)
    assert (
        plugin.main(deployment["sidecar_path"], deployment["bundle_id"], deployment["wrapper_path"])
        is None
    )
    assert not trigger.exists(), "the expired intent is archived, never left in place"
    archived = sorted(trigger.parent.glob(trigger.stem + "*.expired-*.json"))
    assert len(archived) == 1
    fault_path = (
        Path(deployment["config"]["state_root"])
        / "kernel-faults"
        / (str(identity["pid"]) + ".json")
    )
    fault = loads(fault_path.read_bytes())
    assert fault["phase"] == "expired_bootstrap_intent_archived"
    assert fault["reason_code"] == "BOOTSTRAP_INTENT_EXPIRED"
    assert fault["detail"]["archived_path"] == str(archived[0])
    # The ticket-free invocation names no challenge: the expired intent was not used as one.
    receipt_path = bootstrap_receipt_path(deployment["sidecar_path"], identity["pid"])
    receipt = loads(receipt_path.read_bytes())
    assert receipt["bootstrap_challenge"] is None


@pytest.mark.parametrize("matched", [True, False])
def test_name_readback_precedes_final_receipt_and_failed_match_keeps_unknown(
    plugin, deployment, monkeypatch, matched
):
    operation = {
        "kind": "api",
        "capability_id": "api.pattern_api.SetPatternPieceName",
        "module": "pattern_api",
        "function": "SetPatternPieceName",
        "workflow": None,
        "args": [0, "new-name"],
        "kwargs": {
            "__marvd_guard_v3": {
                "project_path": str(Path(deployment["bundle_root"]) / "source.zprj"),
                "pattern": {"index": 0, "name": "before", "fabric_index": 0},
            }
        },
    }
    binding = {
        "profile_id": "core",
        **{key: operation[key] for key in ("kind", "module", "function", "workflow")},
        "effects": ["scene_read", "scene_write"],
        "return_rule": "VoidReadback",
        "contract_sha256": "c" * 64,
        "signature": "SetPatternPieceName (_patternIndex: int, _patternName: str) -> None",
        "required_postconditions": ["pattern_name_matches"],
    }
    coordinator, identity, request, paths = _journal(
        deployment, operation=operation, binding=binding
    )
    calls = []

    def setter(index, name):
        assert coordinator.get_request(request["request_id"])["state"] == "native_started"
        calls.append(("set", index, name))

    def getter(index):
        assert calls == [("set", 0, "new-name")]
        assert not paths.file("responses", request["request_id"]).exists()
        calls.append(("read", index))
        return "new-name" if matched else "different"

    monkeypatch.setitem(
        sys.modules,
        "pattern_api",
        types.SimpleNamespace(SetPatternPieceName=setter, GetPatternPieceName=getter),
    )
    helpers = {
        "_scene_snapshot": lambda: {
            "project_path": operation["kwargs"]["__marvd_guard_v3"]["project_path"]
        },
        "_workflow": lambda name, options: [{"index": 0, "name": "before", "fabric_index": 0}],
    }
    receipt = plugin.dispatch_one(
        config=deployment["config"],
        instance=identity,
        secret=SECRET,
        bindings={operation["capability_id"]: binding},
        helpers=helpers,
        coordinator=coordinator,
    )
    result = receipt["operation_result"]
    assert result["postcondition_state"] == ("passed" if matched else "failed")
    assert result["effect_state"] == ("applied" if matched else "unknown")
    assert result["api_outcome"] == ("success" if matched else "unknown")
    assert coordinator.get_request(request["request_id"])["state"] == (
        "responded" if matched else "unknown"
    )


def test_fabric_all_scope_is_rejected_before_mutation(plugin, deployment, monkeypatch):
    operation = {
        "kind": "api",
        "module": "fabric_api",
        "function": "AssignFabricToPattern",
        "workflow": None,
        "args": [1, 0, 2],
        "kwargs": {},
    }
    binding = {"required_postconditions": ["fabric_assignment_matches_scope"]}
    calls = []
    monkeypatch.setitem(
        sys.modules,
        "fabric_api",
        types.SimpleNamespace(GetFabricIndexForPattern=lambda i: calls.append(i)),
    )
    with pytest.raises(ValueError, match="COLORWAY_SCOPE_ADAPTER_REQUIRED"):
        plugin._prepare_postcondition(operation, binding, deployment["config"])
    assert calls == []


@pytest.mark.parametrize(
    "args,kwargs",
    [
        ([True, "x"], {}),
        ([0], {}),
        ([0, "x", 1], {}),
        ([0, "x"], {"_patternIndex": 0}),
        ([0, "x"], {"unexpected": 1}),
    ],
)
def test_signature_type_arity_and_duplicate_arguments_fail_before_native(plugin, args, kwargs):
    operation = {"kind": "api", "function": "SetPatternPieceName", "args": args, "kwargs": kwargs}
    binding = {"signature": "SetPatternPieceName (_patternIndex: int, _patternName: str) -> None"}
    with pytest.raises(ValueError):
        plugin._validate_bound_arguments(operation, binding)


@pytest.mark.parametrize("changed", ["document", "fabric"])
def test_main_thread_guard_rejects_changed_document_or_fabric_before_native(
    plugin, deployment, monkeypatch, changed
):
    from marvd_mcp.shared.codec import digest

    path = str(Path(deployment["bundle_root"]) / "source.zprj")
    catalog = [{"index": 0, "name": "Original fabric"}]
    guard = {
        "project_path": path,
        "pattern": {"index": 0, "name": "Front", "fabric_index": 0},
        "fabric": catalog[0],
        "fabric_catalog_sha256": digest(catalog),
    }
    operation = {
        "kind": "api",
        "capability_id": "api.fabric_api.AssignFabricToPattern",
        "module": "fabric_api",
        "function": "AssignFabricToPattern",
        "workflow": None,
        "args": [0, 0, 1],
        "kwargs": {"__marvd_guard_v3": guard},
    }
    binding = {
        "profile_id": "core",
        **{key: operation[key] for key in ("kind", "module", "function", "workflow")},
        "effects": ["scene_read", "scene_write"],
        "return_rule": "BooleanSuccess",
        "contract_sha256": "c" * 64,
        "signature": (
            "AssignFabricToPattern (_fabricIndex: int, _patternIndex: int, "
            "_assignOption: int) -> bool"
        ),
        "required_postconditions": ["fabric_assignment_matches_scope"],
    }
    coordinator, identity, request, paths = _journal(
        deployment, operation=operation, binding=binding
    )
    calls = []
    monkeypatch.setitem(
        sys.modules,
        "fabric_api",
        types.SimpleNamespace(
            AssignFabricToPattern=lambda *args: calls.append(args) or True,
            GetFabricIndexForPattern=lambda index: 0,
        ),
    )
    helpers = {
        "_scene_snapshot": lambda: {
            "project_path": path + ".different" if changed == "document" else path
        },
        "_workflow": lambda name, options: (
            [{"index": 0, "name": "Front", "fabric_index": 0}]
            if name == "list_patterns"
            else [{"index": 0, "name": "Replacement"}]
        ),
    }
    receipt = plugin.dispatch_one(
        config=deployment["config"],
        instance=identity,
        secret=SECRET,
        bindings={operation["capability_id"]: binding},
        helpers=helpers,
        coordinator=coordinator,
    )
    outcome = receipt["operation_result"]
    assert outcome["reason_code"] == (
        "DOCUMENT_TARGET_STALE" if changed == "document" else "FABRIC_TARGET_STALE"
    )
    assert outcome["api_outcome"] == "not_called" and outcome["effect_state"] == "none"
    assert outcome["native_started"] is False
    assert calls == []
    assert not paths.file("markers", request["request_id"], ".native_started.json").exists()
