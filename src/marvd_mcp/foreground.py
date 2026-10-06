"""Bring a top-level window to the foreground despite the Windows foreground lock.

pywinauto's set_focus() is refused when another process (an agent's desktop app, a
terminal) owns the foreground. Menu clicks then land on whatever window covers MD and
the UI bootstrap waits until its deadline. This helper tries SetForegroundWindow, then
attaches to the foreground thread's input queue, verifies the result and reports failure
promptly instead of clicking blind. It never synthesizes ALT: an ALT press puts the Qt
menu bar into keyboard-menu mode, and the menu click plus UIA enumeration that follow
can deadlock MD's accessibility provider.
"""

from __future__ import annotations

import os
import time
from contextlib import suppress

GA_ROOT = 2
SW_RESTORE = 9


def _user32():
    import ctypes

    return ctypes.windll.user32, ctypes.windll.kernel32


def is_foreground(hwnd: int) -> bool:
    if os.name != "nt":
        return True
    user32, _ = _user32()
    foreground = user32.GetForegroundWindow()
    return bool(foreground) and user32.GetAncestor(foreground, GA_ROOT) == user32.GetAncestor(
        hwnd, GA_ROOT
    )


def bring_to_foreground(hwnd: int, timeout: float = 2.0) -> bool:
    """Return True once hwnd's root window is the foreground window."""
    if os.name != "nt" or not hwnd:
        return True
    user32, kernel32 = _user32()
    root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
    if user32.IsIconic(root):
        user32.ShowWindow(root, SW_RESTORE)
    deadline = time.monotonic() + timeout
    while True:
        if is_foreground(root):
            return True
        foreground = user32.GetForegroundWindow()
        foreground_thread = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
        own_thread = kernel32.GetCurrentThreadId()
        attached = (
            bool(foreground_thread)
            and foreground_thread != own_thread
            and bool(user32.AttachThreadInput(own_thread, foreground_thread, True))
        )
        try:
            user32.BringWindowToTop(root)
            user32.SetForegroundWindow(root)
        finally:
            if attached:
                user32.AttachThreadInput(own_thread, foreground_thread, False)
        time.sleep(0.05)
        if is_foreground(root):
            return True
        if time.monotonic() >= deadline:
            return False


def focus_window(window) -> None:
    """set_focus() plus a verified foreground; raises LookupError when it cannot be obtained."""
    with suppress(Exception):  # the verified acquisition below is what gates input
        window.set_focus()
    handle = getattr(window, "handle", None)
    if handle and not bring_to_foreground(int(handle)):
        raise LookupError(
            "Marvelous Designer could not be brought to the foreground; "
            "another window holds focus, so UI input was not sent"
        )


def process_windows(pid: int) -> list[int]:
    """Visible top-level windows of one process, largest first, found without UIA.

    UIA desktop enumeration touches every application's provider, so one unresponsive
    provider anywhere on the desktop stalls it; EnumWindows does not.
    """
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    user32, _ = _user32()
    found: list[tuple[int, int]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _param):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            area = max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)
            found.append((area, int(hwnd)))
        return True

    user32.EnumWindows(visit, 0)
    return [hwnd for _area, hwnd in sorted(found, reverse=True)]


def activate_process_window(pid: int, timeout: float = 2.0) -> int:
    """Activate the main window of pid via Win32 and return its handle.

    Measured on MD 2026.1.149: its UIA provider does not answer at all after launch
    until the main window has been activated once, so this must precede any UIA call.
    """
    windows = process_windows(pid)
    if not windows:
        raise LookupError(f"No visible Marvelous Designer window for PID {pid}")
    if not bring_to_foreground(windows[0], timeout):
        raise LookupError(
            "Marvelous Designer could not be brought to the foreground; "
            "another window holds focus, so UI input was not sent"
        )
    return windows[0]
