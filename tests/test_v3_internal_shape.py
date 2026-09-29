"""Synthetic mutation readback boundaries; not native child-index qualification."""

from copy import deepcopy

from marvd_mcp.shared.internal_shape import (
    approved_internal_records,
    approved_line_schema,
    creation_delta,
    returned_type_metadata,
)

POINTS = [(20.0, 30.0, 0), (80.0, 30.0, 0), (80.0, 90.0, 0)]


def states():
    before = {
        'Pattern InputInformation': [
            {
                'Pattern name': 'Front',
                'PointList': ['outer-points'],
                'LineList': ['outer-lines'],
                'Children Information': [
                    {'Children shape count': '2'},
                    {'Shape index': '0', 'Shape type': 'Base Line'},
                ],
            }
        ]
    }
    after = deepcopy(before)
    children = after['Pattern InputInformation'][0]['Children Information']
    children[0]['Children shape count'] = '3'
    children.append(
        {
            'Shape index': '1',
            'Shape type': 'Synthetic internal',
            'PointList': [{'Point count': '3'}]
            + [
                {'Point index': str(i), 'Point positionX': p[0], 'Point positionY': p[1]}
                for i, p in enumerate(POINTS)
            ],
            'LineList': [{'Line count': '2'}]
            + [
                {'Line index': str(i), 'Line length': 60.0, 'Line type': 'Straight type'}
                for i in range(2)
            ],
        }
    )
    return before, after


def test_geometry_delta_does_not_invent_creation_to_child_index_equivalence():
    before, after = states()
    result = creation_delta(before, after, POINTS, False, 0)
    assert result['matched'] is True
    assert result['observation']['observed_child_index'] == 1
    assert result['observation']['native_return'] == 0
    assert result['observation']['native_child_address_verified'] is False


def test_count_growth_without_correct_geometry_fails():
    before, after = states()
    after['Pattern InputInformation'][0]['Children Information'][2]['PointList'][1][
        'Point positionX'
    ] = 21.0
    result = creation_delta(before, after, POINTS, False, 1)
    assert result['matched'] is False and result['changed'] is True


def test_collateral_outer_geometry_change_fails():
    before, after = states()
    after['Pattern InputInformation'][0]['LineList'] = ['unexpected outer change']
    result = creation_delta(before, after, POINTS, False, 1)
    assert result['matched'] is False
    assert result['observation']['existing_geometry_preserved'] is False


def test_returned_type_metadata_never_reads_native_instance_properties():
    class CloApiInternalShape:
        @property
        def points(self):
            raise AssertionError('Instance property must not execute')

        def __dir__(self):
            raise AssertionError('Dynamic enumeration must not execute')

    value = object.__new__(CloApiInternalShape)
    result = returned_type_metadata([value])
    assert result['instance_fields_read'] is False and result['constructors_called'] is False
    assert result['types'][0]['members'][0]['name'] == 'points'


def test_plugin_rejects_changed_geometry_before_internal_creation(monkeypatch):
    import importlib.util
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    import pytest

    from marvd_mcp.shared.codec import digest

    spec = importlib.util.spec_from_file_location(
        'marvd_mcp.internal_guard_test',
        Path(__file__).resolve().parents[1] / 'plugin/marvd_mcp_v3.py',
    )
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    monkeypatch.setitem(
        sys.modules,
        'pattern_api',
        SimpleNamespace(GetPatternInputInformation=lambda index: 'changed'),
    )
    helpers = {
        '_scene_snapshot': lambda: {'project_path': 'D:/fixture.zprj'},
        '_workflow': lambda name, args: [{'index': 0, 'name': 'Front'}],
    }
    request = {
        'operation': {
            'capability_id': 'api.pattern_api.CreateInternalShapeWithPoints',
            'function': 'CreateInternalShapeWithPoints',
            'args': [0, [], False],
            'kwargs': {
                '__marvd_guard_v3': {
                    'project_path': 'D:/fixture.zprj',
                    'pattern': {'index': 0, 'name': 'Front'},
                    'pattern_input_sha256': digest('before'),
                }
            },
        }
    }
    with pytest.raises(ValueError, match='INTERNAL_SHAPE_GEOMETRY_STALE'):
        plugin._assert_execution_guard(request, {'effects': ['scene_write']}, helpers)


def test_reviewed_shape_properties_do_not_read_nested_line_values():
    class CloApiLine:
        @property
        def start(self):
            raise AssertionError('Line values are not approved yet')

    line = object.__new__(CloApiLine)

    class CloApiInternalShape:
        @property
        def name(self):
            return 'Observed'

        @property
        def lines(self):
            return [line]

        @property
        def intersections(self):
            raise AssertionError('Intersections are not approved yet')

    shape = object.__new__(CloApiInternalShape)
    result = approved_line_schema([shape])
    assert result['shapes'][0]['shape_name'] == 'Observed'
    assert result['shapes'][0]['line_count'] == 1
    assert result['shapes'][0]['line_types'][0]['members'][0]['name'] == 'start'
    assert result['line_instance_fields_read'] is False


def test_line_records_preserve_unknown_endpoint_without_reading_its_properties():
    class UnqualifiedPoint:
        @property
        def x(self):
            raise AssertionError('Unknown endpoint property must not execute')

    endpoint = object.__new__(UnqualifiedPoint)

    class CloApiLine:
        @property
        def lineNumber(self):
            return 7

        @property
        def start(self):
            return endpoint

        @property
        def end(self):
            return (65.0, 90.0)

    line = object.__new__(CloApiLine)

    class CloApiInternalShape:
        @property
        def name(self):
            return 'InternalShape_0'

        @property
        def lines(self):
            return [line]

        @property
        def intersections(self):
            raise AssertionError('Intersection property is not approved')

    result = approved_internal_records([object.__new__(CloApiInternalShape)])
    row = result['records'][0]['lines'][0]
    assert row['lineNumber'] == {'kind': 'scalar', 'value': 7}
    assert (
        row['start']['kind'] == 'opaque_metadata' and row['start']['instance_fields_read'] is False
    )
    assert row['end']['value'] == [65.0, 90.0]
    assert result['endpoint_interpretation_verified'] is False


def test_observed_native_point_reads_only_xy_without_assigning_units():
    from marvd_mcp.shared.internal_shape import _observed_field

    class CloApiPoint:
        @property
        def x(self):
            return 20.0

        @property
        def y(self):
            return 30.0

        @property
        def unrelated(self):
            raise AssertionError('Unqualified property must not execute')

    result = _observed_field(object.__new__(CloApiPoint))
    assert result['kind'] == 'point2d' and result['value'] == [20.0, 30.0]
    assert result['unit_interpretation_verified'] is False
