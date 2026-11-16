"""Compare a real consumer's known-length/orientation measurements to explicit tolerances."""

from __future__ import annotations

import math

from ..presets.export_profiles import ExportError


def _number(value, *, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or (positive and value <= 0):
        raise ExportError("CONSUMER_MEASUREMENT_INVALID")
    return value


def validate_consumer_expectation(expectation: dict) -> None:
    if type(expectation) is dict and expectation.get('kind') == 'obj_group_meshes':
        from .obj_groups import validate_expectation

        validate_expectation(expectation)
        return
    # The extent contract is consumer-independent: OBJ/FBX measure it through Blender, USD
    # through OpenUSD. Only the measurement path differs, never the comparison.
    if type(expectation) is dict and expectation.get('kind') in {
        'fbx_mesh_extents',
        'usd_mesh_extents',
        'gltf_mesh_extents',
    }:
        _validate_extent_expectation(expectation)
        return
    if type(expectation) is not dict or set(expectation) != {
        "reference_length_m",
        "length_tolerance_m",
        "basis_vectors",
        "axis_tolerance_degrees",
    }:
        raise ExportError("CONSUMER_EXPECTATION_REQUIRED")
    _number(expectation["reference_length_m"], positive=True)
    if _number(expectation["length_tolerance_m"]) < 0:
        raise ExportError("CONSUMER_TOLERANCE_INVALID")
    if not 0 <= _number(expectation["axis_tolerance_degrees"]) < 90:
        raise ExportError("CONSUMER_TOLERANCE_INVALID")
    _basis(expectation["basis_vectors"])


def _validate_extent_expectation(expectation: dict) -> None:
    """Axis-convention-independent expectation for an imported mesh set.

    Measures the size of each object as a three-value multiset (so an unknown
    consumer axis permutation cannot decide the result) plus the distance between
    object centres, which is verified to fall on exactly one axis. Absolute axis
    labelling is deliberately not asserted here.
    """
    required = {'kind', 'object_count', 'total_vertices', 'extent_multisets', 'tolerance_mm'}
    allowed = required | {'pair_separation_mm'}
    if set(expectation) not in (required, allowed):
        raise ExportError('CONSUMER_EXPECTATION_REQUIRED')
    single = expectation['object_count'] == 1
    if single == ('pair_separation_mm' in expectation):
        # Separation is required for two or more objects and meaningless for one.
        raise ExportError('CONSUMER_EXPECTATION_INVALID')
    if (
        type(expectation['object_count']) is not int
        or expectation['object_count'] <= 0
        or type(expectation['total_vertices']) is not int
        or expectation['total_vertices'] <= 0
        or _number(expectation['tolerance_mm']) < 0
        or (
            'pair_separation_mm' in expectation
            and _number(expectation['pair_separation_mm'], positive=True) <= 0
        )
    ):
        raise ExportError('CONSUMER_EXPECTATION_INVALID')
    rows = expectation['extent_multisets']
    if type(rows) is not list or len(rows) != expectation['object_count']:
        raise ExportError('CONSUMER_EXPECTATION_INVALID')
    for row in rows:
        if type(row) is not list or len(row) != 3 or any(_number(value) < 0 for value in row):
            raise ExportError('CONSUMER_EXPECTATION_INVALID')


def _basis(value):
    if type(value) is not list or len(value) != 3:
        raise ExportError("CONSUMER_BASIS_INVALID")
    result = []
    for vector in value:
        if type(vector) is not list or len(vector) != 3:
            raise ExportError("CONSUMER_BASIS_INVALID")
        vector = [_number(v) for v in vector]
        norm = math.sqrt(sum(v * v for v in vector))
        if not math.isfinite(norm) or norm == 0:
            raise ExportError("CONSUMER_BASIS_INVALID")
        result.append([v / norm for v in vector])
    if any(
        abs(sum(a * b for a, b in zip(result[i], result[j], strict=False))) > 1e-6
        for i in range(3)
        for j in range(i + 1, 3)
    ):
        raise ExportError("CONSUMER_BASIS_NOT_ORTHOGONAL")
    return result


def compare_consumer_measurements(
    observation: dict, expectation: dict, *, require_materials: bool
) -> dict:
    if type(expectation) is dict and expectation.get('kind') == 'obj_group_meshes':
        from .obj_groups import compare_groups

        return compare_groups(observation, expectation, require_materials=require_materials)
    if type(expectation) is dict and expectation.get('kind') in {
        'fbx_mesh_extents',
        'usd_mesh_extents',
        'gltf_mesh_extents',
    }:
        return _compare_extent_measurements(
            observation, expectation, require_materials=require_materials
        )
    validate_consumer_expectation(expectation)
    measurements = observation.get("measurements")
    if type(measurements) is not dict:
        raise ExportError("CONSUMER_MEASUREMENT_REQUIRED")
    actual_length = _number(measurements.get("length_m"), positive=True)
    expected = _basis(expectation["basis_vectors"])
    actual = _basis(measurements.get("basis_vectors"))
    angles = [
        math.degrees(math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b, strict=False))))))
        for a, b in zip(expected, actual, strict=False)
    ]
    length_error = abs(actual_length - expectation["reference_length_m"])
    passed = (
        length_error <= expectation["length_tolerance_m"]
        and all(angle <= expectation["axis_tolerance_degrees"] for angle in angles)
        and (not require_materials or measurements.get("materials_match") is True)
    )
    return {
        "passed": passed,
        "length_error_m": length_error,
        "axis_error_degrees": angles,
        "materials_match": measurements.get("materials_match"),
    }


def _compare_extent_measurements(
    observation: dict, expectation: dict, *, require_materials: bool
) -> dict:
    """Compare axis-agnostic sizes and centre separation of the imported meshes."""
    validate_consumer_expectation(expectation)
    measurements = observation.get('measurements')
    if type(measurements) is not dict or type(measurements.get('meshes')) is not list:
        raise ExportError('CONSUMER_MEASUREMENT_REQUIRED')
    meshes = measurements['meshes']
    tolerance = float(expectation['tolerance_mm'])
    rows, errors = [], []
    if len(meshes) != expectation['object_count']:
        errors.append(
            {
                'reason': 'object_count_mismatch',
                'actual': len(meshes),
                'expected': expectation['object_count'],
            }
        )
    total_vertices = sum(int(row.get('vertices', -1)) for row in meshes)
    if total_vertices != expectation['total_vertices']:
        errors.append(
            {
                'reason': 'total_vertices_mismatch',
                'actual': total_vertices,
                'expected': expectation['total_vertices'],
            }
        )
    actual_rows, centres = [], []
    for row in meshes:
        dimensions, minimum, maximum = (
            row.get('dimensions'),
            row.get('aabb_min'),
            row.get('aabb_max'),
        )
        if (
            type(dimensions) is not list
            or len(dimensions) != 3
            or type(minimum) is not list
            or len(minimum) != 3
            or type(maximum) is not list
            or len(maximum) != 3
        ):
            raise ExportError('CONSUMER_MEASUREMENT_INVALID')
        actual_rows.append(sorted(float(value) for value in dimensions))
        centres.append([(float(a) + float(b)) / 2 for a, b in zip(minimum, maximum, strict=False)])
    if len(actual_rows) != len(expectation['extent_multisets']):
        raise ExportError('CONSUMER_MEASUREMENT_INVALID')
    expected_rows = sorted(
        sorted(float(value) for value in row) for row in expectation['extent_multisets']
    )
    for actual, wanted in zip(sorted(actual_rows), expected_rows, strict=False):
        delta = [abs(a - b) for a, b in zip(actual, wanted, strict=False)]
        rows.append(
            {
                'actual_sorted_extents': actual,
                'expected_sorted_extents': wanted,
                'absolute_error': delta,
            }
        )
        if max(delta) > tolerance:
            errors.append(
                {
                    'reason': 'extent_out_of_tolerance',
                    'actual': actual,
                    'expected': wanted,
                    'tolerance_mm': tolerance,
                }
            )
    materials_match = None
    if require_materials:
        materials_match = all(row.get('materials') for row in meshes)
        if not materials_match:
            errors.append({'reason': 'material_slots_missing'})
    separation = None
    if len(centres) == 2:
        delta = [abs(b - a) for a, b in zip(centres[0], centres[1], strict=False)]
        expected_separation = float(expectation['pair_separation_mm'])
        significant = [
            axis
            for axis, value in enumerate(delta)
            if abs(value - expected_separation) <= tolerance
        ]
        collapsed = [axis for axis, value in enumerate(delta) if value <= tolerance]
        separation = {
            'centre_delta': delta,
            'expected_separation_mm': expected_separation,
            'axes_carrying_separation': significant,
            'collapsed_axes': collapsed,
        }
        if len(significant) != 1 or len(collapsed) != 2:
            errors.append({'reason': 'pair_separation_axis_structure_invalid', **separation})
    elif expectation['object_count'] > 1:
        errors.append({'reason': 'pair_separation_requires_two_objects'})
    return {
        'passed': not errors,
        'tolerance_mm': tolerance,
        'extents': rows,
        'pair_separation': separation,
        'import_axes': measurements.get('import_axes'),
        'material_scope': 'slot_presence_only',
        'materials_match': materials_match,
        'errors': errors,
        'scope': 'units_and_relative_layout_axis_permutation_not_asserted',
    }
