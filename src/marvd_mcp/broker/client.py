"""Thin broker client: discover, optionally start, then speak the session pipe.

Clients never execute work. Closing one (or killing the process) leaves the broker and its jobs
untouched, which is the property LR01 measures.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import time
from pathlib import Path

from .named_pipe import MAX_FRAME_BYTES, BrokerUnavailable, FrameRejected, call
from .service import SCHEMA_VERSION, broker_ready, clear_descriptor, read_descriptor
from .store import (
    DEFAULT_EVENT_LIMIT,
    MAX_STATUS_WAIT_MS,
    MAX_SUBMIT_WAIT_MS,
    READ_FIELDS,
    RESULT_CHUNK_BYTES,
    TERMINAL_STATES,
    JobStore,
    _bounded_int,
    _selection,
    broker_root,
)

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


def launch_broker(
    root: Path,
    *,
    python: str | None = None,
    on_spawn=None,
    timeout: float = 20.0,
) -> dict:
    """Create the fixed broker through local WMI outside the MCP caller's job."""
    from .wmi_launch import launch_fixed_broker

    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    env = _package_env()
    env["MARVD_BROKER_ROOT"] = str(root)
    env.pop(EXPECTED_SERVICE_ENV, None)  # old caller restriction is not the new service identity
    record = launch_fixed_broker(root, python or sys.executable, env, timeout=timeout)
    if on_spawn is not None and record.get("spawned") is True:
        on_spawn(record)  # Actual created PID, before ready polling; no callback-failure retry.
    return record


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
        deadline = time.monotonic() + max(0.0, timeout)
        descriptor = self.live()
        if descriptor is not None:
            return descriptor
        if self.expected_service is not None:
            raise BrokerUnavailable("broker_owned_service_not_ready")
        allowed = autostart_enabled() if autostart is None else autostart
        if not allowed:
            raise BrokerUnavailable("autostart_disabled")
        launched = launch_broker(
            self.root, on_spawn=on_launch, timeout=max(0.0, deadline - time.monotonic())
        )
        while True:
            descriptor = self.live()
            if descriptor is not None:
                if launched.get("launch_method") == "local_wmi":
                    from .wmi_launch import validate_ready_service

                    validate_ready_service(descriptor, launched)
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
        payload["response_max_bytes"] = min(self.max_frame_bytes, MAX_FRAME_BYTES)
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

    def submit(
        self,
        kind: str,
        request: dict,
        *,
        job_id: str | None = None,
        wait_ms: int = 0,
    ) -> dict:
        _bounded_int(wait_ms, 0, MAX_SUBMIT_WAIT_MS, "JOB_WAIT_INVALID")
        args: dict = {"kind": kind, "request": request}
        if job_id is not None:
            args["job_id"] = job_id
        # Submit exactly once. A lost acknowledgement is never a reason to replay.
        answer = self.request("submit", args)
        identifier = answer.get("job_id")
        if identifier is None:
            return answer
        store = JobStore(self.root)
        if wait_ms:
            return store.wait_for_terminal(
                identifier,
                wait_ms=wait_ms,
                max_bytes=self.max_frame_bytes,
                fields=list(READ_FIELDS) if kind == "domain.read" else None,
            )
        if "version" not in answer or any(
            key in answer for key in ("request", "result", "settled_receipts")
        ):
            return store.public_status(identifier, max_bytes=self.max_frame_bytes)
        return answer

    def status(
        self,
        job_id: str,
        *,
        wait_ms: int = 0,
        after_version: int | None = None,
        detail: str = "summary",
        fields: list[str] | None = None,
        steps: list[int] | None = None,
    ) -> dict:
        return self.control(
            "status",
            job_id=job_id,
            wait_ms=wait_ms,
            after_version=after_version,
            detail=detail,
            fields=fields,
            steps=steps,
        )

    def result(
        self,
        job_id: str,
        *,
        offset: int = 0,
        limit: int = RESULT_CHUNK_BYTES,
        field: str = "result",
        sha256: str | None = None,
    ) -> dict:
        return self.control(
            "result", job_id=job_id, offset=offset, limit=limit, field=field, sha256=sha256
        )

    def events(
        self,
        job_id: str,
        *,
        after: int = 0,
        limit: int = DEFAULT_EVENT_LIMIT,
        cursor: int | None = None,
    ) -> dict:
        return self.control("events", job_id=job_id, after=after, limit=limit, cursor=cursor)

    def cancel(self, job_id: str) -> dict:
        return self.control("cancel", job_id=job_id)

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

        deadline = None
        if op == "status":
            if set(args) - {"job_id", "wait_ms", "after_version", "detail", "fields", "steps"}:
                raise ValueError("JOB_STATUS_ARGUMENT_INVALID")
            wait_ms = _bounded_int(
                args.get("wait_ms", 0), 0, MAX_STATUS_WAIT_MS, "JOB_WAIT_INVALID"
            )
            if args.get("after_version") is not None:
                _bounded_int(args["after_version"], 0, 2**63 - 1, "JOB_VERSION_INVALID")
            _selection(args.get("detail", "summary"), args.get("fields"), args.get("steps"))
            deadline = time.monotonic() + wait_ms / 1000
        wire_args = dict(args)
        if op == "status":
            # The broker has a single pipe accept loop. Waiting belongs to this
            # client so cancellation and other callers can continue to use it.
            wire_args["wait_ms"] = 0

        def local_status(*, baseline: int | None = None):
            options = dict(args) if op == "status" else {"job_id": args["job_id"]}
            if baseline is not None and options.get("after_version") is None:
                options["after_version"] = baseline
            if deadline is not None:
                options["wait_ms"] = max(0, int((deadline - time.monotonic()) * 1000))
            return control_plane.status(root=self.root, max_bytes=self.max_frame_bytes, **options)

        if self.live() is not None:
            try:
                answer = self.request(op, wire_args, ensure=False)
                if (
                    op == "status"
                    and answer.get("job_id")
                    and args.get("wait_ms", 0)
                    and args.get("after_version") is None
                    and answer.get("state") not in TERMINAL_STATES
                    and type(answer.get("version")) is int
                ):
                    # Carry the pipe snapshot's version into the local wait so a
                    # change between those reads is returned instead of missed.
                    return local_status(baseline=answer["version"])
                # Older resident services may still emit the frame-size refusal
                # or lack result retrieval. Read the same authenticated root;
                # never resubmit work or repeat a cancellation to recover a reply.
                if op in {"status", "cancel"} and (
                    answer.get("reason_code") in {"response_too_large", "frame_too_large"}
                    or (
                        answer.get("job_id")
                        and (
                            "version" not in answer
                            or any(
                                key in answer for key in ("request", "result", "settled_receipts")
                            )
                            or (
                                op == "status"
                                and answer.get("unchanged")
                                and args.get("wait_ms", 0)
                            )
                        )
                    )
                ):
                    return local_status()
                legacy_events = op == "events" and (
                    answer.get("reason_code") in {"response_too_large", "frame_too_large"}
                    or ("events" in answer and "next_cursor" not in answer)
                )
                if not legacy_events and not (
                    op == "result" and answer.get("reason_code") == "op_unknown"
                ):
                    return answer
            except BrokerUnavailable:
                if op == "cancel":
                    return local_status()  # Do not repeat a cancellation after a lost reply.
            except FrameRejected as error:
                if error.reason_code != "frame_too_large" or op not in {
                    "status",
                    "cancel",
                    "result",
                    "events",
                }:
                    raise
                if op == "cancel":
                    return local_status()
        if op == "status":
            return local_status()
        if op == "result":
            if set(args) - {"job_id", "offset", "limit", "field", "sha256"}:
                raise ValueError("JOB_RESULT_ARGUMENT_INVALID")
            return control_plane.result(root=self.root, max_bytes=self.max_frame_bytes, **args)
        if op == "events":
            return control_plane.events(root=self.root, max_bytes=self.max_frame_bytes, **args)
        if op == "cancel":
            return control_plane.cancel(
                args["job_id"], root=self.root, max_bytes=self.max_frame_bytes
            )
        raise ValueError(f"control op not supported: {op}")


def schema_summary() -> dict:
    return {"schema_version": SCHEMA_VERSION, "autostart_env": AUTOSTART_ENV}
