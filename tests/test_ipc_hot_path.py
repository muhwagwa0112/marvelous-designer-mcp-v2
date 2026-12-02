"""Dispatch hot path: modal dialogs fail fast, a stale busy flag is waited out, and an old
heartbeat is refreshed instead of being reported as a broken bridge."""

from __future__ import annotations

import pytest

from marvd_mcp import ipc
from marvd_mcp.atomic import atomic_write_json
from marvd_mcp.ipc import DispatcherClient
from marvd_mcp.models import DispatchOperation, Risk
from marvd_mcp.security import sign_mapping

SECRET = b"h" * 32
MUTATE = DispatchOperation(
    kind="api",
    capability_id="api.pattern_api.SetPatternPieceName",
    module="pattern_api",
    function="SetPatternPieceName",
    args=[0, "A"],
)
INSTANCE = {"pid": 4242, "process_start_time": 1}


@pytest.fixture
def alive(monkeypatch):
    monkeypatch.setattr(
        DispatcherClient, "_process_state", staticmethod(lambda pid, instance: "alive")
    )


def client(root):
    return DispatcherClient(
        None,
        secret=SECRET,
        requests_dir=root / "requests",
        responses_dir=root / "responses",
        pid=4242,
    )


def test_modal_dialog_fails_fast_without_publishing(tmp_path, alive, monkeypatch):
    target = client(tmp_path)
    target._ensure_pump = lambda request_id, deadline: {
        "instance": INSTANCE,
        "busy": False,
        "modal": True,
    }
    monkeypatch.setattr(ipc, "_dialogs_of", lambda pid, detail=False: [{"title": "Warning"}])
    result = target.submit(MUTATE, Risk.MUTATING, timeout=30)
    assert result["status"] == "precondition_failed" and result["effect_state"] == "none"
    assert result["reason_code"] == "MD_MODAL_DIALOG_OPEN" and "'Warning'" in result["error"]
    assert result["duration_ms"] < 5000
    assert not list((tmp_path / "requests").glob("*.json"))


def test_a_busy_flag_that_clears_does_not_refuse(tmp_path, alive, monkeypatch):
    import marvd_mcp.shared.pump_protocol as pump_protocol

    target = client(tmp_path)
    target._ensure_pump = lambda request_id, deadline: {"instance": INSTANCE, "busy": True}
    reads = iter([{"instance": INSTANCE, "busy": True}, {"instance": INSTANCE, "busy": False}])
    monkeypatch.setattr(
        DispatcherClient,
        "_read_pump",
        lambda self: next(reads, {"instance": INSTANCE, "busy": False}),
    )
    monkeypatch.setattr(pump_protocol, "wake_pump", lambda info: True)
    result = target.submit(MUTATE, Risk.MUTATING, timeout=0.3)
    # Published and then unanswered (no MD here), instead of refused as NATIVE_BUSY.
    assert result["status"] == "unknown_outcome" and "NATIVE_BUSY" not in str(result["error"])
    assert list((tmp_path / "transport_requests").glob("*.json"))


def _previous_pump(root):
    from marvd_mcp.shared.pump_protocol import pump_path

    record = {"instance": INSTANCE, "heartbeat": 1.0}
    record["signature"] = sign_mapping(record, SECRET)
    atomic_write_json(pump_path(root, 4242), record)


def test_old_heartbeat_is_refreshed_before_giving_up(tmp_path, monkeypatch):
    import marvd_mcp.shared.pump_protocol as pump_protocol

    target = client(tmp_path)
    _previous_pump(tmp_path)
    monkeypatch.setattr(DispatcherClient, "_read_pump", lambda self: None)
    monkeypatch.setattr(pump_protocol, "process_start_time", lambda pid: 1)
    fresh = {"instance": INSTANCE, "busy": False}
    monkeypatch.setattr(pump_protocol, "refresh_pump", lambda *a, **k: fresh)
    assert target._ensure_pump("r", ipc.time.monotonic() + 5) is fresh


def test_unanswered_heartbeat_is_reported_as_busy_md(tmp_path, monkeypatch):
    import marvd_mcp.shared.pump_protocol as pump_protocol

    target = client(tmp_path)
    _previous_pump(tmp_path)
    monkeypatch.setattr(DispatcherClient, "_read_pump", lambda self: None)
    monkeypatch.setattr(pump_protocol, "process_start_time", lambda pid: 1)
    monkeypatch.setattr(pump_protocol, "refresh_pump", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="NATIVE_BUSY"):
        target._ensure_pump("r", ipc.time.monotonic() + 5)
