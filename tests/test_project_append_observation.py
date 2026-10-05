"""Scripted SDK readback cases; no MD calls or native geometry claims."""

import sys
from types import SimpleNamespace

import pytest
import test_candidate_profile_v4

from marvd_mcp.adapters.project import compile_open_project

# Shared pytest fixture, registered in this module under its own name.
plugin = test_candidate_profile_v4.plugin


@pytest.fixture
def append_case(tmp_path, monkeypatch):
    source = tmp_path / 'garment.zprj'
    source.write_bytes(b'scripted project')
    state = {'path': str(tmp_path / 'current.zprj'), 'patterns': 0, 'avatars': 0}
    for name, module in {
        'utility_api': SimpleNamespace(GetProjectFilePathW=lambda: state['path']),
        'pattern_api': SimpleNamespace(GetPatternCount=lambda: state['patterns']),
        'export_api': SimpleNamespace(GetAvatarCount=lambda: state['avatars']),
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    operation = compile_open_project(str(source))
    operation['args'][1]['fields'].update(
        bAppend=True,
        bLoadAvatar=False,
        bLoadSceneAndProps=False,
        bLoadRenderProperties=False,
        bLoadCustomView=False,
        translationValueZ=-145.0,
    )
    return operation, state


def observer(plugin, operation):
    return plugin._prepare_postcondition(
        operation, {'postcondition_adapter': 'project_path_matches'}, {}
    )


def test_append_preserves_active_path_without_claiming_translation(plugin, append_case):
    operation, state = append_case
    readback = observer(plugin, operation)
    state['patterns'] = 2
    result = readback(True)
    assert result['matched'] is True
    assert result['observation']['active_path'] != operation['args'][0]
    assert result['observation']['translation_verified'] is False
    assert result['observation']['geometry_verified'] is False


@pytest.mark.parametrize(
    'change,returned',
    [
        ({'patterns': 0}, True),
        ({'patterns': 2, 'avatars': 1}, True),
        ({'patterns': 2, 'path': 'wrong.zprj'}, True),
        ({'patterns': 2}, False),
    ],
)
def test_append_rejects_missing_or_wrong_effect(plugin, append_case, change, returned):
    operation, state = append_case
    readback = observer(plugin, operation)
    state.update(change)
    assert readback(returned)['matched'] is False


def test_append_refuses_existing_geometry_before_native_entry(plugin, append_case):
    operation, state = append_case
    state['patterns'] = 1
    with pytest.raises(ValueError, match='PROJECT_APPEND_REQUIRES_EMPTY_GEOMETRY'):
        observer(plugin, operation)


def test_append_refuses_unobserved_avatar_merge(plugin, append_case):
    operation, _ = append_case
    operation['args'][1]['fields']['bLoadAvatar'] = True
    with pytest.raises(ValueError, match='PROJECT_APPEND_SCOPE_UNQUALIFIED'):
        observer(plugin, operation)


def test_replace_still_requires_source_to_become_active(plugin, append_case):
    operation, state = append_case
    operation['args'][1]['fields']['bAppend'] = False
    readback = observer(plugin, operation)
    assert readback(True)['matched'] is False
    state['path'] = operation['args'][0]
    assert readback(True)['matched'] is True
