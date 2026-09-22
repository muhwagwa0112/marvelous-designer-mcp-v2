"""Report which stored evidence records still apply to a candidate change set (R4).

It reads the signed evidence already on disk (never modifying it), turns each record's hashed
test/log artifacts into a dependency closure, and answers "reuse or retest" per case. Descriptive
text is carried as metadata only. Nothing is re-signed and no observation is created.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.qualification import (ApplicabilityRecord, aggregate_gate, evaluate_applicability,  # noqa: E402
                                     capability_group_for_level)
from marvd_mcp.observation import ConditionRegistry  # noqa: E402
from marvd_mcp.qualification.closure import closure_for_tests, merge_closures  # noqa: E402

DEFAULT_EVIDENCE = (Path(r"C:\Users\lufth\AppData\Local\MarvD\MCP"
                         r"\v3-workorder-sewing-live-resume-2\states"
                         r"\64580abe-6013-486a-88c6-adf27a2e8739\v3\evidence"))


def utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def relative(path: str) -> str:
    candidate = Path(path)
    try:
        return str(candidate.resolve().relative_to(REPO)).replace("\\", "/")
    except (ValueError, OSError):
        return str(candidate).replace("\\", "/")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def working_tree_changes() -> dict[str, str]:
    """Uncommitted paths and their current digests (the candidate under review)."""
    completed = subprocess.run(["git", "status", "--porcelain=v1"], cwd=REPO, capture_output=True,
                               text=True)
    changes: dict[str, str] = {}
    for line in completed.stdout.splitlines():
        path = line[3:].strip().strip('"')
        if not path:
            continue
        candidate = REPO / path
        changes[path] = digest(candidate) if candidate.is_file() else "deleted"
    return changes


def load_records(evidence_dir: Path) -> list[ApplicabilityRecord]:
    records: list[ApplicabilityRecord] = []
    for path in sorted(evidence_dir.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        recorded = {relative(artifact["path"]): artifact["sha256"]
                   for artifact in payload.get("artifacts") or []
                   if isinstance(artifact, dict) and "path" in artifact and "sha256" in artifact}
        # Legacy records hash the test and its log only. Merging the *current* static import closure
        # lets a changed source module invalidate them, without pretending to know their tree.
        observed = closure_for_tests([name for name in recorded if name.startswith("tests/")],
                                     root=REPO)
        closure = merge_closures(recorded, observed)
        if observed.truncated:
            closure["__closure_truncated__"] = "true"
        key = payload.get("key") or {}
        cases = payload.get("case_ids") or []
        layer = str(payload.get("layer") or "offline_unit")
        for case_id in cases:
            records.append(ApplicabilityRecord(
                case_id=str(case_id), capability=capability_group_for_level(layer),
                evidence_id=str(payload.get("id")), evidence_sha256=hashlib.sha256(
                    path.read_bytes()).hexdigest(),
                test_id=next((name for name in closure if name.startswith("tests/")), "unknown"),
                test_revision=next((value for name, value in closure.items()
                                    if name.startswith("tests/")), "unknown"),
                assertions=tuple(str(row.get("name")) for row in payload.get("assertions") or []),
                closure=closure, fixture=key.get("fixture") if isinstance(key, dict) else None,
                evaluator="pytest", build=str(payload.get("native_axes") or "")))
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--changed-path", action="append", default=[],
                        help="treat this path as changed (digest taken from the working tree)")
    parser.add_argument("--changed-since", default=None,
                        help="git revision; every path changed since it becomes part of the change "
                             "set with its current digest")
    parser.add_argument("--assume-changed", action="append", default=[],
                        help="hypothetical candidate change (no file is modified); used to show how "
                             "a closure decides retest versus blanket invalidation")
    parser.add_argument("--conditions", type=Path,
                        default=REPO / "artifacts" / "host-fixtures"
                        / "condition-registry-20260922.json",
                        help="observation-condition registry; open conditions keep a case not_run")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    records = load_records(args.evidence_dir)
    changes = working_tree_changes()
    if args.changed_since:
        diff = subprocess.run(["git", "diff", "--name-only", args.changed_since, "--"], cwd=REPO,
                              capture_output=True, text=True)
        if diff.returncode != 0:
            print(json.dumps({"error": diff.stderr.strip() or "GIT_DIFF_FAILED"}))
            return 2
        for name in diff.stdout.splitlines():
            name = name.strip()
            if not name:
                continue
            candidate = REPO / name
            changes[name] = digest(candidate) if candidate.is_file() else "deleted"
    for path in args.changed_path:
        candidate = REPO / path
        changes[path.replace("\\", "/")] = digest(candidate) if candidate.is_file() else "changed"
    for path in args.assume_changed:
        changes[path.replace("\\", "/")] = "assumed-change"
    registry = args.conditions if args.conditions and args.conditions.is_file() else None
    conditions = ConditionRegistry(registry).case_conditions() if registry else {}
    report = evaluate_applicability(records, changes=changes, conditions=conditions)
    report["evidence_dir"] = str(args.evidence_dir)
    report["records"] = len(records)
    report["changed_paths"] = sorted(changes)
    report["conditions"] = conditions
    report["condition_registry"] = str(registry) if registry else None
    report["gate"] = aggregate_gate(report["decisions"])
    report["generated_at"] = utc_stamp()
    out = args.out or REPO / "artifacts" / "applicability" / f"report-{report['generated_at']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"records": len(records), "counts": report["counts"],
                      "changed_paths": report["changed_paths"], "gate": report["gate"],
                      "report": str(out)}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
