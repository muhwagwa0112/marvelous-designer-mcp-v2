"""Applicability decisions for existing signed evidence, plus supersession rules (R4).

Nothing here invents an observation. A record either reuses stored evidence (with its provenance),
or demands a retest, or is blocked by a registered blocker. A failure is only turned into a pass
through an explicit supersession chain that names the defect, the fix revision and the same
assertion.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .dependencies import UNDECIDED, CaseDependency, closure_digest, common_changes, impacted

DECISIONS = ("reuse", "required_retest", "retest_group", "blocked", "not_run")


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
    observed_closure: Mapping[str, str] = field(default_factory=dict)
    closure_flags: Mapping[str, Any] = field(default_factory=dict)
    fixture: str | None = None
    evaluator: str | None = None
    build: str | None = None
    observed_at: float = 0.0
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def dependency_key(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "capability": self.capability,
            "test_id": self.test_id,
            "test_revision": self.test_revision,
            "assertions": list(self.assertions),
            "closure": dict(sorted(self.closure.items())),
            "fixture": self.fixture,
            "evaluator": self.evaluator,
            "build": self.build,
            "closure_digest": closure_digest(self.closure),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.dependency_key,
            "evidence_id": self.evidence_id,
            "evidence_sha256": self.evidence_sha256,
            "observed_at": self.observed_at,
            "metadata": dict(self.metadata),
        }


def _condition_for(
    case_id: str, conditions: Mapping[str, Mapping[str, Any]]
) -> Mapping[str, Any] | None:
    condition = conditions.get(case_id)
    return condition if condition else None


def evaluate_applicability(
    records: Iterable[ApplicabilityRecord],
    *,
    changes: Mapping[str, str],
    conditions: Mapping[str, Mapping[str, Any]] | None = None,
    deployment_integrity: bool = True,
) -> dict[str, Any]:
    """Decide per case whether stored evidence still applies to the candidate change set.

    Only the closure the record itself pinned may prove that a change is unrelated. A current-tree
    closure is an impact *search*: when it is the only thing intersecting the change set the record
    has a ``provenance_gap`` and the case is retested conservatively (D060).
    """
    conditions = dict(conditions or {})
    common = common_changes(changes)
    decisions: list[dict[str, Any]] = []
    for record in records:
        dependency = CaseDependency(
            case_id=record.case_id,
            capability=record.capability,
            test_id=record.test_id,
            test_revision=record.test_revision,
            closure=record.closure,
            fixture=record.fixture,
            evaluator=record.evaluator,
            build=record.build,
            assertions=record.assertions,
            metadata=record.metadata,
        )
        condition = _condition_for(record.case_id, conditions)
        if condition is not None:
            # A recorded condition only says the case is not run under it. `blocked` is reserved for
            # a genuinely uncertain execution path; a scope-limited condition stays `not_run`.
            if condition.get("blocks_execution"):
                decision, reason = "blocked", "EXECUTION_PATH_UNCERTAIN"
            else:
                decision, reason = "not_run", "CONDITION_OPEN"
        else:
            impact = impacted(dependency, changes)
            observed_hit = any(changed in record.observed_closure for changed in changes)
            flagged = bool(
                record.closure_flags.get("truncated")
                or record.closure_flags.get("unresolved_dynamic")
                or record.closure_flags.get("import_error")
            )
            if impact == "yes":
                decision, reason = "required_retest", "DEPENDENCY_CHANGED"
            elif flagged:
                decision, reason = "retest_group", "CLOSURE_INCOMPLETE"
            elif impact == UNDECIDED:
                decision, reason = (
                    ("required_retest", "PROVENANCE_GAP")
                    if observed_hit
                    else ("retest_group", "DEPENDENCY_CLOSURE_UNKNOWN")
                )
            elif observed_hit:
                decision, reason = "required_retest", "PROVENANCE_GAP"
            elif common:
                # A shared codec/fence/kernel change invalidates the group conservatively: the
                # record's own closure cannot prove it is unaffected.
                decision, reason = "retest_group", "COMMON_DEPENDENCY_CHANGED"
            else:
                decision, reason = "reuse", "DEPENDENCIES_UNCHANGED"
        decisions.append(
            {
                "case_id": record.case_id,
                "capability": record.capability,
                "decision": decision,
                "reason_code": reason,
                "evidence_id": record.evidence_id,
                "closure_digest": closure_digest(record.closure),
                "provenance_gap": reason == "PROVENANCE_GAP",
                "closure_flags": dict(record.closure_flags),
                "metadata": dict(record.metadata),
                "condition": dict(condition) if condition else None,
            }
        )
    counts = {kind: sum(1 for row in decisions if row["decision"] == kind) for kind in DECISIONS}
    return {
        "schema_version": 1,
        "decisions": decisions,
        "counts": counts,
        "deployment_integrity_checked": bool(deployment_integrity),
        "common_dependency_changes": common,
        "open_conditions": sorted(conditions),
        "new_observations": 0,
    }


def supersede(
    *, previous: ApplicabilityRecord, fixed: ApplicabilityRecord, defect_id: str, fix_revision: str
) -> dict[str, Any]:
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
    return {
        "case_id": previous.case_id,
        "supersedes": previous.evidence_id,
        "superseded_by": fixed.evidence_id,
        "defect_id": defect_id,
        "fix_revision": fix_revision,
        "assertions": list(fixed.assertions),
        "recorded_at": time.time(),
        "unresolved_failure_remains": False,
    }


def promotion_plan(
    *,
    capability: str,
    qualification_evidence: Sequence[str] = (),
    production_evidence: Sequence[str] = (),
    gate_ready: bool = False,
) -> dict:
    """Qualification and production promotion are separate; qualification never gates itself."""
    return {
        "capability": capability,
        "qualification_candidate": {
            "evidence": list(qualification_evidence),
            "requires": "reviewed fixture + first native receipt",
            "blocked_by_promotion": False,
        },
        "production_promotion": {
            "evidence": list(production_evidence),
            "gate_ready": bool(gate_ready),
            "requires": "capability gate + explicit operator approval",
        },
    }
