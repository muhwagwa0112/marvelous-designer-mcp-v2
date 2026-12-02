"""Bounded Bezier subdivision, exact polynomial area and conservative contour checks."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .model import Contour, GeometryError, GeometryTolerance, Point, Segment

_DEFAULT_TOLERANCE = GeometryTolerance()


def distance(a: Point, b: Point) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def point_line_distance(point: Point, a: Point, b: Point) -> float:
    dx, dy = b.x - a.x, b.y - a.y
    denominator = dx * dx + dy * dy
    if denominator == 0:
        return distance(point, a)
    t = max(0.0, min(1.0, ((point.x - a.x) * dx + (point.y - a.y) * dy) / denominator))
    return distance(point, Point(a.x + t * dx, a.y + t * dy))


def flatten(
    segment: Segment, tolerance_mm: float, *, max_segments: int = 4096
) -> tuple[Point, ...]:
    """Convex-hull distance bound, with control-polygon excess guarding backtracking.

    This is a bounded approximation for validation/explicit output approximation;
    the original Bezier is never replaced in the design model.
    """
    if not math.isfinite(tolerance_mm) or tolerance_mm <= 0:
        raise GeometryError("CURVE_TOLERANCE_REQUIRED")
    stack = [((segment.start, *segment.controls, segment.end), 0)]
    output = [segment.start]
    while stack:
        polygon, depth = stack.pop()
        chord = distance(polygon[0], polygon[-1])
        excess = sum(distance(a, b) for a, b in zip(polygon, polygon[1:], strict=False)) - chord
        flat = max(
            (point_line_distance(p, polygon[0], polygon[-1]) for p in polygon[1:-1]), default=0
        )
        if flat <= tolerance_mm and excess <= tolerance_mm:
            output.append(polygon[-1])
        else:
            if depth >= 32:
                raise GeometryError("CURVE_SUBDIVISION_LIMIT")
            levels = [polygon]
            while len(levels[-1]) > 1:
                levels.append(
                    tuple(
                        Point((a.x + b.x) / 2, (a.y + b.y) / 2)
                        for a, b in zip(levels[-1], levels[-1][1:], strict=False)
                    )
                )
            left = tuple(level[0] for level in levels)
            right = tuple(level[-1] for level in reversed(levels))
            stack.extend(((right, depth + 1), (left, depth + 1)))
        if len(output) + len(stack) - 1 > max_segments:
            raise GeometryError("CURVE_SEGMENT_BUDGET_EXCEEDED")
    return tuple(output)


def _power(values: tuple[float, ...]) -> tuple[float, ...]:
    n = len(values) - 1
    return tuple(
        sum(
            values[i] * math.comb(n, i) * math.comb(n - i, k - i) * (-1) ** (k - i)
            for i in range(k + 1)
        )
        for k in range(n + 1)
    )


def signed_area(contour: Contour) -> float:
    # Green's theorem, integrated exactly for degree <=3 polynomials (float arithmetic).
    total = 0.0
    origin = contour.segments[0].start
    for edge in contour.segments:
        points = (edge.start, *edge.controls, edge.end)
        x = _power(tuple(p.x - origin.x for p in points))
        y = _power(tuple(p.y - origin.y for p in points))
        for i in range(len(x)):
            for j in range(1, len(y)):
                total += (x[i] * j * y[j] - y[i] * j * x[j]) / (i + j)
    return total / 2


def segment_bounds(segment: Segment) -> tuple[float, float, float, float]:
    """Exact degree <=3 coordinate extrema, without using the control hull as bounds."""
    points = (segment.start, *segment.controls, segment.end)
    axes = []
    for values in (tuple(p.x for p in points), tuple(p.y for p in points)):
        coefficients = _power(values)
        a = 3 * coefficients[3] if len(coefficients) == 4 else 0.0
        b = 2 * coefficients[2] if len(coefficients) >= 3 else 0.0
        c = coefficients[1]
        candidates = [0.0, 1.0]
        if abs(a) <= 1e-15:
            if abs(b) > 1e-15:
                candidates.append(-c / b)
        else:
            discriminant = b * b - 4 * a * c
            if discriminant >= 0:
                root = math.sqrt(discriminant)
                candidates.extend(((-b - root) / (2 * a), (-b + root) / (2 * a)))
        samples = [
            sum(value * t**i for i, value in enumerate(coefficients))
            for t in candidates
            if 0 <= t <= 1
        ]
        axes.append((min(samples), max(samples)))
    return axes[0][0], axes[1][0], axes[0][1], axes[1][1]


def arc_length(segment: Segment, *, tolerance_mm: float = 0.001) -> float:
    """Bezier chord/control-polygon bounds with a total absolute error budget."""
    if not math.isfinite(tolerance_mm) or tolerance_mm <= 0:
        raise GeometryError("CURVE_TOLERANCE_REQUIRED")
    stack = [((segment.start, *segment.controls, segment.end), tolerance_mm, 0)]
    total, leaves = 0.0, 0
    while stack:
        polygon, budget, depth = stack.pop()
        low = distance(polygon[0], polygon[-1])
        high = sum(distance(a, b) for a, b in zip(polygon, polygon[1:], strict=False))
        if high - low <= budget:
            total += (low + high) / 2
            leaves += 1
        else:
            if depth >= 32 or leaves + len(stack) >= 4095:
                raise GeometryError("CURVE_SEGMENT_BUDGET_EXCEEDED")
            levels = [polygon]
            while len(levels[-1]) > 1:
                levels.append(
                    tuple(
                        Point((a.x + b.x) / 2, (a.y + b.y) / 2)
                        for a, b in zip(levels[-1], levels[-1][1:], strict=False)
                    )
                )
            left = tuple(level[0] for level in levels)
            right = tuple(level[-1] for level in reversed(levels))
            stack.extend(((right, budget / 2, depth + 1), (left, budget / 2, depth + 1)))
    return total


def _cross(a: Point, b: Point, c: Point) -> float:
    return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)


def segment_gap(a: Point, b: Point, c: Point, d: Point) -> float:
    u, v, w, z = _cross(a, b, c), _cross(a, b, d), _cross(c, d, a), _cross(c, d, b)
    if ((u > 0 and v < 0) or (u < 0 and v > 0)) and ((w > 0 and z < 0) or (w < 0 and z > 0)):
        return 0.0
    return min(
        point_line_distance(a, c, d),
        point_line_distance(b, c, d),
        point_line_distance(c, a, b),
        point_line_distance(d, a, b),
    )


@dataclass(frozen=True)
class ValidatedContour:
    contour: Contour  # mm, preserving Beziers
    samples: tuple[tuple[Point, ...], ...]
    area_mm2: float | None
    winding: str | None
    validation_tolerance_mm: float


def validate_path(
    contour: Contour, *, tolerance: GeometryTolerance = _DEFAULT_TOLERANCE
) -> ValidatedContour:
    normalized = contour.millimetres()
    edges = normalized.segments
    if len(edges) > tolerance.max_segments or len({edge.id for edge in edges}) != len(edges):
        raise GeometryError("EDGE_IDS_OR_BUDGET_INVALID")
    for i, edge in enumerate(edges):
        if distance(edge.start, edge.end) <= tolerance.length_mm:
            raise GeometryError("ZERO_LENGTH_OR_CLOSED_SINGLE_EDGE")
        if i and edges[i - 1].end != edge.start:
            raise GeometryError("DISCONNECTED_CONTOUR")
    if normalized.closed and edges[-1].end != edges[0].start:
        # Near endpoints are also rejected. Merging would silently change geometry.
        raise GeometryError("CONTOUR_NOT_CLOSED")
    vertices = [edge.start for edge in edges] + ([] if normalized.closed else [edges[-1].end])
    for i, point in enumerate(vertices):
        if any(distance(point, other) <= tolerance.length_mm for other in vertices[i + 1 :]):
            raise GeometryError("DUPLICATE_POINT")
    samples, remaining = [], tolerance.max_segments
    for edge in edges:
        points = flatten(edge, tolerance.curve_validation_mm, max_segments=remaining)
        samples.append(points)
        remaining -= len(points) - 1
    sampled = tuple(samples)
    spans = [
        (a, b, edge.controls != ())
        for edge, points in zip(edges, sampled, strict=False)
        for a, b in zip(points, points[1:], strict=False)
    ]
    if len(spans) > tolerance.max_segments:
        raise GeometryError("CURVE_SEGMENT_BUDGET_EXCEEDED")
    for i, (a, b, curved) in enumerate(spans):
        if distance(a, b) <= tolerance.length_mm:
            raise GeometryError("DEGENERATE_CURVE_OR_EDGE")
        for j in range(i + 1, len(spans)):
            c, d, other_curved = spans[j]
            adjacent = j == i + 1 or (normalized.closed and i == 0 and j == len(spans) - 1)
            if adjacent:
                # Only the shared endpoint may touch; reject collinear backtracking.
                shared = b if j == i + 1 else a
                first = a if shared == b else b
                last = d if shared == c else c
                if (
                    abs(_cross(first, shared, last))
                    <= tolerance.length_mm * distance(first, shared)
                    and (first.x - shared.x) * (last.x - shared.x)
                    + (first.y - shared.y) * (last.y - shared.y)
                    > 0
                ):
                    raise GeometryError("ADJACENT_EDGE_OVERLAP")
                continue
            gap = segment_gap(a, b, c, d)
            if gap <= tolerance.length_mm:
                raise GeometryError("SELF_INTERSECTION_OR_TOUCH")
            uncertainty = tolerance.curve_validation_mm * (int(curved) + int(other_curved))
            if uncertainty and gap <= uncertainty + tolerance.length_mm:
                raise GeometryError("CURVE_CLEARANCE_UNRESOLVED_REDUCE_TOLERANCE")
    area = signed_area(normalized) if normalized.closed else None
    if area is not None and abs(area) <= tolerance.area_mm2:
        raise GeometryError("ZERO_AREA")
    return ValidatedContour(
        normalized,
        sampled,
        area,
        None if area is None else "ccw" if area > 0 else "cw",
        tolerance.curve_validation_mm,
    )


def validate_outline(
    contour: Contour, *, tolerance: GeometryTolerance = _DEFAULT_TOLERANCE
) -> ValidatedContour:
    if not contour.closed or len(contour.segments) < 2:
        raise GeometryError("CLOSED_OUTLINE_REQUIRED")
    return validate_path(contour, tolerance=tolerance)
