"""Instance-serialised job worker: the broker, not the client, owns execution.

One worker processes one job at a time. Jobs are claimed from the durable store (atomic
queued -> running), executed through the existing domain service entry point, and settled back
into the store, so a client can disconnect without stopping the work.
"""
from __future__ import annotations

import os
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .store import JobStore

JOB_STATES = ("completed", "failed", "cancelled", "unknown")
EFFECT_STATES = ("none", "partial", "applied", "unknown")
# Transport/authority failures end a read batch; a confirmed zero-effect value error does not.
READ_STOP_MARKERS = ("REQUEST_UNCERTAIN", "TRANSPORT", "SIGNATURE", "INSTANCE_CHANGED",
                     "AUTHORITY", "RECOVERY_REQUIRED", "NOT_RUN_AUTH", "GUARD_HELD",
                     "BOOTSTRAP", "FENCE_")


@dataclass(frozen=True)
class JobExecutionContext:
    """The broker-owned identity of one running job and its step (N05 step 2, 04.F).

    The worker passes this to the runners instead of copying client values: the job id, the step
    identity, the elected broker epoch and the broker-owned policy grant come from the store.
    """

    job_id: str
    kind: str
    step_id: str | None
    broker_epoch: int
    broker_instance_id: str
    policy_grant: Mapping[str, Any] | None
    mutation: bool = False

    def as_binding(self) -> dict[str, Any]:
        return {"job_id": self.job_id, "step_id": self.step_id,
                "broker_epoch": self.broker_epoch,
                "broker_instance_id": self.broker_instance_id,
                "policy_grant": dict(self.policy_grant) if self.policy_grant else None}

    def as_dict(self) -> dict[str, Any]:
        return {"job_id": self.job_id, "kind": self.kind, "step_id": self.step_id,
                "broker_epoch": self.broker_epoch,
                "broker_instance_id": self.broker_instance_id,
                "mutation": self.mutation}


def classify_job_result(result: Any, *, exception: BaseException | None = None,
                        submitted: bool = True) -> dict[str, Any]:
    """Map one runner outcome to exactly one job state plus the observed effect (06.2).

    There is no default-to-completed path: an unknown status, a non-object result, a missing
    required field or an exception after submission becomes unknown, because the broker cannot
    prove what already reached native. Only a completed result whose postconditions passed is
    completed, and a cancelled run reports its bounded prior effects instead of hiding them.
    """
    outcome: dict[str, Any] = {"state": "unknown", "effect_state": "unknown",
                               "reason_code": None, "classification": None}
    if exception is not None:
        outcome.update(classification="exception_after_submission" if submitted
                       else "failed_before_submission",
                       state="unknown" if submitted else "failed",
                       effect_state="unknown" if submitted else "none",
                       reason_code=type(exception).__name__)
        return outcome
    if not isinstance(result, Mapping):
        outcome.update(classification="result_not_an_object",
                       reason_code="WORKER_RESULT_INVALID")
        return outcome
    status = result.get("status")
    effect = result.get("effect_state")
    if effect is not None and effect not in EFFECT_STATES:
        outcome.update(classification="invalid_effect_state",
                       reason_code="WORKER_EFFECT_STATE_INVALID")
        return outcome
    if status in {"cancelled", "cancel_requested"}:
        partial = bool(result.get("partial") or result.get("completed_steps")
                       or effect in {"partial", "applied"})
        return {**outcome, "state": "cancelled", "classification": "cancelled",
                "effect_state": "partial" if partial else (effect or "none"),
                "reason_code": result.get("reason_code") or "CANCELLED"}
    if status in {"blocked", "precondition_failed"}:
        return {**outcome, "state": "failed", "classification": "blocked",
                "effect_state": effect or "none",
                "reason_code": result.get("reason_code") or str(status).upper()}
    if status in {"error", "failed"}:
        return {**outcome, "state": "failed", "classification": "failed",
                "effect_state": effect or "none", "reason_code": result.get("reason_code")}
    if status == "partial" or (status in {"ok", "completed"} and result.get("partial") is True):
        return {**outcome, "state": "unknown", "classification": "partial",
                "effect_state": "partial",
                "reason_code": result.get("reason_code") or "PARTIAL_OBSERVATION"}
    if status in {"unknown", "unknown_outcome"}:
        return {**outcome, "state": "unknown", "classification": "unknown",
                "effect_state": effect or "unknown",
                "reason_code": result.get("reason_code") or "UNKNOWN_OUTCOME"}
    if status in {"ok", "completed"}:
        postcondition = result.get("postcondition_state", "passed")
        if postcondition not in {None, "passed", "not_applicable"}:
            return {**outcome, "state": "unknown", "classification": "postcondition_unmet",
                    "effect_state": effect or "unknown",
                    "reason_code": result.get("reason_code") or "POSTCONDITION_UNMET"}
        return {**outcome, "state": "completed", "classification": "completed",
                "effect_state": effect or "none", "reason_code": result.get("reason_code")}
    return {**outcome, "classification": "unrecognized_status",
            "reason_code": "WORKER_STATUS_UNRECOGNIZED:" + str(status)}


def read_failure_reason(error: BaseException) -> tuple[str, bool]:
    """(reason_code, must_stop) for one read failure (06.3, CD-043)."""
    message = str(error)
    code = message[:80] if message else type(error).__name__
    upper = message.upper()
    must_stop = any(marker in upper for marker in READ_STOP_MARKERS)
    return code, must_stop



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


def mutation_allowed(job: dict) -> bool:
    """Authority comes from the broker-owned grant, never from a client flag (06.1, CD-044)."""
    grant = job.get("policy") or {}
    return bool(grant.get("mutation")) and bool(grant.get("fixture_ref"))


def job_binding(job: dict) -> dict:
    """The broker job context handed to the runtime (04.F)."""
    context = job.get("context")
    if isinstance(context, JobExecutionContext):
        return context.as_binding()
    return {"job_id": job.get("job_id"), "policy_grant": job.get("policy")}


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
    runtime = create_v3_runtime(deployment, allow_local_edits=mutation_allowed(job),
                                allow_local_restore=False)
    try:
        # The broker binds the job and its broker-owned grant: a candidate install needs it to
        # issue one v4 command, while a legacy install ignores it (04.F).
        with runtime.bridge.job(job_binding(job)):
            return run_domain(runtime, request["domain"], request["profile_id"],
                              request.get("payload") or {}, request.get("pid"),
                              cancel=job.get("cancel") or (lambda: False))
    finally:
        close = getattr(runtime, "close", None)
        if callable(close):
            close()


def _open_runtime(request: dict, job: dict | None = None):
    from ..bootstrap import create_v3_runtime

    return create_v3_runtime(Path(request["deployment"]),
                             allow_local_edits=mutation_allowed(job or {}),
                             allow_local_restore=False)


def _close_runtime(runtime) -> None:
    close = getattr(runtime, "close", None)
    if callable(close):
        close()


def plan_runner(job: dict) -> dict:
    """Run the workflow plan inside the broker: seal+apply, or apply one sealed plan (N08).

    Sealing, approval and step execution happen in the same instance/session, so later steps are
    derived from observed successful effects instead of being re-planned by a client. A request
    that carries a plan_id applies that already sealed plan through exactly the same context, so a
    public tool call cannot become a second, direct native caller.
    """
    from ..workflows.runner import WorkflowRunner

    request = job["request"]
    runtime = _open_runtime(request, job)
    try:
        bridge = runtime.bridge
        with bridge.job(job_binding(job)):
            session = bridge.session(request.get("pid"))
            runner = WorkflowRunner(session, Path(bridge.root) / "plans", bridge.secret)
            if request.get("plan_id"):
                applied = runner.apply_plan(
                    str(request["plan_id"]),
                    approval_sha256=str(request.get("approval_sha256") or ""),
                    cancel=job.get("cancel"))
                return {**_plan_outcome(applied, job["job_id"]),
                        "plan_id": str(request["plan_id"])}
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
            return _plan_outcome(applied, job["job_id"], plan_id=sealed["plan_id"])
    finally:
        _close_runtime(runtime)


def _plan_outcome(record: dict, job_id: str, *, plan_id: str | None = None) -> dict:
    """Map one applied plan record to the runner status vocabulary (06.2, CD-042)."""
    plan_status = record.get("status")
    completed_steps = [row["id"] for row in record.get("completed_steps") or []]
    return {"status": ("ok" if plan_status == "completed"
                       else "unknown" if plan_status == "unknown_outcome"
                       else "cancelled" if plan_status == "cancelled" else "failed"),
            "job_id": job_id, "plan_id": plan_id or record.get("plan_id"),
            "plan_status": plan_status, "reason_code": record.get("reason_code"),
            "effect_state": record.get("effect_state"), "completed_steps": completed_steps,
            # A cancelled plan keeps the effects of the steps that already landed (CD-042).
            "partial": plan_status == "cancelled" and bool(completed_steps),
            "checkpoint_recorded": bool(record.get("checkpoint")),
            "save_result": record.get("save_result")}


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
    runtime = _open_runtime(request, job)
    try:
        session = runtime.bridge.session(request.get("pid"))
        values: dict[str, object] = {}
        errors: dict[str, dict[str, str]] = {}
        attempted: list[str] = []
        stopped: dict[str, bool] = {"transport": False}

        def execute(step, context):
            workflow = str(step["id"])
            attempted.append(workflow)
            try:
                values[workflow] = read_one(session, workflow)
            except Exception as error:  # noqa: BLE001 - classified below, never swallowed
                reason, must_stop = read_failure_reason(error)
                # A cause is a reason code plus its class, never the class name alone (06.2).
                errors[workflow] = {"reason_code": reason, "error_type": type(error).__name__,
                                    "must_stop": must_stop}
                if must_stop:
                    # transport uncertain / authority mismatch / recovery required: end the batch
                    stopped["transport"] = True
                    raise
                return {"status": "ok", "detail": {"workflow": workflow, "error": reason,
                                                   "error_type": type(error).__name__}}
            return {"status": "ok", "effect_state": "observed", "detail": {"workflow": workflow}}

        plan = BatchPlan(name=f"read:{job['job_id']}",
                         steps=[{"id": workflow} for workflow in workflows],
                         max_steps=MAX_READ_CALLS,
                         compute_budget_seconds=float(request.get("compute_budget_seconds")
                                                      or 120.0))
        report = BatchRunner(execute, clock=job.get("clock") or time.monotonic,
                             cancel=job.get("cancel") or (lambda: False)).run(plan)
        not_attempted = [workflow for workflow in workflows if workflow not in attempted]
        counts = {"requested": len(workflows), "completed": len(values),
                  "failed": len(errors), "not_attempted": len(not_attempted)}
        if report["status"] == "cancelled":
            return {"status": "cancelled", "reason_code": "CANCEL_AT_BOUNDARY",
                    "job_id": job["job_id"], "steps": report["steps"],
                    "values": values, "field_errors": errors, "calls": len(report["steps"]),
                    "counts": counts, "not_attempted_after_transport_failure": not_attempted,
                    "partial": bool(values)}
        if stopped["transport"]:
            # A transport-uncertain or authority failure ends the batch: the remaining reads are
            # reported as not attempted instead of being fired at a quarantined instance.
            return {"status": "unknown", "reason_code": "READ_STOPPED_AFTER_TRANSPORT_FAILURE",
                    "job_id": job["job_id"], "calls": len(attempted), "steps": report["steps"],
                    "values": dict(values), "field_errors": dict(errors), "counts": counts,
                    "not_attempted_after_transport_failure": not_attempted,
                    "partial": bool(values)}
        # A batch where nothing could be read is a failed job, not a quiet success; a partly read
        # batch is reported as partial with the per-workflow errors kept.
        if values:
            reason = None
        else:
            reason = "READ_BUDGET_EXCEEDED" if report["budget_exceeded"] else "READ_BATCH_FAILED"
        partial = bool(values) and (bool(errors) or bool(not_attempted))
        return {"status": "partial" if partial else ("ok" if values else "failed"),
                "reason_code": reason, "partial": partial,
                "job_id": job["job_id"], "calls": len(report["steps"]),
                "budget_exceeded": report["budget_exceeded"],
                "duration_ms": report["duration_ms"], "steps": report["steps"],
                "field_errors": dict(errors), "values": dict(values), "counts": counts,
                "not_attempted_after_transport_failure": not_attempted}
    finally:
        _close_runtime(runtime)


class JobWorker:
    def __init__(self, store: JobStore, runner: Callable[[dict], dict] | None = None,
                 broker_instance_id: str | None = None):
        self.store = store
        self.runner = runner if runner is not None else default_runner
        self.broker_instance_id = broker_instance_id or str(uuid.uuid4())

    def _resolve_policy(self, job_id: str, kind: str, request: dict):
        """Broker-owned grant for this job; a refusal is a recorded failure, never a question."""
        from ..workorder.policy import (
            PolicyDenied,
            load_fixture_manifest,
            load_installation_policy,
            resolve_execution_policy,
        )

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
            return self.store.transition(
                job_id, "failed",
                result={"status": "failed", "reason_code": policy.reason_code,
                        "phase": "policy"},
                detail={"reason": "policy_denied"})
        job["policy"] = policy.as_dict()
        if claimed["cancel_requested"]:
            return self.store.transition(job_id, "cancelled",
                                         detail={"reason": "cancel_before_start"})
        job["context"] = JobExecutionContext(
            job_id=job_id, kind=str(claimed["kind"]),
            step_id=claimed["request"].get("step_id"),
            broker_epoch=self.store.leader_epoch(),
            broker_instance_id=self.broker_instance_id, policy_grant=job["policy"],
            mutation=bool(policy.mutation))
        try:
            result = self.runner(job)
        except Exception as error:  # noqa: BLE001 - the store records the classified outcome
            outcome = classify_job_result(None, exception=error)
            return self.store.transition(
                job_id, outcome["state"],
                result={"error": type(error).__name__,
                        "classification": outcome["classification"],
                        "reason_code": outcome["reason_code"],
                        "effect_state": outcome["effect_state"]},
                detail={"phase": "runner", "classification": outcome["classification"]})
        outcome = classify_job_result(result)
        after = self.store.status(job_id)
        detail = {"cancel_requested_during_run": bool(after["cancel_requested"]),
                  "classification": outcome["classification"],
                  "effect_state": outcome["effect_state"],
                  "reason_code": outcome["reason_code"]}
        return self.store.transition(job_id, outcome["state"], result=result, detail=detail)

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
