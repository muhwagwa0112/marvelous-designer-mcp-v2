"""Candidate qualification ladder: real execution or an honest NOT_RUN (M00 / M06).

The ladder never turns a skipped, dry-run or unmapped suite into a pass. Every layer produces an
ExecutionEvidence record: whether it ran, its exit status (None when it did not run), whether the
selection completed, and the per-case assertions that were actually measured. Case verdicts are
derived from those assertions only, so a green suite with no case mapping fulfils nothing.

Phases: plan (dry-run, nothing executed), offline (code import check + selected tests), host and
consumer (real runners; a missing host, absent credentials or an unowned running MD is recorded as
that exact scoped status for the affected cases only).
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ElementTree
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))

from marvd_mcp.qualification.execution_evidence import (  # noqa: E402
    SCOPED_STATUSES,
    AssertionResult,
    ExecutionEvidence,
    merge_evidence,
    not_selected,
    scoped,
)
from marvd_mcp.qualification.host_runner import select_owned_host  # noqa: E402,F401
from marvd_mcp.qualification.ledger import QualificationLedger  # noqa: E402

PACKAGE_ID = "MD-MCP-REMAINING-20260923-r1"
CASE_CATALOG_PATH = REPO / "docs" / "remaining_work_20260923" / "ACCEPTANCE_CASES.json"
LEDGER_ROOT = REPO / "docs" / "remaining_work_20260923"
PROJECTION_NAME = "QUALIFICATION_LATEST.json"
PHASES = ("plan", "offline", "host", "consumer", "all")
BATCH_SIZE = 20
# Test functions cannot carry a hyphen, so a case id appears as rw_001 in a test name and as
# RW-001 in the catalog. Both spellings resolve to the catalog id.
CASE_PATTERN = re.compile(r"rw[-_](\d{3})(?!\d)", re.IGNORECASE)


def case_id_from(text: str) -> str | None:
    match = CASE_PATTERN.search(text)
    return f"RW-{match.group(1)}" if match else None


# --------------------------------------------------------------------------- catalog helpers
def load_case_catalog(path: str | Path | None = None) -> list[dict[str, Any]]:
    source = Path(path) if path else CASE_CATALOG_PATH
    payload = json.loads(source.read_text(encoding="utf-8"))
    cases = payload.get("cases") if isinstance(payload, dict) else payload
    if not cases:
        raise ValueError("CASE_CATALOG_EMPTY:" + str(source))
    return [dict(row) for row in cases]


def discover_case_tests(
    *, root: Path = REPO, catalog: Sequence[Mapping[str, Any]] = ()
) -> dict[str, list[str]]:
    """Map RW case ids to test node ids by the RW id carried in the test function name."""
    wanted = {str(row["id"]) for row in catalog} or None
    mapping: dict[str, list[str]] = {}
    for path in sorted((root / "tests").glob("test_*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            case_id = case_id_from(node.name)
            if not case_id:
                continue
            if wanted is not None and case_id not in wanted:
                continue
            mapping.setdefault(case_id, []).append(f"tests/{path.name}::{node.name}")
    return {case: sorted(nodes) for case, nodes in sorted(mapping.items())}


def select_case_tests(
    case_ids: Iterable[str], mapping: Mapping[str, Sequence[str]]
) -> tuple[list[str], list[str]]:
    """Return (node ids, case ids without a test). Duplicates are removed, order is stable."""
    nodes: list[str] = []
    missing: list[str] = []
    for case_id in case_ids:
        found = list(mapping.get(case_id, ()))
        if not found:
            missing.append(case_id)
        for node in found:
            if node not in nodes:
                nodes.append(node)
    return nodes, missing


def execution_batches(node_ids: Sequence[str], *, batch_size: int = BATCH_SIZE) -> list[list[str]]:
    """Split a selection into bounded batches; the union is the whole selection (D17)."""
    if batch_size < 1:
        raise ValueError("BATCH_SIZE_INVALID")
    return [
        list(node_ids[index : index + batch_size]) for index in range(0, len(node_ids), batch_size)
    ]


# --------------------------------------------------------------------------- phase runners
def run_code_layer(*, run_id: str | None = None, python: str | None = None) -> ExecutionEvidence:
    """Compile the shipped tree and import it under the target interpreter: real and per-file."""
    started = datetime.now(UTC).isoformat()
    assertions: list[AssertionResult] = []
    failures = 0
    for path in sorted((REPO / "src" / "marvd_mcp").rglob("*.py")):
        relative = path.relative_to(REPO).as_posix()
        try:
            compile(path.read_bytes(), str(path), "exec")
        except SyntaxError as error:
            failures += 1
            assertions.append(
                AssertionResult(
                    name=f"compile:{relative}",
                    passed=False,
                    detail=f"{type(error).__name__}: {error.msg}",
                )
            )
    assertions.append(
        AssertionResult(name="compile:tree", passed=failures == 0, expected=0, actual=failures)
    )
    command = "compile:src/marvd_mcp"
    returncode = 1 if failures else 0
    if python:
        probe = subprocess.run(
            [python, "-c", "import marvd_mcp, marvd_mcp.server; print('import-ok')"],
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=300,
        )
        assertions.append(
            AssertionResult(
                name="import:marvd_mcp.server",
                passed=probe.returncode == 0,
                expected=0,
                actual=probe.returncode,
                detail=(probe.stdout or probe.stderr).strip()[-200:],
            )
        )
        command = f"{python} -c 'import marvd_mcp.server'"
        if probe.returncode != 0:
            returncode = probe.returncode
    return ExecutionEvidence(
        layer="code",
        origin="code_static",
        executed=True,
        returncode=returncode,
        selection_complete=True,
        assertions=tuple(assertions),
        command=command,
        run_id=run_id,
        started_at=started,
        finished_at=datetime.now(UTC).isoformat(),
    )


def _parse_junit(path: Path, *, requested: Sequence[str]) -> tuple[list[AssertionResult], int, int]:
    assertions: list[AssertionResult] = []
    errors = 0
    seen: set[str] = set()
    if not path.is_file():
        return assertions, errors, 0
    root = ElementTree.parse(path).getroot()
    for suite in [root] if root.tag == "testsuite" else root.findall("testsuite"):
        for case in suite.findall("testcase"):
            name = str(case.get("name") or "")
            case_id = case_id_from(name)
            node = next((item for item in requested if item.endswith(f"::{name}")), None)
            if node:
                seen.add(node)
            failure, error, skipped = (
                case.find("failure"),
                case.find("error"),
                case.find("skipped"),
            )
            detail = None
            entry = failure if failure is not None else error if error is not None else skipped
            if entry is not None:
                lines = (entry.get("message") or (entry.text or "")).strip().splitlines()
                detail = lines[0][:200] if lines else None
            if error is not None:
                errors += 1
            passed = failure is None and error is None and skipped is None
            assertions.append(
                AssertionResult(
                    name=node or f"{case.get('classname')}.{name}",
                    passed=passed,
                    case_id=case_id,
                    detail=("skipped: " + (detail or "")) if skipped is not None else detail,
                )
            )
    return assertions, errors, len(seen)


def run_offline_layer(
    *,
    node_ids: Sequence[str],
    run_id: str | None = None,
    python: str | None = None,
    batch_size: int = BATCH_SIZE,
    timeout: int = 3600,
    cwd: Path | None = None,
    report_dir: Path | None = None,
) -> list[ExecutionEvidence]:
    """Run the selected tests in bounded batches and report what each batch measured."""
    python = python or sys.executable
    cwd = Path(cwd) if cwd else REPO
    report_dir = Path(report_dir) if report_dir else (REPO / ".pytest_cache")
    batches = execution_batches(list(node_ids), batch_size=batch_size)
    records: list[ExecutionEvidence] = []
    for index, batch in enumerate(batches):
        report = report_dir / f"junit-{run_id or 'adhoc'}-{index}.xml"
        report.parent.mkdir(parents=True, exist_ok=True)
        command = [
            python,
            "-m",
            "pytest",
            *batch,
            "-q",
            "--no-header",
            "-p",
            "no:cacheprovider",
            f"--junit-xml={report}",
        ]
        started = datetime.now(UTC).isoformat()
        completed = subprocess.run(
            command, cwd=cwd, capture_output=True, text=True, timeout=timeout
        )
        assertions, errors, seen = _parse_junit(report, requested=batch)
        selection_complete = (
            errors == 0
            and len(assertions) == len(batch)
            and seen == len(batch)
            and completed.returncode in (0, 1)
        )
        records.append(
            ExecutionEvidence(
                layer="offline",
                origin="pytest_suite",
                executed=True,
                returncode=completed.returncode,
                selection_complete=selection_complete,
                assertions=tuple(assertions),
                command=" ".join(command),
                case_ids=tuple(batch),
                run_id=run_id,
                started_at=started,
                finished_at=datetime.now(UTC).isoformat(),
                note=f"batch {index + 1}/{len(batches)}; requested={len(batch)} "
                f"collected={len(assertions)}",
            )
        )
    return records


def _host_phase(
    *,
    run_id: str | None,
    instances: Iterable[Mapping[str, Any]],
    launch_receipts: Iterable[Mapping[str, Any]],
    cases: Sequence[str],
    options: Mapping[str, Any] | None = None,
) -> ExecutionEvidence:
    """Host layer: delegate to the real runner when it exists, else record the observed scope."""
    try:
        from marvd_mcp.qualification.host_runner import run_host_layer
    except ImportError:
        return scoped(
            "host",
            "NOT_RUN_ENVIRONMENT",
            reason_code="HOST_RUNNER_NOT_IMPLEMENTED",
            case_ids=cases,
            run_id=run_id,
        )
    outcome = run_host_layer(
        run_id=run_id,
        instances=instances,
        launch_receipts=launch_receipts,
        case_ids=cases,
        options=dict(options or {}),
    )
    return outcome if isinstance(outcome, ExecutionEvidence) else ExecutionEvidence(**outcome)


def _consumer_phase(
    *, run_id: str | None, cases: Sequence[str], options: Mapping[str, Any] | None = None
) -> ExecutionEvidence:
    try:
        from marvd_mcp.qualification.consumer_runner import run_consumer_layer
    except ImportError:
        return scoped(
            "consumer",
            "NOT_RUN_ENVIRONMENT",
            reason_code="CONSUMER_RUNNER_MISSING",
            case_ids=cases,
            run_id=run_id,
        )
    outcome = run_consumer_layer(run_id=run_id, case_ids=cases, options=dict(options or {}))
    return outcome if isinstance(outcome, ExecutionEvidence) else ExecutionEvidence(**outcome)


def _cases_for(catalog: Sequence[Mapping[str, Any]], tasks: Sequence[str]) -> list[str]:
    return [str(row["id"]) for row in catalog if str(row.get("task")) in tasks]


def _gates_of(ledger: QualificationLedger) -> dict[str, dict[str, Any]]:
    if not ledger.projection_path.is_file():
        return {}
    payload = json.loads(ledger.projection_path.read_text(encoding="utf-8"))
    return {name: dict(row) for name, row in (payload.get("gates") or {}).items()}


def source_tree_state(
    *, root: Path = REPO, ledger_prefix: str = "docs/remaining_work_20260923/"
) -> dict[str, Any]:
    """Name the tree a run measured, without turning the delivery SHA into a self-reference.

    The run writes its own evidence under the ledger directory, so those files are excluded from
    the dirty check: they are the record of this run, not a source change made after it started.
    """

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, check=False
        ).stdout.strip()

    changed = []
    for line in git("status", "--porcelain").splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and not parts[1].startswith(ledger_prefix):
            changed.append(parts[1])
    return {
        "commit": git("rev-parse", "HEAD") or None,
        "dirty": bool(changed),
        "dirty_paths": changed,
        "branch": git("rev-parse", "--abbrev-ref", "HEAD") or None,
    }


# --------------------------------------------------------------------------- ladder
def execute_acceptance_ladder(
    *,
    ledger: QualificationLedger,
    catalog: Sequence[Mapping[str, Any]],
    phase: str = "plan",
    run_id: str | None = None,
    node_ids: Sequence[str] = (),
    instances: Iterable[Mapping[str, Any]] = (),
    launch_receipts: Iterable[Mapping[str, Any]] = (),
    python: str | None = None,
    batch_size: int = BATCH_SIZE,
    options: Mapping[str, Any] | None = None,
    supplied_layers: Mapping[str, ExecutionEvidence] | None = None,
) -> dict[str, Any]:
    """Run the selected phases and publish one projection; nothing is upgraded by absence."""
    if phase not in PHASES:
        raise ValueError("PHASE_UNKNOWN:" + str(phase))
    run_id = run_id or ledger.run_id
    supplied = dict(supplied_layers or {})
    # The consumer layer stands alone on purpose: a host with consumer tools but no owned MD still
    # produces a real consumer measurement (RW-047), so --phase consumer runs only that layer.
    run_code_and_offline = phase not in {"plan", "consumer"}
    if phase == "plan" and not supplied:
        for layer in ("code", "offline"):
            ledger.record(not_selected(layer, run_id=run_id, reason="DRY_RUN_NOT_EXECUTED"))
    else:
        if "code" in supplied or not run_code_and_offline:
            pass
        elif phase == "plan":
            ledger.record(not_selected("code", run_id=run_id, reason="DRY_RUN_NOT_EXECUTED"))
        else:
            ledger.record(run_code_layer(run_id=run_id, python=python))
        if "offline" in supplied or not run_code_and_offline:
            pass
        elif phase == "plan":
            ledger.record(not_selected("offline", run_id=run_id, reason="DRY_RUN_NOT_EXECUTED"))
        else:
            batches = (
                run_offline_layer(
                    node_ids=list(node_ids), run_id=run_id, python=python, batch_size=batch_size
                )
                if node_ids
                else []
            )
            if batches:
                for index, record in enumerate(batches):
                    ledger.record(record, suffix=f"batch{index + 1}")
                ledger.record(merge_evidence(batches), suffix="merged")
            else:
                ledger.record(
                    scoped(
                        "offline",
                        "NOT_RUN_ENVIRONMENT",
                        reason_code="NO_CASE_TESTS_SELECTED",
                        run_id=run_id,
                    )
                )
    for evidence in supplied.values():
        ledger.record(evidence, suffix="supplied")
    host_cases = _cases_for(catalog, ("M06", "M07"))
    consumer_cases = _cases_for(catalog, ("M06", "M07"))
    if phase in ("host", "all"):
        ledger.record(
            _host_phase(
                run_id=run_id,
                instances=instances,
                launch_receipts=launch_receipts,
                cases=host_cases,
                options=options,
            )
        )
    else:
        ledger.record(not_selected("host", run_id=run_id, reason="PHASE_NOT_SELECTED"))
    if phase in ("consumer", "all"):
        ledger.record(_consumer_phase(run_id=run_id, cases=consumer_cases, options=options))
    else:
        ledger.record(not_selected("consumer", run_id=run_id, reason="PHASE_NOT_SELECTED"))
    snapshot = ledger.snapshot()
    return {
        "ladder": "remaining-candidate",
        "package_id": ledger.package_id,
        "questions_asked": 0,
        "native_calls": 0,
        "run_id": run_id,
        "gates": snapshot["gates"],
        "summary": snapshot["summary"],
        "cases": snapshot["cases"],
        "qualification_complete": snapshot["summary"]["qualification_complete"],
        "executed_layer_statuses": snapshot["executed_layer_statuses"],
        "projection": str(ledger.projection_path),
    }


def qualify_candidate(
    *,
    verification_path: str | Path,
    instances: Iterable[Mapping[str, Any]] = (),
    owned_pids: Iterable[int] = (),
    offline_command: list[str] | None = None,
    consumer: Mapping[str, Any] | None = None,
    run: bool = False,
    phase: str | None = None,
    run_id: str | None = None,
    catalog: Sequence[Mapping[str, Any]] | None = None,
    node_ids: Sequence[str] | None = None,
    python: str | None = None,
    batch_size: int = BATCH_SIZE,
    launch_receipts: Iterable[Mapping[str, Any]] = (),
    options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """One qualification pass. The default is the dry-run: nothing runs, nothing is claimed."""
    resolved = list(catalog) if catalog is not None else load_case_catalog()
    selected_phase = phase or ("all" if run else "plan")
    resolved_run_id = run_id or "run-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = Path(verification_path)
    ledger = QualificationLedger(
        root=target.parent,
        run_id=resolved_run_id,
        package_id=PACKAGE_ID,
        case_catalog=resolved,
        projection_name=target.name,
        source_tree=source_tree_state(),
    )
    if owned_pids and not launch_receipts:
        # Compatibility with the old CLI: a pid argument is an observation, never a proof.
        instances = [*instances, *({"pid": int(pid), "owned": True} for pid in owned_pids)]
    selected_nodes = list(node_ids or ())
    supplied_layers: dict[str, ExecutionEvidence] = {}
    if offline_command is not None:
        # A caller-supplied command is executed as-is and its exit status is what it is.
        started = datetime.now(UTC).isoformat()
        completed = subprocess.run(
            offline_command, cwd=REPO, capture_output=True, text=True, timeout=3600
        )
        lines = (completed.stdout or "").strip().splitlines() or [""]
        supplied_layers["offline"] = ExecutionEvidence(
            layer="offline",
            origin="pytest_suite",
            executed=True,
            returncode=completed.returncode,
            selection_complete=True,
            assertions=(
                AssertionResult(
                    name="command_exit_status",
                    passed=completed.returncode == 0,
                    expected=0,
                    actual=completed.returncode,
                    detail=lines[-1][:200],
                ),
            ),
            command=" ".join(str(item) for item in offline_command),
            case_ids=selected_nodes,
            run_id=resolved_run_id,
            started_at=started,
            finished_at=datetime.now(UTC).isoformat(),
        )
        if selected_phase == "plan":
            selected_phase = "offline"
    elif selected_phase != "plan" and not selected_nodes:
        mapping = discover_case_tests(catalog=resolved)
        cases = [str(row["id"]) for row in resolved if row.get("level") == "targeted_offline"]
        selected_nodes, missing = select_case_tests(cases, mapping)
        if missing:
            ledger.record(
                scoped(
                    "offline",
                    "NOT_RUN_ENVIRONMENT",
                    reason_code="NO_TEST_FOR_CASE:" + ",".join(missing),
                    case_ids=missing,
                    run_id=resolved_run_id,
                ),
                suffix="unmapped",
            )
    ladder = execute_acceptance_ladder(
        ledger=ledger,
        catalog=resolved,
        phase=selected_phase,
        run_id=resolved_run_id,
        node_ids=selected_nodes,
        instances=instances,
        launch_receipts=launch_receipts,
        python=python,
        batch_size=batch_size,
        options=options,
        supplied_layers=supplied_layers,
    )
    if consumer is not None:
        ladder["consumer_input"] = dict(consumer)
    return ladder


def record_scoped_verification(
    *,
    path: str | Path,
    gate: str,
    case_ids: Iterable[str],
    status: str,
    reason_code: str | None = None,
    evidence: Mapping[str, Any] | None = None,
    run_id: str | None = None,
    package_id: str = PACKAGE_ID,
) -> dict[str, Any]:
    """Record one scoped outcome through the ledger: per-run evidence, atomic projection.

    The newest record for a gate replaces that gate's projection view for the run; the earlier
    record stays as its own immutable run evidence. A caller that records several parts of one
    gate should merge them itself instead of relying on the ledger to add case sets together.
    """
    target = Path(path)
    ledger = QualificationLedger(
        root=target.parent,
        run_id=run_id or "run-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"),
        package_id=package_id,
        projection_name=target.name,
    )
    cases = tuple(str(item) for item in case_ids)
    if status in SCOPED_STATUSES:
        record = scoped(
            gate,
            status,
            reason_code=reason_code or status,
            case_ids=cases,
            run_id=run_id,
            note=json.dumps(dict(evidence or {}), sort_keys=True)[:400],
        )
    elif status == "passed":
        assertions = tuple(
            AssertionResult(
                name=str(item.get("name", "recorded")),
                passed=bool(item.get("passed", True)),
                case_id=item.get("case_id"),
                detail=item.get("detail"),
            )
            for item in (evidence or {}).get("assertions", ())
        )
        if not assertions:
            raise ValueError("PASSED_REQUIRES_MEASURED_ASSERTIONS")
        record = ExecutionEvidence(
            layer=gate,
            origin="scripted_runner",
            executed=True,
            returncode=0,
            selection_complete=True,
            assertions=assertions,
            case_ids=cases,
            run_id=run_id,
            command=(evidence or {}).get("command"),
        )
    else:
        raise ValueError("GATE_STATUS_UNSUPPORTED:" + str(status))
    ledger.record(record)
    return ledger.snapshot()["gates"][gate]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verification", type=Path, default=LEDGER_ROOT / PROJECTION_NAME)
    parser.add_argument(
        "--phase",
        choices=PHASES,
        default="plan",
        help="plan is the dry-run default: nothing is executed, nothing claimed",
    )
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--catalog", type=Path, default=None)
    parser.add_argument(
        "--strict", action="store_true", help="exit nonzero while required cases are unfulfilled"
    )
    args = parser.parse_args(argv)
    ladder = qualify_candidate(
        verification_path=args.verification,
        phase=args.phase,
        run_id=args.run_id,
        catalog=load_case_catalog(args.catalog) if args.catalog else None,
    )
    print(json.dumps(ladder, indent=2, sort_keys=True, ensure_ascii=False))
    if args.strict:
        summary = ladder["summary"]
        if summary["failed_count"]:
            return 1
        return 0 if summary["qualification_complete"] else 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
