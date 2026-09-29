"""One verdict per case, one aggregate per profile (N01 / 07.A-B, D056).

The layer of a case says where it runs; the verdict says whether it is satisfied. A host-layer case
with valid, still-applicable evidence is fulfilled, and a host layer by itself never makes a profile
unready. ``missing_host_evidence_count`` counts only cases whose host evidence is actually missing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

VERDICTS = (
    "current_failed",
    "unresolved_conflict",
    "invalid_or_stale_evidence",
    "current_passed",
    "reusable_verified",
    "missing_host_evidence",
    "not_run_environment",
    "not_run_auth",
    "not_recorded",
)
SATISFIED_VERDICTS = ("current_passed", "reusable_verified")
HOST_LAYERS = ("windows_host", "md_fixture", "consumer")
OFFLINE_LAYERS = ("package", "offline_unit", "offline_integration")
DECISION_TO_VERDICT = {
    "reuse": "reusable_verified",
    "required_retest": "invalid_or_stale_evidence",
    "retest_group": "invalid_or_stale_evidence",
    "blocked": "not_run_environment",
    "not_run": "not_run_environment",
}


@dataclass(frozen=True)
class CaseVerdict:
    case_id: str
    layer: str
    verdict: str
    reason_code: str
    decision: str | None = None
    evidence_ids: tuple[str, ...] = ()
    provenance_gap: bool = False
    condition: Mapping[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "layer": self.layer,
            "verdict": self.verdict,
            "reason_code": self.reason_code,
            "decision": self.decision,
            "evidence_ids": list(self.evidence_ids),
            "provenance_gap": self.provenance_gap,
            "condition": dict(self.condition) if self.condition else None,
        }


@dataclass(frozen=True)
class GateReport:
    cases: Mapping[str, CaseVerdict]
    ready: bool
    counts: Mapping[str, int]
    profiles: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    residuals: tuple[Mapping[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "ready": self.ready,
            "counts": dict(self.counts),
            "cases": {case: verdict.as_dict() for case, verdict in sorted(self.cases.items())},
            "profiles": {name: dict(value) for name, value in sorted(self.profiles.items())},
            "residuals": [dict(row) for row in self.residuals],
        }


def _layer(case_catalog: Mapping[str, Any] | Sequence[Mapping[str, Any]], case_id: str) -> str:
    if isinstance(case_catalog, Mapping):
        entry = case_catalog.get(case_id) or {}
    else:
        entry = next((row for row in case_catalog if str(row.get("id")) == case_id), {})
    return str(entry.get("layer") or entry.get("level") or "unknown")


def _decisions(evidence_applicability: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not evidence_applicability:
        return {}
    rows = (
        evidence_applicability.get("decisions")
        if isinstance(evidence_applicability, Mapping)
        else None
    )
    return {str(row["case_id"]): dict(row) for row in (rows or [])}


def evaluate_gate(
    *,
    required_case_ids: Iterable[str],
    case_catalog: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    evidence_applicability: Mapping[str, Any] | None = None,
    current_run_results: Mapping[str, str] | None = None,
    selected_test_failures: Sequence[str] = (),
    contract_defects: Sequence[str] = (),
    environment: Mapping[str, str] | None = None,
    evidence_conflicts: Mapping[str, Sequence[str]] | None = None,
    profile_map: Mapping[str, Iterable[str]] | None = None,
) -> GateReport:
    """Compute the single verdict per required case, then the profile aggregate and residuals."""
    required = [str(case) for case in required_case_ids]
    if not required:
        raise ValueError("REQUIRED_CASE_IDS_EMPTY")
    results = {str(case): str(value) for case, value in (current_run_results or {}).items()}
    conflicts = {str(case): tuple(values) for case, values in (evidence_conflicts or {}).items()}
    env = dict(environment or {})
    decisions = _decisions(evidence_applicability)
    cases: dict[str, CaseVerdict] = {}
    for case_id in required:
        layer = _layer(case_catalog, case_id)
        decision_row = decisions.get(case_id)
        decision = decision_row.get("decision") if decision_row else None
        evidence_ids = ((decision_row or {}).get("evidence_id"),) if decision_row else ()
        evidence_ids = tuple(identifier for identifier in evidence_ids if identifier)
        condition = (decision_row or {}).get("condition")
        provenance_gap = bool((decision_row or {}).get("provenance_gap"))
        if results.get(case_id) == "failed":
            verdict, reason = "current_failed", "SELECTED_TEST_FAILED"
        elif conflicts.get(case_id):
            verdict, reason = "unresolved_conflict", "CONFLICTING_EVIDENCE"
        elif decision in ("required_retest", "retest_group"):
            verdict, reason = (
                "invalid_or_stale_evidence",
                (decision_row or {}).get("reason_code") or "RETEST_REQUIRED",
            )
        elif decision in ("blocked", "not_run"):
            verdict, reason = (
                "not_run_environment",
                (decision_row or {}).get("reason_code") or "CONDITION_OPEN",
            )
        elif results.get(case_id) == "passed":
            verdict, reason = "current_passed", "SELECTED_TEST_PASSED"
        elif decision == "reuse":
            verdict, reason = "reusable_verified", "REUSABLE_VERIFIED"
        elif layer in HOST_LAYERS:
            verdict = (
                "not_run_auth" if env.get("auth") == "unavailable" else "missing_host_evidence"
            )
            reason = "AUTH_UNAVAILABLE" if verdict == "not_run_auth" else "NO_HOST_EVIDENCE"
        elif env.get("host") == "unavailable":
            verdict, reason = "not_run_environment", "HOST_ENVIRONMENT_UNAVAILABLE"
        else:
            verdict, reason = "not_recorded", "NO_EVIDENCE_RECORDED"
        cases[case_id] = CaseVerdict(
            case_id=case_id,
            layer=layer,
            verdict=verdict,
            reason_code=str(reason),
            decision=decision,
            evidence_ids=evidence_ids,
            provenance_gap=provenance_gap,
            condition=condition,
        )

    counts = {name: sum(1 for row in cases.values() if row.verdict == name) for name in VERDICTS}
    counts["required_count"] = len(required)
    counts["satisfied_count"] = sum(
        1 for row in cases.values() if row.verdict in SATISFIED_VERDICTS
    )
    counts["host_case_count"] = sum(1 for row in cases.values() if row.layer in HOST_LAYERS)
    counts["missing_host_evidence_count"] = counts["missing_host_evidence"]
    counts["current_failure_count"] = counts["current_failed"]

    ready = (
        not selected_test_failures
        and not contract_defects
        and all(row.verdict in SATISFIED_VERDICTS for row in cases.values())
    )
    profiles: dict[str, dict[str, Any]] = {}
    for name, case_ids in dict(profile_map or {}).items():
        members = [cases[case] for case in case_ids if case in cases]
        profiles[name] = {
            "required_count": len(members),
            "satisfied_count": sum(1 for row in members if row.verdict in SATISFIED_VERDICTS),
            "host_case_count": sum(1 for row in members if row.layer in HOST_LAYERS),
            "missing_host_evidence_count": sum(
                1 for row in members if row.verdict == "missing_host_evidence"
            ),
            "not_satisfied": sorted(
                row.case_id for row in members if row.verdict not in SATISFIED_VERDICTS
            ),
            "ready": bool(members) and all(row.verdict in SATISFIED_VERDICTS for row in members),
        }
    residuals = tuple(
        {
            "case_id": row.case_id,
            "layer": row.layer,
            "verdict": row.verdict,
            "reason_code": row.reason_code,
        }
        for row in cases.values()
        if row.verdict not in SATISFIED_VERDICTS
    )
    return GateReport(
        cases=cases, ready=bool(ready), counts=counts, profiles=profiles, residuals=residuals
    )
