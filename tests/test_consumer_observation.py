"""Consumer measurements on existing exports, with no MD involved (R6/R7 consumer path)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from marvd_mcp.artifacts.usd_mesh_consumer import UsdMeshConsumer  # noqa: E402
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
    assert dimensions[0] == pytest.approx(1.0)      # 100 stage units * 0.01 m/unit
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
