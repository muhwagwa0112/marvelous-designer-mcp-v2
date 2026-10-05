"""Offline contract tests for native pattern JSON and straight outline preflight."""

from __future__ import annotations

import copy
import json

import pytest

from marvd_mcp.shared import native_pattern_json as npj
from marvd_mcp.shared.native_pattern_json import (
    NativePatternJSONError,
    validate_native_pattern_json,
    validate_straight_outline,
)


def _line(line_id, start, end, *, kind="Straight", ids=("a", "b")):
    return {
        "ID": line_id,
        "PointList": [
            {"ID": ids[0], "PointType": kind, "Position": {"x": start[0], "y": start[1]}},
            {"ID": ids[1], "PointType": kind, "Position": {"x": end[0], "y": end[1]}},
        ],
    }


def _square(pattern_id, offset=0.0, *, kind="Straight"):
    corners = [(offset, 0), (offset + 100, 0), (offset + 100, 100), (offset, 100)]
    names = ["p0", "p1", "p2", "p3"]
    return {
        "ID": pattern_id,
        "IsClosed": True,
        "CurrentFabricUUID": "fabric-1",
        "ShapeInfo": {
            "LineList": [
                _line(
                    f"L{i}",
                    corners[i],
                    corners[(i + 1) % 4],
                    kind=kind,
                    ids=(names[i], names[(i + 1) % 4]),
                )
                for i in range(4)
            ]
        },
    }


def _seam_end(shape, line, start, end):
    return {
        "ShapeID": shape,
        "LineID": line,
        "Direction": end > start,
        "LengthParam": {"fStart": start, "fEnd": end},
    }


def _document():
    return {
        "formatVersion": 1,
        "Unit": "mm",
        "FabricList": [{"FabricUUID": "fabric-1"}],
        "PatternList": [_square("front"), _square("back", 200.0)],
        "SeamLinePairGroupList": [
            {
                "bIsTurned": False,
                "PairList": [
                    {
                        "First": _seam_end("front", "L1", 0.25, 0.5),
                        "Second": _seam_end("back", "L3", 1.0, 0.75),
                    }
                ],
            }
        ],
        "SymmetricDataList": [{"OriginPatternID": "front", "SymmetricPatternID": "back"}],
    }


def _code(payload):
    with pytest.raises(NativePatternJSONError) as caught:
        validate_native_pattern_json(payload)
    return caught.value.reason_code


def test_valid_document_from_bytes_text_and_object():
    document = _document()
    for payload in (
        document,
        json.dumps(document),
        b"\xef\xbb\xbf" + json.dumps(document).encode(),
    ):
        result = validate_native_pattern_json(payload)
        assert (result.pattern_count, result.shape_count, result.seam_pair_count) == (2, 2, 1)
        assert result.limitations == ()
        assert {item["winding"] for item in result.windings} == {"ccw"}
        assert result.to_dict()["native_crash_safety_proven"] is False
    assert document == _document()  # Preflight never repairs or mutates input.


def test_curved_shapes_report_limitation_not_certification():
    document = _document()
    document["PatternList"][0] = _square("front", kind="Bezier Curve")
    result = validate_native_pattern_json(document)
    assert [item["reason_code"] for item in result.limitations] == [
        "CURVED_NATIVE_SAMPLING_UNVERIFIED"
    ]
    assert result.limitations[0]["shape_id"] == "front"


def _move(document, line, index, x, y):
    point = document["PatternList"][0]["ShapeInfo"]["LineList"][line]["PointList"][index]
    point.update(ID="moved", Position={"x": x, "y": y})


def _mutate(path_setter):
    document = _document()
    path_setter(document)
    return document


@pytest.mark.parametrize(
    "mutation, code",
    [
        (lambda d: d.update(formatVersion=2), "NATIVE_PATTERN_SCHEMA_UNSUPPORTED"),
        (lambda d: d.update(formatVersion=True), "NATIVE_PATTERN_SCHEMA_UNSUPPORTED"),
        (lambda d: d.update(Unit="ft"), "NATIVE_PATTERN_UNIT_UNSUPPORTED"),
        (lambda d: d["PatternList"][1].update(ID="front"), "NATIVE_PATTERN_DUPLICATE_SHAPE_ID"),
        (lambda d: d["PatternList"][0].update(IsClosed=False), "NATIVE_PATTERN_OPEN_OUTLINE"),
        (
            lambda d: d["PatternList"][0].update(CurrentFabricUUID="ghost"),
            "NATIVE_PATTERN_FABRIC_REFERENCE_MISSING",
        ),
        (
            lambda d: d["FabricList"].append({"FabricUUID": "fabric-1"}),
            "NATIVE_PATTERN_DUPLICATE_FABRIC_ID",
        ),
        (
            lambda d: d["SymmetricDataList"][0].update(SymmetricPatternID="ghost"),
            "NATIVE_PATTERN_REFERENCE_MISSING",
        ),
        (
            lambda d: d["SeamLinePairGroupList"][0]["PairList"][0]["First"].update(LineID="L9"),
            "NATIVE_PATTERN_SEAM_REFERENCE_MISSING",
        ),
        (
            lambda d: d["SeamLinePairGroupList"][0]["PairList"][0]["First"].update(Direction=False),
            "NATIVE_PATTERN_SEAM_DIRECTION_MISMATCH",
        ),
        (
            lambda d: d["SeamLinePairGroupList"][0]["PairList"][0]["First"]["LengthParam"].update(
                fEnd=0.75
            ),
            "NATIVE_PATTERN_SEAM_OUTSIDE_TARGET_LINE",
        ),
        (
            lambda d: d["SeamLinePairGroupList"][0]["PairList"][0]["First"]["LengthParam"].update(
                fEnd=0.25
            ),
            "NATIVE_PATTERN_EMPTY_SEAM_SPAN",
        ),
        (
            lambda d: d["SeamLinePairGroupList"][0]["PairList"][0]["First"]["LengthParam"].update(
                fEnd=1.5
            ),
            "NATIVE_PATTERN_SEAM_RATIO_RANGE",
        ),
        (
            lambda d: d["SeamLinePairGroupList"][0].update(PairList=[]),
            "NATIVE_PATTERN_ARRAY_REQUIRED",
        ),
        (
            lambda d: d["PatternList"][0]["ShapeInfo"]["LineList"][1].update(ID="L0"),
            "NATIVE_PATTERN_DUPLICATE_LINE_ID",
        ),
        (
            lambda d: d["PatternList"][0]["ShapeInfo"]["LineList"][0]["PointList"][0].update(
                PointType="Spline"
            ),
            "CURVE_POINT_TYPE_UNKNOWN",
        ),
        (
            lambda d: d["PatternList"][0]["ShapeInfo"]["LineList"][0]["PointList"][0][
                "Position"
            ].update(x=True),
            "NATIVE_PATTERN_NONFINITE_NUMBER",
        ),
        (
            lambda d: d["PatternList"][0]["ShapeInfo"]["LineList"][0]["PointList"][0][
                "Position"
            ].update(x=2e9),
            "GEOMETRY_RANGE_EXCEEDED",
        ),
        (lambda d: _move(d, 1, 0, 50, 0), "NATIVE_PATTERN_DISCONNECTED_LINES"),
        (lambda d: _move(d, 3, 1, 0, 1), "NATIVE_PATTERN_OPEN_CONTOUR"),
        (
            lambda d: d["PatternList"][0]["ShapeInfo"]["LineList"][3]["PointList"][1].update(
                ID="p2"
            ),
            "NATIVE_PATTERN_POINT_ID_CONFLICT",
        ),
        (lambda d: d.update(Extra=[1, float("nan")]), "NATIVE_PATTERN_NONFINITE_NUMBER"),
        (lambda d: d.update(Extra=10**400), "NATIVE_PATTERN_NONFINITE_NUMBER"),
    ],
)
def test_definite_faults_are_rejected_before_native_entry(mutation, code):
    assert _code(_mutate(mutation)) == code


def test_self_intersecting_straight_outline_is_rejected():
    document = _document()
    lines = document["PatternList"][0]["ShapeInfo"]["LineList"]
    # Swap two corners into a bow tie while keeping lines connected.
    for line, index, point in (
        (lines[0], 1, (100, 100)),
        (lines[1], 0, (100, 100)),
        (lines[1], 1, (100, 0)),
        (lines[2], 0, (100, 0)),
    ):
        line["PointList"][index]["Position"] = {"x": point[0], "y": point[1]}
    lines[0]["PointList"][1]["ID"] = lines[1]["PointList"][0]["ID"] = "p2x"
    lines[1]["PointList"][1]["ID"] = lines[2]["PointList"][0]["ID"] = "p1x"
    assert _code(document) == "SELF_INTERSECTION_OR_TOUCH"


def test_invalid_json_and_duplicate_members_are_rejected():
    assert _code(b"{") == "NATIVE_PATTERN_INVALID_JSON"
    assert _code(b"\xff\xfe") == "NATIVE_PATTERN_INVALID_JSON"
    assert _code('{"formatVersion": 1, "formatVersion": 1}') == "NATIVE_PATTERN_DUPLICATE_KEY"
    assert _code("[]") == "NATIVE_PATTERN_OBJECT_REQUIRED"
    assert _code("[" * 100 + "]" * 100) == "NATIVE_PATTERN_RESOURCE_LIMIT"


def test_resource_bounds_are_enforced(monkeypatch):
    monkeypatch.setattr(npj, "MAX_BYTES", 10)
    assert _code(b" " * 11) == "NATIVE_PATTERN_RESOURCE_LIMIT"
    monkeypatch.setattr(npj, "MAX_BYTES", 64 * 1024 * 1024)
    monkeypatch.setattr(npj, "MAX_NODES", 20)
    assert _code(_document()) == "NATIVE_PATTERN_RESOURCE_LIMIT"
    monkeypatch.setattr(npj, "MAX_NODES", 2_000_000)
    monkeypatch.setattr(npj, "MAX_ROWS", 1)
    assert _code(_document()) == "NATIVE_PATTERN_RESOURCE_LIMIT"


def test_cyclic_in_process_object_terminates():
    document = _document()
    document["Extra"] = document
    assert _code(document) == "NATIVE_PATTERN_RESOURCE_LIMIT"


def test_error_reports_stable_pointer():
    document = _document()
    document["PatternList"][1]["ShapeInfo"]["LineList"][2]["ID"] = ""
    with pytest.raises(NativePatternJSONError) as caught:
        validate_native_pattern_json(document)
    assert caught.value.to_dict() == {
        "reason_code": "NATIVE_PATTERN_ID_REQUIRED",
        "path": "/PatternList/1/ShapeInfo/LineList/2/ID",
        "detail": "Expected a nonempty identifier.",
    }


def test_internal_lines_share_shape_namespace_and_can_be_sewn():
    document = _document()
    document["PatternList"][0]["InternalLineList"] = [
        {"ID": "dart", "IsClosed": False, "LineList": [_line("D0", (10, 10), (20, 20))]}
    ]
    document["SeamLinePairGroupList"][0]["PairList"].append(
        {
            "First": _seam_end("dart", "D0", 0.0, 1.0),
            "Second": _seam_end("back", "L0", 0.0, 0.25),
        }
    )
    assert validate_native_pattern_json(document).shape_count == 3
    clash = copy.deepcopy(document)
    clash["PatternList"][0]["InternalLineList"][0]["ID"] = "back"
    assert _code(clash) == "NATIVE_PATTERN_DUPLICATE_SHAPE_ID"


@pytest.mark.parametrize("winding", ["ccw", "cw"])
def test_straight_outline_accepts_both_windings_and_closure(winding):
    points = [[0, 0], [10, 0], [10, 10], [0, 10]]
    if winding == "cw":
        points.reverse()
    result = validate_straight_outline(points + [points[0]])
    assert result["winding"] == winding and result["vertex_count"] == 4
    assert result["native_crash_safety_proven"] is False
    assert validate_straight_outline([{"x": 0, "y": 0}, {"x": 1, "y": 0}, {"x": 0, "y": 1}])


@pytest.mark.parametrize(
    "points, code",
    [
        ([[0, 0], [10, 0]], "TOO_FEW_POINTS"),
        ([[0, 0], [10, 0], [10, 10], [0, 10], [10, 0]], "DUPLICATE_POINT"),
        ([[0, 0], [10, 10], [10, 0], [0, 10]], "SELF_INTERSECTION_OR_TOUCH"),
        ([[0, 0], [10, 0], [5, 0]], "ADJACENT_EDGE_OVERLAP"),
        ([[0, 0], [10, 0], [10, 10], [5, 0], [0, 10]], "SELF_INTERSECTION_OR_TOUCH"),
        ([[0, 0], [10, 0], ["1", 2]], "NATIVE_PATTERN_NONFINITE_NUMBER"),
        ([[0, 0], [10, 0], [float("inf"), 2]], "NATIVE_PATTERN_NONFINITE_NUMBER"),
        ([[0, 0], [10, 0], [0, 1, 2]], "NATIVE_PATTERN_POINT_REQUIRED"),
        ("0,0 1,0 0,1", "NATIVE_PATTERN_ARRAY_REQUIRED"),
    ],
)
def test_straight_outline_rejects_definite_degeneracies(points, code):
    with pytest.raises(NativePatternJSONError) as caught:
        validate_straight_outline(points)
    assert caught.value.reason_code == code


def test_straight_outline_unit_and_span_bounds(monkeypatch):
    with pytest.raises(NativePatternJSONError, match="GEOMETRY_RANGE_EXCEEDED"):
        validate_straight_outline([[0, 0], [5e8, 0], [0, 5e8]], unit="m")
    with pytest.raises(NativePatternJSONError, match="NATIVE_PATTERN_UNIT_UNSUPPORTED"):
        validate_straight_outline([[0, 0], [1, 0], [0, 1]], unit="yd")
    monkeypatch.setattr(npj, "MAX_PATH_SPANS", 3)
    with pytest.raises(NativePatternJSONError, match="NATIVE_PATTERN_RESOURCE_LIMIT"):
        validate_straight_outline([[0, 0], [1, 0], [1, 1], [0, 1], [0, 0.5]])
