"""Bounded clearance of complete thin triangle surfaces in common coordinates.

No thickness, distance cutoff, fit, solver history or arbitrary self-collision
claim. The caller must bind these arrays to its actual native export receipts.
"""

from __future__ import annotations

import math
import sys
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction

__all__ = [
    "measure_surface_clearance",
    "surface_clearance",
    "measure_self_collision",
    "measure_partition_self_collision",
]
_EPS = 64 * sys.float_info.epsilon
_MAX_VERTICES = 250_000
_MAX_TRIANGLES = 250_000
_MAX_WORK = 5_000_000
_MAX_EXACT = 50_000
_RAYS = (
    (1.0, math.sqrt(2), math.sqrt(3)),
    (math.sqrt(5), -1.0, math.sqrt(7)),
    (-math.sqrt(11), math.sqrt(13), 1.0),
    (math.sqrt(17), 1.0, -math.sqrt(19)),
)


class _Unavailable(ValueError):
    pass


class _RayDegenerate(ValueError):
    pass


class _Budget:
    def __init__(self, maximum):
        self.maximum, self.work, self.exact = maximum, 0, 0
        self.border = 0

    def spend(self):
        self.work += 1
        if self.work > self.maximum:
            raise _Unavailable("GEOMETRY_WORK_LIMIT")

    def check_exact_limit(self):
        if self.exact + self.border > _MAX_EXACT:
            raise _Unavailable("GEOMETRY_EXACT_PREDICATE_LIMIT")

    def exact_sign(self, calculate):
        self.exact += 1
        self.check_exact_limit()
        value = calculate()
        if value != 0:
            # A near-zero nonzero predicate is conservatively unresolved. Exact
            # zero is used only to recognize genuine shared boundaries/planes.
            raise _Unavailable("GEOMETRY_FLOATING_POINT_AMBIGUITY")
        return 0


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=False))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return math.fsum(x * y for x, y in zip(a, b, strict=False))


def _bounds(points):
    return tuple(min(p[k] for p in points) for k in range(3)), tuple(
        max(p[k] for p in points) for k in range(3)
    )


def _separate(a, b):
    # Min/max and strict comparison do not introduce arithmetic roundoff.
    return any(a[1][k] < b[0][k] or b[1][k] < a[0][k] for k in range(3))


def _orient3(a, b, c, p, budget):
    u, v, w = _sub(b, a), _sub(c, a), _sub(p, a)
    terms = (
        u[0] * v[1] * w[2],
        u[1] * v[2] * w[0],
        u[2] * v[0] * w[1],
        -u[0] * v[2] * w[1],
        -u[1] * v[0] * w[2],
        -u[2] * v[1] * w[0],
    )
    errors = [tuple(_EPS * (abs(x[k]) + abs(a[k])) for k in range(3)) for x in (b, c, p)]
    permanent = math.fsum(abs(t) for t in terms)
    propagated = 0.0
    for i, j, k in ((0, 1, 2), (1, 2, 0), (2, 0, 1), (0, 2, 1), (1, 0, 2), (2, 1, 0)):
        propagated += (abs(u[i]) + errors[0][i]) * (abs(v[j]) + errors[1][j]) * (
            abs(w[k]) + errors[2][k]
        ) - abs(u[i] * v[j] * w[k])
    value, error = math.fsum(terms), _EPS * permanent + max(0.0, propagated)
    if not math.isfinite(value) or not math.isfinite(error):
        raise _Unavailable("GEOMETRY_NUMERIC_RANGE_UNSUPPORTED")
    if abs(value) > error:
        return (1 if value > 0 else -1), value, error

    def exact():
        vectors = [tuple(Fraction(x[k]) - Fraction(a[k]) for k in range(3)) for x in (b, c, p)]
        normal = _cross(vectors[1], vectors[2])
        # Keep rational arithmetic here: math.fsum would convert Fractions to
        # binary64 and could incorrectly turn a tiny nonzero determinant into zero.
        return sum(x * y for x, y in zip(vectors[0], normal, strict=False))

    return budget.exact_sign(exact), 0.0, error


def _orient2(a, b, p, budget):
    x, y = b[0] - a[0], b[1] - a[1]
    q, r = p[0] - a[0], p[1] - a[1]
    value = x * r - y * q
    e = [_EPS * (abs(z[k]) + abs(a[k])) for z in (b, p) for k in range(2)]
    error = (
        _EPS * (abs(x * r) + abs(y * q))
        + abs(x) * e[3]
        + abs(r) * e[0]
        + e[0] * e[3]
        + abs(y) * e[2]
        + abs(q) * e[1]
        + e[1] * e[2]
    )
    if not math.isfinite(value) or not math.isfinite(error):
        raise _Unavailable("GEOMETRY_NUMERIC_RANGE_UNSUPPORTED")
    if abs(value) > error:
        return 1 if value > 0 else -1
    return budget.exact_sign(
        lambda: (
            (Fraction(b[0]) - Fraction(a[0])) * (Fraction(p[1]) - Fraction(a[1]))
            - (Fraction(b[1]) - Fraction(a[1])) * (Fraction(p[0]) - Fraction(a[0]))
        )
    )


@dataclass(slots=True)
class _Triangle:
    indices: tuple
    points: tuple
    box: tuple
    normal: tuple


@dataclass(slots=True)
class _Node:
    box: tuple
    items: tuple = ()
    left: object = None
    right: object = None


def _bvh(triangles, indices):
    low = tuple(min(triangles[i].box[0][k] for i in indices) for k in range(3))
    high = tuple(max(triangles[i].box[1][k] for i in indices) for k in range(3))
    node = _Node((low, high))
    if len(indices) <= 8:
        node.items = tuple(indices)
        return node
    axis = max(range(3), key=lambda k: high[k] - low[k])
    ordered = sorted(indices, key=lambda i: math.fsum(p[axis] / 3 for p in triangles[i].points))
    middle = len(ordered) // 2
    node.left = _bvh(triangles, ordered[:middle])
    node.right = _bvh(triangles, ordered[middle:])
    return node


class _Mesh:
    def __init__(self, value, *, avatar=False):
        if (
            type(value) is not dict
            or type(value.get("vertices")) not in (list, tuple)
            or type(value.get("faces")) not in (list, tuple)
        ):
            raise _Unavailable("TRIANGLE_MESH_SHAPE_INVALID")
        vertices, faces = value["vertices"], value["faces"]
        if not 1 <= len(vertices) <= _MAX_VERTICES or not 1 <= len(faces) <= _MAX_TRIANGLES:
            raise _Unavailable("TRIANGLE_MESH_SIZE_LIMIT")
        self.vertices = []
        for row in vertices:
            if (
                type(row) not in (list, tuple)
                or len(row) != 3
                or any(type(x) not in (int, float) for x in row)
            ):
                raise _Unavailable("VERTEX_COORDINATES_INVALID")
            point = tuple(float(x) for x in row)
            if not all(math.isfinite(x) for x in point):
                raise _Unavailable("VERTEX_COORDINATES_NONFINITE")
            self.vertices.append(point)
        self.welded, mapping, positions = [], [], {}
        for point in self.vertices:
            if avatar:
                index = positions.setdefault(point, len(positions))
                if index == len(self.welded):
                    self.welded.append(point)
            else:
                index = len(self.welded)
                self.welded.append(point)
            mapping.append(index)
        self.triangles, self.edges, seen = [], defaultdict(list), set()
        for face in faces:
            if (
                type(face) not in (list, tuple)
                or len(face) != 3
                or any(type(i) is not int or not 0 <= i < len(vertices) for i in face)
            ):
                raise _Unavailable("FINITE_TRIANGLES_REQUIRED")
            ids = tuple(mapping[i] for i in face)
            points = tuple(self.welded[i] for i in ids)
            u, v = _sub(points[1], points[0]), _sub(points[2], points[0])
            scale = max(abs(x) for row in (u, v) for x in row)
            if len(set(ids)) != 3 or scale == 0 or not math.isfinite(scale):
                raise _Unavailable("DEGENERATE_TRIANGLE")
            normalized = [tuple(x / scale for x in row) for row in (u, v)]
            normal = _cross(*normalized)
            if not all(math.isfinite(x) for x in normal) or max(abs(x) for x in normal) <= _EPS:
                raise _Unavailable("DEGENERATE_OR_NUMERICALLY_AMBIGUOUS_TRIANGLE")
            key = tuple(sorted(ids))
            if avatar and key in seen:
                raise _Unavailable("AVATAR_DUPLICATE_TRIANGLE")
            seen.add(key)
            index = len(self.triangles)
            self.triangles.append(_Triangle(ids, points, _bounds(points), normal))
            for a, b in zip(ids, (*ids[1:], ids[0]), strict=False):
                self.edges[tuple(sorted((a, b)))].append((index, a, b))
        self.box = _bounds(self.vertices)
        self.components = [0] * len(self.triangles)
        if avatar:
            self._closed_avatar()
        self.tree = _bvh(self.triangles, list(range(len(self.triangles))))

    def _closed_avatar(self):
        neighbors = [[] for _ in self.triangles]
        incidents = defaultdict(list)
        for _edge, uses in self.edges.items():
            if len(uses) != 2:
                raise _Unavailable("AVATAR_NOT_WATERTIGHT_OR_NONMANIFOLD")
            x, y = uses
            if x[1:] != y[1:][::-1]:
                raise _Unavailable("AVATAR_CONTRADICTORY_ORIENTATION")
            neighbors[x[0]].append(y[0])
            neighbors[y[0]].append(x[0])
        for i, triangle in enumerate(self.triangles):
            for vertex in triangle.indices:
                incidents[vertex].append(i)
        if len(incidents) != len(self.welded):
            raise _Unavailable("AVATAR_UNREFERENCED_VERTEX")
        for vertex, faces in incidents.items():
            pending, visited = [faces[0]], set()
            while pending:
                i = pending.pop()
                if i in visited:
                    continue
                visited.add(i)
                for j in neighbors[i]:
                    if vertex in self.triangles[j].indices:
                        pending.append(j)
            if len(visited) != len(faces):
                raise _Unavailable("AVATAR_NONMANIFOLD_VERTEX")
        unseen, component = set(range(len(self.triangles))), 0
        while unseen:
            pending = [next(iter(unseen))]
            while pending:
                i = pending.pop()
                if i not in unseen:
                    continue
                unseen.remove(i)
                self.components[i] = component
                pending.extend(neighbors[i])
            component += 1
        self.component_count = component


def _coplanar(a, b, budget):
    axis = max(range(3), key=lambda k: abs(a.normal[k]))

    def project(p):
        return tuple(p[k] for k in range(3) if k != axis)

    points = [tuple(project(p) for p in t.points) for t in (a, b)]
    boundary = False
    for own, other in (points, points[::-1]):
        winding = _orient2(*own, budget)
        if winding == 0:
            raise _Unavailable("COPLANAR_PROJECTION_DEGENERATE")
        for x, y in zip(own, (*own[1:], own[0]), strict=False):
            signs = [_orient2(x, y, p, budget) * winding for p in other]
            if max(signs) < 0:
                return 0
            boundary = boundary or max(signs) == 0
    return 2 if boundary else 1  # Boundary-only contact versus positive-area overlap.


def _clip(triangle, distances, axis):
    values = [(p[axis], 0.0) for p, d in zip(triangle.points, distances, strict=False) if d[0] == 0]
    for i, j in ((0, 1), (1, 2), (2, 0)):
        si, di, ei = distances[i]
        sj, dj, ej = distances[j]
        if si * sj >= 0:
            continue
        denominator = di - dj
        t = di / denominator
        slack = abs(denominator) - ei - ej
        if slack <= 0:
            raise _Unavailable("TRIANGLE_CLIP_AMBIGUOUS")
        t_error = (ei + abs(t) * (ei + ej) + _EPS * abs(denominator)) / slack
        x, y = triangle.points[i][axis], triangle.points[j][axis]
        value = x + t * (y - x)
        error = abs(y - x) * t_error + _EPS * (abs(x) + abs(y) + abs(value))
        if not math.isfinite(value) or not math.isfinite(error):
            raise _Unavailable("TRIANGLE_CLIP_NUMERIC_RANGE")
        values.append((value, error))
    if not values:
        return None
    low, high = min(values), max(values)
    return low, high


def _triangle_intersection(a, b, budget):
    budget.spend()
    if _separate(a.box, b.box):
        return 0
    ab = [_orient3(*a.points, p, budget) for p in b.points]
    ba = [_orient3(*b.points, p, budget) for p in a.points]
    for distances in (ab, ba):
        signs = [d[0] for d in distances]
        if min(signs) > 0 or max(signs) < 0:
            return 0
    if all(d[0] == 0 for d in ab) and all(d[0] == 0 for d in ba):
        return _coplanar(a, b, budget)
    line = _cross(a.normal, b.normal)
    axis = max(range(3), key=lambda k: abs(line[k]))
    if abs(line[axis]) <= _EPS:
        raise _Unavailable("TRIANGLE_PLANES_NUMERICALLY_PARALLEL")
    x, y = _clip(a, ba, axis), _clip(b, ab, axis)
    if x is None or y is None:
        return 0
    low, high = max(x[0][0], y[0][0]), min(x[1][0], y[1][0])
    error = sum(v[1] for interval in (x, y) for v in interval)
    if high < low - error:
        return 0
    if high - low > error:
        crossing = all(
            min(d[0] for d in values) < 0 < max(d[0] for d in values) for values in (ab, ba)
        )
        return 1 if crossing else 2
    if high == low and error == 0:
        return 2
    raise _Unavailable("TRIANGLE_CONTACT_NUMERICALLY_AMBIGUOUS")


def _shared_boundary(a, mesh_a, b, mesh_b):
    common = set(a.points).intersection(b.points)
    if len(common) != 2:
        return False
    for triangle, mesh in ((a, mesh_a), (b, mesh_b)):
        ids = tuple(triangle.indices[i] for i, p in enumerate(triangle.points) if p in common)
        if len(mesh.edges[tuple(sorted(ids))]) != 1:
            return False
    return True


def _matching_border_vertices(a, b):
    def segments(mesh):
        edges = {}
        for (i, j), uses in mesh.edges.items():
            if len(uses) == 1:
                p, q = mesh.welded[i], mesh.welded[j]
                points, ids = ((p, q), (i, j)) if p < q else ((q, p), (j, i))
                edges[points] = ids if points not in edges else None
        return edges

    first, second = segments(a), segments(b)
    return {
        pair
        for edge in first.keys() & second.keys()
        if first[edge] is not None and second[edge] is not None
        for pair in zip(first[edge], second[edge], strict=True)
    }


def _only_border_endpoint(a, b, matched, budget):
    """Prove the intersection is a single endpoint of a matching open border.

    For two noncoplanar triangles sharing P, each plane cuts the other
    triangle in either P alone or a segment from P. Opposite segment
    directions imply point contact. Arithmetic is exact on the exported
    coordinates and shares the existing exact-predicate budget.
    """
    shared = [(i, j) for i, p in enumerate(a.points) for j, q in enumerate(b.points) if p == q]
    if len(shared) != 1:
        return False
    i, j = shared[0]
    if (a.indices[i], b.indices[j]) not in matched:
        return False
    budget.border += 1
    budget.check_exact_limit()
    origin = tuple(map(Fraction, a.points[i]))

    def vectors(triangle, common):
        return [
            _sub(tuple(map(Fraction, p)), origin)
            for k, p in enumerate(triangle.points)
            if k != common
        ]

    def cut(v, normal):
        x, y = (sum(k * n for k, n in zip(p, normal, strict=True)) for p in v)
        if x == y == 0:
            return None
        if x * y > 0:
            return (0, 0, 0)
        return tuple((x * q - y * p) / (x - y) for p, q in zip(*v, strict=True))

    va, vb = vectors(a, i), vectors(b, j)
    ca, cb = cut(va, _cross(*vb)), cut(vb, _cross(*va))
    return (
        ca is not None and cb is not None and sum(x * y for x, y in zip(ca, cb, strict=True)) <= 0
    )


def _pairs(a, b, budget, *, shared_boundaries=False, focus_a=None, focus_b=None):
    if _separate(a.box, b.box):
        return None
    border = _matching_border_vertices(a, b) if shared_boundaries else set()
    for i, triangle in enumerate(a.triangles):
        pending = [b.tree]
        while pending:
            budget.spend()
            node = pending.pop()
            if _separate(triangle.box, node.box):
                continue
            if not node.items:
                pending.extend((node.left, node.right))
                continue
            for j in node.items:
                if focus_a is not None and i not in focus_a and j not in focus_b:
                    continue
                other = b.triangles[j]
                if (
                    border
                    and not _separate(triangle.box, other.box)
                    and _only_border_endpoint(triangle, other, border, budget)
                ):
                    continue
                kind = _triangle_intersection(triangle, other, budget)
                if kind == 1:
                    return {
                        "triangle_a": i,
                        "triangle_b": j,
                        "kind": "proper_or_coplanar_area_intersection",
                    }
                if kind == 2 and not (
                    shared_boundaries and _shared_boundary(triangle, a, b.triangles[j], b)
                ):
                    raise _Unavailable("SURFACE_BOUNDARY_CONTACT_UNRESOLVED")
    return None


def _ray_box(origin, direction, box):
    near, far = 0.0, math.inf
    for k in range(3):
        low, high = (box[0][k] - origin[k]) / direction[k], (box[1][k] - origin[k]) / direction[k]
        error = _EPS * (abs(box[0][k]) + abs(box[1][k]) + 2 * abs(origin[k])) / abs(direction[k])
        near, far = max(near, min(low, high) - error), min(far, max(low, high) + error)
        if near > far:
            return False
    return True


def _ray_triangle(origin, direction, triangle):
    a, b, c = triangle.points
    e1, e2, offset = _sub(b, a), _sub(c, a), _sub(origin, a)
    h = _cross(direction, e2)
    q = _cross(offset, e1)
    det = _dot(e1, h)
    u, v, t = _dot(offset, h), _dot(direction, q), _dot(e2, q)
    coordinate = max(abs(x) for p in (origin, a, b, c) for x in p)
    edge = max(abs(x) for p in (e1, e2, offset) for x in p)
    d = max(abs(x) for x in direction)
    error = _EPS * (edge + _EPS * coordinate) ** 2 * (d + edge + coordinate)
    if not all(math.isfinite(x) for x in (det, u, v, t, error)):
        raise _RayDegenerate()
    if abs(det) <= error:
        raise _RayDegenerate()
    if det < 0:
        det, u, v, t = -det, -u, -v, -t
    if u < -error or v < -error or u + v > det + error or t < -error:
        return False
    if min(u, v, det - u - v, t) <= error:
        raise _RayDegenerate()
    return True


def _outside(point, avatar, budget):
    if any(point[k] < avatar.box[0][k] or point[k] > avatar.box[1][k] for k in range(3)):
        return True
    for direction in _RAYS:
        hits = defaultdict(int)
        pending = [avatar.tree]
        try:
            while pending:
                budget.spend()
                node = pending.pop()
                if not _ray_box(point, direction, node.box):
                    continue
                if not node.items:
                    pending.extend((node.left, node.right))
                    continue
                for i in node.items:
                    budget.spend()
                    if _ray_box(point, direction, avatar.triangles[i].box) and _ray_triangle(
                        point, direction, avatar.triangles[i]
                    ):
                        hits[avatar.components[i]] += 1
        except _RayDegenerate:
            continue
        odd = sum(count % 2 for count in hits.values())
        if odd > 0 and odd % 2 == 0:
            raise _Unavailable("AVATAR_NESTED_SHELL_INTERIOR_AMBIGUOUS")
        return odd == 0
    raise _Unavailable("AVATAR_RAY_PARITY_NUMERICALLY_AMBIGUOUS")


def _focused_faces(partitions, focused_faces):
    if focused_faces is None:
        return None
    if (
        type(focused_faces) is not dict
        or not focused_faces
        or not set(focused_faces) <= set(partitions)
    ):
        raise _Unavailable("COLLISION_REGION_FACE_MAPPING_INVALID")
    selected = {}
    for name, faces in focused_faces.items():
        if (
            type(faces) not in (list, tuple, set, frozenset)
            or not faces
            or any(type(i) is not int or not 0 <= i < len(partitions[name]["faces"]) for i in faces)
            or len(set(faces)) != len(faces)
        ):
            raise _Unavailable("COLLISION_REGION_FACE_MAPPING_INVALID")
        selected[name] = set(faces)
    return selected


def measure_surface_clearance(
    garment_partitions, avatar_mesh, *, max_work=_MAX_WORK, focused_faces=None
):
    """Return clear=True/False/None, complete counts, scope and a failure witness."""
    result = {
        "clear": None,
        "reason_code": None,
        "scope": "thin_triangle_surfaces",
        "avatar_watertight": None,
        "garment_vertices_outside_avatar": None,
        "proper_surface_intersections_clear": None,
        "garment_self_collision_verified": None,
        "avatar_self_intersection_verified": None,
        "collision_history_verified": None,
        "solver_thickness_verified": None,
        "fit_verified": None,
        "physical_clearance_threshold": None,
        "numerical_guard": "binary64 roundoff only; exact-zero boundary predicates",
        "counts": {},
        "witness": None,
    }
    budget = _Budget(max_work)
    try:
        if type(max_work) is not int or not 1 <= max_work <= _MAX_WORK:
            raise _Unavailable("GEOMETRY_WORK_LIMIT_INVALID")
        if (
            type(garment_partitions) is not dict
            or not 1 <= len(garment_partitions) <= 128
            or any(type(name) is not str or not name.strip() for name in garment_partitions)
        ):
            raise _Unavailable("GARMENT_PARTITIONS_INVALID")
        supplied = [avatar_mesh, *garment_partitions.values()]
        if any(
            type(mesh) is not dict
            or type(mesh.get("vertices")) not in (list, tuple)
            or type(mesh.get("faces")) not in (list, tuple)
            for mesh in supplied
        ):
            raise _Unavailable("TRIANGLE_MESH_SHAPE_INVALID")
        # Reject oversized complete inputs before allocating any mesh/BVH. Limits
        # never cause downsampling or a partially inspected passing result.
        if (
            sum(len(mesh["vertices"]) for mesh in supplied) > _MAX_VERTICES
            or sum(len(mesh["faces"]) for mesh in supplied) > _MAX_TRIANGLES
        ):
            raise _Unavailable("GEOMETRY_TOTAL_SIZE_LIMIT")
        avatar = _Mesh(avatar_mesh, avatar=True)
        garments = {name: _Mesh(value) for name, value in garment_partitions.items()}
        focused = _focused_faces(garment_partitions, focused_faces)
        if focused is not None:
            result["scope"] = "selected_region_against_avatar_and_other_thin_surfaces"
        total_vertices = len(avatar.vertices) + sum(
            len(mesh.vertices) for mesh in garments.values()
        )
        total_triangles = len(avatar.triangles) + sum(
            len(mesh.triangles) for mesh in garments.values()
        )
        if total_vertices > _MAX_VERTICES or total_triangles > _MAX_TRIANGLES:
            raise _Unavailable("GEOMETRY_TOTAL_SIZE_LIMIT")
        result.update(
            avatar_watertight=True,
            counts={
                "avatar_vertices": len(avatar.vertices),
                "avatar_welded_vertices": len(avatar.welded),
                "avatar_triangles": len(avatar.triangles),
                "avatar_components": avatar.component_count,
                "garments": {
                    name: {"vertices": len(mesh.vertices), "triangles": len(mesh.triangles)}
                    for name, mesh in garments.items()
                },
                "vertices_checked_for_containment": 0,
            },
        )
        entries = list(garments.items())
        for name, mesh in entries:
            hit = _pairs(
                mesh,
                avatar,
                budget,
                focus_a=focused.get(name, set()) if focused is not None else None,
                focus_b=set(),
            )
            if hit:
                result.update(
                    clear=False,
                    reason_code="GARMENT_AVATAR_INTERSECTION",
                    proper_surface_intersections_clear=False,
                    witness={"garment": name, "other": "avatar", **hit},
                )
                return result
        for i, (name, mesh) in enumerate(entries):
            for other_name, other in entries[i + 1 :]:
                hit = _pairs(
                    mesh,
                    other,
                    budget,
                    shared_boundaries=True,
                    focus_a=focused.get(name, set()) if focused is not None else None,
                    focus_b=focused.get(other_name, set()) if focused is not None else None,
                )
                if hit:
                    result.update(
                        clear=False,
                        reason_code="INTER_GARMENT_INTERSECTION",
                        proper_surface_intersections_clear=False,
                        witness={"garment": name, "other": other_name, **hit},
                    )
                    return result
        result["proper_surface_intersections_clear"] = True
        for name, mesh in entries:
            used = (
                None
                if focused is None
                else {
                    vertex
                    for face in focused.get(name, ())
                    for vertex in garment_partitions[name]["faces"][face]
                }
            )
            for i, point in enumerate(mesh.vertices):
                if used is not None and i not in used:
                    continue
                result["counts"]["vertices_checked_for_containment"] += 1
                if not _outside(point, avatar, budget):
                    result.update(
                        clear=False,
                        reason_code="GARMENT_VERTEX_INSIDE_AVATAR",
                        garment_vertices_outside_avatar=False,
                        witness={"garment": name, "vertex": i, "point": list(point)},
                    )
                    return result
        result.update(clear=True, garment_vertices_outside_avatar=True)
    except (_Unavailable, ArithmeticError, ValueError, TypeError) as error:
        result.update(clear=None, reason_code=str(error) or "GEOMETRY_NUMERIC_AMBIGUITY")
    finally:
        result["work_items"] = budget.work
        result["exact_zero_predicates"] = budget.exact
        result["exact_border_predicates"] = budget.border
    return result


surface_clearance = measure_surface_clearance


def measure_partition_self_collision(partitions, *, max_work=_MAX_WORK, focused_faces=None):
    """Check cloth intersections within and between explicit panels/layers.

    Vertex identities remain disjoint even at coincident positions. Only
    explicitly supplied in-panel source-face masks are carried into the joint
    BVH; seam adjacency is never inferred from coincident coordinates.
    """
    unavailable = {
        "clear": None,
        "reason_code": "GARMENT_PARTITIONS_INVALID",
        "scope": "all_partition_nonadjacent_thin_triangles",
        "witness": None,
        "work_items": 0,
    }
    if (
        type(partitions) is not dict
        or not 1 <= len(partitions) <= 128
        or any(type(name) is not str or not name.strip() for name in partitions)
    ):
        return unavailable
    vertices, faces, masks, locators = [], [], [], []
    try:
        if any(
            type(mesh) is not dict
            or type(mesh.get("vertices")) not in (list, tuple)
            or type(mesh.get("faces")) not in (list, tuple)
            for mesh in partitions.values()
        ):
            raise _Unavailable("TRIANGLE_MESH_SHAPE_INVALID")
        if (
            sum(len(mesh["vertices"]) for mesh in partitions.values()) > _MAX_VERTICES
            or sum(len(mesh["faces"]) for mesh in partitions.values()) > _MAX_TRIANGLES
        ):
            raise _Unavailable("GEOMETRY_TOTAL_SIZE_LIMIT")
        focused = _focused_faces(partitions, focused_faces)
        selected = set() if focused is not None else None
        for name, mesh in partitions.items():
            vertex_offset, face_offset = len(vertices), len(faces)
            if focused is not None:
                selected.update(face_offset + i for i in focused.get(name, ()))
            if not mesh["vertices"] or not mesh["faces"]:
                raise _Unavailable("TRIANGLE_MESH_SIZE_LIMIT")
            for face in mesh["faces"]:
                if (
                    type(face) not in (list, tuple)
                    or len(face) != 3
                    or any(type(i) is not int or not 0 <= i < len(mesh["vertices"]) for i in face)
                ):
                    raise _Unavailable("FINITE_TRIANGLES_REQUIRED")
                faces.append([vertex_offset + i for i in face])
            vertices.extend(mesh["vertices"])
            locators.extend({"panel_id": name, "face_index": i} for i in range(len(mesh["faces"])))
            for pair in mesh.get("allowed_contacts", ()):
                if len(masks) >= _MAX_TRIANGLES:
                    raise _Unavailable("CONTACT_MASK_SIZE_LIMIT")
                if (
                    type(pair) not in (list, tuple)
                    or len(pair) != 2
                    or any(type(i) is not int or not 0 <= i < len(mesh["faces"]) for i in pair)
                ):
                    raise _Unavailable("CONTACT_MASK_INVALID")
                masks.append(tuple(face_offset + i for i in pair))
        result = measure_self_collision(
            {"vertices": vertices, "faces": faces},
            allowed_contacts=masks,
            max_work=max_work,
            focused_faces=selected,
        )
        result["scope"] = (
            unavailable["scope"]
            if selected is None
            else "selected_region_against_all_nonadjacent_thin_triangles"
        )
        if result["witness"] is not None:
            result["witness"] = {key: locators[index] for key, index in result["witness"].items()}
        return result
    except (_Unavailable, ArithmeticError, ValueError, TypeError) as error:
        return {**unavailable, "reason_code": str(error) or "SELF_COLLISION_UNAVAILABLE"}


def measure_self_collision(mesh, *, allowed_contacts=(), max_work=_MAX_WORK, focused_faces=None):
    """Nonadjacent triangle intersections, with explicit source-face contact masks."""
    result = {
        "clear": None,
        "reason_code": None,
        "witness": None,
        "scope": "nonadjacent_thin_triangles",
        "work_items": 0,
    }
    budget = _Budget(max_work)
    try:
        if type(max_work) is not int or not 1 <= max_work <= _MAX_WORK:
            raise _Unavailable("GEOMETRY_WORK_LIMIT_INVALID")
        masks = {tuple(sorted(pair)) for pair in allowed_contacts}
        source = _Mesh(mesh)
        focused = (
            _focused_faces({"mesh": mesh}, {"mesh": focused_faces})["mesh"]
            if focused_faces is not None
            else None
        )
        if any(
            len(pair) != 2
            or any(type(i) is not int or not 0 <= i < len(source.triangles) for i in pair)
            for pair in masks
        ):
            raise _Unavailable("CONTACT_MASK_INVALID")
        for i, triangle in enumerate(source.triangles):
            pending = [source.tree]
            while pending:
                budget.spend()
                node = pending.pop()
                if _separate(triangle.box, node.box):
                    continue
                if not node.items:
                    pending.extend((node.left, node.right))
                    continue
                for j in node.items:
                    if focused is not None and i not in focused and j not in focused:
                        continue
                    other = source.triangles[j]
                    if (
                        j <= i
                        or set(triangle.indices).intersection(other.indices)
                        or (i, j) in masks
                    ):
                        continue
                    try:
                        kind = _triangle_intersection(triangle, other, budget)
                    except _Unavailable as error:
                        if str(error) not in {
                            "TRIANGLE_CONTACT_NUMERICALLY_AMBIGUOUS",
                            "TRIANGLE_CLIP_AMBIGUOUS",
                            "TRIANGLE_PLANES_NUMERICALLY_PARALLEL",
                            "GEOMETRY_FLOATING_POINT_AMBIGUITY",
                        }:
                            raise
                        if result["witness"] is None:
                            result.update(
                                reason_code=str(error), witness={"triangle_a": i, "triangle_b": j}
                            )
                        continue
                    if kind == 1:
                        result.update(
                            clear=False,
                            reason_code="CLOTH_SELF_INTERSECTION",
                            witness={"triangle_a": i, "triangle_b": j},
                        )
                        return result
                    if kind == 2 and result["witness"] is None:
                        # Boundary contact is inconclusive. Another pair may still
                        # demonstrate a positive-area overlap or crossing.
                        result.update(
                            reason_code="SELF_CONTACT_UNRESOLVED",
                            witness={"triangle_a": i, "triangle_b": j},
                        )
        if result["witness"] is None:
            result["clear"] = True
    except (_Unavailable, ArithmeticError, ValueError, TypeError) as error:
        result.update(
            clear=None, reason_code=str(error) or "SELF_COLLISION_UNAVAILABLE", witness=None
        )
    finally:
        result["work_items"] = budget.work
    return result
