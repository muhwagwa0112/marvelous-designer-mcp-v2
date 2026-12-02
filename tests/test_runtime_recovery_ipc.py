"""Offline contract tests for authoring request recovery in DispatcherClient."""

from __future__ import annotations

import os
import uuid

import pytest

from marvd_mcp import ipc
from marvd_mcp.atomic import atomic_write_json, read_json
from marvd_mcp.ipc import DispatcherClient
from marvd_mcp.models import DispatchOperation, Risk
from marvd_mcp.security import sign_mapping
from marvd_mcp.ui_bootstrap import BootstrapError

SECRET = b"r" * 32
PING = DispatchOperation(kind="workflow", capability_id="workflow.ping", workflow="ping")
MUTATE = DispatchOperation(
    kind="api",
    capability_id="api.pattern_api.MovePatternPoint",
    module="pattern_api",
    function="MovePatternPoint",
    args=[0, 0, 1.0, 2.0],
)


@pytest.fixture
def alive(monkeypatch):
    state = {"value": "alive"}
    monkeypatch.setattr(
        DispatcherClient, "_process_state", staticmethod(lambda pid, instance: state["value"])
    )
    return state


def _client(root, trigger, **kwargs):
    return DispatcherClient(
        trigger,
        secret=SECRET,
        requests_dir=root / "requests",
        responses_dir=root / "responses",
        **kwargs,
    )


def _respond(root, request_id, *, status="ok", result=True, secret=SECRET, **overrides):
    request = read_json(root / "transport_requests" / f"{request_id}.json")
    operation = request["operation"]
    response = {
        "status": status,
        "request_id": request_id,
        "capability_id": operation["capability_id"],
        "route": "python_api" if operation["kind"] == "api" else "workflow",
        "changed": False,
        "result": result,
        "artifacts": [],
        "evidence": [],
        "warnings": [],
        "duration_ms": 1,
        "scene_fingerprint": None,
        "error": None,
        **overrides,
    }
    response["signature"] = sign_mapping(response, secret)
    atomic_write_json(root / "responses" / f"{request_id}.json", response)
    return response


def _snapshot(root):
    return sorted(
        (str(path.relative_to(root)), path.stat().st_mtime_ns, path.stat().st_size)
        for path in root.rglob("*")
        if path.is_file()
    )


def test_timeout_settles_later_from_signed_response_without_replay(tmp_path, alive):
    calls = []
    client = _client(tmp_path, calls.append)
    first = client.submit(MUTATE, Risk.MUTATING, timeout=0.15)
    request_id = first["request_id"]
    assert first["status"] == "unknown_outcome"
    assert first["authenticated_response"] is False
    assert first["transport_state"] == "native_busy"
    assert first["changed"] is True and first["effect_state"] == "unknown"
    assert first["automatic_retry_allowed"] is False
    assert calls == [request_id]
    assert (tmp_path / "transport_requests" / f"{request_id}.json").is_file()
    assert (tmp_path / "transport_pending" / f"{request_id}.json").is_file()

    # Unsettled work blocks fresh dispatch for the same target and never re-triggers.
    busy = client.submit(PING, Risk.READ_ONLY, timeout=0.15)
    assert busy["status"] == "precondition_failed"
    assert busy["transport_state"] == "native_busy"
    assert busy["pending_request_ids"] == [request_id]
    assert calls == [request_id]
    assert not (tmp_path / "requests" / f"{busy['request_id']}.json").exists()

    _respond(tmp_path, request_id)
    # A separate observation-only client sees the response across sessions.
    observer = DispatcherClient.observer(tmp_path, secret=SECRET)
    before = _snapshot(tmp_path)
    late = observer.observe(request_id)
    assert _snapshot(tmp_path) == before  # Observation leaves runtime files unchanged.
    assert late["status"] == "ok" and late["authenticated_response"] is True
    assert late["transport_state"] == "responded"
    assert late["request_provenance"]["request_id"] == request_id
    assert "signature" not in late

    # The writable client retires the pending marker but keeps the signed response.
    assert client.observe(request_id)["transport_state"] == "responded"
    assert not (tmp_path / "transport_pending" / f"{request_id}.json").exists()
    assert (tmp_path / "responses" / f"{request_id}.json").is_file()
    assert client.pending() == []
    assert calls == [request_id]


def test_exited_target_does_not_block_new_dispatch(tmp_path, alive):
    calls = []
    client = _client(tmp_path, calls.append)
    first = client.submit(MUTATE, Risk.MUTATING, timeout=0.1)
    alive["value"] = "exited"
    observed = DispatcherClient.observer(tmp_path, secret=SECRET).observe(first["request_id"])
    assert observed["status"] == "unknown_outcome"
    assert observed["transport_state"] == "target_exited"
    assert observed["effect_state"] == "unknown"
    assert observed["authenticated_response"] is False
    # Dead targets stay inspectable, but their pending marker is retired.
    assert [item["transport_state"] for item in client.pending()] == ["target_exited"]
    assert not (tmp_path / "transport_pending" / f"{first['request_id']}.json").exists()
    refused = client.submit(PING, Risk.READ_ONLY, timeout=0.1)
    assert refused["transport_state"] == "target_exited"
    assert refused["status"] == "precondition_failed"
    assert calls == [first["request_id"]]
    # A new process instance at that PID is not blocked by the old unsettled request.
    alive["value"] = "replaced"
    second = client.submit(PING, Risk.READ_ONLY, timeout=0.1)
    assert second["transport_state"] != "native_busy"
    assert calls == [first["request_id"], second["request_id"]]


def test_replaced_target_reports_replacement(tmp_path, alive):
    client = _client(tmp_path, lambda request_id: None)
    first = client.submit(MUTATE, Risk.MUTATING, timeout=0.1)
    alive["value"] = "replaced"
    observed = client.observe(first["request_id"])
    assert observed["transport_state"] == "target_replaced"
    assert observed["status"] == "unknown_outcome"


def test_publication_failure_is_not_submitted_and_never_triggers(tmp_path, alive, monkeypatch):
    calls = []
    client = _client(tmp_path, calls.append)

    real_replace = os.replace

    def refuse(source, target):
        if str(source).endswith(".unpublished"):
            raise PermissionError("queue locked")
        real_replace(source, target)

    monkeypatch.setattr(ipc.os, "replace", refuse)
    result = client.submit(MUTATE, Risk.MUTATING, timeout=0.5)
    monkeypatch.setattr(ipc.os, "replace", real_replace)
    assert result["status"] == "precondition_failed"
    assert result["transport_state"] == "not_submitted"
    assert result["changed"] is False and result["effect_state"] == "none"
    assert calls == []
    request_id = result["request_id"]
    assert not (tmp_path / "requests" / f"{request_id}.json").exists()
    assert not list((tmp_path / "requests").glob(".*.unpublished"))
    observed = client.observe(request_id)
    assert observed["transport_state"] == "not_submitted"
    assert observed["status"] == "precondition_failed"
    assert observed["changed"] is False
    assert client.pending() == []


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"capability_id": "workflow.other"}, "capability_id"),
        ({"route": "python_api"}, "route"),
        ({"status": "maybe"}, "Unknown response status"),
    ],
)
def test_mismatched_response_is_rejected_as_unknown(tmp_path, alive, overrides, message):
    client = _client(tmp_path, lambda request_id: None)
    first = client.submit(PING, Risk.READ_ONLY, timeout=0.1)
    _respond(tmp_path, first["request_id"], **overrides)
    observed = client.observe(first["request_id"])
    assert observed["authenticated_response"] is False
    assert observed["status"] == "unknown_outcome"
    assert message in observed["error"]


def test_forged_response_signature_is_rejected(tmp_path, alive):
    client = _client(tmp_path, lambda request_id: None)
    first = client.submit(PING, Risk.READ_ONLY, timeout=0.1)
    _respond(tmp_path, first["request_id"], secret=b"x" * 32)
    observed = client.observe(first["request_id"])
    assert observed["authenticated_response"] is False
    assert "signature" in observed["error"]
    # A read-only request has no unknown native effect.
    assert observed["changed"] is False and observed["effect_state"] == "none"


def test_response_delivered_during_wait_is_returned(tmp_path, alive):
    root = tmp_path

    def trigger(request_id):
        _respond(root, request_id, result={"pong": True})

    result = _client(root, trigger).submit(PING, Risk.READ_ONLY, timeout=1)
    assert result["status"] == "ok"
    assert result["result"] == {"pong": True}
    assert result["authenticated_response"] is True


def test_forged_request_cannot_be_observed(tmp_path):
    request_id = str(uuid.uuid4())
    directory = tmp_path / "transport_requests"
    directory.mkdir()
    atomic_write_json(
        directory / f"{request_id}.json", {"request_id": request_id, "signature": "0"}
    )
    observer = DispatcherClient.observer(tmp_path, secret=SECRET)
    with pytest.raises(ValueError, match="signature"):
        observer.observe(request_id)
    with pytest.raises(LookupError):
        observer.observe(str(uuid.uuid4()))


@pytest.mark.parametrize(
    "request_id",
    ["../secret", "not-a-uuid", pytest.param(str(uuid.uuid4()).upper(), id="uppercase-uuid"), 7],
)
def test_request_ids_must_be_canonical_uuids(tmp_path, request_id):
    observer = DispatcherClient.observer(tmp_path, secret=SECRET)
    with pytest.raises(ValueError):
        observer.observe(request_id)


def test_observer_requires_existing_secret_and_cannot_submit(tmp_path):
    with pytest.raises(FileNotFoundError):
        DispatcherClient.observer(tmp_path)
    (tmp_path / "secret.bin").write_bytes(b"short")
    with pytest.raises(ValueError, match="too short"):
        DispatcherClient.observer(tmp_path)
    (tmp_path / "secret.bin").write_bytes(SECRET)
    observer = DispatcherClient.observer(tmp_path)
    with pytest.raises(RuntimeError, match="Observation-only"):
        observer.submit(PING, Risk.READ_ONLY, timeout=1)
    with pytest.raises(ValueError):
        DispatcherClient(lambda request_id: None, secret=SECRET, read_only=True)
    assert not (tmp_path / "requests").exists()


def test_pid_scoped_observer_rejects_other_targets(tmp_path, alive, monkeypatch):
    import marvd_mcp.shared.pump_protocol as pump_protocol

    client = _client(tmp_path, None, pid=4242)
    pump = {"instance": {"pid": 4242, "process_start_time": 1}, "busy": False}
    client._ensure_pump = lambda request_id, deadline: pump
    # The frozen request's exact instance is rechecked immediately before publication.
    client._read_pump = lambda: pump
    monkeypatch.setattr(pump_protocol, "wake_pump", lambda info: True)
    monkeypatch.setattr(pump_protocol, "read_pump", lambda *args, **kwargs: None)
    first = client.submit(PING, Risk.READ_ONLY, timeout=0.1)
    assert first["status"] == "unknown_outcome"
    other = DispatcherClient.observer(tmp_path, pid=999, secret=SECRET)
    with pytest.raises(ValueError, match="PID mismatch"):
        other.observe(first["request_id"])
    same = DispatcherClient.observer(tmp_path, pid=4242, secret=SECRET)
    assert same.observe(first["request_id"])["target_pid"] == 4242


def test_busy_pump_refuses_before_publication(tmp_path, alive, monkeypatch):
    client = _client(tmp_path, None, pid=4242)
    client._ensure_pump = lambda request_id, deadline: {
        "instance": {"pid": 4242, "process_start_time": 1},
        "busy": True,
    }
    result = client.submit(MUTATE, Risk.MUTATING, timeout=0.5)
    assert result["status"] == "precondition_failed"
    assert result["transport_state"] == "native_busy"
    assert not list((tmp_path / "requests").glob("*.json"))


@pytest.fixture
def no_pump(monkeypatch):
    import marvd_mcp.shared.pump_protocol as pump_protocol

    monkeypatch.setattr(pump_protocol, "process_start_time", lambda pid: 77)
    monkeypatch.setattr(DispatcherClient, "_read_pump", lambda self: None)


def test_uncertain_bootstrap_is_never_repeated(tmp_path, no_pump):
    calls = []

    def bootstrap(request_id):  # Legacy single-argument convention.
        calls.append(request_id)
        raise TypeError("raised after the menu click")

    client = _client(tmp_path, None, pid=4242, bootstrap=bootstrap)
    with pytest.raises(TypeError, match="after the menu click"):
        client._ensure_pump("a", ipc.time.monotonic() + 1)
    assert calls == ["a"]  # The TypeError did not select another calling convention.
    with pytest.raises(RuntimeError, match="STARTUP_UNCERTAIN"):
        client._ensure_pump("b", ipc.time.monotonic() + 1)
    assert calls == ["a"]


def test_bootstrap_known_undelivered_can_be_attempted_again(tmp_path, no_pump):
    calls = []

    def bootstrap(request_id, timeout=30.0):
        calls.append((request_id, timeout))
        raise BootstrapError("dialog open", delivery_uncertain=False)

    client = _client(tmp_path, None, pid=4242, bootstrap=bootstrap)
    for request_id in ("a", "b"):
        with pytest.raises(BootstrapError):
            client._ensure_pump(request_id, ipc.time.monotonic() + 5)
    assert [call[0] for call in calls] == ["a", "b"]
    assert all(0 < call[1] <= 5 for call in calls)  # The remaining deadline is forwarded.


def test_bootstrap_exit_during_startup_is_reported(tmp_path, no_pump, monkeypatch):
    monkeypatch.setattr(
        DispatcherClient, "_process_state", staticmethod(lambda pid, instance: "exited")
    )
    client = _client(tmp_path, None, pid=4242, bootstrap=lambda request_id, timeout: None)
    with pytest.raises(RuntimeError, match="TARGET_EXITED"):
        client._ensure_pump("a", ipc.time.monotonic() + 1)
