"""Parse actual MD2026 geometry responses without inventing child connectivity."""

from __future__ import annotations

import re

from ..geometry.model import Contour, GeometryError, GeometryTolerance, Point, Segment, finite
from ..geometry.outline import distance, validate_outline
from ..shared.codec import canonical_bytes, loads

_DEFAULT_TOLERANCE = GeometryTolerance()


def _index(value):
    if type(value) is int and 0 <= value <= 16384:
        return value
    if type(value) is str and re.fullmatch(r'0|[1-9][0-9]*', value) and int(value) <= 16384:
        return int(value)
    raise GeometryError('NATIVE_GEOMETRY_INDEX_INVALID')


def _object(value):
    result = loads(value) if type(value) is str else loads(canonical_bytes(value))
    if type(result) is not dict:
        raise GeometryError('NATIVE_GEOMETRY_SCHEMA_INVALID')
    return result


def _rows(value, count_key, index_key):
    if (
        type(value) is not list
        or not value
        or type(value[0]) is not dict
        or set(value[0]) != {count_key}
    ):
        raise GeometryError('NATIVE_GEOMETRY_COUNT_HEADER_INVALID')
    count = _index(value[0][count_key])
    rows = value[1:]
    if (
        len(rows) != count
        or any(type(row) is not dict or index_key not in row for row in rows)
        or [_index(row[index_key]) for row in rows] != list(range(count))
    ):
        raise GeometryError('NATIVE_GEOMETRY_ROW_COUNT_OR_ORDER_MISMATCH')
    return rows


def parse_observed_geometry(
    input_raw,
    line_raw,
    *,
    pattern_index: int,
    expected_name: str,
    tolerance: GeometryTolerance = _DEFAULT_TOLERANCE,
) -> dict:
    """Coordinates are mm only when the caller resolved the measured runtime unit.

    Indexed GetPatternInputInformation returns a local Pattern index of zero even
    for API target one. Never use it to address a native pattern. The correlated
    request index and separately queried GetPatternLineInfo must identify the
    same unique named target. Child count semantics remain explicitly unresolved.
    """
    _index(pattern_index)
    source, line_info = _object(input_raw), _object(line_raw)
    patterns = source.get('Pattern InputInformation')
    if type(patterns) is not list or len(patterns) != 1 or type(patterns[0]) is not dict:
        raise GeometryError('INDEXED_PATTERN_RESPONSE_REQUIRED')
    pattern = patterns[0]
    if (
        pattern.get('Pattern name') != expected_name
        or line_info.get('patternName') != expected_name
        or type(line_info.get('patternIndex')) is not int
        or line_info['patternIndex'] != pattern_index
        or line_info.get('status') != 'success'
    ):
        raise GeometryError('NATIVE_GEOMETRY_TARGET_MISMATCH')
    points = _rows(pattern.get('PointList'), 'Point count', 'Point index')
    lines = _rows(pattern.get('LineList'), 'Line count', 'Line index')
    children = pattern.get('Children Information')
    if (
        type(children) is not list
        or not children
        or type(children[0]) is not dict
        or set(children[0]) != {'Children shape count'}
    ):
        raise GeometryError('NATIVE_CHILD_SCHEMA_INVALID')
    child_count = _index(children[0]['Children shape count'])
    child_rows = children[1:]
    if any(type(row) is not dict for row in child_rows):
        raise GeometryError('NATIVE_CHILD_SCHEMA_INVALID')
    report = {
        'pattern_index': pattern_index,
        'name': expected_name,
        'reported_pattern_ordinal': _index(pattern.get('Pattern index')),
        'outline_complete': False,
        'topology_complete': False,
        'unit': 'mm',
        'reported_child_count': child_count,
        'observed_child_record_count': len(child_rows),
        'children_raw': child_rows,
        'unresolved': [],
        'outline': None,
    }
    if child_count != len(child_rows):
        report['unresolved'].append('CHILD_COUNT_SEMANTICS_UNRESOLVED')
    if child_rows:
        report['unresolved'].append('CHILD_NATIVE_ADDRESS_AND_TOPOLOGY_UNQUALIFIED')
    if any(line.get('Line type') != 'Straight type' for line in lines):
        report['unresolved'].append('CURVE_SAMPLES_AND_CONTROL_POINTS_UNOBSERVED')
        return report
    observed_lines = line_info.get('lines')
    if (
        len(points) < 3
        or len(lines) != len(points)
        or type(observed_lines) is not list
        or line_info.get('lineCount') != len(lines)
        or len(observed_lines) != len(lines)
        or any(
            type(row) is not dict or type(row.get('lineIndex')) is not int for row in observed_lines
        )
        or [row['lineIndex'] for row in observed_lines] != list(range(len(lines)))
    ):
        raise GeometryError('CLOSED_STRAIGHT_OUTLINE_UNOBSERVED')
    vertices = [Point(row['Point positionX'], row['Point positionY']) for row in points]
    segments, edges = [], []
    for index, (row, direct) in enumerate(zip(lines, observed_lines, strict=False)):
        start = Point(direct['start']['x'], direct['start']['y'])
        end = Point(direct['end']['x'], direct['end']['y'])
        length, direct_length = finite(row['Line length']), finite(direct['length'])
        if (
            distance(start, vertices[index]) > tolerance.length_mm
            or distance(end, vertices[(index + 1) % len(vertices)]) > tolerance.length_mm
            or abs(length - direct_length) > tolerance.length_mm
            or abs(distance(start, end) - length) > tolerance.length_mm
        ):
            raise GeometryError('NATIVE_LINE_POINT_CORRESPONDENCE_MISMATCH')
        segments.append(Segment(str(index), start, end))
        edges.append(
            {
                'segment_index': index,
                'start_mm': [start.x, start.y],
                'end_mm': [end.x, end.y],
                'length_mm': length,
                'native_forward_observed': True,
            }
        )
    validated = validate_outline(Contour(tuple(segments), 'mm', True), tolerance=tolerance)
    report.update(
        outline_complete=True,
        outline={
            'closed': True,
            'winding': validated.winding,
            'area_mm2': validated.area_mm2,
            'edges': edges,
        },
        topology_complete=not report['unresolved'],
    )
    return report
