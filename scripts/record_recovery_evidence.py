"""Record the offline part of the R2 recovery cases with raw pytest logs.

Each case runs its dedicated test file(s) with the repository interpreter, keeps the raw output as
an artifact and hashes the test source, so a later reader can re-run the same command. The report
states its own ceiling: these are offline shapes of LR02/LR03/LR05/LR06/LR07 and a real named-mutex
observation for LR18. The live md_fixture versions stay host_required until a fenced kernel is
installed and an MD fixture session is available.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

CASES: dict[str, dict] = {
    "LR02": {
        "level": "offline_integration",
        "tests": [
            "tests/test_broker_recovery.py::test_empty_orphan_is_adopted_and_every_row_survives",
            "tests/test_broker_recovery.py::test_fenced_permit_absence_adopts_without_an_operator",
        ],
        "note": "orphan adoption keeps writer/request/journal bytes and retires the identity",
    },
    "LR03": {
        "level": "offline_integration",
        "tests": [
            "tests/test_fence.py::test_fence_authority_reads_the_broker_store",
            "tests/test_broker_ownership.py::test_stale_epoch_and_foreign_broker_permits_are_refused",
        ],
        "note": "stale epoch/foreign broker refused at the pre-native fence",
    },
    "LR05": {
        "level": "offline_integration",
        "tests": [
            "tests/test_broker_recovery.py::test_late_receipt_reconciles_without_native_replay"
        ],
        "note": "final receipt reconciled with a trigger that fails the test on replay",
    },
    "LR06": {
        "level": "offline_integration",
        "tests": [
            "tests/test_broker_recovery.py::test_effect_unresolved_keeps_the_original_and_blocks_mutation",
            "tests/test_broker_recovery.py::test_unfenced_unsettled_work_needs_an_operator_decision",
        ],
        "note": "native-start evidence keeps the original; marker absence alone never settles work",
    },
    "LR07": {
        "level": "offline_unit",
        "tests": [
            "tests/test_broker_recovery.py::test_outcome_classification_separates_value_and_document_failures"
        ],
        "note": "reviewed zero-effect getter decode failure stays a value failure",
    },
    "LR18": {
        "level": "windows_host_local_scope",
        "tests": [
            "tests/test_fence.py::test_guard_reports_abandoned_mutex_after_holder_dies",
            "tests/test_broker_ownership.py::test_trusted_needs_evidence_but_recovery_required_does_not",
        ],
        "note": "real abandoned named mutex; abandonment is reported and never treated as trust",
    },
}


def utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def fingerprint(path: Path) -> dict:
    return {
        "path": str(path.relative_to(REPO)),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def main() -> int:
    stamp = utc_stamp()
    out_dir = REPO / "artifacts" / "recovery-qualification" / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    interpreter = str(Path(sys.executable))
    report: dict = {
        "schema_version": 1,
        "generated_at": stamp,
        "interpreter": interpreter,
        "ceiling": (
            "offline shapes plus one real named-mutex observation; the live "
            "md_fixture versions of LR02/LR03/LR05/LR06/LR07 stay host_required"
        ),
        "cases": {},
    }
    failures = []
    for case_id, spec in CASES.items():
        command = [interpreter, "-m", "pytest", *spec["tests"], "-q"]
        completed = subprocess.run(command, cwd=REPO, capture_output=True, text=True)
        log = out_dir / f"{case_id}.log"
        log.write_text(completed.stdout + completed.stderr, encoding="utf-8")
        summary = [
            line
            for line in (completed.stdout + completed.stderr).splitlines()
            if line.strip().endswith(("passed",)) or " passed" in line
        ]
        entry = {
            "level": spec["level"],
            "command": command,
            "exit_code": completed.returncode,
            "summary": summary[-1].strip() if summary else "",
            "log": str(log.relative_to(REPO)),
            "note": spec["note"],
            "tests": [fingerprint(REPO / test.split("::")[0]) for test in spec["tests"]],
        }
        report["cases"][case_id] = entry
        if completed.returncode != 0:
            failures.append(case_id)
    report["failures"] = failures
    path = out_dir / "report.json"
    path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    # Only a clean run is mirrored into the repository; a failing run stays in artifacts/.
    mirror = None
    if not failures:
        mirror = REPO / "docs" / "verification" / f"recovery-qualification-{stamp}.json"
        mirror.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(
        json.dumps(
            {
                "report": str(path),
                "mirror": str(mirror) if mirror else None,
                "cases": {
                    case: report["cases"][case]["summary"] for case in sorted(report["cases"])
                },
                "failures": failures,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
