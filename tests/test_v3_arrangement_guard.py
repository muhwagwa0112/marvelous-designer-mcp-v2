"""Consequential stale-target and incorrect native selection boundaries."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp.shared.codec import digest


def test_arrangement_catalog_change_blocks_and_wrong_selection_does_not_pass(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        'marvd_mcp.arrangement_guard_test',
        Path(__file__).resolve().parents[1] / 'plugin/marvd_mcp_v3.py',
    )
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    point = {
        'ArrangementIndex': '59',
        'ArrangementName': 'Body_Front_Center_1',
        'ArrangementOffsetX': '50',
        'ArrangementOffsetY': '90',
        'ArrangementOffsetZ': '50',
        'ArrangementOrientation': '180',
        'ArrangementType': 'Curved',
    }
    catalog = [point]
    state = {k: v for k, v in point.items() if k != 'ArrangementIndex'}
    state['ArrangementName'] = 'Arrangement Point'
    guard = {
        'project_path': 'D:/fixture.zprj',
        'pattern': {'index': 0, 'name': 'Front'},
        'arrangement': {
            'index': 59,
            'name': point['ArrangementName'],
            'catalog_sha256': digest(catalog),
            'pattern_before_sha256': digest(state),
        },
    }
    native = SimpleNamespace(
        GetArrangementList=lambda: catalog,
        GetArrangementOfPattern=lambda index: dict(state),
        GetPatternCount=lambda: 2,
    )
    monkeypatch.setitem(sys.modules, 'pattern_api', native)
    operation = {
        'kind': 'api',
        'capability_id': 'api.pattern_api.SetArrangement',
        'module': 'pattern_api',
        'function': 'SetArrangement',
        'workflow': None,
        'args': [0, 59],
        'kwargs': {'__marvd_guard_v3': guard},
    }
    helpers = {
        '_scene_snapshot': lambda: {'project_path': 'D:/fixture.zprj'},
        '_workflow': lambda name, values: [{'index': 0, 'name': 'Front'}],
    }
    binding = {
        'effects': ['scene_read', 'scene_write'],
        'required_postconditions': ['arrangement_selection_observed'],
    }
    point['ArrangementOffsetZ'] = '80'
    with pytest.raises(ValueError, match='ARRANGEMENT_TARGET_STALE'):
        plugin._assert_execution_guard({'operation': operation}, binding, helpers)
    point['ArrangementOffsetZ'] = '50'
    plugin._assert_execution_guard({'operation': operation}, binding, helpers)
    reader = plugin._prepare_postcondition(operation, binding, {}, execution_guard=guard)
    state['ArrangementName'] = 'Wrong Native Selection'
    assert reader(None)['matched'] is False
