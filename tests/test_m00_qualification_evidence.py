"""M00: verification truthfulness, the case ledger and the terminal report (RW-001..RW-006).

These tests pin the difference between a layer that ran and one that did not: a dry-run or a skip
has no exit status to report, a suite that passes without a case mapping fulfils no case, and a
real measured host result promotes instead of collapsing to INCONCLUSIVE.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))

from marvd_mcp.qualification.execution_evidence import (  # noqa: E402
    AssertionResult,
    ExecutionEvidence,
    case_summary,
    merge_evidence,
    scoped,
)
from marvd_mcp.qualification.ledger import QualificationLedger  # noqa: E402
from scripts.qualify_cdwo_candidate import (  # noqa: E402
    discover_case_tests,
    execution_batches,
    load_case_catalog,
    qualify_candidate,
    run_offline_layer,
    select_case_tests,
)

CATALOG = load_case_catalog()


def test_rw_001_a_skipped_or_dry_run_layer_is_not_run_with_no_exit_status(tmp_path):
    ladder = qualify_candidate(
        verification_path=tmp_path / "QUALIFICATION_LATEST.json",
        phase="plan",
        run_id="run-rw-001",
        catalog=CATALOG,
    )
    for gate in ("code", "offline"):
        row = ladder["gates"][gate]
        assert row["status"] == "NOT_RUN", row
        assert row["executed"] is False
        assert row["returncode"] is None
        assert row["assertion_count"] == 0
    assert ladder["summary"]["passed_count"] == 0
    assert ladder["summary"]["qualification_complete"] is False
    assert all(not row["executed"] for row in ladder["gates"].values())
    # A recorded pass cannot exist without an executed layer and a measured assertion.
    with pytest.raises(ValueError, match="NOT_EXECUTED_REQUIRES_NULL_RETURNCODE"):
        ExecutionEvidence(
            layer="offline",
            origin="dry_run",
            executed=False,
            returncode=0,
            reason_code="DRY_RUN_NOT_EXECUTED",
        )
    with pytest.raises(ValueError, match="EXECUTED_REQUIRES_RETURNCODE"):
        ExecutionEvidence(
            layer="offline", origin="pytest_suite", executed=True, selection_complete=True
        )


def test_rw_001_a_skipped_test_is_recorded_as_not_measured(tmp_path):
    skipped = tmp_path / "test_skip_sample.py"
    skipped.write_text(
        "import pytest\n\n\n"
        "@pytest.mark.skip(reason='environment absent')\n"
        "def test_rw_999_placeholder():\n    assert True\n",
        encoding="utf-8",
    )
    records = run_offline_layer(
        node_ids=["test_skip_sample.py::test_rw_999_placeholder"],
        run_id="run-rw-001-skip",
        python=sys.executable,
        cwd=tmp_path,
        report_dir=tmp_path / "reports",
    )
    evidence = merge_evidence(records)
    assert evidence.status == "failed"
    assert evidence.assertions and evidence.assertions[0].passed is False
    assert (evidence.assertions[0].detail or "").startswith("skipped:")


def test_rw_002_a_measured_host_result_passes_and_does_not_block_promotion(tmp_path):
    ledger = QualificationLedger(
        root=tmp_path,
        run_id="run-rw-002",
        package_id="test-package",
        case_catalog=CATALOG,
        projection_name="LATEST.json",
    )
    recorded = ledger.record(
        ExecutionEvidence(
            layer="host",
            origin="host_runner",
            executed=True,
            returncode=0,
            selection_complete=True,
            assertions=(
                AssertionResult(
                    name="owned scene_info readback",
                    passed=True,
                    case_id="RW-044",
                    expected="scene dict",
                    actual="scene dict",
                ),
            ),
            command="host_runner:scene_info",
            case_ids=("RW-044",),
            run_id="run-rw-002",
        )
    )
    assert recorded["gates"]["host"]["status"] == "passed"
    assert recorded["cases"]["RW-044"]["verdict"] == "passed"
    # A host layer that really ran is satisfied; only the untouched cases stay unfulfilled.
    assert recorded["cases"]["RW-044"]["gate"] == "host"
    assert recorded["summary"]["failed_count"] == 0
    assert recorded["summary"]["qualification_complete"] is False
    assert recorded["cases"]["RW-001"]["verdict"] == "not_run"


def test_rw_003_a_green_suite_without_case_mapping_fulfils_no_case(tmp_path):
    ladder = qualify_candidate(
        verification_path=tmp_path / "LATEST.json",
        phase="offline",
        run_id="run-rw-003",
        catalog=CATALOG,
        offline_command=[sys.executable, "-c", "print('suite ok')"],
    )
    offline = ladder["gates"]["offline"]
    assert offline["status"] == "passed" and offline["executed"] is True
    assert offline["returncode"] == 0
    assert offline["case_ids"] == [] and offline["unverified_case_ids"] == []
    assert ladder["summary"]["passed_count"] == 0
    assert ladder["summary"]["qualification_complete"] is False
    assert "RW-001" in ladder["cases"] and ladder["cases"]["RW-001"]["verdict"] == "not_run"
    assert ladder["cases"]["RW-001"]["reason_code"] == "NO_EVIDENCE_RECORDED"


def test_rw_004_mixed_results_keep_their_own_case_states():
    # Two batches of one layer: a passing test, a failing test, a skipped test and a scoped case
    # must never average into "the layer passed".
    batch_one = ExecutionEvidence(
        layer="offline",
        origin="pytest_suite",
        executed=True,
        returncode=1,
        selection_complete=True,
        assertions=(
            AssertionResult(name="tests/test_x.py::test_rw_004_a", passed=True, case_id="RW-004"),
            AssertionResult(
                name="tests/test_x.py::test_rw_004_b",
                passed=False,
                case_id="RW-005",
                detail="AssertionError",
            ),
            AssertionResult(
                name="tests/test_x.py::test_rw_004_c",
                passed=False,
                case_id="RW-006",
                detail="skipped: no host",
            ),
        ),
    )
    assert batch_one.status == "failed"
    scoped_batch = scoped(
        "offline",
        "NOT_RUN_AUTH",
        reason_code="AUTH_UNAVAILABLE",
        case_ids=("RW-007", "RW-008"),
        run_id="run-rw-004",
    )
    merged = merge_evidence([batch_one, scoped_batch])
    assert merged.executed is True and merged.status == "failed"
    summary = case_summary({"offline": merged}, CATALOG)
    assert summary["cases"]["RW-004"]["verdict"] == "passed"
    assert summary["cases"]["RW-005"]["verdict"] == "failed"
    assert summary["cases"]["RW-006"]["verdict"] == "failed"
    assert summary["cases"]["RW-007"]["verdict"] == "not_run"
    assert summary["failed_count"] == 2 and summary["qualification_complete"] is False
    scoped_only = case_summary({"offline": scoped_batch}, CATALOG)
    assert scoped_only["cases"]["RW-007"]["verdict"] == "scoped"
    assert scoped_only["cases"]["RW-001"]["verdict"] == "not_run"


def test_rw_005_residual_rows_are_rendered_from_real_keys(tmp_path):
    from scripts.build_delivery import render_residuals

    payload = {
        "schema_version": 1,
        "residuals": [
            {
                "id": "R-HOST",
                "task": "M06",
                "status": "not_run",
                "detail": "unowned running MD; no candidate launch receipt",
                "artifacts": ["docs/remaining_work_20260923/QUALIFICATION_LATEST.json"],
            },
            {
                "id": "R-FIXED",
                "task": "M01",
                "status": "resolved",
                "detail": "semantic projection allowlist",
                "artifacts": [],
            },
        ],
    }
    lines = render_residuals(payload)
    assert len(lines) == 2
    assert all("None" not in line for line in lines)
    assert "R-HOST" in lines[0] and "not_run" in lines[0]
    assert "resolved" in lines[1]
    with pytest.raises(ValueError, match="RESIDUAL_SCHEMA_INVALID"):
        render_residuals({"residuals": [None]})
    with pytest.raises(ValueError, match="RESIDUAL_SCHEMA_INVALID"):
        render_residuals({"residuals": [{"id": "R-X", "status": "not_run"}]})
    assert render_residuals({"residuals": []}) == ["- (없음)"]


def test_rw_006_selection_batches_cover_the_whole_union_without_a_cut():
    mapping = discover_case_tests(catalog=CATALOG)
    assert mapping, "no test carries a case id"
    selected, missing = select_case_tests(sorted(mapping), mapping)
    assert missing == []
    assert len(selected) == len({node for nodes in mapping.values() for node in nodes})
    # The improved selection rule is preserved: a union longer than the old 60-entry break is
    # batched in twenties and nothing is dropped.
    long_union = [f"tests/test_sample.py::test_case_{index:03d}" for index in range(61)]
    batches = execution_batches(long_union, batch_size=20)
    assert len(batches) == 4
    assert [node for batch in batches for node in batch] == long_union
    assert all(len(batch) <= 20 for batch in batches)
    catalog_cases = {str(row["id"]) for row in CATALOG}
    assert set(mapping) <= catalog_cases
    assert len(catalog_cases) == 60
