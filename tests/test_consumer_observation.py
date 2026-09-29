"""Consumer measurements on existing exports, with no MD involved (R6/R7 consumer path)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from marvd_mcp.artifacts.usd_mesh_consumer import UsdMeshConsumer  # noqa: E402
from marvd_mcp.observation.conditions import (  # noqa: E402
    Condition,
    proof_scope_outcome,
    scoped_outcome,
)
from marvd_mcp.observation.mesh_snapshot import observe_export_proxy  # noqa: E402
from marvd_mcp.qualification.fixtures import MOTION_FRAMES, generate_owned_fixture_set  # noqa: E402
from scripts.verify_existing_exports import discover  # noqa: E402

pxr = pytest.importorskip("pxr")


def make_stage(tmp_path, *, meters_per_unit=0.01, points=None):
    from pxr import Usd, UsdGeom

    path = tmp_path / "export.usda"
    stage = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageMetersPerUnit(stage, meters_per_unit)
    mesh = UsdGeom.Mesh.Define(stage, "/Garment/Panel")
    mesh.CreatePointsAttr(points or [(0, 0, 0), (100, 0, 0), (100, 50, 0), (0, 50, 0)])
    mesh.CreateFaceVertexCountsAttr([4])
    mesh.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    stage.GetRootLayer().Save()
    return path


def test_installed_openusd_measures_an_export_in_metres(tmp_path):
    source = make_stage(tmp_path)
    consumer = UsdMeshConsumer(consumer_id="test-openusd", evidence_root=tmp_path / "evidence")
    result = consumer(source, {})
    assert result["state"] == "passed", result
    assert result["reason_code"] is None if "reason_code" in result else True
    measurements = result["measurements"]
    assert measurements["format"] == "usd" and measurements["mesh_count"] == 1
    assert measurements["scene_meters_per_unit"] == 0.01
    dimensions = measurements["meshes"][0]["dimensions"]
    assert dimensions[0] == pytest.approx(1.0)  # 100 stage units * 0.01 m/unit
    assert dimensions[1] == pytest.approx(0.5)
    assert measurements["meshes"][0]["vertices"] == 4
    assert Path(result["evidence_path"]).is_file()


def test_usd_consumer_refuses_other_formats_and_missing_input(tmp_path):
    consumer = UsdMeshConsumer(consumer_id="test-openusd", evidence_root=tmp_path / "evidence")
    other = tmp_path / "mesh.obj"
    other.write_text("v 0 0 0\n", encoding="utf-8")
    assert consumer(other, {})["reason_code"] == "CONSUMER_FORMAT_UNSUPPORTED"
    with pytest.raises(FileNotFoundError):
        consumer(tmp_path / "missing.usd", {})


def test_export_discovery_filters_suffixes_and_respects_the_limit(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    for name in ("one.obj", "two.usd", "three.fbx", "notes.txt"):
        (tmp_path / "a" / name).write_text("x", encoding="utf-8")
    (tmp_path / "b" / "four.usda").write_text("x", encoding="utf-8")
    found = discover([tmp_path], limit=10)
    assert sorted(path.name for path in found) == ["four.usda", "one.obj", "three.fbx", "two.usd"]
    assert len(discover([tmp_path], limit=2)) == 2
    assert discover([tmp_path / "absent"], limit=3) == []


def test_cd067_a_missing_consumer_keeps_the_check_structural(tmp_path):
    obj = tmp_path / "proxy.obj"
    obj.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    structural = observe_export_proxy(obj)
    assert structural["structure_only"] is True and structural["consumer_verified"] is False
    assert structural["quality_claim"] == "none"
    verified = observe_export_proxy(obj, consumer_available=True)
    assert verified["consumer_verified"] is True and verified["structure_only"] is False
    assert verified["observation"]["vertices"] == 3
    with pytest.raises(FileNotFoundError):
        observe_export_proxy(tmp_path / "absent.obj")


def test_cd068_proxy_numbers_never_claim_solver_quality(tmp_path):
    usd = tmp_path / "cache.usda"
    generate_owned_fixture_set(tmp_path / "own")
    usd.write_text(
        (tmp_path / "own" / "cache-validator.usda").read_text(encoding="utf-8"), encoding="utf-8"
    )
    observed = observe_export_proxy(usd, consumer_available=False)
    assert observed["observation"]["time_samples"] == MOTION_FRAMES
    assert observed["format"] == "usda"
    assert observed["native_fit"] == "not_claimed"
    assert observed["collision_accuracy"] == "not_claimed"
    claimed = observe_export_proxy(usd, native_fit_observed=True)
    assert claimed["native_fit"] == "observed_by_caller" and claimed["quality_claim"] == "none"


def test_cd066_a_user_input_condition_becomes_a_scope_outcome():
    condition = Condition(
        source_id="U07",
        question="Which motion source is authoritative?",
        owner="user",
        resolve_with="user_supplied_motion",
        block_scope="animation",
        build="build",
        contract="contract",
        fixture="motion",
        requires_user_input=True,
    )
    outcome = scoped_outcome(condition)
    assert outcome["status"] == "NOT_RUN_AUTH" and outcome["native_calls"] == 0
    assert "credentials" in outcome["note"]
    native = Condition(
        source_id="U09",
        question="Does the solver fit the cloth?",
        owner="R6",
        resolve_with="native_host",
        block_scope="simulation",
        build="build",
        contract="contract",
        fixture="cloth",
        prerequisites=("owned_fixture_checkpoint",),
    )
    assert scoped_outcome(native)["status"] == "NOT_RUN_ENVIRONMENT"
    resolved = proof_scope_outcome(native, {"verified": True, "native_calls": 1})
    assert resolved["status"] == "resolved" and resolved["native_calls"] == 1
    unresolved = proof_scope_outcome(native, {"verified": False})
    assert unresolved["status"] == "INCONCLUSIVE"
