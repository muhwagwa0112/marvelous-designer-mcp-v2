"""Teardown refuses PID reuse and uncertain native state without touching MD."""

import json
from types import SimpleNamespace
from uuid import uuid4

import native_driver_teardown as protection
import pytest

from scripts import run_native_host_cases as driver


@pytest.fixture
def harness(tmp_path, monkeypatch):
    import native_driver_broker

    monkeypatch.setattr(
        native_driver_broker,
        'ServiceAcquisition',
        lambda *args, **kwargs: SimpleNamespace(cleanup_owners=lambda: []),
    )
    from test_recovery_proof_v4 import Harness

    from marvd_mcp.shared import bootstrap, fence

    h = Harness(tmp_path)
    with h.store.connect() as db:
        db.execute(
            "UPDATE ownership SET document_trust='trusted' WHERE instance_key=?", (h.identity.key,)
        )
        db.commit()
    launch = {
        "status": "owned",
        "pid": h.identity.pid,
        "creation_time": h.identity.process_created_at,
        "md_exe_sha256": h.identity.executable_identity,
    }
    install = {
        "state_root": str(h.database.path.parent),
        "authority_root": str(tmp_path / "authority"),
        "sidecar_path": str(tmp_path / "sidecar.json"),
    }
    receipt = tmp_path / "bootstrap.json"
    receipt.write_text(json.dumps({"instance": h.identity.to_dict()}))
    monkeypatch.setattr(bootstrap, "bootstrap_receipt_path", lambda *a: receipt)
    observed = {
        "pid": h.identity.pid,
        "process_created_at": h.identity.process_created_at,
        "executable_identity": h.identity.executable_identity,
    }
    monkeypatch.setattr(bootstrap, "observe_process_identity", lambda _: dict(observed))

    class Guard:
        held = False

        def acquire(self):
            self.held = True
            return SimpleNamespace(acquired=True)

        def release(self):
            self.held = False

    monkeypatch.setattr(fence.InstanceGuard, "for_instance", lambda *a, **k: Guard())
    monkeypatch.setattr(driver, "_launch", lambda: launch)
    monkeypatch.setattr(driver, "_install", lambda: install)
    monkeypatch.setattr(driver, "_stage_or_none", lambda _: {})
    monkeypatch.setattr(driver, "write_receipt", lambda *a: None)
    closes, shutdowns = [], []
    monkeypatch.setattr(
        driver, "_close_owned_main_window", lambda record: closes.append(record) or 1
    )
    monkeypatch.setattr(
        protection, "shutdown_run_broker", lambda *a: shutdowns.append(a) or {"stopped": True}
    )
    return h, observed, closes, shutdowns


@pytest.mark.parametrize("field", ["process_created_at", "executable_identity"])
def test_reused_pid_or_replaced_exe_never_posts_wm_close(harness, field):
    _, observed, closes, shutdowns = harness
    observed[field] = "another-process-generation"
    result = driver.stage_teardown(SimpleNamespace(close_md=True))
    assert result["status"] == "residual" and result["md"]["left_running"]
    assert result["md"]["residual_reason"] == "MD_PROCESS_IDENTITY_MISMATCH"
    assert not closes and not shutdowns


@pytest.mark.parametrize("wire", ["v3", "v4"])
def test_unsettled_union_prevents_shutdown_and_wm_close(harness, wire):
    h, _, closes, shutdowns = harness
    if wire == "v3":
        h.raw_request(state="dispatching", native_started=1)
    else:
        h.v4_command(str(uuid4()))
    result = driver.stage_teardown(SimpleNamespace(close_md=True))
    assert result["status"] == "residual"
    assert result["md"]["residual_reason"].startswith("NATIVE_UNSETTLED:")
    assert not closes and not shutdowns


@pytest.mark.parametrize("native_state", ["executing", "unknown"])
def test_current_ownership_prevents_wm_close(harness, native_state):
    h, _, closes, shutdowns = harness
    with h.store.connect() as db:
        db.execute(
            "UPDATE ownership SET native_state=? WHERE instance_key=?",
            (native_state, h.identity.key),
        )
        db.commit()
    result = driver.stage_teardown(SimpleNamespace(close_md=True))
    assert result["md"]["residual_reason"] == "NATIVE_OWNERSHIP_EXECUTING_OR_UNKNOWN"
    assert not closes and not shutdowns


def test_absent_state_database_is_settled_only_without_recorded_jobs(harness):
    """A never-created v4 store is settled by absence; a recorded job makes it unknown."""
    h, _, _, _ = harness
    missing = h.database.path.parent / "never-created-v3.sqlite3"  # Absent, not deleted.
    jobs = h.store.root / "jobs.sqlite3"
    assert not missing.exists() and jobs.is_file()
    scope = protection.settled_scope(h.identity, missing, jobs)
    assert scope["state_database"] == "absent" and scope["unsettled"] == []
    assert scope["instance_keys"] == [h.identity.key]
    h.store.submit("qualification.fixture", {"payload": {}}, job_id=str(uuid4()))
    with pytest.raises(ValueError, match="TEARDOWN_STATE_DATABASE_MISSING_UNKNOWN"):
        protection.settled_scope(h.identity, missing, jobs)


def test_unclaimed_ownership_is_settled_only_for_a_verified_launched_instance(harness):
    """A never-used instance has no ownership row; any recorded job restores the refusal."""
    h, _, _, _ = harness
    from uuid import uuid4

    from marvd_mcp.shared.protocol import InstanceIdentity

    stranger = InstanceIdentity(65001, "2026-09-27T00:00:00+00:00", "e" * 64, str(uuid4()))
    jobs = h.store.root / "jobs.sqlite3"
    with pytest.raises(ValueError, match="NATIVE_OWNERSHIP_UNKNOWN"):
        protection.settled_scope(stranger, h.database.path, jobs)
    scope = protection.settled_scope(stranger, h.database.path, jobs, allow_unclaimed=True)
    assert scope["ownership_state"] == "unclaimed_no_jobs" and scope["ownership"] == []
    h.store.submit("qualification.fixture", {"payload": {}}, job_id=str(uuid4()))
    with pytest.raises(ValueError, match="NATIVE_OWNERSHIP_UNKNOWN"):
        protection.settled_scope(stranger, h.database.path, jobs, allow_unclaimed=True)


def test_document_trust_is_required_only_while_a_job_is_unaccounted(harness):
    """A non-read job whose every request is receipted or revoked cannot hide a change."""
    h, _, _, _ = harness
    jobs = h.store.root / "jobs.sqlite3"
    with h.store.connect() as db:
        db.execute(
            "UPDATE ownership SET document_trust='unknown' WHERE instance_key=?", (h.identity.key,)
        )
        db.commit()
    h.store.submit("domain.read", {"workflows": ["scene_info"]}, job_id=str(uuid4()))
    scope = protection.settled_scope(
        h.identity, h.database.path, jobs, allow_accounted_unknown_trust=True
    )
    assert scope["document_trust_required"] is False and scope["mutating_jobs"] == []
    fixture = str(uuid4())
    h.store.submit("qualification.fixture", {"payload": {}}, job_id=fixture)
    h.store.claim_next()
    with pytest.raises(ValueError, match="NATIVE_OWNERSHIP_EXECUTING_OR_UNKNOWN"):
        protection.settled_scope(
            h.identity, h.database.path, jobs, allow_accounted_unknown_trust=True
        )
    h.store.transition(fixture, "completed", result={"status": "ok"})
    h.job_id = fixture  # The harness v4 helpers bind commands to this attribute.
    receipted = str(uuid4())
    h.v4_command(receipted)
    h.v4_receipt(receipted)
    with pytest.raises(ValueError, match="NATIVE_OWNERSHIP_EXECUTING_OR_UNKNOWN"):
        protection.settled_scope(h.identity, h.database.path, jobs)
    settled = protection.settled_scope(
        h.identity, h.database.path, jobs, allow_accounted_unknown_trust=True
    )
    assert settled["mutating_jobs"] == []
    h.v4_command(str(uuid4()))  # Issued without a receipt: not settled.
    with pytest.raises(ValueError, match="NATIVE_UNSETTLED"):
        protection.settled_scope(h.identity, h.database.path, jobs)


def test_policy_refused_job_never_reached_the_document(harness):
    """A non-read job that failed without a v4 entry leaves the document untouched."""
    h, _, _, _ = harness
    jobs = h.store.root / "jobs.sqlite3"
    with h.store.connect() as db:
        db.execute(
            "UPDATE ownership SET document_trust='unknown' WHERE instance_key=?", (h.identity.key,)
        )
        db.commit()
    refused = str(uuid4())
    h.store.submit("qualification.fixture", {"payload": {"action": "run_stage"}}, job_id=refused)
    h.store.claim_next()
    h.store.transition(refused, "failed", result={"phase": "policy", "status": "failed"})
    scope = protection.settled_scope(
        h.identity, h.database.path, jobs, allow_accounted_unknown_trust=True
    )
    assert scope["mutating_jobs"] == []


def test_terminal_prebootstrap_refusal_is_accounted_without_promoting_job(harness):
    h, _, _, _ = harness
    jobs = h.store.root / 'jobs.sqlite3'
    with h.store.connect() as db:
        db.execute(
            "UPDATE ownership SET document_trust='unknown' WHERE instance_key=?", (h.identity.key,)
        )
    job_id = str(uuid4())
    h.store.submit('domain.plan', {'edits': []}, job_id=job_id)
    h.store.claim_next()
    h.store.transition(
        job_id,
        'unknown',
        result={
            'error': 'ValueError',
            'reason_code': 'INCIDENT_SETUP_REQUIRED_NO_IMPLICIT_BOOTSTRAP',
            'error_message': 'INCIDENT_SETUP_REQUIRED_NO_IMPLICIT_BOOTSTRAP',
        },
    )
    scope = protection.settled_scope(
        h.identity, h.database.path, jobs, allow_accounted_unknown_trust=True
    )
    assert scope['mutating_jobs'] == []
    assert h.store.status(job_id)['state'] == 'unknown'
    h.job_id = job_id
    h.v4_command(str(uuid4()))
    with pytest.raises(ValueError, match='NATIVE_UNSETTLED'):
        protection.settled_scope(
            h.identity, h.database.path, jobs, allow_accounted_unknown_trust=True
        )


def test_identity_is_checked_again_after_bound_broker_shutdown(harness, monkeypatch):
    _, observed, closes, shutdowns = harness

    def stopped(*args):
        shutdowns.append(args)
        observed["process_created_at"] = "reused-after-shutdown"
        return {"stopped": True}

    monkeypatch.setattr(protection, "shutdown_run_broker", stopped)
    result = driver.stage_teardown(SimpleNamespace(close_md=True))
    assert result["md"]["residual_reason"] == "MD_PROCESS_IDENTITY_MISMATCH"
    assert len(shutdowns) == 1 and not closes


def test_broker_shutdown_rejects_unrecorded_owner(tmp_path, monkeypatch):
    from marvd_mcp.broker.client import BrokerClient

    descriptor = {
        "root": str(tmp_path),
        "pid": 321,
        "epoch": 2,
        "instance_id": str(uuid4()),
        "nonce": "test",
    }
    monkeypatch.setattr(BrokerClient, "live", lambda *a, **k: descriptor)
    monkeypatch.setattr(BrokerClient, "shutdown", lambda *a, **k: pytest.fail("unowned shutdown"))
    with pytest.raises(ValueError, match="BROKER_NOT_OWNED_BY_RUN"):
        protection.shutdown_run_broker(tmp_path, [{**descriptor, "instance_id": str(uuid4())}])


def test_broker_shutdown_cannot_retry_replacement_owner(tmp_path, monkeypatch):
    from marvd_mcp.broker.client import BrokerClient

    descriptor = {
        "root": str(tmp_path),
        "pid": 321,
        "epoch": 2,
        "instance_id": str(uuid4()),
        "nonce": "test",
    }
    sequence = iter([descriptor, {**descriptor, "instance_id": str(uuid4())}])
    monkeypatch.setattr(BrokerClient, "live", lambda *a, **k: next(sequence))
    monkeypatch.setattr(BrokerClient, "shutdown", lambda self, **k: self.ensure())
    with pytest.raises(ValueError, match="BROKER_OWNER_CHANGED"):
        protection.shutdown_run_broker(tmp_path, [descriptor])


def test_save_prompt_is_observed_not_answered(harness, monkeypatch):
    """The owned window's pending decision is recorded; nothing is clicked."""
    import psutil

    h, _, _, _ = harness

    class IdleProcess:
        def __init__(self, pid):
            self.pid = pid

        def wait(self, timeout=None):
            raise psutil.TimeoutExpired(timeout, pid=self.pid)

    monkeypatch.setattr(psutil, "Process", IdleProcess)
    prompt = {
        "window_title": "Marvelous Designer Personal",
        "buttons": ["\uc544\ub2c8\uc624", "\uc608"],
    }
    result = protection.teardown(
        driver._launch(),
        driver._install(),
        [],
        close_md=True,
        close_window=lambda launch: 1,
        observe_save_prompt=lambda launch: prompt,
    )
    assert result["status"] == "residual" and result["md"]["left_running"] is True
    assert result["md"]["save_prompt"] == prompt
    assert result["md"]["residual_reason"] == "OWNED_MD_AWAITING_SAVE_DECISION"
    silent = protection.teardown(
        driver._launch(), driver._install(), [], close_md=True, close_window=lambda launch: 1
    )
    assert silent["md"]["residual_reason"] == "OWNED_MD_DID_NOT_EXIT"
    assert "save_prompt" not in silent["md"]


def test_session_less_instance_is_terminated_only_after_a_posted_close(harness, monkeypatch):
    """No plug-in session means no possible document change; a normal close is tried first."""
    import psutil

    h, _, _, _ = harness
    events = []

    class HangingProcess:
        def __init__(self, pid):
            self.pid = pid

        def wait(self, timeout=None):
            if not events:
                raise psutil.TimeoutExpired(timeout, pid=self.pid)
            events.append('waited')
            return 0

        def terminate(self):
            events.append('terminate')

        def kill(self):
            events.append('kill')

    monkeypatch.setattr(psutil, "Process", HangingProcess)
    from marvd_mcp.shared import bootstrap

    absent = h.database.path.parent / "bootstrap-absent.json"
    assert not absent.exists()
    monkeypatch.setattr(bootstrap, "bootstrap_receipt_path", lambda *a: absent)
    result = protection.teardown(
        driver._launch(),
        driver._install(),
        [],
        close_md=True,
        close_window=lambda launch: 1,
        observe_save_prompt=lambda launch: None,
        terminate_when_no_session=True,
    )
    assert events[:1] == ["terminate"] and result["status"] == "torn_down"
    assert result["md"]["termination"] == "owned_instance_no_session"
    assert result["md"]["closed"] is True and result["md"]["left_running"] is False
    events.clear()
    without = protection.teardown(
        driver._launch(), driver._install(), [], close_md=True, close_window=lambda launch: 1
    )
    assert without["md"]["residual_reason"] == "OWNED_MD_DID_NOT_EXIT" and not events


@pytest.mark.parametrize(
    "case,closes", [("no_command", True), ("published", False), ("active", False)]
)
def test_session_less_close_admits_jobs_only_without_a_published_command(
    harness, monkeypatch, tmp_path, case, closes
):
    """r42: a read submitted after a failed bootstrap published nothing and must not pin MD open."""
    import sqlite3

    import psutil

    from marvd_mcp.broker.store import JobStore
    from marvd_mcp.shared import bootstrap

    absent = tmp_path / "bootstrap-absent.json"
    monkeypatch.setattr(bootstrap, "bootstrap_receipt_path", lambda *a: absent)
    monkeypatch.setattr(
        psutil,
        "Process",
        lambda pid: SimpleNamespace(
            pid=pid, wait=lambda timeout=None: 0, terminate=lambda: None, kill=lambda: None
        ),
    )
    authority, state = tmp_path / "sessionless-auth", tmp_path / "sessionless-state"
    state.mkdir()
    store = JobStore(authority)
    job = store.submit("domain.read", {})
    if case != "active":
        with store.connect() as db:
            db.execute("UPDATE jobs SET state='unknown' WHERE id=?", (job["job_id"],))
    if case == "published":
        with sqlite3.connect(state / "state-v3.sqlite3") as db:
            db.execute("CREATE TABLE commands_v4 (request_id TEXT)")
            db.execute("INSERT INTO commands_v4 VALUES ('r')")
    install = {**driver._install(), "authority_root": str(authority), "state_root": str(state)}
    result = protection.teardown(
        driver._launch(),
        install,
        [],
        close_md=True,
        close_window=lambda launch: 1,
        observe_save_prompt=lambda launch: None,
        terminate_when_no_session=True,
    )
    if closes:
        assert (
            result["md"]["closed"] is True and result["md"]["jobs_without_published_commands"] == 1
        )
    else:
        assert result["md"]["closed"] is False
        assert result["md"].get("residual_reason") or result["md"].get("error_type")


@pytest.mark.parametrize("case", ["discard", "identity_changed", "native_in_flight"])
def test_discard_ends_only_the_exact_owned_process(harness, monkeypatch, tmp_path, case):
    """Operator direction 2026-09-29: owned run instances are closed without asking; the run's own
    unsaved test document is discarded, but never another process and never mid native call."""
    import sqlite3

    import psutil

    from marvd_mcp.shared import bootstrap

    h, observed, _, shutdowns = harness
    ended = []
    monkeypatch.setattr(
        psutil,
        "Process",
        lambda pid: SimpleNamespace(
            pid=pid,
            terminate=lambda: ended.append(pid),
            kill=lambda: ended.append(("kill", pid)),
            wait=lambda timeout=None: 0,
        ),
    )
    state = tmp_path / "discard-state"
    state.mkdir()
    with sqlite3.connect(state / "state-v3.sqlite3") as db:
        db.execute("CREATE TABLE commands_v4 (request_id TEXT, state TEXT)")
        db.execute("INSERT INTO commands_v4 VALUES ('done', 'receipted')")
        if case == "native_in_flight":
            db.execute("INSERT INTO commands_v4 VALUES ('live', 'entering')")
    if case == "identity_changed":
        monkeypatch.setattr(
            bootstrap,
            "observe_process_identity",
            lambda _: {**observed, "process_created_at": "2099-01-01T00:00:00+00:00"},
        )
    install = {**driver._install(), "state_root": str(state)}
    if case == "discard":
        result = protection.discard_owned_instance(driver._launch(), install, [])
        assert ended == [observed["pid"]] and result["md"]["document_discarded"] is True
        assert result["md"]["termination"] == "owned_instance_discarded" and shutdowns
    else:
        with pytest.raises(ValueError):
            protection.discard_owned_instance(driver._launch(), install, [])
        assert ended == []
