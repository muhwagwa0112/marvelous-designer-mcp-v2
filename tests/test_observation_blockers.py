"""Conditional blockers and export-based mesh observation (R6 / LR15)."""
import json
from pathlib import Path

import pytest

from marvd_mcp.observation import BlockerRegistry, observe_mesh
from marvd_mcp.qualification import evaluate_applicability

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def registry(tmp_path):
    return BlockerRegistry(tmp_path / "blockers.json")


def record(reg, *, build="2026.1.149.58486", contract="c" * 64, fixture="U07"):
    return reg.record(case_id="AC-081", capability="animation", condition="motion fixture absent",
                      build=build, contract=contract, fixture=fixture,
                      prerequisites=("reviewed avatar rig", "motion source"), owner="user",
                      evidence={"probe": "animation_record_v1", "observed": "empty"})


def test_recorded_condition_is_not_probed_again(tmp_path):
    reg = registry(tmp_path)
    blocker = record(reg)
    decision = reg.should_probe(case_id="AC-081", build="2026.1.149.58486", contract="c" * 64,
                                fixture="U07")
    assert decision["run"] is False
    assert decision["reason_code"] == "BLOCKED_CONDITION_UNCHANGED"
    assert decision["prerequisites"] == ["reviewed avatar rig", "motion source"]
    assert decision["fingerprint"] == blocker.fingerprint
    assert reg.should_probe(case_id="AC-999", build="x", contract="y",
                            fixture="z")["run"] is True


def test_condition_change_opens_a_new_probe(tmp_path):
    reg = registry(tmp_path)
    first = record(reg)
    changed = reg.should_probe(case_id="AC-081", build="2027.0.1", contract="c" * 64,
                               fixture="U07")
    assert changed["run"] is True and changed["reason_code"] == "CONDITION_CHANGED"
    assert changed["supersedes"] == first.fingerprint
    record(reg, build="2027.0.1")
    assert reg.should_probe(case_id="AC-081", build="2027.0.1", contract="c" * 64,
                            fixture="U07")["run"] is False


def test_resolution_is_an_append_not_an_edit(tmp_path):
    reg = registry(tmp_path)
    first = record(reg)
    resolved = reg.resolve(case_id="AC-081", build="2026.1.149.58486", contract="c" * 64,
                           fixture="U07", supersedes=first.fingerprint,
                           evidence={"fixture_added": "U07"})
    assert resolved.state == "resolved" and resolved.supersedes == first.fingerprint
    rows = json.loads((tmp_path / "blockers.json").read_text(encoding="utf-8"))["records"]
    assert len(rows) == 2 and rows[0] == first.to_dict()          # the original record survives
    assert reg.should_probe(case_id="AC-081", build="2026.1.149.58486", contract="c" * 64,
                            fixture="U07")["reason_code"] == "CONDITION_RESOLVED"
    with pytest.raises(ValueError, match="BLOCKER_ALREADY_RECORDED"):
        record(reg)
    with pytest.raises(ValueError, match="SUPERSEDES_REQUIRED"):
        reg.resolve(case_id="AC-081", build="b", contract="c", fixture="f", supersedes="")


def test_registry_feeds_the_applicability_engine(tmp_path):
    reg = registry(tmp_path)
    record(reg)
    blockers = reg.applicability_blockers()
    assert blockers["AC-081"]["condition"] == "motion fixture absent"
    from marvd_mcp.qualification import ApplicabilityRecord

    record_row = ApplicabilityRecord(case_id="AC-081", capability="animation", evidence_id="ev-1",
                                     evidence_sha256="e" * 64, test_id="tests/x.py",
                                     test_revision="rev", assertions=("a",),
                                     closure={"tests/x.py": "d" * 64})
    report = evaluate_applicability([record_row], changes={"docs/x.md": "c" * 64},
                                    blockers=blockers)
    assert report["decisions"][0]["decision"] == "blocked"


def test_motion_manifest_records_missing_fixtures_instead_of_hiding_them():
    payload = json.loads((FIXTURES / "motion_manifest.json").read_text(encoding="utf-8"))
    missing = [row for row in payload["fixtures"] if not row["provided"]]
    assert missing and all(row["requires"] for row in missing)
    assert all(row.get("covers") for row in payload["fixtures"])


def test_obj_snapshot_reports_geometry_without_a_quality_claim(tmp_path):
    obj = tmp_path / "garment.obj"
    obj.write_text("# exported by MD\nv 0 0 0\nv 10 0 0\nv 10 20 0\nv 0 20 0\n"
                   "f 1 2 3\nf 1 3 4\n", encoding="utf-8")
    snapshot = observe_mesh(obj).as_dict()
    assert snapshot["format"] == "wavefront_obj"
    assert snapshot["vertices"] == 4 and snapshot["faces"] == 2
    assert snapshot["extents"]["x"] == {"min": 0.0, "max": 10.0, "size": 10.0}
    assert snapshot["extents"]["y"]["size"] == 20.0
    assert snapshot["center"] == [5.0, 10.0, 0.0]
    assert snapshot["quality_claim"] == "none"
    assert "collision" in snapshot["limitation"]
    assert len(snapshot["sha256"]) == 64


def test_mesh_json_and_unsupported_formats_are_handled_honestly(tmp_path):
    mesh = tmp_path / "mesh.json"
    mesh.write_text(json.dumps({"points": [{"x": 0, "y": 0, "z": 0}, [2, 2, 2]],
                                "faces": 1}), encoding="utf-8")
    snapshot = observe_mesh(mesh).as_dict()
    assert snapshot["vertices"] == 2 and snapshot["faces"] == 1
    assert snapshot["extents"]["z"]["size"] == 2.0
    unsupported = tmp_path / "garment.usd"
    unsupported.write_bytes(b"#usda 1.0")
    report = observe_mesh(unsupported).as_dict()
    assert report["quality_claim"] == "none"
    assert report["field_errors"] == {"format": "UNSUPPORTED_FORMAT"}
    assert report["prerequisite"]
    with pytest.raises(FileNotFoundError):
        observe_mesh(tmp_path / "missing.obj")
    big = tmp_path / "big.obj"
    big.write_text("v 0 0 0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="MESH_FILE_TOO_LARGE"):
        observe_mesh(big, max_bytes=1)
    empty = tmp_path / "empty.obj"
    empty.write_text("# nothing\n", encoding="utf-8")
    with pytest.raises(ValueError, match="MESH_OBJ_EMPTY"):
        observe_mesh(empty)
