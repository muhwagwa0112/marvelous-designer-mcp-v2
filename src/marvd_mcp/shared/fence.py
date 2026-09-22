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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .protocol import strict_uuid

GUARD_PREFIX = "marvd-mcp-guard-"
WAIT_OBJECT_0 = 0x00000000
WAIT_ABANDONED = 0x00000080
WAIT_TIMEOUT = 0x00000102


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

    def __init__(self, instance_key: str, *, timeout_ms: int = 0) -> None:
        self.name = guard_name(instance_key)
        self.timeout_ms = int(timeout_ms)
        self._handle = None
        self.result: GuardResult | None = None

    @property
    def held(self) -> bool:
        return self._handle is not None

    def acquire(self) -> GuardResult:
        if self._handle is not None:
            raise RuntimeError("guard is not reentrant")
        import pywintypes
        import win32event

        try:
            self._handle = win32event.CreateMutex(None, False, self.name)
        except pywintypes.error as error:  # pragma: no cover - host specific
            raise FenceUnavailable(f"mutex_create_failed:{error.winerror}") from None
        wait = win32event.WaitForSingleObject(self._handle, max(0, self.timeout_ms))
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
        import pywintypes
        import win32event
        import win32api

        handle, self._handle = self._handle, None
        try:
            if self.result is not None and self.result.acquired:
                win32event.ReleaseMutex(handle)
        except pywintypes.error:
            pass
        finally:
            win32api.CloseHandle(handle)

    def __enter__(self) -> GuardResult:
        return self.acquire()

    def __exit__(self, *_exc) -> None:
        self.release()


def guard_holder_pid(instance_key: str) -> int | None:
    """Best-effort holder PID for diagnostics; None when the guard is free."""
    import win32event

    guard = InstanceGuard(instance_key, timeout_ms=0)
    result = guard.acquire()
    if not result.acquired:
        return None
    guard.release()
    return os.getpid()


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
        payload: dict[str, Any] = {"epoch": self.epoch,
                                   "broker_instance_id": self.broker_instance_id,
                                   "permit_id": self.permit_id}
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
            return cls(epoch=value["epoch"], broker_instance_id=value["broker_instance_id"],
                       permit_id=value["permit_id"], job_id=value.get("job_id"),
                       step_id=value.get("step_id"))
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


class FenceAuthority:
    """Read-only view of the broker's fence state, used by the kernel under the guard.

    The kernel knows its own instance key, so it can check the broker's current leadership epoch,
    the reserved native slot and the consumed permit without trusting a token the client sent.
    """

    def __init__(self, root: str | os.PathLike) -> None:
        self.root = Path(root)
        self.store_path = self.root / "jobs.sqlite3"

    def check(self, instance_key: str, fence: Fence, *, job_id: str | None = None,
              step_id: str | None = None) -> str | None:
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
            row = db.execute("SELECT * FROM ownership WHERE instance_key=?",
                             (instance_key,)).fetchone()
            if row is None:
                return "fence_ownership_unrecorded"
            refusal = validate_fence(fence, epoch=row["leadership_epoch"],
                                     broker_instance_id=row["broker_instance_id"])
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
            permit = db.execute("SELECT * FROM permits WHERE permit_id=?",
                                (fence.permit_id,)).fetchone()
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
