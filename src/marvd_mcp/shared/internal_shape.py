"""Bounded geometry delta checks for one straight internal-shape creation."""

from __future__ import annotations

import math
import re

from .codec import canonical_bytes, loads


def returned_type_metadata(values):
    """Describe only class dictionaries, never construct or read instance fields."""
    if type(values) is not list or len(values) > 4096:
        raise ValueError('INTERNAL_TYPE_COLLECTION_UNSUPPORTED')
    result, seen = [], set()
    for value in values:
        cls = type(value)
        name = type.__getattribute__(cls, '__name__')
        if name != 'CloApiInternalShape':
            raise ValueError('INTERNAL_TYPE_UNREVIEWED')
        if cls in seen:
            continue
        seen.add(cls)
        members = type.__getattribute__(cls, '__dict__')
        fields = []
        for key, member in members.items():
            if key.startswith('_'):
                continue
            if len(fields) >= 128:
                raise ValueError('INTERNAL_TYPE_METADATA_LIMIT')
            doc = object.__getattribute__(member, '__doc__') if type(member) is property else None
            fields.append(
                {
                    'name': key,
                    'descriptor_kind': type(member).__name__,
                    'doc': doc[:2048] if type(doc) is str else None,
                }
            )
        result.append({'name': name, 'members': sorted(fields, key=lambda row: row['name'])})
    return {
        'returned_count': len(values),
        'types': result,
        'instance_fields_read': False,
        'constructors_called': False,
        'geometry_values_verified': False,
    }


def approved_line_schema(values, *, field_get=getattr):
    """Read only the two properties actually observed on CloApiInternalShape.

    Nested CloApiLine instances remain opaque: only their class descriptors are
    examined. In particular this does not try arbitrary coordinate properties.
    """
    returned_type_metadata(values)
    shapes = []
    for shape in values:
        members = type.__getattribute__(type(shape), '__dict__')
        if any(type(members.get(name)) is not property for name in ('name', 'lines')):
            raise ValueError('INTERNAL_SHAPE_PROPERTY_SCHEMA_CHANGED')
        record = {'shape_name': None, 'line_count': None, 'line_types': [], 'field_errors': {}}
        shapes.append(record)
        try:
            name = field_get(shape, 'name')
            if type(name) is not str or len(name) > 4096:
                raise ValueError('INTERNAL_SHAPE_NAME_INVALID')
            record['shape_name'] = name
        except Exception as error:
            record['field_errors']['name'] = type(error).__name__
        try:
            lines = field_get(shape, 'lines')
            if type(lines) is not list or len(lines) > 4096:
                raise ValueError('INTERNAL_LINE_COLLECTION_UNSUPPORTED')
            record['line_count'] = len(lines)
        except Exception as error:
            record['field_errors']['lines'] = type(error).__name__
            continue
        seen = set()
        for line in lines:
            cls = type(line)
            if cls in seen:
                continue
            seen.add(cls)
            name = type.__getattribute__(cls, '__name__')
            item = {'name': name, 'members': [], 'instance_fields_read': False}
            record['line_types'].append(item)
            if name != 'CloApiLine':
                item['schema_state'] = 'unreviewed_type'
                continue
            for key, member in type.__getattribute__(cls, '__dict__').items():
                if key.startswith('_'):
                    continue
                if len(item['members']) >= 128:
                    raise ValueError('INTERNAL_LINE_METADATA_LIMIT')
                doc = (
                    object.__getattribute__(member, '__doc__') if type(member) is property else None
                )
                item['members'].append(
                    {
                        'name': key,
                        'descriptor_kind': type(member).__name__,
                        'doc': doc[:2048] if type(doc) is str else None,
                    }
                )
    return {
        'shapes': shapes,
        'attempted_shape_fields': ['name', 'lines'],
        'line_instance_fields_read': False,
        'constructors_called': False,
        'line_geometry_verified': False,
    }


def _observed_field(value):
    if type(value) in (str, int, float, bool, type(None)):
        canonical_bytes(value)
        return {'kind': 'scalar', 'value': value}
    if (
        type(value) in (list, tuple)
        and len(value) <= 16
        and all(type(item) in (str, int, float, bool, type(None)) for item in value)
    ):
        canonical_bytes(list(value))
        return {'kind': 'sequence', 'value': list(value)}
    cls = type(value)
    if type.__getattribute__(cls, '__name__') == 'CloApiPoint':
        members = type.__getattribute__(cls, '__dict__')
        if any(type(members.get(key)) is not property for key in ('x', 'y')):
            raise ValueError('INTERNAL_POINT_PROPERTY_SCHEMA_CHANGED')
        coordinates = [value.x, value.y]
        if any(
            type(item) not in (int, float) or not math.isfinite(item) or abs(item) > 1e9
            for item in coordinates
        ):
            raise ValueError('INTERNAL_POINT_COORDINATE_INVALID')
        return {
            'kind': 'point2d',
            'native_type': 'CloApiPoint',
            'value': coordinates,
            'unit_interpretation_verified': False,
        }
    # Other endpoints remain metadata only, with no property reads or repr.
    names = [key for key in type.__getattribute__(cls, '__dict__') if not key.startswith('_')]
    if len(names) > 128:
        raise ValueError('INTERNAL_ENDPOINT_METADATA_LIMIT')
    return {
        'kind': 'opaque_metadata',
        'native_type': type.__getattribute__(cls, '__name__'),
        'public_member_names': sorted(names),
        'instance_fields_read': False,
    }


def approved_internal_records(values):
    """Read only observed DTO properties; do not reinterpret start/end as coordinates."""
    returned_type_metadata(values)
    records = []
    for shape in values:
        members = type.__getattribute__(type(shape), '__dict__')
        if any(type(members.get(name)) is not property for name in ('name', 'lines')):
            raise ValueError('INTERNAL_SHAPE_PROPERTY_SCHEMA_CHANGED')
        name, lines = shape.name, shape.lines
        if (
            type(name) is not str
            or len(name) > 4096
            or type(lines) is not list
            or len(lines) > 4096
        ):
            raise ValueError('INTERNAL_SHAPE_RECORD_INVALID')
        record = {'name': name, 'lines': []}
        records.append(record)
        for line in lines:
            cls = type(line)
            if type.__getattribute__(cls, '__name__') != 'CloApiLine':
                raise ValueError('INTERNAL_LINE_TYPE_UNREVIEWED')
            fields = type.__getattribute__(cls, '__dict__')
            if any(type(fields.get(key)) is not property for key in ('lineNumber', 'start', 'end')):
                raise ValueError('INTERNAL_LINE_PROPERTY_SCHEMA_CHANGED')
            record['lines'].append(
                {
                    'lineNumber': _observed_field(line.lineNumber),
                    'start': _observed_field(line.start),
                    'end': _observed_field(line.end),
                }
            )
    return {
        'records': records,
        'shape_fields_read': ['name', 'lines'],
        'line_fields_read': ['lineNumber', 'start', 'end'],
        'intersections_read': False,
        'constructors_called': False,
        'endpoint_interpretation_verified': False,
        'sewing_verified': False,
    }


def index(value):
    if type(value) is int and 0 <= value <= 16384:
        return value
    if type(value) is str and re.fullmatch(r'0|[1-9][0-9]*', value) and int(value) <= 16384:
        return int(value)
    raise ValueError('INTERNAL_SHAPE_INDEX_INVALID')


def indexed_pattern(raw):
    data = loads(raw) if type(raw) is str else loads(canonical_bytes(raw))
    rows = data.get('Pattern InputInformation') if type(data) is dict else None
    if type(rows) is not list or len(rows) != 1 or type(rows[0]) is not dict:
        raise ValueError('INTERNAL_SHAPE_TARGET_RESPONSE_INVALID')
    return rows[0]


def children(pattern):
    rows = pattern.get('Children Information')
    if (
        type(rows) is not list
        or not rows
        or len(rows) > 4096
        or type(rows[0]) is not dict
        or set(rows[0]) != {'Children shape count'}
    ):
        raise ValueError('INTERNAL_SHAPE_CHILD_RESPONSE_INVALID')
    result = {}
    for row in rows[1:]:
        if type(row) is not dict:
            raise ValueError('INTERNAL_SHAPE_CHILD_RESPONSE_INVALID')
        key = index(row.get('Shape index'))
        if key in result:
            raise ValueError('INTERNAL_SHAPE_CHILD_INDEX_AMBIGUOUS')
        result[key] = row
    return result


def creation_delta(before_raw, after_raw, points, closed, native_return, *, tolerance=0.001):
    before, after = indexed_pattern(before_raw), indexed_pattern(after_raw)
    previous, current = children(before), children(after)
    new = sorted(current.keys() - previous.keys())
    retained = (
        before.get('Pattern name') == after.get('Pattern name')
        and before.get('PointList') == after.get('PointList')
        and before.get('LineList') == after.get('LineList')
        and all(current.get(key) == row for key, row in previous.items())
    )
    matched = type(native_return) is int and native_return >= 0 and retained and len(new) == 1
    target = current[new[0]] if len(new) == 1 else None
    if target is not None:
        point_rows, line_rows = target.get('PointList'), target.get('LineList')
        expected_lines = len(points) if closed else len(points) - 1
        if (
            type(point_rows) is not list
            or len(point_rows) != len(points) + 1
            or type(line_rows) is not list
            or len(line_rows) != expected_lines + 1
        ):
            matched = False
        else:
            matched &= index(point_rows[0].get('Point count')) == len(points)
            matched &= index(line_rows[0].get('Line count')) == expected_lines
            for ordinal, (row, point) in enumerate(zip(point_rows[1:], points, strict=False)):
                actual = (row.get('Point positionX'), row.get('Point positionY'))
                valid = all(type(v) in (int, float) and math.isfinite(v) for v in actual)
                matched &= (
                    valid
                    and index(row.get('Point index')) == ordinal
                    and math.dist(actual, point[:2]) <= tolerance
                )
            for ordinal, row in enumerate(line_rows[1:]):
                length = row.get('Line length')
                valid = type(length) in (int, float) and math.isfinite(length)
                expected = math.dist(points[ordinal][:2], points[(ordinal + 1) % len(points)][:2])
                matched &= (
                    valid
                    and index(row.get('Line index')) == ordinal
                    and row.get('Line type') == 'Straight type'
                    and abs(length - expected) <= tolerance
                )
    return {
        'matched': bool(matched),
        'changed': before != after,
        'observation': {
            'adapter': 'internal_shape_geometry_delta',
            'native_return': native_return,
            'observed_child_index': new[0] if len(new) == 1 else None,
            'observed_shape': target,
            'existing_geometry_preserved': retained,
            'reported_before_child_count': before['Children Information'][0][
                'Children shape count'
            ],
            'reported_after_child_count': after['Children Information'][0]['Children shape count'],
            'observed_before_children': len(previous),
            'observed_after_children': len(current),
            'requested_closed': closed,
            'native_child_address_verified': False,
            'verification_scope': (
                'one_new_shape_coordinates_lengths_and_unchanged_existing_geometry'
            ),
        },
        'artifacts': [],
    }
