"""Unit tests for WP-3 2D Curves, Editing, Topology Bindings, Adapters & Workflows."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from marvd_mcp.adapters.pattern_ops import (
    parse_bbox_dict,
    plan_descending_deletion,
    resolve_pattern_index_map,
    verify_cut_conservation,
    verify_unfold_area,
)
from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.docs_api import parse_signature
from marvd_mcp.pattern_ops_bindings import (
    CLO_API_LINE_FIELDS,
    CLO_API_POINT_FIELDS,
    PATTERN_OPS_SPECS,
    pattern_ops_bindings,
)
from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.shared.curve_lowering import (
    MD_POINT_BEZIER,
    MD_POINT_CURVE,
    MD_POINT_STRAIGHT,
    SegmentSpec,
    analytic_segment_length,
    lower_outline_to_md_points,
    outline_analytic_area,
    polygon_signed_area,
    verify_curved_outline_readback,
)
from marvd_mcp.workflows.pattern_ops import PatternTopologyRunner

LIVE_263_MANIFEST_PATH = Path(
    r"C:\Users\lufth\AppData\Local\MarvD\capture-20261202-8304\01-runtime_manifest.response.json"
)

REQUIRED_TOPOLOGY_MUTATING_FUNCTIONS = (
    "DeletePatternPiece",
    "CopyPatternPieceMove",
    "CopyPatternPiecePos",
    "SymmetryPatternPiece",
    "SymmetryPatternPieceWithPatternName",
    "UnfoldPatternPiece",
    "UnfoldPatternPieceWithPatternName",
    "CutPatternAlongInternalShapes",
    "MergeSewnPatterns",
    "InstancePatternPiece",
    "LayerClonePatternPieceMove",
    "LayerClonePatternPiecePos",
)


def _load_live_263_runtime() -> dict[str, Any] | None:
    if not LIVE_263_MANIFEST_PATH.is_file():
        return None
    payload = json.loads(LIVE_263_MANIFEST_PATH.read_text(encoding="utf-8"))
    result = payload["structuredContent"]["result"]
    return {
        "md_build": "2026.1.263.59265",
        "python_abi": "cpython-311",
        "plugin_hash": "0" * 64,
        "modules": result["modules"],
        "option_types": result["option_types"],
    }


def _synthetic_pattern_ops_runtime() -> dict[str, Any]:
    modules: dict[str, dict[str, list[dict[str, Any]]]] = {
        "pattern_api": {"functions": []},
        "utility_api": {"functions": []},
    }
    by_func: dict[tuple[str, str], list[str]] = {}
    for spec in PATTERN_OPS_SPECS:
        by_func.setdefault((spec.module, spec.function), []).append(spec.signature)
    for (mod, func), sigs in by_func.items():
        if len(sigs) > 1:
            formatted = [f"{func}(*args, **kwargs)"] + [
                f"{idx}. {sig}" for idx, sig in enumerate(sigs, 1)
            ]
        else:
            formatted = sigs
        modules[mod]["functions"].append({"name": func, "signatures": formatted})

    option_types = [
        {"name": "CloApiLine", "fields": list(CLO_API_LINE_FIELDS.keys())},
        {"name": "CloApiPoint", "fields": list(CLO_API_POINT_FIELDS.keys())},
        {
            "name": "CloApiIntersectionPoint",
            "fields": ["coordinate", "lineANumber", "lineBNumber"],
        },
        {"name": "CloApiInternalShape", "fields": ["name", "lines", "intersections"]},
    ]
    return {
        "md_build": "2026.1.263.59265",
        "python_abi": "cpython-311",
        "plugin_hash": "b" * 64,
        "modules": modules,
        "option_types": option_types,
    }


def _bodice_curved_segments() -> list[SegmentSpec]:
    """CCW closed curved bodice panel: straight hem, side seam, arc armhole, Bezier neckline."""
    # Vertices:
    # (0, 0) -> (200, 0) -> (200, 300) -> arc center (200, 400), r=100,
    # sweep -90 -> -180 deg (inward armhole scoop) to (100, 400).
    # Then Bezier shoulder/neckline from (100, 400) to (0, 360),
    # then center-front straight line to (0, 0).
    return [
        SegmentSpec(kind="line", points=((0.0, 0.0), (200.0, 0.0))),
        SegmentSpec(kind="line", points=((200.0, 0.0), (200.0, 300.0))),
        SegmentSpec(
            kind="arc", center=(200.0, 400.0), radius=100.0, start_deg=-90.0, end_deg=-180.0
        ),
        SegmentSpec(
            kind="cubic_bezier",
            points=((100.0, 400.0), (65.0, 395.0), (30.0, 375.0), (0.0, 360.0)),
        ),
        SegmentSpec(kind="line", points=((0.0, 360.0), (0.0, 0.0))),
    ]


class _FakePatternSession:
    """Stateful in-memory MD pattern session simulator for WP-3 workflow tests."""

    def __init__(self, *, corrupt_unfold_area: bool = False, corrupt_cut_area: bool = False):
        self.patterns: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.corrupt_unfold_area = corrupt_unfold_area
        self.corrupt_cut_area = corrupt_cut_area

    def _ok(self, value: Any) -> dict[str, Any]:
        return {
            "transport_state": "responded",
            "api_outcome": "success",
            "postcondition_state": "passed",
            "effect_state": "applied",
            "result": {"native_return": value},
        }

    def add_seed_pattern(
        self, name: str, area: float, *, width: float = 200.0, height: float = 400.0
    ):
        self.patterns.append(
            {
                "name": name,
                "outline": [[0.0, 0.0], [width, 0.0], [width, height], [0.0, height]],
                "area": area,
                "pos": [0.0, 0.0],
                "grain": 0.0,
                "classification": "",
                "linked": [],
                "internal_shapes": [],
                "bbox": {"width": f"{width} mm", "height": f"{height} mm", "patternName": name},
            }
        )

    def call(self, operation: dict[str, Any], *, timeout: float = 60.0) -> dict[str, Any]:
        self.calls.append({"operation": operation, "timeout": timeout})
        fn = operation["function"]
        args = operation["args"]

        if fn == "GetPatternCount":
            return self._ok(len(self.patterns))
        if fn == "GetPatternPieceName":
            return self._ok(self.patterns[args[0]]["name"])
        if fn == "SetPatternPieceName":
            self.patterns[args[0]]["name"] = args[1]
            self.patterns[args[0]]["bbox"]["patternName"] = args[1]
            return self._ok(None)
        if fn == "CreatePatternWithPoints":
            decoded = NativeCodec().decode(args[0])
            # Reconstruct dense polygon for readback from the lowered points or stored outline.
            segs = _bodice_curved_segments()
            from marvd_mcp.shared.curve_lowering import _sample_contour

            sampled = [
                [x, y] for x, y in _sample_contour(segs, max_chord_error_mm=0.1, closed=True)
            ]
            area = abs(outline_analytic_area(segs))
            idx = len(self.patterns)
            self.patterns.append(
                {
                    "name": f"Pattern_{idx}",
                    "raw_points": decoded,
                    "outline": sampled,
                    "area": area,
                    "pos": [0.0, 0.0],
                    "grain": 0.0,
                    "classification": "",
                    "linked": [],
                    "internal_shapes": [],
                    "bbox": {"width": "200.0", "height": "400.0"},
                }
            )
            return self._ok(idx)
        if fn == "CreateInternalShapeWithPoints":
            idx = args[0]
            shape_idx = len(self.patterns[idx]["internal_shapes"])
            self.patterns[idx]["internal_shapes"].append(
                {"name": f"internal_{shape_idx}", "closed": args[2]}
            )
            return self._ok(shape_idx)
        if fn == "GetPatternOutlinePoints":
            return self._ok(self.patterns[args[0]]["outline"])
        if fn == "GetPatternPieceArea":
            return self._ok(self.patterns[args[0]]["area"])
        if fn == "GetBoundingBoxOfPattern":
            return self._ok(self.patterns[args[0]]["bbox"])
        if fn == "GetPatternPiecePos":
            return self._ok(self.patterns[args[0]]["pos"])
        if fn == "SetPatternPiecePos":
            self.patterns[args[0]]["pos"] = [args[1], args[2]]
            return self._ok(None)
        if fn == "GetPatternPieceGrainDirection":
            return self._ok(self.patterns[args[0]]["grain"])
        if fn == "SetPatternPieceGrainDirection":
            self.patterns[args[0]]["grain"] = args[1]
            return self._ok(None)
        if fn == "GetPatternPieceClassification":
            return self._ok(self.patterns[args[0]]["classification"])
        if fn == "SetPatternPieceClassification":
            self.patterns[args[0]]["classification"] = args[1]
            return self._ok(None)
        if fn == "GetLinkedPatternIndex":
            return self._ok(list(self.patterns[args[0]]["linked"]))
        if fn == "GetInternalShapeInformation":
            return self._ok(list(self.patterns[args[0]]["internal_shapes"]))
        if fn in {"CopyPatternPieceMove", "CopyPatternPiecePos"}:
            src = self.patterns[args[0]]
            new_idx = len(self.patterns)
            clone = {**src, "name": f"{src['name']}_copy", "linked": [], "internal_shapes": []}
            self.patterns.append(clone)
            return self._ok(new_idx)
        if fn in {"SymmetryPatternPiece", "InstancePatternPiece"}:
            src_idx = args[0]
            src = self.patterns[src_idx]
            new_idx = len(self.patterns)
            suffix = "_sym" if fn == "SymmetryPatternPiece" else "_inst"
            clone = {
                **src,
                "name": f"{src['name']}{suffix}",
                "linked": [src_idx],
                "internal_shapes": [],
            }
            src["linked"].append(new_idx)
            self.patterns.append(clone)
            return self._ok(None)
        if fn in {"LayerClonePatternPieceMove", "LayerClonePatternPiecePos"}:
            src = self.patterns[args[0]]
            clone = {**src, "name": f"{src['name']}_layer", "linked": [], "internal_shapes": []}
            self.patterns.append(clone)
            return self._ok(None)
        if fn == "UnfoldPatternPiece":
            src = self.patterns[args[0]]
            factor = 1.5 if self.corrupt_unfold_area else 2.0
            src["area"] = src["area"] * factor
            return self._ok(True)
        if fn == "CutPatternAlongInternalShapes":
            src = self.patterns[args[0]]
            orig_area = src["area"]
            if self.corrupt_cut_area:
                src["area"] = orig_area * 0.4
                second_area = orig_area * 0.4
            else:
                src["area"] = orig_area * 0.6
                second_area = orig_area * 0.4
            self.patterns.append(
                {**src, "name": f"{src['name']}_cut", "area": second_area, "linked": []}
            )
            return self._ok(True)
        if fn == "MergeSewnPatterns":
            idx_a, idx_b = args[0], args[1]
            keep = min(idx_a, idx_b)
            drop = max(idx_a, idx_b)
            self.patterns[keep]["area"] += self.patterns[drop]["area"]
            self.patterns.pop(drop)
            return self._ok(True)
        if fn == "OffsetAsInternalLine":
            idx, count = args[0], args[2]
            for i in range(count):
                self.patterns[idx]["internal_shapes"].append({"name": f"offset_{i}"})
            return self._ok(None)
        if fn == "DistribueInternalLinesbetweenSegments":
            idx, count = args[0], args[2]
            for i in range(count):
                self.patterns[idx]["internal_shapes"].append({"name": f"distributed_{i}"})
            return self._ok(None)
        if fn == "DeletePatternPiece":
            # Real MD index-shift behavior: deleting idx shifts higher indices down by 1!
            self.patterns.pop(args[0])
            return self._ok(None)
        return self._ok(None)


def test_pattern_ops_bindings_synthetic_and_topology_flags():
    runtime = _synthetic_pattern_ops_runtime()
    built = pattern_ops_bindings(runtime, profile_id="pattern_ops", strict_option_types=True)
    assert len(built) == len(PATTERN_OPS_SPECS)
    assert len(built) >= 38

    expected_fp = runtime_fingerprint(runtime)
    for cap_id, rec in built.items():
        assert rec["runtime_fingerprint"] == expected_fp
        assert rec["contract_sha256"] == digest(
            {k: v for k, v in rec.items() if k != "contract_sha256"}
        )
        parsed = parse_signature(rec["signature"])
        assert parsed.status == "parsed", f"Unparseable signature for {cap_id}: {rec['signature']}"
        assert parsed.name == rec["function"]

    # Exact MD .263 SDK typo spelling pinned verbatim!
    typo_cap = "api.pattern_api.DistribueInternalLinesbetweenSegments"
    assert typo_cap in built
    assert (
        built[typo_cap]["signature"]
        == "DistribueInternalLinesbetweenSegments(arg0: int, arg1: List[int], arg2: int, "
        "arg3: bool, arg4: bool, arg5: bool) -> None"
    )

    # All 12 topology-mutating operations MUST carry invalidates_topology=True.
    for fn_name in REQUIRED_TOPOLOGY_MUTATING_FUNCTIONS:
        cap = f"api.pattern_api.{fn_name}"
        assert cap in built, f"Missing binding {cap}"
        assert built[cap]["invalidates_topology"] is True, f"{cap} missing invalidates_topology"


def test_pattern_ops_bindings_verbatim_against_live_263_runtime_manifest():
    runtime = _load_live_263_runtime()
    if runtime is None:
        pytest.skip("Local MD 2026.1.263 runtime manifest cache absent in CI")
    built = pattern_ops_bindings(runtime, profile_id="pattern_ops", strict_option_types=True)
    assert len(built) == len(PATTERN_OPS_SPECS)
    expected_fp = runtime_fingerprint(runtime)
    for cap_id, rec in built.items():
        assert rec["runtime_fingerprint"] == expected_fp
        assert parse_signature(rec["signature"]).status == "parsed", cap_id


def test_curve_lowering_lengths_area_ccw_and_self_intersection():
    # Line length
    line = SegmentSpec(kind="line", points=((0.0, 0.0), (30.0, 40.0)))
    assert analytic_segment_length(line) == pytest.approx(50.0, abs=1e-9)

    # Arc length (exact quarter circle r=100)
    arc = SegmentSpec(kind="arc", center=(0.0, 0.0), radius=100.0, start_deg=0.0, end_deg=90.0)
    assert analytic_segment_length(arc) == pytest.approx(50.0 * math.pi, rel=1e-9)

    # Quadratic Bezier parabola y = x^2 on x in [0, 1] -> p0=(0,0), q=(0.5, 0), p2=(1,1)
    # Exact arc length: (sqrt(5)/2 + asinh(2)/4)
    quad = SegmentSpec(kind="quadratic_bezier", points=((0.0, 0.0), (0.5, 0.0), (1.0, 1.0)))
    exact_parabola_len = 0.5 * math.sqrt(5.0) + 0.25 * math.asinh(2.0)
    assert analytic_segment_length(quad) == pytest.approx(exact_parabola_len, rel=1e-7)

    # Cubic Bezier approximation of quarter circle r=100
    k = 100.0 * (4.0 / 3.0) * (math.sqrt(2.0) - 1.0)
    cubic_q = SegmentSpec(
        kind="cubic_bezier",
        points=((100.0, 0.0), (100.0, k), (k, 100.0), (0.0, 100.0)),
    )
    assert analytic_segment_length(cubic_q) == pytest.approx(50.0 * math.pi, rel=1e-3)

    # Semicircle closed contour exact Green's theorem area = pi * r^2 / 2
    semi = [
        SegmentSpec(kind="arc", center=(50.0, 20.0), radius=100.0, start_deg=0.0, end_deg=180.0),
        SegmentSpec(kind="line", points=((-50.0, 20.0), (150.0, 20.0))),
    ]
    assert outline_analytic_area(semi) == pytest.approx(0.5 * math.pi * 100.0**2, rel=1e-9)

    # Lowering emits native Bezier (type=3) and Straight (type=0) triples; curve_points emits type=2
    bodice = _bodice_curved_segments()
    bezier_pts = lower_outline_to_md_points(bodice, curve_mode="bezier")
    assert any(pt[2] == MD_POINT_BEZIER for pt in bezier_pts)
    assert any(pt[2] == MD_POINT_STRAIGHT for pt in bezier_pts)

    curve_pts = lower_outline_to_md_points(
        bodice, curve_mode="curve_points", max_chord_error_mm=0.25
    )
    assert any(pt[2] == MD_POINT_CURVE for pt in curve_pts)
    assert polygon_signed_area([(x, y) for x, y, _ in curve_pts]) > 0.0

    # CW input must be flipped to CCW automatically when enforce_ccw=True
    cw_rect = [
        SegmentSpec(kind="line", points=((0.0, 0.0), (0.0, 100.0))),
        SegmentSpec(kind="line", points=((0.0, 100.0), (200.0, 100.0))),
        SegmentSpec(kind="line", points=((200.0, 100.0), (200.0, 0.0))),
        SegmentSpec(kind="line", points=((200.0, 0.0), (0.0, 0.0))),
    ]
    assert outline_analytic_area(cw_rect) == pytest.approx(-20_000.0)
    ccw_pts = lower_outline_to_md_points(cw_rect, enforce_ccw=True)
    assert polygon_signed_area([(x, y) for x, y, _ in ccw_pts]) == pytest.approx(20_000.0)

    # Self-intersecting bowtie outline MUST be rejected
    bowtie = [
        SegmentSpec(kind="line", points=((0.0, 0.0), (100.0, 100.0))),
        SegmentSpec(kind="line", points=((100.0, 100.0), (100.0, 0.0))),
        SegmentSpec(kind="line", points=((100.0, 0.0), (0.0, 100.0))),
        SegmentSpec(kind="line", points=((0.0, 100.0), (0.0, 0.0))),
    ]
    with pytest.raises(ValueError, match="OUTLINE_SELF_INTERSECTION"):
        lower_outline_to_md_points(bowtie)

    # Self-crossing cubic Bezier loop MUST also be rejected
    crossing_bezier = [
        SegmentSpec(
            kind="cubic_bezier",
            points=((0.0, 0.0), (200.0, 150.0), (-100.0, 150.0), (100.0, 0.0)),
        ),
        SegmentSpec(kind="line", points=((100.0, 0.0), (0.0, 0.0))),
    ]
    with pytest.raises(ValueError, match="OUTLINE_SELF_INTERSECTION"):
        lower_outline_to_md_points(crossing_bezier)

    # Open polyline_curve internal path keeps start & end and emits MD_POINT_CURVE intermediates
    open_curve = [
        SegmentSpec(
            kind="polyline_curve",
            points=((10.0, 20.0), (50.0, 35.0), (90.0, 25.0), (130.0, 20.0)),
        )
    ]
    open_md = lower_outline_to_md_points(open_curve, closed=False, enforce_ccw=False)
    assert len(open_md) == 4
    assert [pt[2] for pt in open_md] == [
        MD_POINT_STRAIGHT,
        MD_POINT_CURVE,
        MD_POINT_CURVE,
        MD_POINT_STRAIGHT,
    ]

    # Non-finite coordinate rejected
    with pytest.raises(ValueError, match="CURVE_NON_FINITE_VALUE"):
        SegmentSpec(kind="line", points=((0.0, float("nan")), (10.0, 0.0)))

    # Readback verification pass + fail
    obs_pts = [[x, y] for x, y, _ in curve_pts]
    expected_area = abs(outline_analytic_area(bodice))
    expected_lens = [analytic_segment_length(s) for s in bodice]
    ok_rb = verify_curved_outline_readback(
        bodice, obs_pts, observed_area=expected_area, observed_line_lengths=expected_lens
    )
    assert ok_rb["passed"] is True

    bad_rb = verify_curved_outline_readback(
        bodice, obs_pts, observed_area=expected_area * 1.25, observed_line_lengths=expected_lens
    )
    assert bad_rb["passed"] is False
    assert any("OUTLINE_AREA_MISMATCH" in f for f in bad_rb["failures"])


def test_pattern_ops_adapters_pure_helpers():
    idx_map = resolve_pattern_index_map(["Front", "Back", "Sleeve_L", "Sleeve_R"])
    assert idx_map == {"Front": 0, "Back": 1, "Sleeve_L": 2, "Sleeve_R": 3}
    with pytest.raises(ValueError, match="DUPLICATE_PATTERN_NAME"):
        resolve_pattern_index_map(["Front", "Back", "Front"])

    plan = plan_descending_deletion(
        ["Front", 3, "Sleeve_L"], ["Front", "Back", "Sleeve_L", "Sleeve_R", "Collar"]
    )
    assert plan["ordered_indices"] == [3, 2, 0]
    assert plan["ordered_names"] == ["Sleeve_R", "Sleeve_L", "Front"]
    assert plan["expected_remaining_names"] == ["Back", "Collar"]

    with pytest.raises(ValueError, match="DELETE_DUPLICATE_TARGET_INDEX"):
        plan_descending_deletion([1, "Back"], ["Front", "Back"])

    assert verify_unfold_area(500.0, 1005.0, rel_tol=0.02)["passed"] is True
    assert verify_unfold_area(500.0, 850.0, rel_tol=0.02)["passed"] is False

    assert verify_cut_conservation(1000.0, [605.0, 398.0], rel_tol=0.02)["passed"] is True
    assert verify_cut_conservation(1000.0, [600.0, 250.0], rel_tol=0.02)["passed"] is False

    bbox = parse_bbox_dict({"Width": "420.5 mm", "Height": "610.25 mm", "patternName": "Front"})
    assert bbox["width"] == pytest.approx(420.5)
    assert bbox["height"] == pytest.approx(610.25)
    assert bbox["pattern_name"] == "Front"

    bbox_minmax = parse_bbox_dict({"minX": "-50", "maxX": "150", "minY": "0", "maxY": "300"})
    assert (bbox_minmax["width"], bbox_minmax["height"]) == (200.0, 300.0)


def test_pattern_topology_runner_workflows_and_safe_deletion():
    session = _FakePatternSession()
    checkpoints: list[str] = []
    runner = PatternTopologyRunner(
        session, checkpoint_callback=lambda label: checkpoints.append(label)
    )

    # 1. Create curved pattern + closed waist dart internal shape
    dart = (
        [
            SegmentSpec(kind="line", points=((90.0, 100.0), (100.0, 180.0))),
            SegmentSpec(kind="line", points=((100.0, 180.0), (110.0, 100.0))),
            SegmentSpec(kind="line", points=((110.0, 100.0), (90.0, 100.0))),
        ],
        True,
    )
    created = runner.create_curved_pattern(
        "Bodice_Front",
        _bodice_curved_segments(),
        internal_shapes=[dart],
        grain_angle_deg=0.0,
        pos_2d=(100.0, 50.0),
        classification="Bodice",
    )
    assert created["pattern_index"] == 0
    assert created["internal_shape_indices"] == [0]
    assert created["readback_verification"]["passed"] is True

    # 2. Symmetry + copy + layer clone
    sym = runner.duplicate_or_symmetry("Bodice_Front", mode="symmetry_with_sewing")
    assert sym["after_count"] == 2
    assert sym["linked_indices"] == [1]

    copy = runner.duplicate_or_symmetry("Bodice_Front", mode="copy", offset_mm=(350.0, 0.0))
    assert copy["after_count"] == 3
    assert copy["created_indices"] == [2]

    # 3. Unfold half pattern (2x area verified!)
    unfold = runner.unfold_half_pattern("Bodice_Front_copy", fold_line_index=4)
    assert unfold["area_verification"]["passed"] is True
    assert unfold["area_verification"]["ratio"] == pytest.approx(2.0)

    # Unfold mismatch must fail closed
    bad_unfold_session = _FakePatternSession(corrupt_unfold_area=True)
    bad_unfold_session.add_seed_pattern("Half", 500.0)
    with pytest.raises(ValueError, match="UNFOLD_AREA_VERIFICATION_FAILED"):
        PatternTopologyRunner(bad_unfold_session).unfold_half_pattern("Half", fold_line_index=0)

    # 4. Cut along internal shape (count +1 & area conservation verified!)
    cut = runner.cut_and_sew_internal_line("Bodice_Front", internal_shape_index=0)
    assert len(cut["result_indices"]) == 2
    assert cut["area_conservation"]["passed"] is True

    # Non-conserving cut must fail closed
    bad_cut_session = _FakePatternSession(corrupt_cut_area=True)
    bad_cut_session.add_seed_pattern("Panel", 1000.0)
    with pytest.raises(ValueError, match="CUT_AREA_CONSERVATION_FAILED"):
        PatternTopologyRunner(bad_cut_session).cut_and_sew_internal_line(
            "Panel", internal_shape_index=0
        )

    # 5. Merge panels (count -1 & area conservation verified; self-merge refused!)
    with pytest.raises(ValueError, match="MERGE_SAME_PATTERN_REFUSED"):
        runner.merge_panels("Bodice_Front", "Bodice_Front")
    merged = runner.merge_panels("Bodice_Front", "Bodice_Front_cut")
    assert merged["after_count"] == merged["before_count"] - 1
    assert merged["area_conservation"]["passed"] is True

    # Extra duplicate modes: instance + layer_clone_under
    inst = runner.duplicate_or_symmetry("Bodice_Front", mode="instance")
    assert inst["after_count"] == inst["before_count"] + 1
    lc = runner.duplicate_or_symmetry("Bodice_Front", mode="layer_clone_under")
    assert lc["after_count"] == lc["before_count"] + 1

    # 6. Offset + distribute internal lines (exact DistribueInternalLinesbetweenSegments call!)
    off = runner.offset_internal_line("Bodice_Front", line_index=0, count=2, distance_mm=15.0)
    assert len(off["internal_shapes"]) >= 2

    dist = runner.distribute_internal_lines(
        "Bodice_Front", line_indices=[0, 2], count=3, straight_line=True
    )
    assert len(dist["internal_shapes"]) >= 5
    called_fns = [c["operation"]["function"] for c in session.calls]
    assert "DistribueInternalLinesbetweenSegments" in called_fns

    # 7. Grainline + geometry inspection
    grain = runner.set_grainline("Bodice_Front", 45.0)
    assert grain["observed_angle_deg"] == pytest.approx(45.0)
    inspected = runner.inspect_pattern_geometry("Bodice_Front")
    assert inspected["bbox"]["width"] == pytest.approx(200.0)
    assert inspected["grainline_angle_deg"] == pytest.approx(45.0)

    # 8. Safe descending deletion requires checkpoint and avoids MD index-shift corruption!
    no_ckpt_runner = PatternTopologyRunner(session)
    with pytest.raises(ValueError, match="DELETE_PATTERNS_CHECKPOINT_REQUIRED"):
        no_ckpt_runner.delete_patterns_safe(["Bodice_Front"])

    # Add one more pattern so we have 4 patterns and delete indices [0, 2] -> must delete 2 then 0!
    session.add_seed_pattern("Collar", 120.0)
    before_calls_len = len(session.calls)
    deleted = runner.delete_patterns_safe(["Bodice_Front", "Bodice_Front_copy"])
    assert checkpoints == ["before_delete_patterns"]
    assert deleted["deleted_indices_descending"] == [2, 0]
    delete_calls = [
        c["operation"]["args"][0]
        for c in session.calls[before_calls_len:]
        if c["operation"]["function"] == "DeletePatternPiece"
    ]
    assert delete_calls == [2, 0]
    assert deleted["remaining_names"] == [
        "Bodice_Front_sym",
        "Bodice_Front_inst",
        "Bodice_Front_layer",
        "Collar",
    ]
