"""Instance-serialised job worker: the broker, not the client, owns execution.

One worker processes one job at a time. Jobs are claimed from the durable store (atomic
queued -> running), executed through the existing domain service entry point, and settled back
into the store, so a client can disconnect without stopping the work.
"""

from __future__ import annotations

import os
import re
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .store import JobStore

JOB_STATES = ("completed", "failed", "cancelled", "unknown")
EFFECT_STATES = ("none", "partial", "applied", "unknown")
#: A refusal is only reported as a code when it is one: uppercase, underscore-separated, bounded.
#: Prose stays the exception class name, so a reader never has to guess which vocabulary it holds.
REASON_CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9_]{2,63}")


def exception_reason_code(exception: BaseException) -> str:
    """The most precise reason a failed job can honestly report (CD-041).

    Structured refusals in this codebase carry their own code (BootstrapMismatch, UIWorkerError,
    PolicyDenied, the contract and geometry models), and a bare single-token message is that same
    code written by the raiser. Reporting the class name for those threw away the only thing that
    said *why* a native attempt stopped - every distinct delivery failure collapsed into one word -
    so the code is used when it exists and the class name remains the fallback.
    """
    code = getattr(exception, "reason_code", None)
    if isinstance(code, str) and REASON_CODE_PATTERN.fullmatch(code.strip()):
        return code.strip()
    message = str(exception).strip()
    if REASON_CODE_PATTERN.fullmatch(message):
        return message
    return type(exception).__name__


#: Phases a reviewed mutation runner reports once its targets were read back and verified.
VERIFIED_PHASES = ("verified_targets", "completed", "step_confirmed")
# Transport/authority failures end a read batch; a confirmed zero-effect value error does not.
READ_STOP_MARKERS = (
    "REQUEST_UNCERTAIN",
    "TRANSPORT",
    "SIGNATURE",
    "INSTANCE_CHANGED",
    "AUTHORITY",
    "RECOVERY_REQUIRED",
    "NOT_RUN_AUTH",
    "GUARD_HELD",
    "BOOTSTRAP",
    "FENCE_",
)


def mutation_evidence_gaps(result: Mapping[str, Any]) -> list[str]:
    """Which pieces of mutation evidence a completion claim is missing (M03 D-M03.5, RW-025).

    A mutation is proven by its native entry, its postcondition and its effect. The reviewed
    runners report those in one of their own shapes - the flat result axes, the sealed-plan record
    or the recipe/domain record - so each piece is satisfied by any of its reviewed carriers. A
    status word alone satisfies none of them, which is the point: "completed" without evidence is
    not a completion.
    """
    status = str(result.get("plan_status") or "")
    phase = str(result.get("phase") or "")
    steps = [
        row
        for row in (result.get("results") or result.get("steps") or [])
        if isinstance(row, Mapping)
    ]
    # A verified rollback is its own completion carrier: the plan record only reaches
    # status=rolled_back with restore_phase=verified after the restore returned valid AND the
    # restored document matched the pre-edit snapshot under the observed fabric index map. Without
    # this, a correct rollback settled unknown for a missing flat evidence axis (measured
    # 2026-09-24: restore_phase=verified, comparison matches, job state unknown).
    rolled_back_verified = (
        status == "rolled_back" and str(result.get("restore_phase") or "") == "verified"
    )
    entered = (
        result.get("native_started") is True
        or bool(result.get("completed_steps"))
        or bool(steps)
        or int(result.get("mutations") or 0) > 0
        or status == "completed"
        or rolled_back_verified
    )
    postcondition = (
        result.get("postcondition_state") in {"passed", "not_applicable"}
        or status == "completed"
        or phase in VERIFIED_PHASES
        or any(str(row.get("status")) in {"ok", "verified"} for row in steps)
        or rolled_back_verified
    )
    effect = (
        result.get("effect_state") in {"applied", "none"}
        or status == "completed"
        or rolled_back_verified
    )
    gaps: list[str] = []
    if not entered:
        gaps.append("native_entry")
    if not postcondition:
        gaps.append("postcondition")
    if not effect:
        gaps.append("effect_state")
    return gaps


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
        return {
            "job_id": self.job_id,
            "step_id": self.step_id,
            "broker_epoch": self.broker_epoch,
            "broker_instance_id": self.broker_instance_id,
            "policy_grant": dict(self.policy_grant) if self.policy_grant else None,
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "step_id": self.step_id,
            "broker_epoch": self.broker_epoch,
            "broker_instance_id": self.broker_instance_id,
            "mutation": self.mutation,
        }


def classify_job_result(
    result: Any,
    *,
    exception: BaseException | None = None,
    submitted: bool = True,
    mutation: bool = False,
) -> dict[str, Any]:
    """Map one runner outcome to exactly one job state plus the observed effect (06.2).

    There is no default-to-completed path: an unknown status, a non-object result, a missing
    required field or an exception after submission becomes unknown, because the broker cannot
    prove what already reached native. Only a completed result whose postconditions passed is
    completed, and a cancelled run reports its bounded prior effects instead of hiding them.
    A mutation is judged by its own evidence contract (M03 D-M03.5, RW-025): a status alone never
    proves that a change was applied, so a mutation that does not report the native entry, the
    postcondition and the effect stays unknown with the missing fields named.
    """
    outcome: dict[str, Any] = {
        "state": "unknown",
        "effect_state": "unknown",
        "reason_code": None,
        "classification": None,
    }
    if exception is not None:
        outcome.update(
            classification="exception_after_submission"
            if submitted
            else "failed_before_submission",
            state="unknown" if submitted else "failed",
            effect_state="unknown" if submitted else "none",
            reason_code=exception_reason_code(exception),
            error_type=type(exception).__name__,
        )
        return outcome
    if not isinstance(result, Mapping):
        outcome.update(classification="result_not_an_object", reason_code="WORKER_RESULT_INVALID")
        return outcome
    status = result.get("status")
    effect = result.get("effect_state")
    if effect is not None and effect not in EFFECT_STATES:
        outcome.update(
            classification="invalid_effect_state", reason_code="WORKER_EFFECT_STATE_INVALID"
        )
        return outcome
    if status in {"interrupted", "quality_failed", "unverified"}:
        # A stopped garment retains its confirmed prefix. An unavailable final
        # verification cannot erase known effects or establish completion.
        return {
            **outcome,
            "state": "unknown"
            if status == "unverified" or effect in {None, "unknown"}
            else "failed",
            "classification": status,
            "effect_state": effect or "unknown",
            "reason_code": result.get("reason_code") or str(status).upper(),
        }
    if (
        status == "cancel_requested"
        and not result.get("completed_steps")
        and effect in {None, "unknown"}
    ):
        # The request was recorded; nothing here proves the run stopped. Calling that "cancelled"
        # would report a completed cancellation nobody observed (M03 D-M03.6, RW-026).
        return {
            **outcome,
            "state": "unknown",
            "classification": "cancel_requested_not_terminal",
            "effect_state": "unknown",
            "reason_code": result.get("reason_code") or "CANCEL_REQUESTED_NOT_TERMINAL",
        }
    if status in {"cancelled", "cancel_requested"}:
        partial = bool(
            result.get("partial")
            or result.get("completed_steps")
            or effect in {"partial", "applied"}
        )
        return {
            **outcome,
            "state": "cancelled",
            "classification": "cancelled",
            "effect_state": "partial" if partial else (effect or "none"),
            "reason_code": result.get("reason_code") or "CANCELLED",
        }
    if status in {"blocked", "precondition_failed"}:
        return {
            **outcome,
            "state": "failed",
            "classification": "blocked",
            "effect_state": effect or "none",
            "reason_code": result.get("reason_code") or str(status).upper(),
        }
    if status == "budget_exhausted":
        return {
            **outcome,
            "state": "unknown" if effect in {None, "unknown"} else "failed",
            "classification": "budget_exhausted",
            "effect_state": effect or "unknown",
            "reason_code": result.get("reason_code") or "SIMULATION_BUDGET_EXHAUSTED",
        }
    if status in {"error", "failed"}:
        return {
            **outcome,
            "state": "failed",
            "classification": "failed",
            "effect_state": effect or "none",
            "reason_code": result.get("reason_code"),
        }
    if status == "partial" or (status in {"ok", "completed"} and result.get("partial") is True):
        return {
            **outcome,
            "state": "unknown",
            "classification": "partial",
            "effect_state": "partial",
            "reason_code": result.get("reason_code") or "PARTIAL_OBSERVATION",
        }
    if status in {"unknown", "unknown_outcome"}:
        return {
            **outcome,
            "state": "unknown",
            "classification": "unknown",
            "effect_state": effect or "unknown",
            "reason_code": result.get("reason_code") or "UNKNOWN_OUTCOME",
        }
    if status == "generated_candidate_sealed":
        if (
            result.get("success_scope") != "generated_candidate_only"
            or result.get("candidate_state") != "sealed"
            or result.get("delivery_state") != "pending"
            or result.get("production_ready") is not False
            or result.get("editable_project_verified") is not False
            or result.get("quality_state") != "pass"
            or result.get("postcondition_state") != "passed"
            or mutation_evidence_gaps(result)
        ):
            return {
                **outcome,
                "classification": "generated_candidate_evidence_incomplete",
                "reason_code": "GENERATED_CANDIDATE_EVIDENCE_INCOMPLETE",
            }
        return {
            **outcome,
            "state": "completed",
            "effect_state": effect,
            "classification": "generated_candidate_sealed",
        }
    if status in {"ok", "completed"}:
        if mutation:
            gaps = mutation_evidence_gaps(result)
            if gaps:
                return {
                    **outcome,
                    "state": "unknown",
                    "classification": "mutation_evidence_incomplete",
                    "effect_state": effect if effect in EFFECT_STATES else "unknown",
                    "reason_code": "MUTATION_EVIDENCE_INCOMPLETE",
                    "missing_fields": gaps,
                }
        postcondition = result.get("postcondition_state", "passed")
        if postcondition not in {None, "passed", "not_applicable"}:
            return {
                **outcome,
                "state": "unknown",
                "classification": "postcondition_unmet",
                "effect_state": effect or "unknown",
                "reason_code": result.get("reason_code") or "POSTCONDITION_UNMET",
            }
        return {
            **outcome,
            "state": "completed",
            "classification": "completed",
            "effect_state": effect or "none",
            "reason_code": result.get("reason_code"),
        }
    return {
        **outcome,
        "classification": "unrecognized_status",
        "reason_code": "WORKER_STATUS_UNRECOGNIZED:" + str(status),
    }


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
FIXTURE_KIND = "qualification.fixture"


def verified_creation_evidence(
    *, fixture: Mapping[str, Any], policy: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """What a produced fixture must prove before the broker registers it as owned (M07).

    The registration decision belongs to the verified creation stage, not to the job own readback
    verdict: the artifact has to exist inside the output roots this job grant allowed, its bytes on
    disk have to hash to the hash the creation step recorded (the broker computes that hash here),
    and the reopen of exactly those bytes has to be confirmed with the same hash. A create that did
    not reach that point registers nothing, and the later mutation jobs are then refused by policy.
    """
    staging = fixture.get("staging_root")
    artifact = fixture.get("artifact")
    reopen = fixture.get("reopen")
    granted = tuple(str(item) for item in ((policy or {}).get("allowed_output_roots") or ()))
    if not isinstance(staging, str) or not staging:
        return {"verified": False, "reason_code": "FIXTURE_STAGING_UNOBSERVED"}
    target = artifact.get("path") if isinstance(artifact, Mapping) else None
    if not isinstance(target, str) or not target:
        # The same path is recorded as the creation target before the artifact hashes are known.
        target = fixture.get("target")
    if not isinstance(target, str) or not target:
        return {"verified": False, "reason_code": "FIXTURE_ARTIFACT_UNOBSERVED"}
    resolved = Path(target).resolve()
    if not granted or not any(
        resolved == Path(item).resolve() or resolved.is_relative_to(Path(item).resolve())
        for item in granted
    ):
        # The artifact a job reports must be inside the output roots its own grant allowed.
        return {"verified": False, "reason_code": "FIXTURE_ARTIFACT_OUTSIDE_GRANT"}
    if not resolved.is_file() or resolved.stat().st_size == 0:
        return {"verified": False, "reason_code": "FIXTURE_ARTIFACT_MISSING"}
    sha256 = sha256_file(resolved)
    if str((artifact or {}).get("sha256") or "") != sha256:
        return {
            "verified": False,
            "reason_code": "FIXTURE_ARTIFACT_CHANGED_SINCE_CREATE",
            "measured_sha256": sha256,
        }
    if not isinstance(reopen, Mapping) or reopen.get("valid") is not True:
        return {
            "verified": False,
            "reason_code": "FIXTURE_CREATION_NOT_VERIFIED_BY_REOPEN",
            "measured_sha256": sha256,
        }
    if str(reopen.get("sha256") or "") != sha256:
        return {
            "verified": False,
            "reason_code": "FIXTURE_REOPEN_HASH_MISMATCH",
            "reopened_sha256": reopen.get("sha256"),
            "measured_sha256": sha256,
        }
    readback = fixture.get("readback") if isinstance(fixture.get("readback"), Mapping) else {}
    transition = (
        reopen.get("document_transition")
        if isinstance(reopen.get("document_transition"), Mapping)
        else {}
    )
    return {
        "verified": True,
        "reason_code": None,
        "artifact_path": str(resolved),
        "sha256": sha256,
        "staging_root": str(Path(staging).resolve()),
        "size": resolved.stat().st_size,
        "document_session": {
            "document_id": readback.get("document_id"),
            "document_generation": transition.get("generation"),
            "pattern_count": readback.get("pattern_count"),
            "fabric_count": readback.get("fabric_count"),
            "topology_epoch": readback.get("topology_epoch"),
        },
        "reopen_grant_id": reopen.get("grant_id"),
    }


def record_created_fixture(
    *,
    kind: str,
    request: dict,
    result: Any,
    root: Path,
    policy: Mapping[str, Any] | None = None,
    job_id: str | None = None,
) -> dict[str, Any] | None:
    """Register the artifact a fixture job produced, from bytes the broker hashed itself.

    The job's own report is not the record: the manifest the policy resolver re-reads is built here
    from the file on disk, inside the staging root this job's grant named, and only when the grant
    really allowed that root and the creation stage was verified (verified_creation_evidence). The
    job's own readback checks are recorded in the manifest instead of deciding the registration: an
    artifact that exists inside the grant and reopens is owned, and a declared-shape check that
    failed stays visible in the record instead of silently leaving the artifact unregistered.
    """
    if kind != FIXTURE_KIND or not isinstance(result, Mapping):
        return None
    if "phase_completed" in result and (
        result.get("phase_completed") != "VERIFIED" or result.get("fixture_complete") is not True
    ):
        return {"status": "not_registered", "reason_code": "FIXTURE_STAGE_NOT_VERIFIED"}
    fixture = result.get("fixture")
    if not isinstance(fixture, Mapping) or fixture.get("action") != "create":
        return None
    evidence = verified_creation_evidence(fixture=fixture, policy=policy)
    if evidence.get("verified") is not True:
        return {
            "status": "not_registered",
            "reason_code": evidence.get("reason_code"),
            "evidence": evidence,
        }
    from ..policy.fixture_refs import manifest_digest, validate_fixture_ref
    from ..workorder.policy import PACKAGE_ID, load_fixture_manifest, record_owned_fixture

    try:
        ref = validate_fixture_ref(fixture.get("fixture_ref"))
    except ValueError as error:
        return {"status": "not_registered", "reason_code": "FIXTURE_REF_INVALID:" + str(error)}
    existing = load_fixture_manifest(Path(root), ref)
    if existing is not None:
        # Never re-record a fixture over an existing manifest: the recorded hash is what a grant
        # binds, so a second registration under one ref would silently stale every grant of it.
        return {
            "status": "not_registered",
            "reason_code": "FIXTURE_REF_ALREADY_RECORDED",
            "manifest_sha256": manifest_digest(existing),
        }
    resolved_target = Path(str(evidence["artifact_path"]))
    sha256 = str(evidence["sha256"])
    manifest = {
        "work_order_id": PACKAGE_ID,
        "owner": "cdwo",
        "canonical_path": str(resolved_target),
        "sha256": sha256,
        "staging_root": str(evidence["staging_root"]),
        "generation": 1,
        "files": {resolved_target.name: sha256},
        "declared": {
            "patterns": fixture.get("patterns") or [],
            "fabrics": fixture.get("fabrics") or [],
            "unused_fabric": fixture.get("unused_fabric"),
            "source": fixture.get("declared") or {},
        },
        "native": {
            "created_by_job": job_id,
            "registration_basis": "verified_creation_stage",
            "document_session": evidence["document_session"],
            "reopen_grant_id": evidence["reopen_grant_id"],
            "reopen_verified": True,
            "checks": fixture.get("checks"),
            "failed_checks": (
                fixture.get("failed_checks")
                if isinstance(fixture.get("failed_checks"), list)
                else sorted(
                    name
                    for name, value in (fixture.get("checks") or {}).items()
                    if value is not True
                )
            ),
        },
    }
    try:
        recorded = record_owned_fixture(Path(root), ref, manifest)
    except ValueError as error:
        return {"status": "not_registered", "reason_code": "FIXTURE_RECORD_REFUSED:" + str(error)}
    return {
        "status": "registered",
        "fixture_ref": ref,
        "canonical_path": str(resolved_target),
        "sha256": sha256,
        "manifest_sha256": manifest_digest(recorded),
        "staging_root": manifest["staging_root"],
    }


def sha256_file(path: Path) -> str:
    import hashlib

    digest_ = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while block := stream.read(1 << 20):
            digest_.update(block)
    return digest_.hexdigest()


def selftest_runner(job: dict) -> dict:
    """Non-MD job that qualifies broker lifetime, cancel and fence behaviour (LR01/LR09/LR19)."""
    request = job.get("request") or {}
    seconds = float(request.get("sleep_seconds") or 0.0)
    if seconds > 0:
        time.sleep(min(seconds, 300.0))
    return {
        "status": "ok",
        "job_id": job.get("job_id"),
        "slept_seconds": seconds,
        "broker_pid": os.getpid(),
    }


def mutation_allowed(job: dict) -> bool:
    """Authority comes from the broker-owned grant, never from a client flag (06.1, CD-044)."""
    grant = job.get("policy") or {}
    if grant.get("policy_type") == "native_garment_v1":
        return grant.get("mutation") is True and grant.get("job_id") == job.get("job_id")
    if grant.get("policy_type") == "ordinary_authoring_v1":
        return (
            grant.get("mutation") is True
            and bool(grant.get("intent_id"))
            and bool(grant.get("signature"))
        )
    if grant.get("policy_type") == "authoring_v1":
        return bool(grant.get("mutation")) and bool(grant.get("grant_id"))
    return bool(grant.get("mutation")) and bool(grant.get("fixture_ref"))


def job_binding(job: dict) -> dict:
    """The broker job context handed to the runtime (04.F)."""
    context = job.get("context")
    if isinstance(context, JobExecutionContext):
        return context.as_binding()
    return {"job_id": job.get("job_id"), "policy_grant": job.get("policy")}


def default_runner(job: dict) -> dict:
    """Production wiring: build the deployment runtime, then call the domain service."""
    if str(job.get("kind", "")).startswith("authoring."):
        from .authoring import run_authoring_job

        return run_authoring_job(job)
    if job.get("kind") == "domain.garment":
        from .garment import run_native_garment_job

        return run_native_garment_job(job)
    if job.get("kind") == "domain.garment.generated_finalize":
        from .generated_finalizer import run_generated_finalizer_job

        return run_generated_finalizer_job(job)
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
    runtime = create_v3_runtime(
        deployment, allow_local_edits=mutation_allowed(job), allow_local_restore=False
    )
    try:
        # The worker supplies this store separately from the serialized request.
        # No caller can select another job or install a progress callback.
        store = job.get("_store")
        if store is not None:
            if not isinstance(store, JobStore):
                raise ValueError("JOB_PROGRESS_STORE_INVALID")
            progress_job_id = JobStore._validate(job["job_id"])

            def record_job_progress(phase, payload):
                return store.record_progress(progress_job_id, phase, payload)

            runtime.bridge.record_job_progress = record_job_progress
        # The broker binds the job and its broker-owned grant: a candidate install needs it to
        # issue one v4 command, while a legacy install ignores it (04.F).
        with runtime.bridge.job(job_binding(job)):
            if request.get('domain') == 'qualification' and (request.get('payload') or {}).get(
                'action'
            ) in {'run_stage', 'resume_stages'}:
                from ..workflows.fixture_stages import preflight_stage_payload

                preflight_stage_payload(
                    runtime.bridge, request['payload'], request.get('pid'), request['profile_id']
                )
            from .fixture_document import FixtureDocumentRefused, require_project_document

            try:
                require_project_document(job, runtime.bridge, pid=request.get('pid'))
            except FixtureDocumentRefused as error:
                return {
                    'status': 'precondition_failed',
                    'reason_code': str(error),
                    'effect_state': 'none',
                    'requested_operation_state': 'not_submitted',
                }
            from ..workflows.final_scenarios import FINAL_SCENARIOS

            if request["domain"] == "recipe" and request["profile_id"] in FINAL_SCENARIOS:
                return run_domain(
                    runtime,
                    request["domain"],
                    request["profile_id"],
                    request.get("payload") or {},
                    request.get("pid"),
                    cancel=job.get("cancel") or (lambda: False),
                    restore_checkpoint=lambda session, checkpoint, expected: (
                        restore_final_checkpoint(job, session, checkpoint, expected)
                    ),
                )
            return run_domain(
                runtime,
                request["domain"],
                request["profile_id"],
                request.get("payload") or {},
                request.get("pid"),
                cancel=job.get("cancel") or (lambda: False),
            )
    finally:
        close = getattr(runtime, "close", None)
        if callable(close):
            close()


def _open_runtime(request: dict, job: dict | None = None, *, restore_grant: dict | None = None):
    from ..bootstrap import create_v3_runtime

    return create_v3_runtime(
        Path(request["deployment"]),
        allow_local_edits=mutation_allowed(job or {}),
        allow_local_restore=False,
        restore_grant=restore_grant,
    )


def restore_final_checkpoint(job, session, checkpoint, expected):
    """Issue only the existing broker own-checkpoint grant; preserve ownership checks."""
    from ..scene.restoration import compare_restored_snapshot
    from ..scene.snapshots import snapshot_hash

    if not mutation_allowed(job) or session.bridge.job_context is None:
        raise ValueError("FINAL_RESTORE_OWNED_JOB_REQUIRED")
    current = session.inspect().value
    if snapshot_hash(current) != snapshot_hash(expected):
        raise ValueError("FINAL_SCENE_CHANGED_BEFORE_RESTORE")
    record = {
        "snapshot": current,
        "checkpoint": checkpoint,
        "approval_scope": {
            "instance": session.instance.to_dict(),
            "document_id": session.document_id,
        },
    }
    previous = session.bridge.restore_grant
    try:
        session.bridge.restore_grant = issue_job_restore_grant(
            record, binding=job_binding(job), bridge=session.bridge
        )
        session.authorize_restore(record)
        restored = session.restore(checkpoint)
        if restored.get("valid") is not True:
            return restored
        after = session.inspect().value
        catalog = restored.get("fabric_catalog")
        if catalog is not None:
            comparison = compare_restored_snapshot(
                checkpoint["snapshot"], after, {int(k): v for k, v in catalog["index_map"].items()}
            )
            restored["comparison"] = comparison
            restored["valid"] = comparison["matches"]
        else:
            restored["valid"] = snapshot_hash(checkpoint["snapshot"]) == snapshot_hash(after)
        return restored
    finally:
        session.bridge.restore_grant = previous


def issue_job_restore_grant(record: dict, *, binding: Mapping[str, Any], bridge) -> dict:
    """Broker-issued grant for the exact checkpoint and generation this plan recorded (M03 D-M03.4).

    The grant is bound to the physical instance, the document generation the plan observed, the
    recorded checkpoint hash, the owned fixture and the policy's output scope. A client cannot
    mint it: the signature covers every one of those fields.
    """
    from ..shared.codec import digest
    from .restore_grant import DEFAULT_GRANT_TTL_SECONDS, issue_restore_grant

    policy = binding.get("policy_grant") or {}
    snapshot = record.get("snapshot") or {}
    observation = snapshot.get("document_observation") or {}
    instance = snapshot.get("instance") or {}
    return issue_restore_grant(
        secret=bridge.secret,
        instance_key=digest(instance) if instance else "",
        document_id=str(snapshot.get("document_id") or ""),
        document_generation=int(observation.get("document_generation") or 0),
        checkpoint=record.get("checkpoint") or {},
        fixture_ref=policy.get("fixture_ref"),
        allowed_output_roots=policy.get("allowed_output_roots") or [],
        broker_instance_id=str(binding.get("broker_instance_id") or ""),
        broker_epoch=int(binding.get("broker_epoch") or 0),
        ttl_seconds=DEFAULT_GRANT_TTL_SECONDS,
    )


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
    rollback_plan_id = request.get("rollback_plan_id")
    runtime = _open_runtime(request, job)
    try:
        bridge = runtime.bridge
        with bridge.job(job_binding(job)):
            session = bridge.session(request.get("pid"))
            from .fixture_document import FixtureDocumentRefused, require_project_document

            try:
                require_project_document(job, bridge, session=session)
            except FixtureDocumentRefused as error:
                return {
                    'status': 'precondition_failed',
                    'reason_code': str(error),
                    'effect_state': 'none',
                    'requested_operation_state': 'not_submitted',
                }
            from ..domain_services import plan_store_root

            runner = WorkflowRunner(
                session,
                plan_store_root(runtime, rollback_plan_id or request.get("plan_id")),
                bridge.secret,
            )
            if rollback_plan_id:
                # The broker issues the own-checkpoint grant; the runtime cannot restore without
                # it, and the plan record supplies the exact checkpoint it is bound to.
                record = runner.get(str(rollback_plan_id))
                bridge.restore_grant = issue_job_restore_grant(
                    record, binding=job_binding(job), bridge=bridge
                )
                rolled_back = runner.request_rollback(str(rollback_plan_id))
                return {
                    **_plan_outcome(rolled_back, job["job_id"], plan_id=str(rollback_plan_id)),
                    "plan_id": str(rollback_plan_id),
                    "restore_phase": rolled_back.get("restore_phase"),
                    "restore_grant_id": (bridge.restore_grant or {}).get("grant_id"),
                }
            if request.get("plan_id"):
                applied = runner.apply_plan(
                    str(request["plan_id"]),
                    approval_sha256=str(request.get("approval_sha256") or ""),
                    cancel=job.get("cancel"),
                )
                return {**_plan_outcome(applied, job["job_id"]), "plan_id": str(request["plan_id"])}
            edits = _resolve_edit_intents(list(request.get("edits") or []), session)
            sealed = runner.seal_plan(edits, output_path=request.get("output_path"))
            if sealed.get("status") != "ready":
                return {
                    "status": "blocked",
                    "reason_code": "PLAN_BLOCKED",
                    "job_id": job["job_id"],
                    "blockers": sorted(set(sealed.get("blockers") or [])),
                    "intent": sealed.get("intent"),
                }
            applied = runner.apply_plan(
                sealed["plan_id"],
                approval_sha256=sealed["approval_sha256"],
                cancel=job.get("cancel"),
            )
            return _plan_outcome(applied, job["job_id"], plan_id=sealed["plan_id"])
    finally:
        _close_runtime(runtime)


def _plan_outcome(record: dict, job_id: str, *, plan_id: str | None = None) -> dict:
    """Map one applied plan record to the runner status vocabulary (06.2, CD-042)."""
    from ..read_failure_diagnostics import record_failure_fields

    plan_status = record.get("status")
    completed_steps = [row["id"] for row in record.get("completed_steps") or []]
    return {
        "status": (
            "ok"
            if plan_status == "completed"
            # A verified restore of the plan's own checkpoint is a completed outcome,
            # not a failure: the record says rolled_back only after the postcondition.
            else "ok"
            if plan_status == "rolled_back"
            else "unknown"
            if plan_status == "unknown_outcome"
            else "cancelled"
            if plan_status == "cancelled"
            else "failed"
        ),
        "job_id": job_id,
        "plan_id": plan_id or record.get("plan_id"),
        "plan_status": plan_status,
        "reason_code": record.get("reason_code"),
        "effect_state": record.get("effect_state"),
        "completed_steps": completed_steps,
        # A cancelled plan keeps the effects of the steps that already landed (CD-042).
        "partial": plan_status == "cancelled" and bool(completed_steps),
        "checkpoint_recorded": bool(record.get("checkpoint")),
        "restore_phase": record.get("restore_phase"),
        "restore": _restore_evidence(record),
        "restore_comparison": _restore_comparison(record),
        "save_result": record.get("save_result"),
        **record_failure_fields(record),
    }


def _restore_evidence(record: Mapping[str, Any]) -> dict[str, Any] | None:
    """Compact native evidence of one rollback: what the restore returned and which entries it
    re-materialised. The receipts themselves stay in the plan record; a job row carries the axes a
    caller can check (result states, catalog index map, the catalog observed after the restore).
    """
    restored = record.get("restore")
    if not isinstance(restored, Mapping):
        return None
    result = restored.get("result") if isinstance(restored.get("result"), Mapping) else {}
    catalog = (
        restored.get("fabric_catalog")
        if isinstance(restored.get("fabric_catalog"), Mapping)
        else {}
    )
    observed = record.get("restore_observed_after")
    observed = observed if isinstance(observed, Mapping) else {}
    return {
        "valid": restored.get("valid"),
        "recovery_required": restored.get("recovery_required"),
        "catalog_error": restored.get("catalog_error"),
        "result": {
            key: result.get(key)
            for key in (
                "transport_state",
                "api_outcome",
                "postcondition_state",
                "effect_state",
                "native_started",
            )
        },
        "fabric_catalog": {
            "status": catalog.get("status"),
            "catalog_observed": catalog.get("catalog_observed"),
            "index_map": {
                str(key): value for key, value in (catalog.get("index_map") or {}).items()
            },
            "entries": len(catalog.get("index_map") or {}),
        },
        "observed_after": {
            "document_id": observed.get("document_id"),
            "fabrics": [
                {"index": row.get("index"), "name": row.get("name")}
                for row in (observed.get("fabrics") or [])
                if isinstance(row, Mapping)
            ],
            "patterns": [
                {
                    "index": row.get("index"),
                    "name": row.get("name"),
                    "fabric_index": row.get("fabric_index"),
                }
                for row in (observed.get("patterns") or [])
                if isinstance(row, Mapping)
            ],
        },
    }


def _restore_comparison(record: Mapping[str, Any]) -> dict[str, Any] | None:
    """The pre-edit/after-restore comparison, with the mismatch count instead of every row."""
    comparison = record.get("restore_comparison")
    if not isinstance(comparison, Mapping):
        return None
    return {
        "matches": comparison.get("matches"),
        "mismatch_count": len(comparison.get("mismatches") or []),
        "mismatches": list(comparison.get("mismatches") or [])[:8],
        "pattern_index_map": {
            str(key): value for key, value in (comparison.get("pattern_index_map") or {}).items()
        },
    }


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
            matches = [
                row
                for row in patterns
                if (index is None or row.get("index") == index)
                and (name is None or row.get("name") == name)
            ]
            if len(matches) != 1:
                raise ValueError("EDIT_TARGET_UNRESOLVED")
            entry["pattern_ref"] = matches[0]["ref"]
        if entry.get("kind") == "assign_fabric" and not entry.get("fabric_ref"):
            index, name = entry.get("fabric_index"), entry.get("fabric_name")
            matches = [
                row
                for row in fabrics
                if (index is None or row.get("index") == index)
                and (name is None or row.get("name") == name)
            ]
            if len(matches) != 1:
                raise ValueError("EDIT_FABRIC_UNRESOLVED")
            entry["fabric_ref"] = matches[0]["ref"]
        # Intent-only keys (index/name) are not executable fields: the sealed plan accepts exactly
        # {kind, pattern_ref, name} or {kind, pattern_ref, fabric_ref, scope}.
        resolved.append(
            {
                key: entry[key]
                for key in (
                    "kind",
                    "pattern_ref",
                    "name",
                    "fabric_ref",
                    "scope",
                    "width_mm",
                    "height_mm",
                )
                if key in entry
            }
        )
    return resolved


def read_runner(job: dict) -> dict:
    """Collect the reviewed field set as one explicitly budgeted batch of read steps.

    Each workflow is one step, so the budget (max steps and compute seconds) is stated up front and
    the per-step results survive. A workflow that cannot be read is recorded as a step detail and
    the batch continues - only a genuinely empty batch is reported as a failed job.
    """
    from .snapshots import DEFAULT_READ_PLAN, MAX_READ_CALLS

    request = job["request"]
    inspection = None
    if "payload" in request:
        payload = request["payload"]
        if (
            set(request) - {"deployment", "pid", "payload"}
            or type(request.get("deployment")) is not str
            or not request["deployment"].strip()
            or type(payload) is not dict
            or type(payload.get("inspection")) is not str
            or payload["inspection"]
            not in {"scene", "geometry", "simulation", "internal", "mesh_counts", "seal"}
        ):
            return {"status": "failed", "reason_code": "READ_INSPECTION_REQUEST_INVALID"}
        inspection = payload["inspection"]
        required = (
            {"inspection", "edits", "output_path"}
            if inspection == "seal"
            else {"inspection", "pattern_ref"}
            if inspection in {"geometry", "internal", "mesh_counts"}
            else {"inspection"}
        )
        if (
            set(payload) != required
            or (
                "pattern_ref" in required
                and (type(payload["pattern_ref"]) is not str or not payload["pattern_ref"].strip())
            )
            or (
                request.get("pid") is not None
                and (type(request["pid"]) is not int or request["pid"] <= 0)
            )
        ):
            return {"status": "failed", "reason_code": "READ_INSPECTION_PARAMETERS_INVALID"}
        if inspection == "seal" and (
            type(payload["edits"]) is not list
            or (payload["output_path"] is not None and type(payload["output_path"]) is not str)
        ):
            return {"status": "failed", "reason_code": "READ_INSPECTION_PARAMETERS_INVALID"}
    workflows = tuple(dict.fromkeys(request.get("workflows") or DEFAULT_READ_PLAN))
    if len(workflows) > MAX_READ_CALLS:
        return {
            "status": "failed",
            "reason_code": "READ_BUDGET_EXCEEDED",
            "job_id": job["job_id"],
            "values": {},
            "field_errors": {},
        }
    runtime = _open_runtime(request, job)
    try:
        # The broker binds the job exactly like default_runner and plan_runner do. A candidate
        # profile refuses every call - a read included - without the broker-owned job id and its
        # grant, so an unbound session fails with JOB_CONTEXT_REQUIRED before the wire (04.F).
        with runtime.bridge.job(job_binding(job)):
            if inspection is not None:
                if (job.get("cancel") or (lambda: False))():
                    return {
                        "status": "cancelled",
                        "effect_state": "none",
                        "reason_code": "CANCEL_AT_BOUNDARY",
                    }
                session = runtime.bridge.session(request.get("pid"))
                if inspection == "seal":
                    from ..workflows.runner import WorkflowRunner

                    sealed = WorkflowRunner(
                        session, Path(runtime.bridge.root) / "plans", runtime.bridge.secret
                    ).seal_plan(
                        request["payload"]["edits"], output_path=request["payload"]["output_path"]
                    )
                    return {
                        **sealed,
                        "plan_status": sealed["status"],
                        "status": "ok" if sealed["status"] == "ready" else "failed",
                    }
                if inspection == "scene":
                    return {"status": "ok", "snapshot": session.inspect().value}
                if inspection == "geometry":
                    from ..geometry_inspection import inspect_pattern_geometry

                    observed = inspect_pattern_geometry(session, request["payload"]["pattern_ref"])
                elif inspection == "mesh_counts":
                    from ..mesh_inspection import inspect_mesh_counts

                    observed = inspect_mesh_counts(session, request["payload"]["pattern_ref"])
                elif inspection == "simulation":
                    from ..simulation_inspection import inspect_simulation_inputs

                    observed = inspect_simulation_inputs(session)
                else:
                    from ..internal_records_inspection import inspect_internal_records

                    observed = inspect_internal_records(session, request["payload"]["pattern_ref"])
                # Preserve raw inspector state while using the worker's terminal vocabulary.
                if observed.get("status") not in {"observed", "ok"}:
                    return {
                        "status": "failed",
                        "reason_code": "READ_INSPECTION_NOT_OBSERVED",
                        "observation": observed,
                    }
                return {**observed, "status": "ok", "inspection_status": observed["status"]}
            return _read_batch(job, runtime, workflows, max_calls=MAX_READ_CALLS)
    finally:
        _close_runtime(runtime)


def _read_batch(job: dict, runtime, workflows: tuple[str, ...], *, max_calls: int) -> dict:
    """Read every requested workflow once, inside the job context ``read_runner`` bound."""
    import time

    from .batches import BatchPlan, BatchRunner
    from .snapshots import read_one

    request = job["request"]
    session = runtime.bridge.session(request.get("pid"))
    # A minimal scene-only read has one code-owned wake attempt, no caller override.
    session._incident_probe = (
        workflows == ("scene_info",)
        and getattr(runtime.bridge, "_incident_context", None) is not None
    )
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
            from ..read_failure_diagnostics import failure_fields

            errors[workflow] = {
                "reason_code": reason,
                "error_type": type(error).__name__,
                "must_stop": must_stop,
                **failure_fields(error),
            }
            if must_stop:
                # transport uncertain / authority mismatch / recovery required: end the batch
                stopped["transport"] = True
                raise
            return {
                "status": "ok",
                "detail": {
                    "workflow": workflow,
                    "error": reason,
                    "error_type": type(error).__name__,
                },
            }
        return {"status": "ok", "effect_state": "observed", "detail": {"workflow": workflow}}

    plan = BatchPlan(
        name=f"read:{job['job_id']}",
        steps=[{"id": workflow} for workflow in workflows],
        max_steps=max_calls,
        compute_budget_seconds=float(request.get("compute_budget_seconds") or 120.0),
    )
    report = BatchRunner(
        execute,
        clock=job.get("clock") or time.monotonic,
        cancel=job.get("cancel") or (lambda: False),
    ).run(plan)
    not_attempted = [workflow for workflow in workflows if workflow not in attempted]
    counts = {
        "requested": len(workflows),
        "completed": len(values),
        "failed": len(errors),
        "not_attempted": len(not_attempted),
    }
    if report["status"] == "cancelled":
        return {
            "status": "cancelled",
            "reason_code": "CANCEL_AT_BOUNDARY",
            "job_id": job["job_id"],
            "steps": report["steps"],
            "values": values,
            "field_errors": errors,
            "calls": len(report["steps"]),
            "counts": counts,
            "not_attempted_after_transport_failure": not_attempted,
            "partial": bool(values),
        }
    if stopped["transport"]:
        # A transport-uncertain or authority failure ends the batch: the remaining reads are
        # reported as not attempted instead of being fired at a quarantined instance.
        return {
            "status": "unknown",
            "reason_code": "READ_STOPPED_AFTER_TRANSPORT_FAILURE",
            "job_id": job["job_id"],
            "calls": len(attempted),
            "steps": report["steps"],
            "values": dict(values),
            "field_errors": dict(errors),
            "counts": counts,
            "not_attempted_after_transport_failure": not_attempted,
            "partial": bool(values),
        }
    # A batch where nothing could be read is a failed job, not a quiet success; a partly read
    # batch is reported as partial with the per-workflow errors kept.
    if values:
        reason = None
    else:
        reason = "READ_BUDGET_EXCEEDED" if report["budget_exceeded"] else "READ_BATCH_FAILED"
    partial = bool(values) and (bool(errors) or bool(not_attempted))
    return {
        "status": "partial" if partial else ("ok" if values else "failed"),
        "reason_code": reason,
        "partial": partial,
        "job_id": job["job_id"],
        "calls": len(report["steps"]),
        "budget_exceeded": report["budget_exceeded"],
        "duration_ms": report["duration_ms"],
        "steps": report["steps"],
        "field_errors": dict(errors),
        "values": dict(values),
        "counts": counts,
        "not_attempted_after_transport_failure": not_attempted,
    }


class JobWorker:
    def __init__(
        self,
        store: JobStore,
        runner: Callable[[dict], dict] | None = None,
        broker_instance_id: str | None = None,
    ):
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
            if kind == "domain.garment.generated_finalize":
                from .generated_finalizer import resolve_generated_finalizer_policy

                try:
                    return resolve_generated_finalizer_policy(
                        {"job_id": job_id, "kind": kind, "request": request}, store=self.store
                    )
                except (ValueError, RuntimeError, OSError) as error:
                    return PolicyDenied(str(error))
            if kind == "domain.garment":
                from .garment import resolve_native_garment_policy

                try:
                    return resolve_native_garment_policy(
                        {"job_id": job_id, "kind": kind, "request": request}, store=self.store
                    )
                except (ValueError, RuntimeError, OSError) as error:
                    return PolicyDenied(str(error))
            if kind.startswith("authoring."):
                from .authoring import resolve_authoring_policy

                try:
                    return resolve_authoring_policy(
                        {"job_id": job_id, "kind": kind, "request": request}, store=self.store
                    )
                except (ValueError, RuntimeError, OSError) as error:
                    return PolicyDenied(str(error))
            installation = load_installation_policy(self.store.root)
            ref = request.get("owned_fixture_ref")
            manifest = load_fixture_manifest(self.store.root, ref) if isinstance(ref, str) else None
            return resolve_execution_policy(
                job_kind=kind,
                request=request,
                installation_policy=installation,
                fixture_manifest=manifest,
            )
        except PolicyDenied as denied:
            return denied

    def _release_idle_authoring_owner(self, claimed: Mapping[str, Any]) -> None:
        import json

        from .authoring import release_native

        grant_id = claimed["request"].get("grant_id")
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT grant_json FROM authoring_sessions WHERE grant_id=?",
                (grant_id,),
            ).fetchone()
            owner = connection.execute(
                "SELECT state,active_request FROM authoring_owners WHERE grant_id=?",
                (grant_id,),
            ).fetchone()
        if row and owner and owner["state"] == "idle" and owner["active_request"] is None:
            release_native(self.store, json.loads(row[0]), None, release=True)

    def run_once(self) -> dict | None:
        """Claim and settle at most one job; returns the settled status or None."""
        claimed = self.store.claim_next()
        if claimed is None:
            return None
        job_id = claimed["job_id"]
        job = {
            "job_id": job_id,
            "kind": claimed["kind"],
            "request": claimed["request"],
            "_store": self.store,
            "cancel": lambda: bool(self.store.status(job_id)["cancel_requested"]),
        }
        policy = self._resolve_policy(job_id, claimed["kind"], claimed["request"])
        if isinstance(policy, Exception):
            if claimed["kind"].startswith("authoring."):
                self._release_idle_authoring_owner(claimed)
                continuation = claimed["request"].get("authoring_continuation")
                if continuation:
                    prefix = None
                    try:
                        attempt = self.store.inspect_attempt(continuation["attempt_id"])
                        prefix = attempt.get("context", {}).get("confirmed_prefix")
                    except (LookupError, ValueError):
                        prefix = None
                    err_text = str(policy)
                    parent_result: dict[str, Any] = {
                        "status": "precondition_failed",
                        "reason_code": policy.reason_code,
                        "phase": "policy",
                        "error": err_text,
                        "effect_state": "partial" if prefix else "none",
                        "changed": bool(prefix),
                        "native_started": bool(prefix),
                        "automatic_retry_allowed": False,
                    }
                    if prefix is not None:
                        parent_result["confirmed_prefix"] = prefix
                    if "document_epoch" in err_text:
                        parent_result["recovery_hint"] = (
                            "The MD document_epoch advanced (e.g. spontaneous UI input in MD) "
                            "between slices. Already-confirmed work is preserved in "
                            "confirmed_prefix and the authoring writer lock has been released."
                        )
                    self.store.transition(
                        continuation["parent_job_id"],
                        "failed",
                        result=parent_result,
                    )
            return self.store.transition(
                job_id,
                "failed",
                result={"status": "failed", "reason_code": policy.reason_code, "phase": "policy"},
                detail={"reason": "policy_denied"},
            )
        job["policy"] = policy.as_dict()
        if claimed["cancel_requested"]:
            if claimed["kind"].startswith("authoring."):
                self._release_idle_authoring_owner(claimed)
            return self.store.transition(
                job_id, "cancelled", detail={"reason": "cancel_before_start"}
            )
        job["context"] = JobExecutionContext(
            job_id=job_id,
            kind=str(claimed["kind"]),
            step_id=claimed["request"].get("step_id"),
            broker_epoch=self.store.leader_epoch(),
            broker_instance_id=self.broker_instance_id,
            policy_grant=job["policy"],
            mutation=bool(policy.mutation),
        )
        try:
            result = self.runner(job)
        except Exception as error:  # noqa: BLE001 - the store records the classified outcome
            outcome = classify_job_result(None, exception=error, mutation=bool(policy.mutation))
            # The class name alone cannot be investigated: keep the raiser own message (bounded)
            # next to the classification. Everything else about the row is unchanged.
            from ..read_failure_diagnostics import failure_fields

            message = str(error) or type(error).__name__
            return self.store.transition(
                job_id,
                outcome["state"],
                result={
                    "error": type(error).__name__,
                    "error_message": message[:300],
                    "classification": outcome["classification"],
                    "reason_code": outcome["reason_code"],
                    "effect_state": outcome["effect_state"],
                    **failure_fields(error),
                },
                detail={"phase": "runner", "classification": outcome["classification"]},
            )
        outcome = classify_job_result(result, mutation=bool(policy.mutation))
        if isinstance(result, dict) and result.get("authoring_handled") is True:
            return self.store.status(job_id)
        # The broker - not the job - records what a fixture job produced, and only from the bytes
        # it hashes itself inside the roots the job's own grant allowed, once that creation stage
        # is verified (M07). A later readback check that failed does not unmake the artifact that
        # exists and reopens: the verdict is recorded in the manifest instead of leaving the file
        # unowned, so an edit job binds a fixture whose creation this broker really observed.
        registration = record_created_fixture(
            kind=str(claimed["kind"]),
            request=job["request"],
            result=result,
            root=self.store.root,
            policy=job["policy"],
            job_id=job_id,
        )
        if registration is not None and isinstance(result, dict):
            result = {**result, "fixture_registration": registration}
        after = self.store.status(job_id)
        detail = {
            "cancel_requested_during_run": bool(after["cancel_requested"]),
            "classification": outcome["classification"],
            "effect_state": outcome["effect_state"],
            "reason_code": outcome["reason_code"],
            "missing_fields": outcome.get("missing_fields"),
        }
        return self.store.transition(job_id, outcome["state"], result=result, detail=detail)

    def run_until_idle(self, *, max_jobs: int = 100) -> list[dict]:
        settled = []
        for _ in range(max_jobs):
            outcome = self.run_once()
            if outcome is None:
                break
            settled.append(outcome)
        return settled

    def reconcile_pending(self, *, max_requests=8, deadline=None):
        from .authoring import reconcile_pending

        return reconcile_pending(self.store, max_requests=max_requests, deadline=deadline)

    def loop(
        self,
        stop: Callable[[], bool] = lambda: False,
        *,
        poll_seconds: float = 0.5,
        max_jobs: int | None = None,
    ) -> None:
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
