"""Offline engine tests for authoring request status, simulation limits and transactions."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import marvd_mcp.shared.pump_protocol as pump_protocol
from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.engine import Engine
from marvd_mcp.ipc import DispatcherClient
from marvd_mcp.models import DispatchOperation, Risk

SECRET = b"e" * 32


@pytest.fixture
def engine(tmp_path):
    engine = Engine(create_offline_runtime(state_root=tmp_path))
    engine.context.mode = "windows_legacy"
    return engine


class _NoDispatch:
    pid = 4242

    def submit(self, *args, **kwargs):
        raise AssertionError("native work must not be dispatched")


@pytest.mark.parametrize("args", [[11], [0], [True]])
def test_large_raw_simulate_is_refused_before_native_entry(engine, monkeypatch, args):
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: _NoDispatch())
    result = engine.api_invoke("utility_api", "Simulate", args)
    assert result["status"] == "precondition_failed"
    assert "SIMULATION_BATCH_REQUIRED" in result["error"]


def test_request_status_without_transport_state_is_not_retryable(engine):
    result = engine.request_status("00000000-0000-4000-8000-000000000000")
    assert result["status"] == "precondition_failed"
    assert result["automatic_retry_allowed"] is False
    assert engine.transport_status() == {"status": "not_initialized", "pending": []}


def test_request_status_observes_signed_request_without_bootstrap(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(
        DispatcherClient, "_process_state", staticmethod(lambda pid, instance: "alive")
    )
    (tmp_path / "secret.bin").write_bytes(SECRET)
    triggered = []
    client = DispatcherClient(
        triggered.append,
        secret=SECRET,
        requests_dir=tmp_path / "requests",
        responses_dir=tmp_path / "responses",
    )
    operation = DispatchOperation(kind="workflow", capability_id="workflow.ping", workflow="ping")
    first = client.submit(operation, Risk.MUTATING, timeout=0.1)
    status = engine.request_status(first["request_id"])
    assert status["status"] == "unknown_outcome"
    assert status["transport_state"] == "native_busy"
    transport = engine.transport_status()
    assert transport["status"] == "ok" and transport["pending_count"] == 1
    assert len(triggered) == 1
    assert engine.request_status("not-a-uuid")["status"] == "precondition_failed"
    assert engine.request_status(first["request_id"], pid=0)["status"] == "precondition_failed"


def test_qualified_runtime_has_no_authoring_request_status(engine):
    engine.context.bridge = object()
    result = engine.request_status("00000000-0000-4000-8000-000000000000")
    assert result["reason_code"] == "AUTHORING_TRANSPORT_REQUIRED"
    assert engine.transport_status() == {"status": "not_applicable"}


def _transaction_runtime(engine, monkeypatch, *, start_time):
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: SimpleNamespace(pid=4242))
    monkeypatch.setattr(pump_protocol, "process_start_time", lambda pid: start_time["value"])
    checkpoints = []
    monkeypatch.setattr(
        engine,
        "_automatic_checkpoint",
        lambda pid, timeout: (
            checkpoints.append(pid)
            or {
                "status": "ok",
                "result": {"path": f"C:/checkpoint-{len(checkpoints)}.zprj"},
            }
        ),
    )
    return checkpoints


def test_transaction_from_exited_process_is_interrupted_not_reused(engine, monkeypatch):
    start = {"value": 100}
    checkpoints = _transaction_runtime(engine, monkeypatch, start_time=start)
    first = engine.transaction_begin()
    assert first["status"] == "ok"
    old = engine.transactions.active()
    assert (old.target_pid, old.process_start_time) == (4242, 100)

    state = {"value": "alive"}
    monkeypatch.setattr(
        DispatcherClient, "_process_state", staticmethod(lambda pid, instance: state["value"])
    )
    assert engine.transaction_begin()["status"] == "precondition_failed"

    # A replaced MD process does not suppress checkpoints for the new instance.
    start["value"] = 200
    assert engine._active_transaction_for(None) is None
    state["value"] = "replaced"
    second = engine.transaction_begin()
    assert second["status"] == "ok"
    assert engine.transactions.get(old.id).status == "interrupted"
    assert engine.transactions.get(old.id).checkpoint_path == "C:/checkpoint-1.zprj"
    current = engine.transactions.active()
    assert current.id != old.id and current.process_start_time == 200
    state["value"] = "alive"  # the new transaction's own process is running
    assert engine._active_transaction_for(None).id == current.id
    assert checkpoints == [4242, 4242]


def test_transaction_store_rejects_non_terminal_status(engine):
    transaction = engine.transactions.begin(None, None)
    with pytest.raises(ValueError):
        engine.transactions.set_status(transaction.id, "active")


def test_orphaned_transaction_is_settled_by_every_reader_not_only_begin(engine, monkeypatch):
    """A transaction of an exited MD process must not block batch edits or status forever."""
    old = engine.transactions.begin(
        "C:/orphan.zprj", "f" * 64, target_pid=26652, process_start_time=134356455571466780
    )
    state = {"value": "alive"}
    monkeypatch.setattr(
        DispatcherClient, "_process_state", staticmethod(lambda pid, instance: state["value"])
    )
    assert engine.active_transaction().id == old.id  # a live owner keeps its transaction
    state["value"] = "exited"
    assert engine.active_transaction() is None
    assert engine.transactions.get(old.id).status == "interrupted"
    assert engine.transactions.get(old.id).checkpoint_path == "C:/orphan.zprj"
