"""Offline coverage for the explicit USD point-normal compatibility derivative."""

from __future__ import annotations

import hashlib
import json

import pytest

pxr = pytest.importorskip("pxr")
from pxr import Sdf, Usd, UsdGeom, Vt  # noqa: E402

from marvd_mcp import cli  # noqa: E402
from marvd_mcp.artifacts.usd_normalization import (  # noqa: E402
    POLICY,
    normalize_usd_normals,
    with_usd_normals_compatibility,
)
from marvd_mcp.artifacts.usd_normals import prove_point_normals  # noqa: E402
from marvd_mcp.presets.export_profiles import ExportError  # noqa: E402

# Two triangles of a flat square in z=0, wound counter-clockwise (+Z normals).
POINTS = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
COUNTS = [3, 3]
INDICES = [0, 1, 2, 0, 2, 3]
UP = [(0, 0, 1)] * 4


def _write(
    path,
    *,
    normals=UP,
    interpolation="faceVarying",
    counts=COUNTS,
    indices=INDICES,
    points=POINTS,
    samples=None,
    primvar=False,
    default=True,
):
    stage = Usd.Stage.CreateNew(str(path))
    mesh = UsdGeom.Mesh.Define(stage, "/Root/Garment")
    mesh.CreateFaceVertexCountsAttr(counts)
    mesh.CreateFaceVertexIndicesAttr(indices)
    points_attr, normals_attr = mesh.CreatePointsAttr(), mesh.CreateNormalsAttr()
    if default:
        points_attr.Set(points)
        normals_attr.Set(normals)
    for time, (sample_points, sample_normals) in (samples or {}).items():
        points_attr.Set(sample_points, time)
        normals_attr.Set(sample_normals, time)
    mesh.SetNormalsInterpolation(interpolation)
    if primvar:
        UsdGeom.PrimvarsAPI(mesh).CreatePrimvar(
            "normals", Sdf.ValueTypeNames.Normal3fArray, UsdGeom.Tokens.faceVarying
        ).Set([(0, 0, 1)] * len(indices))
    stage.GetRootLayer().Save()
    return path


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _reason(excinfo):
    return excinfo.value.reason_code


def test_point_normals_are_expanded_into_a_separate_copy_and_source_is_untouched(tmp_path):
    source = _write(tmp_path / "garment.usda")
    before = source.read_bytes()

    result = normalize_usd_normals(source, expected_sha256=_sha(source))

    assert source.read_bytes() == before
    target = tmp_path / result["compatibility_artifact_path"]
    assert target.parent == tmp_path and target != source
    assert target.name.startswith("garment.normals-compatible-") and target.suffix == ".usdc"
    assert result["native_artifact_path"] == str(source)
    assert result["compatibility_artifact"]["sha256"] == _sha(target)
    assert not list(tmp_path.glob(".usd-normals-*")), "temporary export must be removed"

    layer = Sdf.Layer.FindOrOpen(str(target))
    normals = layer.GetAttributeAtPath("/Root/Garment.normals")
    assert normals.GetInfo("interpolation") == "faceVarying"
    assert len(normals.default) == len(INDICES)
    assert all(tuple(value) == (0, 0, 1) for value in normals.default)
    embedded = json.loads(layer.customLayerData["marvdNormalCompatibility"])
    assert embedded == result["provenance"]
    assert embedded["policy"] == POLICY
    assert embedded["source_artifact"]["sha256"] == _sha(source)
    assert embedded["native_receipt_upgraded"] is False
    (row,) = embedded["meshes"]
    assert row["mesh"] == "/Root/Garment" and row["expanded_samples"] == 1
    assert row["output_normal_count_range"] == [6, 6]
    assert row["association"].startswith("area_weighted")


def test_every_time_sample_is_proven_and_expanded_through_authored_indices(tmp_path):
    lifted = [(x, y, 1.0) for x, y, _ in POINTS]
    source = _write(
        tmp_path / "anim.usda",
        default=False,
        samples={1.0: (POINTS, UP), 2.0: (lifted, UP)},
    )

    result = normalize_usd_normals(source)

    layer = Sdf.Layer.FindOrOpen(result["compatibility_artifact_path"])
    path = Sdf.Path("/Root/Garment.normals")
    assert list(layer.ListTimeSamplesForPath(path)) == [1.0, 2.0]
    for time in (1.0, 2.0):
        assert len(layer.QueryTimeSample(path, time)) == len(INDICES)
    (row,) = result["provenance"]["meshes"]
    assert row["time_samples"] == [1.0, 2.0] and row["samples_checked"] == 2
    assert row["default_checked"] is False


def test_a_sample_whose_normals_disagree_with_geometry_fails_and_leaves_no_copy(tmp_path):
    flipped = [(0, 0, -1)] * 4
    source = _write(
        tmp_path / "bad.usda", default=False, samples={1.0: (POINTS, UP), 2.0: (POINTS, flipped)}
    )

    with pytest.raises(ExportError) as excinfo:
        normalize_usd_normals(source)

    assert _reason(excinfo) == "USD_NORMALS_ASSOCIATION_UNPROVEN"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["bad.usda"]


def test_normals_primvar_is_refused_instead_of_shadowed(tmp_path):
    # Regression: iterating the Sdf attribute proxy yields specs, not names, so
    # the primvars:normals guard never fired and a stale `normals` was rewritten.
    source = _write(tmp_path / "primvar.usda", primvar=True)

    with pytest.raises(ExportError) as excinfo:
        normalize_usd_normals(source)

    assert _reason(excinfo) == "USD_NORMALS_NORMAL_PRIMVAR_UNSUPPORTED"


def test_already_matching_cardinality_is_not_rewritten(tmp_path):
    source = _write(tmp_path / "vertex.usda", interpolation="vertex")

    with pytest.raises(ExportError) as excinfo:
        normalize_usd_normals(source)

    assert _reason(excinfo) == "USD_NORMALS_NO_ELIGIBLE_MISMATCH"


def test_vertex_interpolation_with_wrong_count_is_unsupported(tmp_path):
    source = _write(tmp_path / "short.usda", interpolation="vertex", normals=UP[:3])

    with pytest.raises(ExportError) as excinfo:
        normalize_usd_normals(source)

    assert _reason(excinfo) == "USD_NORMALS_CARDINALITY_UNSUPPORTED"


def test_quads_are_not_associated(tmp_path):
    grid = [(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0)]
    source = _write(
        tmp_path / "quad.usda",
        points=grid,
        normals=[(0, 0, 1)] * 6,
        counts=[4, 4],
        indices=[0, 1, 4, 3, 1, 2, 5, 4],
    )

    with pytest.raises(ExportError) as excinfo:
        normalize_usd_normals(source)

    assert _reason(excinfo) == "USD_NORMALS_TRIANGLE_TOPOLOGY_REQUIRED"


def test_source_hash_and_location_are_enforced(tmp_path, monkeypatch):
    source = _write(tmp_path / "garment.usda")
    with pytest.raises(ExportError) as excinfo:
        normalize_usd_normals(source, expected_sha256="0" * 64)
    assert _reason(excinfo) == "USD_NORMALS_NATIVE_ARTIFACT_CHANGED"

    monkeypatch.chdir(tmp_path)
    with pytest.raises(ExportError) as excinfo:
        normalize_usd_normals(source.relative_to(tmp_path))
    assert _reason(excinfo) == "USD_NORMALS_LOCAL_ABSOLUTE_SOURCE_REQUIRED"

    other = tmp_path / "garment.obj"
    other.write_text("v 0 0 0\n", encoding="utf-8")
    with pytest.raises(ExportError) as excinfo:
        normalize_usd_normals(other)
    assert _reason(excinfo) == "USD_NORMALS_FORMAT_UNSUPPORTED"


def test_cancellation_is_checked_before_reading(tmp_path):
    source = _write(tmp_path / "garment.usda")
    with pytest.raises(ExportError) as excinfo:
        normalize_usd_normals(source, cancel=lambda: True)
    assert _reason(excinfo) == "USD_NORMALS_CANCELLED"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["garment.usda"]


def test_a_derived_copy_is_not_derived_again(tmp_path):
    source = _write(tmp_path / "garment.usda")
    first = normalize_usd_normals(source)
    layer = Sdf.Layer.FindOrOpen(first["compatibility_artifact_path"])
    data = dict(layer.customLayerData)
    # Reauthor point-cardinality normals but keep the provenance marker.
    copy = _write(tmp_path / "copy.usda")
    copy_layer = Sdf.Layer.FindOrOpen(str(copy))
    copy_layer.customLayerData = data
    copy_layer.Save()

    with pytest.raises(ExportError) as excinfo:
        normalize_usd_normals(copy)
    assert _reason(excinfo) == "USD_NORMALS_ALREADY_DERIVED"


@pytest.mark.parametrize(
    ("points", "indices", "normals", "reason"),
    [
        (POINTS, [0, 0, 1, 0, 2, 3], UP, "USD_NORMALS_DEGENERATE_TRIANGLE"),
        (POINTS + [(5, 5, 5)], INDICES, UP + [(0, 0, 1)], "USD_NORMALS_UNASSOCIATED_POINT"),
        (POINTS, INDICES, UP[:3] + [(0, 0, 0)], "USD_NORMALS_UNASSOCIATED_POINT"),
        (POINTS, INDICES, UP[:3] + [(0, 0, float("nan"))], "USD_NORMALS_NONFINITE_VALUE"),
        (POINTS[:3] + [(0, 0, 0)], INDICES, UP, "USD_NORMALS_DEGENERATE_TRIANGLE"),
    ],
)
def test_geometric_proof_refuses_unassociable_geometry(points, indices, normals, reason):
    with pytest.raises(ExportError) as excinfo:
        prove_point_normals(points, COUNTS, indices, normals)
    assert _reason(excinfo) == reason


def test_geometric_proof_accepts_unnormalized_agreeing_normals_with_float32_arrays():
    error = prove_point_normals(
        Vt.Vec3fArray(POINTS),
        Vt.IntArray(COUNTS),
        Vt.IntArray(INDICES),
        Vt.Vec3fArray([(0, 0, 3)] * 4),
    )
    assert error == 0.0


def test_geometric_proof_never_accepts_count_match_alone():
    with pytest.raises(ExportError) as excinfo:
        prove_point_normals(POINTS, COUNTS, INDICES, [(0, 0, 1)] * 6)
    assert _reason(excinfo) == "USD_NORMALS_POINT_CARDINALITY_REQUIRED"


def _native(source, **overrides):
    report = {
        "status": "completed",
        "complete": True,
        "artifact_path": str(source),
        "usd_export": {"verification": {"files": [{"path": str(source), "sha256": _sha(source)}]}},
    }
    report.update(overrides)
    return report


def test_decoration_keeps_the_native_export_and_adds_the_derivative(tmp_path):
    source = _write(tmp_path / "garment.usda")
    native = _native(source)

    result = with_usd_normals_compatibility(native, source)

    assert result["complete"] is True and result["status"] == "completed"
    assert result["native_export"] is native
    assert result["usd_normals_compatibility"]["native_artifact_path"] == str(source)


def test_incomplete_native_export_is_returned_unchanged(tmp_path):
    native = {"status": "failed", "complete": False}
    assert with_usd_normals_compatibility(native, tmp_path / "x.usda") is native


@pytest.mark.parametrize(
    ("mutate", "status", "reason"),
    [
        (
            lambda native: native["usd_export"]["verification"].update(files=[]),
            "failed",
            "USD_NORMALS_NATIVE_ARTIFACT_HASH_REQUIRED",
        ),
        (
            lambda native: native["usd_export"]["verification"]["files"][0].update(sha256="0" * 64),
            "failed",
            "USD_NORMALS_NATIVE_ARTIFACT_CHANGED",
        ),
    ],
)
def test_failed_derivative_never_upgrades_the_native_export(tmp_path, mutate, status, reason):
    source = _write(tmp_path / "garment.usda")
    native = _native(source)
    mutate(native)

    result = with_usd_normals_compatibility(native, source)

    assert result["status"] == status and result["complete"] is False
    assert result["reason_code"] == reason
    assert result["native_export"] is native and native["complete"] is True
    assert result["usd_normals_compatibility"]["status"] == status


def test_cancelled_derivative_is_reported_as_cancelled(tmp_path):
    source = _write(tmp_path / "garment.usda")
    result = with_usd_normals_compatibility(_native(source), source, cancel=lambda: True)
    assert result["status"] == "cancelled" and result["complete"] is False
    assert result["reason_code"] == "USD_NORMALS_CANCELLED"


def test_cli_creates_the_copy_and_reports_failures_as_json(tmp_path, capsys):
    source = _write(tmp_path / "garment.usda")

    assert cli.main(["normalize-usd-normals", str(source)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "completed"
    assert output["native_artifact_path"] == str(source)

    vertex = _write(tmp_path / "vertex.usda", interpolation="vertex")
    assert cli.main(["normalize-usd-normals", str(vertex)]) == 2
    assert "USD_NORMALS_NO_ELIGIBLE_MISMATCH" in json.loads(capsys.readouterr().out)["error"]
