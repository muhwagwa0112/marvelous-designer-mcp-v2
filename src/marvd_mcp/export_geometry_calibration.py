"""Measured relative export-frame calibration; never a physical-unit authority.

The pure comparison below checks signed option hypotheses against ALL geometry.
Only the session-owned producer may attach authenticated acquisition provenance.
"""

import math
from itertools import product

from .presets.export_profiles import ExportError
from .shared.codec import digest

FRAME_FIELDS = frozenset({'scale', 'axisX', 'axisY', 'axisZ', 'bInvertX', 'bInvertY', 'bInvertZ'})
MAX_VERTICES = 250_000


def _require(value, reason):
    if not value:
        raise ExportError(reason)


def _frame(options):
    axes = [options['axis' + axis] for axis in 'XYZ']
    signs = [options['bInvert' + axis] for axis in 'XYZ']
    scale = options['scale']
    _require(
        type(scale) in (int, float)
        and math.isfinite(scale)
        and scale > 0
        and all(type(a) is int for a in axes)
        and len(set(axes)) == 3
        and all(type(v) is bool for v in signs),
        'EXPORT_CALIBRATION_FRAME_INVALID',
    )
    return axes, signs, scale


def _vertices(mesh):
    vertices = mesh['vertices']
    _require(
        0 < len(vertices) <= MAX_VERTICES
        and all(
            len(v) == 3 and all(type(x) in (int, float) and math.isfinite(x) for x in v)
            for v in vertices
        ),
        'EXPORT_CALIBRATION_VERTICES_INVALID',
    )
    return vertices


def _faces(mesh, indices):
    # Compare polygon cycles independent of face enumeration and winding.
    # A reflected export may reverse winding. We do NOT certify normals/orientation.
    cycles = []
    _require(0 < len(mesh['faces']) <= 500_000, 'EXPORT_CALIBRATION_FACE_LIMIT')
    corners = 0
    for face in mesh['faces']:
        corners += len(face)
        _require(
            3 <= len(face) <= 1024
            and corners <= 2_000_000
            and all(type(i) is int and 0 <= i < len(indices) for i in face)
            and len(set(face)) == len(face),
            'EXPORT_CALIBRATION_FACE_INVALID',
        )
        mapped = [indices[i] for i in face]
        # Unique indices make the smallest vertex the unique cycle start.
        at = mapped.index(min(mapped))
        forward = mapped[at:] + mapped[:at]
        reverse = [forward[0], *reversed(forward[1:])]
        cycles.append(tuple(min(forward, reverse)))
    return sorted(cycles)


def compare_export_frames(reference, target, reference_options, target_options):
    """Return a measured same-state correspondence, not temporal material IDs.

    Explicit numeric axis enums are only a hypothesis verified by actual points.
    Symmetry, coincident vertices or inadequate 3D excitation refuse calibration.
    Fixed tolerance accommodates float export noise; caller cannot enlarge it.
    """
    _require(
        {k: v for k, v in reference_options.items() if k not in FRAME_FIELDS}
        == {k: v for k, v in target_options.items() if k not in FRAME_FIELDS},
        'EXPORT_CALIBRATION_NONFRAME_OPTIONS_CHANGED',
    )
    ra, ri, rs = _frame(reference_options)
    ta, ti, ts = _frame(target_options)
    _require(set(ra) == set(ta), 'EXPORT_CALIBRATION_AXIS_ENUM_SET_CHANGED')
    permutation = [ra.index(axis) for axis in ta]
    factors = [(ts / rs) * (-1 if ti[i] != ri[j] else 1) for i, j in enumerate(permutation)]
    _require(math.isfinite(ts / rs) and ts / rs > 0, 'EXPORT_CALIBRATION_SCALE_INVALID')
    _require(
        permutation != [0, 1, 2] or factors != [1, 1, 1], 'EXPORT_CALIBRATION_NO_FRAME_EXCITATION'
    )
    before, after = _vertices(reference), _vertices(target)
    _require(len(before) == len(after), 'EXPORT_CALIBRATION_VERTEX_COUNT_CHANGED')
    transformed = [[v[j] * factors[i] for i, j in enumerate(permutation)] for v in before]
    _require(
        all(math.isfinite(x) for v in transformed for x in v),
        'EXPORT_CALIBRATION_NONFINITE_TRANSFORM',
    )
    magnitude = max(abs(x) for v in transformed + after for x in v)
    tolerance = 1e-6 + magnitude * 1e-7
    extents = [max(v[i] for v in transformed) - min(v[i] for v in transformed) for i in range(3)]
    _require(
        all(math.isfinite(v) and v > 100 * tolerance for v in extents),
        'EXPORT_CALIBRATION_3D_EXCITATION_REQUIRED',
    )
    # Deliberately require an asymmetric calibration fixture. These bounds only
    # disambiguate signed axis permutations; they are never collision evidence.
    _require(
        all(
            abs(extents[i] - extents[j]) > 100 * tolerance
            for i in range(3)
            for j in range(i + 1, 3)
        )
        and all(
            abs(max(v[i] for v in transformed) + min(v[i] for v in transformed)) > 100 * tolerance
            for i in range(3)
        ),
        'EXPORT_CALIBRATION_AXIS_SYMMETRY_AMBIGUOUS',
    )
    origin = transformed[0]
    vectors = [
        [(x - y) / max(extents) for x, y in zip(v, origin, strict=False)] for v in transformed
    ]

    def dot(a, b):
        return math.fsum(x * y for x, y in zip(a, b, strict=False))

    def cross(a, b):
        return [
            a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0],
        ]

    first = max(vectors, key=lambda v: dot(v, v))
    normal = max((cross(first, v) for v in vectors), key=lambda v: dot(v, v))
    _require(
        max(abs(dot(normal, v)) for v in vectors) > 1e-8,
        'EXPORT_CALIBRATION_NONCOPLANAR_REFERENCE_REQUIRED',
    )

    def cell(v):
        return tuple(math.floor(x / tolerance) for x in v)

    grid = {}
    for index, v in enumerate(after):
        bucket = grid.setdefault(cell(v), [])
        bucket.append(index)
        # Bound work even for pathological repeated/clustered geometry.
        _require(len(bucket) <= 32, 'EXPORT_CALIBRATION_CORRESPONDENCE_AMBIGUOUS')
    mapping, used, error = [], set(), 0.0
    for v in transformed:
        center = cell(v)
        candidates = [
            index
            for delta in product((-1, 0, 1), repeat=3)
            for index in grid.get(tuple(a + b for a, b in zip(center, delta, strict=False)), [])
            if max(abs(a - b) for a, b in zip(v, after[index], strict=False)) <= tolerance
        ]
        _require(
            len(candidates) == 1 and candidates[0] not in used,
            'EXPORT_CALIBRATION_CORRESPONDENCE_AMBIGUOUS_OR_MISSING',
        )
        index = candidates[0]
        used.add(index)
        mapping.append(index)
        error = max(error, max(abs(a - b) for a, b in zip(v, after[index], strict=False)))
    _require(
        _faces(reference, mapping) == _faces(target, list(range(len(after)))),
        'EXPORT_CALIBRATION_TOPOLOGY_MISMATCH',
    )
    return {
        'state': 'relative_frame_measured',
        'permutation': permutation,
        'factors': factors,
        'reference_to_target_indices': mapping,
        'max_coordinate_error': error,
        'tolerance': tolerance,
        'vertex_count': len(before),
        'topology_scope': 'unoriented_polygon_cycles',
        'relative_frame_sha256': digest({'permutation': permutation, 'factors': factors}),
        'correspondence_scope': 'unique_same_state_geometric_bijection_not_temporal_physical_ids',
        'absolute_units_verified': False,
        'world_axes_verified': False,
        'temporal_correspondence_verified': False,
        'collision_verified': False,
        'continuity_verified': False,
    }
