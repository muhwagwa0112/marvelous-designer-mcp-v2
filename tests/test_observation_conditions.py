"""Work-order observation conditions: scope, owner and probe permission (R6 / LR15).

Regression material for the earlier mislabelling: an open condition must keep a case ``not_run``
rather than declaring it ``blocked``, and work may only be handed to a user where the design says a
person is required.
"""

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from marvd_mcp.observation import Condition, ConditionRegistry, observe_mesh  # noqa: E402
from marvd_mcp.qualification import ApplicabilityRecord, evaluate_applicability  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def registry(tmp_path):
    return ConditionRegistry(tmp_path / "conditions.json")


def u07(reg, *, build="2026.1.149.58486", contract="cbc02478"):
    return reg.record(
        source_id="U07",
        question="animation recording 분할/재개 연속성",
        owner="WP13",
        resolve_with="short approved motion",
        block_scope="record resume",
        build=build,
        contract=contract,
        fixture="U07",
        case_ids=("AC-081", "AC-082", "AC-083"),
        prerequisites=("short approved motion fixture",),
        evidence={"source": "uncertainties.json"},
    )


def test_work_is_only_handed_to_a_user_at_a_design_stated_boundary(tmp_path):
    with pytest.raises(ValueError, match="CONDITION_USER_OWNER_REQUIRES_USER_INPUT"):
        Condition(
            source_id="X",
            question="q",
            owner="user",
            resolve_with="r",
            block_scope="s",
            build="b",
            contract="c",
            fixture="f",
        )
    with pytest.raises(ValueError, match="CONDITION_USER_INPUT_OWNER_INVALID"):
        Condition(
            source_id="X",
            question="q",
            owner="WP13",
            resolve_with="r",
            block_scope="s",
            build="b",
            contract="c",
            fixture="f",
            requires_user_input=True,
        )
    allowed = Condition(
        source_id="RECOVERY-USER-INPUT",
        question="license/login modal",
        owner="user",
        resolve_with="user credentials",
        block_scope="license/login modal",
        build="b",
        contract="c",
        fixture="f",
        requires_user_input=True,
    )
    assert allowed.requires_user_input is True and allowed.case_state == "not_run"


def test_open_condition_refuses_only_the_recorded_scope(tmp_path):
    reg = registry(tmp_path)
    recorded = u07(reg)
    decision = reg.should_probe(
        source_id="U07", build="2026.1.149.58486", contract="cbc02478", fixture="U07"
    )
    assert decision["run"] is False and decision["reason_code"] == "CONDITION_OPEN_UNCHANGED"
    assert decision["owner"] == "WP13" and decision["block_scope"] == "record resume"
    assert decision["prerequisites"] == ["short approved motion fixture"]
    assert decision["fingerprint"] == recorded.fingerprint
    assert reg.should_probe(source_id="U10", build="x", contract="y", fixture="z")["run"] is True
    changed = reg.should_probe(
        source_id="U07", build="next-build", contract="cbc02478", fixture="U07"
    )
    assert changed["run"] is True and changed["reason_code"] == "CONDITION_CHANGED"
    assert changed["supersedes"] == recorded.fingerprint


def test_conditions_never_set_a_case_verdict(tmp_path):
    reg = registry(tmp_path)
    u07(reg)
    view = reg.case_conditions()
    assert sorted(view) == ["AC-081", "AC-082", "AC-083"]
    for entry in view.values():
        assert entry["execution_state"] == "not_run"
        assert entry["blocks_execution"] is False  # the scope is record resume, not the case
        assert entry["owner"] == "WP13"
        assert entry["sources"][0]["block_scope"] == "record resume"
    reg.record(
        source_id="PATH-UNCERTAIN",
        question="execution path unknown",
        owner="runtime",
        resolve_with="reviewed probe",
        block_scope="whole case",
        build="b",
        contract="c",
        fixture="f",
        case_ids=("AC-999",),
        blocks_execution=True,
    )
    assert reg.case_conditions()["AC-999"]["blocks_execution"] is True


def test_resolution_is_an_append_and_reopens_the_probe(tmp_path):
    reg = registry(tmp_path)
    first = u07(reg)
    resolved = reg.resolve(
        source_id="U07",
        supersedes=first.fingerprint,
        build=first.build,
        contract=first.contract,
        fixture=first.fixture,
        evidence={"evidence_path": "artifacts/motion.json"},
    )
    assert resolved.condition_state == "resolved" and resolved.supersedes == first.fingerprint
    rows = json.loads((tmp_path / "conditions.json").read_text(encoding="utf-8"))["records"]
    assert len(rows) == 2 and rows[0] == first.to_dict()
    assert (
        reg.should_probe(
            source_id="U07", build=first.build, contract=first.contract, fixture=first.fixture
        )["reason_code"]
        == "CONDITION_RESOLVED"
    )
    with pytest.raises(ValueError, match="CONDITION_ALREADY_RECORDED"):
        u07(reg, build="other-build")
        u07(reg, build="other-build")


def test_applicability_keeps_an_open_condition_not_run(tmp_path):
    reg = registry(tmp_path)
    u07(reg)
    conditions = reg.case_conditions()
    record = ApplicabilityRecord(
        case_id="AC-081",
        capability="animation",
        evidence_id="ev-1",
        evidence_sha256="e" * 64,
        test_id="tests/x.py",
        test_revision="rev",
        assertions=("a",),
        closure={"tests/x.py": "d" * 64},
    )
    report = evaluate_applicability(
        [record], changes={"docs/x.md": "c" * 64}, conditions=conditions
    )
    decision = report["decisions"][0]
    assert decision["decision"] == "not_run" and decision["reason_code"] == "CONDITION_OPEN"
    assert decision["condition"]["owner"] == "WP13"
    assert report["counts"]["blocked"] == 0
    forced = {
        "AC-081": {
            "execution_state": "not_run",
            "blocks_execution": True,
            "requires_user_input": False,
            "sources": [],
            "owner": "runtime",
            "block_scope": "whole case",
        }
    }
    assert (
        evaluate_applicability([record], changes={}, conditions=forced)["decisions"][0]["decision"]
        == "blocked"
    )


def test_seed_script_takes_owner_and_scope_from_the_work_order(tmp_path):
    from scripts.seed_conditions import (
        seed_capability_conditions,
        seed_u07,
        seed_u10,
        uncertainties,
    )

    source = uncertainties(
        Path(__file__).resolve().parent
        / "fixtures/host-evidence/work-order-20260921-uncertainties.json"
    )
    assert source["U07"]["owner"] == "WP13" and source["U07"]["block_scope"] == "record resume"
    reg = registry(tmp_path)
    assert seed_u07(reg, build="b1", contract="c1", source=source) == "added"
    conditions = reg.case_conditions()
    for case_id in ("AC-081", "AC-082", "AC-083"):
        assert conditions[case_id]["owner"] == "WP13"
        assert conditions[case_id]["execution_state"] == "not_run"
        assert conditions[case_id]["blocks_execution"] is False
    evidence = tmp_path / "consumer.json"
    evidence.write_text("{}", encoding="utf-8")
    events = seed_u10(reg, build="b1", contract="c1", source=source, evidence=evidence)
    assert "U10-resolved" in events
    assert reg.open_conditions("U10") == []  # no consumer blocker remains
    assert "AC-079" not in reg.case_conditions()
    seed_capability_conditions(reg, build="b1", contract="c1")
    remaining = reg.case_conditions()
    users = [case for case, entry in remaining.items() if entry["requires_user_input"]]
    assert users == ["AC-086"]  # only the license/login boundary
    assert remaining["AC-073"]["owner"] == "runtime"


def test_motion_manifest_records_missing_fixtures_instead_of_hiding_them():
    payload = json.loads((FIXTURES / "motion_manifest.json").read_text(encoding="utf-8"))
    missing = [row for row in payload["fixtures"] if not row["provided"]]
    assert missing and all(row["requires"] for row in missing)


def test_obj_snapshot_reports_geometry_without_a_quality_claim(tmp_path):
    obj = tmp_path / "garment.obj"
    obj.write_text("v 0 0 0\nv 10 0 0\nv 10 20 0\nv 0 20 0\nf 1 2 3\nf 1 3 4\n", encoding="utf-8")
    snapshot = observe_mesh(obj).as_dict()
    assert snapshot["vertices"] == 4 and snapshot["faces"] == 2
    assert snapshot["extents"]["y"]["size"] == 20.0 and snapshot["center"] == [5.0, 10.0, 0.0]
    assert snapshot["quality_claim"] == "none" and "collision" in snapshot["limitation"]


def test_mesh_json_and_unsupported_formats_are_handled_honestly(tmp_path):
    mesh = tmp_path / "mesh.json"
    mesh.write_text(
        json.dumps({"points": [{"x": 0, "y": 0, "z": 0}, [2, 2, 2]], "faces": 1}), encoding="utf-8"
    )
    snapshot = observe_mesh(mesh).as_dict()
    assert snapshot["vertices"] == 2 and snapshot["faces"] == 1
    unsupported = tmp_path / "garment.usd"
    unsupported.write_bytes(b"#usda 1.0")
    report = observe_mesh(unsupported).as_dict()
    assert report["field_errors"] == {"format": "UNSUPPORTED_FORMAT"} and report["prerequisite"]
    with pytest.raises(FileNotFoundError):
        observe_mesh(tmp_path / "missing.obj")
