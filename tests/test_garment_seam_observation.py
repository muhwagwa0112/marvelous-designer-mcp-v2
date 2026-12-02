"""Concrete native-read/rest-chain join against real export format at a fake native boundary."""

import json
import math
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.adapters.pattern import PatternSpec
from marvd_mcp.adapters.sewing import LengthPolicy
from marvd_mcp.garment_observation import GarmentMeasurementObserver
from marvd_mcp.garment_quality import evaluate
from marvd_mcp.garment_rest import (
    GarmentPlanarRestObserver,
    RestCaptureUnavailable,
    _boundary_chains,
    _expected_anchors,
    _hash,
    _point,
    _source_paths,
)
from marvd_mcp.garment_seam_observation import GarmentSeamMeasurementObserver
from marvd_mcp.garment_seam_quality import measure_seam_gaps
from marvd_mcp.geometry.model import Contour, Point, Segment
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.workflows.recipes import EdgeTarget, Recipe, RecipeSeam, StageExecutionContext


def test_concrete_source_reads_native_partners_and_all_current_boundary_points(tmp_path):
    fixture = (
        Path(__file__).parent
        / "fixtures/host-evidence/sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49"
    )
    document = json.loads((fixture / "patterns-after.json").read_text(encoding="utf-8-sig"))
    patterns = []
    for name, shape in zip(("front", "back"), document["PatternList"], strict=False):
        edges = tuple(
            Segment(
                line["ID"],
                Point(**line["PointList"][0]["Position"]),
                Point(**line["PointList"][1]["Position"]),
            )
            for line in shape["ShapeInfo"]["LineList"]
        )
        patterns.append(PatternSpec(name, shape["Name"], Contour(edges, "mm", True)))
    seam = RecipeSeam(
        "side",
        EdgeTarget("front", patterns[0].outline.segments[1].id),
        EdgeTarget("back", patterns[1].outline.segments[3].id, reverse=True),
        LengthPolicy("match", 0.001, "reject"),
    )
    recipe = Recipe("recipe", tuple(patterns), (seam,))
    scope = {
        "session_id": "session",
        "document_id": "doc",
        "document_generation": 1,
        "instance": {"pid": 1},
        "runtime_fingerprint": "build",
        "document_epoch": 1,
        "mesh_epoch": 1,
    }
    receipt = [{"independent_proof": "unit boundary; no installed host qualification"}]
    points = {
        "front": [(0, 0), (100, 0), (100, 75), (100, 150), (0, 150)],
        "back": [(200, 0), (300, 0), (300, 150), (200, 150), (200, 75)],
    }
    meshes, qualifications = {}, {}
    for index, pattern in enumerate(patterns):
        panel_points = points[pattern.id]
        target = {"target_id": pattern.id, "native_index": index, "native_name": pattern.name}
        meshes[pattern.id] = {
            "vertices": [[x, y, 0] for x, y in panel_points],
            "faces": [[0, 1, 4], [1, 2, 4], [2, 3, 4]],
            "native_target": target,
            "source_vertex_indices": list(range(5)),
            "source_face_indices": list(range(3)),
            "index_scope": "export",
        }
        expected, _ = _expected_anchors(pattern, recipe.seams)
        anchors = [
            {
                "key": list(key),
                "vertex_index": panel_points.index(point),
                "point_mm": list(point),
                "validation_receipts": receipt,
            }
            for key, point in expected.items()
        ]
        samples = []
        for edge in pattern.outline.segments:
            for t in (0, 0.5, 1):
                point = _point(edge, t)
                if point in panel_points:
                    samples.append(
                        {
                            "shape_id": "outline",
                            "edge_id": edge.id,
                            "t": t,
                            "vertex_index": panel_points.index(point),
                        }
                    )
        qualifications[pattern.id] = {
            "anchors": anchors,
            "boundary_samples": samples,
            "native_target": target,
            "source_paths_sha256": digest(_source_paths(pattern)),
            "validation_receipts": receipt,
            "boundary_validation_receipts": receipt,
            "normal_world3d": [0, 0, 1],
            "normal_validation_receipts": receipt,
            "grainline": {
                "vector_rest2d": [0, 2],
                "vector_world3d": [0, 1, 0],
                "validation_receipts": receipt,
            },
        }
    state = {"mode": "ok", "native": [], "raw": None}

    def information(index):
        shape = document["PatternList"][index]
        edges = shape["ShapeInfo"]["LineList"]
        starts = [line["PointList"][0]["Position"] for line in edges]
        return {
            "Pattern InputInformation": [
                {
                    "Pattern name": shape["Name"],
                    "Children Information": [
                        {"Children shape count": 1},
                        {
                            "Shape type": "Base Line",
                            "Shape index": 0,
                            "PointList": [
                                {"Point count": 4},
                                *[
                                    {
                                        "Point index": i,
                                        "Point positionX": p["x"],
                                        "Point positionY": p["y"],
                                    }
                                    for i, p in enumerate(starts)
                                ],
                            ],
                            "LineList": [
                                {"Line count": 4},
                                *[
                                    {
                                        "Line index": i,
                                        "Line type": "Straight type",
                                        "Line length": math.dist(
                                            (starts[i]["x"], starts[i]["y"]),
                                            (starts[(i + 1) % 4]["x"], starts[(i + 1) % 4]["y"]),
                                        ),
                                    }
                                    for i in range(4)
                                ],
                            ],
                        },
                    ],
                }
            ]
        }

    required = {
        "api.pattern_api." + name: {}
        for name in (
            "GetPatternInputInformation",
            "GetLineLength.internal",
            "GetSeamlinePairGroupCount",
            "ExportPatternJSON",
        )
    }

    from marvd_mcp.shared.build_qualification import LEGACY_EXECUTABLE

    runtime = json.loads((fixture.parent / "policy-preparation-probe-runtime.json").read_bytes())
    scope["instance"]["executable_identity"] = LEGACY_EXECUTABLE

    class Session:
        evidence_origin, instance, topology_epoch = "md_native", scope["instance"], 1
        _runtime_snapshot = runtime
        bridge = SimpleNamespace(output_roots=[tmp_path], bindings=required)

        def inspect(self):
            return ObservedSnapshot(
                {
                    "instance": self.instance,
                    "document_id": "doc",
                    "topology_epoch": 1,
                    "patterns": [
                        {
                            "index": i,
                            "name": pattern.name,
                            "resolution": "resolved",
                            "information": information(i),
                        }
                        for i, pattern in enumerate(patterns)
                    ],
                },
                self,
            )

    session = Session()

    def native_call(key, operation, **options):
        state["native"].append((key, operation))
        function, args = operation["function"], operation["args"]
        if function == "GetPatternInputInformation":
            value = information(args[0])
        elif function == "GetLineLength":
            value = information(args[0])["Pattern InputInformation"][0]["Children Information"][1][
                "LineList"
            ][args[-1] + 1]["Line length"]
        elif function == "GetSeamlinePairGroupCount":
            value = 1
        else:
            payload = deepcopy(document)
            if state["mode"] == "wrong_direction":
                end = payload["SeamLinePairGroupList"][0]["PairList"][0]["Second"]
                end.update(Direction=True, LengthParam={"fStart": 0.69999999, "fEnd": 1.0})
            if state["mode"] == "wrong_interval":
                payload["SeamLinePairGroupList"][0]["PairList"][0]["First"]["LengthParam"] = {
                    "fStart": 0.23,
                    "fEnd": 0.47,
                }
            Path(args[0]).write_text(json.dumps(payload), encoding="utf-8")
            value = True
        result = {
            "transport_state": "responded",
            "api_outcome": "success",
            "native_started": True,
            "request_id": str(uuid4()),
            "effect_state": "applied" if function == "ExportPatternJSON" else "none",
            "postcondition_state": "passed",
            "result": NativeCodec().encode(value),
        }
        if state["mode"] == "unknown" and function == "GetSeamlinePairGroupCount":
            result.update(transport_state="unknown", effect_state="unknown")
        return result

    context = StageExecutionContext(
        session,
        SimpleNamespace(execution_id="parent", call=native_call),
        object(),
        {"valid": True},
        (),
        {"operations": []},
        (digest(session.instance), "doc"),
        indices={"front": 0, "back": 1},
    )
    measurement = object.__new__(GarmentMeasurementObserver)
    measurement.session, measurement.configs, measurement.records = (
        session,
        {"garment": {}, "avatar": {}},
        [],
    )
    measurement.rest_source = measurement._seam_source = None
    measurement._snapshot = lambda context: ({}, deepcopy(scope))
    profiles = {role: digest(config) for role, config in measurement.configs.items()}
    admitted = {}

    def admit(observation):
        admitted["raw"], admitted["hash"] = observation, _hash(observation)
        return observation

    measurement.admits = lambda raw: (
        raw is admitted.get("raw") and _hash(raw) == admitted.get("hash")
    )
    observation = {
        "scope": scope,
        "measurement_profiles": profiles,
        "garments": meshes,
        "avatar": {"vertices": [[1000, 0, 0], [1010, 0, 0], [1000, 10, 0]], "faces": [[0, 1, 2]]},
        "document_id": "doc",
        "document_epoch": 1,
        "mesh_epoch": 1,
        "build_key": "build",
        "identity_verified": True,
        "source_receipts": [{"authenticated_export": "unit boundary"}],
        "remaining": ["SEAM_BOUNDARY_REST_MAPPING_UNAVAILABLE"],
    }
    measurement.observe = lambda *a, **k: admit(deepcopy(observation))
    plan = SimpleNamespace(
        plan_id="plan",
        recipe=recipe,
        spec=SimpleNamespace(
            avatar_ref="avatar",
            panels=[
                SimpleNamespace(id=pattern.id, grainline=SimpleNamespace(x=0, y=1))
                for pattern in patterns
            ],
        ),
    )
    rest = GarmentPlanarRestObserver(session, measurement)
    source = GarmentSeamMeasurementObserver(session, measurement, rest)
    raw = admit(deepcopy(observation))
    raw["native_relation_receipts"] = ["caller flags cannot observe native relations"]
    admit(raw)
    assert source.attach(raw, context=context, plan=plan)["seam_correspondence"] is None
    assert state["native"] == []
    qualification = {
        "contract": "verified_planar_rest_v1",
        "scope": scope,
        "profiles": profiles,
        "validation_receipts": receipt,
        "panels": qualifications,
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
    rest.qualification = ObservedSnapshot(qualification, session)
    rest.capture(context, plan)
    current = deepcopy(observation)
    current["garments"]["back"]["vertices"] = [
        [x - 100, y, 2] for x, y, _ in meshes["back"]["vertices"]
    ]
    current["garments"]["back"]["vertices"][4][2] = 4
    raw = admit(current)
    result = source.attach(raw, context=context, plan=plan, base=rest.attach(raw, context=context))
    assert result["seam_correspondence"] is not None, result.get("seam_observation")
    relation_receipts = result["seam_correspondence"]["seams"][0]["native_relation_receipts"]
    assert len(relation_receipts) == 2 and all(
        row["native_started"] is True for row in relation_receipts
    )
    report = measure_seam_gaps(result)
    assert report["available"] and report["max_mm"] == 4
    assert report["rms_mm"] == pytest.approx(math.sqrt(28 / 3))
    assert report["sample_count"] == 3
    assert sum(op["function"] == "ExportPatternJSON" for _, op in state["native"]) == 2
    assert all(key[0] == "parent" for key, _ in state["native"])
    forged_base = rest.attach(raw, context=context)
    forged_base["avatar"]["vertices"][0] = [0, 0, 0]
    before = len(state["native"])
    refused = source.attach(raw, context=context, plan=plan, base=forged_base)
    assert refused["seam_correspondence"] is None and len(state["native"]) == before
    assert refused["avatar"] == raw["avatar"]
    for mode in ("wrong_direction", "wrong_interval", "unknown"):
        state["mode"] = mode
        broken = source.attach(raw, context=context, plan=plan)
        assert broken["seam_correspondence"] is None
        assert not measure_seam_gaps(broken)["available"]
        if mode == "unknown":
            assert broken["seam_observation"]["effect_state"] == "unknown"
    state["mode"] = "ok"
    measurement.set_rest_source(rest)
    measurement.observe = lambda *a, **k: admit(deepcopy(current))
    plan.spec.quality_profile = SimpleNamespace(
        model_dump=lambda **kwargs: {"metrics": {"seam_gap_max_mm": {"unit": "mm", "max": 4}}}
    )
    phase = measurement.phase_handler(
        SimpleNamespace(recipe_runner=SimpleNamespace(session=session)), plan, context
    )
    assert phase["status"] == "ok" and phase["quality_state"] == "pass", phase.get("quality")
    assert phase["observation"]["seam_correspondence"] is not None
    state["mode"] = "unknown"
    phase = measurement.phase_handler(
        SimpleNamespace(recipe_runner=SimpleNamespace(session=session)), plan, context
    )
    assert phase["status"] == "unknown_outcome" and phase["effect_state"] == "unknown"
    # Locked seam-only geometry can retain boundaries without claiming native grain.
    state["mode"] = "ok"
    for row in qualification["panels"].values():
        row.pop("grainline")
    measurement.observe = lambda *a, **k: admit(deepcopy(observation))
    captured = rest.capture(context, plan)
    assert captured["observation_scope"] == "boundary_rest_arc_only"
    assert all(row["grainline"] is None for row in captured["panels"].values())
    assert not rest.capture_diagnostics()["material_grainline_observed"]
    raw = admit(deepcopy(current))
    boundary_only = source.attach(
        raw, context=context, plan=plan, base=rest.attach(raw, context=context)
    )
    assert measure_seam_gaps(boundary_only)["available"]
    assert all("grainline" not in row for row in boundary_only["garments"].values())
    assert (
        evaluate(boundary_only, {"metrics": {"warp_strain_p95": {"unit": "ratio", "max": 0.1}}})[
            "quality_state"
        ]
        == "unknown"
    )
    plan.spec.quality_profile = SimpleNamespace(
        model_dump=lambda **kwargs: {
            "metrics": {
                "warp_strain_p95": {"unit": "ratio", "required": True, "max": 0.1},
                "seam_gap_max_mm": {"unit": "mm", "max": 4},
            }
        }
    )

    def no_export(*args, **kwargs):
        raise AssertionError("missing required grain must refuse before native export")

    measurement.observe = no_export
    with pytest.raises(RestCaptureUnavailable, match="FINITE_VECTOR|GRAINLINE"):
        rest.capture(context, plan)


def test_analytic_curve_arc_chain_rejects_missing_and_duplicate_intermediate_vertices():
    curve = Segment("curve", Point(0, 0), Point(20, 0), (Point(0, -10), Point(20, -2)))
    pattern = PatternSpec(
        "panel",
        "Panel",
        Contour(
            (
                curve,
                Segment("up", Point(20, 0), Point(20, 10)),
                Segment("top", Point(20, 10), Point(0, 10)),
                Segment("left", Point(0, 10), Point(0, 0)),
            ),
            "mm",
            True,
        ),
    )
    ts = [0, 0.2, 0.6, 1]
    points = [_point(curve, t) for t in ts] + [(20, 10), (0, 10)]
    mesh = {
        "vertices": [[x, y, 0] for x, y in points],
        "faces": [[0, i, i + 1] for i in range(1, 5)],
    }
    expected, _ = _expected_anchors(pattern, ())
    row = {
        "anchors": [
            {"key": list(key), "vertex_index": points.index(point)}
            for key, point in expected.items()
        ],
        "boundary_samples": [
            {"shape_id": "outline", "edge_id": "curve", "vertex_index": i, "t": t}
            for i, t in enumerate(ts)
        ],
    }
    chain = _boundary_chains(mesh, pattern, row)["outline"]["curve"]
    assert chain["vertex_indices"] == [0, 1, 2, 3]
    assert chain["rest_arc_parameters"][1] != pytest.approx(0.2)
    missing = deepcopy(row)
    missing["boundary_samples"].pop(1)
    with pytest.raises(RestCaptureUnavailable, match="WHOLE_BOUNDARY_CHAIN"):
        _boundary_chains(mesh, pattern, missing)
    duplicate = deepcopy(row)
    duplicate["boundary_samples"].append(duplicate["boundary_samples"][1])
    with pytest.raises(RestCaptureUnavailable, match="DUPLICATE"):
        _boundary_chains(mesh, pattern, duplicate)
