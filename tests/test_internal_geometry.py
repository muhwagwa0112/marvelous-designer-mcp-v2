"""Synthetic independent-index and ambiguous-target correlation cases."""

from copy import deepcopy

from marvd_mcp.adapters.internal_geometry import correlate_internal_paths


def data():
    child = {
        'Shape index': '2',
        'Shape type': 'InnerShape',
        'PointList': [
            {'Point count': '3'},
            {'Point index': '0', 'Point positionX': 20.0, 'Point positionY': 30.0},
            {'Point index': '1', 'Point positionX': 30.0, 'Point positionY': 30.0},
            {'Point index': '2', 'Point positionX': 30.0, 'Point positionY': 50.0},
        ],
        'LineList': [
            {'Line count': '2'},
            {'Line index': '0', 'Line length': 20.0, 'Line type': 'Straight type'},
            {'Line index': '1', 'Line length': 10.0, 'Line type': 'Straight type'},
        ],
    }
    source = {
        'Pattern InputInformation': [
            {
                'Pattern name': 'Front',
                'Children Information': [
                    {'Children shape count': '3'},
                    {'Shape index': '0', 'Shape type': 'Base Line'},
                    child,
                ],
            }
        ]
    }

    def edge(number, start, end):
        return {
            'lineNumber': {'kind': 'scalar', 'value': number},
            'start': {'kind': 'point2d', 'native_type': 'CloApiPoint', 'value': start},
            'end': {'kind': 'point2d', 'native_type': 'CloApiPoint', 'value': end},
        }

    # Native segment numbering is deliberately different from contour traversal.
    records = {
        'records': [
            {
                'name': 'Native',
                'lines': [
                    edge(0, [-20.0, -45.0], [-20.0, -25.0]),
                    edge(1, [-30.0, -45.0], [-20.0, -45.0]),
                ],
            }
        ]
    }
    return source, records


def correlate(source, records):
    return correlate_internal_paths(
        source, records, expected_name='Front', pattern_position_2d=[50.0, 75.0]
    )


def test_native_numbers_are_preserved_without_assuming_contour_order():
    source, records = data()
    result = correlate(source, records)
    assert result['all_listed_inner_shapes_matched'] is True
    assert [edge['segment_index'] for edge in result['paths'][0]['edges']] == [1, 0]
    assert result['paths'][0]['closed'] is False
    assert result['whole_native_child_inventory_verified'] is False


def test_duplicate_record_geometry_is_ambiguous():
    source, records = data()
    records['records'].append(deepcopy(records['records'][0]))
    result = correlate(source, records)
    assert result['all_listed_inner_shapes_matched'] is False
    assert result['paths'] == []


def test_unqualified_transform_or_nonfinite_length_cannot_match():
    source, records = data()
    records['records'][0]['lines'][0]['start']['value'][0] += 5.0
    assert correlate(source, records)['all_listed_inner_shapes_matched'] is False
    source, records = data()
    source['Pattern InputInformation'][0]['Children Information'][2]['LineList'][1][
        'Line length'
    ] = 'nan'
    assert correlate(source, records)['all_listed_inner_shapes_matched'] is False
