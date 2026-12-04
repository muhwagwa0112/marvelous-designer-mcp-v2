"""Resident broker: one process per state root, durable jobs, one sequential worker.

The broker owns execution. Clients (MCP transports, CLI, scripts) submit or inspect jobs over a
session-scoped named pipe and may disconnect at any time; nothing in this module ties job
lifetime to a client, and closing a client never cancels or joins a job (LR01).
"""

from __future__ import annotations

import contextlib
import json
import secrets
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..atomic import atomic_write_json, read_json
from ..lock import InterProcessLock
from . import control
from .named_pipe import MAX_FRAME_BYTES, BrokerUnavailable, PipeServer, current_identity, pipe_name
from .store import DuplicateJob, JobStore, broker_root
from .worker import JobWorker

SCHEMA_VERSION = 1
DESCRIPTOR_NAME = "broker.json"
CONTROL_OPS = {
    "ping",
    "broker_status",
    "submit",
    "status",
    "result",
    "events",
    "cancel",
    "shutdown",
    "authoring_submit",
    "find_intent",
    "native_garment_submit",
    "authoring_activation_contract",
}


def descriptor_path(root: Path) -> Path:
    return Path(root) / DESCRIPTOR_NAME


def read_descriptor(root: Path) -> dict | None:
    try:
        payload = read_json(descriptor_path(root))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def clear_descriptor(root: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        descriptor_path(root).unlink()


def pid_alive(pid: int) -> bool:
    """Process liveness without os.kill: on Windows os.kill(pid, 0) terminates the target."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    import win32api
    import win32con
    import win32process

    try:
        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    except Exception:  # noqa: BLE001 - an unopenable process is not ours
        return False
    try:
        return win32process.GetExitCodeProcess(handle) == 259  # STILL_ACTIVE
    finally:
        win32api.CloseHandle(handle)


class BrokerService:
    def __init__(
        self,
        root: Path | None = None,
        *,
        runner: Callable[[dict], dict] | None = None,
        poll_seconds: float = 0.25,
        max_frame_bytes: int = MAX_FRAME_BYTES,
    ) -> None:
        self.root = Path(root) if root is not None else broker_root()
        self.root.mkdir(parents=True, exist_ok=True)
        self.store = JobStore(self.root)
        self.worker = JobWorker(self.store, runner=runner)
        self.poll_seconds = poll_seconds
        self.max_frame_bytes = max_frame_bytes
        self.log_path = self.root / "broker.log"
        self.descriptor: dict[str, Any] = {}
        self.pipe: PipeServer | None = None
        self._stop = threading.Event()
        self._lock = InterProcessLock("broker", timeout=0.0, directory=self.root)
        self._threads: list[threading.Thread] = []
        self._wal_anchor: sqlite3.Connection | None = None
        self._started_at = time.time()

    def _open_wal_anchor(self) -> None:
        """Keep WAL -shm mapped while the broker is live to prevent teardown lock races."""
        if self._wal_anchor is not None or not self.store.path.is_file():
            return
        anchor = sqlite3.connect(
            self.store.path.resolve().as_uri() + "?mode=ro",
            timeout=10.0,
            isolation_level=None,
            uri=True,
            check_same_thread=False,
        )
        try:
            anchor.execute("PRAGMA query_only=ON")
            anchor.execute("PRAGMA busy_timeout=10000")
            anchor.execute("SELECT 1 FROM meta LIMIT 1").fetchone()
        except Exception:
            anchor.close()
            raise
        self._wal_anchor = anchor

    def _close_wal_anchor(self) -> None:
        anchor = self._wal_anchor
        self._wal_anchor = None
        if anchor is not None:
            with contextlib.suppress(Exception):
                anchor.close()

    # -- lifecycle ---------------------------------------------------------------
    def start(self) -> dict[str, Any]:
        """Become the one broker for this state root. TimeoutError when another one holds it."""
        self._lock.__enter__()
        try:
            identity = current_identity()
            epoch = self.store.claim_epoch()
            self._open_wal_anchor()
            self.descriptor = {
                "schema_version": SCHEMA_VERSION,
                "pid": identity.pid,
                "sid": identity.sid,
                "session_id": identity.session_id,
                "instance_id": str(uuid.uuid4()),
                "nonce": secrets.token_urlsafe(24),
                "epoch": epoch,
                "root": str(self.root),
                "pipe": pipe_name(self.root),
                "started_at": self._started_at,
            }
            atomic_write_json(descriptor_path(self.root), self.descriptor)
            reconciled = self.store.reconcile_running()
            if reconciled:
                self.log("reconciled_running", {"jobs": reconciled, "reason_code": "LEADER_LOST"})
            self.pipe = PipeServer(
                self.descriptor["pipe"],
                self.handle,
                max_bytes=self.max_frame_bytes,
                on_event=self.log,
            )
            self._threads = [
                threading.Thread(
                    target=self.pipe.serve_forever,
                    args=(self._stop,),
                    name="marvd-broker-pipe",
                    daemon=True,
                ),
                threading.Thread(target=self._worker_loop, name="marvd-broker-worker", daemon=True),
            ]
            for thread in self._threads:
                thread.start()
            self.log("started", {"epoch": epoch, "instance_id": self.descriptor["instance_id"]})
        except BaseException:
            self._close_wal_anchor()
            self._lock.__exit__(None, None, None)
            clear_descriptor(self.root)
            raise
        return dict(self.descriptor)

    def stop(self, *, timeout: float = 10.0) -> dict[str, Any]:
        self._stop.set()
        if self.pipe is not None:
            self.pipe.wake()
        deadline = time.monotonic() + max(0.0, timeout)
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        self._close_wal_anchor()
        clear_descriptor(self.root)
        self.log("stopped", None)
        # Stopping twice is allowed.
        with contextlib.suppress(Exception):
            self._lock.__exit__(None, None, None)
        self._threads = []
        return {"status": "stopped", "root": str(self.root)}

    def serve_forever(self, *, poll_seconds: float | None = None) -> dict[str, Any]:
        """Run in the foreground until a shutdown request (or Ctrl+C) arrives."""
        self.start()
        try:
            while not self._stop.wait(poll_seconds or 1.0):
                pass
        except KeyboardInterrupt:  # pragma: no cover - interactive only
            pass
        return self.stop()

    # -- internals ---------------------------------------------------------------
    def log(self, kind: str, detail: dict | None) -> None:
        line = json.dumps(
            {
                "at": time.time(),
                "pid": self.descriptor.get("pid", 0),
                "instance_id": self.descriptor.get("instance_id"),
                "kind": kind,
                "detail": detail,
            },
            sort_keys=True,
        )
        try:
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.worker.reconcile_pending(max_requests=8, deadline=time.monotonic() + 0.5)
            except Exception as error:  # A historical receipt must not starve new jobs.
                self.log("reconciliation_error", {"error": type(error).__name__})
            try:
                settled = self.worker.run_once()
            except Exception as error:  # noqa: BLE001 - the worker must outlive any job failure
                self.log("worker_error", {"error": type(error).__name__})
                settled = None
            if settled is None:
                self._stop.wait(max(0.05, self.poll_seconds))
            else:
                self.log(
                    "job_settled", {"job_id": settled.get("job_id"), "state": settled.get("state")}
                )

    def _check_nonce(self, request: dict) -> str | None:
        if request.get("nonce") != self.descriptor.get("nonce"):
            return "instance_nonce_invalid"
        return None

    def handle(self, request: dict, peer=None) -> dict[str, Any]:
        """Route broker control; authoring admission observes MD and claims its writer."""
        op = request.get("op")
        if op not in CONTROL_OPS:
            return {"status": "rejected", "reason_code": "op_unknown"}
        if op in {"ping", "broker_status"}:
            return self.broker_status()
        refusal = self._check_nonce(request)
        if refusal is not None:
            return {"status": "rejected", "reason_code": refusal}
        args = request.get("args") or {}
        if not isinstance(args, dict):
            return {"status": "rejected", "reason_code": "args_invalid"}
        try:
            response_limit = request.get("response_max_bytes", self.max_frame_bytes)
            if type(response_limit) is not int or response_limit <= 0:
                raise ValueError("PUBLIC_RESPONSE_LIMIT_INVALID")
            response_limit = min(response_limit, self.max_frame_bytes, MAX_FRAME_BYTES)
            if op == "authoring_activation_contract":
                if args:
                    raise ValueError("AUTHORING_ACTIVATION_CONTRACT_ARGUMENTS_INVALID")
                from ..authoring_activation import admission_contract

                return {
                    "status": "ok",
                    "instance_id": self.descriptor["instance_id"],
                    "root": str(self.root.resolve()),
                    "admission": admission_contract(),
                }
            if op == "native_garment_submit":
                from .garment import admit_native_garment_request
                from .store import public_job_status

                return public_job_status(
                    admit_native_garment_request(args["request"], store=self.store),
                    max_bytes=response_limit,
                )
            if op == "authoring_submit":
                from ..authoring_activation import AuthoringActivationUnconfirmed
                from .authoring import (
                    register_authoring_session,
                    revoke_unsubmitted_grant,
                    validate_request,
                )
                from .store import public_job_status

                kind, intent = args["kind"], args["request"]
                validate_request(kind, intent)
                existing = self.store.find_intent(intent["intent_id"], args.get("payload_sha256"))
                if existing is not None:
                    return public_job_status(existing, max_bytes=response_limit)
                try:
                    grant = register_authoring_session(
                        intent,
                        intent["approval_receipt"],
                        intent["approval_receipt"]["scope"]["instance"],
                        store=self.store,
                    )
                except AuthoringActivationUnconfirmed as error:
                    # This exact exception is raised before the issuer enters its
                    # grant transaction. Generic args_invalid is never promoted.
                    calibration = intent["plan"].get("calibration")
                    lease_id = calibration.get("lease_id") if type(calibration) is dict else None
                    return {
                        "status": "rejected",
                        "reason_code": str(error),
                        "detail": str(error),
                        "intent_id": intent["intent_id"],
                        "lease_id": lease_id,
                        "submission_state": "not_submitted",
                        "admission_stage": "before_grant",
                        "effect_state": "none",
                        "native_started": False,
                    }
                try:
                    if grant["grant_id"] != intent["grant_id"]:
                        raise ValueError("AUTHORING_GRANT_ID_MISMATCH")
                    value = self.store.submit_intent(
                        kind,
                        intent,
                        intent_id=intent["intent_id"],
                        payload_sha256=args.get("payload_sha256"),
                    )
                except Exception:
                    # A transaction can have committed before status projection failed.
                    # Existing intent publication wins over a lost submit acknowledgement.
                    existing = self.store.find_intent(intent["intent_id"])
                    if existing is not None:
                        return public_job_status(existing, max_bytes=response_limit)
                    revoke_unsubmitted_grant(self.store, grant)
                    raise
                return public_job_status(value, max_bytes=response_limit)
            if op == "find_intent":
                return control.find_intent(root=self.root, **args)
            if op == "submit":
                # Waiting is performed by BrokerClient after durable acceptance;
                # this single pipe loop must remain available to other callers.
                if args.get("wait_ms", 0) != 0:
                    raise ValueError("JOB_WAIT_CLIENT_ONLY")
                return control.submit(
                    args["kind"],
                    args.get("request") or {},
                    job_id=args.get("job_id"),
                    root=self.root,
                    max_bytes=response_limit,
                )
            if op == "status":
                if set(args) - {"job_id", "wait_ms", "after_version", "detail", "fields", "steps"}:
                    raise ValueError("JOB_STATUS_ARGUMENT_INVALID")
                if args.get("wait_ms", 0) != 0:
                    raise ValueError("JOB_WAIT_CLIENT_ONLY")
                return control.status(root=self.root, max_bytes=response_limit, **args)
            if op == "result":
                if set(args) - {"job_id", "offset", "limit", "field", "sha256"}:
                    raise ValueError("JOB_RESULT_ARGUMENT_INVALID")
                return control.result(root=self.root, max_bytes=response_limit, **args)
            if op == "events":
                if set(args) - {"job_id", "after", "limit", "cursor"}:
                    raise ValueError("JOB_EVENT_ARGUMENT_INVALID")
                return control.events(root=self.root, max_bytes=response_limit, **args)
            if op == "cancel":
                return control.cancel(args["job_id"], root=self.root, max_bytes=response_limit)
        except DuplicateJob as error:
            return {
                "status": "rejected",
                "reason_code": "request_identity_reused",
                "detail": str(error),
            }
        except KeyError as error:
            return {"status": "rejected", "reason_code": "args_missing", "detail": str(error)}
        except (TypeError, ValueError) as error:
            from .authoring import AuthoringWriterOwnedError

            if isinstance(error, AuthoringWriterOwnedError):
                hint = (
                    "Inspect blocking_job_id with md_job_get. "
                    "When owner_state is 'idle', try md_job_cancel(job_id=blocking_job_id) "
                    "first—it cleanly settles and releases the lock if all dispatches already "
                    "have authenticated settlements. If blocking_job_state stays 'unknown' "
                    "because a native dispatch is still unsettled, save manually in MD and "
                    "restart MD."
                )
                return {
                    "status": "rejected",
                    "reason_code": "AUTHORING_WRITER_OWNED",
                    "detail": str(error),
                    "owner_state": error.owner_state,
                    "owner_grant_id": error.grant_id,
                    "blocking_job_id": error.job_id,
                    "blocking_job_state": error.job_state,
                    "recovery_hint": hint,
                }
            return {"status": "rejected", "reason_code": "args_invalid", "detail": str(error)}
        except LookupError as error:
            return {"status": "not_found", "reason_code": "job_not_found", "detail": str(error)}
        # op == "shutdown": acknowledged first, the loop leaves after the answer is written.
        self._stop.set()
        return {"status": "stopping", "root": str(self.root)}

    def broker_status(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "pid": self.descriptor.get("pid"),
            "instance_id": self.descriptor.get("instance_id"),
            "epoch": self.descriptor.get("epoch"),
            "pipe": self.descriptor.get("pipe"),
            "root": str(self.root),
            "uptime_seconds": round(time.time() - self._started_at, 3),
            "schema_version": SCHEMA_VERSION,
        }


def broker_ready(root: Path, *, wait_seconds: float = 0.0) -> dict | None:
    """Descriptor of a broker that is alive and answering right now, else None."""
    from .named_pipe import call

    deadline = time.monotonic() + max(0.0, wait_seconds)
    while True:
        descriptor = read_descriptor(root)
        if descriptor and pid_alive(int(descriptor.get("pid") or 0)):
            try:
                answer = call(str(descriptor.get("pipe")), {"op": "ping"}, wait_ms=500)
            except BrokerUnavailable:
                answer = None
            if (
                answer
                and answer.get("status") == "ok"
                and answer.get("instance_id") == descriptor.get("instance_id")
            ):
                return descriptor
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.1)
