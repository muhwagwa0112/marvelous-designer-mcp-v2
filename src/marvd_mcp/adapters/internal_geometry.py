"""Correlate native internal DTO endpoints with independently observed child rows."""

from __future__ import annotations

from ..geometry.model import Contour, GeometryError, GeometryTolerance, Point, Segment, finite
from ..geometry.outline import distance, validate_path
from .md2026_geometry import _index, _object, _rows

_DEFAULT_TOLERANCE = GeometryTolerance()


def _candidate(child, record, position, tolerance):
    point_rows = _rows(child.get('PointList'), 'Point count', 'Point index')
    line_rows = _rows(child.get('LineList'), 'Line count', 'Line index')
    if any(row.get('Line type') != 'Straight type' for row in line_rows):
        raise GeometryError('INTERNAL_CURVE_SAMPLES_UNQUALIFIED')
    points = [Point(row['Point positionX'], row['Point positionY']) for row in point_rows]
    lines = record.get('lines')
    if type(lines) is not list or len(lines) != len(line_rows):
        raise GeometryError('INTERNAL_DTO_LINE_COUNT_MISMATCH')
    outgoing, incoming, by_number = {}, {}, {}
    expected = {_index(row['Line index']): row for row in line_rows}
    for line in lines:
        number = line.get('lineNumber', {})
        if number.get('kind') != 'scalar':
            raise GeometryError('INTERNAL_LINE_NUMBER_UNOBSERVED')
        number = _index(number.get('value'))
        if number not in expected or number in by_number:
            raise GeometryError('INTERNAL_LINE_NUMBER_MISMATCH')
        endpoints, matched_indices = [], []
        for key in ('start', 'end'):
            item = line.get(key, {})
            if item.get('kind') != 'point2d' or item.get('native_type') != 'CloApiPoint':
                raise GeometryError('INTERNAL_ENDPOINT_UNOBSERVED')
            values = item.get('value')
            if type(values) is not list or len(values) != 2:
                raise GeometryError('INTERNAL_ENDPOINT_UNOBSERVED')
            local = Point(*values)
            point = Point(local.x + position.x, local.y + position.y)
            matches = [
                i
                for i, candidate in enumerate(points)
                if distance(point, candidate) <= tolerance.length_mm
            ]
            if len(matches) != 1:
                raise GeometryError('INTERNAL_POINT_TRANSFORM_OR_MATCH_UNQUALIFIED')
            endpoints.append(point)
            matched_indices.append(matches[0])
        start, end = matched_indices
        if start == end or start in outgoing or end in incoming:
            raise GeometryError('INTERNAL_PATH_BRANCH_OR_DUPLICATE')
        length = distance(*endpoints)
        if abs(length - finite(expected[number]['Line length'])) > tolerance.length_mm:
            raise GeometryError('INTERNAL_NATIVE_LENGTH_MISMATCH')
        edge = {
            'segment_index': number,
            'start_mm': [endpoints[0].x, endpoints[0].y],
            'end_mm': [endpoints[1].x, endpoints[1].y],
            'length_mm': length,
            'native_forward_observed': True,
        }
        outgoing[start] = (end, edge)
        incoming[end] = start
        by_number[number] = edge
    if set(by_number) != set(expected):
        raise GeometryError('INTERNAL_LINE_INVENTORY_MISMATCH')
    vertices = set(outgoing) | set(incoming)
    if vertices != set(range(len(points))):
        raise GeometryError('INTERNAL_POINT_INVENTORY_MISMATCH')
    starts, ends = set(outgoing) - set(incoming), set(incoming) - set(outgoing)
    closed = not starts and not ends
    if not closed and (len(starts) != 1 or len(ends) != 1):
        raise GeometryError('INTERNAL_PATH_CONNECTIVITY_UNQUALIFIED')
    first = (
        min(vertices, key=lambda i: (points[i].x, points[i].y)) if closed else next(iter(starts))
    )
    cursor, edges, visited = first, [], set()
    while cursor in outgoing and cursor not in visited:
        visited.add(cursor)
        cursor, edge = outgoing[cursor]
        edges.append(edge)
    if (
        len(edges) != len(lines)
        or (closed and cursor != first)
        or (not closed and cursor not in ends)
    ):
        raise GeometryError('INTERNAL_PATH_DISCONNECTED')
    contour = Contour(
        tuple(
            Segment(str(edge['segment_index']), Point(*edge['start_mm']), Point(*edge['end_mm']))
            for edge in edges
        ),
        'mm',
        closed,
    )
    checked = validate_path(contour, tolerance=tolerance)
    return {
        'child_index': _index(child.get('Shape index')),
        'dto_name': record.get('name'),
        'closed': closed,
        'winding': checked.winding,
        'edges': edges,
        'transform': 'native DTO point + observed pattern position',
        'native_length_call_verified': False,
    }


def correlate_internal_paths(
    input_raw,
    records_value,
    *,
    expected_name: str,
    pattern_position_2d,
    tolerance: GeometryTolerance = _DEFAULT_TOLERANCE,
) -> dict:
    source = _object(input_raw)
    patterns = source.get('Pattern InputInformation')
    if (
        type(patterns) is not list
        or len(patterns) != 1
        or patterns[0].get('Pattern name') != expected_name
    ):
        raise GeometryError('INTERNAL_PATTERN_TARGET_MISMATCH')
    position = Point(*pattern_position_2d)
    children = patterns[0].get('Children Information')
    records = records_value.get('records')
    if type(children) is not list or not children or type(records) is not list:
        raise GeometryError('INTERNAL_RECORD_SCHEMA_INVALID')
    inner = [row for row in children[1:] if row.get('Shape type') == 'InnerShape']
    unknown = [
        row.get('Shape type')
        for row in children[1:]
        if row.get('Shape type') not in {'InnerShape', 'Base Line'}
    ]
    report = {
        'paths': [],
        'unresolved': [],
        'all_listed_inner_shapes_matched': False,
        'whole_native_child_inventory_verified': False,
    }
    if unknown:
        report['unresolved'].append(
            {'reason_code': 'UNSUPPORTED_NATIVE_CHILD_TYPES', 'types': unknown}
        )
    used = set()
    for child in inner:
        matches, failures = [], []
        for ordinal, record in enumerate(records):
            try:
                path = _candidate(child, record, position, tolerance)
                matches.append((ordinal, path))
            except (GeometryError, KeyError, TypeError, ValueError) as error:
                failures.append(getattr(error, 'reason_code', 'INTERNAL_DATA_INVALID'))
        if len(matches) != 1 or matches[0][0] in used:
            report['unresolved'].append(
                {
                    'child_index': child.get('Shape index'),
                    'reason_code': 'INTERNAL_RECORD_MATCH_AMBIGUOUS'
                    if matches
                    else 'INTERNAL_RECORD_UNMATCHED',
                    'candidate_failures': sorted(set(failures)),
                }
            )
            continue
        ordinal, path = matches[0]
        used.add(ordinal)
        report['paths'].append(path)
    if len(used) != len(records):
        report['unresolved'].append({'reason_code': 'UNMATCHED_NATIVE_INTERNAL_RECORDS'})
    report['all_listed_inner_shapes_matched'] = not report['unresolved'] and len(
        report['paths']
    ) == len(inner)
    return report
