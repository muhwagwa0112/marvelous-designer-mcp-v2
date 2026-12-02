"""Qualification gate and related-test execution for CDWO-20260922-r1 (N01 / 07).

The work order's corrections are all visible here: the change set is the documented union
(``startSHA...HEAD`` + staged + unstaged + untracked + explicit paths), test selection has no
semantic cut-off (everything selected is executed in ``execution_batch_size`` physical batches whose
union is checked), collection errors are surfaced instead of ignored, and readiness comes from
``evaluate_gate`` where a host layer with valid evidence is fulfilled and only missing host evidence
counts against the profile. Nothing here modifies or re-signs stored evidence.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.evidence import PROFILE_CASES  # noqa: E402
from marvd_mcp.observation import ConditionRegistry  # noqa: E402
from marvd_mcp.qualification import (  # noqa: E402
    evaluate_applicability,
    evaluate_gate,
    load_legacy_catalog,
)
from marvd_mcp.qualification.closure import (  # noqa: E402
    ClosureCache,
)
from marvd_mcp.workorder.policy import defaults  # noqa: E402

sys.path.insert(0, str(REPO))
from scripts.report_applicability import (  # noqa: E402
    DEFAULT_EVIDENCE,
    load_case_tests,
    load_records,
)

IMPLEMENTATION_START_SHA = "228a3a26272d46e2729875b3202eb9f8222e0587"
TEST_GLOB = "test_*.py"
BLANKET_PREFIXES = ("src/marvd_mcp/shared/", "plugin/")
BLANKET_FILES = ("src/marvd_mcp/ipc_v3.py", "src/marvd_mcp/bundle.py", "src/marvd_mcp/results.py")
_DEFAULTS = defaults()
BATCH_SIZE = int(_DEFAULTS["test_execution_batch_size"])
BATCH_TIMEOUT_SECONDS = int(_DEFAULTS["unit_batch_timeout_seconds"])
LR_CASE_LEVEL = "offline_integration"


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True).stdout


def compute_candidate_changes(
    *,
    implementation_start_sha: str = IMPLEMENTATION_START_SHA,
    root: Path = REPO,
    explicit_paths: list[str] | tuple[str, ...] = (),
) -> dict[str, str]:
    """The documented change union; a clean worktree does not mean "no feature changes"."""

    def digest(name: str) -> str:
        candidate = Path(root) / name
        if candidate.is_file():
            import hashlib

            return hashlib.sha256(candidate.read_bytes()).hexdigest()
        return "deleted"

    names: set[str] = set()
    for command in (
        ("diff", "--name-only", f"{implementation_start_sha}...HEAD", "--"),
        ("diff", "--name-only", "--"),
        ("diff", "--cached", "--name-only", "--"),
        ("ls-files", "--others", "--exclude-standard"),
    ):
        names.update(line.strip() for line in _git(*command).splitlines() if line.strip())
    names.update(path.replace("\\", "/") for path in explicit_paths if path)
    return {name: digest(name) for name in sorted(names)}


def select_tests_for_changes(
    changes: dict[str, str], *, root: Path = REPO, cache: ClosureCache | None = None
) -> list[str]:
    """Every related test: no semantic cut-off, and incomplete closures select the group."""
    if not changes:
        return []
    blanket = any(path in BLANKET_FILES or path.startswith(BLANKET_PREFIXES) for path in changes)
    selected: list[str] = []
    closure_cache = cache or ClosureCache()
    for path in sorted((root / "tests").glob(TEST_GLOB)):
        name = f"tests/{path.name}"
        closure = closure_cache.get(path, root)
        if blanket or closure.incomplete:
            selected.append(name)
            continue
        if any(changed in closure.files for changed in changes):
            selected.append(name)
    return selected


def execution_batches(selected: list[str], *, batch_size: int = BATCH_SIZE) -> list[list[str]]:
    if batch_size < 1:
        raise ValueError("BATCH_SIZE_INVALID")
    return [selected[index : index + batch_size] for index in range(0, len(selected), batch_size)]


def batched_union(batches: list[list[str]]) -> list[str]:
    return [name for batch in batches for name in batch]


def collection_smoke(*, timeout: int = BATCH_TIMEOUT_SECONDS) -> dict:
    """Collect the whole suite so a broken module is an error, never a silent skip."""
    command = [sys.executable, "-m", "pytest", "--collect-only", "-q"]
    try:
        completed = subprocess.run(
            command, cwd=REPO, capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return {
            "command": command,
            "exit_code": None,
            "reason_code": "COLLECTION_TIMEOUT",
            "errors": ["COLLECTION_TIMEOUT"],
        }
    output = completed.stdout + completed.stderr
    errors = sorted(set(re.findall(r"^ERROR ([\w/.:]+)", output, flags=re.MULTILINE)))
    return {
        "command": command,
        "exit_code": completed.returncode,
        "errors": errors,
        "collected_nodes": {
            line.split("::", 1)[0].replace("\\", "/") + "::" + line.split("::", 1)[1]
            for line in completed.stdout.splitlines()
            if re.match(r"^tests[/\\]test_[^/\\]+\.py::", line)
        },
        "reason_code": None if completed.returncode == 0 else "COLLECTION_ERROR",
        "tail": output.strip().splitlines()[-5:],
    }


def junit_outcomes(path: Path, batch: list[str]) -> tuple[dict[str, set[str]], set[str], list[str]]:
    """Attribute observed test cases to selected files using pytest's JUnit file attribute."""
    outcomes: dict[str, set[str]] = {}
    nodes = set()
    failures: list[str] = []
    for case in ET.parse(path).iter("testcase"):
        name = (case.get("file") or "").replace("\\", "/")
        if name not in batch:
            raise ValueError(f"UNATTRIBUTED_TESTCASE:{case.get('name')}")
        module = name[:-3].replace("/", ".")
        classname = case.get("classname", "")
        owner = classname.removeprefix(module).strip(".").replace(".", "::")
        node = "::".join(part for part in (name, owner, case.get("name")) if part)
        nodes.add(node)
        if case.find("failure") is not None or case.find("error") is not None:
            state = "failed"
            failures.append(node)
        elif case.find("skipped") is not None:
            state = "skipped"
        else:
            state = "passed"
        outcomes.setdefault(name, set()).add(state)
    return outcomes, nodes, failures


def run_batches(
    batches: list[list[str]],
    *,
    collected_nodes: set[str],
    timeout: int = BATCH_TIMEOUT_SECONDS,
    artifacts_dir: Path | None = None,
) -> dict:
    results = []
    executed, passed, failed = set(), set(), set()
    defects = []
    if artifacts_dir is not None:
        artifacts_dir.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as scratch:
        for index, batch in enumerate(batches):
            if not batch:
                continue
            report = Path(scratch) / f"batch-{index}.xml"
            command = [
                sys.executable,
                "-m",
                "pytest",
                *batch,
                "-q",
                "-o",
                "junit_family=legacy",
                "--maxfail=0",
                f"--junitxml={report}",
            ]
            observed: dict[str, set[str]] = {}
            nodes: set[str] = set()
            failed_nodes: list[str] = []
            try:
                completed = subprocess.run(
                    command, cwd=REPO, capture_output=True, text=True, timeout=timeout
                )
                output = completed.stdout + completed.stderr
                exit_code = completed.returncode
                try:
                    observed, nodes, failed_nodes = junit_outcomes(report, batch)
                except (OSError, ET.ParseError, ValueError) as error:
                    defects.append(f"BATCH_{index}_JUNIT_INVALID:{error}")
            except subprocess.TimeoutExpired:
                output, exit_code = f"BATCH_TIMEOUT:{timeout}s", None

            if artifacts_dir is not None:
                (artifacts_dir / f"batch-{index}.log").write_text(output, encoding="utf-8")
                if report.is_file():
                    shutil.copyfile(report, artifacts_dir / report.name)
            if exit_code != 0:
                defects.append(f"BATCH_{index}_EXIT:{exit_code}")
            missing = sorted(set(batch) - observed.keys())
            if missing:
                defects.append(f"BATCH_{index}_UNOBSERVED:" + ",".join(missing))
            expected = {node for node in collected_nodes if node.partition("::")[0] in batch}
            absent_nodes = sorted(expected - nodes)
            if absent_nodes:
                defects.append(f"BATCH_{index}_MISSING_TESTS:{len(absent_nodes)}")
            complete_files = {node.partition("::")[0] for node in expected}
            complete_files.difference_update(node.partition("::")[0] for node in absent_nodes)
            # Only a completed batch can establish that every selected item in a file ran.
            if exit_code == 0:
                passed.update(name for name in complete_files if observed.get(name) == {"passed"})
            executed.update(observed)
            failed.update(name for name, states in observed.items() if "failed" in states)
            summary = next(
                (
                    line.strip()
                    for line in reversed(output.splitlines())
                    if re.search(r"\d+ (passed|failed|error|skipped)", line)
                ),
                "",
            )
            results.append(
                {
                    "index": index,
                    "tests": batch,
                    "exit_code": exit_code,
                    "summary": summary,
                    "observed": sorted(observed),
                    "failed_nodes": failed_nodes,
                    "skipped_files": sorted(
                        name for name, states in observed.items() if "skipped" in states
                    ),
                    "missing_files": missing,
                    "missing_nodes": absent_nodes,
                    "tail": output.strip().splitlines()[-5:],
                }
            )
    return {
        "batches": results,
        "executed": sorted(executed),
        "passed_files": sorted(passed),
        "failed": sorted(failed),
        "defects": defects,
        "passed": bool(results) and not defects and not failed,
    }


def build_case_catalog(*, mapping_path: Path) -> dict[str, dict]:
    """92 legacy AC plus the 20 LR cases, with their layer preserved."""
    catalog = {
        str(case["id"]): {"layer": str(case.get("level", "unknown"))}
        for case in load_legacy_catalog(
            REPO / "src/marvd_mcp/data" / "work_order_acceptance_cases.json"
        )
    }
    payload = json.loads(mapping_path.read_text(encoding="utf-8"))
    lr_ids = {str(row["id"]) for row in payload.get("lr_cases") or []}
    expected = {f"LR{number:02d}" for number in range(1, 21)}
    if lr_ids != expected:
        raise ValueError(
            f"work-order LR case mapping incomplete or unexpected: {sorted(lr_ids ^ expected)}"
        )
    for row in payload.get("cases") or []:
        catalog.setdefault(str(row["id"]), {"layer": str(row.get("level", "unknown"))})
    catalog.update({case_id: {"layer": LR_CASE_LEVEL} for case_id in lr_ids})
    return catalog


def current_case_results(
    case_tests: dict[str, set[str]], passed: set[str], failed: set[str]
) -> dict[str, str]:
    """Map this run's per-test outcome onto the cases those tests witness."""
    results: dict[str, str] = {}
    for case_id, tests in case_tests.items():
        if tests & failed:
            results[case_id] = "failed"
        elif tests and tests <= passed:
            results[case_id] = "passed"
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument(
        "--conditions",
        type=Path,
        default=REPO / "artifacts" / "host-fixtures" / "condition-registry-20260922.json",
    )
    parser.add_argument("--implementation-start-sha", default=IMPLEMENTATION_START_SHA)
    parser.add_argument("--changed-path", action="append", default=[])
    parser.add_argument(
        "--case-mapping",
        type=Path,
        default=REPO
        / "artifacts"
        / "closed-decisions-20260922"
        / "MD_MCP_Closed_Decisions_Work_Order_20260922"
        / "data"
        / "LEGACY_CASE_MAPPING.json",
        help="legacy and LR case catalog from the work order",
    )
    parser.add_argument(
        "--evidence-source-root",
        type=Path,
        default=REPO,
        help="original checkout root recorded in evidence artifacts",
    )
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="Return a failing exit code if any required release case is unsatisfied",
    )
    parser.add_argument(
        "--full-suite",
        action="store_true",
        help="run every test instead of the selected related ones",
    )
    parser.add_argument(
        "--test-artifacts",
        type=Path,
        help="Preserve each batch's JUnit XML and log in a new directory",
    )
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    for option, path in (("--case-mapping", args.case_mapping), ("--conditions", args.conditions)):
        if not path.is_file():
            parser.error(f"{option} file not found: {path}")
    try:
        catalog = build_case_catalog(mapping_path=args.case_mapping)
        conditions = ConditionRegistry(args.conditions).case_conditions()
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(f"invalid work-order input: {error}")

    changes = compute_candidate_changes(
        implementation_start_sha=args.implementation_start_sha, explicit_paths=args.changed_path
    )
    cache = ClosureCache()
    selected = select_tests_for_changes(changes, root=REPO, cache=cache)
    if args.full_suite:
        selected = [f"tests/{path.name}" for path in sorted((REPO / "tests").glob(TEST_GLOB))]
    batches = execution_batches(selected, batch_size=args.batch_size)
    selection = {
        "mode": "full-suite" if args.full_suite else "changed-scope",
        "implementation_start_sha": args.implementation_start_sha,
        "changed_paths": sorted(changes),
        "selected_tests": selected,
        "batch_size": args.batch_size,
        "batches": batches,
        "union_matches_selection": batched_union(batches) == selected,
        "closure_cache": {"hits": cache.hits, "misses": cache.misses},
    }

    records = (
        load_records(args.evidence_dir, source_root=args.evidence_source_root)
        if args.evidence_dir.is_dir()
        else []
    )
    case_tests = (
        load_case_tests(args.evidence_dir, source_root=args.evidence_source_root)
        if args.evidence_dir.is_dir()
        else {}
    )
    applicability = evaluate_applicability(records, changes=changes, conditions=conditions)

    if args.skip_tests:
        tests = {"skipped": True}
        collection = {"skipped": True}
        passed_files: list[str] = []
        defects: list[str] = []
        failed: list[str] = []
    else:
        collection = collection_smoke()
        collected_nodes = collection.pop("collected_nodes", set())
        collection["collected_count"] = len(collected_nodes)
        run = run_batches(
            batches, collected_nodes=collected_nodes, artifacts_dir=args.test_artifacts
        )
        tests = {
            "batches": run["batches"],
            "passed": run["passed"],
            "failed": run["failed"],
            "executed_count": len(run["executed"]),
            "passed_files": run["passed_files"],
            "defects": run["defects"],
        }
        passed_files, failed = run["passed_files"], run["failed"]
        defects = list(run["defects"])
        if collection["exit_code"] != 0:
            defects.append(collection["reason_code"])

    profile_map = dict(PROFILE_CASES)
    profile_map["package"] = sorted(
        case for case, row in catalog.items() if row["layer"] == "package"
    )
    profile_map["lr"] = sorted(case for case in catalog if case.startswith("LR"))
    required = sorted(catalog)
    gate = evaluate_gate(
        required_case_ids=required,
        case_catalog=catalog,
        evidence_applicability=applicability,
        current_run_results=current_case_results(case_tests, set(passed_files), set(failed)),
        selected_test_failures=failed,
        contract_defects=defects,
        environment={"auth": "unknown", "host": "observed"},
        profile_map=profile_map,
    )
    report = {
        "schema_version": 2,
        "package_id": "MD-MCP-CDWO-20260922-r1",
        "generated_at": datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"),
        "python": (f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"),
        "selection": selection,
        "tests": tests,
        "collection": collection,
        "applicability_counts": applicability["counts"],
        "open_conditions": sorted(conditions),
        "gate": gate.as_dict(),
        "ready_profiles": sorted(name for name, row in gate.profiles.items() if row["ready"]),
        "production_changed": False,
        "cutover_performed": False,
        "note": (
            "readiness is computed from this run plus applicable stored evidence; "
            "host cases without evidence are counted as missing_host_evidence only"
        ),
    }
    out = args.out or (
        REPO / "docs" / "verification" / f"cdwo-qualification-{report['generated_at']}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "report": str(out),
                "selected": len(selected),
                "batches": len(batches),
                "union_ok": selection["union_matches_selection"],
                "tests_passed": tests.get("passed"),
                "collection_errors": collection.get("errors"),
                "gate_ready": gate.ready,
                "missing_host_evidence": gate.counts["missing_host_evidence_count"],
                "ready_profiles": report["ready_profiles"],
                "open_conditions": report["open_conditions"],
            },
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
    )
    failures = (
        bool(defects) or (tests.get("passed") is False) or (args.require_ready and not gate.ready)
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
