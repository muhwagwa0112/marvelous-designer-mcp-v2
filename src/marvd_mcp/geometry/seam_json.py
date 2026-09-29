"""Seam relations from MD's own pattern JSON (``ExportPatternJSON``).

Observed live on MD 2026.1.149.58486 (probe journey
``sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49``): before sewing
``SeamLinePairGroupList`` is empty, and after one
``AddSeamlinePairGroup(0, 1, 1, 3, True, False)`` call the exported list carries the
group name plus, for each side, ``ShapeID``, ``LineID`` and the ``Direction`` booleans
that were requested. The public seamline getters expose only counts, membership and the
group name, so this export is the observation route for seam endpoints and direction.

Parsing is strict and fail-closed: identifiers must be non-empty strings, every point type
must be one of the measured types, and a Bezier run whose layout does not match the measured
pair rule is refused. Curved lines are parsed and classified through
geometry/curve_codec.py (measured 2026-09-22); arc length and MD's own dense sampling stay
unclaimed, so the internal line remains the authority for those.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .curve_codec import classification, segments, typed_points
from .model import GeometryError, Point, finite

EVIDENCE_ID = "sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49"
SEAM_LIST_KEY = "SeamLinePairGroupList"
PATTERN_LIST_KEY = "PatternList"


def _text(value: Any, reason: str) -> str:
    if not isinstance(value, str) or not value:
        raise GeometryError(reason)
    return value


def _line(entry: Any, identifier_key: str, index: int) -> ExportedLine:
    if not isinstance(entry, dict):
        raise GeometryError("SEAM_JSON_LINE_INVALID")
    identifier = _text(entry.get(identifier_key), "SEAM_JSON_LINE_ID_INVALID")
    try:
        points = typed_points(entry.get("PointList"))
        compiled = segments(points)
    except GeometryError as error:
        raise GeometryError(
            "SEAM_JSON_LINE_POINTS_INVALID"
            if error.reason_code == "CURVE_POINTS_INVALID"
            else error.reason_code
        ) from None
    return ExportedLine(
        identifier=identifier,
        index=index,
        points=tuple(point.position for point in points),
        point_types=tuple(point.kind for point in points),
        curve_segments=compiled,
        classification=classification(points),
    )


@dataclass(frozen=True)
class ExportedLine:
    identifier: str
    index: int
    points: tuple[Point, ...]
    point_types: tuple[str, ...] = ()
    curve_segments: tuple = ()
    classification: str = "straight"

    @property
    def is_straight(self) -> bool:
        return self.classification == "straight"

    @property
    def start(self) -> Point:
        return self.points[0]

    @property
    def end(self) -> Point:
        return self.points[-1]


@dataclass(frozen=True)
class ExportedShape:
    identifier: str
    name: str
    base_lines: tuple[ExportedLine, ...]
    internal_lines: tuple[tuple[ExportedLine, ...], ...]

    def line(self, line_id: str) -> tuple[bool, int, ExportedLine]:
        """Return (is_base, index, line) for one exported line id, never guessing."""
        matches = [
            (True, item.index, item) for item in self.base_lines if item.identifier == line_id
        ]
        for position, group in enumerate(self.internal_lines):
            matches.extend((False, position, item) for item in group if item.identifier == line_id)
        if len(matches) != 1:
            raise GeometryError("SEAM_JSON_LINE_UNRESOLVED")
        return matches[0]


@dataclass(frozen=True)
class ExportedSeamEnd:
    shape_id: str
    line_id: str
    direction: bool
    start_ratio: float | None
    end_ratio: float | None


@dataclass(frozen=True)
class ExportedSeam:
    name: str
    first: ExportedSeamEnd
    second: ExportedSeamEnd
    pair_count: int
    turned: bool


def _ratio(value: Any, reason: str) -> float | None:
    if value is None:
        return None
    number = finite(value)
    if not 0.0 <= number <= 1.0:
        raise GeometryError(reason)
    return float(number)


def _end(entry: Any) -> ExportedSeamEnd:
    if not isinstance(entry, dict):
        raise GeometryError("SEAM_JSON_END_INVALID")
    direction = entry.get("Direction")
    if type(direction) is not bool:
        raise GeometryError("SEAM_JSON_DIRECTION_UNOBSERVED")
    length = entry.get("LengthParam") if isinstance(entry.get("LengthParam"), dict) else {}
    return ExportedSeamEnd(
        shape_id=_text(entry.get("ShapeID"), "SEAM_JSON_SHAPE_ID_INVALID"),
        line_id=_text(entry.get("LineID"), "SEAM_JSON_LINE_ID_INVALID"),
        direction=direction,
        start_ratio=_ratio(length.get("fStart"), "SEAM_JSON_RATIO_INVALID"),
        end_ratio=_ratio(length.get("fEnd"), "SEAM_JSON_RATIO_INVALID"),
    )


def parse_shapes(payload: Any) -> tuple[ExportedShape, ...]:
    """Parse the observed PatternList into ids, names and per-line geometry."""
    if not isinstance(payload, dict) or not isinstance(payload.get(PATTERN_LIST_KEY), list):
        raise GeometryError("SEAM_JSON_PATTERN_LIST_MISSING")
    shapes = []
    for entry in payload[PATTERN_LIST_KEY]:
        if not isinstance(entry, dict):
            raise GeometryError("SEAM_JSON_PATTERN_INVALID")
        shape = entry.get("ShapeInfo")
        if not isinstance(shape, dict) or not isinstance(shape.get("LineList"), list):
            raise GeometryError("SEAM_JSON_SHAPE_INFO_MISSING")
        base = tuple(_line(item, "ID", index) for index, item in enumerate(shape["LineList"]))
        raw_internal = entry.get("InternalLineList") or []
        if not isinstance(raw_internal, list):
            raise GeometryError("SEAM_JSON_INTERNAL_LINES_INVALID")
        internal = []
        for group in raw_internal:
            if not isinstance(group, dict) or not isinstance(group.get("LineList"), list):
                raise GeometryError("SEAM_JSON_INTERNAL_LINES_INVALID")
            internal.append(
                tuple(_line(item, "ID", index) for index, item in enumerate(group["LineList"]))
            )
        shapes.append(
            ExportedShape(
                identifier=_text(entry.get("ID"), "SEAM_JSON_PATTERN_ID_INVALID"),
                name=_text(entry.get("Name"), "SEAM_JSON_PATTERN_NAME_INVALID"),
                base_lines=base,
                internal_lines=tuple(internal),
            )
        )
    if not shapes or len({shape.identifier for shape in shapes}) != len(shapes):
        raise GeometryError("SEAM_JSON_PATTERN_IDENTITY_INVALID")
    return tuple(shapes)


def parse_seams(payload: Any) -> tuple[ExportedSeam, ...]:
    """Parse the observed SeamLinePairGroupList; every side must be fully addressed."""
    if not isinstance(payload, dict) or not isinstance(payload.get(SEAM_LIST_KEY), list):
        raise GeometryError("SEAM_JSON_SEAM_LIST_MISSING")
    seams = []
    for entry in payload[SEAM_LIST_KEY]:
        if not isinstance(entry, dict):
            raise GeometryError("SEAM_JSON_GROUP_INVALID")
        pairs = entry.get("PairList")
        if not isinstance(pairs, list) or not pairs:
            raise GeometryError("SEAM_JSON_PAIR_LIST_INVALID")
        for pair in pairs:
            if not isinstance(pair, dict) or set(pair) != {"First", "Second"}:
                raise GeometryError("SEAM_JSON_PAIR_INVALID")
            seams.append(
                ExportedSeam(
                    name=_text(entry.get("Name"), "SEAM_JSON_GROUP_NAME_INVALID"),
                    first=_end(pair["First"]),
                    second=_end(pair["Second"]),
                    pair_count=len(pairs),
                    turned=entry.get("bIsTurned") is True,
                )
            )
    if len({seam.name for seam in seams}) != len(seams):
        raise GeometryError("SEAM_JSON_GROUP_NAME_DUPLICATE")
    return tuple(seams)


def shape_by_id(shapes: tuple[ExportedShape, ...], shape_id: str) -> ExportedShape:
    matches = [shape for shape in shapes if shape.identifier == shape_id]
    if len(matches) != 1:
        raise GeometryError("SEAM_JSON_SHAPE_UNRESOLVED")
    return matches[0]
