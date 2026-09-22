"""Qualify the supported environment and report the promotion ladder honestly (R7).

It runs the offline/windows_host test subset once, judges the stored evidence against the current
working tree (reuse / retest / blocked, using the blocker registry), and reports per capability
group whether promotion is supported right now. Cases whose layer needs an MD fixture, a consumer
tool or a UI session stay ``host_required`` and are listed as residuals - this script never turns
them into a pass, and it never claims a cutover.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.observation import ConditionRegistry  # noqa: E402
from marvd_mcp.qualification import (aggregate_gate, capability_group_for_level,  # noqa: E402
                                     evaluate_applicability, load_legacy_catalog)
from marvd_mcp.evidence import PROFILE_CASES  # noqa: E402

sys.path.insert(0, str(REPO))
from scripts.report_applicability import DEFAULT_EVIDENCE, load_records, working_tree_changes  # noqa: E402

IGNORED = ("tests/test_advanced_runtime.py",)   # pre-existing collection error, recorded separately
OFFLINE_LAYERS = {"package", "offline_unit", "offline_integration"}
HOST_CASE_PATTERN = re.compile(r"^(?P<count>\d+) (?P<kind>failed|passed|error)")


def run_pytest() -> dict:
    command = [sys.executable, "-m", "pytest", *[f"--ignore={name}" for name in IGNORED], "-q"]
    completed = subprocess.run(command, cwd=REPO, capture_output=True, text=True)
    tail = [line.strip() for line in (completed.stdout + completed.stderr).splitlines() if line.strip()]
    summary = tail[-1] if tail else ""
    failed = sorted(set(re.findall(r"^FAILED ([\w/.:]+)", completed.stdout + completed.stderr,
                                   flags=re.MULTILINE)))
    return {"command": command, "exit_code": completed.returncode, "summary": summary,
            "failed": failed}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--conditions", type=Path,
                        default=REPO / "artifacts" / "host-fixtures"
                        / "condition-registry-20260922.json")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    python = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    cases = load_legacy_catalog(REPO / "src/marvd_mcp/data/work_order_acceptance_cases.json")
    registry = args.conditions if args.conditions.is_file() else None
    conditions = ConditionRegistry(registry).case_conditions() if registry else {}
    records = load_records(args.evidence_dir) if args.evidence_dir.is_dir() else []
    applicability = evaluate_applicability(records, changes=working_tree_changes(),
                                           conditions=conditions)
    gate = aggregate_gate(applicability["decisions"])
    tests = {"skipped": True} if args.skip_tests else run_pytest()

    level_of = {str(case["id"]): str(case.get("level", "")) for case in cases}
    decisions = {row["case_id"]: row["decision"] for row in applicability["decisions"]}
    profiles = dict(PROFILE_CASES)
    profiles["package"] = {str(case["id"]) for case in cases
                           if str(case.get("level")) == "package"}
    groups: dict[str, dict] = {}
    for profile, required in sorted(profiles.items()):
        bucket = {"cases": len(required), "host_required": 0, "evidence_ready": 0,
                  "required_retest": 0, "blocked": 0, "not_run": 0, "not_recorded": 0,
                  "ready": False}
        for case_id in sorted(required):
            if level_of.get(case_id) not in OFFLINE_LAYERS:
                bucket["host_required"] += 1
            decision = decisions.get(case_id)
            if decision == "reuse":
                bucket["evidence_ready"] += 1
            elif decision == "required_retest":
                bucket["required_retest"] += 1
            elif decision == "blocked":
                bucket["blocked"] += 1
            elif decision == "not_run":
                bucket["not_run"] += 1
            else:
                bucket["not_recorded"] += 1
        # A group is promotable only when every required case still has applicable evidence and no
        # case of that group needs a host session, a retest or an unresolved condition.
        bucket["ready"] = bool(bucket["evidence_ready"] == bucket["cases"]
                               and not bucket["required_retest"] and not bucket["not_run"]
                               and not bucket["host_required"])
        groups[profile] = bucket

    ladder = [{"capability": group, "ready": bucket["ready"],
               "evidence_ready": bucket["evidence_ready"],
               "required_retest": bucket["required_retest"], "blocked": bucket["blocked"],
               "not_run": bucket["not_run"],
               "host_required": bucket["host_required"]}
              for group, bucket in sorted(groups.items())]
    report = {"schema_version": 1, "python": python, "generated_at": datetime.now(UTC)
              .strftime("%Y%m%dT%H%M%SZ"), "tests": tests, "applicability_counts":
              applicability["counts"], "groups": groups, "ladder": ladder,
              "open_conditions": sorted(conditions), "ignored_tests": list(IGNORED),
              "cutover_performed": False,
              "note": ("promotion readiness only; md_fixture/consumer/UI cases stay host_required "
                       "and no cutover is implied")}
    out = args.out or REPO / "docs" / "verification" / f"qualify-release-{report['generated_at']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"report": str(out), "pytest": tests.get("summary"),
                      "ready": [row["capability"] for row in ladder if row["ready"]],
                      "needs_retest": [row["capability"] for row in ladder
                                       if row["required_retest"]],
                      "host_required": [row["capability"] for row in ladder
                                        if row["host_required"]],
                      "open_conditions": sorted(conditions)}, indent=2, sort_keys=True))
    return 1 if tests.get("exit_code", 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
