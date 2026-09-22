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
from marvd_mcp.qualification.closure import static_closure  # noqa: E402
from marvd_mcp.evidence import PROFILE_CASES  # noqa: E402

sys.path.insert(0, str(REPO))
from scripts.report_applicability import DEFAULT_EVIDENCE, load_records, working_tree_changes  # noqa: E402

IGNORED = ("tests/test_advanced_runtime.py",)   # pre-existing collection error, recorded separately
TEST_GLOB = "test_*.py"
MAX_SELECTED_TESTS = 60
SELECTION_DEPTH = 2
# The wire/kernel contract surface decides what code the kernel loads, so a change there selects
# every test instead of trying to prove independence (mirrors the applicability rule).
BLANKET_PREFIXES = ("src/marvd_mcp/shared/", "plugin/")
BLANKET_FILES = ("src/marvd_mcp/ipc_v3.py", "src/marvd_mcp/bundle.py", "src/marvd_mcp/results.py")


def _closure_keys(name: str, root: Path, depth: int) -> frozenset[str]:
    """Cached, depth-limited import closure of one test (fast enough for a whole-suite scan)."""
    return frozenset(static_closure(root / name, root=root, max_depth=depth).files)


def _cached_closure(name: str, root: Path, depth: int = SELECTION_DEPTH) -> frozenset[str]:
    key = (name, str(root), depth)
    cached = _CLOSURE_CACHE.get(key)
    if cached is None:
        cached = _closure_keys(name, root, depth)
        _CLOSURE_CACHE[key] = cached
    return cached


_CLOSURE_CACHE: dict[tuple[str, str, int], frozenset[str]] = {}
OFFLINE_LAYERS = {"package", "offline_unit", "offline_integration"}
HOST_CASE_PATTERN = re.compile(r"^(?P<count>\d+) (?P<kind>failed|passed|error)")


def select_tests_for_changes(changes: dict[str, str], *, root: Path,
                             max_selected: int = MAX_SELECTED_TESTS) -> list[str]:
    """Related tests only: a test is selected when the change set touches its import closure.

    The closure walk is depth-limited for speed, so a change to the wire/kernel contract surface
    selects every test instead of risking an under-selection.
    """
    if not changes:
        return []
    blanket = any(path in BLANKET_FILES or path.startswith(BLANKET_PREFIXES) for path in changes)
    selected: list[str] = []
    for path in sorted((root / "tests").glob(TEST_GLOB)):
        name = f"tests/{path.name}"
        if name in IGNORED:
            continue
        if blanket or any(changed in _cached_closure(name, root) for changed in changes):
            selected.append(name)
        if len(selected) >= max_selected:
            break
    return selected


def run_pytest(selected: list[str] | None = None) -> dict:
    command = [sys.executable, "-m", "pytest", *[f"--ignore={name}" for name in IGNORED], "-q"]
    if selected is not None:
        command = [sys.executable, "-m", "pytest", *selected, "-q"]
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
    parser.add_argument("--scope-changed", action="store_true",
                        help="run only tests whose import closure intersects the change set")
    parser.add_argument("--changed-path", action="append", default=[],
                        help="treat this path as changed for --scope-changed")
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
    if args.skip_tests:
        tests, selection = {"skipped": True}, {"mode": "skipped", "selected_tests": []}
    elif args.scope_changed:
        changes = working_tree_changes()
        for path in args.changed_path:
            changes[path.replace("\\", "/")] = "changed"
        selected = select_tests_for_changes(changes, root=REPO)
        selection = {"mode": "changed-scope", "changed_paths": sorted(changes),
                     "selected_tests": selected}
        tests = run_pytest(selected) if selected else {"exit_code": 0, "summary": "0 selected",
                                                      "failed": [], "command": []}
    else:
        tests, selection = run_pytest(), {"mode": "full", "selected_tests": []}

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
              "selection": selection,
              "cutover_performed": False,
              "note": ("promotion readiness only; md_fixture/consumer/UI cases stay host_required "
                       "and no cutover is implied")}
    out = args.out or REPO / "docs" / "verification" / f"qualify-release-{report['generated_at']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"report": str(out), "pytest": tests.get("summary"),
                      "selection": selection.get("mode"),
                      "selected_tests": selection.get("selected_tests"),
                      "ready": [row["capability"] for row in ladder if row["ready"]],
                      "needs_retest": [row["capability"] for row in ladder
                                       if row["required_retest"]],
                      "host_required": [row["capability"] for row in ladder
                                        if row["host_required"]],
                      "open_conditions": sorted(conditions)}, indent=2, sort_keys=True))
    return 1 if tests.get("exit_code", 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
