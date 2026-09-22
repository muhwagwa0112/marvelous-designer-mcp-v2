"""Applicability decisions for existing signed evidence, plus supersession rules (R4).

Nothing here invents an observation. A record either reuses stored evidence (with its provenance),
or demands a retest, or is blocked by a registered blocker. A failure is only turned into a pass
through an explicit supersession chain that names the defect, the fix revision and the same
assertion.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .dependencies import UNDECIDED, CaseDependency, closure_digest, common_changes, impacted

DECISIONS = ("reuse", "required_retest", "retest_group", "blocked")


class SupersessionError(RuntimeError):
    """A failure may not be rewritten as a pass without a real fix and matching assertion."""


@dataclass(frozen=True)
class ApplicabilityRecord:
    case_id: str
    capability: str
    evidence_id: str
    evidence_sha256: str
    test_id: str
    test_revision: str
    assertions: tuple[str, ...]
    closure: Mapping[str, str]
    fixture: str | None = None
    evaluator: str | None = None
    build: str | None = None
    observed_at: float = 0.0
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def dependency_key(self) -> dict[str, Any]:
        return {"case_id": self.case_id, "capability": self.capability, "test_id": self.test_id,
                "test_revision": self.test_revision, "assertions": list(self.assertions),
                "closure": dict(sorted(self.closure.items())), "fixture": self.fixture,
                "evaluator": self.evaluator, "build": self.build,
                "closure_digest": closure_digest(self.closure)}

    def to_dict(self) -> dict[str, Any]:
        return {**self.dependency_key, "evidence_id": self.evidence_id,
                "evidence_sha256": self.evidence_sha256, "observed_at": self.observed_at,
                "metadata": dict(self.metadata)}


def _blocker_for(case_id: str, blockers: Mapping[str, Mapping[str, Any]]) -> Mapping[str, Any] | None:
    blocker = blockers.get(case_id)
    if blocker is None:
        return None
    return blocker if not blocker.get("resolved") else None


def evaluate_applicability(records: Iterable[ApplicabilityRecord], *,
                           changes: Mapping[str, str],
                           blockers: Mapping[str, Mapping[str, Any]] | None = None,
                           deployment_integrity: bool = True) -> dict[str, Any]:
    """Decide per case whether stored evidence still applies to the candidate change set."""
    blockers = dict(blockers or {})
    common = common_changes(changes)
    decisions: list[dict[str, Any]] = []
    for record in records:
        dependency = CaseDependency(case_id=record.case_id, capability=record.capability,
                                    test_id=record.test_id, test_revision=record.test_revision,
                                    closure=record.closure, fixture=record.fixture,
                                    evaluator=record.evaluator, build=record.build,
                                    assertions=record.assertions, metadata=record.metadata)
        blocker = _blocker_for(record.case_id, blockers)
        if blocker is not None:
            decision, reason = "blocked", "BLOCKED_CONDITION_UNCHANGED"
        else:
            impact = impacted(dependency, changes)
            if impact == "yes":
                decision, reason = "required_retest", "DEPENDENCY_CHANGED"
            elif impact == UNDECIDED:
                decision, reason = "retest_group", "DEPENDENCY_CLOSURE_UNKNOWN"
            elif common:
                # A shared codec/fence/kernel change invalidates the group conservatively: the
                # record's own closure cannot prove it is unaffected.
                decision, reason = "retest_group", "COMMON_DEPENDENCY_CHANGED"
            else:
                decision, reason = "reuse", "DEPENDENCIES_UNCHANGED"
        decisions.append({"case_id": record.case_id, "capability": record.capability,
                          "decision": decision, "reason_code": reason,
                          "evidence_id": record.evidence_id,
                          "closure_digest": closure_digest(record.closure),
                          "metadata": dict(record.metadata),
                          "blocker": dict(blocker) if blocker else None})
    counts = {kind: sum(1 for row in decisions if row["decision"] == kind) for kind in DECISIONS}
    return {"schema_version": 1, "decisions": decisions, "counts": counts,
            "deployment_integrity_checked": bool(deployment_integrity),
            "common_dependency_changes": common, "new_observations": 0}


def supersede(*, previous: ApplicabilityRecord, fixed: ApplicabilityRecord, defect_id: str,
              fix_revision: str) -> dict[str, Any]:
    """Link a failed observation to a passing one; refuse anything that hides a failure."""
    if previous.case_id != fixed.case_id:
        raise SupersessionError("CASE_MISMATCH")
    if tuple(previous.assertions) != tuple(fixed.assertions):
        raise SupersessionError("ASSERTION_CHANGED")
    if not defect_id or not fix_revision:
        raise SupersessionError("DEFECT_AND_FIX_REQUIRED")
    if fixed.test_revision == previous.test_revision and not fix_revision.startswith("code:"):
        raise SupersessionError("NO_CODE_CHANGE")
    if fixed.observed_at <= previous.observed_at:
        raise SupersessionError("NEWER_OBSERVATION_REQUIRED")
    return {"case_id": previous.case_id, "supersedes": previous.evidence_id,
            "superseded_by": fixed.evidence_id, "defect_id": defect_id,
            "fix_revision": fix_revision, "assertions": list(fixed.assertions),
            "recorded_at": time.time(), "unresolved_failure_remains": False}


def promotion_plan(*, capability: str, qualification_evidence: Sequence[str] = (),
                   production_evidence: Sequence[str] = (), gate_ready: bool = False) -> dict:
    """Qualification and production promotion are separate; qualification never gates itself."""
    return {"capability": capability,
            "qualification_candidate": {"evidence": list(qualification_evidence),
                                        "requires": "reviewed fixture + first native receipt",
                                        "blocked_by_promotion": False},
            "production_promotion": {"evidence": list(production_evidence),
                                     "gate_ready": bool(gate_ready),
                                     "requires": "capability gate + explicit operator approval"}}
