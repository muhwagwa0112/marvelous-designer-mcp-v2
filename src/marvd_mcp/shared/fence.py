"""Native fence and OS execution guard (R2).

Two separate jobs live here:

* :class:`InstanceGuard` - a Windows named mutex held *only* while a native call is inside the
  kernel, or while a recovery epoch transition runs. The kernel releases it when the native call
  returns, so the broker never waits for a native response while holding it. An abandoned mutex
  (previous holder died) is reported, not silently treated as clean.
* :class:`Fence` - the epoch/broker/permit triple that a command must carry to enter native. A
  stale epoch or a permit from another broker instance is refused at the last possible moment,
  under the same guard.

Nothing here calls MD, and nothing here decides that an effect happened: the guard only serialises
entry, and an abandoned mutex never means "the previous native call succeeded" (LR18).
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .codec import digest
from .protocol import InstanceIdentity, strict_uuid

GUARD_PREFIX = "marvd-mcp-guard-"
EXECUTION_GUARD_PREFIX = "Local\\MarvDExecV4."
WAIT_OBJECT_0 = 0x00000000
WAIT_ABANDONED = 0x00000080
WAIT_TIMEOUT = 0x00000102


def _kernel32():
    """ctypes-only Win32 access so the bundled kernel needs no pywin32 (D022)."""
    import ctypes
    from ctypes import wintypes

    global _KERNEL32
    if _KERNEL32 is None:
        library = ctypes.WinDLL("kernel32", use_last_error=True)
        library.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        library.CreateMutexW.restype = wintypes.HANDLE
        library.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        library.WaitForSingleObject.restype = wintypes.DWORD
        library.ReleaseMutex.argtypes = [wintypes.HANDLE]
        library.ReleaseMutex.restype = wintypes.BOOL
        library.CloseHandle.argtypes = [wintypes.HANDLE]
        library.CloseHandle.restype = wintypes.BOOL
        library.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        library.ProcessIdToSessionId.restype = wintypes.BOOL
        library.GetCurrentProcess.argtypes = []
        library.GetCurrentProcess.restype = wintypes.HANDLE
        library.GetCurrentProcessId.argtypes = []
        library.GetCurrentProcessId.restype = wintypes.DWORD
        library.LocalFree.argtypes = [wintypes.HANDLE]
        library.LocalFree.restype = wintypes.HANDLE
        _KERNEL32 = library
    return _KERNEL32


def _advapi32():
    import ctypes
    from ctypes import wintypes

    global _ADVAPI32
    if _ADVAPI32 is None:
        library = ctypes.WinDLL("advapi32", use_last_error=True)
        library.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        library.OpenProcessToken.restype = wintypes.BOOL
        library.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        library.GetTokenInformation.restype = wintypes.BOOL
        library.ConvertSidToStringSidW.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)]
        library.ConvertSidToStringSidW.restype = wintypes.BOOL
        _ADVAPI32 = library
    return _ADVAPI32


def _last_error() -> int:
    import ctypes

    return ctypes.get_last_error()


_KERNEL32 = None
_ADVAPI32 = None
TOKEN_QUERY = 0x0008
TokenUser = 1


def current_sid_string() -> str | None:
    """Current user's SID via advapi32 only; None when the host refuses to expose it."""
    import ctypes
    from ctypes import wintypes

    advapi = _advapi32()
    token = wintypes.HANDLE()
    process = _kernel32().GetCurrentProcess()
    if not advapi.OpenProcessToken(process, TOKEN_QUERY, ctypes.byref(token)):
        return None
    try:
        size = wintypes.DWORD(0)
        advapi.GetTokenInformation(token, TokenUser, None, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi.GetTokenInformation(token, TokenUser, buffer, size.value, ctypes.byref(size)):
            return None
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        text = wintypes.LPWSTR()
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            return None
        try:
            return text.value
        finally:
            _kernel32().LocalFree(text)
    finally:
        _kernel32().CloseHandle(token)


def current_session_id() -> int | None:
    import ctypes
    from ctypes import wintypes

    session = wintypes.DWORD(0)
    if not _kernel32().ProcessIdToSessionId(
        _kernel32().GetCurrentProcessId(), ctypes.byref(session)
    ):
        return None
    return int(session.value)


def session_id_for_pid(pid: int) -> int | None:
    """Windows session id of one *other* process, so both sides name the same mutex (03.4)."""
    import ctypes
    from ctypes import wintypes

    if isinstance(pid, bool) or not isinstance(pid, int) or pid < 1:
        raise ValueError("A resolved positive PID is required")
    session = wintypes.DWORD(0)
    if not _kernel32().ProcessIdToSessionId(wintypes.DWORD(pid), ctypes.byref(session)):
        return None
    return int(session.value)


def physical_instance_key(
    identity: InstanceIdentity | dict[str, Any],
    *,
    sid: str | None = None,
    session_id: int | None = None,
) -> str:
    """Nonce-free physical identity: SID + Windows session + PID + creation + executable digest.

    The plugin session nonce correlates commands only; two nonces of the same MD process must
    resolve to exactly this key, or a second execution mutex would appear (03.4, CD-021).
    """
    values = identity.to_dict() if isinstance(identity, InstanceIdentity) else dict(identity)
    resolved: dict[str, Any] = {}
    for name in ("pid", "process_created_at", "executable_identity"):
        if name not in values:
            raise ValueError("PHYSICAL_IDENTITY_REQUIRED:" + name)
        resolved[name] = values[name]
    resolved_sid = current_sid_string() if sid is None else sid
    resolved_session = session_id_for_pid(resolved["pid"]) if session_id is None else session_id
    return digest({"sid": resolved_sid, "session_id": resolved_session, **resolved})


def execution_guard_name(*, sid: str | None = None, process_key: str) -> str:
    """D023 identity: SID + session + PID + creation + executable digest, nonce-independent."""
    sid_value = sid or current_sid_string() or "unknown-sid"
    sid_digest = hashlib.sha256(sid_value.encode("utf-8")).hexdigest()[:12]
    key_digest = hashlib.sha256(str(process_key).encode("utf-8")).hexdigest()[:32]
    return f"{EXECUTION_GUARD_PREFIX}{sid_digest}.{key_digest}"


def guard_state(instance_key: str) -> dict[str, object]:
    """Probe one guard. Windows does not expose the holder pid for a named mutex."""
    guard = InstanceGuard(instance_key, timeout_ms=0)
    result = guard.acquire()
    if result.acquired:
        guard.release()
        return {"free": True, "abandoned": bool(result.abandoned), "holder_pid": None}
    return {
        "free": False,
        "abandoned": False,
        "holder_pid": None,
        "reason_code": result.reason_code,
        "note": "named mutex holder pid is not observable through the documented API",
    }


class FenceUnavailable(RuntimeError):
    """The OS guard could not be created or used on this host."""


def guard_name(instance_key: str) -> str:
    """Session-local mutex name for one MD instance (no "Global\\" namespace: stay in session)."""
    if not isinstance(instance_key, str) or not instance_key:
        raise ValueError("instance key required")
    digest = hashlib.sha256(instance_key.encode("utf-8")).hexdigest()[:20]
    return f"{GUARD_PREFIX}{digest}"


@dataclass(frozen=True)
class GuardResult:
    acquired: bool
    abandoned: bool = False
    reason_code: str | None = None


class InstanceGuard:
    """Acquire/release the native execution guard for one instance.

    A Windows mutex is owned by a thread, so acquire and release happen on the same thread here
    (recursive re-acquisition on that thread is not used by this API and raises).
    """

    def __init__(self, instance_key: str, *, timeout_ms: int = 0, name: str | None = None) -> None:
        self.name = name if name else guard_name(instance_key)
        self.timeout_ms = int(timeout_ms)
        self._handle = None
        self.result: GuardResult | None = None

    @classmethod
    def for_instance(
        cls,
        identity: InstanceIdentity | dict[str, Any],
        *,
        timeout_ms: int = 0,
        sid: str | None = None,
        session_id: int | None = None,
    ) -> InstanceGuard:
        """Guard one physical MD process: the session nonce never changes this mutex (CD-021)."""
        resolved_sid = current_sid_string() if sid is None else sid
        key = physical_instance_key(identity, sid=resolved_sid, session_id=session_id)
        return cls(
            "", timeout_ms=timeout_ms, name=execution_guard_name(sid=resolved_sid, process_key=key)
        )

    @property
    def held(self) -> bool:
        return self._handle is not None

    def acquire(self) -> GuardResult:
        if self._handle is not None:
            raise RuntimeError("guard is not reentrant")
        handle = _kernel32().CreateMutexW(None, False, self.name)
        if not handle:  # pragma: no cover - host specific
            raise FenceUnavailable(f"mutex_create_failed:{_last_error()}")
        self._handle = handle
        wait = _kernel32().WaitForSingleObject(handle, max(0, self.timeout_ms))
        if wait == WAIT_OBJECT_0:
            self.result = GuardResult(acquired=True)
        elif wait == WAIT_ABANDONED:
            self.result = GuardResult(acquired=True, abandoned=True)
        else:
            self.release()
            reason = "guard_timeout" if wait == WAIT_TIMEOUT else f"guard_wait_failed:{wait}"
            self.result = GuardResult(acquired=False, reason_code=reason)
        return self.result

    def release(self) -> None:
        if self._handle is None:
            return
        handle, self._handle = self._handle, None
        try:
            if self.result is not None and self.result.acquired:
                _kernel32().ReleaseMutex(handle)
        except OSError:
            pass
        finally:
            _kernel32().CloseHandle(handle)

    def __enter__(self) -> GuardResult:
        return self.acquire()

    def __exit__(self, *_exc) -> None:
        self.release()


def guard_holder_pid(instance_key: str) -> int | None:
    """Deprecated diagnostic: Windows does not expose a named mutex holder pid.

    Use :func:`guard_state` for free/abandoned. This function now returns None in both cases
    instead of pretending the probing process is the holder (F12 correction).
    """
    guard_state(instance_key)
    return None


@dataclass(frozen=True)
class Fence:
    epoch: int
    broker_instance_id: str
    permit_id: str
    job_id: str | None = None
    step_id: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.epoch, bool) or not isinstance(self.epoch, int) or self.epoch < 1:
            raise ValueError("FENCE_EPOCH_INVALID")
        strict_uuid(self.broker_instance_id)
        strict_uuid(self.permit_id)

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "epoch": self.epoch,
            "broker_instance_id": self.broker_instance_id,
            "permit_id": self.permit_id,
        }
        if self.job_id is not None:
            payload["job_id"] = self.job_id
        if self.step_id is not None:
            payload["step_id"] = self.step_id
        return payload

    @classmethod
    def from_mapping(cls, value: Any) -> Fence | None:
        """Parse a fence from an untrusted command; None when the field is absent."""
        if value in (None, {}, ""):
            return None
        if not isinstance(value, dict):
            raise ValueError("FENCE_MALFORMED")
        unknown = set(value) - {"epoch", "broker_instance_id", "permit_id", "job_id", "step_id"}
        if unknown:
            raise ValueError("FENCE_MALFORMED")
        try:
            return cls(
                epoch=value["epoch"],
                broker_instance_id=value["broker_instance_id"],
                permit_id=value["permit_id"],
                job_id=value.get("job_id"),
                step_id=value.get("step_id"),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"FENCE_MALFORMED: {error}") from None


def validate_fence(fence: Fence | None, *, epoch: int, broker_instance_id: str) -> str | None:
    """Return a refusal reason code, or None when this fence may enter native."""
    if fence is None:
        return "fence_missing"
    if fence.epoch != epoch:
        return "fence_epoch_stale"
    if fence.broker_instance_id != broker_instance_id:
        return "fence_broker_mismatch"
    return None


FENCE_V4_FIELDS = (
    "epoch",
    "broker_instance_id",
    "permit_id",
    "job_id",
    "step_id",
    "request_id",
    "document_generation",
    "policy_grant_sha256",
)


@dataclass(frozen=True)
class FenceV4:
    """The v4 fence: identity plus the exact request/job/step/grant/generation it authorises."""

    epoch: int
    broker_instance_id: str
    permit_id: str
    job_id: str
    step_id: str
    request_id: str
    document_generation: int
    policy_grant_sha256: str

    def __post_init__(self) -> None:
        if isinstance(self.epoch, bool) or not isinstance(self.epoch, int) or self.epoch < 1:
            raise ValueError("FENCE_EPOCH_INVALID")
        strict_uuid(self.broker_instance_id)
        strict_uuid(self.permit_id)
        strict_uuid(self.request_id)
        for name, value in (("job_id", self.job_id), ("step_id", self.step_id)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"FENCE_{name.upper()}_REQUIRED")
        if (
            isinstance(self.document_generation, bool)
            or not isinstance(self.document_generation, int)
            or self.document_generation < 0
        ):
            raise ValueError("FENCE_DOCUMENT_GENERATION_INVALID")
        if not isinstance(self.policy_grant_sha256, str) or not re.fullmatch(
            r"[0-9a-f]{64}", self.policy_grant_sha256
        ):
            raise ValueError("FENCE_POLICY_GRANT_INVALID")

    def as_dict(self) -> dict[str, Any]:
        return {
            "epoch": self.epoch,
            "broker_instance_id": self.broker_instance_id,
            "permit_id": self.permit_id,
            "job_id": self.job_id,
            "step_id": self.step_id,
            "request_id": self.request_id,
            "document_generation": self.document_generation,
            "policy_grant_sha256": self.policy_grant_sha256,
        }

    @classmethod
    def from_mapping(cls, value: Any) -> FenceV4:
        if not isinstance(value, dict) or set(value) != set(FENCE_V4_FIELDS):
            raise ValueError("FENCE_V4_FIELDS_INVALID")
        try:
            return cls(
                epoch=value["epoch"],
                broker_instance_id=value["broker_instance_id"],
                permit_id=value["permit_id"],
                job_id=value["job_id"],
                step_id=value["step_id"],
                request_id=value["request_id"],
                document_generation=value["document_generation"],
                policy_grant_sha256=value["policy_grant_sha256"],
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"FENCE_V4_INVALID: {error}") from None


class FenceAuthority:
    """Read-only view of the broker's fence state, used by the kernel under the guard.

    The kernel knows its own instance key, so it can check the broker's current leadership epoch,
    the reserved native slot and the consumed permit without trusting a token the client sent.
    """

    def __init__(self, root: str | os.PathLike) -> None:
        self.root = Path(root)
        self.store_path = self.root / "jobs.sqlite3"

    def _connect(self):
        import sqlite3

        if not self.store_path.exists():
            return None
        try:
            db = sqlite3.connect(self.store_path.as_uri() + "?mode=ro", uri=True, timeout=0)
        except sqlite3.Error:
            return None
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        return db

    def leadership(self, instance_key: str) -> dict[str, Any] | None:
        """The recorded leadership for one instance; None when no row exists yet."""
        db = self._connect()
        if db is None:
            raise FenceUnavailable("FENCE_AUTHORITY_UNAVAILABLE")
        try:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT * FROM ownership WHERE instance_key=?", (instance_key,)
            ).fetchone()
        except Exception as error:  # noqa: BLE001 - an unreadable authority is never guessed
            raise FenceUnavailable("FENCE_AUTHORITY_UNREADABLE") from error
        finally:
            db.close()
        if row is None:
            return None
        return {
            "instance_key": row["instance_key"],
            "leadership_epoch": row["leadership_epoch"],
            "broker_instance_id": row["broker_instance_id"],
            "native_state": row["native_state"],
        }

    def check_v4(self, instance_key: str, fence: FenceV4) -> str | None:
        """v4 entry authority: the recorded broker leadership must still match the fence (CD-022).

        The permit/command CAS lives in the v4 execution tables, so this check only answers
        "is this still the elected broker epoch for this instance". An unreadable or unrecorded
        authority is refused; the kernel never enters native on a fence it cannot confirm.
        """
        recorded = self.leadership(instance_key)
        if recorded is None:
            return "FENCE_OWNERSHIP_UNRECORDED"
        if int(recorded["leadership_epoch"]) != int(fence.epoch):
            return "FENCE_EPOCH_STALE"
        if str(recorded["broker_instance_id"]) != str(fence.broker_instance_id):
            return "FENCE_BROKER_MISMATCH"
        return None

    def check(
        self,
        instance_key: str,
        fence: Fence,
        *,
        job_id: str | None = None,
        step_id: str | None = None,
    ) -> str | None:
        """Return None when this command may enter native, else a refusal reason code."""
        import sqlite3

        if not self.store_path.exists():
            return "fence_authority_unavailable"
        try:
            db = sqlite3.connect(self.store_path.as_uri() + "?mode=ro", uri=True, timeout=0)
        except sqlite3.Error:
            return "fence_authority_unavailable"
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            row = db.execute(
                "SELECT * FROM ownership WHERE instance_key=?", (instance_key,)
            ).fetchone()
            if row is None:
                return "fence_ownership_unrecorded"
            refusal = validate_fence(
                fence, epoch=row["leadership_epoch"], broker_instance_id=row["broker_instance_id"]
            )
            if refusal is not None:
                return refusal
            if row["native_state"] != "executing":
                return "fence_native_not_reserved"
            expected_job = job_id if job_id is not None else fence.job_id
            if expected_job is not None and row["native_job_id"] not in (None, expected_job):
                return "fence_job_mismatch"
            expected_step = step_id if step_id is not None else fence.step_id
            if expected_step is not None and row["native_step_id"] not in (None, expected_step):
                return "fence_step_mismatch"
            permit = db.execute(
                "SELECT * FROM permits WHERE permit_id=?", (fence.permit_id,)
            ).fetchone()
            if permit is None or permit["instance_key"] != instance_key:
                return "fence_permit_unknown"
            if permit["refused_at"] is not None:
                return "fence_permit_refused"
            if permit["consumed_at"] is None:
                return "fence_permit_unconsumed"
            return None
        except sqlite3.Error:
            return "fence_authority_unreadable"
        finally:
            db.close()
