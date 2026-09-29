"""Observed MD pattern-JSON seam schema (ExportPatternJSON).

Structure copied from the live probe journey
``artifacts/host-fixtures/sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49`` where
``AddSeamlinePairGroup(0, 1, 1, 3, True, False)`` produced exactly this pair entry.
"""

import json
from pathlib import Path

import pytest

from marvd_mcp.geometry import GeometryError
from marvd_mcp.geometry.seam_json import parse_seams, parse_shapes, shape_by_id

LIVE_SEWING_PAYLOAD = (
    Path(__file__).resolve().parent
    / "fixtures/host-evidence"
    / "sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49/patterns-after.json"
)


def _line(identifier, points, kind="Straight"):
    return {
        "ID": identifier,
        "PointList": [{"PointType": kind, "Position": {"x": x, "y": y}} for x, y in points],
    }


def _payload(seams=(), point_type="Straight"):
    return {
        "PatternList": [
            {
                "ID": "g2n60d",
                "Name": "MCP_SEW_A",
                "ShapeInfo": {
                    "LineList": [
                        _line("xJTdC0", [(0.0, 0.0), (100.0, 0.0)], point_type),
                        _line("DSixzQ", [(100.0, 0.0), (100.0, 150.0)], point_type),
                        _line("LBiIsH", [(100.0, 150.0), (0.0, 150.0)], point_type),
                        _line("4Lf9ES", [(0.0, 150.0), (0.0, 0.0)], point_type),
                    ]
                },
                "InternalLineList": [
                    {
                        "ID": "2xEBJK",
                        "LineList": [_line("AA5lHT", [(0.0, 0.0), (100.0, 0.0)], point_type)],
                    }
                ],
            },
            {
                "ID": "KisNIB",
                "Name": "MCP_SEW_B",
                "ShapeInfo": {
                    "LineList": [
                        _line("gLn2Ix", [(200.0, 0.0), (300.0, 0.0)], point_type),
                        _line("d12Zeh", [(300.0, 0.0), (300.0, 150.0)], point_type),
                        _line("xKYgV9", [(300.0, 150.0), (200.0, 150.0)], point_type),
                        _line("yeGNIg", [(200.0, 150.0), (200.0, 0.0)], point_type),
                    ]
                },
                "InternalLineList": [
                    {
                        "ID": "6DBkBp",
                        "LineList": [_line("ym7Xwa", [(200.0, 0.0), (300.0, 0.0)], point_type)],
                    }
                ],
            },
        ],
        "SeamLinePairGroupList": list(seams),
    }


def _seam():
    return {
        "FoldData": {"iAngle": 180, "iStrength": 5},
        "Name": "Sewing_324382",
        "PairList": [
            {
                "First": {
                    "Direction": True,
                    "LengthParam": {"fEnd": 0.5, "fStart": 0.2},
                    "LineID": "DSixzQ",
                    "ShapeID": "g2n60d",
                },
                "Second": {
                    "Direction": False,
                    "LengthParam": {"fEnd": 0.69999999, "fStart": 1.0},
                    "LineID": "yeGNIg",
                    "ShapeID": "KisNIB",
                },
            }
        ],
        "bIsTurned": False,
    }


def test_ac040_observed_export_maps_seam_endpoints_and_direction():
    payload = _payload([_seam()])
    shapes = parse_shapes(payload)
    assert [shape.name for shape in shapes] == ["MCP_SEW_A", "MCP_SEW_B"]
    seams = parse_seams(payload)
    assert len(seams) == 1
    seam = seams[0]
    assert seam.name == "Sewing_324382" and seam.pair_count == 1 and seam.turned is False
    first = shape_by_id(shapes, seam.first.shape_id)
    second = shape_by_id(shapes, seam.second.shape_id)
    assert first.line(seam.first.line_id)[:2] == (True, 1)
    assert second.line(seam.second.line_id)[:2] == (True, 3)
    assert (seam.first.direction, seam.second.direction) == (True, False)
    assert first.line(seam.first.line_id)[2].start.x == 100.0
    assert second.line(seam.second.line_id)[2].end.y == 0.0


def test_ac041_empty_and_unmeasured_entries_fail_closed():
    assert parse_seams(_payload()) == ()
    # An unmeasured point type is still refused; the measured curve types are parsed by
    # geometry/curve_codec.py and covered in tests/test_v3_curve_codec.py.
    with pytest.raises(GeometryError, match="CURVE_POINT_TYPE_UNKNOWN"):
        parse_shapes(_payload([_seam()], point_type="Spline"))
    with pytest.raises(GeometryError, match="SEAM_JSON_LINE_UNRESOLVED"):
        parse_shapes(_payload())[0].line("unknown-line")


def test_live_recorded_export_maps_the_sewn_lines():
    """The parse path must still read MD's own recorded export, not just the synthetic one."""
    payload = json.loads(LIVE_SEWING_PAYLOAD.read_text(encoding="utf-8"))
    shapes = parse_shapes(payload)
    seams = parse_seams(payload)
    assert [[shape.name for shape in shapes], len(seams)] == [["MCP_SEW_A", "MCP_SEW_B"], 1]
    seam = seams[0]
    assert (seam.name, seam.pair_count, seam.turned) == ("Sewing_324382", 1, False)
    assert (seam.first.direction, seam.second.direction) == (True, False)
    assert (seam.first.start_ratio, seam.first.end_ratio) == (0.2, 0.5)
    first = shape_by_id(shapes, seam.first.shape_id)
    second = shape_by_id(shapes, seam.second.shape_id)
    assert first.line(seam.first.line_id)[:2] == (True, 1)
    assert second.line(seam.second.line_id)[:2] == (True, 3)
    assert first.line(seam.first.line_id)[2].is_straight is True
