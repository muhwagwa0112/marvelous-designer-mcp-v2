"""Native case evidence from a real host run (M07: RW-044, RW-049..RW-052).

The host operation itself is a long, log-heavy, side-effecting run against a real Marvelous
Designer process, so it leaves one machine-readable record behind: which candidate-host was
acquired (launch receipt matched against the OS observation), what fixture was built, and the
per-case outcome with the receipts behind it. This module reads that record and turns it into the
assertions the qualification ledger stores - it never invents a verdict. A case the record does not
contain stays unclaimed, and a record that claims a pass without pointing at evidence is refused.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .execution_evidence import AssertionResult

REPO = Path(__file__).resolve().parents[3]
DEFAULT_RUN_PATH = REPO / "artifacts" / "md-mcp-remaining-20260923" / "native" / "native-run.json"
NATIVE_CASES = ("RW-044", "RW-049", "RW-050", "RW-051", "RW-052")
REQUIRED_CASE_FIELDS = ("case_id", "passed", "expected", "actual")


class NativeRunInvalid(ValueError):
    """The recorded native run cannot be used as evidence as written."""


def load_native_run(path: str | Path | None = None) -> dict[str, Any] | None:
    """Read the recorded native run, or None when this host has not produced one."""
    source = Path(path) if path is not None else DEFAULT_RUN_PATH
    if not source.is_file():
        return None
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("cases"), list):
        raise NativeRunInvalid("NATIVE_RUN_INVALID")
    for row in payload["cases"]:
        if not isinstance(row, Mapping) or any(field not in row for field in REQUIRED_CASE_FIELDS):
            raise NativeRunInvalid("NATIVE_RUN_CASE_INVALID")
    payload["path"] = str(source)
    return payload


def recorded_cases(payload: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {str(row["case_id"]): row for row in payload.get("cases") or ()}


def native_case_runner(*, case_id: str, selection: Mapping[str, Any] | None = None,
                       options: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """One case outcome from the recorded native run, refused when it has no evidence."""
    options = dict(options or {})
    payload = load_native_run(options.get("native_run_path"))
    if payload is None:
        raise NativeRunInvalid("NATIVE_RUN_MISSING")
    row = recorded_cases(payload).get(str(case_id))
    if row is None:
        raise NativeRunInvalid("NATIVE_CASE_NOT_RECORDED:" + str(case_id))
    evidence = [str(item) for item in row.get("evidence") or ()]
    passed = bool(row.get("passed"))
    if passed and not evidence:
        # A pass without a receipt behind it is exactly the failure mode this work order fixes.
        raise NativeRunInvalid("NATIVE_PASS_WITHOUT_EVIDENCE:" + str(case_id))
    return {"name": str(row.get("name") or case_id), "passed": passed,
            "expected": row.get("expected"), "actual": row.get("actual"),
            "detail": json.dumps({"run_id": payload.get("run_id"),
                                  "evidence": evidence,
                                  "limits": row.get("limits"),
                                  "host": (payload.get("host") or {}).get("pid")},
                                 sort_keys=True)[:1500]}


def native_run_summary(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The facts a reader needs to audit the run without re-reading every receipt."""
    host = dict(payload.get("host") or {})
    cases = recorded_cases(payload)
    return {"path": payload.get("path"), "run_id": payload.get("run_id"),
            "started_at": payload.get("started_at"), "finished_at": payload.get("finished_at"),
            "md_executable": host.get("md_executable"), "md_exe_sha256": host.get("exe_sha256")
            or host.get("md_exe_sha256"), "pid": host.get("pid"),
            "owned": host.get("owned"), "launch_receipt_path": host.get("launch_receipt_path"),
            "candidate": dict(payload.get("candidate") or {}),
            "fixture": dict(payload.get("fixture") or {}),
            "cases": {case: {"passed": bool(row.get("passed")),
                             "evidence": list(row.get("evidence") or ())}
                      for case, row in sorted(cases.items())},
            "limits": list(payload.get("limits") or ()),
            "native_calls": payload.get("native_calls")}


def assertions_from_native_run(payload: Mapping[str, Any],
                               case_ids: Mapping[str, Any] | None = None
                               ) -> tuple[AssertionResult, ...]:
    """Assertions for the cases the record contains; the rest stay unclaimed."""
    wanted = set(case_ids or NATIVE_CASES)
    rows = recorded_cases(payload)
    assertions: list[AssertionResult] = []
    for case_id in sorted(wanted):
        row = rows.get(case_id)
        if row is None:
            continue
        evidence = [str(item) for item in row.get("evidence") or ()]
        passed = bool(row.get("passed")) and bool(evidence)
        assertions.append(AssertionResult(
            name=str(row.get("name") or case_id), passed=passed, case_id=case_id,
            expected=row.get("expected"), actual=row.get("actual"),
            detail=json.dumps({"run_id": payload.get("run_id"), "evidence": evidence,
                               "limits": row.get("limits")}, sort_keys=True)[:1500]))
    return tuple(assertions)
