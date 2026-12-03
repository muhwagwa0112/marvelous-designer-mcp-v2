"""2D curved outline lowering, analytic arc-length, winding & readback verification (WP-3).

Lowers declarative 2D segments (lines, quadratic/cubic Beziers, circular arcs,
and polyline curves) into native Marvelous Designer ``(x_mm, y_mm, point_type)``
triples (``0=Straight``, ``2=Curve``, ``3=Bezier``) with finite-coordinate,
continuity, self-intersection, and CCW winding validation.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

MD_POINT_STRAIGHT = 0
MD_POINT_CURVE = 2
MD_POINT_BEZIER = 3

# Exact 5-point Gauss-Legendre nodes and weights on [-1, 1].
_GL5_A = math.sqrt(5.0 - 2.0 * math.sqrt(10.0 / 7.0)) / 3.0
_GL5_B = math.sqrt(5.0 + 2.0 * math.sqrt(10.0 / 7.0)) / 3.0
_GL5_WA = (322.0 + 13.0 * math.sqrt(70.0)) / 900.0
_GL5_WB = (322.0 - 13.0 * math.sqrt(70.0)) / 900.0
_GL5_NODES: tuple[float, ...] = (-_GL5_B, -_GL5_A, 0.0, _GL5_A, _GL5_B)
_GL5_WEIGHTS: tuple[float, ...] = (_GL5_WB, _GL5_WA, 128.0 / 225.0, _GL5_WA, _GL5_WB)

SegmentKind = Literal["line", "cubic_bezier", "quadratic_bezier", "arc", "polyline_curve"]


def _finite_float(value: Any, *, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(float(value)):
        raise ValueError(f"CURVE_NON_FINITE_VALUE:{label}")
    return float(value)


def _clean_point(pt: Sequence[Any], *, label: str) -> tuple[float, float]:
    if not isinstance(pt, (tuple, list)) or len(pt) < 2:
        raise ValueError(f"CURVE_INVALID_POINT:{label}")
    return (_finite_float(pt[0], label=f"{label}.x"), _finite_float(pt[1], label=f"{label}.y"))


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


@dataclass(frozen=True)
class SegmentSpec:
    """One declarative 2D outline or internal-shape segment in millimetres."""

    kind: SegmentKind
    points: tuple[tuple[float, float], ...] = ()
    center: tuple[float, float] | None = None
    radius: float | None = None
    start_deg: float | None = None
    end_deg: float | None = None

    def __post_init__(self) -> None:
        if self.kind not in {"line", "cubic_bezier", "quadratic_bezier", "arc", "polyline_curve"}:
            raise ValueError(f"CURVE_UNSUPPORTED_SEGMENT_KIND:{self.kind}")
        if self.kind == "arc":
            if self.center is None or self.radius is None:
                raise ValueError("CURVE_ARC_CENTER_AND_RADIUS_REQUIRED")
            if self.start_deg is None or self.end_deg is None:
                raise ValueError("CURVE_ARC_ANGLES_REQUIRED")
            clean_center = _clean_point(self.center, label="arc.center")
            r = _finite_float(self.radius, label="arc.radius")
            s_deg = _finite_float(self.start_deg, label="arc.start_deg")
            e_deg = _finite_float(self.end_deg, label="arc.end_deg")
            if r <= 0.0:
                raise ValueError("CURVE_ARC_RADIUS_POSITIVE_REQUIRED")
            sweep = abs(e_deg - s_deg)
            if sweep <= 1e-9 or sweep > 360.0 + 1e-9:
                raise ValueError("CURVE_ARC_SWEEP_INVALID")
            object.__setattr__(self, "center", clean_center)
            object.__setattr__(self, "radius", r)
            object.__setattr__(self, "start_deg", s_deg)
            object.__setattr__(self, "end_deg", e_deg)
            object.__setattr__(self, "points", ())
            return

        cleaned = tuple(
            _clean_point(pt, label=f"{self.kind}.points[{i}]") for i, pt in enumerate(self.points)
        )
        expected_counts = {"line": 2, "quadratic_bezier": 3, "cubic_bezier": 4}
        if self.kind in expected_counts:
            if len(cleaned) != expected_counts[self.kind]:
                raise ValueError(
                    f"CURVE_SEGMENT_POINT_COUNT_INVALID:{self.kind}:"
                    f"expected_{expected_counts[self.kind]}_got_{len(cleaned)}"
                )
        elif len(cleaned) < 2:
            raise ValueError("CURVE_POLYLINE_REQUIRES_AT_LEAST_TWO_POINTS")
        if self.kind == "line" and _dist(cleaned[0], cleaned[1]) <= 1e-9:
            raise ValueError("CURVE_DEGENERATE_ZERO_LENGTH_LINE")
        object.__setattr__(self, "points", cleaned)

    @property
    def start_point(self) -> tuple[float, float]:
        if self.kind == "arc":
            assert (
                self.center is not None and self.radius is not None and self.start_deg is not None
            )
            rad = math.radians(self.start_deg)
            return (
                self.center[0] + self.radius * math.cos(rad),
                self.center[1] + self.radius * math.sin(rad),
            )
        return self.points[0]

    @property
    def end_point(self) -> tuple[float, float]:
        if self.kind == "arc":
            assert self.center is not None and self.radius is not None and self.end_deg is not None
            rad = math.radians(self.end_deg)
            return (
                self.center[0] + self.radius * math.cos(rad),
                self.center[1] + self.radius * math.sin(rad),
            )
        return self.points[-1]

    def reversed(self) -> SegmentSpec:
        if self.kind == "arc":
            return SegmentSpec(
                kind="arc",
                center=self.center,
                radius=self.radius,
                start_deg=self.end_deg,
                end_deg=self.start_deg,
            )
        return SegmentSpec(kind=self.kind, points=tuple(reversed(self.points)))


def _elevate_quadratic_to_cubic(
    p0: tuple[float, float], q: tuple[float, float], p2: tuple[float, float]
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]]:
    c1 = (p0[0] + (2.0 / 3.0) * (q[0] - p0[0]), p0[1] + (2.0 / 3.0) * (q[1] - p0[1]))
    c2 = (p2[0] + (2.0 / 3.0) * (q[0] - p2[0]), p2[1] + (2.0 / 3.0) * (q[1] - p2[1]))
    return (p0, c1, c2, p2)


def _eval_cubic(
    p0: tuple[float, float],
    c1: tuple[float, float],
    c2: tuple[float, float],
    p3: tuple[float, float],
    t: float,
) -> tuple[float, float]:
    u = 1.0 - t
    u2 = u * u
    t2 = t * t
    return (
        u2 * u * p0[0] + 3.0 * u2 * t * c1[0] + 3.0 * u * t2 * c2[0] + t2 * t * p3[0],
        u2 * u * p0[1] + 3.0 * u2 * t * c1[1] + 3.0 * u * t2 * c2[1] + t2 * t * p3[1],
    )


def _eval_cubic_deriv(
    p0: tuple[float, float],
    c1: tuple[float, float],
    c2: tuple[float, float],
    p3: tuple[float, float],
    t: float,
) -> tuple[float, float]:
    u = 1.0 - t
    return (
        3.0 * u * u * (c1[0] - p0[0])
        + 6.0 * u * t * (c2[0] - c1[0])
        + 3.0 * t * t * (p3[0] - c2[0]),
        3.0 * u * u * (c1[1] - p0[1])
        + 6.0 * u * t * (c2[1] - c1[1])
        + 3.0 * t * t * (p3[1] - c2[1]),
    )


def _gl5_integrate(func: Any, a: float, b: float) -> float:
    mid = 0.5 * (a + b)
    half = 0.5 * (b - a)
    return half * sum(
        w * func(mid + half * x) for x, w in zip(_GL5_NODES, _GL5_WEIGHTS, strict=True)
    )


def _composite_gl5(func: Any, a: float = 0.0, b: float = 1.0, panels: int = 8) -> float:
    step = (b - a) / panels
    return sum(_gl5_integrate(func, a + i * step, a + (i + 1) * step) for i in range(panels))


def analytic_segment_length(segment: SegmentSpec) -> float:
    """Compute exact or 5-point Gauss-Legendre arc length of ``segment`` in mm."""
    if segment.kind == "line":
        return _dist(segment.points[0], segment.points[1])
    if segment.kind == "arc":
        assert (
            segment.radius is not None
            and segment.start_deg is not None
            and segment.end_deg is not None
        )
        return segment.radius * abs(math.radians(segment.end_deg - segment.start_deg))
    if segment.kind == "polyline_curve":
        return sum(_dist(a, b) for a, b in zip(segment.points, segment.points[1:], strict=False))
    if segment.kind == "quadratic_bezier":
        p0, c1, c2, p3 = _elevate_quadratic_to_cubic(*segment.points)
    else:
        p0, c1, c2, p3 = segment.points

    def speed(t: float) -> float:
        dx, dy = _eval_cubic_deriv(p0, c1, c2, p3, t)
        return math.hypot(dx, dy)

    return _composite_gl5(speed, 0.0, 1.0, panels=8)


def _arc_to_cubics(
    segment: SegmentSpec, *, max_radial_error_mm: float
) -> list[
    tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]]
]:
    assert (
        segment.center is not None
        and segment.radius is not None
        and segment.start_deg is not None
        and segment.end_deg is not None
    )
    cx, cy = segment.center
    r = segment.radius
    theta0 = math.radians(segment.start_deg)
    theta1 = math.radians(segment.end_deg)
    sweep = theta1 - theta0
    # Split into sub-arcs <= 90 deg and refine until radial cubic error <= max_radial_error_mm.
    n = max(1, math.ceil(abs(sweep) / (math.pi / 2.0)))
    while n < 64:
        dtheta = abs(sweep) / n
        # Tight cubic-arc max radial deviation bound: r * (4/27) * sin^6(dtheta/4) / cos^2(dtheta/4)
        s = math.sin(dtheta / 4.0)
        c = math.cos(dtheta / 4.0)
        radial_err = r * (4.0 / 27.0) * (s**6) / max(c * c, 1e-12)
        if radial_err <= max_radial_error_mm:
            break
        n *= 2
    dtheta_signed = sweep / n
    handle_len = r * (4.0 / 3.0) * math.tan(dtheta_signed / 4.0)
    cubics = []
    for i in range(n):
        a0 = theta0 + i * dtheta_signed
        a1 = theta0 + (i + 1) * dtheta_signed
        p0 = (cx + r * math.cos(a0), cy + r * math.sin(a0))
        p3 = (cx + r * math.cos(a1), cy + r * math.sin(a1))
        c1 = (p0[0] - handle_len * math.sin(a0), p0[1] + handle_len * math.cos(a0))
        c2 = (p3[0] + handle_len * math.sin(a1), p3[1] - handle_len * math.cos(a1))
        cubics.append((p0, c1, c2, p3))
    return cubics


def _cubic_flatness_error(
    p0: tuple[float, float],
    c1: tuple[float, float],
    c2: tuple[float, float],
    p3: tuple[float, float],
) -> float:
    dx = p3[0] - p0[0]
    dy = p3[1] - p0[1]
    chord = math.hypot(dx, dy)
    if chord <= 1e-12:
        return max(_dist(p0, c1), _dist(p0, c2))
    d1 = abs((c1[0] - p0[0]) * dy - (c1[1] - p0[1]) * dx) / chord
    d2 = abs((c2[0] - p0[0]) * dy - (c2[1] - p0[1]) * dx) / chord
    # Convex hull bound: curve deviates from chord by at most 0.75 * max(d1, d2).
    return 0.75 * max(d1, d2)


def _split_cubic(
    p0: tuple[float, float],
    c1: tuple[float, float],
    c2: tuple[float, float],
    p3: tuple[float, float],
) -> tuple[
    tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]],
    tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]],
]:
    m01 = (0.5 * (p0[0] + c1[0]), 0.5 * (p0[1] + c1[1]))
    m12 = (0.5 * (c1[0] + c2[0]), 0.5 * (c1[1] + c2[1]))
    m23 = (0.5 * (c2[0] + p3[0]), 0.5 * (c2[1] + p3[1]))
    m012 = (0.5 * (m01[0] + m12[0]), 0.5 * (m01[1] + m12[1]))
    m123 = (0.5 * (m12[0] + m23[0]), 0.5 * (m12[1] + m23[1]))
    mid = (0.5 * (m012[0] + m123[0]), 0.5 * (m012[1] + m123[1]))
    return (p0, m01, m012, mid), (mid, m123, m23, p3)


def _sample_cubic(
    p0: tuple[float, float],
    c1: tuple[float, float],
    c2: tuple[float, float],
    p3: tuple[float, float],
    *,
    max_chord_error_mm: float,
    max_depth: int = 12,
) -> list[tuple[float, float]]:
    """Sample a cubic Bezier into polyline vertices with chord error <= max_chord_error_mm."""
    out = [p0]

    def recurse(
        a: tuple[float, float],
        b: tuple[float, float],
        c: tuple[float, float],
        d: tuple[float, float],
        depth: int,
    ) -> None:
        if depth >= max_depth or _cubic_flatness_error(a, b, c, d) <= max_chord_error_mm:
            out.append(d)
            return
        left, right = _split_cubic(a, b, c, d)
        recurse(*left, depth + 1)
        recurse(*right, depth + 1)

    recurse(p0, c1, c2, p3, 0)
    return out


def _sample_segment(
    segment: SegmentSpec, *, max_chord_error_mm: float
) -> list[tuple[float, float]]:
    if segment.kind == "line":
        return [segment.points[0], segment.points[1]]
    if segment.kind == "polyline_curve":
        return list(segment.points)
    if segment.kind == "arc":
        assert (
            segment.center is not None
            and segment.radius is not None
            and segment.start_deg is not None
            and segment.end_deg is not None
        )
        cx, cy = segment.center
        r = segment.radius
        theta0 = math.radians(segment.start_deg)
        theta1 = math.radians(segment.end_deg)
        sweep = theta1 - theta0
        # Exact sagitta formula: e = r * (1 - cos(dtheta / 2)).
        cos_half = max(-1.0, min(1.0, 1.0 - max_chord_error_mm / r))
        max_step = max(2.0 * math.acos(cos_half), 1e-4)
        steps = max(4, math.ceil(abs(sweep) / max_step))
        steps = min(steps, 1024)
        return [
            (
                cx + r * math.cos(theta0 + sweep * (i / steps)),
                cy + r * math.sin(theta0 + sweep * (i / steps)),
            )
            for i in range(steps + 1)
        ]
    if segment.kind == "quadratic_bezier":
        cubic = _elevate_quadratic_to_cubic(*segment.points)
    else:
        cubic = segment.points
    return _sample_cubic(*cubic, max_chord_error_mm=max_chord_error_mm)


def polygon_signed_area(points: Sequence[Sequence[float]]) -> float:
    """Compute signed area of a 2D polygon using Green's theorem / shoelace formula.

    Positive area indicates counter-clockwise (CCW) winding; negative indicates CW.
    """
    if len(points) < 3:
        raise ValueError("CURVE_POLYGON_MIN_THREE_POINTS_REQUIRED")
    clean = [_clean_point(pt, label=f"polygon[{i}]") for i, pt in enumerate(points)]
    area2 = 0.0
    n = len(clean)
    for i in range(n):
        x0, y0 = clean[i]
        x1, y1 = clean[(i + 1) % n]
        area2 += x0 * y1 - x1 * y0
    return 0.5 * area2


def outline_analytic_area(segments: Sequence[SegmentSpec]) -> float:
    """Exact signed Green's-theorem area of a closed mixed-segment contour in mm^2."""
    if not segments:
        raise ValueError("CURVE_SEGMENTS_EMPTY")
    total_2 = 0.0
    for seg in segments:
        if seg.kind == "line":
            (x0, y0), (x1, y1) = seg.points
            total_2 += x0 * y1 - x1 * y0
        elif seg.kind == "polyline_curve":
            for (x0, y0), (x1, y1) in zip(seg.points, seg.points[1:], strict=False):
                total_2 += x0 * y1 - x1 * y0
        elif seg.kind == "arc":
            assert (
                seg.center is not None
                and seg.radius is not None
                and seg.start_deg is not None
                and seg.end_deg is not None
            )
            cx, cy = seg.center
            r = seg.radius
            t0 = math.radians(seg.start_deg)
            t1 = math.radians(seg.end_deg)
            total_2 += (
                r * r * (t1 - t0)
                + r * cx * (math.sin(t1) - math.sin(t0))
                - r * cy * (math.cos(t1) - math.cos(t0))
            )
        else:
            cubic = (
                _elevate_quadratic_to_cubic(*seg.points)
                if seg.kind == "quadratic_bezier"
                else seg.points
            )

            def integrand(t: float, c=cubic) -> float:
                x, y = _eval_cubic(*c, t)
                dx, dy = _eval_cubic_deriv(*c, t)
                return x * dy - y * dx

            # Integrand is a polynomial of degree <= 5; 5-point Gauss-Legendre is exact up to deg 9.
            total_2 += _gl5_integrate(integrand, 0.0, 1.0)
    return 0.5 * total_2


def _orient(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: tuple[float, float], b: tuple[float, float], p: tuple[float, float]) -> bool:
    eps = 1e-9
    return (
        min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
    )


def _segments_intersect(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> bool:
    eps = 1e-9
    if (
        max(a1[0], a2[0]) < min(b1[0], b2[0]) - eps
        or max(b1[0], b2[0]) < min(a1[0], a2[0]) - eps
        or max(a1[1], a2[1]) < min(b1[1], b2[1]) - eps
        or max(b1[1], b2[1]) < min(a1[1], a2[1]) - eps
    ):
        return False
    o1 = _orient(a1, a2, b1)
    o2 = _orient(a1, a2, b2)
    o3 = _orient(b1, b2, a1)
    o4 = _orient(b1, b2, a2)
    if (o1 > eps and o2 < -eps or o1 < -eps and o2 > eps) and (
        o3 > eps and o4 < -eps or o3 < -eps and o4 > eps
    ):
        return True
    if abs(o1) <= eps and _on_segment(a1, a2, b1):
        return True
    if abs(o2) <= eps and _on_segment(a1, a2, b2):
        return True
    if abs(o3) <= eps and _on_segment(b1, b2, a1):
        return True
    return abs(o4) <= eps and _on_segment(b1, b2, a2)


def _check_no_self_intersection(vertices: Sequence[tuple[float, float]], *, closed: bool) -> None:
    edges: list[tuple[tuple[float, float], tuple[float, float]]] = []
    n = len(vertices)
    count = n if closed else n - 1
    for i in range(count):
        a = vertices[i]
        b = vertices[(i + 1) % n]
        if _dist(a, b) > 1e-9:
            edges.append((a, b))
    m = len(edges)
    for i in range(m):
        a1, a2 = edges[i]
        for j in range(i + 2, m):
            if closed and i == 0 and j == m - 1:
                continue
            b1, b2 = edges[j]
            if _segments_intersect(a1, a2, b1, b2):
                raise ValueError(
                    f"OUTLINE_SELF_INTERSECTION: non-adjacent edges {i} and {j} intersect"
                )


def _validate_continuity(
    segments: Sequence[SegmentSpec], *, closed: bool, closure_tol_mm: float = 1e-3
) -> None:
    if not segments:
        raise ValueError("CURVE_SEGMENTS_EMPTY")
    for i in range(len(segments) - 1):
        gap = _dist(segments[i].end_point, segments[i + 1].start_point)
        if gap > closure_tol_mm:
            raise ValueError(
                f"OUTLINE_DISCONTINUOUS: gap {gap:.4f} mm between segment {i} and {i + 1}"
            )
    if closed:
        gap = _dist(segments[-1].end_point, segments[0].start_point)
        if gap > closure_tol_mm:
            raise ValueError(f"OUTLINE_NOT_CLOSED: start/end gap {gap:.4f} mm")


def _sample_contour(
    segments: Sequence[SegmentSpec], *, max_chord_error_mm: float, closed: bool
) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for seg in segments:
        sampled = _sample_segment(seg, max_chord_error_mm=max_chord_error_mm)
        if pts and _dist(pts[-1], sampled[0]) <= 1e-6:
            pts.extend(sampled[1:])
        else:
            pts.extend(sampled)
    if closed and len(pts) > 1 and _dist(pts[0], pts[-1]) <= 1e-6:
        pts.pop()
    return pts


def lower_outline_to_md_points(
    segments: Sequence[SegmentSpec],
    *,
    max_chord_error_mm: float = 0.25,
    enforce_ccw: bool = True,
    curve_mode: Literal["bezier", "curve_points"] = "bezier",
    closed: bool = True,
) -> list[tuple[float, float, int]]:
    """Lower 2D curve segments into native MD ``(x_mm, y_mm, point_type)`` triples.

    Validates finite coordinates, segment continuity, non-degenerate area,
    absence of self-intersection on the sampled contour, and enforces CCW
    winding (``signed_area > 0``) when ``closed`` and ``enforce_ccw`` are True.
    """
    tol = _finite_float(max_chord_error_mm, label="max_chord_error_mm")
    if tol <= 0.0:
        raise ValueError("CURVE_MAX_CHORD_ERROR_POSITIVE_REQUIRED")
    if curve_mode not in {"bezier", "curve_points"}:
        raise ValueError(f"CURVE_MODE_INVALID:{curve_mode}")
    seq = list(segments)
    _validate_continuity(seq, closed=closed)

    sampled = _sample_contour(seq, max_chord_error_mm=tol, closed=closed)
    if closed:
        if len(sampled) < 3:
            raise ValueError("OUTLINE_TOO_FEW_VERTICES")
        _check_no_self_intersection(sampled, closed=True)
        area = outline_analytic_area(seq)
        if abs(area) <= 1e-6:
            raise ValueError("OUTLINE_DEGENERATE_AREA")
        if enforce_ccw and area < 0.0:
            seq = [seg.reversed() for seg in reversed(seq)]
    else:
        if len(sampled) < 2:
            raise ValueError("PATH_TOO_FEW_VERTICES")
        _check_no_self_intersection(sampled, closed=False)

    md_points: list[tuple[float, float, int]] = []

    def append_pt(x: float, y: float, ptype: int) -> None:
        md_points.append((float(x), float(y), int(ptype)))

    for seg in seq:
        if seg.kind == "line":
            p0 = seg.points[0]
            append_pt(p0[0], p0[1], MD_POINT_STRAIGHT)
        elif seg.kind == "polyline_curve":
            p0 = seg.points[0]
            append_pt(p0[0], p0[1], MD_POINT_STRAIGHT)
            for mid in seg.points[1:-1]:
                append_pt(mid[0], mid[1], MD_POINT_CURVE)
        elif seg.kind in {"cubic_bezier", "quadratic_bezier"}:
            cubic = (
                _elevate_quadratic_to_cubic(*seg.points)
                if seg.kind == "quadratic_bezier"
                else seg.points
            )
            p0, c1, c2, _p3 = cubic
            if curve_mode == "bezier":
                append_pt(p0[0], p0[1], MD_POINT_STRAIGHT)
                append_pt(c1[0], c1[1], MD_POINT_BEZIER)
                append_pt(c2[0], c2[1], MD_POINT_BEZIER)
            else:
                pts = _sample_cubic(*cubic, max_chord_error_mm=tol)
                append_pt(pts[0][0], pts[0][1], MD_POINT_STRAIGHT)
                for mid in pts[1:-1]:
                    append_pt(mid[0], mid[1], MD_POINT_CURVE)
        elif seg.kind == "arc":
            if curve_mode == "bezier":
                cubics = _arc_to_cubics(seg, max_radial_error_mm=tol)
                for idx_c, (p0, c1, c2, _p3) in enumerate(cubics):
                    # First point of the arc is a corner/anchor; split junctions are curve points.
                    append_pt(p0[0], p0[1], MD_POINT_STRAIGHT if idx_c == 0 else MD_POINT_CURVE)
                    append_pt(c1[0], c1[1], MD_POINT_BEZIER)
                    append_pt(c2[0], c2[1], MD_POINT_BEZIER)
            else:
                pts = _sample_segment(seg, max_chord_error_mm=tol)
                append_pt(pts[0][0], pts[0][1], MD_POINT_STRAIGHT)
                for mid in pts[1:-1]:
                    append_pt(mid[0], mid[1], MD_POINT_CURVE)

    if not closed:
        end = seq[-1].end_point
        append_pt(end[0], end[1], MD_POINT_STRAIGHT)

    return md_points


def _point_to_segment_distance(
    p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> float:
    vx = b[0] - a[0]
    vy = b[1] - a[1]
    l2 = vx * vx + vy * vy
    if l2 <= 1e-18:
        return _dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / l2))
    proj = (a[0] + t * vx, a[1] + t * vy)
    return _dist(p, proj)


def _point_to_polygon_distance(
    p: tuple[float, float], poly: Sequence[tuple[float, float]]
) -> float:
    n = len(poly)
    return min(_point_to_segment_distance(p, poly[i], poly[(i + 1) % n]) for i in range(n))


def verify_curved_outline_readback(
    expected_segments: Sequence[SegmentSpec],
    observed_points: Sequence[Sequence[float]],
    *,
    observed_area: float | None = None,
    observed_line_lengths: Sequence[float] | None = None,
    tolerance_mm: float = 0.5,
    area_rel_tol: float = 0.02,
) -> dict[str, Any]:
    """Compare MD pattern outline/area/line-length readback against analytic curves."""
    tol = _finite_float(tolerance_mm, label="tolerance_mm")
    rel_tol = _finite_float(area_rel_tol, label="area_rel_tol")
    if tol <= 0.0 or rel_tol <= 0.0:
        raise ValueError("CURVE_VERIFICATION_TOLERANCE_POSITIVE_REQUIRED")
    seq = list(expected_segments)
    _validate_continuity(seq, closed=True)
    if len(observed_points) < 3:
        raise ValueError("CURVE_OBSERVED_OUTLINE_TOO_FEW_POINTS")
    obs = [_clean_point(pt, label=f"observed_points[{i}]") for i, pt in enumerate(observed_points)]

    expected_lengths = [analytic_segment_length(seg) for seg in seq]
    expected_perimeter = sum(expected_lengths)
    expected_area = abs(outline_analytic_area(seq))
    if expected_area <= 1e-6:
        raise ValueError("OUTLINE_DEGENERATE_AREA")

    dense_expected = _sample_contour(seq, max_chord_error_mm=min(0.1, tol / 4.0), closed=True)
    obs_to_exp = max(_point_to_polygon_distance(p, dense_expected) for p in obs)
    exp_to_obs = max(_point_to_polygon_distance(p, obs) for p in dense_expected)
    max_point_error = max(obs_to_exp, exp_to_obs)

    obs_poly_area = abs(polygon_signed_area(obs))
    effective_area = (
        _finite_float(observed_area, label="observed_area")
        if observed_area is not None
        else obs_poly_area
    )
    area_rel_error = abs(effective_area - expected_area) / expected_area

    failures: list[str] = []
    if max_point_error > tol:
        failures.append(
            f"OUTLINE_CONTOUR_DEVIATION: max_error={max_point_error:.4f}mm > {tol:.4f}mm"
        )
    if area_rel_error > rel_tol:
        failures.append(
            f"OUTLINE_AREA_MISMATCH: observed={effective_area:.2f}, "
            f"expected={expected_area:.2f}, rel_error={area_rel_error:.4f} > {rel_tol:.4f}"
        )

    line_length_errors: list[float] = []
    if observed_line_lengths is not None:
        obs_lens = [
            _finite_float(val, label=f"observed_line_lengths[{i}]")
            for i, val in enumerate(observed_line_lengths)
        ]
        if len(obs_lens) == len(expected_lengths):
            line_length_errors = [
                abs(a - b) for a, b in zip(obs_lens, expected_lengths, strict=True)
            ]
            max_len_err = max(line_length_errors, default=0.0)
            if max_len_err > tol:
                failures.append(
                    f"OUTLINE_SEGMENT_LENGTH_MISMATCH: max_err={max_len_err:.4f}mm > {tol:.4f}mm"
                )
        else:
            perim_err = abs(sum(obs_lens) - expected_perimeter)
            line_length_errors = [perim_err]
            if perim_err > tol * max(1, len(seq)):
                failures.append(
                    f"OUTLINE_PERIMETER_MISMATCH: observed={sum(obs_lens):.2f}mm, "
                    f"expected={expected_perimeter:.2f}mm"
                )

    return {
        "passed": not failures,
        "expected_perimeter_mm": round(expected_perimeter, 6),
        "expected_area_mm2": round(expected_area, 6),
        "expected_segment_lengths_mm": [round(val, 6) for val in expected_lengths],
        "observed_point_count": len(obs),
        "observed_polygon_area_mm2": round(obs_poly_area, 6),
        "observed_area_mm2": round(effective_area, 6),
        "max_point_error_mm": round(max_point_error, 6),
        "area_rel_error": round(area_rel_error, 6),
        "line_length_errors_mm": [round(val, 6) for val in line_length_errors],
        "failures": failures,
    }
