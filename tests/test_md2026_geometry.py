"""Synthetic schema safety cases; native qualification is recorded separately."""

from copy import deepcopy

import pytest

from marvd_mcp.adapters.md2026_geometry import parse_observed_geometry
from marvd_mcp.geometry.model import GeometryError


def responses():
    points = [(200.0, 0.0), (210.0, 0.0), (210.0, 20.0), (200.0, 20.0)]
    lengths = [10.0, 20.0, 10.0, 20.0]
    raw = {
        'Pattern InputInformation': [
            {
                'Pattern index': '0',
                'Pattern name': 'Back',
                'PointList': [{'Point count': '4'}]
                + [
                    {'Point index': str(i), 'Point positionX': x, 'Point positionY': y}
                    for i, (x, y) in enumerate(points)
                ],
                'LineList': [{'Line count': '4'}]
                + [
                    {'Line index': str(i), 'Line length': length, 'Line type': 'Straight type'}
                    for i, length in enumerate(lengths)
                ],
                'Children Information': [
                    {'Children shape count': '2'},
                    {'Shape index': '0', 'Shape type': 'Base Line', 'Shape name': 'Back'},
                ],
            }
        ]
    }
    direct = {
        'patternIndex': 1,
        'patternName': 'Back',
        'status': 'success',
        'lineCount': 4,
        'lines': [
            {
                'lineIndex': i,
                'length': lengths[i],
                'start': {'x': p[0], 'y': p[1]},
                'end': {'x': points[(i + 1) % 4][0], 'y': points[(i + 1) % 4][1]},
            }
            for i, p in enumerate(points)
        ],
    }
    return raw, direct


def test_local_ordinal_is_not_native_index_and_child_ambiguity_is_preserved():
    source, direct = responses()
    original = deepcopy(source)
    result = parse_observed_geometry(source, direct, pattern_index=1, expected_name='Back')
    assert result['pattern_index'] == 1 and result['reported_pattern_ordinal'] == 0
    assert result['outline']['area_mm2'] == 200.0
    assert result['outline']['winding'] == 'ccw'
    assert result['outline_complete'] is True and result['topology_complete'] is False
    assert result['reported_child_count'] == 2 and result['observed_child_record_count'] == 1
    assert 'CHILD_COUNT_SEMANTICS_UNRESOLVED' in result['unresolved']
    assert source == original


def test_mismatched_target_or_independent_edge_read_cannot_pass():
    source, direct = responses()
    with pytest.raises(GeometryError, match='TARGET_MISMATCH'):
        parse_observed_geometry(source, direct, pattern_index=0, expected_name='Back')
    direct['lines'][0]['end']['x'] += 0.1
    with pytest.raises(GeometryError, match='CORRESPONDENCE_MISMATCH'):
        parse_observed_geometry(source, direct, pattern_index=1, expected_name='Back')


def test_curves_are_not_replaced_by_endpoint_chords():
    source, direct = responses()
    source['Pattern InputInformation'][0]['LineList'][1]['Line type'] = 'Unqualified curve type'
    result = parse_observed_geometry(source, direct, pattern_index=1, expected_name='Back')
    assert result['outline'] is None and result['outline_complete'] is False
    assert 'CURVE_SAMPLES_AND_CONTROL_POINTS_UNOBSERVED' in result['unresolved']
