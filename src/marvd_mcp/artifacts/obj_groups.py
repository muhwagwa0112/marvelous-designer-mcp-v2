"""Named OBJ groups compared with independently imported Blender meshes.

Dimensions are compared up to axis permutation; this is not absolute-axis,
material shader equivalence, simulation, or topology-quality certification.
"""

import math

from ..presets.export_profiles import ExportError
from .formats import inspect_obj
from .paths import InspectionLimits

KIND = 'obj_group_meshes'


def validate_expectation(value):
    if (
        type(value) is not dict
        or set(value) != {'kind', 'tolerance'}
        or value['kind'] != KIND
        or type(value['tolerance']) not in (int, float)
        or not math.isfinite(value['tolerance'])
        or not 0 <= value['tolerance'] <= 1e-6
    ):
        raise ExportError('OBJ_GROUP_EXPECTATION_INVALID')


def source_groups(path):
    raw = inspect_obj(path, InspectionLimits(), retain_geometry=True).details['raw_geometry']
    grouped = {}
    for face, corners, scope in zip(
        raw['faces'], raw['face_corners'], raw['face_scopes'], strict=False
    ):
        groups = scope['groups']
        if len(groups) != 1 or not groups[0] or not scope['material']:
            raise ExportError('OBJ_PATTERN_GROUP_MAPPING_UNAVAILABLE')
        row = grouped.setdefault(
            groups[0],
            {'indices': set(), 'polygons': 0, 'materials': set(), 'all_faces_have_uv': True},
        )
        row['indices'].update(face)
        row['polygons'] += 1
        row['materials'].add(scope['material'])
        row['all_faces_have_uv'] &= all(corner[1] is not None for corner in corners)
    if not grouped:
        raise ExportError('OBJ_PATTERN_GROUP_MAPPING_UNAVAILABLE')
    result = {}
    for name, row in grouped.items():
        points = [raw['vertices'][i] for i in row['indices']]
        result[name] = {
            'vertices': len(points),
            'polygons': row['polygons'],
            'dimensions': sorted(
                max(p[a] for p in points) - min(p[a] for p in points) for a in range(3)
            ),
            'materials': sorted(row['materials']),
            'all_faces_have_uv': row['all_faces_have_uv'],
        }
    return result


def compare_groups(observation, expectation, *, require_materials):
    validate_expectation(expectation)
    measurements = observation.get('measurements') or {}
    source = measurements.get('source_groups')
    targets = measurements.get('source_pattern_fabrics')
    rows = measurements.get('meshes')
    if (
        not isinstance(source, dict)
        or not source
        or not isinstance(targets, dict)
        or not targets
        or type(rows) is not list
        or measurements.get('format') != 'obj'
        or any(
            type(k) is not str or not k or type(v) is not int or v < 0 for k, v in targets.items()
        )
    ):
        raise ExportError('OBJ_GROUP_MEASUREMENT_REQUIRED')
    errors = []
    names = [row.get('name') for row in rows]
    if len(names) != len(set(names)) or set(names) != set(source) or set(source) != set(targets):
        errors.append('PATTERN_GROUP_IDENTITIES_CHANGED')
    comparisons = []
    for actual in rows:
        name = actual.get('name')
        expected = source.get(name)
        if expected is None:
            continue
        dimensions = actual.get('dimensions')
        if (
            type(dimensions) is not list
            or len(dimensions) != 3
            or any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in dimensions)
        ):
            raise ExportError('OBJ_GROUP_MEASUREMENT_INVALID')
        deltas = [
            abs(a - b) for a, b in zip(sorted(dimensions), expected['dimensions'], strict=False)
        ]
        checks = {
            'vertices': actual.get('vertices') == expected['vertices'],
            'polygons': actual.get('polygons') == expected['polygons'],
            'dimensions': max(deltas) <= expectation['tolerance'],
            'uv': expected['all_faces_have_uv'] and actual.get('uv_layers', 0) > 0,
            'materials': not require_materials
            or sorted(actual.get('materials') or []) == expected['materials'],
        }
        comparisons.append({'name': name, 'checks': checks, 'dimension_error': deltas})
        if not all(checks.values()):
            errors.append('IMPORTED_GROUP_MISMATCH:' + name)
    # Thin garment profiles must preserve the partition of patterns by assigned fabric.
    # No guessed conversion from a native fabric name to an OBJ material name is needed.
    if set(source) == set(targets) and require_materials:
        if any(len(row['materials']) != 1 for row in source.values()):
            errors.append('PATTERN_MATERIAL_MAPPING_AMBIGUOUS')
        else:
            ordered = sorted(source)
            for i, left in enumerate(ordered):
                for right in ordered[i + 1 :]:
                    if (targets[left] == targets[right]) != (
                        source[left]['materials'] == source[right]['materials']
                    ):
                        errors.append('NATIVE_FABRIC_PARTITION_CHANGED')
    return {
        'passed': not errors,
        'groups': comparisons,
        'errors': errors,
        'scope': (
            'native_pattern_names_fabric_partition_exported_dimensions_mesh_counts_uv_presence_'
            'material_slots'
        ),
        'absolute_axes_verified': False,
        'shader_properties_verified': False,
    }
