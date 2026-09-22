"""Instance-serialised job worker: the broker, not the client, owns execution.

One worker processes one job at a time. Jobs are claimed from the durable store (atomic
queued -> running), executed through the existing domain service entry point, and settled back
into the store, so a client can disconnect without stopping the work.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable

from .store import JobStore

SELFTEST_KIND = "broker.selftest"


def selftest_runner(job: dict) -> dict:
    """Non-MD job that qualifies broker lifetime, cancel and fence behaviour (LR01/LR09/LR19)."""
    request = job.get("request") or {}
    seconds = float(request.get("sleep_seconds") or 0.0)
    if seconds > 0:
        time.sleep(min(seconds, 300.0))
    return {"status": "ok", "job_id": job.get("job_id"), "slept_seconds": seconds,
            "broker_pid": os.getpid()}


def default_runner(job: dict) -> dict:
    """Production wiring: build the deployment runtime, then call the domain service."""
    if job.get("kind") == SELFTEST_KIND:
        return selftest_runner(job)
    from ..bootstrap import create_v3_runtime
    from ..domain_services import run_domain

    request = job["request"]
    deployment = Path(request["deployment"])
    runtime = create_v3_runtime(deployment, allow_local_edits=bool(request.get("allow_local_edits")),
                                allow_local_restore=bool(request.get("allow_local_restore")))
    try:
        return run_domain(runtime, request["domain"], request["profile_id"],
                          request.get("payload") or {}, request.get("pid"),
                          cancel=request.get("cancel") or (lambda: False))
    finally:
        close = getattr(runtime, "close", None)
        if callable(close):
            close()


class JobWorker:
    def __init__(self, store: JobStore, runner: Callable[[dict], dict] | None = None):
        self.store = store
        self.runner = runner if runner is not None else default_runner

    def run_once(self) -> dict | None:
        """Claim and settle at most one job; returns the settled status or None."""
        claimed = self.store.claim_next()
        if claimed is None:
            return None
        job_id = claimed["job_id"]
        job = {"job_id": job_id, "kind": claimed["kind"], "request": claimed["request"]}
        if claimed["cancel_requested"]:
            return self.store.transition(job_id, "cancelled",
                                         detail={"reason": "cancel_before_start"})
        try:
            result = self.runner(job)
            if not isinstance(result, dict):
                raise TypeError("WORKER_RESULT_INVALID")
        except Exception as error:  # noqa: BLE001 - the store records the failure
            return self.store.transition(job_id, "failed",
                                         result={"error": type(error).__name__,
                                                 "message": str(error)[:400]})
        after = self.store.status(job_id)
        detail = {"cancel_requested_during_run": bool(after["cancel_requested"])}
        blocked = result.get("status") in {"blocked", "precondition_failed"}
        return self.store.transition(job_id, "failed" if blocked else "completed",
                                     result=result, detail=detail)

    def run_until_idle(self, *, max_jobs: int = 100) -> list[dict]:
        settled = []
        for _ in range(max_jobs):
            outcome = self.run_once()
            if outcome is None:
                break
            settled.append(outcome)
        return settled

    def loop(self, stop: Callable[[], bool] = lambda: False, *, poll_seconds: float = 0.5,
             max_jobs: int | None = None) -> None:
        handled = 0
        while not stop():
            outcome = self.run_once()
            if outcome is None:
                time.sleep(max(0.05, poll_seconds))
                continue
            handled += 1
            if max_jobs is not None and handled >= max_jobs:
                return


def load_request(job: dict) -> dict[str, Any]:
    """Small helper for callers that only have a job row."""
    return dict(job.get("request") or {})
