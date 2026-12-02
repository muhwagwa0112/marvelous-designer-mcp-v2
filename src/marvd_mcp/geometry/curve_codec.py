"""Curved outline segments from MD's own pattern JSON.

Measured on MD 2026.1.149.58486 (curve probe
artifacts/host-fixtures/curve-probe-9c0dbeb3-57de-48fc-ae8e-04060e36ca60, exported with
ExportPatternJSON):

* Straight is a plain vertex and its segment is a chord.
* Polyline marks a smooth through-point. The outline keeps one point for it while the
  pattern's internal line carries MD's own dense sampling (59 stored points for one typed
  vertex in the measured rectangle), so no control points exist to reproduce here.
* Bezier Curve stores one point per authored typed vertex and MD pairs them. Sending one
  typed vertex at (100, 0) between (0, 0) and (100, 150) produced
  Straight(0,0) -> Bezier(0,0) -> Bezier(100,0) -> Straight(100,150): MD duplicated the
  previous vertex to complete the pair, so the segment is the cubic
  (previous, previous, authored, next). Sending two adjacent typed vertices (100, 0) and
  (100, 150) produced Straight(0,0) -> Bezier(100,0) -> Bezier(100,150) -> Straight(0,150),
  i.e. the two authored vertices are the control points, and three adjacent typed vertices
  produced four Bezier points (two cubics) because MD again duplicated a neighbour to keep
  the run even. A run longer than one cubic therefore carries several control points whose
  intermediate anchors exist only in MD's own sampling.
* Polyline stores one through-point per authored typed vertex, so adjacent typed vertices
  simply accumulate (measured: Straight, Polyline, Polyline, Straight).

Only those three point types are accepted; an unresolved layout fails closed instead of being
approximated. This module reports geometry, it never claims MD's sampling, arc length or
topology equivalence - MD's internal line remains the authority for those.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .model import GeometryError, Point, finite

STRAIGHT = "Straight"
POLYLINE = "Polyline"
BEZIER = "Bezier Curve"
POINT_TYPES = (STRAIGHT, POLYLINE, BEZIER)


@dataclass(frozen=True)
class TypedPoint:
    kind: str
    position: Point


def typed_point(entry: Any) -> TypedPoint:
    """Validate one exported outline point without guessing its type."""
    if not isinstance(entry, dict):
        raise GeometryError("CURVE_POINT_INVALID")
    kind = entry.get("PointType")
    if kind not in POINT_TYPES:
        raise GeometryError("CURVE_POINT_TYPE_UNKNOWN")
    position = entry.get("Position")
    if not isinstance(position, dict) or set(position) != {"x", "y"}:
        raise GeometryError("CURVE_POINT_POSITION_INVALID")
    return TypedPoint(kind=kind, position=Point(finite(position["x"]), finite(position["y"])))


def typed_points(entries: Any) -> tuple[TypedPoint, ...]:
    if not isinstance(entries, list) or len(entries) < 2:
        raise GeometryError("CURVE_POINTS_INVALID")
    return tuple(typed_point(entry) for entry in entries)


def classification(points: tuple[TypedPoint, ...]) -> str:
    return "straight" if all(point.kind == STRAIGHT for point in points) else "curved"


def _pair(value: Point) -> list:
    return [value.x, value.y]


def segments(points: tuple[TypedPoint, ...], *, closed: bool = False) -> tuple:
    """Compile the measured layout into explicit segments.

    Polyline points keep sampling='host_sampled' because MD interpolates them; only Bezier
    Curve pairs carry control points, and a run that is not exactly one pair between two
    stored vertices is refused as unverified.
    """
    if len(points) < 2:
        raise GeometryError("CURVE_POINTS_INVALID")
    if closed:
        # Rotate at an actual anchor so the closing control run is parsed by the
        # same measured pair rule. The closing edge must never silently disappear.
        anchors = [i for i, point in enumerate(points) if point.kind == STRAIGHT]
        if not anchors:
            raise GeometryError("CURVE_LAYOUT_UNVERIFIED")
        start = anchors[0]
        points = points[start:] + points[:start]
        if points[-1] != points[0]:
            points += points[:1]
    compiled = []
    position = 0
    while position < len(points) - 1:
        current = points[position]
        following = points[position + 1]
        if current.kind == BEZIER:
            raise GeometryError("CURVE_LAYOUT_UNVERIFIED")
        if following.kind == BEZIER:
            run = []
            index = position + 1
            while index < len(points) and points[index].kind == BEZIER:
                run.append(points[index])
                index += 1
            after = points[index] if index < len(points) else None
            if (
                after is None
                or after.kind != STRAIGHT
                or len(run) % 2
                or len(run) < 2
                or (current.kind != STRAIGHT and current.kind != POLYLINE)
            ):
                raise GeometryError("CURVE_LAYOUT_UNVERIFIED")
            if len(run) == 2:
                compiled.append(
                    {
                        "kind": "cubic",
                        "from": _pair(current.position),
                        "control1": _pair(run[0].position),
                        "control2": _pair(run[1].position),
                        "to": _pair(after.position),
                    }
                )
            else:
                compiled.append(
                    {
                        "kind": "bezier_run",
                        "from": _pair(current.position),
                        "to": _pair(after.position),
                        "controls": [_pair(item.position) for item in run],
                        "cubic_count": len(run) // 2,
                        "note": (
                            "MD stores one point per typed vertex; the intermediate "
                            "anchor geometry is defined by MD's own sampling"
                        ),
                    }
                )
            position = index
            continue
        segment = {
            "kind": "line" if following.kind == STRAIGHT else "polyline_through",
            "from": _pair(current.position),
            "to": _pair(following.position),
        }
        if following.kind != STRAIGHT:
            segment["sampling"] = "host_sampled"
        compiled.append(segment)
        position += 1
    return tuple(compiled)


def contour(points: tuple[TypedPoint, ...], *, closed: bool, unit: str = "mm"):
    """Verified line/cubic geometry only; through-point/run layouts need host data."""
    from .model import Contour, Segment

    edges = []
    for index, edge in enumerate(segments(points, closed=closed)):
        if edge["kind"] not in {"line", "cubic"}:
            raise GeometryError("CURVE_HOST_SAMPLING_REQUIRED")
        edges.append(
            Segment(
                str(index),
                Point(*edge["from"]),
                Point(*edge["to"]),
                ()
                if edge["kind"] == "line"
                else (Point(*edge["control1"]), Point(*edge["control2"])),
            )
        )
    return Contour(tuple(edges), unit, closed)


def cubic_point(segment: Any, t: float) -> list:
    """Evaluate a compiled cubic at t in [0, 1]; evaluation is ours, not MD's sampling."""
    if (
        not isinstance(segment, dict)
        or segment.get("kind") != "cubic"
        or type(t) not in (int, float)
        or not 0.0 <= t <= 1.0
    ):
        raise GeometryError("CURVE_CUBIC_ARGUMENT_INVALID")
    start, control1, control2, end = (
        segment[key] for key in ("from", "control1", "control2", "to")
    )
    inverse = 1.0 - t
    return [
        inverse**3 * start[axis]
        + 3 * inverse**2 * t * control1[axis]
        + 3 * inverse * t**2 * control2[axis]
        + t**3 * end[axis]
        for axis in (0, 1)
    ]


def sampler_available() -> bool:
    """MD's own dense sampling is not reproduced here, so no arc length is claimed."""
    return False
