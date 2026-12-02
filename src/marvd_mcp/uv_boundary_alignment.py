"""Bounded contour/UV alignment calculations, without native authority.

Candidates retain every original boundary sample and texture index. Installed
callers authenticate anchors and profile-specific calibration before use.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict, deque
from dataclasses import dataclass

MAX_FACES = 250_000
MAX_BOUNDARY = 4_096
MAX_NATIVE_POINTS = 256
MAX_POINT_CHECKS = 8_000_000


class UVBoundaryError(ValueError):
    def __init__(self, reason_code: str):
        self.reason_code = reason_code
        super().__init__(reason_code)


def _require(value, reason):
    if not value:
        raise UVBoundaryError(reason)


@dataclass
class _Work:
    remaining: int = MAX_POINT_CHECKS

    def use(self, count=1):
        self.remaining -= count
        _require(self.remaining >= 0, "UV_BOUNDARY_ALIGNMENT_BUDGET_EXCEEDED")


def _point(value):
    _require(
        type(value) in (list, tuple)
        and len(value) == 2
        and all(type(x) in (int, float) and math.isfinite(x) and abs(x) <= 1e9 for x in value),
        "UV_BOUNDARY_COORDINATES_INVALID",
    )
    return float(value[0]), float(value[1])


def _tolerance(value):
    _require(
        type(value) in (int, float) and math.isfinite(value) and 0 < value <= 0.1,
        "UV_MEASURED_TOLERANCE_REQUIRED",
    )
    return float(value)


def _roundoff(points):
    # Arithmetic precision only; this is not a physical measurement tolerance.
    scale = max(1.0, *(abs(x) for point in points for x in point))
    return 64 * math.ulp(scale)


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _area(points):
    return (
        math.fsum(
            a[0] * b[1] - a[1] * b[0] for a, b in zip(points, points[1:] + points[:1], strict=False)
        )
        / 2
    )


def _arc(start, end, size, direction=1):
    """Original positional indices in cyclic order, including both endpoints."""
    result = [start]
    while result[-1] != end:
        result.append((result[-1] + direction) % size)
        _require(len(result) <= size, "UV_BOUNDARY_ARC_INVALID")
    return tuple(result)


def _segment_projection(point, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    squared = dx * dx + dy * dy
    _require(squared > 0 and math.isfinite(squared), "UV_BOUNDARY_ZERO_LENGTH_SEGMENT")
    t = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / squared
    clipped = min(1.0, max(0.0, t))
    return math.dist(point, (a[0] + clipped * dx, a[1] + clipped * dy)), t


def ordered_uv_boundary(mesh):
    """Keep distinct vt indices distinct, including coincident UV seam values."""
    texcoords, faces, corners = (
        mesh.get(key) for key in ("texture_coordinates", "faces", "face_corners")
    )
    _require(
        type(texcoords) is list
        and texcoords
        and type(faces) is list
        and 0 < len(faces) <= MAX_FACES
        and type(corners) is list
        and len(corners) == len(faces),
        "UV_BOUNDARY_FACE_CORNERS_REQUIRED",
    )
    edges = Counter()
    for face, bindings in zip(faces, corners, strict=True):
        _require(len(face) == len(bindings) == 3, "UV_BOUNDARY_TRIANGLES_REQUIRED")
        ids = []
        for vertex, corner in zip(face, bindings, strict=True):
            _require(
                type(corner) is list
                and len(corner) == 3
                and corner[0] == vertex
                and type(corner[1]) is int
                and 0 <= corner[1] < len(texcoords),
                "UV_BOUNDARY_FACE_CORNER_INVALID",
            )
            ids.append(corner[1])
        _require(len(set(ids)) == 3, "UV_BOUNDARY_DEGENERATE_TRIANGLE")
        edges.update(tuple(sorted((a, b))) for a, b in zip(ids, ids[1:] + ids[:1], strict=False))
    _require(edges and all(count <= 2 for count in edges.values()), "UV_BOUNDARY_NONMANIFOLD")
    adjacent = defaultdict(set)
    for (a, b), count in edges.items():
        if count == 1:
            adjacent[a].add(b)
            adjacent[b].add(a)
    _require(
        3 <= len(adjacent) <= MAX_BOUNDARY
        and all(len(neighbors) == 2 for neighbors in adjacent.values()),
        "UV_BOUNDARY_CLOSED_LOOP_REQUIRED",
    )
    start, previous = min(adjacent), None
    current, ordered, visited = start, [], set()
    while True:
        _require(current not in visited, "UV_BOUNDARY_REVISITED_VERTEX")
        ordered.append(current)
        visited.add(current)
        choices = sorted(adjacent[current] - ({previous} if previous is not None else set()))
        following = choices[0]
        if following == start:
            break
        previous, current = current, following
    _require(len(visited) == len(adjacent), "UV_BOUNDARY_MULTIPLE_LOOPS_UNSUPPORTED")
    points = [_point(texcoords[index]) for index in ordered]
    _require(
        all(a != b for a, b in zip(points, points[1:] + points[:1], strict=False)),
        "UV_BOUNDARY_ZERO_LENGTH_EDGE",
    )
    return ordered, [list(point) for point in points]


def _chain_split(points, chain, epsilon, work):
    """Return an original point to retain, or None for a forward straight run."""
    if len(chain) <= 2:
        return None
    a, b = points[chain[0]], points[chain[-1]]
    if a == b:
        return max(chain[1:-1], key=lambda i: math.dist(points[i], a))
    worst, worst_distance, previous_t, backwards = None, -1.0, 0.0, None
    for index in chain[1:-1]:
        work.use()
        distance, t = _segment_projection(points[index], a, b)
        if distance > worst_distance:
            worst, worst_distance = index, distance
        slack = 64 * math.ulp(max(1.0, abs(t), abs(previous_t)))
        if backwards is None and t < previous_t - slack:
            backwards = index
        previous_t = t
    if worst_distance > epsilon:
        return worst
    # Removing a point must not collapse a line that doubles back on itself.
    if previous_t > 1.0 + 64 * math.ulp(max(1.0, abs(previous_t))):
        return chain[-2]
    return backwards


def simplify_cyclic_boundary(points, epsilon, *, work=None):
    """Return retained original positions; never weld, reorder, or take a hull.

    Each removed run remains available through _arc and is checked again in mm.
    Epsilon is only a proposal tolerance; it never replaces the final tolerance.
    """
    points = tuple(_point(point) for point in points)
    _require(3 <= len(points) <= MAX_BOUNDARY, "UV_BOUNDARY_POINT_LIMIT")
    _require(
        type(epsilon) in (int, float) and math.isfinite(epsilon) and epsilon >= 0,
        "UV_BOUNDARY_PROPOSAL_TOLERANCE_INVALID",
    )
    _require(
        all(a != b for a, b in zip(points, points[1:] + points[:1], strict=False)),
        "UV_BOUNDARY_ZERO_LENGTH_EDGE",
    )
    original_area = _area(points)
    _require(math.isfinite(original_area) and original_area != 0, "UV_BOUNDARY_DEGENERATE")
    work = work or _Work()
    first = min(range(len(points)), key=lambda i: (points[i], i))
    opposite = max(range(len(points)), key=lambda i: math.dist(points[first], points[i]))
    retained = {first, opposite}
    stack = [_arc(first, opposite, len(points)), _arc(opposite, first, len(points))]
    while stack:
        chain = stack.pop()
        split = _chain_split(points, chain, epsilon, work)
        if split is not None:
            retained.add(split)
            offset = chain.index(split)
            stack.extend((chain[: offset + 1], chain[offset:]))
    _require(len(retained) >= 3, "UV_BOUNDARY_SIMPLIFICATION_DEGENERATE")
    ordered = sorted(retained)
    previous = {index: ordered[(i - 1) % len(ordered)] for i, index in enumerate(ordered)}
    following = {index: ordered[(i + 1) % len(ordered)] for i, index in enumerate(ordered)}
    queue = deque(ordered)
    while queue and len(retained) > 3:
        index = queue.popleft()
        if index not in retained:
            continue
        left, right = previous[index], following[index]
        if _chain_split(points, _arc(left, right, len(points)), epsilon, work) is None:
            retained.remove(index)
            following[left], previous[right] = right, left
            queue.extend((left, right))
    ordered = tuple(sorted(retained))
    reduced_area = _area(tuple(points[i] for i in ordered))
    _require(original_area * reduced_area > 0, "UV_BOUNDARY_ORIENTATION_CHANGED")
    return ordered


def affine_from_three(uv, xy):
    (u0, v0), (u1, v1), (u2, v2) = (_point(point) for point in uv)
    xy = [_point(point) for point in xy]
    det = (u1 - u0) * (v2 - v0) - (u2 - u0) * (v1 - v0)
    scale = math.hypot(u1 - u0, v1 - v0) * math.hypot(u2 - u0, v2 - v0)
    _require(
        scale > 0 and math.isfinite(det) and abs(det) > scale * 1e-12,
        "UV_ANCHORS_COLLINEAR_OR_ILL_CONDITIONED",
    )
    result = []
    for axis in (0, 1):
        d1, d2 = xy[1][axis] - xy[0][axis], xy[2][axis] - xy[0][axis]
        a = (d1 * (v2 - v0) - d2 * (v1 - v0)) / det
        b = ((u1 - u0) * d2 - (u2 - u0) * d1) / det
        result.append([a, b, xy[0][axis] - a * u0 - b * v0])
    _require(all(math.isfinite(x) for row in result for x in row), "UV_AFFINE_NONFINITE")
    return result


def transform2(matrix, point):
    u, v = point
    return [a * u + b * v + c for a, b, c in matrix]


def _match_forward_polyline(points, reference, tolerance, work):
    """Check every original point against the corresponding directed polyline."""
    lengths = [math.dist(a, b) for a, b in zip(reference, reference[1:], strict=False)]
    _require(lengths and all(length > 0 for length in lengths), "UV_NATIVE_ZERO_LENGTH_SEGMENT")
    offsets, total = [], 0.0
    for length in lengths:
        offsets.append(total)
        total += length
    previous_progress, maximum = -math.inf, 0.0
    for point in points:
        best = None
        for i, (a, b) in enumerate(zip(reference, reference[1:], strict=False)):
            work.use()
            distance, t = _segment_projection(point, a, b)
            progress = offsets[i] + min(1.0, max(0.0, t)) * lengths[i]
            row = (distance, progress)
            if best is None or row < best:
                best = row
        distance, progress = best
        if distance > tolerance:
            return False, distance
        if progress + 64 * math.ulp(max(1.0, total)) < previous_progress:
            return False, distance
        previous_progress, maximum = progress, max(maximum, distance)
    return True, maximum


@dataclass(frozen=True)
class AlignmentCandidate:
    matrix: tuple[tuple[float, float, float], tuple[float, float, float]]
    shift: int
    direction: int
    uv_corner_positions: tuple[int, ...]
    native_corner_positions: tuple[int, ...]
    uv_spans: tuple[tuple[int, ...], ...]
    native_spans: tuple[tuple[int, ...], ...]
    maximum_boundary_residual_mm: float
    proposal_tolerance_uv: float


def enumerate_boundary_transforms(
    uv_boundary, native_mm_boundary, tolerance_mm, *, simplification_tolerance_uv=None
):
    uv, native = (tuple(_point(p) for p in points) for points in (uv_boundary, native_mm_boundary))
    tolerance = _tolerance(tolerance_mm)
    _require(
        4 <= len(native) <= MAX_NATIVE_POINTS and 4 <= len(uv) <= MAX_BOUNDARY,
        "UV_BOUNDARY_NATIVE_LAYOUT_UNSUPPORTED",
    )
    work = _Work()
    native_corners = simplify_cyclic_boundary(native, _roundoff(native), work=work)
    if simplification_tolerance_uv is None:

        def diagonal(points):
            return math.hypot(
                max(p[0] for p in points) - min(p[0] for p in points),
                max(p[1] for p in points) - min(p[1] for p in points),
            )

        # This ratio proposes a coarser vertex list. It is NOT unit calibration.
        # Every original point is subsequently checked with the fitted matrix
        # and the unchanged tolerance in mm, in both directed polylines.
        simplification_tolerance_uv = max(
            _roundoff(uv), diagonal(uv) / max(diagonal(native), tolerance) * tolerance / 16
        )
    uv_corners = simplify_cyclic_boundary(uv, simplification_tolerance_uv, work=work)
    count = len(native_corners)
    _require(
        len(uv_corners) == count and 4 <= count <= MAX_NATIVE_POINTS,
        "UV_BOUNDARY_CORNER_LAYOUT_UNSUPPORTED",
    )
    reduced_uv = [uv[i] for i in uv_corners]
    second = max(range(1, count), key=lambda i: math.dist(reduced_uv[0], reduced_uv[i]))
    third = max(
        range(count), key=lambda i: abs(_cross(reduced_uv[0], reduced_uv[second], reduced_uv[i]))
    )
    anchor_positions = (0, second, third)
    uv_spans = tuple(
        _arc(uv_corners[i], uv_corners[(i + 1) % count], len(uv)) for i in range(count)
    )
    candidates = []
    for direction in (1, -1):
        for shift in range(count):
            mapped_corners = tuple(
                native_corners[(shift + direction * i) % count] for i in range(count)
            )
            targets = [native[i] for i in mapped_corners]
            matrix = affine_from_three(
                [reduced_uv[i] for i in anchor_positions], [targets[i] for i in anchor_positions]
            )
            work.use(count)
            if any(
                math.dist(transform2(matrix, p), q) > tolerance
                for p, q in zip(reduced_uv, targets, strict=True)
            ):
                continue
            native_spans = tuple(
                _arc(mapped_corners[i], mapped_corners[(i + 1) % count], len(native), direction)
                for i in range(count)
            )
            maximum, valid = 0.0, True
            for uv_span, native_span in zip(uv_spans, native_spans, strict=True):
                transformed = [transform2(matrix, uv[i]) for i in uv_span]
                target = [native[i] for i in native_span]
                for points, reference in ((transformed, target), (target, transformed)):
                    passed, error = _match_forward_polyline(points, reference, tolerance, work)
                    maximum = max(maximum, error)
                    if not passed:
                        valid = False
                        break
                if not valid:
                    break
            if valid:
                candidates.append(
                    AlignmentCandidate(
                        tuple(tuple(row) for row in matrix),
                        shift,
                        direction,
                        uv_corners,
                        mapped_corners,
                        uv_spans,
                        native_spans,
                        maximum,
                        float(simplification_tolerance_uv),
                    )
                )
    _require(candidates, "UV_NATIVE_TRANSFORM_NO_MATCH")
    return tuple(candidates)


@dataclass(frozen=True)
class UVAnchor:
    """Numerical projection of a source-authenticated current native/UV anchor."""

    source_vt_index: int
    native_xy_mm: tuple[float, float]


@dataclass(frozen=True)
class CalibratedLinearRule:
    """Two independent measured UV displacements and their native mm vectors.

    These values are not a receipt. Production source admission must bind them
    to the exact installed build, profile, and the rule's measured applicability.
    Translation is intentionally absent; use a current UVAnchor if needed.
    """

    uv_displacements: tuple[tuple[float, float], tuple[float, float]]
    native_displacements_mm: tuple[tuple[float, float], tuple[float, float]]
    tolerance_mm: float


def select_boundary_transform(
    candidates, *, texture_coordinates=None, anchors=(), linear_rule=None, tolerance_mm
):
    tolerance = _tolerance(tolerance_mm)
    _require(candidates, "UV_NATIVE_TRANSFORM_NO_MATCH")
    anchors = tuple(anchors)
    _require(len(anchors) <= 64, "UV_ANCHOR_LIMIT")
    if anchors:
        _require(texture_coordinates is not None, "UV_ANCHOR_TEXTURE_SOURCE_REQUIRED")
    prepared_anchors = []
    for anchor in anchors:
        _require(
            type(anchor) is UVAnchor
            and type(anchor.source_vt_index) is int
            and 0 <= anchor.source_vt_index < len(texture_coordinates),
            "UV_ANCHOR_SOURCE_INDEX_INVALID",
        )
        prepared_anchors.append(
            (_point(texture_coordinates[anchor.source_vt_index]), _point(anchor.native_xy_mm))
        )
    if linear_rule is not None:
        _require(type(linear_rule) is CalibratedLinearRule, "UV_LINEAR_RULE_INVALID")
        _require(
            type(linear_rule.uv_displacements) in (list, tuple)
            and type(linear_rule.native_displacements_mm) in (list, tuple),
            "UV_LINEAR_RULE_INDEPENDENT_DIRECTIONS_REQUIRED",
        )
        uv_deltas = tuple(_point(p) for p in linear_rule.uv_displacements)
        mm_deltas = tuple(_point(p) for p in linear_rule.native_displacements_mm)
        _require(
            len(uv_deltas) == len(mm_deltas) == 2, "UV_LINEAR_RULE_INDEPENDENT_DIRECTIONS_REQUIRED"
        )
        scale = math.hypot(*uv_deltas[0]) * math.hypot(*uv_deltas[1])
        determinant = uv_deltas[0][0] * uv_deltas[1][1] - uv_deltas[0][1] * uv_deltas[1][0]
        _require(
            scale > 0 and abs(determinant) > scale * 1e-12,
            "UV_LINEAR_RULE_INDEPENDENT_DIRECTIONS_REQUIRED",
        )
        rule_tolerance = _tolerance(linear_rule.tolerance_mm)
    accepted = []
    for candidate in candidates:
        matrix = candidate.matrix
        if any(math.dist(transform2(matrix, uv), xy) > tolerance for uv, xy in prepared_anchors):
            continue
        if linear_rule is not None:
            predictions = [
                [row[0] * delta[0] + row[1] * delta[1] for row in matrix] for delta in uv_deltas
            ]
            if any(
                math.dist(prediction, expected) > rule_tolerance
                for prediction, expected in zip(predictions, mm_deltas, strict=True)
            ):
                continue
        accepted.append(candidate)
    _require(len(accepted) == 1, "UV_NATIVE_TRANSFORM_AMBIGUOUS_OR_UNQUALIFIED")
    # Indexing is valid only after uniqueness; no first/best candidate fallback.
    return accepted[0]


def unique_boundary_transform(
    uv_boundary,
    native_mm_boundary,
    tolerance_mm,
    *,
    simplification_tolerance_uv=None,
    texture_coordinates=None,
    anchors=(),
    linear_rule=None,
):
    candidates = enumerate_boundary_transforms(
        uv_boundary,
        native_mm_boundary,
        tolerance_mm,
        simplification_tolerance_uv=simplification_tolerance_uv,
    )
    selected = select_boundary_transform(
        candidates,
        texture_coordinates=texture_coordinates,
        anchors=anchors,
        linear_rule=linear_rule,
        tolerance_mm=tolerance_mm,
    )
    return [list(row) for row in selected.matrix], selected.maximum_boundary_residual_mm


def current_uv_geometry_candidate(
    mesh,
    native_mm_boundary,
    tolerance_mm,
    *,
    source_paths_sha256,
    anchors=(),
    linear_rule=None,
    simplification_tolerance_uv=None,
):
    # Full mesh coverage is checked only after a single candidate is selected.
    from .garment_uv_rest import map_uv_panel

    _require(mesh.get("source_artifact"), "UV_CURRENT_PARTITION_ARTIFACT_REQUIRED")
    source_indices, boundary = ordered_uv_boundary(mesh)
    candidates = enumerate_boundary_transforms(
        boundary,
        native_mm_boundary,
        tolerance_mm,
        simplification_tolerance_uv=simplification_tolerance_uv,
    )
    selected = select_boundary_transform(
        candidates,
        texture_coordinates=mesh["texture_coordinates"],
        anchors=anchors,
        linear_rule=linear_rule,
        tolerance_mm=tolerance_mm,
    )
    matrix = [list(row) for row in selected.matrix]
    determinant = matrix[0][0] * matrix[1][1] - matrix[0][1] * matrix[1][0]
    row = {
        "uv_to_pattern_mm": matrix,
        "orientation": "preserved" if determinant > 0 else "mirrored",
        "tolerance_mm": tolerance_mm,
        "native_contours_mm": native_mm_boundary and [native_mm_boundary],
        "source_paths_sha256": source_paths_sha256,
        "grainline": None,
    }
    coverage = map_uv_panel(mesh, row)
    return {
        "candidate": row,
        "coverage": coverage,
        "source_boundary_vt_indices": source_indices,
        "source_corner_vt_indices": [source_indices[i] for i in selected.uv_corner_positions],
        "source_boundary_vt_spans": [
            [source_indices[i] for i in span] for span in selected.uv_spans
        ],
        "native_boundary_point_spans": [list(span) for span in selected.native_spans],
        "alignment_shift": selected.shift,
        "alignment_direction": selected.direction,
        "geometric_candidate_count": len(candidates),
        "proposal_tolerance_uv": selected.proposal_tolerance_uv,
        "maximum_boundary_residual_mm": selected.maximum_boundary_residual_mm,
        "physical_units_verified": False,
        "independent_transform_verified": False,
    }
