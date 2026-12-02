"""Durable generated-candidate coordination over installed, authenticated sources."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import Enum, StrEnum
from typing import Protocol

from marvd_mcp.garment_repair import accept_candidate


class ActionKind(StrEnum):
    __str__ = Enum.__str__
    __format__ = Enum.__format__

    ACQUIRE = "acquire_fresh_generated_worker"
    GENERATE = "run_generated_candidate"
    RETIRE = "retire_generated_worker"
    ABANDON = "fence_and_terminate_unknown_disposable_worker"
    FINALIZE = "verify_selected_project_and_outputs"


@dataclass(frozen=True)
class CandidatePlan:
    candidate_id: str
    spec_sha256: str
    native_limit: int


@dataclass(frozen=True)
class BatchPlan:
    run_id: str
    approved_manifest_sha256: str
    selection_policy: str  # first_full_delivery_pass_v1
    quality_profile_json: bytes
    output_profile_sha256: str
    candidates: tuple[CandidatePlan, ...]
    requested_formats: tuple[str, ...]
    consumer_id: str | None
    require_consumer: bool
    worker_acquire_native_limit: int
    worker_retire_native_limit: int
    final_native_limit: int
    total_native_limit: int
    deadline_utc: str


@dataclass(frozen=True)
class WorkerEvidence:
    worker_id: str
    scope_sha256: str
    output_root: str
    ownership_receipt_ref: str
    fresh_document_receipt_ref: str
    deployment_receipt_ref: str


@dataclass(frozen=True)
class CandidateEvidence:
    candidate_id: str
    worker_id: str
    spec_sha256: str
    checkpoint_receipt_ref: str
    terminal_settlement_ref: str
    # Frozen bytes contain the actual observed report, never a proposed target.
    garment_quality_json: bytes
    all_required_metrics_observed: bool
    all_final_quality_passed: bool
    # A project/bundle is captured before retiring its generating worker.
    project_sha256: str
    project_manifest_ref: str
    artifact_manifest_ref: str
    # Failure with known effects is distinct from an unsettled native outcome.
    outcome: str  # sealed | quality_failed | known_execution_failed | source_unavailable


@dataclass(frozen=True)
class RetirementEvidence:
    worker_id: str
    terminal_settlement_ref: str
    writer_release_receipt_ref: str
    process_termination_receipt_ref: str
    runtime_fence_receipt_ref: str


@dataclass(frozen=True)
class AbandonmentPermit:
    # Produced from the installed lifecycle policy and actual action journal.
    worker_id: str
    unresolved_action_id: str
    lifecycle_policy_sha256: str
    permit_receipt_ref: str


@dataclass(frozen=True)
class AbandonmentEvidence:
    # This is a worker disposition, never a settlement of its native request.
    worker_id: str
    unresolved_action_id: str
    runtime_fence_receipt_ref: str
    grant_revocation_receipt_ref: str
    process_termination_receipt_ref: str
    artifact_exclusion_receipt_ref: str


@dataclass(frozen=True)
class FinalEvidence:
    worker_id: str
    selected_candidate_id: str
    selected_project_sha256: str
    reopened_project_receipt_ref: str
    generated_semantics_receipt_ref: str
    final_garment_quality_passed: bool
    final_output_quality_passed: bool
    final_quality_manifest_ref: str
    delivery_manifests: Mapping[str, str]
    consumer_comparison_refs: Mapping[str, str]
    terminal_settlement_ref: str
    outcome: str  # verified | quality_failed | source_unavailable


Disposition = RetirementEvidence | AbandonmentEvidence
Evidence = WorkerEvidence | CandidateEvidence | Disposition | FinalEvidence


@dataclass(frozen=True)
class Action:
    action_id: str
    run_id: str
    key: str
    kind: ActionKind
    intent_id: str
    arguments_json: bytes
    native_reservation: int
    is_new: bool


@dataclass(frozen=True)
class Progress:
    state: str
    reason: str
    action_id: str | None = None


class AwaitObservation(Exception):
    def __init__(self, action_id: str, *, outcome_unknown: bool = False):
        super().__init__(action_id)
        self.action_id = action_id
        self.outcome_unknown = outcome_unknown


class EvidenceRejected(ValueError):
    pass


class CandidateStore(Protocol):
    """New durable store port; reserve/result decisions use CAS transactions.

    reserve binds the exact approved argument hash, action/intent identity,
    deadline and cumulative budget before dispatch. A repeated key must match
    those bytes and return the existing row. Unknown reservations stay held.
    Receipt references point to the existing broker/native journals; this table
    does not replace their authentication or call counters.
    """

    def load_approved_batch(self, run_id: str) -> BatchPlan: ...
    def reserve(
        self, plan: BatchPlan, key: str, kind: ActionKind, arguments: dict, native_reservation: int
    ) -> Action: ...
    def retained_abandonment(
        self, plan: BatchPlan, candidate_id: str
    ) -> tuple[Action, CandidateEvidence | None] | None: ...
    def verified_result(self, action_id: str) -> Evidence | None: ...
    def record_verified(self, action: Action, evidence: Evidence) -> None: ...
    def record_unknown(self, action: Action, error_type: str) -> None: ...
    def remember_candidate(
        self, plan: BatchPlan, value: CandidateEvidence, comparison: dict | None
    ) -> None: ...
    def exclude_abandoned_candidate(
        self, plan: BatchPlan, candidate_id: str, value: AbandonmentEvidence
    ) -> None: ...
    def complete(
        self, plan: BatchPlan, final: FinalEvidence, retired: RetirementEvidence
    ) -> None: ...


class GeneratedPorts(Protocol):
    """Unimplemented host ports, supplied only by an installed native adapter.

    acquire requires a real fresh worker/document and the predecessor's verified
    disposition. retire requires settled terminal dispatches, writer release,
    actual process exit and runtime fencing. abandon is a DIFFERENT authorized
    host lifecycle action: fence/revoke, terminate the exact owned process,
    exclude its outputs, and retain the original native outcome as unknown.
    It cannot terminate a user-document process or repeat an unknown consumer.
    finalize reopens the exact
    selected ZPRJ in its fresh worker and validates all originally requested
    semantics, final quality, formats and consumer comparisons.

    submit methods consume the durable action intent once. observe only reads
    that same action's existing execution/receipt; it must not resubmit it.
    """

    def acquire(self, action: Action) -> None: ...
    def generate(self, action: Action) -> None: ...
    def retire(self, action: Action) -> None: ...
    def abandon(self, action: Action) -> None: ...
    def finalize(self, action: Action) -> None: ...
    def observe(self, action: Action) -> object: ...


class ReceiptVerifier(Protocol):
    """New adapter to actual existing signature/grant/settlement validators.

    None means pending or unknown. An Evidence object is returned only after
    authenticating its action, exact plan, source, process/document scope,
    counters and artifact bytes. The booleans in Evidence are projections of
    authenticated observed reports, not caller assertions or authority issuers.
    """

    def require_approved_batch(self, plan: BatchPlan) -> None: ...
    def authenticate(self, action: Action, raw: object) -> Evidence | None: ...
    def unknown_action_observed(self, action: Action, raw: object) -> bool: ...
    def recheck_cached(self, action: Action, evidence: Evidence) -> None: ...
    def permit_unknown_disposal(
        self, plan: BatchPlan, worker: WorkerEvidence, unresolved_action_id: str
    ) -> AbandonmentPermit | None: ...


def _observe_action(
    action: Action, *, store: CandidateStore, ports: GeneratedPorts, verifier: ReceiptVerifier
) -> Evidence:
    """Observe one retained intent; never reserve, submit, or issue a permit."""
    cached = store.verified_result(action.action_id)
    if cached is not None:
        verifier.recheck_cached(action, cached)
        return cached
    # Existing prepared/submitted/unknown actions are observed, never submitted.
    try:
        raw = ports.observe(action)
        evidence = verifier.authenticate(action, raw)
    except EvidenceRejected:
        raise
    except Exception as error:
        store.record_unknown(action, type(error).__name__)
        raise AwaitObservation(action.action_id) from error
    if evidence is None:
        raise AwaitObservation(
            action.action_id, outcome_unknown=verifier.unknown_action_observed(action, raw)
        )
    store.record_verified(action, evidence)
    return evidence


def _once(
    plan: BatchPlan,
    key: str,
    kind: ActionKind,
    arguments: dict,
    reservation: int,
    *,
    store: CandidateStore,
    ports: GeneratedPorts,
    verifier: ReceiptVerifier,
) -> Evidence:
    action = store.reserve(plan, key, kind, arguments, reservation)
    if action.is_new:
        submit = {
            ActionKind.ACQUIRE: ports.acquire,
            ActionKind.GENERATE: ports.generate,
            ActionKind.RETIRE: ports.retire,
            ActionKind.ABANDON: ports.abandon,
            ActionKind.FINALIZE: ports.finalize,
        }[kind]
        try:
            submit(action)
        except Exception as error:
            store.record_unknown(action, type(error).__name__)
            raise AwaitObservation(action.action_id, outcome_unknown=True) from error
    return _observe_action(action, store=store, ports=ports, verifier=verifier)


def _require(value: bool, reason: str) -> None:
    if not value:
        raise EvidenceRejected(reason)


def advance_generated_batch(
    run_id: str, *, store: CandidateStore, ports: GeneratedPorts, verifier: ReceiptVerifier
) -> Progress:
    """Advance known prefixes only; no host polling loop or automatic replay.

    Calling again resumes the exact durable actions through observe. Native
    budgets include initial inspection/save, rest, simulation, exports and final
    verification. The store reserves these against one total before dispatch.
    """
    plan = store.load_approved_batch(run_id)
    verifier.require_approved_batch(plan)
    if plan.selection_policy != "first_full_delivery_pass_v1":
        return Progress("blocked", "GENERATED_SELECTION_POLICY_CHANGED")
    profile = json.loads(plan.quality_profile_json)
    # A measurement reference is not a selected deliverable. Selection stops
    # at the first candidate that passes ALL absolute delivery requirements.
    measurement_reference: CandidateEvidence | None = None
    disposition: Disposition | None = None

    def once(key: str, kind: ActionKind, args: dict, calls: int = 0) -> Evidence:
        return _once(plan, key, kind, args, calls, store=store, ports=ports, verifier=verifier)

    def remember_abandonment(
        candidate_id: str, result: Evidence, worker_id: str, unresolved_action_id: str
    ) -> AbandonmentEvidence:
        _require(
            type(result) is AbandonmentEvidence
            and result.worker_id == worker_id
            and result.unresolved_action_id == unresolved_action_id
            and all(
                (
                    result.runtime_fence_receipt_ref,
                    result.grant_revocation_receipt_ref,
                    result.process_termination_receipt_ref,
                    result.artifact_exclusion_receipt_ref,
                )
            ),
            "UNKNOWN_WORKER_DISPOSITION_UNCONFIRMED",
        )
        store.exclude_abandoned_candidate(plan, candidate_id, result)
        return result

    def remember_measurement(outcome: CandidateEvidence) -> None:
        nonlocal measurement_reference
        comparison = None
        if outcome.all_required_metrics_observed:
            current = json.loads(outcome.garment_quality_json)
            reference = (
                current
                if measurement_reference is None
                else json.loads(measurement_reference.garment_quality_json)
            )
            comparison = accept_candidate(reference, current, profile)
            _require(comparison["known"], "CANDIDATE_REQUIRED_QUALITY_UNOBSERVED")
            if measurement_reference is None or comparison["accepted"]:
                measurement_reference = outcome
        store.remember_candidate(plan, outcome, comparison)

    def abandon(
        prefix: str, worker: WorkerEvidence, candidate_id: str, pending: AwaitObservation
    ) -> AbandonmentEvidence:
        if not pending.outcome_unknown:
            raise pending  # A normally running job is not a failed worker.
        permit = verifier.permit_unknown_disposal(plan, worker, pending.action_id)
        if permit is None:
            raise pending  # Includes unknown consumer/external effects.
        _require(
            type(permit) is AbandonmentPermit
            and permit.worker_id == worker.worker_id
            and permit.unresolved_action_id == pending.action_id,
            "DISPOSABLE_ABANDONMENT_AUTHORITY_CHANGED",
        )
        result = once(
            prefix + "/abandon",
            ActionKind.ABANDON,
            {
                "worker_id": worker.worker_id,
                "worker_scope_sha256": worker.scope_sha256,
                "unresolved_action_id": pending.action_id,
                "permit_receipt_ref": permit.permit_receipt_ref,
                "lifecycle_policy_sha256": permit.lifecycle_policy_sha256,
            },
        )  # OS/process + durable journal only; no new MD SDK call is permitted.
        return remember_abandonment(candidate_id, result, worker.worker_id, pending.action_id)

    def retire(
        prefix: str, worker: WorkerEvidence, terminal: str, preserve: dict
    ) -> RetirementEvidence:
        result = once(
            prefix + "/retire",
            ActionKind.RETIRE,
            {
                "worker_id": worker.worker_id,
                "worker_scope_sha256": worker.scope_sha256,
                "terminal_settlement_ref": terminal,
                **preserve,
            },
            plan.worker_retire_native_limit,
        )
        _require(
            type(result) is RetirementEvidence
            and result.worker_id == worker.worker_id
            and result.terminal_settlement_ref == terminal
            and all(
                (
                    result.writer_release_receipt_ref,
                    result.process_termination_receipt_ref,
                    result.runtime_fence_receipt_ref,
                )
            ),
            "WORKER_RETIREMENT_UNCONFIRMED",
        )
        return result

    try:
        for candidate in plan.candidates:
            prefix = "candidate/" + candidate.candidate_id
            retained = store.retained_abandonment(plan, candidate.candidate_id)
            if retained is not None:
                action, prior_measurement = retained
                # An exclusion may already exist while process exit is pending.
                # Observe this disposition before authenticating its old child.
                result = _observe_action(action, store=store, ports=ports, verifier=verifier)
                args = json.loads(action.arguments_json)
                disposition = remember_abandonment(
                    candidate.candidate_id, result, args["worker_id"], args["unresolved_action_id"]
                )
                if prior_measurement is not None:
                    # A finalizer abandonment occurred after this signed report
                    # was compared. Reconstruct only that immutable comparison;
                    # the abandoned candidate cannot become a delivery.
                    remember_measurement(prior_measurement)
                    if (
                        measurement_reference is not None
                        and measurement_reference.candidate_id == candidate.candidate_id
                    ):
                        measurement_reference = None
                continue
            worker = once(
                prefix + "/acquire",
                ActionKind.ACQUIRE,
                {
                    "candidate_id": candidate.candidate_id,
                    "purpose": "generate",
                    "predecessor_disposition": asdict(disposition) if disposition else None,
                },
                plan.worker_acquire_native_limit,
            )
            _require(type(worker) is WorkerEvidence, "FRESH_GENERATED_WORKER_REQUIRED")
            try:
                outcome = once(
                    prefix + "/execute",
                    ActionKind.GENERATE,
                    {
                        "candidate_id": candidate.candidate_id,
                        "spec_sha256": candidate.spec_sha256,
                        "worker_scope_sha256": worker.scope_sha256,
                        "worker_id": worker.worker_id,
                        "output_profile_sha256": plan.output_profile_sha256,
                    },
                    candidate.native_limit,
                )
            except AwaitObservation as pending:
                disposition = abandon(prefix, worker, candidate.candidate_id, pending)
                # The old request stays unknown; this loop's NEXT pre-approved
                # candidate gets a fresh scope and a different action/intent.
                continue
            _require(
                type(outcome) is CandidateEvidence
                and outcome.candidate_id == candidate.candidate_id
                and outcome.worker_id == worker.worker_id
                and outcome.spec_sha256 == candidate.spec_sha256
                and bool(outcome.terminal_settlement_ref),
                "CANDIDATE_SETTLEMENT_SCOPE_CHANGED",
            )

            remember_measurement(outcome)

            # Even a known failed candidate must settle and retire before reuse
            # of the worker environment. Artifacts remain outside its work root.
            disposition = retire(
                prefix,
                worker,
                outcome.terminal_settlement_ref,
                {
                    "preserve_artifact_manifest": outcome.artifact_manifest_ref,
                    "preserve_project_manifest": outcome.project_manifest_ref,
                },
            )
            if outcome.outcome == "source_unavailable":
                return Progress("blocked", "CANDIDATE_REQUIRED_SOURCE_UNAVAILABLE")
            if not (
                outcome.outcome == "sealed"
                and outcome.all_required_metrics_observed
                and outcome.all_final_quality_passed
            ):
                continue
            # Relative non-improvement does not reject an absolute pass. An
            # earlier measurement reference may have failed output/editability
            # checks and is never silently substituted for this candidate.
            _require(
                bool(outcome.checkpoint_receipt_ref)
                and bool(outcome.project_sha256)
                and bool(outcome.project_manifest_ref)
                and bool(outcome.artifact_manifest_ref),
                "CANDIDATE_REQUIRED_ARTIFACTS_UNSEALED",
            )
            final_prefix = prefix + "/final"
            verify_worker = once(
                final_prefix + "/acquire",
                ActionKind.ACQUIRE,
                {
                    "purpose": "verify_selected",
                    "selected_candidate_id": outcome.candidate_id,
                    "selected_project_sha256": outcome.project_sha256,
                    "predecessor_disposition": asdict(disposition),
                },
                plan.worker_acquire_native_limit,
            )
            _require(type(verify_worker) is WorkerEvidence, "FRESH_VERIFIER_WORKER_REQUIRED")
            try:
                final = once(
                    final_prefix + "/verify",
                    ActionKind.FINALIZE,
                    {
                        "worker_id": verify_worker.worker_id,
                        "worker_scope_sha256": verify_worker.scope_sha256,
                        "candidate_id": outcome.candidate_id,
                        "project_sha256": outcome.project_sha256,
                        "project_manifest_ref": outcome.project_manifest_ref,
                        "output_profile_sha256": plan.output_profile_sha256,
                    },
                    plan.final_native_limit,
                )
            except AwaitObservation as pending:
                # The verifier denies this path if a consumer/external effect
                # is unacknowledged. No consumer is repeated under a new intent.
                disposition = abandon(final_prefix, verify_worker, candidate.candidate_id, pending)
                if (
                    measurement_reference is not None
                    and measurement_reference.candidate_id == candidate.candidate_id
                ):
                    measurement_reference = None
                continue
            _require(
                type(final) is FinalEvidence
                and final.worker_id == verify_worker.worker_id
                and final.selected_candidate_id == outcome.candidate_id
                and final.selected_project_sha256 == outcome.project_sha256,
                "FINAL_PROJECT_SCOPE_CHANGED",
            )
            disposition = retire(
                final_prefix,
                verify_worker,
                final.terminal_settlement_ref,
                {
                    "preserve_delivery_manifests": dict(final.delivery_manifests),
                },
            )
            if final.outcome == "source_unavailable":
                return Progress("blocked", "FINAL_REQUIRED_SOURCE_UNAVAILABLE")
            if final.outcome == "quality_failed":
                continue  # Known failure; the next recipe remains inside the same budget.
            _require(
                final.outcome == "verified"
                and final.final_garment_quality_passed
                and final.final_output_quality_passed
                and bool(final.reopened_project_receipt_ref)
                and bool(final.generated_semantics_receipt_ref)
                and bool(final.final_quality_manifest_ref)
                and set(final.delivery_manifests) == {"zprj", *plan.requested_formats},
                "FINAL_REQUESTED_DELIVERY_UNVERIFIED",
            )
            if plan.require_consumer:
                _require(
                    bool(plan.consumer_id)
                    and set(final.consumer_comparison_refs) == set(plan.requested_formats)
                    and all(final.consumer_comparison_refs.values()),
                    "FINAL_REQUESTED_CONSUMER_UNVERIFIED",
                )
            store.complete(plan, final, disposition)
            return Progress("completed", "GENERATED_PROJECT_AND_REQUESTED_OUTPUTS_VERIFIED")
        return Progress("quality_failed", "NO_CANDIDATE_PASSED_LOCKED_REQUIREMENTS")
    except AwaitObservation as pending:
        return Progress("observe_only", "EXISTING_ACTION_REQUIRES_OBSERVATION", pending.action_id)
    except EvidenceRejected as error:
        return Progress("blocked", str(error))
