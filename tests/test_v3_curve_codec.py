"""Curved outline codec checked against the live-measured ExportPatternJSON fixtures.

The two files come from the WP10 curve probe (artifact
artifacts/host-fixtures/curve-probe-9c0dbeb3-57de-48fc-ae8e-04060e36ca60): a rectangle whose
second vertex was sent with VertexType 2 (spline_vertex.json) and one with VertexType 3
(bezier_vertex.json).
"""

import json
from pathlib import Path

import pytest

from marvd_mcp.geometry import GeometryError
from marvd_mcp.geometry.curve_codec import (
    BEZIER,
    POLYLINE,
    STRAIGHT,
    classification,
    cubic_point,
    sampler_available,
    segments,
    typed_points,
)
from marvd_mcp.geometry.seam_json import parse_shapes

MULTIPOINT = "curve-multipoint-d27f53de-a783-497c-bc2e-1b92a6c2419c"
FIXTURES = (
    Path(__file__).resolve().parent
    / "fixtures/host-evidence/curve-probe-9c0dbeb3-57de-48fc-ae8e-04060e36ca60"
)


def _shape(file_name, index):
    payload = json.loads((FIXTURES / file_name).read_text(encoding="utf-8"))
    return parse_shapes(payload)[index]


def _multipoint_shape(file_name, index):
    payload = json.loads((FIXTURES.parent / MULTIPOINT / file_name).read_text(encoding="utf-8"))
    return parse_shapes(payload)[index]


def test_bezier_pairs_become_one_measured_cubic():
    shape = _shape("bezier_vertex.json", 1)
    is_base, index, line = shape.line("BuVafM")
    assert (is_base, index) == (True, 0)
    assert line.point_types == (STRAIGHT, BEZIER, BEZIER, STRAIGHT)
    assert line.classification == "curved" and line.is_straight is False
    assert line.curve_segments == (
        {
            "kind": "cubic",
            "from": [0.0, 0.0],
            "control1": [0.0, 0.0],
            "control2": [100.0, 0.0],
            "to": [100.0, 150.0],
        },
    )
    cubic = line.curve_segments[0]
    assert cubic_point(cubic, 0.0) == [0.0, 0.0]
    assert cubic_point(cubic, 1.0) == [100.0, 150.0]
    # Cubic (0,0) - (0,0) - (100,0) - (100,150): x = 3*(1-t)*t^2*100 + t^3*100
    assert cubic_point(cubic, 0.5) == [50.0, 18.75]


def test_polyline_through_point_keeps_host_sampling_unclaimed():
    shape = _shape("spline_vertex.json", 0)
    _, _, line = shape.line("bqZiBC")
    assert line.point_types == (STRAIGHT, POLYLINE, STRAIGHT)
    assert line.curve_segments == (
        {
            "kind": "polyline_through",
            "from": [0.0, 0.0],
            "to": [100.0, 0.0],
            "sampling": "host_sampled",
        },
        {"kind": "line", "from": [100.0, 0.0], "to": [100.0, 150.0]},
    )
    assert (
        classification(
            typed_points(
                [
                    {"PointType": POLYLINE, "Position": {"x": 0.0, "y": 0.0}},
                    {"PointType": STRAIGHT, "Position": {"x": 1.0, "y": 1.0}},
                ]
            )
        )
        == "curved"
    )
    assert sampler_available() is False


def test_straight_lines_stay_straight():
    shape = _shape("spline_vertex.json", 0)
    _, _, line = shape.line("u6OJXn")
    assert line.is_straight is True and line.classification == "straight"
    assert line.curve_segments == ({"kind": "line", "from": [100.0, 150.0], "to": [0.0, 150.0]},)


def test_closed_codec_preserves_closing_cubic_controls():
    points = typed_points(
        [
            {"PointType": STRAIGHT, "Position": {"x": 0, "y": 0}},
            {"PointType": STRAIGHT, "Position": {"x": 100, "y": 0}},
            {"PointType": STRAIGHT, "Position": {"x": 100, "y": 100}},
            {"PointType": BEZIER, "Position": {"x": 0, "y": 150}},
            {"PointType": BEZIER, "Position": {"x": -50, "y": 50}},
        ]
    )
    compiled = segments(points, closed=True)
    assert len(compiled) == 3 and compiled[-1]["kind"] == "cubic"
    assert compiled[-1]["to"] == [0.0, 0.0]


def test_unmeasured_layouts_and_types_fail_closed():
    single = typed_points(
        [
            {"PointType": STRAIGHT, "Position": {"x": 0.0, "y": 0.0}},
            {"PointType": BEZIER, "Position": {"x": 1.0, "y": 1.0}},
            {"PointType": STRAIGHT, "Position": {"x": 2.0, "y": 2.0}},
        ]
    )
    with pytest.raises(GeometryError, match="CURVE_LAYOUT_UNVERIFIED"):
        segments(single)
    with pytest.raises(GeometryError, match="CURVE_POINT_TYPE_UNKNOWN"):
        typed_points(
            [
                {"PointType": "Spline", "Position": {"x": 0.0, "y": 0.0}},
                {"PointType": STRAIGHT, "Position": {"x": 1.0, "y": 1.0}},
            ]
        )
    with pytest.raises(GeometryError, match="CURVE_CUBIC_ARGUMENT_INVALID"):
        cubic_point({"kind": "line"}, 0.5)


def test_adjacent_typed_vertices_accumulate():
    """Measured 2026-09-22: adjacent typed vertices keep one point each in the same line."""
    pair = _multipoint_shape("bezier_pair.json", 0)
    _, _, line = pair.line("NoObaY")
    assert line.point_types == (STRAIGHT, BEZIER, BEZIER, STRAIGHT)
    assert line.curve_segments == (
        {
            "kind": "cubic",
            "from": [0.0, 0.0],
            "control1": [100.0, 0.0],
            "control2": [100.0, 150.0],
            "to": [0.0, 150.0],
        },
    )
    polyline = _multipoint_shape("polyline_pair.json", 1)
    _, _, line = polyline.line("0ZGC1W")
    assert line.point_types == (STRAIGHT, POLYLINE, POLYLINE, STRAIGHT)
    assert line.curve_segments == (
        {
            "kind": "polyline_through",
            "from": [0.0, 0.0],
            "to": [100.0, 0.0],
            "sampling": "host_sampled",
        },
        {
            "kind": "polyline_through",
            "from": [100.0, 0.0],
            "to": [100.0, 150.0],
            "sampling": "host_sampled",
        },
        {"kind": "line", "from": [100.0, 150.0], "to": [0.0, 150.0]},
    )


def test_longer_bezier_run_keeps_control_points_without_inventing_anchors():
    triple = _multipoint_shape("bezier_triple.json", 2)
    _, _, line = triple.line("Y7GRjq")
    assert line.point_types == (STRAIGHT, BEZIER, BEZIER, BEZIER, BEZIER, STRAIGHT)
    (run,) = line.curve_segments
    assert run["kind"] == "bezier_run" and run["cubic_count"] == 2
    assert run["from"] == [0.0, 0.0] and run["to"] == [0.0, 0.0]
    assert run["controls"] == [[100.0, 0.0], [100.0, 150.0], [0.0, 150.0], [0.0, 0.0]]
    odd = typed_points(
        [
            {"PointType": STRAIGHT, "Position": {"x": 0.0, "y": 0.0}},
            {"PointType": BEZIER, "Position": {"x": 1.0, "y": 0.0}},
            {"PointType": BEZIER, "Position": {"x": 2.0, "y": 0.0}},
            {"PointType": BEZIER, "Position": {"x": 3.0, "y": 0.0}},
            {"PointType": STRAIGHT, "Position": {"x": 4.0, "y": 0.0}},
        ]
    )
    with pytest.raises(GeometryError, match="CURVE_LAYOUT_UNVERIFIED"):
        segments(odd)
