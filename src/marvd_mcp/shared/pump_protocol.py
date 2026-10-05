"""Authenticated discovery and wake-up of the in-process MD event-loop pump."""

from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Any

from .codec import loads, verify

WINDOW_CLASS = "MarvDMCPPump"
WAKE_MESSAGE = 0x8000 + 0x4D
HEARTBEAT_MESSAGE = WAKE_MESSAGE + 1
PUMP_SCHEMA = 1
FRESH_SECONDS = 3.0


def process_start_time(pid: int) -> int:
    """Physical Windows process identity, in exact FILETIME ticks (no PID reuse)."""
    if os.name != "nt":
        raise RuntimeError("The MD pump requires Windows")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
    try:
        if not kernel32.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return (created.dwHighDateTime << 32) | created.dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


def pump_path(state_root: Path, pid: int) -> Path:
    if type(pid) is not int or pid < 1:
        raise ValueError("A positive pump PID is required")
    return Path(state_root) / "pumps" / f"{pid}.json"


def read_pump(
    path: Path, *, secret: bytes, identity: dict, bundle_id: str
) -> dict[str, Any] | None:
    """A stale, replaced, unsigned or disabled pump is never a delivery target."""
    return _read_pump(
        path, secret=secret, identity=identity, bundle_id=bundle_id, require_fresh=True
    )


def _read_pump(path, *, secret, identity, bundle_id, require_fresh):
    try:
        if Path(path).with_suffix(".disabled").exists():
            return None
        with Path(path).open("rb") as stream:
            raw = stream.read(16385)
        if len(raw) > 16384:
            return None
        info = loads(raw)
        if (
            not isinstance(info, dict)
            or not verify(info, secret)
            or info.get("schema") != PUMP_SCHEMA
            or info.get("instance") != identity
            or info.get("bundle_id") != bundle_id
            or info.get("disabled")
            or info.get("wake_message") != WAKE_MESSAGE
            or type(info.get("hwnd")) is not int
            or info["hwnd"] <= 0
        ):
            return None
        heartbeat = info.get("heartbeat")
        if type(heartbeat) not in (int, float) or not math.isfinite(heartbeat):
            return None
        age = time.time() - heartbeat
        if age < -1.0 or (require_fresh and age > FRESH_SECONDS and not info.get("busy")):
            return None
        if not _window_matches(info):
            return None
        return info
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _window_matches(info: dict[str, Any]) -> bool:
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    pid = wintypes.DWORD()
    thread_id = user32.GetWindowThreadProcessId(info["hwnd"], ctypes.byref(pid))
    name = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(info["hwnd"], name, len(name))
    return (
        pid.value == info["instance"]["pid"]
        and thread_id == info.get("thread_id")
        and name.value == info.get("window_class")
        and name.value.startswith(WINDOW_CLASS + "_")
    )


def wake_pump(info: dict[str, Any]) -> bool:
    """Send an asynchronous wake without foreground, keyboard or mouse input."""
    return _notify_pump(info, WAKE_MESSAGE)


def _notify_pump(info: dict[str, Any], message: int) -> bool:
    if info["instance"]["pid"] == os.getpid() or not _window_matches(info):
        return False
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    # MD can defer posted messages while inactive. A cross-thread notification
    # reaches the same owned window procedure without waiting for native work.
    user32.SendNotifyMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.SendNotifyMessageW.restype = wintypes.BOOL
    return bool(user32.SendNotifyMessageW(info["hwnd"], message, 0, 0))


def refresh_pump(
    path: Path, *, secret: bytes, identity: dict, bundle_id: str, timeout: float = 2.0
) -> dict[str, Any] | None:
    """Ask only for liveness, then require a new authenticated heartbeat. Never drain a queue."""
    if isinstance(timeout, bool) or not math.isfinite(timeout) or not 0 < timeout <= 3:
        raise ValueError("Invalid pump liveness budget")
    previous = _read_pump(
        path, secret=secret, identity=identity, bundle_id=bundle_id, require_fresh=False
    )
    if previous is None or not _notify_pump(previous, HEARTBEAT_MESSAGE):
        return None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = read_pump(path, secret=secret, identity=identity, bundle_id=bundle_id)
        if current is not None and current["heartbeat"] > previous["heartbeat"]:
            return current
        time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))
    return None
