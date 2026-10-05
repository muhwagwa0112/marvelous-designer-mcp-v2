from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import psutil

from .atomic import read_json
from .config import DEPENDENCY_OBSERVATIONS_PATH, MD_EXE, MD_PROCESS_NAME


def find_md_instances() -> list[dict[str, Any]]:
    instances: list[dict[str, Any]] = []
    for process in psutil.process_iter(["pid", "name", "exe", "create_time"]):
        try:
            if str(process.info.get("name", "")).lower() != MD_PROCESS_NAME.lower():
                continue
            instances.append(
                {
                    "pid": process.info["pid"],
                    "name": process.info.get("name"),
                    "exe": process.info.get("exe"),
                    "create_time": process.info.get("create_time"),
                    "responsive": process.status() != psutil.STATUS_ZOMBIE,
                }
            )
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            continue
    return sorted(instances, key=lambda item: int(item["pid"]))


def select_instance(pid: int | None = None) -> dict[str, Any]:
    instances = find_md_instances()
    if pid is not None:
        for instance in instances:
            if instance["pid"] == pid:
                return instance
        raise LookupError(f"Marvelous Designer PID {pid} is not running")
    if not instances:
        raise LookupError("Marvelous Designer is not running")
    if len(instances) > 1:
        pids = ", ".join(str(item["pid"]) for item in instances)
        raise LookupError(f"Multiple Marvelous Designer instances are running; choose pid: {pids}")
    return instances[0]


#: Windows creation flags, spelled out so a platform without them still imports this module.
_DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
_CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
_CREATE_BREAKAWAY_FROM_JOB = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)


def process_has_exited(pid: int) -> bool:
    """Observe a Windows process object's terminal state.

    Query failures are not assumed to mean the process has exited.
    """
    if os.name != "nt" or type(pid) is not int or not 0 < pid < 2**32:
        raise ValueError("A Windows process PID is required")
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x100000 | 0x1000, False, pid)
    if not handle:
        code = ctypes.get_last_error()
        if code in {87, 1168}:
            return True
        raise ctypes.WinError(code)
    try:
        waited = kernel.WaitForSingleObject(handle, 0)
        if waited == 0xFFFFFFFF:
            raise ctypes.WinError(ctypes.get_last_error())
        return waited == 0
    finally:
        kernel.CloseHandle(handle)


def spawn_detached(
    argv: list[str], *, cwd: str | Path | None = None
) -> tuple[subprocess.Popen, dict]:
    """Start a long-lived host process whose lifetime is not tied to the launching console.

    A Ctrl+C in the observer's console, or the observer shell's job object closing, must not
    reach MD (measured r31: a Ctrl+C in the chain session ended MD). The child gets its own
    process group, no console, no inherited stdio, and leaves the caller's job object when the
    job allows breakaway. The accepted flags are returned so the launch receipt records what the
    OS actually granted instead of assuming independence.
    """
    if os.name != "nt":
        process = subprocess.Popen(
            argv,
            cwd=None if cwd is None else str(cwd),
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return process, {"creation_flags": "new_session", "flags": 0, "job_breakaway": False}
    base = _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP
    attempts = (("breakaway", base | _CREATE_BREAKAWAY_FROM_JOB, True), ("detached", base, False))
    last: OSError | None = None
    for label, flags, breakaway in attempts:
        try:
            process = subprocess.Popen(
                argv,
                cwd=None if cwd is None else str(cwd),
                close_fds=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
        except OSError as error:  # a job without JOB_OBJECT_LIMIT_BREAKAWAY_OK refuses breakaway
            last = error
            continue
        return process, {
            "creation_flags": label,
            "flags": flags,
            "job_breakaway": breakaway,
            "breakaway_refused": None if breakaway else repr(last),
        }
    raise OSError(f"DETACHED_SPAWN_FAILED:{last}")


def launch_md() -> dict[str, Any]:
    if find_md_instances():
        raise RuntimeError("Marvelous Designer is already running")
    if not MD_EXE.exists():
        raise FileNotFoundError(MD_EXE)
    if os.name == "nt":
        from .windows_md_launch import launch_fixed_md

        return launch_fixed_md()
    process, spawn = spawn_detached([str(MD_EXE)], cwd=MD_EXE.parent)
    return {"pid": process.pid, "exe": str(MD_EXE), "spawn": spawn}


def executable_version(path: str | Path) -> str | None:
    try:
        import win32api

        info = win32api.GetFileVersionInfo(str(path), "\\")
        ms = info["FileVersionMS"]
        ls = info["FileVersionLS"]
        return ".".join(
            str(value)
            for value in (
                win32api.HIWORD(ms),
                win32api.LOWORD(ms),
                win32api.HIWORD(ls),
                win32api.LOWORD(ls),
            )
        )
    except (ImportError, OSError, KeyError):
        return None


def window_responsive(pid: int, timeout_ms: int = 2000) -> bool:
    if os.name != "nt":
        return True
    try:
        import pywintypes
        import win32con
        import win32gui
        import win32process

        handles: list[int] = []

        def collect(hwnd, _):
            _, owner_pid = win32process.GetWindowThreadProcessId(hwnd)
            if owner_pid == pid and win32gui.IsWindowVisible(hwnd):
                handles.append(hwnd)
            return True

        win32gui.EnumWindows(collect, None)
        if not handles:
            return False
        for hwnd in handles:
            try:
                if win32gui.SendMessageTimeout(
                    hwnd, 0, 0, 0, win32con.SMTO_ABORTIFHUNG, timeout_ms
                )[0]:
                    return True
            except pywintypes.error as error:
                # A startup/busy window or a window destroyed during enumeration
                # is an unavailable response, not an exception from the caller.
                if error.winerror not in {1400, 1460}:
                    raise
        return False
    except (ImportError, OSError, AttributeError):
        return False


def dependency_status(observations_path: Path | None = None) -> dict[str, Any]:
    zbrush = Path(r"C:\Program Files\Maxon ZBrush 2026\ZBrush.exe")
    blender = Path(r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe")
    status = {
        "marvelous_designer": {
            "available": MD_EXE.exists(),
            "path": str(MD_EXE),
            "version": executable_version(MD_EXE),
        },
        "zbrush_goz": {
            "available": zbrush.exists(),
            "path": str(zbrush),
            "version": executable_version(zbrush),
        },
        "blender": {
            "available": blender.exists(),
            "path": str(blender),
            "version": executable_version(blender),
        },
        "fabric_scanner": {
            "available": False,
            "reason": "No supported scanner device was detected during installation audit",
            "required": "Supported fabric scanner hardware and vendor driver",
        },
        "connect_ai": {
            "available": None,
            "reason": (
                "Availability depends on the current in-app account session and service status"
            ),
        },
    }
    observations = read_json(observations_path or DEPENDENCY_OBSERVATIONS_PATH, {}) or {}
    for dependency, observation in observations.items():
        if dependency in status and isinstance(observation, dict):
            status[dependency].update(observation)
    return status
