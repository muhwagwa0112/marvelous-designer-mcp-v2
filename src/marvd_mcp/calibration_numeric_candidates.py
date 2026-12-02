"""Numerical calibration candidates; no proof admission or registry writes.

Physical reference values must be independently observed on the host. These
calculations never turn input JSON or declared design units into qualification.
"""

from __future__ import annotations

import math


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def unit_scale_candidate(
    native_lengths,
    independent_lengths_mm,
    *,
    fit_indices=(0, 1),
    holdout_indices=(2, 3),
    tolerance_mm,
):
    """Fit a scalar and check separately observed lengths not used for fitting."""
    native, reference = tuple(native_lengths), tuple(independent_lengths_mm)
    fit, holdout = tuple(fit_indices), tuple(holdout_indices)
    _require(
        len(native) == len(reference) and 4 <= len(native) <= 256,
        "CALIBRATION_LENGTH_LAYOUT_INVALID",
    )
    _require(
        all(_finite(value) and 0 < value <= 1e9 for value in native + reference),
        "CALIBRATION_LENGTH_INVALID",
    )
    _require(
        _finite(tolerance_mm) and 0 < tolerance_mm <= 0.1, "CALIBRATION_MEASURED_TOLERANCE_REQUIRED"
    )
    _require(
        len(fit) >= 2
        and holdout
        and len(set(fit + holdout)) == len(fit + holdout)
        and all(type(i) is int and 0 <= i < len(native) for i in fit + holdout),
        "CALIBRATION_FIT_AND_HOLDOUT_REQUIRED",
    )
    denominator = math.fsum(native[i] * native[i] for i in fit)
    scale = math.fsum(native[i] * reference[i] for i in fit) / denominator
    errors = [abs(scale * value - reference[i]) for i, value in enumerate(native)]
    _require(
        math.isfinite(scale) and scale > 0 and max(errors) <= tolerance_mm,
        "CALIBRATION_UNIT_REFERENCE_MISMATCH",
    )
    return {
        "kind": "pattern_unit_numeric_candidate_v1",
        "mm_per_native_unit": scale,
        "meters_per_native_unit_candidate": scale / 1000,
        "fit_indices": list(fit),
        "holdout_indices": list(holdout),
        "residuals_mm": errors,
        "tolerance_mm": tolerance_mm,
        "physical_calibration_verified": False,
        "registry_write_performed": False,
    }


def _point3(value):
    _require(
        type(value) in (list, tuple)
        and len(value) == 3
        and all(_finite(x) and abs(x) <= 1e9 for x in value),
        "CALIBRATION_POINT_INVALID",
    )
    return tuple(float(x) for x in value)


def reference_landmark_correspondence(export_points, independent_points_mm, *, tolerance_mm):
    """Match the fixed asymmetric reference by its full distance signatures.

    This bounded calibration case expects the same small landmark set. Additional
    native tessellation needs a separately justified landmark extractor; it is
    not rounded/welded/decimated here. The returned scale is a numerical candidate,
    not proof that the reference's declared units were respected on the host.
    """
    exported = tuple(_point3(point) for point in export_points)
    reference = tuple(_point3(point) for point in independent_points_mm)
    _require(
        len(exported) == len(reference)
        and 5 <= len(exported) <= 64
        and len(set(exported)) == len(exported)
        and len(set(reference)) == len(reference),
        "CALIBRATION_REFERENCE_LANDMARK_LAYOUT_UNSUPPORTED",
    )
    _require(
        _finite(tolerance_mm) and 0 < tolerance_mm <= 0.1, "CALIBRATION_MEASURED_TOLERANCE_REQUIRED"
    )

    def distances(points):
        return [[math.dist(a, b) for b in points] for a in points]

    raw_distances, reference_distances = distances(exported), distances(reference)
    raw_total = math.fsum(value * value for row in raw_distances for value in row)
    reference_total = math.fsum(value * value for row in reference_distances for value in row)
    _require(raw_total > 0 and reference_total > 0, "CALIBRATION_REFERENCE_DEGENERATE")
    scale = math.sqrt(reference_total / raw_total)
    raw_descriptors = [sorted(value * scale for value in row) for row in raw_distances]
    reference_descriptors = [sorted(row) for row in reference_distances]
    raw_by_reference = []
    for descriptor in reference_descriptors:
        matches = [
            i
            for i, observed in enumerate(raw_descriptors)
            if all(abs(a - b) <= tolerance_mm for a, b in zip(descriptor, observed, strict=True))
        ]
        _require(len(matches) == 1, "CALIBRATION_REFERENCE_LANDMARK_AMBIGUOUS")
        raw_by_reference.append(matches[0])
    _require(
        len(set(raw_by_reference)) == len(reference), "CALIBRATION_REFERENCE_LANDMARK_DUPLICATED"
    )
    maximum = max(
        abs(
            raw_distances[raw_by_reference[i]][raw_by_reference[j]] * scale
            - reference_distances[i][j]
        )
        for i in range(len(reference))
        for j in range(len(reference))
    )
    _require(maximum <= tolerance_mm, "CALIBRATION_REFERENCE_DISTANCE_MISMATCH")
    return {
        "kind": "reference_landmark_numeric_candidate_v1",
        "raw_index_for_reference_index": raw_by_reference,
        "export_points_in_reference_order": [list(exported[i]) for i in raw_by_reference],
        "mm_per_export_unit_candidate": scale,
        "maximum_pair_distance_residual_mm": maximum,
        "physical_calibration_verified": False,
        "registry_write_performed": False,
    }


def _solve3(matrix, rhs):
    """Small pivoted elimination; reject a degenerate/ill-conditioned frame."""
    rows = [[float(x) for x in row] + [float(rhs[i])] for i, row in enumerate(matrix)]
    scale = max(abs(x) for row in matrix for x in row)
    _require(scale > 0, "CALIBRATION_REFERENCE_FRAME_DEGENERATE")
    for column in range(3):
        pivot = max(range(column, 3), key=lambda i: abs(rows[i][column]))
        _require(
            abs(rows[pivot][column]) > scale * 1e-12, "CALIBRATION_REFERENCE_FRAME_ILL_CONDITIONED"
        )
        rows[column], rows[pivot] = rows[pivot], rows[column]
        divisor = rows[column][column]
        rows[column] = [value / divisor for value in rows[column]]
        for i in range(3):
            if i != column:
                factor = rows[i][column]
                rows[i] = [a - factor * b for a, b in zip(rows[i], rows[column], strict=True)]
    answer = [rows[i][3] for i in range(3)]
    _require(all(math.isfinite(x) for x in answer), "CALIBRATION_NONFINITE_TRANSFORM")
    return answer


def fit_orthogonal_landmark(anchors, distances):
    """Trilaterate from four orthogonal-frame anchors using actual distance residuals."""
    point = [
        (anchor[axis] ** 2 + distances[0] ** 2 - distances[axis + 1] ** 2) / (2 * anchor[axis])
        for axis, anchor in enumerate(anchors[1:])
    ]
    # Squared-distance differences amplify display rounding. Refine against the
    # four original unsquared readings; all remain subject to the caller's tolerance.
    for _ in range(8):
        lengths = [math.dist(point, anchor) for anchor in anchors]
        if min(lengths) == 0:
            break
        residuals = [target - length for target, length in zip(distances, lengths, strict=True)]
        if max(map(abs, residuals)) < 1e-9:
            break
        directions = [
            [(point[axis] - anchor[axis]) / length for axis in range(3)]
            for anchor, length in zip(anchors, lengths, strict=True)
        ]
        columns = list(zip(*directions, strict=True))
        normal = [[sum(x * y for x, y in zip(a, b, strict=True)) for b in columns] for a in columns]
        rhs = [sum(x * y for x, y in zip(column, residuals, strict=True)) for column in columns]
        correction = _solve3(normal, rhs)
        updated = [x + delta for x, delta in zip(point, correction, strict=True)]
        loss = sum(
            (math.dist(updated, a) - d) ** 2 for a, d in zip(anchors, distances, strict=True)
        )
        if loss >= sum(error**2 for error in residuals):
            break
        point = updated
    return point


def coordinate_mapping_candidate(
    export_points,
    independent_points_mm,
    *,
    fit_indices=(0, 1, 2, 3),
    holdout_indices,
    tolerance_mm,
    orthogonality_tolerance,
):
    """Infer raw-OBJ -> reference-mm mapping; no native origin/axis assertion.

    Caller supplies actual independently established point correspondences.
    The defaults fit the origin and three non-coplanar points. Holdouts are
    mandatory and may not overlap those four points.
    """
    exported = tuple(_point3(point) for point in export_points)
    reference = tuple(_point3(point) for point in independent_points_mm)
    fit, holdout = tuple(fit_indices), tuple(holdout_indices)
    _require(
        len(exported) == len(reference)
        and 5 <= len(exported) <= 64
        and len(fit) == 4
        and holdout
        and len(set(fit + holdout)) == len(fit + holdout)
        and all(type(i) is int and 0 <= i < len(exported) for i in fit + holdout),
        "CALIBRATION_NONCOPLANAR_FRAME_AND_HOLDOUT_REQUIRED",
    )
    _require(
        _finite(tolerance_mm)
        and 0 < tolerance_mm <= 0.1
        and _finite(orthogonality_tolerance)
        and 0 < orthogonality_tolerance <= 1e-3,
        "CALIBRATION_MEASURED_TOLERANCE_REQUIRED",
    )
    origin, others = fit[0], fit[1:]
    differences = [
        [exported[i][axis] - exported[origin][axis] for axis in range(3)] for i in others
    ]
    linear = [
        _solve3(differences, [reference[i][axis] - reference[origin][axis] for i in others])
        for axis in range(3)
    ]
    translation = [
        reference[origin][axis] - math.fsum(linear[axis][j] * exported[origin][j] for j in range(3))
        for axis in range(3)
    ]
    transformed = [
        [
            math.fsum(linear[axis][j] * point[j] for j in range(3)) + translation[axis]
            for axis in range(3)
        ]
        for point in exported
    ]
    errors = [math.dist(p, q) for p, q in zip(transformed, reference, strict=True)]
    _require(max(errors) <= tolerance_mm, "CALIBRATION_3D_REFERENCE_MISMATCH")
    column_scales = [math.sqrt(math.fsum(linear[i][j] ** 2 for i in range(3))) for j in range(3)]
    scale = math.fsum(column_scales) / 3
    _require(
        scale > 0
        and all(abs(value / scale - 1) <= orthogonality_tolerance for value in column_scales),
        "CALIBRATION_NONUNIFORM_SCALE_UNSUPPORTED",
    )
    basis = [[value / scale for value in row] for row in linear]
    gram_errors = [
        abs(math.fsum(basis[k][i] * basis[k][j] for k in range(3)) - (1 if i == j else 0))
        for i in range(3)
        for j in range(3)
    ]
    _require(max(gram_errors) <= orthogonality_tolerance, "CALIBRATION_SHEAR_UNSUPPORTED")
    a, b, c = basis
    determinant = (
        a[0] * (b[1] * c[2] - b[2] * c[1])
        - a[1] * (b[0] * c[2] - b[2] * c[0])
        + a[2] * (b[0] * c[1] - b[1] * c[0])
    )
    return {
        "kind": "export_coordinate_numeric_candidate_v1",
        "mm_per_export_unit": scale,
        "axis_transform_candidate": basis,
        "translation_mm_candidate": translation,
        "basis_determinant": determinant,
        "fit_indices": list(fit),
        "holdout_indices": list(holdout),
        "residuals_mm": errors,
        "tolerance_mm": tolerance_mm,
        "maximum_orthogonality_error": max(gram_errors),
        "physical_calibration_verified": False,
        "registry_write_performed": False,
    }


def uv_linear_rule_candidate(
    matrix, observed_anchor_pairs, *, fit_indices=(0, 1, 2), holdout_indices, tolerance_mm
):
    """Derive a reusable rule only from independently observed labelled pairs.

    Pairs are (actual UV coordinate, independently corresponding native mm
    coordinate), not vertices paired by the geometry fitter itself.
    This numerical result still has no authentication or registration authority.
    """
    pairs = tuple(observed_anchor_pairs)
    fit, holdout = tuple(fit_indices), tuple(holdout_indices)
    _require(
        4 <= len(pairs) <= 64
        and len(fit) == 3
        and holdout
        and len(set(fit + holdout)) == len(fit + holdout)
        and all(type(i) is int and 0 <= i < len(pairs) for i in fit + holdout),
        "UV_INDEPENDENT_ANCHORS_AND_HOLDOUT_REQUIRED",
    )
    _require(
        _finite(tolerance_mm) and 0 < tolerance_mm <= 0.1, "CALIBRATION_MEASURED_TOLERANCE_REQUIRED"
    )
    _require(
        type(matrix) in (list, tuple)
        and len(matrix) == 2
        and all(
            type(row) in (list, tuple) and len(row) == 3 and all(_finite(value) for value in row)
            for row in matrix
        ),
        "UV_CALIBRATION_AFFINE_INVALID",
    )
    for uv, mm in pairs:
        _require(
            type(uv) in (list, tuple)
            and type(mm) in (list, tuple)
            and len(uv) == len(mm) == 2
            and all(_finite(x) for x in tuple(uv) + tuple(mm)),
            "UV_CALIBRATION_ANCHOR_INVALID",
        )
    base = fit[0]
    uv_deltas = [[pairs[i][0][j] - pairs[base][0][j] for j in range(2)] for i in fit[1:]]
    mm_deltas = [[pairs[i][1][j] - pairs[base][1][j] for j in range(2)] for i in fit[1:]]
    determinant = uv_deltas[0][0] * uv_deltas[1][1] - uv_deltas[0][1] * uv_deltas[1][0]
    scale = math.hypot(*uv_deltas[0]) * math.hypot(*uv_deltas[1])
    _require(scale > 0 and abs(determinant) > scale * 1e-12, "UV_CALIBRATION_ANCHORS_COLLINEAR")
    errors = [
        math.dist([row[0] * uv[0] + row[1] * uv[1] + row[2] for row in matrix], mm)
        for uv, mm in pairs
    ]
    _require(max(errors) <= tolerance_mm, "UV_INDEPENDENT_ANCHOR_MISMATCH")
    return {
        "kind": "uv_linear_rule_numeric_candidate_v1",
        "uv_displacements": uv_deltas,
        "native_displacements_mm": mm_deltas,
        "tolerance_mm": tolerance_mm,
        "anchor_residuals_mm": errors,
        "fit_indices": list(fit),
        "holdout_indices": list(holdout),
        "physical_calibration_verified": False,
        "registry_write_performed": False,
    }
