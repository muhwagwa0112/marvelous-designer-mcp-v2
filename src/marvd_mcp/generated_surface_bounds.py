"""Bounded BVH replacement for quadratic surface/2D occupancy bounds.

The bound is the same conservative min-over-target-triangles of the maximum
source-corner distance. AABB pruning removes no possible better triangle.
Actual triangle-distance evaluations consume max_work; mesh size alone does not.
"""

from __future__ import annotations

import heapq
import math


def _segment(p, a, b):
    d = [b[i] - a[i] for i in range(3)]
    den = sum(v * v for v in d)
    t = max(0.0, min(1.0, sum((p[i] - a[i]) * d[i] for i in range(3)) / den)) if den else 0.0
    return math.dist(p, [a[i] + t * d[i] for i in range(3)])


def _distance(p, triangle):
    from marvd_mcp.output_quality import _point_triangle

    a, b, c = triangle
    ab = [b[i] - a[i] for i in range(3)]
    ac = [c[i] - a[i] for i in range(3)]
    cross = [
        ab[1] * ac[2] - ab[2] * ac[1],
        ab[2] * ac[0] - ab[0] * ac[2],
        ab[0] * ac[1] - ab[1] * ac[0],
    ]
    if math.hypot(*cross) <= 1e-14:
        return min(_segment(p, a, b), _segment(p, b, c), _segment(p, c, a))
    return _point_triangle(p, a, b, c)


class _Node:
    def __init__(self, triangles, indices):
        self.low = tuple(
            min(triangles[i][j][axis] for i in indices for j in range(3)) for axis in range(3)
        )
        self.high = tuple(
            max(triangles[i][j][axis] for i in indices for j in range(3)) for axis in range(3)
        )
        self.children = ()
        self.indices = indices
        if len(indices) > 8:
            axis = max(range(3), key=lambda a: self.high[a] - self.low[a])
            ordered = sorted(indices, key=lambda i: sum(p[axis] for p in triangles[i]))
            middle = len(ordered) // 2
            self.children = (_Node(triangles, ordered[:middle]), _Node(triangles, ordered[middle:]))
            self.indices = ()

    def lower(self, points):
        return max(
            math.sqrt(
                sum(
                    max(lo - p[axis], 0, p[axis] - hi) ** 2
                    for axis, (lo, hi) in enumerate(zip(self.low, self.high, strict=True))
                )
            )
            for p in points
        )


def _closest(points, triangles, root, work, maximum):
    queue = [(root.lower(points), 0, root)]
    best = math.inf
    ordinal = 1
    while queue:
        lower, _, node = heapq.heappop(queue)
        if lower >= best:
            continue
        if node.children:
            for child in node.children:
                bound = child.lower(points)
                if bound < best:
                    heapq.heappush(queue, (bound, ordinal, child))
                    ordinal += 1
        else:
            for index in node.indices:
                work[0] += len(points)
                if work[0] > maximum:
                    raise ValueError("OUTPUT_SURFACE_WORK_LIMIT")
                best = min(best, max(_distance(p, triangles[index]) for p in points))
    return best


def surface_deviation_bounds(mesh, reference, *, max_work=1_000_000):
    from marvd_mcp.output_quality import _triangles

    def triangles(value):
        return [[value["vertices"][i] for i in tri] for _, tri in _triangles(value)]

    first, second = triangles(mesh), triangles(reference)
    if not first or not second:
        raise ValueError("OUTPUT_SURFACE_EMPTY")
    work = [0]

    def directed(source, target):
        tree = _Node(target, list(range(len(target))))
        lower = upper = 0.0
        for triangle in source:
            upper = max(upper, _closest(triangle, target, tree, work, max_work))
            lower = max(
                lower, max(_closest([point], target, tree, work, max_work) for point in triangle)
            )
        return lower, upper

    a, b = directed(first, second), directed(second, first)
    return {"lower": max(a[0], b[0]), "upper": max(a[1], b[1])}


def silhouette_bounds(mesh, reference, views, *, max_work):
    """Orthographic occupied-surface Hausdorff bound for every approved view.

    It does not claim visibility of hidden contour curves or a perspective view.
    Those meanings require a separately selected metric/profile, not this label.
    """
    if not views:
        raise ValueError("OUTPUT_SILHOUETTE_VIEWS_REQUIRED")
    bounds = []
    for view in views:
        u, v = view["u"], view["v"]
        if (
            len(u) != 3
            or len(v) != 3
            or abs(math.hypot(*u) - 1) > 1e-9
            or abs(math.hypot(*v) - 1) > 1e-9
            or abs(sum(a * b for a, b in zip(u, v, strict=True))) > 1e-9
        ):
            raise ValueError("OUTPUT_SILHOUETTE_VIEW_BASIS_INVALID")

        def projected(value, u=u, v=v):
            return {
                "vertices": [
                    [sum(p[i] * u[i] for i in range(3)), sum(p[i] * v[i] for i in range(3)), 0.0]
                    for p in value["vertices"]
                ],
                "faces": value["faces"],
            }

        bounds.append(
            surface_deviation_bounds(
                projected(mesh), projected(reference), max_work=max_work // len(views)
            )
        )
    return {
        "lower": max(v["lower"] for v in bounds),
        "upper": max(v["upper"] for v in bounds),
        "views": [v["id"] for v in views],
    }
