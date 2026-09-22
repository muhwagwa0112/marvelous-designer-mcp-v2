"""Evidence-based orphan adoption and result reconciliation (R2).

Recovery never deletes a writer, request, journal or receipt row, never expires a lease by TTL and
never re-calls native to "finish" work. It classifies the surviving evidence, and only then - under
the same OS guard the kernel uses - bumps the leadership epoch, records a Resolution and retires
the orphaned identity so the same MD process can continue.

Classifications (``RecoveryPlan.classification``):

``no_action``
    nothing unsettled and no quarantined writer to adopt.
``native_in_progress``
    the guard is still held or ownership says ``executing``: recovery waits, it does not take over.
``empty_orphan``
    writer quarantined, every request settled: adopt and resume.
``no_native_permit``
    unsettled requests that never consumed a fenced permit: fenced evidence says native was not
    entered, so they are settled as ``cancelled`` with a Resolution (never as success).
``late_receipt``
    a final receipt exists for an unsettled request: reconcile it with no native re-call.
``effect_unresolved``
    native started (permit consumed) with no receipt: blocked until an MD-side observation resolves
    it; the document keeps ``recovery_required``.
``legacy_effect_unknown``
    unsettled work from the unfenced protocol: marker absence is not evidence, so this needs an
    operator decision recorded as a Resolution.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..shared.fence import InstanceGuard
from .ownership import OwnershipStore, VerifiedResolutionProof
from .store import JobStore

ADOPTABLE = {"empty_orphan", "no_native_permit", "late_receipt"}
BLOCKED_FOR_MD = {"effect_unresolved"}
SETTLED_STATES = {"responded", "cancelled"}


@dataclass(frozen=True)
class RecoveryPlan:
    instance_key: str
    classification: str
    reason_codes: tuple[str, ...]
    epoch_before: int
    epoch_next: int
    writer_present: bool
    writer_recovery_required: bool
    unsettled: tuple[str, ...]
    settled: tuple[str, ...]
    native_started: tuple[str, ...]
    late_receipts: tuple[str, ...]
    unconsumed_permits: tuple[str, ...]
    guard_free: bool
    guard_abandoned: bool
    adoptable: bool
    actions: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {"instance_key": self.instance_key, "classification": self.classification,
                "reason_codes": list(self.reason_codes), "epoch_before": self.epoch_before,
                "epoch_next": self.epoch_next, "writer_present": self.writer_present,
                "writer_recovery_required": self.writer_recovery_required,
                "unsettled": list(self.unsettled), "settled": list(self.settled),
                "native_started": list(self.native_started),
                "late_receipts": list(self.late_receipts),
                "unconsumed_permits": list(self.unconsumed_permits),
                "guard_free": self.guard_free, "guard_abandoned": self.guard_abandoned,
                "adoptable": self.adoptable, "actions": list(self.actions)}


def _guard_probe(instance_key: str, timeout_ms: int) -> tuple[bool, bool]:
    guard = InstanceGuard(instance_key, timeout_ms=timeout_ms)
    result = guard.acquire()
    if result.acquired:
        abandoned = bool(result.abandoned)
        guard.release()
        return True, abandoned
    return False, False


def plan_recovery(instance_key: str, *, coordinator, store: JobStore, ownership: OwnershipStore,
                  paths=None, guard_timeout_ms: int = 0) -> RecoveryPlan:
    """Classify the surviving evidence for one instance. Observation only; no native call."""
    inventory = coordinator.inventory()
    writers = [row for row in inventory["writers"] if row["instance_key"] == instance_key]
    requests = [row for row in inventory["requests"] if row["instance_key"] == instance_key]
    unsettled = tuple(row["id"] for row in requests if row["state"] not in SETTLED_STATES)
    settled = tuple(row["id"] for row in requests if row["state"] in SETTLED_STATES)
    native_started = tuple(row["id"] for row in requests if row["native_started"])
    late = tuple(identifier for identifier in unsettled
                 if paths is not None and paths.file("responses", identifier).exists())
    permits = tuple(row["permit_id"] for row in ownership.pending_permits(instance_key)) \
        if ownership.recorded(instance_key) else ()
    recorded = ownership.state(instance_key) if ownership.recorded(instance_key) else None
    epoch_before = store.leader_epoch()
    guard_free, abandoned = _guard_probe(instance_key, guard_timeout_ms)
    reasons: list[str] = []
    actions: list[str] = []
    if recorded is not None and recorded["native_state"] == "executing":
        classification = "native_in_progress"
        reasons.append("OWNERSHIP_NATIVE_EXECUTING")
    elif not guard_free:
        classification = "native_in_progress"
        reasons.append("GUARD_HELD")
    elif late:
        classification = "late_receipt"
        reasons.append("FINAL_RECEIPT_PRESENT")
        actions.extend(f"reconcile:{identifier}" for identifier in late)
    elif native_started and unsettled:
        classification = "effect_unresolved"
        reasons.append("NATIVE_STARTED_WITHOUT_RECEIPT")
    elif unsettled and permits:
        classification = "no_native_permit"
        reasons.append("FENCED_PERMIT_UNCONSUMED")
    elif unsettled:
        classification = "legacy_effect_unknown"
        reasons.append("UNFENCED_UNSETTLED_REQUESTS")
    elif writers and writers[0]["recovery_required"]:
        classification = "empty_orphan"
        reasons.append("WRITER_QUARANTINED_WITH_SETTLED_JOURNAL")
    else:
        classification = "no_action"
        reasons.append("LIVE_WRITER" if writers else "NOTHING_TO_ADOPT")
    if classification in ADOPTABLE:
        actions.append("adopt:under_guard")
    if abandoned:
        reasons.append("GUARD_ABANDONED")
    return RecoveryPlan(instance_key=instance_key, classification=classification,
                        reason_codes=tuple(reasons), epoch_before=epoch_before,
                        epoch_next=epoch_before + 1, writer_present=bool(writers),
                        writer_recovery_required=bool(writers and
                                                      writers[0]["recovery_required"]),
                        unsettled=unsettled, settled=settled, native_started=native_started,
                        late_receipts=late, unconsumed_permits=permits, guard_free=guard_free,
                        guard_abandoned=abandoned, adoptable=classification in ADOPTABLE,
                        actions=tuple(actions))


class RecoveryBlocked(RuntimeError):
    """Recovery cannot proceed from the surviving evidence alone."""

    def __init__(self, reason_code: str, detail: dict | None = None) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.detail = detail or {}


def apply_recovery(plan: RecoveryPlan, *, coordinator, store: JobStore, ownership: OwnershipStore,
                   broker_instance_id: str, paths=None,
                   reconcile: Callable[[str], dict] | None = None,
                   operator_decision: dict | None = None,
                   guard_timeout_ms: int = 5000) -> dict[str, Any]:
    """Adopt an orphan or reconcile late results. Raises RecoveryBlocked when evidence is thin."""
    plan_dict = plan.as_dict()
    if plan.classification == "no_action":
        return {"status": "no_action", "plan": plan_dict}
    if plan.classification in BLOCKED_FOR_MD and operator_decision is None:
        raise RecoveryBlocked("EFFECT_UNRESOLVED", {"plan": plan_dict,
                                                    "required": "md_side_observation"})
    if plan.classification == "legacy_effect_unknown" and operator_decision is None:
        raise RecoveryBlocked("LEGACY_EFFECT_UNKNOWN", {"plan": plan_dict,
                                                       "required": "operator_decision"})
    guard = InstanceGuard(plan.instance_key, timeout_ms=guard_timeout_ms if not plan.guard_abandoned
                          else 0)
    result = guard.acquire()
    if not result.acquired:
        raise RecoveryBlocked("NATIVE_IN_PROGRESS", {"plan": plan_dict,
                                                     "reason_code": result.reason_code})
    try:
        if plan.classification == "late_receipt":
            if reconcile is None:
                raise RecoveryBlocked("RECONCILER_MISSING", {"plan": plan_dict})
            reconciled = [reconcile(identifier) for identifier in plan.late_receipts]
            fresh = plan_recovery(plan.instance_key, coordinator=coordinator, store=store,
                                  ownership=ownership, paths=paths)
            if fresh.unsettled:
                raise RecoveryBlocked("UNSETTLED_AFTER_RECONCILE",
                                      {"plan": fresh.as_dict(), "reconciled": reconciled})
            plan = fresh
        if plan.classification == "effect_unresolved":
            # The originals stay exactly as they are: one Resolution says what is unknown, and the
            # document keeps recovery_required so ordinary mutations stay blocked.
            ownership.claim_leadership(plan.instance_key, broker_instance_id=broker_instance_id,
                                       epoch=store.claim_epoch(),
                                       recovery={"classification": "effect_unresolved"})
            resolution = ownership.record_resolution(
                plan.instance_key, "effect_unresolved_kept",
                detail={"native_started": list(plan.native_started),
                        "unsettled": list(plan.unsettled),
                        "required": "md_side_observation", "operator_decision": operator_decision})
            if ownership.recorded(plan.instance_key):
                ownership.mark_native_unknown(plan.instance_key, reason_code="EFFECT_UNRESOLVED",
                                              evidence={"resolution_id": resolution["resolution_id"]})
            return {"status": "blocked", "reason_code": "EFFECT_UNRESOLVED",
                    "resolution_id": resolution["resolution_id"], "writer_retired": False,
                    "native_calls": 0, "plan": plan.as_dict()}
        epoch = store.claim_epoch()
        ownership.claim_leadership(plan.instance_key, broker_instance_id=broker_instance_id,
                                   epoch=epoch,
                                   recovery={"classification": plan.classification})
        resolution = ownership.record_resolution(
            plan.instance_key, "orphan_adopted",
            detail={"classification": plan.classification, "epoch": epoch,
                    "reason_codes": list(plan.reason_codes), "guard_abandoned": result.abandoned,
                    "operator_decision": operator_decision,
                    "unsettled_before": list(plan.unsettled)})
        settled_here: list[str] = []
        if plan.classification in {"no_native_permit", "legacy_effect_unknown"}:
            reason = ("NATIVE_NOT_ENTERED_UNDER_FENCE"
                      if plan.classification == "no_native_permit" else
                      (operator_decision or {}).get("reason_code", "OPERATOR_RESOLUTION"))
            for request_id in plan.unsettled:
                if coordinator.settle_without_effect(request_id,
                                                     resolution_id=resolution["resolution_id"],
                                                     reason_code=reason):
                    settled_here.append(request_id)
        retirement = coordinator.retire_orphan(plan.instance_key,
                                               resolution_id=resolution["resolution_id"],
                                               reason_code=plan.classification)
        trust = "trusted"
        proof = VerifiedResolutionProof(
            resolution_id=resolution["resolution_id"],
            classification=plan.classification,
            settled_requests=tuple(settled_here),
            native_started_requests=tuple(plan.native_started),
            guard_abandoned=bool(result.abandoned))
        state = ownership.set_document_trust(
            plan.instance_key, trust, reason=plan.classification, evidence=proof)
        leadership = ownership.state(plan.instance_key)
        return {"status": "adopted", "classification": plan.classification,
                "resolution_id": resolution["resolution_id"], "epoch": epoch,
                "settled_without_effect": settled_here, "retirement": retirement,
                "document_trust": state["document_trust"], "leadership": leadership,
                "guard_abandoned": result.abandoned, "native_calls": 0, "plan": plan.as_dict()}
    finally:
        guard.release()


def classify_outcome(result: dict, *, zero_effect_reviewed: bool) -> dict[str, Any]:
    """Separate a value failure from a document-trust failure (LR07/LR08).

    A reviewed zero-effect getter whose return could not be decoded is a value failure: the
    document is still trusted and the native slot is idle. A mutation whose postcondition failed
    is a document problem: execution is over, but the document keeps ``recovery_required``.
    """
    if not isinstance(result, dict):
        raise ValueError("RESULT_INVALID")
    if not result.get("native_started"):
        return {"classification": "no_effect", "document_trust": None,
                "native_slot": "idle"}
    if result.get("postcondition_state") == "failed":
        return {"classification": "mutation_postcondition_failed",
                "document_trust": "recovery_required", "native_slot": "idle",
                "reason_code": result.get("reason_code")}
    if result.get("effect_state") == "unknown" or result.get("api_outcome") == "unknown":
        return {"classification": "effect_unknown", "document_trust": "recovery_required",
                "native_slot": "unknown", "reason_code": result.get("reason_code")}
    decoded = result.get("result")
    if zero_effect_reviewed and decoded is None and result.get("api_outcome") == "success":
        return {"classification": "value_failure", "document_trust": None,
                "native_slot": "idle", "reason_code": "VALUE_DECODE_FAILED"}
    return {"classification": "applied", "document_trust": None, "native_slot": "idle"}
