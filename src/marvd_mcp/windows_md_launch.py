"""Fixed local WMI launch of MD, independent of the MCP client's process tree."""

from __future__ import annotations

import os
import subprocess
import threading
import time
import uuid
from pathlib import Path

from .atomic import atomic_write_json, read_json
from .broker.named_pipe import _token_identity, authorize, current_identity
from .config import LOCAL_APP_DATA, MD_EXE, MD_PROCESS_NAME
from .lock import InterProcessLock
from .process import process_has_exited
from .shared.bootstrap import file_digest, observe_process_identity

_CREATE_FLAGS = 0x01000000 | 0x00000008 | 0x00000200 | 0x00000400
_TIMEOUT_SECONDS = 30.0


def _verify_process(pid, caller, executable: Path, executable_sha256: str) -> dict:
    if type(pid) is not int or not 0 < pid < 2**32:
        raise RuntimeError("MD_WMI_PID_INVALID")
    identity = observe_process_identity(pid)
    refusal = authorize(_token_identity(pid), caller)
    if refusal:
        raise RuntimeError("MD_WMI_" + refusal.upper())
    if (
        Path(identity["executable_path"]).resolve() != executable
        or identity["executable_identity"] != executable_sha256
    ):
        raise RuntimeError("MD_WMI_EXECUTABLE_MISMATCH")
    if observe_process_identity(pid) != identity:
        raise RuntimeError("MD_WMI_PROCESS_CHANGED")
    return identity


def _guard_previous(previous) -> None:
    if previous is None:
        return
    if not isinstance(previous, dict) or previous.get("state") not in {
        "starting",
        "unknown",
        "failed",
        "created",
    }:
        raise RuntimeError("MD_WMI_LAUNCH_RECORD_INVALID")
    if previous["state"] in {"starting", "unknown"}:
        raise RuntimeError(
            "MD_WMI_LAUNCH_OUTCOME_UNKNOWN: prior launch must be resolved before retry"
        )
    if previous["state"] == "failed":
        return
    recorded = (previous.get("record") or {}).get("process_identity")
    if (
        not isinstance(recorded, dict)
        or type(recorded.get("pid")) is not int
        or not 0 < recorded["pid"] < 2**32
        or not recorded.get("process_created_at")
    ):
        raise RuntimeError("MD_WMI_LAUNCH_RECORD_INVALID")
    if process_has_exited(recorded["pid"]):
        return
    try:
        actual = observe_process_identity(recorded["pid"])
    except OSError as error:
        # Only a definite absent process permits another Create. Access denial
        # or an unreadable executable leaves the old launch unresolved.
        if getattr(error, "winerror", None) in {87, 1168}:
            return
        raise RuntimeError("MD_WMI_LAUNCH_IDENTITY_UNAVAILABLE") from error
    if actual["process_created_at"] != recorded["process_created_at"]:
        return  # PID reuse proves the recorded process has ended.
    if actual != recorded:
        raise RuntimeError("MD_WMI_LAUNCH_IDENTITY_CHANGED")
    raise RuntimeError("Marvelous Designer is already running")


def launch_fixed_md(*, attempt_id: str | None = None) -> dict:
    """Create only the configured MD app, once; never fall back to a child spawn.

    Unlike breakaway subprocess flags, local WMI creation also keeps MD outside
    the ancestry followed by Windows taskkill /T during stdio client teardown.
    """
    if os.name != "nt":
        raise RuntimeError("MD_WMI_WINDOWS_REQUIRED")
    if attempt_id is not None and (
        type(attempt_id) is not str or str(uuid.UUID(attempt_id)) != attempt_id
    ):
        raise ValueError("MD_WMI_ATTEMPT_ID_INVALID")
    from .process import find_md_instances

    executable = Path(MD_EXE).resolve(strict=True)
    if executable.name.lower() != MD_PROCESS_NAME.lower() or not executable.is_file():
        raise ValueError("MD_WMI_CONFIGURED_EXECUTABLE_REQUIRED")
    caller = current_identity()
    executable_sha256 = file_digest(executable)
    command_line = subprocess.list2cmdline([str(executable)])
    if "\0" in command_line or len(command_line) >= 32767:
        raise ValueError("MD_WMI_COMMAND_INVALID")
    environment = []
    for key, value in sorted(os.environ.items()):
        if "\0" in key + value or "=" in key:
            raise ValueError("MD_WMI_ENVIRONMENT_INVALID")
        environment.append(key + "=" + value)
    # Stable across v2/v3 deployments and stdio processes: changing the bridge
    # state namespace must not bypass an uncertain application launch.
    root = LOCAL_APP_DATA / "MarvD" / "MCP" / "application-launch"
    marker = root / "md-wmi-launch.json"
    deadline = time.monotonic() + _TIMEOUT_SECONDS
    try:
        with InterProcessLock(
            "md-wmi-launch", directory=root, timeout=max(0.0, deadline - time.monotonic())
        ):
            previous = read_json(marker)
            if (
                attempt_id is not None
                and previous is not None
                and previous.get("attempt_id") == attempt_id
            ):
                raise RuntimeError("MD_WMI_EXISTING_ATTEMPT_OBSERVE_ONLY")
            _guard_previous(previous)
            if find_md_instances():
                raise RuntimeError("Marvelous Designer is already running")
            attempt = {
                "attempt_id": attempt_id or str(uuid.uuid4()),
                "state": "starting",
                "exe": str(executable),
                "executable_sha256": executable_sha256,
                "sid": caller.sid,
                "session_id": caller.session_id,
            }
            atomic_write_json(marker, attempt)
            done = threading.Event()
            response = {"create_invoked": False}

            def create_once():
                initialized = False
                services = startup = parameters = result = create_method = None
                try:
                    import pythoncom
                    import win32com.client

                    pythoncom.CoInitialize()
                    initialized = True
                    services = win32com.client.GetObject(
                        r"winmgmts:{impersonationLevel=impersonate}!\\.\root\cimv2"
                    )
                    startup = services.Get("Win32_ProcessStartup").SpawnInstance_()
                    startup.ShowWindow = 1  # The requested MD app opens normally.
                    startup.CreateFlags = _CREATE_FLAGS
                    startup.EnvironmentVariables = environment
                    parameters = (
                        services.Get("Win32_Process")
                        .Methods_("Create")
                        .InParameters.SpawnInstance_()
                    )
                    parameters.CommandLine = command_line
                    parameters.CurrentDirectory = str(executable.parent)
                    parameters.ProcessStartupInformation = startup
                    create_method = services.ExecMethod
                    if not callable(create_method):
                        raise TypeError("WMI ExecMethod is not callable")
                    response["create_invoked"] = True
                    result = create_method("Win32_Process", "Create", parameters)
                    response["return_value"] = result.Properties_("ReturnValue").Value
                    response["pid"] = result.Properties_("ProcessId").Value
                except Exception as error:
                    response["error"] = str(error)
                finally:
                    try:
                        result = parameters = startup = create_method = services = None
                        if initialized:
                            pythoncom.CoUninitialize()
                    finally:
                        done.set()

            try:
                threading.Thread(
                    target=create_once, name="marvd-md-wmi-create", daemon=True
                ).start()
            except Exception as error:
                atomic_write_json(marker, {**attempt, "state": "failed", "create_invoked": False})
                raise RuntimeError("MD_WMI_LAUNCH_NOT_STARTED: " + str(error)) from error
            if not done.wait(max(0.0, deadline - time.monotonic())):
                atomic_write_json(marker, {**attempt, "state": "unknown", "reason": "wmi_timeout"})
                raise RuntimeError("MD_WMI_LAUNCH_OUTCOME_UNKNOWN: timeout; no automatic retry")
            code = response.get("return_value")
            if "error" in response or type(code) is not int:
                invoked = response["create_invoked"]
                atomic_write_json(
                    marker,
                    {
                        **attempt,
                        "state": "unknown" if invoked else "failed",
                        "create_invoked": invoked,
                        "error": response.get("error", "invalid_return"),
                    },
                )
                reason = "MD_WMI_LAUNCH_OUTCOME_UNKNOWN" if invoked else "MD_WMI_LAUNCH_NOT_STARTED"
                raise RuntimeError(reason + ": " + response.get("error", "invalid_return"))
            if code != 0:
                atomic_write_json(marker, {**attempt, "state": "failed", "return_value": code})
                raise RuntimeError(
                    f"MD_WMI_CREATE_FAILED:{code}; local WMI creation refused; no child fallback"
                )
            record = {
                "pid": response.get("pid"),
                "exe": str(executable),
                "spawn": {
                    "creation_flags": "wmi_breakaway",
                    "flags": _CREATE_FLAGS,
                    "job_breakaway": True,
                    "launch_method": "local_wmi",
                    "wmi_return_value": code,
                    "launcher_pid": os.getpid(),
                    "sid": caller.sid,
                    "session_id": caller.session_id,
                },
            }
            # Preserve the acknowledgement even if identity observation fails.
            # No error after this point grants another Create or kills the app.
            atomic_write_json(marker, {**attempt, "state": "unknown", "record": record})
            try:
                record["process_identity"] = _verify_process(
                    record["pid"], caller, executable, executable_sha256
                )
            except Exception as error:
                raise RuntimeError(
                    f"MD_WMI_LAUNCH_OUTCOME_UNKNOWN: identity unavailable for pid={record['pid']}: "
                    f"{error}"
                ) from error
            atomic_write_json(marker, {**attempt, "state": "created", "record": record})
            return record
    except TimeoutError as error:
        raise RuntimeError("MD_WMI_LAUNCH_LOCK_TIMEOUT") from error
