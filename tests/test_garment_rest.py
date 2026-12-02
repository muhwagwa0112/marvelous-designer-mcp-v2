"""Direct planar geometry and parent-bound lineage boundary, without native MD."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from marvd_mcp.adapters.pattern import PatternSpec
from marvd_mcp.adapters.sewing import LengthPolicy
from marvd_mcp.garment_observation import GarmentMeasurementObserver
from marvd_mcp.garment_quality import acquire_rest_correspondence, triangle_strain
from marvd_mcp.garment_rest import (
    GarmentPlanarRestObserver,
    RestCaptureUnavailable,
    _expected_anchors,
    _hash,
    _source_paths,
    fit_planar_panel,
)
from marvd_mcp.geometry.model import contour_from_points
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.shared.codec import digest
from marvd_mcp.workflows.recipes import EdgeTarget, Recipe, RecipeSeam, StageExecutionContext


def geometry():
    pattern = PatternSpec(
        "front",
        "Front",
        contour_from_points(
            [(0, 0), (20, 0), (20, 10), (0, 10)], unit="mm", closed=True, prefix="edge"
        ),
    )
    seam = RecipeSeam(
        "seam",
        EdgeTarget("front", "edge:0", reverse=True, normalized_arc_interval=(0.25, 0.75)),
        EdgeTarget("front", "edge:2"),
        LengthPolicy("ease", 0.6, "reject"),
    )
    recipe = Recipe("test", (pattern,), (seam,))
    points = [(0, 0), (5, 0), (15, 0), (20, 0), (20, 10), (0, 10)]
    mesh = {
        "vertices": [[100 + x, 200, 300 + y] for x, y in points],
        "faces": [[0, 1, 5], [1, 2, 5], [2, 4, 5], [2, 3, 4]],
        "source_vertex_indices": list(range(6)),
        "source_face_indices": list(range(4)),
        "index_scope": "single_export",
        "native_target": {"target_id": "front", "native_index": 0},
    }
    expected, _ = _expected_anchors(pattern, recipe.seams)
    receipt = [{"independently_observed": "test boundary, never installed host qualification"}]
    anchors = [
        {
            "key": list(key),
            "point_mm": list(point),
            "vertex_index": points.index(point),
            "validation_receipts": receipt,
        }
        for key, point in expected.items()
    ]
    row = {
        "source_paths_sha256": digest(_source_paths(pattern)),
        "anchors": anchors,
        "native_target": mesh["native_target"],
        "validation_receipts": receipt,
        "normal_world3d": [0, -1, 0],
        "normal_validation_receipts": receipt,
        "boundary_validation_receipts": receipt,
        "boundary_samples": [
            {"shape_id": "outline", "edge_id": "edge:0", "t": x / 20, "vertex_index": i}
            for i, x in enumerate([0, 5, 15, 20])
        ]
        + [
            {"shape_id": "outline", "edge_id": "edge:1", "t": 1, "vertex_index": 4},
            {"shape_id": "outline", "edge_id": "edge:2", "t": 1, "vertex_index": 5},
        ],
        "grainline": {
            "vector_rest2d": [0, 2],
            "vector_world3d": [0, 0, 1],
            "validation_receipts": receipt,
        },
    }
    return recipe, mesh, row


def test_planar_capture_checks_corners_scale_plane_seam_direction_and_native_grain():
    recipe, mesh, qualification = geometry()

    def fit(m=mesh, q=qualification):
        return fit_planar_panel(
            m,
            pattern=recipe.patterns[0],
            seams=recipe.seams,
            requested_grainline=[0, 1],
            qualification=q,
        )

    result = fit()
    assert result["grainline"] == [0, 2]  # Actual observation, not requested unit vector.
    for face, corners in zip(mesh["faces"], result["face_rest2d"], strict=False):
        strain = triangle_strain(corners, [mesh["vertices"][i] for i in face], result["grainline"])
        assert strain["warp_strain"] == pytest.approx(0)
        assert strain["weft_strain"] == pytest.approx(0)
    wrong_scale = deepcopy(mesh)
    wrong_scale["vertices"] = [
        [100 + 2 * (x - 100), y, 300 + 2 * (z - 300)] for x, y, z in mesh["vertices"]
    ]
    with pytest.raises(RestCaptureUnavailable, match="RIGID_SCALE"):
        fit(wrong_scale)
    wrong_plane = deepcopy(mesh)
    wrong_plane["vertices"][1][1] += 1
    with pytest.raises(RestCaptureUnavailable, match="ANCHOR_MISMATCH|NOT_PLANAR"):
        fit(wrong_plane)
    reversed_seam = deepcopy(qualification)
    start = next(
        row for row in reversed_seam["anchors"] if row["key"] == ["seam", "seam", "first", "start"]
    )
    start["vertex_index"] = 1  # Reverse traversal starts at 15 mm, not 5 mm.
    with pytest.raises(RestCaptureUnavailable, match="ANCHOR_MISMATCH"):
        fit(q=reversed_seam)
    reversed_grain = deepcopy(qualification)
    reversed_grain["grainline"]["vector_rest2d"] = [0, -2]
    with pytest.raises(RestCaptureUnavailable, match="GRAINLINE"):
        fit(q=reversed_grain)
    reversed_normal = deepcopy(qualification)
    reversed_normal["normal_world3d"] = [0, 1, 0]
    with pytest.raises(RestCaptureUnavailable, match="DIRECTION"):
        fit(q=reversed_normal)


def test_source_route_refuses_before_export_then_keeps_rest_only_for_admitted_exact_lineage():
    recipe, mesh, panel = geometry()
    session = SimpleNamespace(evidence_origin="md_native")  # Unit boundary; no host qualified.
    scope = {
        "session_id": "session",
        "document_id": "doc",
        "document_generation": 1,
        "instance": {"pid": 1},
        "runtime_fingerprint": "build",
        "document_epoch": 1,
        "mesh_epoch": 2,
    }
    measurement = object.__new__(GarmentMeasurementObserver)
    measurement.session, measurement.configs, measurement.records = (
        session,
        {"garment": {}, "avatar": {}},
        [],
    )
    measurement._snapshot = lambda context: ({}, deepcopy(scope))
    profiles = {role: digest(config) for role, config in measurement.configs.items()}
    admitted = {}
    calls = []
    observation = {
        "scope": deepcopy(scope),
        "measurement_profiles": profiles,
        "garments": {"front": mesh},
        "document_id": "doc",
        "document_epoch": 1,
        "mesh_epoch": 2,
        "build_key": "build",
        "identity_verified": True,
        "source_receipts": [{"export_request": "authenticated boundary"}],
        "remaining": ["REST_CORRESPONDENCE_UNAVAILABLE"],
        "rest_correspondence": None,
    }

    def admit(value):
        admitted["object"], admitted["digest"] = value, _hash(value)
        return value

    def observe(*args, **kwargs):
        calls.append(kwargs)
        return admit(deepcopy(observation))

    measurement.observe = observe
    measurement.admits = lambda value: (
        value is admitted.get("object") and _hash(value) == admitted.get("digest")
    )
    context = StageExecutionContext(
        session,
        SimpleNamespace(call=lambda *a, **k: None),
        object(),
        {"valid": True},
        (),
        {"operations": []},
        (digest(scope["instance"]), "doc"),
    )
    plan = SimpleNamespace(
        recipe=recipe,
        plan_id="plan",
        spec=SimpleNamespace(
            avatar_ref="avatar",
            panels=[SimpleNamespace(id="front", grainline=SimpleNamespace(x=0, y=1))],
        ),
    )
    source = GarmentPlanarRestObserver(session, measurement)
    with pytest.raises(RestCaptureUnavailable, match="SOURCE_QUALIFICATION"):
        source.capture(context, plan)
    assert calls == []
    receipt = [{"independent_validation": "test boundary"}]
    qualification = {
        "contract": "verified_planar_rest_v1",
        "scope": deepcopy(scope),
        "profiles": profiles,
        "validation_receipts": receipt,
        "panels": {"front": panel},
        "pristine_state": {
            "state": "undeformed_before_arrangement",
            "validation_receipts": receipt,
        },
        "vertex_order_retention": {
            "contract": "independently_verified_export_vertex_order_v1",
            "through_simulation": True,
            "build_key": "build",
            "garment_profile_sha256": profiles["garment"],
            "validation_receipts": receipt,
        },
    }
    source.qualification = ObservedSnapshot(qualification, session)
    source.capture(context, plan)
    current = deepcopy(observation)
    current["garments"]["front"]["vertices"][2][1] += (
        2  # Drape moves positions, not identity/order.
    )
    admit(current)
    attached = source.attach(current, context=context)
    rest, reason = acquire_rest_correspondence(attached)
    assert reason is None and rest["route"] == "verified_planar_capture"
    assert attached["garments"]["front"]["grainline"] == [0, 2]
    forged = deepcopy(current)
    assert source.attach(forged, context=context)["rest_correspondence"] is None
    reordered = deepcopy(current)
    reordered["garments"]["front"]["source_vertex_indices"][0:2] = [1, 0]
    admit(reordered)
    assert source.attach(reordered, context=context)["rest_correspondence"] is None
    admit(current)
    scope["mesh_epoch"] += 1
    assert source.attach(current, context=context)["rest_correspondence"] is None
    assert any("STALE" in reason for reason in source.attach(current, context=context)["remaining"])
