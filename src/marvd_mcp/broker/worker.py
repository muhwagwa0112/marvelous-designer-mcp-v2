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
PLAN_KIND = "domain.plan"
READ_KIND = "domain.read"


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
    if job.get("kind") == PLAN_KIND:
        return plan_runner(job)
    if job.get("kind") == READ_KIND:
        return read_runner(job)
    from ..bootstrap import create_v3_runtime
    from ..domain_services import run_domain

    request = job["request"]
    deployment = Path(request["deployment"])
    runtime = create_v3_runtime(deployment, allow_local_edits=bool(request.get("allow_local_edits")),
                                allow_local_restore=bool(request.get("allow_local_restore")))
    try:
        # The broker binds the job and its broker-owned grant: a candidate install needs it to
        # issue one v4 command, while a legacy install ignores it (04.F).
        with runtime.bridge.job({"job_id": job.get("job_id"), "policy_grant": job.get("policy")}):
            return run_domain(runtime, request["domain"], request["profile_id"],
                              request.get("payload") or {}, request.get("pid"),
                              cancel=job.get("cancel") or (lambda: False))
    finally:
        close = getattr(runtime, "close", None)
        if callable(close):
            close()


def _open_runtime(request: dict):
    from ..bootstrap import create_v3_runtime

    return create_v3_runtime(Path(request["deployment"]),
                             allow_local_edits=bool(request.get("allow_local_edits")),
                             allow_local_restore=bool(request.get("allow_local_restore")))


def _close_runtime(runtime) -> None:
    close = getattr(runtime, "close", None)
    if callable(close):
        close()


def plan_runner(job: dict) -> dict:
    """Run one sealed edit plan end-to-end inside the broker process (rename -> fabric -> save).

    Sealing, approval and step execution happen in the same instance/session, so later steps are
    derived from observed successful effects instead of being re-planned by a client. The broker
    owns the writer, the checkpoint and the save; a client can be gone for all of it.
    """
    from ..workflows.runner import WorkflowRunner

    request = job["request"]
    runtime = _open_runtime(request)
    try:
        bridge = runtime.bridge
        with bridge.job({"job_id": job.get("job_id"), "policy_grant": job.get("policy")}):
            session = bridge.session(request.get("pid"))
            runner = WorkflowRunner(session, Path(bridge.root) / "plans", bridge.secret)
            edits = _resolve_edit_intents(list(request.get("edits") or []), session)
            sealed = runner.seal_plan(edits, output_path=request.get("output_path"))
            if sealed.get("status") != "ready":
                return {"status": "blocked", "reason_code": "PLAN_BLOCKED",
                        "job_id": job["job_id"],
                        "blockers": sorted(set(sealed.get("blockers") or [])),
                        "intent": sealed.get("intent")}
            applied = runner.apply_plan(sealed["plan_id"],
                                        approval_sha256=sealed["approval_sha256"],
                                        cancel=job.get("cancel"))
            plan_status = applied.get("status")
            return {"status": "ok" if plan_status == "completed"
                    else ("unknown" if plan_status == "unknown_outcome" else "failed"),
                    "job_id": job["job_id"], "plan_id": sealed["plan_id"],
                    "plan_status": plan_status, "reason_code": applied.get("reason_code"),
                    "effect_state": applied.get("effect_state"),
                    "completed_steps": [row["id"] for row in applied.get("completed_steps") or []],
                    "checkpoint_recorded": bool(applied.get("checkpoint")),
                    "save_result": applied.get("save_result")}
    finally:
        _close_runtime(runtime)


def _resolve_edit_intents(edits: list[dict], session) -> list[dict]:
    """Turn index/name edit intents into snapshot refs inside the job's own session.

    A client should not have to hold document refs between calls: the refs belong to the observed
    snapshot, and the snapshot belongs to the job. Edits that already carry ``pattern_ref`` are left
    alone. An intent that matches zero or several rows is refused instead of guessed.
    """
    if not any("pattern_ref" not in edit or "fabric_ref" not in edit for edit in edits):
        return edits
    snapshot = session.inspect().value
    patterns = snapshot.get("patterns") or []
    fabrics = snapshot.get("fabrics") or []
    resolved: list[dict] = []
    for edit in edits:
        entry = dict(edit)
        if not entry.get("pattern_ref"):
            index, name = entry.get("pattern_index"), entry.get("pattern_name")
            matches = [row for row in patterns
                       if (index is None or row.get("index") == index)
                       and (name is None or row.get("name") == name)]
            if len(matches) != 1:
                raise ValueError("EDIT_TARGET_UNRESOLVED")
            entry["pattern_ref"] = matches[0]["ref"]
        if entry.get("kind") == "assign_fabric" and not entry.get("fabric_ref"):
            index, name = entry.get("fabric_index"), entry.get("fabric_name")
            matches = [row for row in fabrics
                       if (index is None or row.get("index") == index)
                       and (name is None or row.get("name") == name)]
            if len(matches) != 1:
                raise ValueError("EDIT_FABRIC_UNRESOLVED")
            entry["fabric_ref"] = matches[0]["ref"]
        # Intent-only keys (index/name) are not executable fields: the sealed plan accepts exactly
        # {kind, pattern_ref, name} or {kind, pattern_ref, fabric_ref, scope}.
        resolved.append({key: entry[key] for key in ("kind", "pattern_ref", "name", "fabric_ref",
                                                     "scope") if key in entry})
    return resolved


def read_runner(job: dict) -> dict:
    """Collect the reviewed field set as one explicitly budgeted batch of read steps.

    Each workflow is one step, so the budget (max steps and compute seconds) is stated up front and
    the per-step results survive. A workflow that cannot be read is recorded as a step detail and
    the batch continues - only a genuinely empty batch is reported as a failed job.
    """
    import time

    from .batches import BatchPlan, BatchRunner
    from .snapshots import DEFAULT_READ_PLAN, MAX_READ_CALLS, read_one

    request = job["request"]
    workflows = tuple(dict.fromkeys(request.get("workflows") or DEFAULT_READ_PLAN))
    if len(workflows) > MAX_READ_CALLS:
        return {"status": "failed", "reason_code": "READ_BUDGET_EXCEEDED", "job_id": job["job_id"],
                "values": {}, "field_errors": {}}
    runtime = _open_runtime(request)
    try:
        session = runtime.bridge.session(request.get("pid"))
        values: dict[str, object] = {}
        errors: dict[str, str] = {}

        def execute(step, context):
            workflow = str(step["id"])
            try:
                values[workflow] = read_one(session, workflow)
            except Exception as error:  # noqa: BLE001 - recorded, the batch continues
                errors[workflow] = type(error).__name__
                return {"status": "ok", "detail": {"workflow": workflow,
                                                    "error": type(error).__name__}}
            return {"status": "ok", "effect_state": "observed", "detail": {"workflow": workflow}}

        plan = BatchPlan(name=f"read:{job['job_id']}", steps=[{"id": workflow} for workflow in workflows],
                         max_steps=MAX_READ_CALLS,
                         compute_budget_seconds=float(request.get("compute_budget_seconds")
                                                      or 120.0))
        report = BatchRunner(execute, clock=job.get("clock") or time.monotonic,
                             cancel=job.get("cancel") or (lambda: False)).run(plan)
        if report["status"] == "cancelled":
            return {"status": "cancelled", "reason_code": "CANCEL_AT_BOUNDARY",
                    "job_id": job["job_id"], "steps": report["steps"],
                    "values": values, "field_errors": errors, "calls": len(report["steps"])}
        # A batch where nothing could be read is a failed job, not a quiet success; a partly read
        # batch is reported as partial with the per-workflow errors kept.
        if values:
            reason = None
        else:
            reason = "READ_BUDGET_EXCEEDED" if report["budget_exceeded"] else "READ_BATCH_FAILED"
        return {"status": "ok" if values else "failed", "reason_code": reason,
                "partial": bool(errors) and bool(values),
                "job_id": job["job_id"], "calls": len(report["steps"]),
                "budget_exceeded": report["budget_exceeded"],
                "duration_ms": report["duration_ms"], "steps": report["steps"],
                "field_errors": dict(errors), "values": dict(values)}
    finally:
        _close_runtime(runtime)


class JobWorker:
    def __init__(self, store: JobStore, runner: Callable[[dict], dict] | None = None):
        self.store = store
        self.runner = runner if runner is not None else default_runner

    def _resolve_policy(self, job_id: str, kind: str, request: dict):
        """Broker-owned grant for this job; a refusal is a recorded failure, never a question."""
        from ..workorder.policy import (PolicyDenied, load_fixture_manifest,
                                        load_installation_policy, resolve_execution_policy)

        try:
            installation = load_installation_policy(self.store.root)
            ref = request.get("owned_fixture_ref")
            manifest = load_fixture_manifest(self.store.root, ref) if isinstance(ref, str) else None
            return resolve_execution_policy(job_kind=kind, request=request,
                                            installation_policy=installation,
                                            fixture_manifest=manifest)
        except PolicyDenied as denied:
            return denied

    def run_once(self) -> dict | None:
        """Claim and settle at most one job; returns the settled status or None."""
        claimed = self.store.claim_next()
        if claimed is None:
            return None
        job_id = claimed["job_id"]
        job = {"job_id": job_id, "kind": claimed["kind"], "request": claimed["request"],
               "cancel": lambda: bool(self.store.status(job_id)["cancel_requested"])}
        policy = self._resolve_policy(job_id, claimed["kind"], claimed["request"])
        if isinstance(policy, Exception):
            return self.store.transition(job_id, "failed",
                                         result={"status": "failed", "reason_code": policy.reason_code,
                                                 "phase": "policy"},
                                         detail={"reason": "policy_denied"})
        job["policy"] = policy.as_dict()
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
        blocked = result.get("status") in {"blocked", "precondition_failed", "failed"}
        unknown = result.get("status") in {"unknown", "unknown_outcome"}
        cancelled = result.get("status") == "cancelled"
        state = ("failed" if blocked else "unknown" if unknown
                 else "cancelled" if cancelled else "completed")
        return self.store.transition(job_id, state, result=result, detail=detail)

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
