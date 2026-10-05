"""Narrow geometric association proof for MD's misdeclared point normals.

Array length alone never establishes association. Every source normal must
agree with the area-weighted normal of the incident, wound triangles at that
point. Unsupported/degenerate geometry fails instead of guessing a mapping.
"""

from __future__ import annotations

import math

from ..presets.export_profiles import ExportError

ASSOCIATION_TOLERANCE = 1e-4  # Maximum component error between unit directions.


def require(condition, reason, detail=''):
    if not condition:
        raise ExportError('USD_NORMALS_' + reason, detail)


def prove_point_normals(points, counts, indices, normals):
    """Return a geometric bound; do not infer identity from matching counts."""
    require(
        0 < len(points) <= 250_000 and 0 < len(counts) <= 500_000 and len(indices) <= 2_000_000,
        'GEOMETRY_LIMIT',
    )
    require(
        len(normals) == len(points) and len(normals) != len(indices), 'POINT_CARDINALITY_REQUIRED'
    )
    require(
        all(count == 3 for count in counts)
        and len(indices) == 3 * len(counts)
        and all(type(index) is int and 0 <= index < len(points) for index in indices),
        'TRIANGLE_TOPOLOGY_REQUIRED',
    )
    require(
        all(
            len(value) == 3 and all(math.isfinite(x) for x in value)
            for values in (points, normals)
            for value in values
        ),
        'NONFINITE_VALUE',
    )
    sums = [[0.0, 0.0, 0.0] for _ in points]
    for offset in range(0, len(indices), 3):
        a, b, c = indices[offset : offset + 3]
        require(len({a, b, c}) == 3, 'DEGENERATE_TRIANGLE')
        # Python doubles avoid float32 cancellation while deriving the proof.
        u = [float(points[b][k]) - float(points[a][k]) for k in range(3)]
        v = [float(points[c][k]) - float(points[a][k]) for k in range(3)]
        cross = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        require(math.hypot(*cross) > 0, 'DEGENERATE_TRIANGLE')
        for index in (a, b, c):
            for axis in range(3):
                sums[index][axis] += cross[axis]
    maximum = 0.0
    for geometric, native in zip(sums, normals, strict=True):
        geometric_length, native_length = math.hypot(*geometric), math.hypot(*native)
        require(geometric_length > 0 and native_length > 0, 'UNASSOCIATED_POINT')
        error = max(
            abs(a / geometric_length - b / native_length)
            for a, b in zip(geometric, native, strict=True)
        )
        require(
            error <= ASSOCIATION_TOLERANCE,
            'ASSOCIATION_UNPROVEN',
            f'unit direction component error {error:.9g}',
        )
        maximum = max(maximum, error)
    return maximum
