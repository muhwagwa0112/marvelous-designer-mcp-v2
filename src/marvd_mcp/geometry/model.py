"""Unit-bearing, immutable design geometry, independent of MD's topology JSON."""

from __future__ import annotations

import math
from dataclasses import dataclass


class GeometryError(ValueError):
    def __init__(self, reason_code: str):
        self.reason_code = reason_code
        super().__init__(reason_code)


def finite(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise GeometryError("NONFINITE_COORDINATE")
    if abs(value) > 1e9:
        raise GeometryError("GEOMETRY_RANGE_EXCEEDED")
    return float(value)


def unit_scale(unit: str) -> float:
    scales = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4}
    if unit not in scales:
        raise GeometryError("EXPLICIT_PHYSICAL_UNIT_REQUIRED")
    return scales[unit]


@dataclass(frozen=True)
class Point:
    x: float
    y: float

    def __post_init__(self):
        object.__setattr__(self, "x", finite(self.x))
        object.__setattr__(self, "y", finite(self.y))

    def scaled(self, factor: float) -> Point:
        return Point(self.x * factor, self.y * factor)


@dataclass(frozen=True)
class Segment:
    id: str
    start: Point
    end: Point
    controls: tuple[Point, ...] = ()  # 0=line, 1=quadratic, 2=cubic Bezier

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id:
            raise GeometryError("EDGE_ID_REQUIRED")
        if type(self.controls) is not tuple or len(self.controls) > 2:
            raise GeometryError("UNSUPPORTED_CURVE")
        if not all(isinstance(p, Point) for p in (self.start, *self.controls, self.end)):
            raise GeometryError("POINT_REQUIRED")


@dataclass(frozen=True)
class Contour:
    segments: tuple[Segment, ...]
    unit: str
    closed: bool

    def __post_init__(self):
        unit_scale(self.unit)
        if type(self.closed) is not bool or type(self.segments) is not tuple:
            raise GeometryError("INVALID_CONTOUR")
        if not self.segments or not all(isinstance(item, Segment) for item in self.segments):
            raise GeometryError("EMPTY_CONTOUR")

    def millimetres(self) -> Contour:
        factor = unit_scale(self.unit)
        return Contour(
            tuple(
                Segment(
                    edge.id,
                    edge.start.scaled(factor),
                    edge.end.scaled(factor),
                    tuple(p.scaled(factor) for p in edge.controls),
                )
                for edge in self.segments
            ),
            "mm",
            self.closed,
        )


@dataclass(frozen=True)
class GeometryTolerance:
    length_mm: float = 0.001
    area_mm2: float = 0.001
    curve_validation_mm: float = 0.01
    max_segments: int = 4096

    def __post_init__(self):
        for value in (self.length_mm, self.area_mm2, self.curve_validation_mm):
            if finite(value) <= 0:
                raise GeometryError("POSITIVE_TOLERANCE_REQUIRED")
        if type(self.max_segments) is not int or not 3 <= self.max_segments <= 16384:
            raise GeometryError("INVALID_SEGMENT_BUDGET")


def contour_from_points(points, *, unit: str, closed: bool, prefix: str = "edge") -> Contour:
    """Explicit closed=True joins last to first. Never merges/snaps near points."""
    vertices = tuple(p if isinstance(p, Point) else Point(*p) for p in points)
    if len(vertices) < (3 if closed else 2):
        raise GeometryError("TOO_FEW_POINTS")
    pairs = zip(vertices, vertices[1:] + (vertices[:1] if closed else ()), strict=False)
    return Contour(
        tuple(Segment(f"{prefix}:{i}", a, b) for i, (a, b) in enumerate(pairs)), unit, closed
    )
