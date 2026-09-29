"""R00: the native driver never relaunches into a run, re-creates an unknown fixture, or submits
a dependent job the run's recorded state cannot host; an observer ending never ends MD."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import contextlib

from native_driver_support import fixture_reentry, followon_preflight, launch_reentry  # noqa: E402

LAUNCH = {
    "status": "owned",
    "pid": 30164,
    "creation_time": "2026-09-28T09:42:42.696596+00:00",
    "receipt_id": "r",
}


def alive_if(pid, created):
    return lambda p, c: p == pid and c == created


def test_launch_reentry_reuses_live_instance_and_ends_run_when_gone():
    assert launch_reentry(None, alive=lambda *a: False)["action"] == "launch"
    assert (
        launch_reentry({"status": "stopped", "pid": 1}, alive=lambda *a: True)["action"] == "launch"
    )
    live = launch_reentry(LAUNCH, alive=alive_if(30164, LAUNCH["creation_time"]))
    assert live["action"] == "reuse"
    gone = launch_reentry(LAUNCH, alive=lambda *a: False)
    assert (gone["action"], gone["reason_code"]) == (
        "refuse",
        "RUN_INSTANCE_ENDED_NEW_RUN_REQUIRED",
    )
    # A recycled pid with another creation time is not the recorded instance.
    assert launch_reentry(LAUNCH, alive=alive_if(30164, "other"))["action"] == "refuse"


@pytest.mark.parametrize(
    "state,effect,action,reason",
    [
        ("queued", None, "observe", "FIXTURE_JOB_IN_FLIGHT"),
        ("running", None, "observe", "FIXTURE_JOB_IN_FLIGHT"),
        ("completed", "applied", "refuse", "FIXTURE_ALREADY_COMPLETED_IN_RUN"),
        ("unknown", "unknown", "refuse", "FIXTURE_PRIOR_OUTCOME_UNKNOWN_SETTLE_ORIGINAL"),
        ("failed", "unknown", "refuse", "FIXTURE_PRIOR_DOCUMENT_TOUCHED_NEW_RUN_REQUIRED"),
        ("failed", "applied", "refuse", "FIXTURE_PRIOR_DOCUMENT_TOUCHED_NEW_RUN_REQUIRED"),
        ("failed", "none", "submit", "FIXTURE_PRIOR_REFUSED_WITHOUT_EFFECT"),
    ],
)
def test_fixture_reentry_after_prior_attempt(state, effect, action, reason):
    decision = fixture_reentry([{"job_id": "j1", "state": state, "effect_state": effect}])
    assert (decision["action"], decision["reason_code"]) == (action, reason)


def test_fixture_reentry_first_create_submits():
    assert fixture_reentry([])["action"] == "submit"


def _preflight(**overrides):
    registered = {"cdwo-owned": {"canonical_path": "fixture.zprj", "sha256": "abc"}}
    fixture = {
        "status": "completed",
        "catalog_after_reopen": {
            "instance": {"pid": 30164, "process_created_at": LAUNCH["creation_time"]}
        },
    }
    arguments = dict(
        launch=LAUNCH,
        alive=alive_if(30164, LAUNCH["creation_time"]),
        request={"pid": 30164, "deployment": "D", "owned_fixture_ref": "cdwo-owned"},
        deployment_path="D",
        fixture_stage=fixture,
        policy_fixtures=registered,
        owned_fixture_ref="cdwo-owned",
        fixture_file_sha256=lambda path: "abc",
        jobs=[{"job_id": "a", "state": "completed"}],
        unsettled_commands=[],
        ownership=[{"instance_key": "k", "native_state": "idle", "document_trust": "unknown"}],
    )
    arguments.update(overrides)
    return followon_preflight(**arguments)


def test_followon_preflight_admits_recorded_owned_state():
    result = _preflight()
    assert result["admitted"] and not result["reason_codes"]


@pytest.mark.parametrize(
    "override,reason",
    [
        ({"alive": lambda *a: False}, "FOLLOWON_RUN_INSTANCE_ENDED_NEW_RUN_REQUIRED"),
        ({"launch": None}, "FOLLOWON_NO_OWNED_LAUNCH"),
        (
            {"request": {"pid": 28000, "deployment": "D", "owned_fixture_ref": "cdwo-owned"}},
            "FOLLOWON_REQUEST_PID_NOT_RUN_INSTANCE",
        ),
        (
            {"request": {"pid": 30164, "deployment": "E", "owned_fixture_ref": "cdwo-owned"}},
            "FOLLOWON_REQUEST_DEPLOYMENT_MISMATCH",
        ),
        ({"fixture_stage": {"status": "stopped"}}, "FOLLOWON_FIXTURE_NOT_COMPLETED_IN_RUN"),
        ({"policy_fixtures": {"cdwo-source": {}}}, "FOLLOWON_FIXTURE_NOT_REGISTERED"),
        ({"fixture_file_sha256": lambda path: "changed"}, "FOLLOWON_FIXTURE_BYTES_CHANGED"),
        (
            {
                "fixture_stage": {
                    "status": "completed",
                    "catalog_after_reopen": {
                        "instance": {"pid": 13392, "process_created_at": "earlier"}
                    },
                }
            },
            "FOLLOWON_FIXTURE_FROM_OTHER_INSTANCE",
        ),
        ({"jobs": [{"job_id": "b", "state": "running"}]}, "FOLLOWON_JOB_IN_FLIGHT"),
        # r35: an earlier job left an issued scene_info command whose permit was still claimable.
        (
            {
                "unsettled_commands": [
                    {
                        "request_id": "c97f",
                        "job_id": "c3b2",
                        "step_id": "workflow.scene_info",
                        "state": "issued",
                    }
                ]
            },
            "FOLLOWON_UNSETTLED_COMMAND",
        ),
        (
            {
                "ownership": [
                    {"instance_key": "k", "native_state": "executing", "document_trust": "unknown"}
                ]
            },
            "FOLLOWON_NATIVE_SLOT_NOT_IDLE",
        ),
        (
            {
                "ownership": [
                    {
                        "instance_key": "k",
                        "native_state": "idle",
                        "document_trust": "recovery_required",
                    }
                ]
            },
            "FOLLOWON_DOCUMENT_RECOVERY_REQUIRED",
        ),
    ],
)
def test_followon_preflight_refuses_before_publication(override, reason):
    result = _preflight(**override)
    assert not result["admitted"] and reason in result["reason_codes"]


def test_followon_preflight_source_fixture_jobs_skip_owned_fixture_checks():
    result = _preflight(
        request={"pid": 30164, "deployment": "D", "owned_fixture_ref": "cdwo-source"},
        fixture_stage=None,
        policy_fixtures={},
    )
    assert result["admitted"]


def _run_driver_stage(monkeypatch, tmp_path, stage):
    import run_native_host_cases as driver
    from native_driver_support import DriverConfig

    driver.configure(DriverConfig(tmp_path / "repo", tmp_path / "out", "run-a"))
    return driver


def test_launch_stage_refuses_relaunch_without_replacing_owned_receipt(monkeypatch, tmp_path):
    import json

    driver = _run_driver_stage(monkeypatch, tmp_path, "launch")
    driver.write_attempt(driver.NATIVE_ROOT, "run-a", "launch", LAUNCH)
    monkeypatch.setattr(driver, "_instance_alive", lambda pid, created: False)
    monkeypatch.setattr(driver, "install_psutil_session_shim", lambda: True)
    monkeypatch.setattr(
        "marvd_mcp.qualification.host_runner.discover_host",
        lambda **k: pytest.fail("a gone run instance must not lead to discovery/launch"),
    )
    with pytest.raises(SystemExit):
        driver.stage_launch()
    refused = json.loads(
        driver.latest_attempt(driver.NATIVE_ROOT, "run-a", "launch-reentry").read_text()
    )
    assert refused["reason_code"] == "RUN_INSTANCE_ENDED_NEW_RUN_REQUIRED"
    # The owned receipt that later stages read is still the latest launch receipt.
    assert (
        json.loads(driver.latest_attempt(driver.NATIVE_ROOT, "run-a", "launch").read_text())[
            "status"
        ]
        == "owned"
    )


def test_launch_stage_reuses_live_owned_instance(monkeypatch, tmp_path):
    driver = _run_driver_stage(monkeypatch, tmp_path, "launch")
    driver.write_attempt(driver.NATIVE_ROOT, "run-a", "launch", LAUNCH)
    monkeypatch.setattr(driver, "_instance_alive", lambda pid, created: True)
    monkeypatch.setattr(driver, "install_psutil_session_shim", lambda: True)
    monkeypatch.setattr(
        "marvd_mcp.process.spawn_detached",
        lambda *a, **k: pytest.fail("a live run instance must not be relaunched"),
    )
    assert driver.stage_launch()["pid"] == LAUNCH["pid"]


def test_fixture_stage_refuses_create_after_unknown_fixture(monkeypatch, tmp_path):
    driver = _run_driver_stage(monkeypatch, tmp_path, "fixture")
    driver.write_attempt(driver.NATIVE_ROOT, "run-a", "prepare", {"status": "prepared"})
    driver.write_attempt(driver.NATIVE_ROOT, "run-a", "bootstrap", {"status": "ready"})
    monkeypatch.setattr(
        driver,
        "_run_jobs",
        lambda kind=None: [
            {
                "job_id": "f1",
                "kind": "qualification.fixture",
                "state": "unknown",
                "effect_state": "unknown",
            }
        ],
    )
    monkeypatch.setattr(
        driver, "_submit", lambda *a, **k: pytest.fail("no second create on the same document")
    )
    with pytest.raises(SystemExit):
        driver.stage_fixture()
    import json

    record = json.loads(
        driver.latest_attempt(driver.NATIVE_ROOT, "run-a", "fixture-reentry").read_text()
    )
    assert record["reason_code"] == "FIXTURE_PRIOR_OUTCOME_UNKNOWN_SETTLE_ORIGINAL"


def test_submit_detached_refuses_before_any_broker_contact(monkeypatch, tmp_path):
    import json

    driver = _run_driver_stage(monkeypatch, tmp_path, "submit-detached")
    request = tmp_path / "settle-request.json"
    request.write_text(
        json.dumps({"pid": 30164, "owned_fixture_ref": "cdwo-owned"}), encoding="utf-8"
    )
    driver.write_attempt(driver.NATIVE_ROOT, "run-a", "bootstrap", {"status": "ready"})
    monkeypatch.setattr(
        driver,
        "_followon_admission",
        lambda req: {
            "admitted": False,
            "reason_codes": ["FOLLOWON_FIXTURE_NOT_REGISTERED"],
            "checks": {},
        },
    )
    monkeypatch.setattr(
        driver,
        "_ensure_broker_environment",
        lambda **k: pytest.fail("a refused follow-on never contacts the broker"),
    )

    class Args:
        pass

    args = Args()
    args.request, args.kind = request, "domain.recipe"
    with pytest.raises(SystemExit):
        driver.stage_submit_detached(args)
    record = json.loads(
        driver.latest_attempt(driver.NATIVE_ROOT, "run-a", "followon-admission").read_text()
    )
    assert record["status"] == "refused"


@pytest.mark.skipif(os.name != "nt", reason="Windows job objects")
def test_detached_child_survives_observer_job_kill_on_close(tmp_path):
    """The r31 failure mode: the observer's job closes (or its console is interrupted) and takes
    every process in the job with it. A child started with spawn_detached must survive."""
    import win32api
    import win32con
    import win32job

    job = win32job.CreateJobObject(None, "")
    info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    info["BasicLimitInformation"]["LimitFlags"] = (
        win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | win32job.JOB_OBJECT_LIMIT_BREAKAWAY_OK
    )
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
    pid_file = tmp_path / "grandchild.pid"
    src = str(Path(__file__).resolve().parents[1] / "src")
    observer_code = (
        f"import sys,time; sys.path.insert(0, {src!r})\n"
        "from marvd_mcp.process import spawn_detached\n"
        "p, spawn = spawn_detached([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(p.pid) + ' ' + spawn['creation_flags'])\n"
        "time.sleep(60)\n"
    )
    observer = subprocess.Popen(
        [sys.executable, "-c", observer_code],
        creationflags=0x00000004 | subprocess.CREATE_NO_WINDOW,
    )  # CREATE_SUSPENDED
    handle = win32api.OpenProcess(win32con.PROCESS_ALL_ACCESS, False, observer.pid)
    win32job.AssignProcessToJobObject(job, handle)
    import ctypes

    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtResumeProcess(int(handle))
    deadline = time.monotonic() + 30
    while not pid_file.is_file() and time.monotonic() < deadline:
        time.sleep(0.1)
    grandchild_pid, label = pid_file.read_text().split()
    grandchild_pid = int(grandchild_pid)
    import psutil

    try:
        assert label == "breakaway"
        win32api.CloseHandle(job)  # kill-on-close: the observer and anything still in the job end
        observer.wait(timeout=15)
        time.sleep(0.5)
        assert psutil.pid_exists(grandchild_pid), "detached child was ended with the observer's job"
    finally:
        with contextlib.suppress(psutil.Error):
            psutil.Process(grandchild_pid).kill()
        if observer.poll() is None:
            observer.kill()


@pytest.mark.parametrize("stage_name", ["read", "bindings", "fixture"])
def test_native_stages_refuse_without_a_ready_bootstrap(monkeypatch, tmp_path, stage_name):
    """r42: read/bindings ran after a failed bootstrap; they must stop before any broker contact."""
    import json

    driver = _run_driver_stage(monkeypatch, tmp_path, stage_name)
    driver.write_attempt(
        driver.NATIVE_ROOT,
        "run-a",
        "bootstrap",
        {"status": "stopped", "reason_code": "BOOTSTRAP_NOT_VERIFIED"},
    )
    driver.write_attempt(driver.NATIVE_ROOT, "run-a", "prepare", {"status": "prepared"})
    monkeypatch.setattr(
        driver,
        "_ensure_broker_environment",
        lambda **k: pytest.fail("no broker contact without a plug-in session"),
    )
    monkeypatch.setattr(driver, "_run_jobs", lambda kind=None: pytest.fail("no job reads needed"))
    call = {
        "read": lambda: driver.stage_read(),
        "bindings": lambda: driver.stage_bindings(),
        "fixture": lambda: driver.stage_fixture(),
    }[stage_name]
    with pytest.raises(SystemExit):
        call()
    record = json.loads(
        driver.latest_attempt(driver.NATIVE_ROOT, "run-a", stage_name + "-refused").read_text()
    )
    assert record["reason_code"] == "RUN_BOOTSTRAP_NOT_READY"


def test_saved_library_tabs_name_the_current_tab_and_only_a_current_connect_tab_blocks():
    from native_driver_support import BLOCKING_LIBRARY_TABS, MD_SETTINGS_KEY, saved_library_tabs

    tab = MD_SETTINGS_KEY + r"\LibraryWindowSettings\tab"
    order = tab + r"\order"
    keys = {
        order: {"size": 2},
        order + r"\1": {"name": "m_CLOEssentialLibraryPage"},
        order + r"\2": {"name": "m_CONNECTLibraryPage"},
        tab: {"currentIndex": 1},
    }
    saved = saved_library_tabs(keys.get)
    assert saved["tabs"] == ["m_CLOEssentialLibraryPage", "m_CONNECTLibraryPage"]
    assert saved["current"] == "m_CONNECTLibraryPage" and saved["current"] in BLOCKING_LIBRARY_TABS
    keys[tab] = {"currentIndex": 0}  # r47/r48: both tabs saved, local library current: works
    assert saved_library_tabs(keys.get)["current"] not in BLOCKING_LIBRARY_TABS
    assert saved_library_tabs({}.get) == {"tabs": [], "current_index": None, "current": None}


def test_autosave_recovery_is_detected_and_only_the_owned_folder_is_marked(tmp_path):
    from native_driver_support import pending_autosave_recoveries, suppress_owned_autosave_recovery

    for pid, marked in ((111, True), (222, False), (333, False)):
        folder = tmp_path / str(pid)
        folder.mkdir()
        (folder / "doc_AutoSave.zprj").write_bytes(b"x")
        if marked:
            (folder / ".no_recover").write_bytes(b"")
    assert [
        p["folder"].rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
        for p in pending_autosave_recoveries(tmp_path)
    ] == ["222", "333"]
    result = suppress_owned_autosave_recovery(222, tmp_path)
    assert result["marked"] and result["autosaves_kept"] == ["doc_AutoSave.zprj"]
    assert [p["folder"][-3:] for p in pending_autosave_recoveries(tmp_path)] == ["333"]
    assert suppress_owned_autosave_recovery(999, tmp_path)["present"] is False
