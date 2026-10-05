"""RW-049..RW-052 delivery regressions: a refused wake is not a dead end.

Scripted and offline only - no MD process, no UIA, no click. What is measured is the wiring the
native journey depends on: a failed job reports the refusal own reason code instead of one class
name for every delivery failure, a live signed bootstrap intent is re-delivered instead of being
replaced (or silently treated as a fresh authorization), and a click that may have landed is never
repeated. The host-side acquisition itself is exercised by the native run, not here.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path

import pytest

from marvd_mcp import native_runtime, ui_worker
from marvd_mcp.broker.store import JobStore
from marvd_mcp.broker.worker import JobWorker, exception_reason_code
from marvd_mcp.bundle import install_plugin_bundle
from marvd_mcp.shared.bootstrap import (
    BootstrapMismatch,
    bootstrap_trigger_path,
    prepare_bootstrap_trigger,
)
from marvd_mcp.state.db import StateDatabase
from marvd_mcp.ui_worker import UIWorkerClient

REPO = Path(__file__).resolve().parents[1]
SECRET = b"synthetic-delivery-test-secret-32-bytes"
PID = 4123
PROCESS = {
    "pid": PID,
    "process_created_at": "2026-09-21T00:00:00+00:00",
    "executable_identity": "a" * 64,
}
IDENTITY = {**PROCESS, "plugin_session_nonce": str(uuid.uuid4())}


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
    key = Path(result["config"]["secret_ref"][5:])
    key.parent.mkdir(parents=True, exist_ok=True)
    key.write_bytes(SECRET)
    return result


@pytest.fixture
def registration(deployment, tmp_path):
    """The host registry entry the reviewed seam checks before it may click anything."""
    path = tmp_path / "pluginSettings.json"
    path.write_text(
        json.dumps(
            {
                "plugins": [
                    {
                        "m_PlugInTitle": ui_worker.PLUGIN_TITLE,
                        "m_SourceType": "script",
                        "m_SourcePath": deployment["wrapper_path"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    return path


def _publish(deployment, registration, *, lifetime_seconds=30):
    return prepare_bootstrap_trigger(
        deployment["sidecar_path"],
        process=PROCESS,
        wrapper_path=deployment["wrapper_path"],
        bundle_id=deployment["bundle_id"],
        expected_wrapper_sha256=deployment["wrapper_sha256"],
        registration_path=registration,
        lifetime_seconds=lifetime_seconds,
    )


def _dispatcher(client, deployment, registration, *, reuse_pending):
    return client.bootstrap_dispatcher(
        sidecar_path=deployment["sidecar_path"],
        wrapper_path=deployment["wrapper_path"],
        bundle_id=deployment["bundle_id"],
        expected_wrapper_sha256=deployment["wrapper_sha256"],
        registration_path=registration,
        reuse_pending=reuse_pending,
    )


def _fake_run(monkeypatch):
    calls = []

    def capture(self, action, request_id, timeout=None, **kwargs):
        calls.append({"action": action, "request_id": request_id, "timeout": timeout})
        return ui_worker.collect_action_evidence(request_id, None, attempted=True)

    monkeypatch.setattr(UIWorkerClient, "_run", capture)
    monkeypatch.setattr(
        "marvd_mcp.shared.bootstrap.observe_process_identity", lambda pid: dict(PROCESS)
    )
    return calls


def test_a_failed_job_reports_the_refusals_own_reason_code():
    """Regression: every delivery failure settled as the class name BootstrapMismatch."""
    assert exception_reason_code(BootstrapMismatch("BOOTSTRAP_STALE")) == "BOOTSTRAP_STALE"
    assert exception_reason_code(ValueError("JOB_CONTEXT_REQUIRED")) == "JOB_CONTEXT_REQUIRED"
    assert (
        exception_reason_code(ui_worker.UIWorkerError("UI_FOCUS_MISMATCH")) == "UI_FOCUS_MISMATCH"
    )
    assert (
        exception_reason_code(RuntimeError("INSTANCE_BUSY: writer row requires release"))
        == "RuntimeError"
    )


def test_the_job_row_carries_the_delivery_refusal(tmp_path):
    store = JobStore(tmp_path)

    def runner(job):
        raise BootstrapMismatch("UI_FOCUS_MISMATCH")

    store.submit("domain.read", {"workflows": ["scene_info"]})
    settled = JobWorker(store, runner=runner).run_once()
    assert settled["state"] == "unknown"
    assert settled["result"]["reason_code"] == "UI_FOCUS_MISMATCH"
    assert settled["result"]["error"] == "BootstrapMismatch"
    assert settled["result"]["classification"] == "exception_after_submission"


def test_prepare_refuses_to_overwrite_a_live_intent(deployment, registration):
    """A second publication of one challenge is refused, and the live file is left untouched."""
    _publish(deployment, registration)
    trigger = bootstrap_trigger_path(deployment["sidecar_path"], PID)
    published = trigger.read_bytes()
    with pytest.raises(BootstrapMismatch, match="BOOTSTRAP_INTENT_STILL_PENDING"):
        _publish(deployment, registration)
    assert trigger.read_bytes() == published


def test_a_live_intent_is_redelivered_verbatim_and_never_replaced(
    deployment, registration, monkeypatch
):
    """A re-delivered wake carries the same signed challenge; clicking grants nothing new."""
    calls = _fake_run(monkeypatch)
    client = UIWorkerClient(PID, timeout=5.0)
    ticket = _publish(deployment, registration)
    trigger = bootstrap_trigger_path(deployment["sidecar_path"], PID)
    published = trigger.read_bytes()

    with pytest.raises(BootstrapMismatch, match="BOOTSTRAP_INTENT_STILL_PENDING"):
        _dispatcher(client, deployment, registration, reuse_pending=False)
    assert calls == [], "a refused publication must not click"

    reply = _dispatcher(client, deployment, registration, reuse_pending=True)
    assert reply["bootstrap_challenge"] == ticket["challenge"]
    assert reply["bootstrap_intent_reused"] is True
    assert calls[0]["request_id"] == ticket["challenge"]
    assert trigger.read_bytes() == published, "the live intent is re-delivered, never rewritten"


def _evidence(reason_code, attempted):
    return ui_worker.collect_action_evidence(str(uuid.uuid4()), reason_code, attempted=attempted)


def test_the_state_database_opens_while_another_connection_is_reading(tmp_path):
    """Regression: a fail-fast open in rollback-journal mode silently skipped v4 commands.

    The broker reads this database while a command is in flight, so the kernel's open (a write
    transaction) used to raise "database is locked" before its dispatch and leave the command
    issued. The measured failure is reproduced here as a held reader; the database is WAL now, so
    readers no longer block that open.
    """
    path = tmp_path / "state-v3.sqlite3"
    StateDatabase(path, clock=time.time)
    reader = sqlite3.connect(path, timeout=0, isolation_level=None)
    reader.execute("BEGIN")
    reader.execute("SELECT COUNT(*) FROM commands_v4").fetchone()
    try:
        StateDatabase(path, clock=time.time, busy_timeout=0)
        opened = StateDatabase(path, clock=time.time)
    finally:
        reader.execute("COMMIT")
        reader.close()
    with opened.connection() as connection:
        assert str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"


class _RefreshingBridge:
    """The attributes NativeBridge.session() uses for a refresh, and nothing else."""

    # The production property, so the installation the UI worker receives is derived from the
    # deployment exactly as NativeBridge derives it.
    ui_installation = native_runtime.NativeBridge.ui_installation

    def __init__(self, deployment):
        self.deployment = dict(deployment)
        self.profile = {"title": None}
        self._database = None
        self._sessions = {}
        self.session_id = "delivery-regression"
        import tempfile

        # session() looks for an incident context under the authority root; none exists here.
        self._authority_root = Path(tempfile.mkdtemp(prefix="m07d-authority-"))
        self._incident_context = None  # NativeBridge.__init__ default: no incident control
        # NativeBridge.root is the state root; a stale probe first looks for a resident pump
        # record under root/pumps/<pid>.json. None exists here, so the UI bootstrap path runs.
        self.root = Path(tempfile.mkdtemp(prefix="m07d-state-"))

    def verify_authority_root(self):
        return self._authority_root


@pytest.fixture
def bridge(monkeypatch, registration):
    """The stale probe, the patched public registration path and an observed challenge list."""
    monkeypatch.setattr(native_runtime, "BOOTSTRAP_DELIVERY_BACKOFF_SECONDS", 0.0)
    monkeypatch.setattr("marvd_mcp.config.PUBLIC_PLUGIN_SETTINGS", registration, raising=False)
    monkeypatch.setattr("marvd_mcp.process.select_instance", lambda pid: {"pid": PID})
    probes = []

    def probe(sidecar_path, *, pid, expected_challenge=None, **kwargs):
        probes.append(expected_challenge)
        if expected_challenge is None:
            raise BootstrapMismatch("BOOTSTRAP_STALE")
        return {"instance": dict(IDENTITY), "bootstrap_challenge": expected_challenge}

    monkeypatch.setattr(native_runtime, "bootstrap_probe", probe)
    return probes


def _bridge_with(monkeypatch, deployment, replies):
    bridge = _RefreshingBridge(
        {
            key: deployment[key]
            for key in ("sidecar_path", "wrapper_path", "bundle_id", "wrapper_sha256")
        }
    )
    calls, challenge = [], str(uuid.uuid4())

    class FakeClient:
        """Publishes one challenge, then re-delivers that same live one, as the client does."""

        def __init__(self, *args, **kwargs):
            self.args, self.kwargs = args, kwargs

        def bootstrap_dispatcher(self, **kwargs):
            calls.append(kwargs)
            reply = dict(replies[min(len(calls) - 1, len(replies) - 1)])
            reply["bootstrap_challenge"] = challenge
            reply["bootstrap_intent_reused"] = len(calls) > 1
            return reply

    monkeypatch.setattr(native_runtime, "UIWorkerClient", FakeClient)
    return bridge, calls, challenge


def test_a_pre_click_refusal_is_retried_once_with_the_same_live_intent(
    monkeypatch, deployment, bridge
):
    bridge_obj, calls, challenge = _bridge_with(
        monkeypatch, deployment, [_evidence("UI_FOCUS_MISMATCH", False), _evidence(None, True)]
    )
    session = native_runtime.NativeBridge.session(bridge_obj, None)
    assert session.instance.pid == PID
    assert len(calls) == 2 and all(call["reuse_pending"] is True for call in calls)
    assert bridge == [None, challenge]


def test_a_delivered_click_is_never_repeated(monkeypatch, deployment, bridge):
    bridge_obj, calls, _ = _bridge_with(
        monkeypatch, deployment, [_evidence("UI_WORKER_TIMEOUT", True)]
    )
    with pytest.raises(BootstrapMismatch, match="UI_WORKER_TIMEOUT"):
        native_runtime.NativeBridge.session(bridge_obj, None)
    assert len(calls) == 1


def test_repeated_pre_click_refusals_stop_with_their_own_code(monkeypatch, deployment, bridge):
    bridge_obj, calls, _ = _bridge_with(
        monkeypatch,
        deployment,
        [
            _evidence("UI_OWNER_WINDOW_AMBIGUOUS", False),
            _evidence("UI_OWNER_WINDOW_AMBIGUOUS", False),
        ],
    )
    with pytest.raises(BootstrapMismatch, match="UI_OWNER_WINDOW_AMBIGUOUS"):
        native_runtime.NativeBridge.session(bridge_obj, None)
    assert len(calls) == native_runtime.BOOTSTRAP_DELIVERY_ATTEMPTS == 2
