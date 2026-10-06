"""Bring a top-level window to the foreground despite the Windows foreground lock.

pywinauto's set_focus() is refused when another process (an agent's desktop app, a
terminal) owns the foreground. Menu clicks then land on whatever window covers MD and
the UI bootstrap waits until its deadline. This helper uses the documented workarounds
(synthetic ALT press, attaching to the foreground thread's input queue), verifies the
result and reports failure promptly instead of clicking blind.
"""

from __future__ import annotations

import os
import time
from contextlib import suppress

GA_ROOT = 2
SW_RESTORE = 9
VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002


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
            # A synthetic ALT press lets this process take the foreground.
            user32.keybd_event(VK_MENU, 0, 0, 0)
            user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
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
