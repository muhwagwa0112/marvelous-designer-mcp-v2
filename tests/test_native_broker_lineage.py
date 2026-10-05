"""Observed Windows venv topology, replayed as offline OS facts; never adopt the historical PIDs."""

import json
from copy import deepcopy
from datetime import datetime, timedelta

import pytest
import test_native_broker_acquisition

from marvd_mcp.broker import wmi_launch
from scripts import native_driver_broker as acquisition
from scripts.native_driver_support import write_attempt

# Shared pytest fixtures, registered in this module under their own names.
scope = test_native_broker_acquisition.scope


def dual_process(scope, monkeypatch, fault=None):
    launch = wmi_launch.launch_fixed_broker  # the scope fixture's offline WMI stand-in
    expected = acquisition._expected_interpreters()

    def spawn(root, executable, env, *, timeout):
        child = launch(root, executable, env, timeout=timeout)
        command = child["command"]
        old = child["pid"]
        launcher, service = 35476, 16748
        child["pid"] = launcher
        state = scope.state
        state["identities"][launcher] = {**state["identities"].pop(old), "pid": launcher}
        state["parents"][launcher] = state["parents"].pop(old)
        state["commands"][launcher] = state["commands"].pop(old)
        child["process_identity"] = dict(state["identities"][launcher])
        state["alive"].remove(old)
        state["alive"].update((launcher, service))
        start = datetime.fromisoformat(state["identities"][launcher]["process_created_at"])
        state["identities"][service] = {
            "pid": service,
            "process_created_at": (start + timedelta(microseconds=16052)).isoformat(),
            "executable_path": expected["base"]["path"],
            "executable_identity": expected["base"]["sha256"],
        }
        state["parents"][service] = launcher
        state["commands"][service] = [expected["base"]["path"], *command[1:]]
        state["live"]["pid"] = service
        if fault == "parent":
            state["parents"][service] = launcher + 1
        if fault == "exe":
            state["identities"][service]["executable_path"] = str(scope.authority / "python.exe")
        if fault == "exe_hash":
            state["identities"][service]["executable_identity"] = "c" * 64
        if fault == "argv":
            state["commands"][service].append("--foreign-option")
        if fault == "root":
            root_index = state["commands"][service].index("--root") + 1
            state["commands"][service][root_index] = str(scope.authority) + "-foreign"
        if fault == "order":
            state["identities"][service]["process_created_at"] = (
                start - timedelta(seconds=1)
            ).isoformat()
        if fault == "launcher_gone":
            state["alive"].remove(launcher)
        return child

    monkeypatch.setattr(wmi_launch, "launch_fixed_broker", spawn)


def test_original_venv_launcher_direct_base_child_are_separately_recorded_and_reused(
    scope, monkeypatch
):
    dual_process(scope, monkeypatch)
    acquired = scope.owner.ensure()
    original = scope.owner.recorded()
    assert acquired["service"]["pid"] == original["process"]["pid"] == 16748
    assert original["launcher_process"]["pid"] == 35476
    assert original["lineage"]["service"]["parent_pid"] == 35476
    assert (
        original["lineage"]["service"]["command_line"][1:]
        == original["lineage"]["launcher"]["command_line"][1:]
    )
    launch = json.loads((scope.run / original["launch_ref"]["path"]).read_text())
    assert launch["launched"]["pid"] == 35476
    assert (
        original["process"]["executable_path"]
        == acquisition._expected_interpreters()["base"]["path"]
    )
    again = scope.owner.ensure()
    assert again["mode"] == "reused" and again["acquisition_ref"] == acquired["acquisition_ref"]
    assert scope.owner.cleanup_owners()[0]["process"]["pid"] == 16748
    assert len(scope.state["starts"]) == 1


@pytest.mark.parametrize(
    "fault,reason",
    [
        ("parent", "PARENT_MISMATCH"),
        ("exe", "EXECUTABLE_MISMATCH"),
        ("exe_hash", "EXECUTABLE_MISMATCH"),
        ("argv", "ARGV_MISMATCH"),
        ("root", "ARGV_MISMATCH"),
        ("order", "CREATION_ORDER_MISMATCH"),
        ("launcher_gone", "UNOBSERVABLE"),
    ],
)
def test_wrong_or_unobservable_dual_process_never_acquires(scope, monkeypatch, fault, reason):
    dual_process(scope, monkeypatch, fault)
    with pytest.raises(ValueError, match=reason):
        scope.owner.ensure()
    assert scope.owner.recorded() is None
    assert len(scope.state["starts"]) == 1
    assert list((scope.run / "stages/broker-service-launch").glob("*/receipt.json"))


@pytest.mark.parametrize("target", ["launcher", "service"])
def test_pid_reuse_during_bracketed_observation_is_refused(scope, monkeypatch, target):
    dual_process(scope, monkeypatch)
    detail = acquisition._process_detail
    observed = {}

    def reused(pid):
        value = detail(pid)
        observed[pid] = observed.get(pid, 0) + 1
        selected = 35476 if target == "launcher" else 16748
        if pid == selected and observed[pid] > 1:
            value["process"]["process_created_at"] = "2026-09-26T13:27:59+00:00"
        return value

    monkeypatch.setattr(acquisition, "_process_detail", reused)
    with pytest.raises(ValueError, match="BROKER_LINEAGE_PROCESS_CHANGED"):
        scope.owner.ensure()
    assert scope.owner.recorded() is None


def test_launcher_disappearance_after_acquisition_refuses_reuse_and_cleanup_claim(
    scope, monkeypatch
):
    dual_process(scope, monkeypatch)
    first = scope.owner.ensure()
    path = scope.run / first["acquisition_ref"]["path"]
    before = path.read_bytes()
    scope.state["alive"].remove(35476)
    with pytest.raises(ValueError, match="UNOBSERVABLE"):
        scope.owner.ensure()
    with pytest.raises(ValueError, match="UNOBSERVABLE"):
        scope.owner.cleanup_owners()
    assert path.read_bytes() == before and len(scope.state["starts"]) == 1


def test_old_acquisition_without_original_live_lineage_is_not_backfilled(scope):
    scope.owner.ensure()
    old = deepcopy(scope.owner.recorded())
    for key in ("lineage", "launcher_process", "acquisition_ref", "launch_ref"):
        old.pop(key)
    path = write_attempt(scope.run, scope.run_id, "broker-service-acquired", old)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="BROKER_ORIGINAL_LINEAGE_REQUIRED"):
        scope.owner.ensure()
    assert path.read_bytes() == before and len(scope.state["starts"]) == 1
