"""Numerical projection for measured placement descriptors.

No default MD frame, native angle convention, Curved radius or rotation API is
provided. Results are mathematical plans; host authority and actual readbacks
remain with the installed factory, NativeGarmentStages and measurement source.
"""

import math


def require(value, reason):
    if not value:
        raise ValueError(reason)


def number(value):
    require(
        type(value) in (int, float) and math.isfinite(value), "PLACEMENT_FINITE_NUMBER_REQUIRED"
    )
    return float(value)


def vector(value, n=3):
    require(isinstance(value, (list, tuple)) and len(value) == n, "PLACEMENT_VECTOR_DIMENSION")
    return tuple(number(x) for x in value)


def matrix(value):
    require(isinstance(value, (list, tuple)) and len(value) == 3, "PLACEMENT_MATRIX3_REQUIRED")
    return tuple(vector(row) for row in value)


def transpose(a):
    return tuple(zip(*a, strict=False))


def product(a, b):
    return tuple(
        tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3)
    )


def mv(a, b):
    return tuple(sum(x * y for x, y in zip(row, b, strict=True)) for row in a)


def determinant(a):
    return (
        a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1])
        - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
        + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0])
    )


def identity():
    return ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def matrix_error(a, b):
    return max(abs(a[i][j] - b[i][j]) for i in range(3) for j in range(3))


def orthogonal(value, *, proper=False):
    a = matrix(value)
    require(
        matrix_error(product(transpose(a), a), identity()) <= 1e-9
        and abs(abs(determinant(a)) - 1) <= 1e-9,
        "PLACEMENT_NONORTHOGONAL_MEASURED_BASIS",
    )
    require(not proper or determinant(a) > 0, "PLACEMENT_REFLECTION_IS_NOT_ROTATION")
    return a


def axis_rotation(axis, angle_radians):
    axis = vector(axis)
    require(abs(sum(x * x for x in axis) - 1) <= 1e-9, "PLACEMENT_UNIT_ROTATION_AXIS_REQUIRED")
    x, y, z = axis
    c, s, t = math.cos(angle_radians), math.sin(angle_radians), 1 - math.cos(angle_radians)
    return (
        (t * x * x + c, t * x * y - s * z, t * x * z + s * y),
        (t * x * y + s * z, t * y * y + c, t * y * z - s * x),
        (t * x * z - s * y, t * y * z + s * x, t * z * z + c),
    )


def requested_rotation(angles_degrees, *, order, axes_are_intrinsic):
    """Explicit design convention; an unlabelled XYZ tuple is not interpreted."""
    angles = vector(angles_degrees)
    require(
        type(order) is str
        and len(order) == 3
        and set(order) == {"X", "Y", "Z"}
        and type(axes_are_intrinsic) is bool,
        "PLACEMENT_EXPLICIT_ROTATION_CONVENTION_REQUIRED",
    )
    axes = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}
    values = dict(zip("XYZ", angles, strict=True))
    result = identity()
    for name in order:
        step = axis_rotation(axes[name], math.radians(values[name]))
        result = product(result, step) if axes_are_intrinsic else product(step, result)
    return orthogonal(result, proper=True)


def project_to_measured_scalar_orientation(rotation, descriptor):
    """Recognize a true one-axis rotation even if input used a 3-angle notation.

    This may use the existing scalar setter. General SO(3) rotations are refused
    rather than losing their X/Y components. Zero/sign/axis/period/type are measured.
    """
    r = orthogonal(rotation, proper=True)
    axis = vector(descriptor["axis_in_semantic_frame"])
    require(abs(sum(x * x for x in axis) - 1) <= 1e-9, "PLACEMENT_SCALAR_AXIS_UNMEASURED")
    cosine = max(-1.0, min(1.0, (sum(r[i][i] for i in range(3)) - 1) / 2))
    skew = (r[2][1] - r[1][2], r[0][2] - r[2][0], r[1][0] - r[0][1])
    sine = sum(x * y for x, y in zip(axis, skew, strict=True)) / 2
    angle = math.atan2(sine, cosine)
    tolerance = number(descriptor["matrix_tolerance"])
    require(0 < tolerance <= 1e-3, "PLACEMENT_ROTATION_MEASUREMENT_TOLERANCE_INVALID")
    if matrix_error(r, axis_rotation(axis, angle)) > tolerance:
        return {
            "state": "not_representable",
            "reason": "SCALAR_SETTER_CANNOT_REPRESENT_REQUIRED_SO3",
        }
    zero, sign, period = (
        number(descriptor["zero_degrees"]),
        descriptor["sign"],
        descriptor["period_degrees"],
    )
    require(
        type(sign) is int and sign in {-1, 1} and period in {180, 360},
        "PLACEMENT_SCALAR_NATIVE_CONVENTION_INVALID",
    )
    native = (zero + sign * math.degrees(angle)) % period
    require(
        descriptor["field_type"] in {"int32", "float64"}, "PLACEMENT_NATIVE_FIELD_TYPE_UNMEASURED"
    )
    if descriptor["field_type"] == "int32":
        if abs(native - round(native)) > 1e-9:
            return {
                "state": "not_representable",
                "reason": "NATIVE_INTEGER_ANGLE_CANNOT_ENCODE_REQUEST",
            }
        native = round(native)
    realized = axis_rotation(axis, math.radians(sign * (native - zero)))
    if matrix_error(r, realized) > tolerance:
        return {
            "state": "not_representable",
            "reason": "NATIVE_ANGLE_PERIOD_LOSES_REQUESTED_ROTATION",
        }
    return {
        "state": "mathematically_representable",
        "native_orientation": native,
        "matrix_residual": matrix_error(r, realized),
        "native_authority_issued": False,
    }


def quaternion_xyzw(rotation):
    r = orthogonal(rotation, proper=True)
    values = [
        max(0.0, 1 + r[0][0] - r[1][1] - r[2][2]),
        max(0.0, 1 - r[0][0] + r[1][1] - r[2][2]),
        max(0.0, 1 - r[0][0] - r[1][1] + r[2][2]),
        max(0.0, 1 + r[0][0] + r[1][1] + r[2][2]),
    ]
    k = max(range(4), key=values.__getitem__)
    q = [0.0] * 4
    q[k] = math.sqrt(values[k]) / 2
    d = 4 * q[k]
    if k == 3:
        q[0], q[1], q[2] = (r[2][1] - r[1][2]) / d, (r[0][2] - r[2][0]) / d, (r[1][0] - r[0][1]) / d
    elif k == 0:
        q[1], q[2], q[3] = (r[0][1] + r[1][0]) / d, (r[0][2] + r[2][0]) / d, (r[2][1] - r[1][2]) / d
    elif k == 1:
        q[0], q[2], q[3] = (r[0][1] + r[1][0]) / d, (r[1][2] + r[2][1]) / d, (r[0][2] - r[2][0]) / d
    else:
        q[0], q[1], q[3] = (r[0][2] + r[2][0]) / d, (r[1][2] + r[2][1]) / d, (r[1][0] - r[0][1]) / d
    norm = math.sqrt(sum(x * x for x in q))
    q = [x / norm for x in q]
    if q[3] < 0:
        q = [-x for x in q]
    return q


def native_rotation_payload(rotation, descriptor):
    """For an independently installed actual matrix/quaternion property grammar.

    This returns numbers, not a guessed SDK function or an executable operation.
    The measured finite feature program binds the numbers to real native fields.
    """
    require(
        descriptor.get("independent_validation_refs") and descriptor.get("property_source_sha256"),
        "PLACEMENT_FULL_ROTATION_PROPERTY_SOURCE_REQUIRED",
    )
    basis = orthogonal(descriptor["native_from_semantic_basis"])
    zero = orthogonal(descriptor["native_zero_rotation"], proper=True)
    transformed = product(product(basis, orthogonal(rotation, proper=True)), transpose(basis))
    require(
        descriptor["zero_side"] in {"left", "right"},
        "PLACEMENT_NATIVE_ROTATION_COMPOSITION_UNMEASURED",
    )
    native = (
        product(zero, transformed)
        if descriptor["zero_side"] == "left"
        else product(transformed, zero)
    )
    representation = descriptor["representation"]
    require(
        representation in {"matrix3x3", "quaternion_xyzw"},
        "PLACEMENT_NATIVE_ROTATION_CODEC_UNAVAILABLE",
    )
    return {
        "representation": representation,
        "value": [list(row) for row in native]
        if representation == "matrix3x3"
        else quaternion_xyzw(native),
        "native_authority_issued": False,
    }


def _barycentric(p, a, b, c):
    ax, ay = b[0] - a[0], b[1] - a[1]
    bx, by = c[0] - a[0], c[1] - a[1]
    determinant = ax * by - ay * bx
    require(
        abs(determinant) > 1e-12 * max(ax * ax + ay * ay, bx * bx + by * by),
        "CURVED_MATERIAL_REFERENCE_TRIANGLE_DEGENERATE",
    )
    u, v = (
        ((p[0] - a[0]) * by - (p[1] - a[1]) * bx) / determinant,
        (ax * (p[1] - a[1]) - ay * (p[0] - a[0])) / determinant,
    )
    return (1 - u - v, u, v)


def material_surface(material_mm, descriptor, *, _compiled_grid=None):
    """Measured surface in landmark-local millimetres, with retained uncertainty.

    A sampled grid is a measured interpolation model; it is not declared an exact
    native Curved grammar. Its cell bounds require an independent source record.
    """
    p = vector(material_mm, 2)
    kind = descriptor["kind"]
    require(
        descriptor.get("independent_validation_refs") and descriptor.get("domain_source_sha256"),
        "CURVED_INDEPENDENT_SURFACE_SOURCE_REQUIRED",
    )
    if kind in {"flat", "cylinder"}:
        domain = descriptor["material_domain_mm"]
        require(
            domain[0][0] <= p[0] <= domain[0][1] and domain[1][0] <= p[1] <= domain[1][1],
            "CURVED_MATERIAL_POINT_OUTSIDE_MEASURED_DOMAIN",
        )
        pivot = vector(descriptor["material_pivot_mm"], 2)
        u, v = p[0] - pivot[0], p[1] - pivot[1]
        if kind == "flat":
            local = (u, v, 0.0)
        else:
            radius = number(descriptor["radius_mm"])
            require(radius > 0, "CURVED_MEASURED_RADIUS_REQUIRED")
            local = (radius * math.sin(u / radius), v, radius * (1 - math.cos(u / radius)))
        position = mv(orthogonal(descriptor["surface_to_landmark_basis"]), local)
        origin = vector(descriptor["surface_origin_landmark_mm"])
        uncertainty = number(descriptor["model_error_bound_mm"])
        require(uncertainty >= 0, "CURVED_MODEL_ERROR_BOUND_INVALID")
        return tuple(position[i] + origin[i] for i in range(3)), uncertainty
    require(kind == "measured_triangle_grid", "CURVED_SURFACE_MODEL_NOT_INSTALLED")
    material, positions = (
        _compiled_grid
        if _compiled_grid is not None
        else (
            [vector(row, 2) for row in descriptor["material_vertices_mm"]],
            [vector(row) for row in descriptor["landmark_vertices_mm"]],
        )
    )
    triangles, bounds = descriptor["triangles"], descriptor["cell_error_bounds_mm"]
    require(
        len(material) == len(positions)
        and len(triangles) == len(bounds)
        and len(triangles) <= 4096
        and descriptor.get("cell_bound_source_refs"),
        "CURVED_GRID_BOUND_SOURCE_OR_BUDGET_REQUIRED",
    )
    matches = []
    for triangle, bound in zip(triangles, bounds, strict=True):
        require(
            type(triangle) is list
            and len(triangle) == 3
            and all(type(i) is int and 0 <= i < len(material) for i in triangle),
            "CURVED_REFERENCE_TRIANGLE_INVALID",
        )
        weights = _barycentric(p, *(material[i] for i in triangle))
        if min(weights) < -1e-10 or max(weights) > 1 + 1e-10:
            continue
        uncertainty = number(bound)
        require(uncertainty >= 0, "CURVED_CELL_ERROR_BOUND_INVALID")
        matches.append(
            (
                tuple(
                    sum(weights[j] * positions[index][axis] for j, index in enumerate(triangle))
                    for axis in range(3)
                ),
                uncertainty,
            )
        )
    require(matches, "CURVED_MATERIAL_REFERENCE_COVERAGE_MISSING")
    require(
        all(math.dist(matches[0][0], value[0]) <= 1e-8 for value in matches[1:]),
        "CURVED_REFERENCE_GRID_OVERLAP_CONFLICT",
    )
    return matches[0][0], max(row[1] for row in matches)


def verify_realized_placement(
    samples,
    *,
    descriptor,
    rotation,
    offset_landmark_mm,
    tolerance_mm,
    target_artifact_sha256,
    max_surface_checks=2000000,
):
    """Check actual UV-bound mesh samples, never the setter return value."""
    require(
        samples
        and target_artifact_sha256
        and target_artifact_sha256 not in descriptor["calibration_artifact_sha256s"],
        "PLACEMENT_INDEPENDENT_RAW_TARGET_REQUIRED",
    )
    r = orthogonal(rotation, proper=True)
    world = orthogonal(descriptor["world_from_landmark_basis"])
    origin, offset = vector(descriptor["landmark_world_mm"]), vector(offset_landmark_mm)
    pivot = vector(descriptor["rotation_pivot_landmark_mm"])
    tolerance = number(tolerance_mm)
    require(tolerance >= 0 and len(samples) <= 1000000, "PLACEMENT_SAMPLE_OR_TOLERANCE_LIMIT")
    surface, compiled_grid = descriptor["surface"], None
    require(
        type(max_surface_checks) is int and max_surface_checks > 0, "PLACEMENT_CPU_BUDGET_REQUIRED"
    )
    cost = len(samples)
    if surface["kind"] == "measured_triangle_grid":
        cost *= len(surface["triangles"])
        compiled_grid = (
            [vector(row, 2) for row in surface["material_vertices_mm"]],
            [vector(row) for row in surface["landmark_vertices_mm"]],
        )
    if cost > max_surface_checks:
        return {
            "state": "inconclusive",
            "reason": "PLACEMENT_APPROVED_CPU_BOUND_EXCEEDED",
            "required_surface_checks": cost,
            "allowed_surface_checks": max_surface_checks,
        }
    maximum, error_bound = 0.0, 0.0
    for sample in samples:
        local, uncertainty = material_surface(
            sample["material_mm"], surface, _compiled_grid=compiled_grid
        )
        rotated = mv(r, tuple(local[i] - pivot[i] for i in range(3)))
        expected = mv(world, tuple(offset[i] + pivot[i] + rotated[i] for i in range(3)))
        expected = tuple(origin[i] + expected[i] for i in range(3))
        residual = math.dist(vector(sample["observed_world_mm"]), expected)
        maximum, error_bound = max(maximum, residual), max(error_bound, residual + uncertainty)
    return {
        "state": "matched" if error_bound <= tolerance else "mismatch",
        "scope": "provided_material_bound_mesh_samples",
        "sample_count": len(samples),
        "maximum_residual_mm": maximum,
        "maximum_with_source_uncertainty_mm": error_bound,
        "tolerance_mm": tolerance,
        "artifact_sha256": target_artifact_sha256,
        "native_authority_issued": False,
    }


def samples_from_uv_bound_mesh(vertices_world_mm, faces, face_rest2d):
    """Consume the existing calibrated mesh and map_uv_panel face-corner output."""
    require(
        len(faces) == len(face_rest2d) and 0 < len(faces) <= 333333,
        "PLACEMENT_COMPLETE_FACE_CORNER_MAPPING_REQUIRED",
    )
    positions = [vector(value) for value in vertices_world_mm]
    result = []
    for face_index, (face, material) in enumerate(zip(faces, face_rest2d, strict=True)):
        require(
            len(face) == len(material) == 3
            and all(type(i) is int and 0 <= i < len(positions) for i in face),
            "PLACEMENT_TRIANGLE_MAPPING_CHANGED",
        )
        for corner, (index, local) in enumerate(zip(face, material, strict=True)):
            result.append(
                {
                    "face_index": face_index,
                    "corner_index": corner,
                    "material_mm": vector(local, 2),
                    "observed_world_mm": positions[index],
                }
            )
    return result
