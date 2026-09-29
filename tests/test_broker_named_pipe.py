"""Pipe transport rules for the resident broker (LR19): frames, peers and refusals."""

import threading

import pytest

from marvd_mcp.broker import named_pipe


def test_frame_round_trip_and_bounds():
    frame = named_pipe.encode_frame({"op": "ping", "args": {"n": 1}})
    assert named_pipe.decode_frame(frame[4:]) == {"op": "ping", "args": {"n": 1}}
    with pytest.raises(named_pipe.FrameRejected) as too_large:
        named_pipe.encode_frame({"blob": "x" * 4096}, max_bytes=1024)
    assert too_large.value.reason_code == "frame_too_large"
    with pytest.raises(named_pipe.FrameRejected) as malformed:
        named_pipe.decode_frame(b"not json")
    assert malformed.value.reason_code == "frame_malformed"
    with pytest.raises(named_pipe.FrameRejected):
        named_pipe.decode_frame(b"[]")


def test_declared_length_rejects_oversize_without_reading_the_body():
    header = (4096).to_bytes(4, "big")
    with pytest.raises(named_pipe.FrameRejected) as rejected:
        named_pipe.declared_length(header, max_bytes=1024)
    assert rejected.value.reason_code == "frame_too_large"
    assert named_pipe.declared_length((512).to_bytes(4, "big"), max_bytes=1024) == 512


def test_authorize_refuses_other_user_or_session():
    mine = named_pipe.PeerIdentity(pid=1, sid="S-1-5-21-1", session_id=2)
    assert named_pipe.authorize(mine, mine) is None
    assert named_pipe.authorize(None, mine) == "peer_identity_unavailable"
    other_user = named_pipe.PeerIdentity(pid=1, sid="S-1-5-21-2", session_id=2)
    assert named_pipe.authorize(other_user, mine) == "peer_user_mismatch"
    other_session = named_pipe.PeerIdentity(pid=1, sid="S-1-5-21-1", session_id=3)
    assert named_pipe.authorize(other_session, mine) == "peer_session_mismatch"


def test_pipe_mode_refuses_remote_clients():
    import win32pipe

    assert named_pipe.pipe_mode() & win32pipe.PIPE_REJECT_REMOTE_CLIENTS
    assert named_pipe.open_mode() == win32pipe.PIPE_ACCESS_DUPLEX


def test_pipe_name_is_stable_and_root_specific(tmp_path):
    first = named_pipe.pipe_name(tmp_path)
    assert first == named_pipe.pipe_name(tmp_path)
    assert first != named_pipe.pipe_name(tmp_path / "other")
    assert first.startswith(named_pipe.PIPE_PREFIX)


def _serve(name, handler, stop):
    server = named_pipe.PipeServer(name, handler)
    thread = threading.Thread(target=server.serve_forever, args=(stop,), daemon=True)
    thread.start()
    return server, thread


def test_round_trip_answers_with_the_peer_identity(tmp_path):
    name = named_pipe.pipe_name(tmp_path)
    stop = threading.Event()
    seen = {}

    def handler(request, peer):
        seen["peer"] = peer
        return {"status": "ok", "echo": request.get("args")}

    server, thread = _serve(name, handler, stop)
    try:
        answer = named_pipe.call(name, {"op": "ping", "args": {"x": 1}}, wait_ms=5000)
    finally:
        stop.set()
        server.wake()
        thread.join(5.0)
    assert answer == {"status": "ok", "echo": {"x": 1}}
    assert seen["peer"].pid == __import__("os").getpid()
    assert seen["peer"].sid == named_pipe.current_identity().sid


def test_oversize_frame_is_refused_before_it_is_parsed(tmp_path):
    """A peer that announces a 1 MiB frame gets a refusal, not a buffer (LR19)."""
    import win32file

    name = named_pipe.pipe_name(tmp_path)
    stop = threading.Event()
    handled = []

    def handler(request, peer):  # pragma: no cover - must not be reached
        handled.append(request)
        return {"status": "ok"}

    server, thread = _serve(name, handler, stop)
    try:
        handle = named_pipe.connect(name, wait_ms=5000)
        try:
            win32file.WriteFile(handle, (1024 * 1024).to_bytes(4, "big") + b"x" * 32)
            answer = named_pipe.read_frame(handle)
        finally:
            win32file.CloseHandle(handle)
    finally:
        stop.set()
        server.wake()
        thread.join(5.0)
    assert answer == {"status": "rejected", "reason_code": "frame_too_large"}
    assert handled == []


def test_call_reports_unavailable_when_no_broker_listens(tmp_path):
    with pytest.raises(named_pipe.BrokerUnavailable):
        named_pipe.call(named_pipe.pipe_name(tmp_path), {"op": "ping"}, wait_ms=200)
