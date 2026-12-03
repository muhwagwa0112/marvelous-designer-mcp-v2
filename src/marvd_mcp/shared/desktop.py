"""Windows thread desktop inspection helper (stdlib-only, MD host safe)."""

from __future__ import annotations

import os


def current_thread_desktop_name() -> str | None:
    """Return the calling thread's Windows desktop name (e.g. 'Default' or 'exebox-...').

    Returns ``None`` on non-Windows platforms or if the Win32 query fails.
    """
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentThreadId.argtypes = []
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
        user32.GetThreadDesktop.restype = wintypes.HANDLE
        user32.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetUserObjectInformationW.restype = wintypes.BOOL
        handle = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
        if not handle:
            return None
        buf = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD()
        # UOI_NAME = 2
        if not user32.GetUserObjectInformationW(
            handle, 2, buf, ctypes.sizeof(buf), ctypes.byref(needed)
        ):
            return None
        return buf.value or None
    except OSError:
        return None


def is_isolated_desktop(desktop_name: str | None = None) -> tuple[bool, str | None]:
    """Return ``(True, desktop_name)`` when running on a non-Default Windows desktop."""
    name = current_thread_desktop_name() if desktop_name is None else desktop_name
    if name is None:
        return False, None
    return name.lower() != "default", name
