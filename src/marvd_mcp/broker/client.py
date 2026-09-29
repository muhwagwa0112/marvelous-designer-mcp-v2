"""Thin broker client: discover, optionally start, then speak the session pipe.

Clients never execute work. Closing one (or killing the process) leaves the broker and its jobs
untouched, which is the property LR01 measures.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from .named_pipe import MAX_FRAME_BYTES, BrokerUnavailable, call
from .service import SCHEMA_VERSION, broker_ready, clear_descriptor, read_descriptor
from .store import broker_root

AUTOSTART_ENV = "MARVD_BROKER_AUTOSTART"
EXPECTED_SERVICE_ENV = "MARVD_BROKER_EXPECTED_SERVICE"


def require_service_identity(descriptor: dict, expected: dict) -> None:
    """An optional caller restriction, never a grant to adopt or replace a service."""
    from ..shared.bootstrap import observe_process_identity

    for key in ("instance_id", "pid", "epoch", "root"):
        if descriptor.get(key) != expected["descriptor"].get(key):
            raise BrokerUnavailable("broker_service_identity_changed")
    actual = observe_process_identity(descriptor["pid"])
    if any(
        actual.get(k) != expected["process"].get(k)
        for k in ("pid", "process_created_at", "executable_identity", "executable_path")
    ):
        raise BrokerUnavailable("broker_service_process_changed")


def autostart_enabled() -> bool:
    """Autostart is on by default; MARVD_BROKER_AUTOSTART=0 embeds the client only."""
    return os.environ.get(AUTOSTART_ENV, "1").strip().lower() not in {"0", "false", "no", "off"}


def _package_env() -> dict[str, str]:
    import marvd_mcp

    env = dict(os.environ)
    package_root = Path(marvd_mcp.__file__).resolve().parents[1]
    if (package_root / "marvd_mcp").is_dir():
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(package_root) + (os.pathsep + existing if existing else "")
    return env


def launch_broker(root: Path, *, python: str | None = None, on_spawn=None) -> dict:
    """Start a detached broker process and report which flags the OS accepted."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    log = (root / "broker.out.log").open("ab")
    # `marvd_mcp.__main__` is the MCP server entry point, so the broker starts through the CLI.
    base = [python or sys.executable, "-m", "marvd_mcp.cli", "--root", str(root), "broker-serve"]
    env = _package_env()
    env["MARVD_BROKER_ROOT"] = str(root)
    env.pop(EXPECTED_SERVICE_ENV, None)  # old caller restriction is not the new service identity
    attempts = [
        (
            "breakaway",
            subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NEW_PROCESS_GROUP
            | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000),
        ),
        ("detached", subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP),
    ]
    last: OSError | None = None
    try:
        for label, flags in attempts:
            try:
                process = subprocess.Popen(
                    base,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    creationflags=flags,
                    close_fds=True,
                    env=env,
                    cwd=str(root),
                )
            except OSError as error:
                last = error
                continue
            record = {
                "pid": process.pid,
                "creation_flags": label,
                "command": base,
                "cwd": str(root),
                "launcher_pid": os.getpid(),
                "environment": {key: env.get(key) for key in ("MARVD_BROKER_ROOT", "PYTHONPATH")},
            }
            if on_spawn is not None:
                on_spawn(record)  # before ready polling or any job; no callback-failure spawn retry
            return record
        raise BrokerUnavailable(f"broker_spawn_failed:{last}")
    finally:
        log.close()


class BrokerClient:
    def __init__(
        self,
        root: Path | None = None,
        *,
        max_frame_bytes: int = MAX_FRAME_BYTES,
        expected_service: dict | None = None,
    ) -> None:
        self.root = Path(root) if root is not None else broker_root()
        self.max_frame_bytes = max_frame_bytes
        raw = os.environ.get(EXPECTED_SERVICE_ENV)
        self.expected_service = (
            expected_service if expected_service is not None else (json.loads(raw) if raw else None)
        )
        if self.expected_service is not None and (
            Path(self.expected_service["descriptor"]["root"]).resolve() != self.root.resolve()
        ):
            raise BrokerUnavailable("broker_expected_root_mismatch")

    def descriptor(self) -> dict | None:
        return read_descriptor(self.root)

    def live(self, *, wait_seconds: float = 0.0) -> dict | None:
        descriptor = broker_ready(self.root, wait_seconds=wait_seconds)
        if self.expected_service is not None:
            observed = descriptor or self.descriptor()
            if observed is not None:
                require_service_identity(observed, self.expected_service)
        return descriptor

    def ensure(
        self, *, timeout: float = 20.0, autostart: bool | None = None, on_launch=None
    ) -> dict:
        descriptor = self.live()
        if descriptor is not None:
            return descriptor
        if self.expected_service is not None:
            raise BrokerUnavailable("broker_owned_service_not_ready")
        allowed = autostart_enabled() if autostart is None else autostart
        if not allowed:
            raise BrokerUnavailable("autostart_disabled")
        launched = (
            launch_broker(self.root, on_spawn=on_launch)
            if on_launch is not None
            else launch_broker(self.root)
        )
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            descriptor = self.live()
            if descriptor is not None:
                descriptor = dict(descriptor, launched=launched)
                return descriptor
            if time.monotonic() >= deadline:
                tail = ""
                with contextlib.suppress(OSError):
                    tail = (self.root / "broker.out.log").read_text(
                        encoding="utf-8", errors="replace"
                    )[-400:]
                raise BrokerUnavailable(
                    f"broker_start_timeout:pid={launched['pid']}:"
                    f"flags={launched['creation_flags']}:log_tail={tail.strip()}"
                )
            time.sleep(0.1)

    def request(
        self,
        op: str,
        args: dict | None = None,
        *,
        ensure: bool = True,
        timeout: float = 20.0,
        wait_ms: int = 5000,
    ) -> dict:
        descriptor = self.ensure(timeout=timeout) if ensure else self.live()
        if descriptor is None:
            raise BrokerUnavailable("broker_not_running")
        payload: dict = {"op": op, "nonce": descriptor.get("nonce")}
        if args is not None:
            payload["args"] = args
        answer = call(
            str(descriptor["pipe"]), payload, wait_ms=wait_ms, max_bytes=self.max_frame_bytes
        )
        if answer.get("reason_code") == "instance_nonce_invalid":
            # The broker restarted between discovery and the request; retry once on the new one.
            fresh = self.live(wait_seconds=5.0)
            if fresh is not None and fresh.get("instance_id") != descriptor.get("instance_id"):
                return self.request(op, args, ensure=False, timeout=timeout, wait_ms=wait_ms)
        return answer

    def submit(self, kind: str, request: dict, *, job_id: str | None = None) -> dict:
        args: dict = {"kind": kind, "request": request}
        if job_id is not None:
            args["job_id"] = job_id
        return self.request("submit", args)

    def status(self, job_id: str) -> dict:
        return self.request("status", {"job_id": job_id})

    def events(self, job_id: str, *, after: int = 0) -> dict:
        return self.request("events", {"job_id": job_id, "after": after})

    def cancel(self, job_id: str) -> dict:
        return self.request("cancel", {"job_id": job_id})

    def shutdown(self, *, timeout: float = 5.0) -> dict:
        answer = self.request("shutdown", {}, timeout=timeout)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.live() is None:
                clear_descriptor(self.root)
                return dict(answer, stopped=True)
            time.sleep(0.1)
        return dict(answer, stopped=False)

    def control(self, op: str, **args) -> dict:
        """Answer a control op from the live broker when there is one, else from the store.

        Either path is MD-free: no session, bootstrap trigger or writer claim is created (LR10).
        """
        from . import control as control_plane

        if self.live() is not None:
            try:
                return self.request(op, args, ensure=False)
            except BrokerUnavailable:
                pass
        if op == "status":
            return control_plane.status(args["job_id"], root=self.root)
        if op == "events":
            return {
                "job_id": args["job_id"],
                "events": control_plane.events(
                    args["job_id"], after=int(args.get("after") or 0), root=self.root
                ),
            }
        if op == "cancel":
            return control_plane.cancel(args["job_id"], root=self.root)
        raise ValueError(f"control op not supported: {op}")


def schema_summary() -> dict:
    return {"schema_version": SCHEMA_VERSION, "autostart_env": AUTOSTART_ENV}
