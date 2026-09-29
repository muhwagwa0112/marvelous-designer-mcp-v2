"""Applicability, supersession and the legacy 92-case capability map (LR13/LR14/LR15)."""

from pathlib import Path

import pytest

from marvd_mcp.qualification import (
    ApplicabilityRecord,
    SupersessionError,
    aggregate_gate,
    capability_group_for_level,
    capability_groups,
    closure_digest,
    evaluate_applicability,
    load_legacy_catalog,
    promotion_plan,
    supersede,
)

CATALOG = (
    Path(__file__).resolve().parents[1] / "src/marvd_mcp/data/work_order_acceptance_cases.json"
)


def record(
    case_id="AC-014",
    *,
    capability="core_readonly",
    closure=None,
    evidence="ev-1",
    assertions=("assert value == 1",),
    revision="rev-1",
    observed=1.0,
    metadata=None,
):
    return ApplicabilityRecord(
        case_id=case_id,
        capability=capability,
        evidence_id=evidence,
        evidence_sha256="e" * 64,
        test_id=f"tests/{case_id}.py",
        test_revision=revision,
        assertions=assertions,
        closure=closure
        if closure is not None
        else {"src/marvd_mcp/state/coordinator.py": "a" * 64},
        fixture="fixture-1",
        evaluator="pytest",
        build="2026.1",
        observed_at=observed,
        metadata=metadata or {},
    )


def test_unrelated_change_reuses_evidence_without_retesting():
    # LR13: a UI wording / output directory change must not force a retest, and descriptive
    # metadata must not be part of the technical key.
    a = record(
        metadata={
            "source_scope": "sewing-multipoint-1 deployment evidence",
            "display_name": "sewing profile",
        }
    )
    b = record(
        metadata={"source_scope": "completely different sentence", "display_name": "live resume 2"}
    )
    assert a.dependency_key == b.dependency_key
    report = evaluate_applicability(
        [a, b], changes={"docs/README.md": "c" * 64, "src/marvd_mcp/ui_text.py": "d" * 64}
    )
    assert report["counts"]["reuse"] == 2 and report["counts"]["required_retest"] == 0
    assert report["deployment_integrity_checked"] is True
    assert report["new_observations"] == 0
    assert report["decisions"][0]["metadata"]["display_name"] == "sewing profile"


def test_shared_codec_or_fence_change_forces_the_related_group():
    # LR14: a common codec/fence change invalidates every case whose closure contains it.
    common = {"src/marvd_mcp/shared/codec.py": "a" * 64}
    dependent = record("AC-042", closure=common)
    untouched = record("AC-043", closure={"src/marvd_mcp/state/db.py": "b" * 64})
    report = evaluate_applicability(
        [dependent, untouched], changes={"src/marvd_mcp/shared/codec.py": "c" * 64}
    )
    decisions = {row["case_id"]: row for row in report["decisions"]}
    assert decisions["AC-042"]["decision"] == "required_retest"  # closure names the codec
    assert decisions["AC-042"]["reason_code"] == "DEPENDENCY_CHANGED"
    # A record whose closure cannot prove independence is retested, not reused.
    assert decisions["AC-043"]["decision"] == "retest_group"
    assert decisions["AC-043"]["reason_code"] == "COMMON_DEPENDENCY_CHANGED"
    assert report["common_dependency_changes"] == ["src/marvd_mcp/shared/codec.py"]
    assert report["counts"]["required_retest"] == 1
    assert report["counts"]["retest_group"] == 1


def test_legacy_records_without_source_digests_are_retested_on_a_codec_change():
    legacy = record("AC-048", closure={"tests/test_v3_external.py": "d" * 64})
    report = evaluate_applicability([legacy], changes={"src/marvd_mcp/shared/codec.py": "c" * 64})
    assert report["decisions"][0]["decision"] == "retest_group"
    quiet = evaluate_applicability([legacy], changes={"docs/architecture.md": "c" * 64})
    assert quiet["decisions"][0]["decision"] == "reuse"


def test_ordinary_server_change_is_decided_by_each_case_closure():
    """A broker/state change is not blanket: only cases whose closure executes it are retested."""
    touched = record(
        "AC-042", closure={"tests/test_x.py": "d" * 64, "src/marvd_mcp/broker/store.py": "old"}
    )
    untouched = record(
        "AC-043", closure={"tests/test_y.py": "e" * 64, "src/marvd_mcp/cli.py": "f" * 64}
    )
    report = evaluate_applicability(
        [touched, untouched],
        changes={"src/marvd_mcp/broker/store.py": "new"},
        deployment_integrity=True,
    )
    decisions = {row["case_id"]: row["decision"] for row in report["decisions"]}
    assert decisions == {"AC-042": "required_retest", "AC-043": "reuse"}
    assert report["common_dependency_changes"] == []


def test_unknown_closure_is_retested_conservatively():
    report = evaluate_applicability(
        [record(closure={})], changes={"src/marvd_mcp/anything.py": "c" * 64}
    )
    assert report["decisions"][0]["decision"] == "retest_group"
    assert report["decisions"][0]["reason_code"] == "DEPENDENCY_CLOSURE_UNKNOWN"


def test_open_condition_keeps_a_case_not_run_and_only_a_uncertain_path_is_blocked():
    # LR15: the same unmet condition is not retried, and it does not become a case verdict.
    conditions = {
        "AC-081": {
            "execution_state": "not_run",
            "blocks_execution": False,
            "requires_user_input": False,
            "owner": "WP13",
            "block_scope": "record resume",
            "sources": [],
        }
    }
    report = evaluate_applicability([record("AC-081")], changes={}, conditions=conditions)
    assert report["decisions"][0]["decision"] == "not_run"
    assert report["decisions"][0]["reason_code"] == "CONDITION_OPEN"
    assert report["decisions"][0]["condition"]["block_scope"] == "record resume"
    assert report["counts"]["blocked"] == 0
    uncertain = {"AC-081": {**conditions["AC-081"], "blocks_execution": True}}
    assert (
        evaluate_applicability([record("AC-081")], changes={}, conditions=uncertain)["decisions"][
            0
        ]["decision"]
        == "blocked"
    )
    assert (
        evaluate_applicability([record("AC-081")], changes={})["decisions"][0]["decision"]
        == "reuse"
    )


def test_supersession_requires_a_real_fix_and_newer_observation():
    failed = record(evidence="ev-fail", revision="rev-1", observed=1.0)
    passed = record(evidence="ev-pass", revision="rev-2", observed=2.0)
    chain = supersede(previous=failed, fixed=passed, defect_id="D-17", fix_revision="code:abc123")
    assert chain["supersedes"] == "ev-fail" and chain["unresolved_failure_remains"] is False
    with pytest.raises(SupersessionError):
        supersede(
            previous=failed,
            fixed=record(evidence="ev-x", revision="rev-2", observed=2.0),
            defect_id="D-17",
            fix_revision="",
        )  # no fix recorded
    with pytest.raises(SupersessionError):
        supersede(
            previous=failed,
            fixed=record(evidence="ev-y", revision="rev-1", observed=2.0),
            defect_id="D-17",
            fix_revision="rev-1",
        )  # same revision, no code change
    with pytest.raises(SupersessionError):
        supersede(
            previous=failed,
            fixed=record(evidence="ev-z", revision="rev-2", observed=0.5),
            defect_id="D-17",
            fix_revision="code:abc123",
        )  # older than the failure
    with pytest.raises(SupersessionError):
        supersede(
            previous=failed,
            fixed=record(
                evidence="ev-w", revision="rev-2", observed=2.0, assertions=("weaker assertion",)
            ),
            defect_id="D-17",
            fix_revision="code:abc123",
        )


def test_gate_aggregation_and_promotion_ladder():
    report = evaluate_applicability(
        [
            record("AC-001", capability="package"),
            record(
                "AC-042",
                capability="first_edit",
                closure={"src/marvd_mcp/shared/codec.py": "a" * 64},
            ),
        ],
        changes={"src/marvd_mcp/shared/codec.py": "c" * 64},
    )
    gate = aggregate_gate(report["decisions"])
    # A shared codec change is conservatively retested in every group, including packaging.
    assert gate["package"] == {
        "reuse": 0,
        "required_retest": 0,
        "retest_group": 1,
        "blocked": 0,
        "not_run": 0,
        "ready": 0,
    }
    assert gate["first_edit"]["ready"] == 0 and gate["first_edit"]["required_retest"] == 1
    plan = promotion_plan(
        capability="first_edit",
        qualification_evidence=["ev-q"],
        production_evidence=["ev-p"],
        gate_ready=False,
    )
    assert plan["qualification_candidate"]["blocked_by_promotion"] is False
    assert plan["production_promotion"]["gate_ready"] is False


def test_every_legacy_case_is_mapped_to_a_capability_group():
    cases = load_legacy_catalog(CATALOG)
    assert len(cases) == 92
    mapping = {
        str(case["id"]): capability_group_for_level(
            str(case.get("level", "")), case_id=str(case["id"])
        )
        for case in cases
    }
    groups = capability_groups(cases, mapping=mapping)
    assert sum(len(ids) for ids in groups.values()) == 92
    assert set(groups) <= {
        "core_readonly",
        "first_edit",
        "static_export",
        "pattern_sewing",
        "simulation",
        "animation",
        "advanced_external",
        "package",
    }


def test_closure_digest_changes_only_with_technical_content():
    first = capture(closure_digest({"a.py": "1" * 64, "b.py": "2" * 64}))
    second = capture(closure_digest({"b.py": "2" * 64, "a.py": "1" * 64}))
    assert first == second
    assert first != closure_digest({"a.py": "1" * 64, "b.py": "3" * 64})


def capture(value):
    return value
