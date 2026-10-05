"""Offline actual acquisition/client paths with synthetic OS/pipe observations; no service spawn."""

import json
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp.broker import client as broker_client
from marvd_mcp.broker import wmi_launch
from marvd_mcp.shared import bootstrap
from scripts import native_driver_broker as acquisition
from scripts.native_driver_support import latest_attempt, write_attempt

SYNTHETIC_SID = "S-1-5-21-0-0-0-1001"
WMI_PROVIDER_PID = 777


@pytest.fixture
def scope(tmp_path, monkeypatch):
    for key in ("MARVD_BROKER_ROOT", broker_client.EXPECTED_SERVICE_ENV):
        monkeypatch.delenv(key, raising=False)
    run, authority, run_id = tmp_path / "run", tmp_path / "authority", "future-run"
    write_attempt(
        run,
        run_id,
        "install",
        {
            "status": "installed",
            "authority_root": str(authority),
            "deployment_path": str(tmp_path / "deployment.json"),
        },
    )
    state = {
        "live": None,
        "descriptor": None,
        "starts": [],
        "alive": set(),
        "identities": {},
        "parents": {},
        "commands": {},
        "validated": [],
    }
    expected = {
        "launcher": {"path": str(Path(sys.executable).resolve()), "sha256": "a" * 64},
        "base": {
            "path": str(Path(getattr(sys, "_base_executable", sys.executable)).resolve()),
            "sha256": "b" * 64,
        },
    }
    monkeypatch.setattr(acquisition, "_expected_interpreters", lambda: expected)

    def observe(pid):
        return dict(state["identities"][pid])

    def detail(pid):
        if pid not in state["alive"]:
            raise OSError("offline process unavailable")
        return {
            "process": observe(pid),
            "parent_pid": state["parents"][pid],
            "command_line": list(state["commands"][pid]),
        }

    monkeypatch.setattr(acquisition, "_process_detail", detail)
    monkeypatch.setattr(acquisition, "observe_process_identity", observe)
    monkeypatch.setattr(bootstrap, "observe_process_identity", observe)
    monkeypatch.setattr(acquisition, "pid_alive", lambda pid: pid in state["alive"])
    monkeypatch.setattr(broker_client, "broker_ready", lambda *a, **k: state["live"])
    monkeypatch.setattr(broker_client, "read_descriptor", lambda *a: state["descriptor"])

    def spawn(root, executable, env, *, timeout):
        # Offline stand-in for the single local WMI Win32_Process.Create (broker.wmi_launch);
        # the env is what client.launch_broker built, so env assertions still cover that seam.
        command = [
            str(Path(executable).resolve()),
            "-m",
            "marvd_mcp.cli",
            "--root",
            str(root),
            "broker-serve",
            "--expected-user-sid",
            SYNTHETIC_SID,
            "--expected-session-id",
            "1",
        ]
        state["starts"].append((command, {"env": dict(env), "timeout": timeout}))
        pid = 4000 + len(state["starts"])
        created = datetime(2026, 9, 26, 13, 26, 58, 97444, tzinfo=UTC) + timedelta(
            seconds=len(state["starts"]) - 1
        )
        state["identities"][pid] = {
            "pid": pid,
            "process_created_at": created.isoformat(),
            "executable_identity": "a" * 64,
            "executable_path": sys.executable,
        }
        # Win32_Process.Create parents the new process to the WMI provider host, not the caller.
        state["parents"][pid] = WMI_PROVIDER_PID
        state["commands"][pid] = list(command)
        state["alive"].add(pid)
        state["live"] = state["descriptor"] = {
            "pid": pid,
            "root": str(authority),
            "instance_id": str(uuid.uuid4()),
            "epoch": len(state["starts"]),
            "nonce": "DO_NOT_RECORD_NONCE",
            "schema_version": 1,
            "pipe": "synthetic-pipe",
        }
        return {
            "pid": pid,
            "creation_flags": "wmi_breakaway",
            "command": command,
            "cwd": str(root),
            "launcher_pid": os.getpid(),
            "launch_method": "local_wmi",
            "spawned": True,
            "sid": SYNTHETIC_SID,
            "session_id": 1,
            "process_identity": dict(state["identities"][pid]),
            "environment": {key: env.get(key) for key in ("MARVD_BROKER_ROOT", "PYTHONPATH")},
        }

    def validate_ready(descriptor, launched):
        state["validated"].append((descriptor["pid"], launched["pid"]))

    monkeypatch.setattr(wmi_launch, "launch_fixed_broker", spawn)
    monkeypatch.setattr(wmi_launch, "validate_ready_service", validate_ready)
    monkeypatch.setattr(
        broker_client.BrokerClient,
        "shutdown",
        lambda *a, **k: pytest.fail("no shutdown authorized"),
    )
    return SimpleNamespace(
        run=run,
        authority=authority,
        run_id=run_id,
        state=state,
        owner=acquisition.ServiceAcquisition(run, run_id),
    )


def test_fresh_caller_without_env_reuses_original_service_without_restart(scope, monkeypatch):
    first = scope.owner.ensure()
    original = (scope.run / first["acquisition_ref"]["path"]).read_bytes()
    monkeypatch.delenv("MARVD_BROKER_ROOT")
    monkeypatch.delenv(broker_client.EXPECTED_SERVICE_ENV)
    second = acquisition.ServiceAcquisition(scope.run, scope.run_id).ensure()
    assert second["previous_env"] is None and second["mode"] == "reused"
    assert second["stopped_stale"] is None and len(scope.state["starts"]) == 1
    assert second["acquisition_ref"] == first["acquisition_ref"]
    assert (scope.run / first["acquisition_ref"]["path"]).read_bytes() == original
    assert scope.state["starts"][0][1]["env"]["MARVD_BROKER_ROOT"] == str(scope.authority)
    assert "DO_NOT_RECORD_NONCE" not in original.decode()


@pytest.mark.parametrize("ready", [True, False])
def test_unrecorded_foreign_service_or_descriptor_is_protected(scope, ready):
    foreign = {
        "pid": 16748,
        "root": str(scope.authority),
        "epoch": 2,
        "instance_id": str(uuid.uuid4()),
    }
    scope.state["descriptor"] = foreign
    scope.state["live"] = foreign if ready else None
    scope.state["alive"].add(16748)
    with pytest.raises(ValueError, match="BROKER_UNRECORDED"):
        scope.owner.ensure()
    assert scope.state["starts"] == []
    assert not (scope.run / "stages/broker-service-acquired").exists()


def test_failure_after_start_preserves_original_owner_before_job_can_fail(scope, monkeypatch):
    from test_final_native_driver import load_driver

    monkeypatch.setitem(sys.modules, "native_driver_broker", acquisition)
    driver = load_driver()
    monkeypatch.setattr(driver, "NATIVE_ROOT", scope.run)
    monkeypatch.setattr(driver, "CONFIG", SimpleNamespace(run_id=scope.run_id, deployment=None))
    monkeypatch.setattr(driver, "_launch", lambda: {"pid": 999})

    def fail_before_job(pid):
        assert scope.owner.recorded() is not None
        raise RuntimeError("offline pre-submit failure")

    monkeypatch.setattr(driver, "_focus_window", fail_before_job)
    with pytest.raises(RuntimeError, match="offline pre-submit failure"):
        driver._submit("domain.plan", {})
    recorded = scope.owner.recorded()
    owners = scope.owner.cleanup_owners()
    assert owners[0]["broker_acquisition_ref"] == recorded["acquisition_ref"]
    assert owners[0]["broker_launch_ref"] == recorded["launch_ref"]
    assert owners[0]["pid"] == 4001
    assert "stages/broker-service-acquired" in recorded["acquisition_ref"]["path"]
    assert (
        driver._READ_DEPENDENCIES[recorded["acquisition_ref"]["path"]]["stage"]
        == "broker-service-acquired"
    )


def test_spawn_receipt_survives_identity_observation_failure_without_second_spawn(
    scope, monkeypatch
):
    def unavailable(pid):
        raise OSError("offline identity unavailable")

    monkeypatch.setattr(acquisition, "observe_process_identity", unavailable)
    with pytest.raises(OSError, match="offline identity unavailable"):
        scope.owner.ensure()
    record = json.loads(
        latest_attempt(scope.run, scope.run_id, "broker-service-launch").read_text()
    )
    assert record["launched"]["pid"] == 4001 and record["role"] == "broker_service_launch"
    assert len(scope.state["starts"]) == 1
    assert scope.owner.recorded() is None


@pytest.mark.parametrize("changed", ["creation", "epoch", "root"])
def test_recorded_identity_mismatch_never_restarts(scope, changed):
    scope.owner.ensure()
    if changed == "creation":
        scope.state["identities"][4001]["process_created_at"] = "different"
    elif changed == "epoch":
        scope.state["live"]["epoch"] += 1
    else:
        scope.state["live"]["root"] += "-foreign"
    with pytest.raises(broker_client.BrokerUnavailable, match="changed"):
        scope.owner.ensure()
    assert len(scope.state["starts"]) == 1


def test_dead_owned_service_restart_has_new_immutable_acquisition(scope):
    first = scope.owner.ensure()
    original = (scope.run / first["acquisition_ref"]["path"]).read_bytes()
    scope.state["live"] = None
    scope.state["alive"].clear()
    second = scope.owner.ensure()
    assert second["service"]["pid"] == 4002 and second["service"]["epoch"] == 2
    assert second["acquisition_ref"] != first["acquisition_ref"]
    assert (scope.run / first["acquisition_ref"]["path"]).read_bytes() == original
    assert len(scope.state["starts"]) == 2


def test_original_spawn_ref_tamper_refuses(scope):
    first = scope.owner.ensure()
    (scope.run / first["launch_ref"]["path"]).write_text('{}')
    with pytest.raises(ValueError, match="REFERENCE_CHANGED"):
        scope.owner.ensure()
    assert len(scope.state["starts"]) == 1


def test_wmi_launch_is_acquired_although_its_parent_is_the_provider_host(scope):
    acquired = scope.owner.ensure()
    original = scope.owner.recorded()
    assert acquired["mode"] == "created" and acquired["process"]["pid"] == 4001
    assert original["lineage"]["launcher"]["parent_pid"] == WMI_PROVIDER_PID != os.getpid()


@pytest.mark.parametrize(
    "tamper,code",
    [
        (lambda launched: launched.update(process_identity=None), "PARENT_MISMATCH"),
        (lambda launched: launched.update(sid="S-1-5-21-0-0-0-9999"), "LAUNCH_IDENTITY_MISMATCH"),
        (lambda launched: launched.update(session_id="1"), "LAUNCH_IDENTITY_MISMATCH"),
    ],
)
def test_wmi_launch_requires_verified_identity_and_recorded_caller(
    scope, monkeypatch, tamper, code
):
    launch = wmi_launch.launch_fixed_broker

    def spawn(*args, **kwargs):
        launched = launch(*args, **kwargs)
        tamper(launched)
        return launched

    monkeypatch.setattr(wmi_launch, "launch_fixed_broker", spawn)
    with pytest.raises(ValueError, match=code):
        scope.owner.ensure()
    assert len(scope.state["starts"]) == 1


def test_publisher_identity_and_later_read_receipts_do_not_grant_service_ownership(scope):
    write_attempt(
        scope.run,
        scope.run_id,
        "publisher-launch",
        {"role": "native_fence_publisher", "pid": 999, "publisher_instance_id": str(uuid.uuid4())},
    )
    write_attempt(
        scope.run,
        scope.run_id,
        "read",
        {"broker": {"pid": 888, "instance_id": str(uuid.uuid4()), "epoch": 1}},
    )
    assert scope.owner.cleanup_owners() == []
    service = scope.owner.ensure()
    assert scope.owner.cleanup_owners()[0]["pid"] == service["service"]["pid"] != 999


def test_pinned_submission_cannot_autostart_or_switch_to_new_service(scope, monkeypatch):
    scope.owner.ensure()
    client = broker_client.BrokerClient(scope.authority)
    sent = []
    monkeypatch.setattr(broker_client, "call", lambda *a, **k: sent.append(a) or {"status": "ok"})
    assert client.submit("domain.read", {})["status"] == "ok"
    scope.state["live"] = {**scope.state["live"], "instance_id": str(uuid.uuid4())}
    with pytest.raises(broker_client.BrokerUnavailable, match="identity_changed"):
        client.submit("domain.read", {})
    scope.state["live"] = scope.state["descriptor"] = None
    with pytest.raises(broker_client.BrokerUnavailable, match="owned_service_not_ready"):
        client.ensure(autostart=True)
    assert len(sent) == 1 and len(scope.state["starts"]) == 1


def test_child_launch_does_not_inherit_previous_service_pin(scope, monkeypatch):
    scope.owner.ensure()
    old_pin = os.environ[broker_client.EXPECTED_SERVICE_ENV]
    scope.state["live"] = scope.state["descriptor"] = None
    scope.state["alive"].clear()
    scope.owner.ensure()
    assert broker_client.EXPECTED_SERVICE_ENV not in scope.state["starts"][-1][1]["env"]
    assert os.environ[broker_client.EXPECTED_SERVICE_ENV] != old_pin


def test_original_launch_and_kernel_identity_precede_ready_admission(scope, monkeypatch):
    checked = []

    def ready(*a, **k):
        if scope.state["starts"]:
            checked.append(
                latest_attempt(scope.run, scope.run_id, "broker-service-launch-identity")
            )
            assert not (scope.run / "stages/broker-service-acquired").exists()
        return scope.state["live"]

    monkeypatch.setattr(broker_client, "broker_ready", ready)
    result = scope.owner.ensure()
    assert checked and result["mode"] == "created"


def test_racing_foreign_descriptor_is_not_adopted_without_spawn(scope, monkeypatch):
    observations = iter(
        [
            None,
            {
                "pid": 999,
                "instance_id": str(uuid.uuid4()),
                "root": str(scope.authority),
                "epoch": 1,
            },
        ]
    )
    monkeypatch.setattr(broker_client, "broker_ready", lambda *a, **k: next(observations))
    with pytest.raises(ValueError, match="BROKER_SPAWN_DESCRIPTOR_MISMATCH"):
        scope.owner.ensure()
    assert scope.state["starts"] == []


def test_unpinned_client_keeps_existing_autostart_disabled_behavior(scope):
    with pytest.raises(broker_client.BrokerUnavailable, match="autostart_disabled"):
        broker_client.BrokerClient(scope.authority).ensure(autostart=False)
    assert scope.state["starts"] == []


def test_missing_descriptor_does_not_hide_unrecorded_broker_state(scope):
    scope.authority.mkdir()
    (scope.authority / "jobs.sqlite3").write_bytes(b"unowned historical state")
    with pytest.raises(ValueError, match="BROKER_UNRECORDED_STATE_PROTECTED"):
        scope.owner.ensure()
    assert scope.state["starts"] == []


def test_detached_stdio_is_pinned_and_carries_original_acquisition_ref(
    scope, monkeypatch, capsys, tmp_path
):
    from test_final_native_driver import load_driver

    monkeypatch.setitem(sys.modules, "native_driver_broker", acquisition)
    driver = load_driver()
    monkeypatch.setattr(driver, "NATIVE_ROOT", scope.run)
    monkeypatch.setattr(driver, "CONFIG", SimpleNamespace(run_id=scope.run_id, deployment=None))
    import native_driver_faults

    seen = []

    async def stdio(**kwargs):
        recorded = scope.owner.recorded()
        assert recorded is not None
        expected = json.loads(kwargs["environment"][broker_client.EXPECTED_SERVICE_ENV])
        assert expected["descriptor"] == recorded["service"]
        assert kwargs["environment"]["MARVD_BROKER_AUTOSTART"] == "0"
        seen.append(recorded["acquisition_ref"])
        return {"results": [{"job_id": "offline-job"}]}

    monkeypatch.setattr(native_driver_faults, "stdio_calls", stdio)
    request = tmp_path / "request.json"
    request.write_text('{}')
    # Bootstrap readiness and follow-on admission are separate gates with their own tests.
    monkeypatch.setattr(driver, "_require_ready_bootstrap", lambda stage: None)
    monkeypatch.setattr(
        driver,
        "_followon_admission",
        lambda request: {"admitted": True, "checks": {}, "reason_codes": []},
    )
    returned = driver.stage_submit_detached(SimpleNamespace(request=request, kind="domain.read"))
    emitted = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    transcript = json.loads(Path(emitted["transcript"]).read_text())
    assert emitted["broker_acquisition_ref"] == returned["broker_acquisition_ref"] == seen[0]
    assert transcript["broker_acquisition_ref"] == seen[0]


def test_helper_loads_as_top_level_driver_module_and_reuses_record(scope, monkeypatch):
    import importlib.util

    first = scope.owner.ensure()
    path = Path(acquisition.__file__)
    monkeypatch.syspath_prepend(str(path.parent))
    spec = importlib.util.spec_from_file_location("isolated_native_driver_broker", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_process_detail", acquisition._process_detail)
    monkeypatch.setattr(module, "_expected_interpreters", acquisition._expected_interpreters)
    assert not module.__package__
    second = module.ServiceAcquisition(scope.run, scope.run_id).ensure()
    assert second["acquisition_ref"] == first["acquisition_ref"]
    assert len(scope.state["starts"]) == 1
