"""What actually ran, as a value object (M00 / RW-001..RW-004, D21, D22).

A gate verdict is not a wish. ExecutionEvidence separates four facts the previous ladder
conflated: whether a layer was executed at all, what the runner returned, whether the selection ran
to completion, and which per-case assertions were measured. run=False and skips therefore produce
NOT_RUN with executed=False and a None return code - never a zero that reads like a pass. A layer
that is unavailable for a real external reason is recorded with its exact scoped status; a layer
whose runner exists but was not executed is NOT_RUN.

Case fulfilment is derived from assertions that name the case. A suite that merely exits 0 does not
fulfil a case it never asserted, so an unmapped success is reported as a suite result with zero
claimed cases (RW-003).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

LAYERS = ("code", "offline", "host", "consumer")
STATUSES = (
    "passed",
    "failed",
    "NOT_RUN",
    "NOT_RUN_ENVIRONMENT",
    "NOT_RUN_AUTH",
    "NOT_RUN_PROTECTED_STATE",
    "INCONCLUSIVE",
)
SCOPED_STATUSES = ("NOT_RUN_ENVIRONMENT", "NOT_RUN_AUTH", "NOT_RUN_PROTECTED_STATE")
NOT_RUN_STATUSES = ("NOT_RUN", *SCOPED_STATUSES)
CASE_VERDICTS = ("passed", "failed", "not_run", "scoped", "inconclusive")
#: Origins stay explicit so a scripted transport can never be read as a native execution.
ORIGINS = (
    "pytest_suite",
    "code_static",
    "scripted_runner",
    "host_runner",
    "consumer_runner",
    "dry_run",
    "not_selected",
    "recorded_replay",
    "mixed",
)


@dataclass(frozen=True)
class AssertionResult:
    """One measured expectation. case_id is what makes it an acceptance claim."""

    name: str
    passed: bool
    case_id: str | None = None
    expected: Any = None
    actual: Any = None
    detail: str | None = None

    def __post_init__(self) -> None:
        if type(self.passed) is not bool:
            raise ValueError("ASSERTION_PASSED_NOT_BOOL")

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": bool(self.passed),
            "case_id": self.case_id,
            "expected": self.expected,
            "actual": self.actual,
            "detail": self.detail,
        }


def to_assertion(value: Any) -> AssertionResult:
    if isinstance(value, AssertionResult):
        return value
    if isinstance(value, Mapping):
        return AssertionResult(
            name=str(value.get("name") or "unnamed"),
            passed=value.get("passed"),
            case_id=(str(value["case_id"]) if value.get("case_id") else None),
            expected=value.get("expected"),
            actual=value.get("actual"),
            detail=value.get("detail"),
        )
    raise ValueError("ASSERTION_INVALID")


@dataclass(frozen=True)
class ExecutionEvidence:
    """The measured outcome of one layer run. Construct it, never infer it from an exit code."""

    layer: str
    origin: str
    executed: bool
    returncode: int | None = None
    selection_complete: bool = False
    assertions: tuple[AssertionResult, ...] = ()
    command: str | None = None
    case_ids: tuple[str, ...] = ()
    run_id: str | None = None
    reason_code: str | None = None
    note: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    execution_origin: str | None = None
    native_executed_now: bool = False
    observed_run_id: str | None = None
    replay_run_id: str | None = None
    provenance: tuple[Mapping[str, Any], ...] = ()

    def __post_init__(self) -> None:
        if type(self.native_executed_now) is not bool:
            raise ValueError("NATIVE_EXECUTED_NOW_NOT_BOOL")
        if self.execution_origin == "recorded_replay" and self.native_executed_now:
            raise ValueError("REPLAY_CANNOT_BE_LIVE")
        if self.origin == "recorded_replay" and (
            self.native_executed_now
            or self.execution_origin != "recorded_replay"
            or not self.observed_run_id
            or not self.replay_run_id
        ):
            raise ValueError("RECORDED_REPLAY_IDENTITY_INVALID")
        if self.layer not in LAYERS:
            raise ValueError("EVIDENCE_LAYER_INVALID")
        if self.origin not in ORIGINS:
            raise ValueError("EVIDENCE_ORIGIN_INVALID")
        object.__setattr__(
            self, "assertions", tuple(to_assertion(item) for item in self.assertions)
        )
        object.__setattr__(self, "case_ids", tuple(str(item) for item in self.case_ids))
        if self.executed:
            if self.returncode is None:
                raise ValueError("EXECUTED_REQUIRES_RETURNCODE")
            if self.reason_code in SCOPED_STATUSES:
                raise ValueError("EXECUTED_LAYER_CANNOT_BE_SCOPED")
        else:
            if self.returncode is not None:
                # The whole point: a layer that did not run has no exit status to point at.
                raise ValueError("NOT_EXECUTED_REQUIRES_NULL_RETURNCODE")
            if self.assertions:
                raise ValueError("NOT_EXECUTED_CANNOT_CARRY_ASSERTIONS")
            if not self.reason_code:
                raise ValueError("NOT_EXECUTED_REQUIRES_REASON")

    @property
    def status(self) -> str:
        """The single status of this layer run, derived only from what was measured."""
        if not self.executed:
            return self.reason_code if self.reason_code in NOT_RUN_STATUSES else "NOT_RUN"
        if self.returncode != 0:
            return "failed"
        if not self.assertions or not self.selection_complete:
            return "INCONCLUSIVE"
        if any(not item.passed for item in self.assertions):
            return "failed"
        return "passed"

    @property
    def case_verdicts(self) -> dict[str, str]:
        """Per-case verdicts from assertions that name the case (no suite-level invention)."""
        verdicts: dict[str, str] = {}
        for item in self.assertions:
            if not item.case_id:
                continue
            verdicts[item.case_id] = "passed" if item.passed else "failed"
        if not self.executed:
            for case_id in self.case_ids:
                verdicts.setdefault(
                    case_id, "scoped" if self.status in SCOPED_STATUSES else "not_run"
                )
        return verdicts

    @property
    def unverified_case_ids(self) -> tuple[str, ...]:
        """Cases this layer names but did not measure with its own assertion."""
        measured = {item.case_id for item in self.assertions if item.case_id}
        return tuple(case for case in self.case_ids if case not in measured)

    @property
    def suite_only(self) -> bool:
        """True when the layer reports a run whose cases were never asserted individually."""
        return bool(self.executed) and not any(item.case_id for item in self.assertions)

    def as_dict(self) -> dict[str, Any]:
        return {
            "layer": self.layer,
            "origin": self.origin,
            "status": self.status,
            "executed": bool(self.executed),
            "returncode": self.returncode,
            "selection_complete": bool(self.selection_complete),
            "assertion_count": len(self.assertions),
            "assertions": [item.as_dict() for item in self.assertions],
            "case_ids": list(self.case_ids),
            "unverified_case_ids": list(self.unverified_case_ids),
            "suite_only": self.suite_only,
            "run_id": self.run_id,
            "reason_code": self.reason_code,
            "command": self.command,
            "note": self.note,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "execution_origin": self.execution_origin,
            "native_executed_now": self.native_executed_now,
            "observed_run_id": self.observed_run_id,
            "replay_run_id": self.replay_run_id,
            "provenance": [dict(item) for item in self.provenance],
        }


def not_selected(
    layer: str, *, run_id: str | None = None, reason: str = "PHASE_NOT_SELECTED"
) -> ExecutionEvidence:
    """A layer the caller did not select: recorded, not executed, with a null return code."""
    return ExecutionEvidence(
        layer=layer, origin="not_selected", executed=False, run_id=run_id, reason_code=reason
    )


def scoped(
    layer: str,
    status: str,
    *,
    reason_code: str | None = None,
    origin: str = "not_selected",
    case_ids: Iterable[str] = (),
    run_id: str | None = None,
    note: str | None = None,
) -> ExecutionEvidence:
    """A real external condition was observed; only the named cases are left unexecuted."""
    if status not in SCOPED_STATUSES:
        raise ValueError("SCOPED_STATUS_INVALID")
    return ExecutionEvidence(
        layer=layer,
        origin=origin,
        executed=False,
        case_ids=tuple(case_ids),
        run_id=run_id,
        reason_code=status,
        note=note or reason_code or status,
    )


def _merged_provenance(values):
    rows = tuple(
        dict(row)
        for value in values
        for row in (
            value.provenance
            or (
                {
                    "origin": value.origin,
                    "execution_origin": value.execution_origin,
                    "native_executed_now": value.native_executed_now,
                    "run_id": value.run_id,
                    "observed_run_id": value.observed_run_id,
                    "replay_run_id": value.replay_run_id,
                },
            )
        )
    )

    def shared(key):
        first = rows[0].get(key)
        return first if all(r.get(key) == first for r in rows) else None

    origins = {r.get("execution_origin") for r in rows}
    return dict(
        provenance=rows,
        execution_origin=next(iter(origins)) if len(origins) == 1 else "mixed",
        native_executed_now=all(
            r.get("native_executed_now") is True and r.get("execution_origin") == "live"
            for r in rows
        ),
        observed_run_id=shared("observed_run_id"),
        replay_run_id=shared("replay_run_id"),
    )


def merge_evidence(records: Iterable[ExecutionEvidence]) -> ExecutionEvidence:
    """Fold the phases of one layer into a single record without upgrading any fact.

    Executed evidence wins over a scoped outcome; several executed records must all have passed and
    must agree on selection completeness. A conflict stays failed so a later quiet phase cannot
    mask an earlier failure.
    """
    values = list(records)
    if not values:
        raise ValueError("MERGE_REQUIRES_EVIDENCE")
    if len({item.layer for item in values}) != 1:
        raise ValueError("MERGE_LAYER_MISMATCH")
    executed = [item for item in values if item.executed]
    if not executed:
        statuses = {item.reason_code for item in values}
        status = next((code for code in statuses if code in SCOPED_STATUSES), "NOT_RUN")
        cases = tuple(sorted({case for item in values for case in item.case_ids}))
        return ExecutionEvidence(
            layer=values[0].layer,
            origin="mixed" if len(values) > 1 else values[0].origin,
            executed=False,
            reason_code=status,
            case_ids=cases,
            run_id=values[0].run_id,
            note="; ".join(sorted({item.note or item.reason_code or "not_run" for item in values})),
            **_merged_provenance(values),
        )
    failed = any(item.returncode != 0 for item in executed) or any(
        not item.passed for row in executed for item in row.assertions
    )
    return ExecutionEvidence(
        layer=executed[0].layer,
        origin=(executed[0].origin if len({item.origin for item in executed}) == 1 else "mixed"),
        executed=True,
        **_merged_provenance(values),
        returncode=1 if failed else 0,
        selection_complete=all(item.selection_complete for item in executed),
        assertions=tuple(item for row in executed for item in row.assertions),
        command=next((item.command for item in executed if item.command), None),
        case_ids=tuple(sorted({case for item in executed for case in item.case_ids})),
        run_id=executed[0].run_id,
        note="; ".join(sorted({item.note for item in executed if item.note})) or None,
        started_at=next((item.started_at for item in executed if item.started_at), None),
        finished_at=next(
            (item.finished_at for item in reversed(executed) if item.finished_at), None
        ),
    )


def case_summary(
    gates: Mapping[str, ExecutionEvidence], case_catalog: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """Per-case verdicts from the gates' own evidence, with unmapped cases left unclaimed."""
    verdicts: dict[str, dict[str, Any]] = {}
    for case in case_catalog:
        case_id = str(case["id"])
        row: dict[str, Any] = {
            "verdict": "not_run",
            "level": case.get("level"),
            "task": case.get("task"),
            "gate": None,
            "reason_code": "NO_EVIDENCE_RECORDED",
            "assertion": None,
        }
        for gate, evidence in gates.items():
            measured = evidence.case_verdicts
            if case_id in measured:
                row.update(
                    {
                        "verdict": measured[case_id],
                        "gate": gate,
                        "assertion": next(
                            (item.name for item in evidence.assertions if item.case_id == case_id),
                            None,
                        ),
                        "reason_code": None,
                    }
                )
                break
        else:
            # A case a layer named but did not measure keeps that layer's own reason, so the
            # ledger says "native not run because the host is not ours" instead of "no evidence".
            for gate, evidence in gates.items():
                if case_id in evidence.case_ids:
                    row.update(
                        {"gate": gate, "reason_code": evidence.reason_code or "NO_CASE_ASSERTION"}
                    )
                    break
        verdicts[case_id] = row
    passed = sorted(case for case, row in verdicts.items() if row["verdict"] == "passed")
    failed = sorted(case for case, row in verdicts.items() if row["verdict"] == "failed")
    scoped_cases = sorted(case for case, row in verdicts.items() if row["verdict"] == "scoped")
    return {
        "cases": verdicts,
        "passed": passed,
        "failed": failed,
        "scoped": scoped_cases,
        "passed_count": len(passed),
        "failed_count": len(failed),
        "scoped_count": len(scoped_cases),
        "not_run_count": len(verdicts) - len(passed) - len(failed) - len(scoped_cases),
        "qualification_complete": bool(verdicts) and len(passed) == len(verdicts),
    }
