"""Windows named-pipe transport for the resident broker (LR19).

Scope is deliberately narrow: one broker per user logon session, reachable only by processes
that already run as the same user inside the same session. Remote pipe clients are refused by a
kernel flag, the peer's user SID and logon session are checked against our own before a request
is parsed, and every frame is length-prefixed so an oversized payload is rejected before it is
read. Isolation from hostile code running as the same user is *not* claimed.
"""

from __future__ import annotations

import contextlib
import json
import os
import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# One length prefix per frame; the body is UTF-8 JSON. 256 KiB matches the dispatcher budget and
# bounds what a peer can make the broker buffer.
MAX_FRAME_BYTES = 262144
_LENGTH = struct.Struct(">I")
PIPE_PREFIX = r"\\.\pipe\marvd-mcp-broker-"
_BUFFER_BYTES = 65536
_CLIENT_WAIT_MS = 5000
ERROR_PIPE_CONNECTED = 535
ERROR_PIPE_BUSY = 231
ERROR_NO_DATA = 232
ERROR_BROKEN_PIPE = 109


class BrokerUnavailable(RuntimeError):
    """No broker answered on the pipe (not running, restarting or otherwise unreachable)."""


class FrameRejected(RuntimeError):
    """A frame was refused before its contents were trusted."""

    def __init__(self, reason_code: str, *, detail: str = "") -> None:
        super().__init__(reason_code + (": " + detail if detail else ""))
        self.reason_code = reason_code


@dataclass(frozen=True)
class PeerIdentity:
    pid: int
    sid: str
    session_id: int


def encode_frame(payload: dict[str, Any], *, max_bytes: int = MAX_FRAME_BYTES) -> bytes:
    try:
        body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise FrameRejected("frame_not_encodable", detail=str(error)) from None
    if len(body) > max_bytes:
        raise FrameRejected("frame_too_large", detail=f"{len(body)}>{max_bytes}")
    return _LENGTH.pack(len(body)) + body


def decode_frame(body: bytes, *, max_bytes: int = MAX_FRAME_BYTES) -> dict[str, Any]:
    if len(body) > max_bytes:
        raise FrameRejected("frame_too_large", detail=f"{len(body)}>{max_bytes}")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise FrameRejected("frame_malformed", detail=str(error)) from None
    if not isinstance(payload, dict):
        raise FrameRejected("frame_malformed", detail="payload is not an object")
    return payload


def declared_length(header: bytes, *, max_bytes: int = MAX_FRAME_BYTES) -> int:
    """Validate the length prefix on its own so oversize frames never get read."""
    length = _LENGTH.unpack(header)[0]
    if length > max_bytes:
        raise FrameRejected("frame_too_large", detail=f"{length}>{max_bytes}")
    return length


def pipe_name(state_root: Path) -> str:
    """Stable pipe name for one broker state root (Windows pipe namespace is global)."""
    import hashlib

    resolved = Path(state_root).resolve()
    normalized = os.path.normcase(str(resolved))
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    return f"{PIPE_PREFIX}{digest}"


def current_identity() -> PeerIdentity:
    import win32api
    import win32con
    import win32security

    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    sid = win32security.ConvertSidToStringSid(
        win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    )
    session = int(win32security.GetTokenInformation(token, win32security.TokenSessionId))
    return PeerIdentity(pid=os.getpid(), sid=sid, session_id=session)


def _token_identity(pid: int) -> PeerIdentity:
    import win32api
    import win32con
    import win32security

    process = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    token = win32security.OpenProcessToken(process, win32con.TOKEN_QUERY)
    sid = win32security.ConvertSidToStringSid(
        win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    )
    session = int(win32security.GetTokenInformation(token, win32security.TokenSessionId))
    return PeerIdentity(pid=pid, sid=sid, session_id=session)


def peer_identity(handle) -> PeerIdentity:
    """Identity of the process on the other end of an accepted pipe connection."""
    import win32pipe

    return _token_identity(int(win32pipe.GetNamedPipeClientProcessId(handle)))


def authorize(peer: PeerIdentity | None, expected: PeerIdentity) -> str | None:
    """Return a reason code when the peer must be refused, else None."""
    if peer is None:
        return "peer_identity_unavailable"
    if peer.sid != expected.sid:
        return "peer_user_mismatch"
    if peer.session_id != expected.session_id:
        return "peer_session_mismatch"
    return None


def open_mode() -> int:
    import win32pipe

    return win32pipe.PIPE_ACCESS_DUPLEX


def pipe_mode() -> int:
    import win32pipe

    return (
        win32pipe.PIPE_TYPE_BYTE
        | win32pipe.PIPE_READMODE_BYTE
        | win32pipe.PIPE_WAIT
        | win32pipe.PIPE_REJECT_REMOTE_CLIENTS
    )


def security_attributes(sid: str | None = None):
    """DACL that grants the current user (only) full access to the pipe instance."""
    import win32con
    import win32security

    identity = current_identity()
    user = win32security.ConvertStringSidToSid(sid or identity.sid)
    dacl = win32security.ACL()
    dacl.AddAccessAllowedAce(win32security.ACL_REVISION, win32con.GENERIC_ALL, user)
    descriptor = win32security.SECURITY_DESCRIPTOR()
    descriptor.SetSecurityDescriptorDacl(1, dacl, 0)
    attributes = win32security.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR = descriptor
    return attributes


def read_exact(handle, count: int) -> bytes:
    import pywintypes
    import win32file

    chunks: list[bytes] = []
    remaining = count
    while remaining > 0:
        try:
            _, data = win32file.ReadFile(handle, remaining)
        except pywintypes.error as error:
            if error.winerror in (ERROR_BROKEN_PIPE, ERROR_NO_DATA):
                raise BrokerUnavailable("peer_closed") from None
            raise
        if not data:
            raise BrokerUnavailable("peer_closed")
        chunks.append(data)
        remaining -= len(data)
    return b"".join(chunks)


def read_frame(handle, *, max_bytes: int = MAX_FRAME_BYTES) -> dict[str, Any]:
    header = read_exact(handle, _LENGTH.size)
    return decode_frame(
        read_exact(handle, declared_length(header, max_bytes=max_bytes)), max_bytes=max_bytes
    )


def write_frame(handle, payload: dict[str, Any], *, max_bytes: int = MAX_FRAME_BYTES) -> None:
    import win32file

    win32file.WriteFile(handle, encode_frame(payload, max_bytes=max_bytes))


def connect(name: str, *, wait_ms: int = _CLIENT_WAIT_MS):
    """Connect to a broker pipe; raises BrokerUnavailable when no instance answers in time.

    The listener creates one pipe instance per request, so a client can arrive in the gap between
    two instances (ERROR_FILE_NOT_FOUND) or while the instance is busy (ERROR_PIPE_BUSY). Both are
    retried inside the caller's budget instead of being reported as "no broker".
    """
    import pywintypes
    import win32file
    import win32pipe

    deadline = time.monotonic() + max(0.0, wait_ms / 1000.0)
    while True:
        try:
            win32pipe.WaitNamedPipe(name, wait_ms)
            return win32file.CreateFile(
                name,
                win32file.GENERIC_READ | win32file.GENERIC_WRITE,
                0,
                None,
                win32file.OPEN_EXISTING,
                0,
                None,
            )
        except pywintypes.error as error:
            if error.winerror not in (2, ERROR_PIPE_BUSY) or time.monotonic() >= deadline:
                raise BrokerUnavailable(f"pipe_unavailable:{error.winerror}") from None
            time.sleep(0.02)


def call(
    name: str,
    payload: dict[str, Any],
    *,
    wait_ms: int = _CLIENT_WAIT_MS,
    max_bytes: int = MAX_FRAME_BYTES,
) -> dict[str, Any]:
    """One request/response round trip. Frame failures come back as reason codes."""
    import win32file

    handle = connect(name, wait_ms=wait_ms)
    try:
        try:
            write_frame(handle, payload, max_bytes=max_bytes)
        except FrameRejected as error:
            return {"status": "rejected", "reason_code": error.reason_code}
        try:
            return read_frame(handle, max_bytes=max_bytes)
        except FrameRejected as error:
            return {"status": "rejected", "reason_code": error.reason_code}
    finally:
        win32file.CloseHandle(handle)


class PipeServer:
    """Single-instance request loop for one broker. One peer at a time, by construction."""

    def __init__(
        self, name: str, handler, *, max_bytes: int = MAX_FRAME_BYTES, on_event=None
    ) -> None:
        self.name = name
        self.handler = handler
        self.max_bytes = max_bytes
        self.on_event = on_event or (lambda kind, detail=None: None)
        self.expected = current_identity()

    def _create(self):
        import win32pipe

        return win32pipe.CreateNamedPipe(
            self.name,
            open_mode(),
            pipe_mode(),
            1,
            _BUFFER_BYTES,
            _BUFFER_BYTES,
            _CLIENT_WAIT_MS,
            security_attributes(self.expected.sid),
        )

    def _accept(self, handle) -> None:
        """Block until a peer connects (or the pipe was already connected / closed)."""
        import pywintypes
        import win32pipe

        try:
            win32pipe.ConnectNamedPipe(handle, None)
        except pywintypes.error as error:
            if error.winerror == ERROR_PIPE_CONNECTED:
                return
            raise

    def _refuse(self, handle, reason_code: str) -> None:
        import win32file

        try:
            write_frame(
                handle, {"status": "rejected", "reason_code": reason_code}, max_bytes=self.max_bytes
            )
        except Exception:  # noqa: BLE001 - a refused peer may be gone already
            pass
        finally:
            with contextlib.suppress(Exception):
                win32file.FlushFileBuffers(handle)

    def serve_once(self) -> bool:
        """Accept and answer one request. Returns False when the peer never showed up."""
        import pywintypes
        import win32file
        import win32pipe

        handle = self._create()
        try:
            try:
                self._accept(handle)
            except pywintypes.error as error:
                self.on_event("accept_failed", {"winerror": error.winerror})
                return False
            try:
                peer = peer_identity(handle)
            except Exception as error:  # noqa: BLE001 - identity failure is itself a refusal
                self.on_event("peer_identity_unavailable", {"error": type(error).__name__})
                self._refuse(handle, "peer_identity_unavailable")
                return True
            refusal = authorize(peer, self.expected)
            if refusal is not None:
                self.on_event("peer_refused", {"reason_code": refusal, "peer_pid": peer.pid})
                self._refuse(handle, refusal)
                return True
            try:
                header = read_exact(handle, _LENGTH.size)
                length = declared_length(header, max_bytes=self.max_bytes)
            except FrameRejected as error:
                self.on_event(
                    "frame_refused", {"reason_code": error.reason_code, "peer_pid": peer.pid}
                )
                self._refuse(handle, error.reason_code)
                return True
            except BrokerUnavailable:
                return False
            body = read_exact(handle, length)
            try:
                request = decode_frame(body, max_bytes=self.max_bytes)
            except FrameRejected as error:
                self._refuse(handle, error.reason_code)
                return True
            try:
                response = self.handler(request, peer)
                if not isinstance(response, dict):
                    raise TypeError("HANDLER_RESPONSE_INVALID")
            except Exception as error:  # noqa: BLE001 - the pipe stays up and reports the failure
                response = {
                    "status": "error",
                    "reason_code": "handler_failed",
                    "error": type(error).__name__,
                    "message": str(error)[:400],
                }
            try:
                write_frame(handle, response, max_bytes=self.max_bytes)
            except FrameRejected:
                write_frame(
                    handle,
                    {"status": "rejected", "reason_code": "response_too_large"},
                    max_bytes=self.max_bytes,
                )
            # A peer that left without reading is not an error.
            with contextlib.suppress(Exception):
                win32file.FlushFileBuffers(handle)
            return True
        finally:
            with contextlib.suppress(Exception):
                win32pipe.DisconnectNamedPipe(handle)
            win32file.CloseHandle(handle)

    def wake(self) -> None:
        """Break a pending accept so the caller's serve loop can observe its stop flag."""
        import win32file

        try:
            handle = connect(self.name, wait_ms=50)
        except BrokerUnavailable:
            return
        try:
            write_frame(handle, {"op": "ping", "wake": True}, max_bytes=self.max_bytes)
        except Exception:  # noqa: BLE001 - the wake up only has to arrive
            pass
        finally:
            win32file.CloseHandle(handle)

    def serve_forever(self, stop) -> None:
        """Answer requests until stop is set (call wake() to release a pending accept)."""
        while not stop.is_set():
            try:
                self.serve_once()
            except Exception as error:  # noqa: BLE001 - keep the listener alive after a bad peer
                if stop.is_set():
                    return
                self.on_event("serve_error", {"error": type(error).__name__})
                time.sleep(0.05)
