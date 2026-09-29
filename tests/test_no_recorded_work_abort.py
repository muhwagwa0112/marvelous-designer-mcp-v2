"""Actual signature/store/InstanceGuard checks with scripted OS/normal-close seams only."""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psutil
import pytest
from test_no_entry_settlement import RefusalHarness

from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.shared.protocol import InstanceIdentity, iso_time, signed
from scripts import native_driver_teardown as cleanup
from scripts import run_native_host_cases as driver
from scripts.native_driver_support import write_attempt

NORMAL_CLOSE = driver._abort_close_owned_main_window


@pytest.fixture
def owned(tmp_path, monkeypatch, request):
    import test_ipc_v4
    import test_no_entry_settlement

    from marvd_mcp.broker.client import BrokerClient
    from marvd_mcp.bundle import install_plugin_bundle
    from marvd_mcp.qualification.host_runner import write_launch_receipt
    from marvd_mcp.shared import bootstrap
    from marvd_mcp.shared.fence import InstanceGuard

    secret = b"no-recorded-work-test-secret-32bytes"
    monkeypatch.setattr(test_ipc_v4, "SECRET", secret)
    monkeypatch.setattr(test_no_entry_settlement, "SECRET", secret)
    mode = getattr(request, "param", {})
    startup = mode.get("startup", False)
    kernel_time = (
        "2026-09-26T12:19:01.661385+00:00" if mode.get("legacy") else iso_time(time.time() - 5)
    )
    launch_time = "2026-09-26T12:19:01.661386+00:00" if mode.get("legacy") else kernel_time
    instance = InstanceIdentity(4242, kernel_time, "a" * 64, str(uuid4()))
    monkeypatch.setattr(test_ipc_v4, "InstanceIdentity", lambda *a: instance)
    run_id = "owned-abort"
    driver.configure(
        driver.DriverConfig(Path(__file__).resolve().parents[1], tmp_path / "native", run_id)
    )
    root, private = driver.NATIVE_ROOT, driver.DEPLOYMENT_DESTINATION
    state = private / "states/test/v3"
    h = RefusalHarness(state)
    bindings = {}
    if startup:
        from marvd_mcp.shared.codec import digest

        for name in ("scene_info", "runtime_manifest", "list_patterns", "list_fabrics"):
            value = {
                "profile_id": "final-candidate",
                "kind": "workflow",
                "module": None,
                "function": None,
                "workflow": name,
                "effects": ["scene_read"],
                "return_rule": "GetterValue",
                "paths": [],
                "required_postconditions": [],
                "runtime_fingerprint": "synthetic",
            }
            value["contract_sha256"] = digest(value)
            bindings["workflow." + name] = value
    if mode.get("inspection"):
        value = {
            "profile_id": "final-candidate",
            "kind": "api",
            "module": "fabric_api",
            "function": "GetFabricInfo",
            "workflow": None,
            "signature": "GetFabricInfo(arg0: int) -> str",
            "return_rule": "GetterValue",
            "effects": ["scene_read"],
            "paths": [],
            "runtime_fingerprint": "synthetic",
            "preconditions": [],
            "required_postconditions": [],
            "source": "https://developer.marvelousdesigner.com/list.html",
            "scope": "fixture preparation and native observation; not sewing qualification",
        }
        value["contract_sha256"] = digest(value)
        bindings["api.fabric_api.GetFabricInfo"] = value
    record = install_plugin_bundle(
        private / "bundles",
        sidecar_path=private / "deployments/test/bridge-v3.json",
        state_root=state,
        artifact_roots=[root / "outputs"],
        secret_ref="file:" + str(state / "secret-v3.bin"),
        source_root=Path(__file__).resolve().parents[1],
        profile_id="final-candidate",
        profile_version=4,
        authority_root=h.authority,
        native_bindings=bindings,
    )
    (state / "secret-v3.bin").write_bytes(secret)
    h.port.config_sha256 = record["config_sha256"]
    session_id = str(uuid4())
    make_request = h.request
    h.request = lambda **kw: signed(
        {**make_request(**kw), "session_id": session_id, "config_sha256": record["config_sha256"]},
        secret,
    )
    if startup:
        from test_ipc_v4 import scripted_result

        from marvd_mcp.native_runtime import NativeSession

        def read_only(request_id, budget):
            with h.port.claim(request_id) as claimed:
                value = {
                    **scripted_result(request_id),
                    "effect_state": "none",
                    "postcondition_state": "not_applicable",
                    "evidence_origin": "md_native",
                }
                h.port.write_receipt(claimed, value)

        h.client.trigger = read_only
        session = object.__new__(NativeSession)
        session.instance, session.bridge = instance, SimpleNamespace(database=h.database)
        for capability, binding in bindings.items():
            if binding["kind"] != "workflow":
                continue
            name = binding["workflow"]
            command = signed(
                {
                    **h.request(),
                    "operation": {
                        "kind": "workflow",
                        "module": None,
                        "function": None,
                        "workflow": name,
                        "capability_id": capability,
                        "args": [],
                        "kwargs": {"details": True} if name == "list_patterns" else {},
                    },
                    "contract_sha256": binding["contract_sha256"],
                },
                secret,
            )
            h.port.contract_sha256 = binding["contract_sha256"]
            fields = {"job_id": h.job_id, "step_id": capability, "permit_id": str(uuid4())}
            result = h.publish(command, fence_fields=fields)
            h.results[command["request_id"]] = result
            session._reconcile_v4(h.ownership, command, result, dispatcher=h.client, **fields)
        h.store.transition(
            h.job_id, "completed", result={"status": "ok", "reads": list(h.results.values())}
        )
    else:
        for _ in range(4):
            h.reject(old_projection=True)
        h.fail_job()
        h.repair()  # Original narrow settlement: idle, but document trust stays recovery_required.
    if mode.get("inspection"):
        if mode.get("epoch_chain"):
            h.broker_id = str(uuid4())
            h.client.broker_id, h.client.epoch = h.broker_id, 2
            session_id = str(uuid4())
            h.ownership.claim_leadership(instance.key, broker_instance_id=h.broker_id, epoch=2)
        fixture_job = h.store.submit("qualification.fixture", {"action": "create"})["job_id"]
        h.store.claim_next()
        sequence = [
            "workflow." + name
            for name in (
                "runtime_manifest",
                "scene_info",
                "list_patterns",
                "list_fabrics",
                "scene_info",
                "list_patterns",
                "list_fabrics",
            )
        ] + ["api.fabric_api.GetFabricInfo"]
        for capability in sequence:
            binding = bindings[capability]
            operation = {key: binding[key] for key in ("kind", "module", "function", "workflow")}
            operation.update(
                capability_id=capability,
                args=[0] if binding["kind"] == "api" else [],
                kwargs={"details": True} if binding["workflow"] == "list_patterns" else {},
            )
            command = signed(
                {
                    **h.request(),
                    "operation": operation,
                    "contract_sha256": binding["contract_sha256"],
                },
                secret,
            )
            h.port.contract_sha256 = binding["contract_sha256"]
            fields = {"job_id": fixture_job, "step_id": capability, "permit_id": str(uuid4())}
            result = h.publish(command, fence_fields=fields)
            h.results[command["request_id"]] = result
            session._reconcile_v4(h.ownership, command, result, dispatcher=h.client, **fields)
        h.store.transition(
            fixture_job, "unknown", result={"reason_code": "CONTRACT_RUNTIME_FINGERPRINT_MISMATCH"}
        )
        h.fixture_job = fixture_job
    settings = tmp_path / "pluginSettings.json"
    settings.write_text(
        json.dumps(
            {"plugins": [{"m_PlugInTitle": "MarvD MCP Candidate CDWO", "m_SourcePath": "old.py"}]}
        )
    )
    registration = driver._register_entry(
        bundle_root=Path(record["bundle_root"]),
        wrapper_path=Path(record["wrapper_path"]),
        settings_path=settings,
        anchor=private / "deployments/test",
        title=record["plugin_title"],
        record=record,
    )
    install = {
        **record,
        "state_root": str(state),
        "authority_root": h.authority,
        "registration": registration,
        "deployment_path": str(private / "deployments/test/deployment.json"),
    }
    identity_source = (
        {"creation_time_source": "kernel32_GetProcessTimes"}
        if startup and not mode.get("legacy")
        else {}
    )
    launch_receipt = write_launch_receipt(
        pid=instance.pid,
        creation_time=launch_time,
        exe_sha256=instance.executable_identity,
        candidate_id="original-candidate",
        root=root / "candidate",
        **identity_source,
    )
    launch = {
        "status": "owned",
        "pid": instance.pid,
        "launcher_pid": instance.pid,
        "creation_time": launch_time,
        "md_exe_sha256": instance.executable_identity,
        **identity_source,
        "candidate_id": "original-candidate",
        "receipt_id": launch_receipt["receipt_id"],
        "launch_receipt_path": launch_receipt["receipt_path"],
    }
    write_attempt(root, run_id, "preflight", {"status": "clean", "instances": []})
    write_attempt(root, run_id, "launch", launch)
    write_attempt(root, run_id, "install", install)
    write_attempt(
        root,
        run_id,
        "bootstrap",
        {
            "status": "ready",
            "owner_hwnd": 77,
            "probe": {
                "verified": True,
                "bundle_id": record["bundle_id"],
                "instance": instance.to_dict(),
            },
            "reply": {
                "window_evidence": {
                    "owner_hwnd": 77,
                    "owner_candidates": [77],
                    "owner_selection": "single_top_level_window",
                    "action": "bootstrap",
                    "plugin_title": record["plugin_title"],
                }
            },
        },
    )
    bootstrap.write_bootstrap_receipt(
        install["sidecar_path"],
        config=record["config"],
        instance=instance.to_dict(),
        wrapper_path=record["wrapper_path"],
        bundle_id=record["bundle_id"],
        md_build="synthetic",
        secret=secret,
    )
    broker = {
        "pid": 4343,
        "instance_id": h.broker_id,
        "epoch": 1,
        "root": h.authority,
        "nonce": "test-nonce",
    }
    write_attempt(
        root,
        run_id,
        "read",
        {"status": "completed" if startup else "stopped", "broker": broker, "job_id": h.job_id},
    )
    states = {"md_alive": True, "broker_alive": True, "prompt": False}
    calls, guards = [], []
    original_guard = InstanceGuard.for_instance

    def guard_factory(*args, **kwargs):
        guard = original_guard(*args, **kwargs)
        guards.append(guard)
        return guard

    monkeypatch.setattr(InstanceGuard, "for_instance", guard_factory)
    monkeypatch.setattr(bootstrap, "observe_process_identity", lambda pid: instance.to_dict())
    monkeypatch.setattr(
        psutil,
        "pid_exists",
        lambda pid: states["md_alive"] if pid == instance.pid else states["broker_alive"],
    )
    monkeypatch.setattr(
        BrokerClient, "live", lambda self, **kw: broker if states["broker_alive"] else None
    )
    monkeypatch.setattr(
        BrokerClient, "descriptor", lambda self: broker if states["broker_alive"] else None
    )

    def control(self, op, args=None, **kwargs):
        assert op == "shutdown" and self.root.resolve() == Path(h.authority).resolve()
        assert self.expected == broker and guards[-1].held
        calls.append("bound_broker_shutdown")
        states["broker_alive"] = False
        return {"status": "stopping"}

    monkeypatch.setattr(BrokerClient, "request", control)

    class Process:
        def __init__(self, pid):
            assert pid == instance.pid

        def create_time(self):
            # Exact float captured in the readonly real-host diagnosis, not a tolerated delta.
            return (
                float.fromhex("0x1.aadee0d6a5424p+30")
                if mode.get("legacy")
                else datetime.fromisoformat(launch_time).timestamp()
            )

        def wait(self, timeout):
            assert guards[-1].held
            if states["prompt"]:
                raise psutil.TimeoutExpired(timeout, instance.pid)
            states["md_alive"] = False
            return 0

        def kill(self):
            pytest.fail("force kill forbidden")

        def terminate(self):
            pytest.fail("termination forbidden")

    monkeypatch.setattr(psutil, "Process", Process)

    def normal_close(observed):
        assert guards[-1].held and observed["_abort_main_hwnd"] == 77
        assert observed["pid"] == instance.pid
        calls.append("normal_WM_CLOSE")
        return 77

    monkeypatch.setattr(driver, "_abort_close_owned_main_window", normal_close)
    return SimpleNamespace(
        h=h,
        root=root,
        run_id=run_id,
        private=private,
        settings=settings,
        install=install,
        states=states,
        calls=calls,
        guards=guards,
        launch=launch,
        secret=secret,
        instance=instance,
        service=broker,
    )


def abort(owned):
    return cleanup.abort_no_recorded_work(
        run_root=owned.root,
        run_id=owned.run_id,
        dispatcher=owned.h.client,
        ownership=owned.h.ownership,
    )


def rollback(owned):
    return cleanup.rollback_aborted_no_recorded_work(
        run_root=owned.root,
        run_id=owned.run_id,
        dispatcher=owned.h.client,
        ownership=owned.h.ownership,
        private_root=owned.private,
        settings_path=owned.settings,
    )


def test_generic_guard_still_rejects_recovery_required(owned):
    with pytest.raises(ValueError, match="NATIVE_OWNERSHIP_EXECUTING_OR_UNKNOWN"):
        cleanup.settled_scope(owned.instance, owned.h.database.path, owned.h.store.path)
    assert not owned.calls


def test_abort_holds_one_real_guard_through_shutdown_proof_and_normal_close(owned):
    job = owned.h.store.status(owned.h.job_id)
    owner = owned.h.ownership.state(owned.instance.key)
    original_settings = owned.settings.read_bytes()
    result = abort(owned)
    assert result["status"] == "aborted_no_recorded_work", result
    assert owned.calls == ["bound_broker_shutdown", "normal_WM_CLOSE"]
    assert len(owned.guards) == 1 and not owned.guards[0].held
    assert result["proof"]["document_trust"] == "recovery_required"
    assert result["proof"]["recovery_code"] and result["registration_retained"] is True
    assert owned.h.store.status(owned.h.job_id) == job
    assert owned.h.ownership.state(owned.instance.key) == owner
    assert owned.settings.read_bytes() == original_settings
    restored = rollback(owned)
    assert restored["status"] == "rolled_back", restored
    assert len(owned.guards) == 2 and not owned.guards[-1].held
    assert json.loads(owned.settings.read_bytes())["plugins"] == [
        {"m_PlugInTitle": "MarvD MCP Candidate CDWO", "m_SourcePath": "old.py"}
    ]
    assert (
        owned.h.store.status(owned.h.job_id) == job
        and owned.h.ownership.state(owned.instance.key) == owner
    )


@pytest.mark.parametrize(
    "bad",
    [
        "unsigned",
        "started",
        "async",
        "unknown",
        "other_nonce",
        "other_session",
        "pending_job",
        "legacy",
    ],
)
def test_abort_rejects_any_non_noentry_or_foreign_or_pending_history(owned, bad):
    h = owned.h
    request_id = next(iter(h.results))
    if bad in {"unsigned", "started", "async", "unknown"}:

        def change(receipt):
            if bad == "unsigned":
                receipt["signature"] = "0" * 64
            elif bad == "started":
                receipt.update(
                    native_entry_state="returned",
                    api_outcome="success",
                    effect_state="applied",
                    postcondition_state="passed",
                )
                receipt["operation_result"].update(
                    native_started=True,
                    api_outcome="success",
                    effect_state="applied",
                    postcondition_state="passed",
                    evidence_origin="scripted",
                )
            elif bad == "async":
                receipt["return_kind"] = "starts_async_job"
            else:
                receipt["effect_state"] = receipt["operation_result"]["effect_state"] = "unknown"

        h.mutate_receipt(request_id, change, resign=bad != "unsigned")
        if bad == "started":
            with h.database.transaction() as db:
                db.execute(
                    "UPDATE receipts_v4 SET native_entry_state='returned' WHERE request_id=?",
                    (request_id,),
                )
    elif bad in {"other_nonce", "other_session"}:
        with h.database.transaction() as db:
            if bad == "other_nonce":
                db.execute(
                    "UPDATE commands_v4 SET plugin_nonce=? WHERE request_id=?",
                    (str(uuid4()), request_id),
                )
            else:
                db.execute(
                    "INSERT INTO writers(instance_key,identity,owner_token,session_id,claimed_at,"
                    "lease_until) VALUES(?,?,?,?,?,?)",
                    (
                        owned.instance.key,
                        canonical_bytes(owned.instance.to_dict()),
                        str(uuid4()),
                        str(uuid4()),
                        time.time(),
                        time.time() + 60,
                    ),
                )
    elif bad == "pending_job":
        h.store.submit("domain.read", {})
    else:
        with h.database.transaction() as db:
            db.execute(
                "INSERT INTO requests(id,instance_key,owner_token,prepared_action_id,payload,"
                "state,updated_at) VALUES(?,?,?,?,?,'cancelled',?)",
                (str(uuid4()), owned.instance.key, str(uuid4()), str(uuid4()), b'{}', time.time()),
            )
    before = owned.settings.read_bytes()
    result = abort(owned)
    assert result["status"] == "residual", result
    if bad == "started":
        assert result["reason_code"] == "ABORT_RECORDED_SDK_OR_UNCERTAIN_WORK"
    assert not owned.calls and owned.states["md_alive"] and owned.settings.read_bytes() == before


def test_unsigned_bootstrap_and_reused_process_never_authorize_close(owned, monkeypatch):
    from marvd_mcp.shared import bootstrap

    monkeypatch.setattr(
        bootstrap,
        "observe_process_identity",
        lambda pid: {**owned.instance.to_dict(), "process_created_at": "reused"},
    )
    assert abort(owned)["reason_code"] == "MD_PROCESS_IDENTITY_MISMATCH"
    monkeypatch.setattr(bootstrap, "observe_process_identity", lambda pid: owned.instance.to_dict())
    path = bootstrap.bootstrap_receipt_path(owned.install["sidecar_path"], owned.instance.pid)
    data = json.loads(path.read_bytes())
    data["signature"] = "0" * 64
    path.write_bytes(canonical_bytes(data))
    assert abort(owned)["reason_code"] == "ABORT_BOOTSTRAP_SIGNATURE_INVALID"
    assert not owned.calls


def test_prompt_timeout_preserves_process_registration_and_blocks_rollback(owned):
    owned.states["prompt"] = True
    before = owned.settings.read_bytes()
    result = abort(owned)
    assert (
        result["status"] == "residual"
        and result["reason_code"] == "ABORT_PROMPT_OR_PROCESS_DID_NOT_EXIT"
    )
    assert owned.states["md_alive"] and owned.settings.read_bytes() == before
    assert rollback(owned)["status"] == "residual"
    assert owned.settings.read_bytes() == before


def test_rollback_rechecks_proof_and_refuses_new_pending_job(owned):
    assert abort(owned)["status"] == "aborted_no_recorded_work"
    before = owned.settings.read_bytes()
    owned.h.store.submit("domain.read", {"new": "pending"})
    result = rollback(owned)
    assert result["status"] == "residual" and result["reason_code"] == "ABORT_JOBS_NOT_QUIESCENT"
    assert owned.settings.read_bytes() == before


def test_proof_is_rechecked_after_shutdown_before_close(owned, monkeypatch):
    shutdown = cleanup.shutdown_run_broker

    def race(*args):
        result = shutdown(*args)
        owned.h.store.submit("domain.read", {"raced": True})
        return result

    monkeypatch.setattr(cleanup, "shutdown_run_broker", race)
    result = abort(owned)
    assert result["status"] == "residual" and result["reason_code"] == "ABORT_JOBS_NOT_QUIESCENT"
    assert owned.calls == ["bound_broker_shutdown"] and owned.states["md_alive"]


@pytest.mark.parametrize("window_state", ["clear", "disabled", "dialog"])
def test_actual_normal_close_callback_never_saves_discards_or_closes_prompt(
    owned, monkeypatch, window_state
):
    import win32con
    import win32gui
    import win32process

    messages = []
    monkeypatch.setattr(win32gui, "IsWindow", lambda hwnd: True)
    monkeypatch.setattr(win32gui, "IsWindowVisible", lambda hwnd: True)
    monkeypatch.setattr(win32gui, "IsWindowEnabled", lambda hwnd: window_state != "disabled")
    monkeypatch.setattr(win32gui, "GetWindow", lambda hwnd, kind: 0 if hwnd == 77 else 77)
    monkeypatch.setattr(win32gui, "GetAncestor", lambda hwnd, kind: hwnd)
    monkeypatch.setattr(
        win32gui, "GetClassName", lambda hwnd: "#32770" if hwnd == 88 else "OwnedMain"
    )
    monkeypatch.setattr(
        win32process, "GetWindowThreadProcessId", lambda hwnd: (1, owned.instance.pid)
    )

    def enumerate_windows(callback, arg):
        callback(77, arg)
        if window_state == "dialog":
            callback(88, arg)

    monkeypatch.setattr(win32gui, "EnumWindows", enumerate_windows)
    monkeypatch.setattr(win32gui, "PostMessage", lambda *args: messages.append(args))
    launch = {**owned.launch, "_abort_main_hwnd": 77}
    if window_state == "clear":
        assert NORMAL_CLOSE(launch) == 77
        assert messages == [(77, win32con.WM_CLOSE, 0, 0)]
    else:
        with pytest.raises(ValueError, match="ABORT_"):
            NORMAL_CLOSE(launch)
        assert not messages


@pytest.mark.parametrize("service_changed", [False, True])
def test_service_descriptor_is_independent_of_authenticated_publisher(owned, service_changed):
    publisher = (owned.h.client.broker_id, owned.h.client.epoch)
    owned.service.update(instance_id=str(uuid4()), epoch=42)
    write_attempt(
        owned.root, owned.run_id, "read", {"status": "stopped", "broker": dict(owned.service)}
    )
    if service_changed:
        owned.service["instance_id"] = str(uuid4())
    result = abort(owned)
    assert (owned.h.client.broker_id, owned.h.client.epoch) == publisher
    if service_changed:
        assert result["status"] == "residual" and result["reason_code"] == "BROKER_NOT_OWNED_BY_RUN"
        assert owned.calls == [] and owned.states["md_alive"] and owned.states["broker_alive"]
    else:
        assert result["status"] == "aborted_no_recorded_work", result
        assert owned.calls == ["bound_broker_shutdown", "normal_WM_CLOSE"]
        assert result["proof"]["broker_instance_id"] == publisher[0]
        assert result["proof"]["broker_epoch"] == publisher[1] != owned.service["epoch"]


def test_stale_outer_bootstrap_hwnd_uses_verified_worker_root_with_fresh_os_guards(
    owned, monkeypatch
):
    import win32con
    import win32gui
    import win32process

    outer, actual = 788346, 1574720
    record = {
        "status": "ready",
        "owner_hwnd": outer,
        "probe": {
            "verified": True,
            "bundle_id": owned.install["bundle_id"],
            "instance": owned.instance.to_dict(),
        },
        "reply": {
            "window_evidence": {
                "action": "bootstrap",
                "plugin_title": owned.install["plugin_title"],
                "owner_hwnd": actual,
                "owner_candidates": [actual],
                "owner_selection": "single_top_level_window",
            }
        },
    }
    path = write_attempt(owned.root, owned.run_id, "bootstrap", record)
    original = path.read_bytes()
    seen = []
    monkeypatch.setattr(driver, "_abort_close_owned_main_window", NORMAL_CLOSE)
    monkeypatch.setattr(win32gui, "IsWindow", lambda hwnd: seen.append(hwnd) or hwnd == actual)
    monkeypatch.setattr(win32gui, "IsWindowVisible", lambda hwnd: hwnd == actual)
    monkeypatch.setattr(win32gui, "IsWindowEnabled", lambda hwnd: hwnd == actual)
    monkeypatch.setattr(win32gui, "GetWindow", lambda hwnd, kind: 0)
    monkeypatch.setattr(win32gui, "GetAncestor", lambda hwnd, kind: actual if hwnd == actual else 0)
    monkeypatch.setattr(
        win32process,
        "GetWindowThreadProcessId",
        lambda hwnd: (1, owned.instance.pid) if hwnd == actual else (0, 0),
    )
    monkeypatch.setattr(win32gui, "EnumWindows", lambda callback, arg: callback(actual, arg))

    def post(hwnd, message, wparam, lparam):
        assert owned.guards[-1].held
        assert (hwnd, message, wparam, lparam) == (actual, win32con.WM_CLOSE, 0, 0)
        owned.calls.append("normal_WM_CLOSE")

    monkeypatch.setattr(win32gui, "PostMessage", post)
    result = abort(owned)
    assert result["status"] == "aborted_no_recorded_work", result
    assert result["md"]["wm_close_hwnd"] == actual and seen == [actual]
    assert owned.calls == ["bound_broker_shutdown", "normal_WM_CLOSE"]
    assert path.read_bytes() == original  # Historical outer HWND is preserved as evidence.


def test_missing_or_ambiguous_worker_owner_never_falls_back_to_outer(owned):
    for malformed in (
        {"owner_candidates": [1574720]},
        {"owner_hwnd": 1574720, "owner_candidates": [1574720, 1574721]},
    ):
        write_attempt(
            owned.root,
            owned.run_id,
            "bootstrap",
            {
                "status": "ready",
                "owner_hwnd": 77,
                "probe": {
                    "verified": True,
                    "bundle_id": owned.install["bundle_id"],
                    "instance": owned.instance.to_dict(),
                },
                "reply": {
                    "window_evidence": {
                        "action": "bootstrap",
                        "plugin_title": owned.install["plugin_title"],
                        "owner_selection": "single_top_level_window",
                        **malformed,
                    }
                },
            },
        )
        result = abort(owned)
        assert result["status"] == "residual"
        assert result["reason_code"] in {
            "ABORT_WORKER_OWNER_SHAPE_INVALID",
            "ABORT_WORKER_OWNER_AMBIGUOUS",
        }
        assert not owned.calls and owned.states["md_alive"] and owned.states["broker_alive"]
