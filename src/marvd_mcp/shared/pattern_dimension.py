"""Bounded straight outer-point schema and same-call absolute-coordinate readback.

MD's indexed response has a local Pattern ordinal. Only the separate correlated
GetPatternLineInfo.patternIndex identifies the addressed native pattern.
"""

import math
import re

from .codec import digest, loads

LIMIT = 1_000_000.0
TOLERANCE = 0.001


def point_move_readback_bound(pattern_count):
    """Two geometry reads and inventory: count, n names/fabrics/memberships,
    n-1 other geometries, and seam count. This bounds SDK entry, not solver work.
    """
    if type(pattern_count) is not int or not 1 <= pattern_count <= 32:
        raise ValueError("DIMENSION_PATTERN_COUNT_INVALID")
    return 4 * pattern_count + 3


def index(value, maximum=31):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("DIMENSION_INDEX_INVALID")
    return value


def coordinate(value):
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > LIMIT:
        raise ValueError("DIMENSION_COORDINATE_INVALID")
    return float(value)


def _ordinal(value):
    if type(value) is str and re.fullmatch(r"0|[1-9][0-9]*", value):
        value = int(value)
    return index(value, 16383)


def _rows(value, header, key):
    if not isinstance(value, list) or not value or set(value[0]) != {header}:
        raise ValueError("DIMENSION_GEOMETRY_HEADER_INVALID")
    rows = value[1:]
    if _ordinal(value[0][header]) != len(rows) or [_ordinal(r[key]) for r in rows] != list(
        range(len(rows))
    ):
        raise ValueError("DIMENSION_GEOMETRY_INDICES_INVALID")
    return rows


def validate_polygon(points):
    if len(points) != 4:
        raise ValueError("DIMENSION_FOUR_POINT_OUTLINE_REQUIRED")
    crosses = []
    for i, a in enumerate(points):
        b, c = points[(i + 1) % 4], points[(i + 2) % 4]
        if math.dist(a, b) <= TOLERANCE:
            raise ValueError("DIMENSION_DEGENERATE_EDGE")
        crosses.append((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]))
    if not (all(c > TOLERANCE for c in crosses) or all(c < -TOLERANCE for c in crosses)):
        raise ValueError("DIMENSION_NONCONVEX_OR_CROSSING_OUTLINE")


def point_geometry(raw, line_raw, pattern_index, expected_name):
    index(pattern_index)
    raw = loads(raw) if isinstance(raw, str) else raw
    lines = loads(line_raw) if isinstance(line_raw, str) else line_raw
    patterns = raw.get("Pattern InputInformation")
    if not isinstance(patterns, list) or len(patterns) != 1:
        raise ValueError("DIMENSION_INDEXED_PATTERN_REQUIRED")
    pattern = patterns[0]
    if (
        pattern.get("Pattern name") != expected_name
        or lines.get("patternName") != expected_name
        or type(lines.get("patternIndex")) is not int
        or lines["patternIndex"] != pattern_index
        or lines.get("status") != "success"
    ):
        raise ValueError("DIMENSION_PATTERN_CORRELATION_FAILED")
    points = _rows(pattern["PointList"], "Point count", "Point index")
    edges = _rows(pattern["LineList"], "Line count", "Line index")
    xy = [[coordinate(p["Point positionX"]), coordinate(p["Point positionY"])] for p in points]
    validate_polygon(xy)
    direct = lines.get("lines")
    if (
        len(edges) != 4
        or type(lines.get("lineCount")) is not int
        or lines["lineCount"] != 4
        or not isinstance(direct, list)
        or len(direct) != 4
    ):
        raise ValueError("DIMENSION_LINE_COUNT_INVALID")
    for i, (edge, observed) in enumerate(zip(edges, direct, strict=False)):
        if (
            edge.get("Line type") != "Straight type"
            or type(observed.get("lineIndex")) is not int
            or observed["lineIndex"] != i
        ):
            raise ValueError("DIMENSION_STRAIGHT_LINE_CORRELATION_REQUIRED")
        start = [coordinate(observed["start"][k]) for k in ("x", "y")]
        end = [coordinate(observed["end"][k]) for k in ("x", "y")]
        length = math.dist(xy[i], xy[(i + 1) % 4])
        if (
            math.dist(start, xy[i]) > TOLERANCE
            or math.dist(end, xy[(i + 1) % 4]) > TOLERANCE
            or abs(coordinate(edge["Line length"]) - length) > TOLERANCE
            or abs(coordinate(observed["length"]) - length) > TOLERANCE
        ):
            raise ValueError("DIMENSION_POINT_LINE_CORRELATION_FAILED")
    children = pattern.get("Children Information")
    if (
        not isinstance(children, list)
        or not children
        or set(children[0]) != {"Children shape count"}
    ):
        raise ValueError("DIMENSION_CHILD_SCHEMA_UNQUALIFIED")
    _ordinal(children[0]["Children shape count"])
    # The known count/header discrepancy is not reinterpreted as child addressing.
    # A mirrored base record is allowed only if its geometry equals the root.
    for child in children[1:]:
        if child.get("Shape type") != "Base Line" or _ordinal(child.get("Shape index")) != 0:
            raise ValueError("DIMENSION_INTERNAL_SHAPES_UNSUPPORTED")
        if "PointList" in child and child["PointList"] != pattern["PointList"]:
            raise ValueError("DIMENSION_BASE_POINTS_UNCORRELATED")
        if "LineList" in child and child["LineList"] != pattern["LineList"]:
            raise ValueError("DIMENSION_BASE_LINES_UNCORRELATED")
    return {
        "points": xy,
        "name": expected_name,
        "pattern_index": pattern_index,
        "point_metadata": [
            {k: v for k, v in p.items() if k not in {"Point positionX", "Point positionY"}}
            for p in points
        ],
        "line_metadata": [{k: v for k, v in p.items() if k != "Line length"} for p in edges],
        "children_metadata": [
            {k: v for k, v in c.items() if k not in {"PointList", "LineList"}} for c in children
        ],
    }


def prepare_point_move(operation, guard, load_module):
    if (operation.get("kind"), operation.get("module"), operation.get("function")) != (
        "api",
        "pattern_api",
        "MovePatternPoint",
    ):
        raise ValueError("READBACK_CONTRACT_MISMATCH")
    args = operation.get("args")
    if not isinstance(args, list) or len(args) != 4:
        raise ValueError("DIMENSION_ARGUMENTS_INVALID")
    pi, vi = index(args[0]), index(args[1], 3)
    target = [coordinate(args[2]), coordinate(args[3])]
    expected = (guard or {}).get("pattern", {})
    if (
        expected.get("index") != pi
        or type(expected.get("index")) is not int
        or not expected.get("name")
    ):
        raise ValueError("DIMENSION_TARGET_GUARD_REQUIRED")
    module, fabric = load_module("pattern_api"), load_module("fabric_api")
    count = index(module.GetPatternCount(), 32)
    if pi >= count:
        raise ValueError("DIMENSION_TARGET_STALE")
    before_raw = module.GetPatternInputInformation(pi)
    if (guard or {}).get("pattern_input_sha256") != digest(before_raw):
        raise ValueError("DIMENSION_GEOMETRY_STALE")
    before = point_geometry(before_raw, module.GetPatternLineInfo(pi), pi, expected["name"])
    proposed = [list(p) for p in before["points"]]
    proposed[vi] = target
    validate_polygon(proposed)
    if not TOLERANCE < math.dist(before["points"][vi], target) <= 20.0:
        raise ValueError("DIMENSION_MOVE_OUTSIDE_BOUNDED_DELTA")

    def inventory():
        if index(module.GetPatternCount(), 32) != count:
            raise ValueError("DIMENSION_PATTERN_COUNT_CHANGED")
        return {
            "names": [module.GetPatternPieceName(i) for i in range(count)],
            "fabrics": [index(fabric.GetFabricIndexForPattern(i), 16383) for i in range(count)],
            "other_geometry": {
                str(i): digest(module.GetPatternInputInformation(i))
                for i in range(count)
                if i != pi
            },
            "seam_count": index(module.GetSeamlinePairGroupCount(), 128),
            "memberships": [module.GetSeamlinePairGroupListInPattern(i) for i in range(count)],
        }

    invariant = inventory()

    def readback(value):
        after = point_geometry(
            module.GetPatternInputInformation(pi),
            module.GetPatternLineInfo(pi),
            pi,
            expected["name"],
        )
        unchanged = inventory() == invariant and all(
            after[k] == before[k] for k in ("point_metadata", "line_metadata", "children_metadata")
        )
        matched = (
            value is None
            and unchanged
            and all(
                math.dist(a, b) <= TOLERANCE
                for a, b in zip(after["points"], proposed, strict=False)
            )
        )
        return {
            "matched": matched,
            "changed": after["points"] != before["points"],
            "observation": {
                "adapter": "pattern_point_absolute_moved",
                "pattern_index": pi,
                "point_index": vi,
                "requested": target,
                "before": before,
                "after": after,
                "invariants_preserved": unchanged,
            },
            "artifacts": [],
        }

    readback.native_call_bound = point_move_readback_bound(count)
    return readback
