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
from marvd_mcp.shared.seam_relations import SeamRelationError
from marvd_mcp.shared.seam_relations import parse_seams as parse_native_seams

LIVE_SEWING_PAYLOAD = (
    Path(__file__).resolve().parent
    / "fixtures/host-evidence"
    / "sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49/patterns-after.json"
)


def test_shared_relation_parser_preserves_host_types_unknown_ratios_and_error_codes():
    payload = json.loads(LIVE_SEWING_PAYLOAD.read_text(encoding="utf-8-sig"))
    assert parse_native_seams(payload) == parse_seams(payload)
    payload["SeamLinePairGroupList"][0]["PairList"][0]["First"].pop("LengthParam", None)
    assert parse_native_seams(payload)[0].first.start_ratio is None
    payload["SeamLinePairGroupList"][0]["PairList"][0]["First"]["Direction"] = 1
    with pytest.raises(SeamRelationError) as native:
        parse_native_seams(payload)
    with pytest.raises(GeometryError) as host:
        parse_seams(payload)
    assert native.value.reason_code == host.value.reason_code == "SEAM_JSON_DIRECTION_UNOBSERVED"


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


def _addressing(shape, reverse=False):
    from marvd_mcp.geometry.outline import distance
    from marvd_mcp.geometry.seam_inventory import AddressingChild, AddressingEdge, PatternAddressing

    edges = tuple(
        AddressingEdge(
            line.index,
            line.end if reverse else line.start,
            line.start if reverse else line.end,
            distance(line.start, line.end),
        )
        for line in shape.base_lines
    )
    return PatternAddressing(0, shape.name, (AddressingChild(None, edges),))


def test_shape_cumulative_ratio_on_second_edge_is_edge_local_and_reverse_is_preserved():
    from marvd_mcp.geometry.seam_inventory import SeamInventoryObserver

    payload = _payload([_seam()])
    shapes = parse_shapes(payload)
    seam = parse_seams(payload)[0]
    observer = SeamInventoryObserver()
    first = shapes[0]
    line = first.line(seam.first.line_id)[2]
    interval, available, raw, traversal = observer._interval(
        _addressing(first),
        first,
        line,
        seam.first,
        None,
        True,
    )
    assert interval == pytest.approx((0, 1))
    assert available == "observed" and raw == (0.2, 0.5) and traversal is True
    second = shapes[1]
    line = second.line(seam.second.line_id)[2]
    interval, available, raw, traversal = observer._interval(
        _addressing(second),
        second,
        line,
        seam.second,
        None,
        True,
    )
    assert interval == pytest.approx((0, 1))
    assert available == "observed" and traversal is False and raw[0] > raw[1]


def test_partial_interval_reverses_only_with_native_edge_orientation():
    from dataclasses import replace

    from marvd_mcp.geometry.seam_inventory import SeamInventoryObserver

    shape = parse_shapes(_payload())[0]
    end = replace(parse_seams(_payload([_seam()]))[0].first, start_ratio=0.23, end_ratio=0.35)
    line = shape.line(end.line_id)[2]
    observer = SeamInventoryObserver()
    interval, available, raw, traversal = observer._interval(
        _addressing(shape, reverse=True),
        shape,
        line,
        end,
        None,
        False,
    )
    assert interval == pytest.approx((0.5, 0.9))
    assert available == "observed" and traversal is True and raw == (0.23, 0.35)


@pytest.mark.parametrize(
    "start,end,availability",
    [(None, None, "unavailable"), (0.1, 0.5, "invalid"), (0.5, 0.2, "invalid")],
)
def test_missing_multi_edge_or_contradictory_ratios_never_become_full_edge(
    start, end, availability
):
    from dataclasses import replace

    from marvd_mcp.geometry.seam_inventory import SeamInventoryObserver

    shape = parse_shapes(_payload())[0]
    seam_end = replace(parse_seams(_payload([_seam()]))[0].first, start_ratio=start, end_ratio=end)
    line = shape.line(seam_end.line_id)[2]
    interval, state, _, _ = SeamInventoryObserver()._interval(
        _addressing(shape),
        shape,
        line,
        seam_end,
        None,
        True,
    )
    assert interval is None and state == availability
