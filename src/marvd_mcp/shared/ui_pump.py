"""A resident message-only window; all MD calls stay on its own UI thread.

There is no accept loop or worker-thread native call. Each timer tick handles
at most one request and returns to MD. Callbacks and window procedures remain
owned by a process-wide registry even after a plug-in script returns.
"""

from __future__ import annotations

import builtins
import contextlib
import os
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .codec import canonical_bytes, sign
from .pump_protocol import HEARTBEAT_MESSAGE, PUMP_SCHEMA, WAKE_MESSAGE, WINDOW_CLASS

INTERVAL_MS = 150
HEARTBEAT_SECONDS = 1.0
WM_TIMER = 0x0113
TIMER_ID = 1


def _registry() -> dict:
    name = "_marvd_mcp_ui_pumps"
    registry = getattr(builtins, name, None)
    if registry is None:
        registry = {"states": {}, "busy": False}
        setattr(builtins, name, registry)
    return registry


def _heartbeat(state: dict) -> dict:
    now = time.time()
    disabled = state["path"].with_suffix(".disabled").exists()
    body = {
        "schema": PUMP_SCHEMA,
        "instance": state["identity"],
        "bundle_id": state["bundle_id"],
        "hwnd": state["hwnd"],
        "thread_id": state["thread_id"],
        "window_class": state["window_class"],
        "wake_message": WAKE_MESSAGE,
        "heartbeat": now,
        "busy": state["busy"],
        "disabled": disabled,
        "modal": state.get("modal", False),
        "processed": state["processed"],
        "last_error": state["last_error"],
    }
    body["signature"] = sign(body, state["secret"])
    path = state["path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_bytes(canonical_bytes(body))
        for attempt in range(5):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                # A client reading the pump file at this instant makes Windows refuse the
                # replace (sharing violation); losing the heartbeat would skip this tick.
                if attempt == 4:
                    raise
                time.sleep(0.002)
    finally:
        temporary.unlink(missing_ok=True)
    state["last_heartbeat"] = now
    return body


def ensure_pump(
    key: str,
    *,
    state_path: Path,
    secret: bytes,
    identity: dict,
    bundle_id: str,
    drain: Callable[[], Any],
    pending: Callable[[], bool],
) -> dict:
    """Install once from the MD main thread; re-entry updates only its callbacks."""
    if os.name != "nt" or threading.current_thread() is not threading.main_thread():
        raise RuntimeError("MD_NATIVE_MAIN_THREAD_REQUIRED")
    if identity.get("pid") != os.getpid() or not secret:
        raise ValueError("PUMP_INSTANCE_MISMATCH")
    import ctypes
    from ctypes import wintypes

    registry = _registry()
    existing = registry["states"].get(key)
    if existing is not None:
        if existing["identity"] != identity or existing["bundle_id"] != bundle_id:
            raise ValueError("PUMP_SESSION_CHANGED")
        existing.update(drain=drain, pending=pending)
        return _heartbeat(existing)

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    result_type = ctypes.c_ssize_t
    proc_type = ctypes.WINFUNCTYPE(
        result_type, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    )
    visit_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    class WindowClass(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", proc_type),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    user32.DefWindowProcW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.DefWindowProcW.restype = result_type
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WindowClass)]
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.EnumThreadWindows.argtypes = [wintypes.DWORD, visit_type, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowEnabled.argtypes = [wintypes.HWND]
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    executable = ctypes.create_unicode_buffer(32768)
    kernel32.GetModuleFileNameW(None, executable, len(executable))
    if Path(executable.value).name.lower() not in {
        "marvelousdesigner_personal.exe",
        "marvelousdesigner.exe",
    }:
        raise RuntimeError("PUMP_REQUIRES_MD_PROCESS")

    thread_id = int(kernel32.GetCurrentThreadId())
    state = {
        "identity": dict(identity),
        "bundle_id": bundle_id,
        "path": Path(state_path),
        "secret": secret,
        "drain": drain,
        "pending": pending,
        "thread_id": thread_id,
        "hwnd": 0,
        "window_class": WINDOW_CLASS + "_" + uuid.uuid4().hex,
        "busy": False,
        "processed": 0,
        "last_error": None,
        "last_heartbeat": 0.0,
    }

    def modal_open() -> bool:
        blocked = []

        @visit_type
        def visit(hwnd, _):
            if user32.IsWindowVisible(hwnd) and not user32.IsWindowEnabled(hwnd):
                blocked.append(hwnd)
                return False
            return True

        user32.EnumThreadWindows(thread_id, visit, 0)
        return bool(blocked)

    @proc_type
    def procedure(hwnd, message, wparam, lparam):
        if message == HEARTBEAT_MESSAGE:
            if hwnd == state["hwnd"] and kernel32.GetCurrentThreadId() == thread_id:
                with contextlib.suppress(OSError):
                    state["modal"] = modal_open()
                    _heartbeat(state)
            return 0
        if message != WAKE_MESSAGE and not (message == WM_TIMER and wparam == TIMER_ID):
            return user32.DefWindowProcW(hwnd, message, wparam, lparam)
        if hwnd != state["hwnd"] or kernel32.GetCurrentThreadId() != thread_id:
            return 0
        if registry["busy"]:
            # A synchronous native import may enter a nested modal event loop.
            # Observe that loop without dispatching/re-entering any native work.
            if time.time() - state["last_heartbeat"] >= HEARTBEAT_SECONDS:
                with contextlib.suppress(OSError):
                    state["modal"] = modal_open()
                    _heartbeat(state)
            return 0
        try:
            state["modal"] = modal_open()
            if time.time() - state["last_heartbeat"] >= HEARTBEAT_SECONDS:
                _heartbeat(state)
            if state["modal"] or state["path"].with_suffix(".disabled").exists():
                return 0
            if not state["pending"]():
                return 0
            registry["busy"] = state["busy"] = True
            _heartbeat(state)
            result = state["drain"]()
            if result is not None:
                state["processed"] += 1
            state["last_error"] = None
        except Exception as error:
            state["last_error"] = f"{type(error).__name__}: {error}"[:2000]
        finally:
            if state["busy"]:
                registry["busy"] = state["busy"] = False
                with contextlib.suppress(OSError):
                    _heartbeat(state)
        return 0

    instance = kernel32.GetModuleHandleW(None)
    description = WindowClass()
    description.cbSize = ctypes.sizeof(WindowClass)
    description.lpfnWndProc = procedure
    description.hInstance = instance
    description.lpszClassName = state["window_class"]
    if not user32.RegisterClassExW(ctypes.byref(description)):
        raise ctypes.WinError(ctypes.get_last_error())
    hwnd = user32.CreateWindowExW(
        0,
        state["window_class"],
        WINDOW_CLASS,
        0,
        0,
        0,
        0,
        0,
        wintypes.HWND(-3),
        None,
        instance,
        None,
    )
    if not hwnd:
        error = ctypes.get_last_error()
        user32.UnregisterClassW(state["window_class"], instance)
        raise ctypes.WinError(error)
    state.update(hwnd=int(hwnd), wndproc=procedure, user32=user32, kernel32=kernel32)
    # Retain the callback before a message can reach the window, including error cleanup.
    registry["states"][key] = state
    if not user32.SetTimer(hwnd, TIMER_ID, INTERVAL_MS, None):
        error = ctypes.get_last_error()
        user32.DestroyWindow(hwnd)
        user32.UnregisterClassW(state["window_class"], instance)
        registry["states"].pop(key, None)
        raise ctypes.WinError(error)
    return _heartbeat(state)
