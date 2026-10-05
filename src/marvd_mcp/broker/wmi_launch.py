"""Fixed local WMI broker creation, with no child-process fallback or policy grants."""

from __future__ import annotations

import math
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path

from ..atomic import atomic_write_json, read_json
from ..lock import InterProcessLock
from ..process import process_has_exited
from ..shared.bootstrap import observe_process_identity
from .named_pipe import (
    BrokerUnavailable,
    PeerIdentity,
    _token_identity,
    authorize,
    current_identity,
)

_CREATE_FLAGS = 0x01000000 | 0x00000008 | 0x00000200 | 0x00000400
_MARKER = "broker-wmi-launch.json"


def _verify_process(pid: int, caller: PeerIdentity, executable: Path) -> dict:
    if type(pid) is not int or not 0 < pid < 2**32:
        raise BrokerUnavailable("broker_wmi_pid_invalid")
    refusal = authorize(_token_identity(pid), caller)
    if refusal:
        raise BrokerUnavailable("broker_wmi_" + refusal)
    identity = observe_process_identity(pid)
    if Path(identity["executable_path"]).resolve() != executable:
        raise BrokerUnavailable("broker_wmi_executable_mismatch")
    return identity


def launch_fixed_broker(
    root: Path, executable: str, env: dict[str, str], *, timeout: float
) -> dict:
    """Call local Win32_Process.Create once and return its actual broker PID."""
    if os.name != "nt":
        raise BrokerUnavailable("broker_wmi_windows_required")
    if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
        raise BrokerUnavailable("broker_start_timeout")
    deadline = time.monotonic() + timeout
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    executable_path = Path(executable).resolve(strict=True)
    caller = current_identity()
    # Only this executable/module/root and identity restrictions can be invoked.
    # There is no shell, arbitrary command parameter, or remote WMI endpoint.
    argv = [
        str(executable_path),
        "-m",
        "marvd_mcp.cli",
        "--root",
        str(root),
        "broker-serve",
        "--expected-user-sid",
        caller.sid,
        "--expected-session-id",
        str(caller.session_id),
    ]
    command_line = subprocess.list2cmdline(argv)
    if "\0" in command_line or len(command_line) >= 32767:
        raise BrokerUnavailable("broker_wmi_command_invalid")
    environment = []
    for key, value in sorted(env.items()):
        if type(key) is not str or type(value) is not str or "\0" in key + value or "=" in key:
            raise BrokerUnavailable("broker_wmi_environment_invalid")
        environment.append(key + "=" + value)
    marker_path = root / _MARKER
    try:
        with InterProcessLock(
            "broker-wmi-launch", timeout=max(0.0, deadline - time.monotonic()), directory=root
        ):
            previous = read_json(marker_path)
            if previous is not None:
                if type(previous) is not dict:
                    raise BrokerUnavailable("broker_wmi_launch_record_invalid")
                if previous.get("state") in {"starting", "unknown"}:
                    raise BrokerUnavailable("broker_wmi_launch_outcome_unknown")
                if previous.get("state") == "created":
                    record = previous.get("record") or {}
                    try:
                        actual = _verify_process(record.get("pid"), caller, executable_path)
                    except Exception as error:
                        # Only a definite absent process permits another creation;
                        # access denial or an unobserved identity never does.
                        if getattr(error, "winerror", None) not in {87, 1168}:
                            try:
                                exited = process_has_exited(record.get("pid"))
                            except (OSError, ValueError):
                                exited = False
                            if not exited:
                                raise BrokerUnavailable(
                                    "broker_wmi_launch_identity_unavailable"
                                ) from error
                    else:
                        if actual == record.get("process_identity"):
                            return dict(record, spawned=False)
                        # A different creation time proves the recorded PID was reused.
                        if actual.get("process_created_at") == (
                            record.get("process_identity") or {}
                        ).get("process_created_at"):
                            raise BrokerUnavailable("broker_wmi_launch_identity_changed")
            attempt = {"attempt_id": str(uuid.uuid4()), "state": "starting", "root": str(root)}
            atomic_write_json(marker_path, attempt)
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
                    startup.ShowWindow = 0  # SW_HIDE; no foreground/interactive UI.
                    startup.CreateFlags = _CREATE_FLAGS
                    startup.EnvironmentVariables = environment
                    parameters = (
                        services.Get("Win32_Process")
                        .Methods_("Create")
                        .InParameters.SpawnInstance_()
                    )
                    parameters.CommandLine = command_line
                    parameters.CurrentDirectory = str(root)
                    parameters.ProcessStartupInformation = startup
                    # Attribute resolution is local setup, before the single
                    # potentially effectful RPC entry. Do not conflate its
                    # AttributeError with an uncertain Create invocation.
                    create_method = services.ExecMethod
                    if not callable(create_method):
                        raise TypeError("WMI ExecMethod is not callable")
                    response["create_invoked"] = True
                    result = create_method("Win32_Process", "Create", parameters)
                    response["return_value"] = result.Properties_("ReturnValue").Value
                    response["pid"] = result.Properties_("ProcessId").Value
                except Exception as error:
                    response["error"] = str(error)
                    response["exception_type"] = type(error).__name__
                finally:
                    try:
                        # Pywin32 releases IUnknown references when these worker
                        # proxies lose their last reference. Do that while this
                        # thread's COM apartment is still initialized.
                        result = None
                        parameters = None
                        startup = None
                        create_method = None
                        services = None
                        if initialized:
                            pythoncom.CoUninitialize()
                    finally:
                        done.set()

            try:
                threading.Thread(
                    target=create_once, name="marvd-broker-wmi-create", daemon=True
                ).start()
            except Exception as error:
                atomic_write_json(
                    marker_path,
                    {
                        **attempt,
                        "state": "failed",
                        "launch_state": "not_started",
                        "create_invoked": False,
                        "reason_code": "wmi_setup_failed",
                        "exception_type": type(error).__name__,
                        "error": str(error),
                    },
                )
                raise BrokerUnavailable("broker_wmi_launch_not_started:" + str(error)) from error
            if not done.wait(max(0.0, deadline - time.monotonic())):
                atomic_write_json(
                    marker_path, {**attempt, "state": "unknown", "reason_code": "wmi_timeout"}
                )
                raise BrokerUnavailable("broker_wmi_launch_outcome_unknown:timeout")
            code = response.get("return_value")
            if "error" in response or type(code) is not int:
                if response["create_invoked"] is False:
                    atomic_write_json(
                        marker_path,
                        {
                            **attempt,
                            "state": "failed",
                            "launch_state": "not_started",
                            "create_invoked": False,
                            "reason_code": "wmi_setup_failed",
                            "exception_type": response.get("exception_type"),
                            "error": response.get("error", "invalid_return"),
                        },
                    )
                    raise BrokerUnavailable(
                        "broker_wmi_launch_not_started:" + response.get("error", "invalid_return")
                    )
                atomic_write_json(
                    marker_path,
                    {
                        **attempt,
                        "state": "unknown",
                        "create_invoked": True,
                        "reason_code": "wmi_call_unconfirmed",
                        "exception_type": response.get("exception_type"),
                        "error": response.get("error", "invalid_return"),
                    },
                )
                raise BrokerUnavailable(
                    "broker_wmi_launch_outcome_unknown:" + response.get("error", "invalid_return")
                )
            if code != 0:
                atomic_write_json(marker_path, {**attempt, "state": "failed", "return_value": code})
                raise BrokerUnavailable(f"broker_wmi_create_failed:{code}")
            pid = response.get("pid")
            # Record the positive acknowledgement before any potentially failing
            # identity getter/callback, so another invocation cannot duplicate it.
            record = {
                "pid": pid,
                "creation_flags": "wmi_breakaway",
                "flags": _CREATE_FLAGS,
                "command": argv,
                "cwd": str(root),
                "launcher_pid": os.getpid(),
                "launch_method": "local_wmi",
                "wmi_return_value": code,
                "spawned": True,
                "sid": caller.sid,
                "session_id": caller.session_id,
                "environment": {key: env.get(key) for key in ("MARVD_BROKER_ROOT", "PYTHONPATH")},
            }
            atomic_write_json(marker_path, {**attempt, "state": "unknown", "record": record})
            try:
                record["process_identity"] = _verify_process(pid, caller, executable_path)
            except BrokerUnavailable:
                raise
            except Exception as error:
                raise BrokerUnavailable(
                    f"broker_wmi_process_identity_unavailable:pid={pid}:"
                    f"winerror={getattr(error, 'winerror', None)}"
                ) from error
            atomic_write_json(marker_path, {**attempt, "state": "created", "record": record})
            return record
    except TimeoutError as error:
        raise BrokerUnavailable("broker_wmi_launch_lock_timeout") from error


def prepare_broker_process(root: Path, sid: str, session_id: int) -> None:
    """Child-side identity refusal occurs before constructing a broker/worker."""
    actual = current_identity()
    refusal = authorize(actual, PeerIdentity(pid=actual.pid, sid=sid, session_id=session_id))
    if refusal:
        raise BrokerUnavailable("broker_wmi_" + refusal)
    import sys

    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    sys.stdin = open(os.devnull, encoding="utf-8")  # noqa: SIM115 - process stdin stays open
    log = (root / "broker.out.log").open("a", encoding="utf-8", buffering=1)
    sys.stdout = log
    sys.stderr = log
    # Native consumers can fail outside Python's exception machinery. Keep
    # fatal thread traces in the existing broker log as well as Python output.
    import faulthandler

    faulthandler.enable(file=log, all_threads=True)


def validate_ready_service(descriptor: dict, launched: dict) -> None:
    """Keep the pipe's existing same-user/session and actual process identity checks."""
    caller = current_identity()
    if descriptor.get("sid") != caller.sid or descriptor.get("session_id") != caller.session_id:
        raise BrokerUnavailable("broker_wmi_service_identity_mismatch")
    if Path(descriptor.get("root", "")).resolve() != Path(launched["cwd"]).resolve():
        raise BrokerUnavailable("broker_wmi_service_root_mismatch")
    pid = descriptor.get("pid")
    if type(pid) is not int or pid <= 0:
        raise BrokerUnavailable("broker_wmi_service_pid_invalid")
    try:
        refusal = authorize(_token_identity(pid), caller)
        actual = observe_process_identity(pid)
    except Exception as error:
        raise BrokerUnavailable("broker_wmi_service_identity_unavailable") from error
    if refusal:
        raise BrokerUnavailable("broker_wmi_" + refusal)
    if pid == launched["pid"] and actual != launched["process_identity"]:
        raise BrokerUnavailable("broker_wmi_service_process_changed")
    # A concurrent singleton winner or Python venv launcher child can have a
    # different PID; live() authenticates its pipe/descriptor, and any explicit
    # expected_service restriction is still enforced there, without relaxation.
