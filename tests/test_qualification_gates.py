"""Gate verdicts: layer is a location, verdict is fulfilment (N01 CD-005/006/007, D056)."""
import pytest

from marvd_mcp.qualification.gates import evaluate_gate

CATALOG = {"AC-001": {"layer": "windows_host"}, "AC-002": {"layer": "offline_unit"},
           "AC-003": {"layer": "md_fixture"}}


def decisions(case_id, decision="reuse", **extra):
    return {"decisions": [{"case_id": case_id, "decision": decision, "evidence_id": "ev-1",
                            "reason_code": "DEPENDENCIES_UNCHANGED", **extra}]}


def test_valid_host_evidence_is_fulfilled_and_ready(tmp_path):
    report = evaluate_gate(required_case_ids=["AC-001"], case_catalog=CATALOG,
                           evidence_applicability=decisions("AC-001"))
    assert report.ready is True
    assert report.counts["host_case_count"] == 1
    assert report.counts["missing_host_evidence_count"] == 0
    assert report.cases["AC-001"].verdict == "reusable_verified"


def test_missing_host_evidence_is_counted_separately_from_the_layer(tmp_path):
    report = evaluate_gate(required_case_ids=["AC-001"], case_catalog=CATALOG)
    assert report.ready is False
    assert report.counts["host_case_count"] == 1
    assert report.counts["missing_host_evidence_count"] == 1
    assert report.cases["AC-001"].verdict == "missing_host_evidence"


def test_a_current_failure_lowers_the_gate_even_with_past_reuse():
    report = evaluate_gate(required_case_ids=["AC-001"], case_catalog=CATALOG,
                           evidence_applicability=decisions("AC-001"),
                           current_run_results={"AC-001": "failed"})
    assert report.ready is False
    assert report.cases["AC-001"].verdict == "current_failed"
    assert report.counts["current_failure_count"] == 1


def test_current_pass_outranks_reuse_and_selected_failures_block_readiness():
    passed = evaluate_gate(required_case_ids=["AC-002"], case_catalog=CATALOG,
                           evidence_applicability=decisions("AC-002"),
                           current_run_results={"AC-002": "passed"})
    assert passed.ready is True and passed.cases["AC-002"].verdict == "current_passed"
    blocked = evaluate_gate(required_case_ids=["AC-002"], case_catalog=CATALOG,
                            evidence_applicability=decisions("AC-002"),
                            current_run_results={"AC-002": "passed"},
                            selected_test_failures=["tests/test_other.py::test_x"])
    assert blocked.ready is False and blocked.cases["AC-002"].verdict == "current_passed"
    with_defect = evaluate_gate(required_case_ids=["AC-002"], case_catalog=CATALOG,
                                evidence_applicability=decisions("AC-002"),
                                current_run_results={"AC-002": "passed"},
                                contract_defects=["CONTRACT_HASH_MISMATCH"])
    assert with_defect.ready is False


def test_conflict_and_stale_evidence_are_distinct_verdicts():
    conflict = evaluate_gate(required_case_ids=["AC-002"], case_catalog=CATALOG,
                             evidence_applicability=decisions("AC-002"),
                             evidence_conflicts={"AC-002": ("ev-1", "ev-2")})
    assert conflict.cases["AC-002"].verdict == "unresolved_conflict" and conflict.ready is False
    stale = evaluate_gate(required_case_ids=["AC-002"], case_catalog=CATALOG,
                          evidence_applicability=decisions("AC-002", decision="required_retest",
                                                           reason_code="DEPENDENCY_CHANGED"))
    assert stale.cases["AC-002"].verdict == "invalid_or_stale_evidence"
    assert stale.cases["AC-002"].reason_code == "DEPENDENCY_CHANGED"
    gap = evaluate_gate(required_case_ids=["AC-002"], case_catalog=CATALOG,
                        evidence_applicability={"decisions": [{"case_id": "AC-002",
                                                               "decision": "required_retest",
                                                               "reason_code": "PROVENANCE_GAP",
                                                               "provenance_gap": True}]})
    assert gap.cases["AC-002"].provenance_gap is True


def test_open_condition_and_auth_absence_are_not_run_codes():
    condition = {"owner": "WP13", "block_scope": "record resume"}
    record = {"case_id": "AC-003", "decision": "not_run", "reason_code": "CONDITION_OPEN",
              "condition": condition}
    open_case = evaluate_gate(required_case_ids=["AC-003"], case_catalog=CATALOG,
                              evidence_applicability={"decisions": [record]})
    assert open_case.cases["AC-003"].verdict == "not_run_environment"
    assert open_case.cases["AC-003"].condition == condition
    assert open_case.counts["missing_host_evidence_count"] == 0 and open_case.ready is False
    auth = evaluate_gate(required_case_ids=["AC-001"], case_catalog=CATALOG,
                         environment={"auth": "unavailable"})
    assert auth.cases["AC-001"].verdict == "not_run_auth"
    host_env = evaluate_gate(required_case_ids=["AC-002"], case_catalog=CATALOG,
                             environment={"host": "unavailable"})
    assert host_env.cases["AC-002"].verdict == "not_run_environment"


def test_profile_aggregate_reports_only_its_own_missing_host_evidence():
    report = evaluate_gate(required_case_ids=["AC-001", "AC-002"], case_catalog=CATALOG,
                           evidence_applicability=decisions("AC-002"),
                           profile_map={"core": ["AC-002"], "hosted": ["AC-001"]})
    assert report.profiles["core"]["ready"] is True
    assert report.profiles["core"]["missing_host_evidence_count"] == 0
    assert report.profiles["hosted"]["ready"] is False
    assert report.profiles["hosted"]["missing_host_evidence_count"] == 1
    assert [row["case_id"] for row in report.residuals] == ["AC-001"]


def test_required_cases_must_not_be_empty():
    with pytest.raises(ValueError, match="REQUIRED_CASE_IDS_EMPTY"):
        evaluate_gate(required_case_ids=[], case_catalog=CATALOG)
