"""Consumer boundary regressions; real policy compilation, isolated installation I/O."""

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from scripts import install_background_bridge as installer
from scripts import prepare_final_policy as policy


def runtime():
    return json.loads(
        (
            Path(__file__).parent / 'fixtures/host-evidence/policy-preparation-probe-runtime.json'
        ).read_text(encoding='utf-8')
    )


@pytest.fixture
def installation(tmp_path, monkeypatch):
    executable = tmp_path / 'md.exe'
    executable.write_bytes(b'not executed')
    registration = tmp_path / 'plugins.json'
    registration.write_text('{"plugins": []}', encoding='utf-8')
    root = tmp_path / 'install'
    root.mkdir()
    (root / 'deployment.json').write_text('existing pointer', encoding='utf-8')
    monkeypatch.setattr(installer, '_protect_state', lambda path: True)
    monkeypatch.setattr(installer, 'load_or_create_secret', lambda path: None)
    monkeypatch.setattr(installer, 'build_native_bootstrap', lambda **kw: root / 'starter.json')

    def bundle(destination, **kw):
        return {
            'plugin_title': 'MarvD MCP Dispatcher v3',
            'wrapper_path': str(destination / 'candidate' / 'dispatch_v3.py'),
            'sidecar_path': str(kw['sidecar_path']),
        }

    monkeypatch.setattr(installer, 'install_plugin_bundle', bundle)
    calls = []

    def discover():
        calls.append(True)
        return {'consumers': {}, 'discovery_note': 'bounded test input'}

    monkeypatch.setattr(policy, '_consumers', discover)
    return dict(
        destination=root, executable=executable, registration=registration, qt_dependencies=tmp_path
    ), calls


@pytest.mark.parametrize(
    'provided',
    [
        None,
        {'consumers': {}},
        {'consumers': {'blender': {'state': 'missing', 'reason_code': 'BLENDER_TEST_MISSING'}}},
        {'consumers': {'openusd': {'state': 'missing', 'reason_code': 'USD_TEST_MISSING'}}},
    ],
)
def test_runtime_install_consumer_boundary(installation, provided):
    kw, calls = installation
    before = deepcopy(provided)
    result = installer.install(**kw, runtime=runtime(), consumers=provided)
    assert len(calls) == (1 if provided is None else 0)
    assert provided == before
    normalized = policy._normalize_consumers(provided)
    assert {'blender', 'openusd'} <= normalized['consumers'].keys()
    if provided:
        for name, row in provided['consumers'].items():
            assert normalized['consumers'][name] == row
    inventory = json.loads(
        (Path(result['deployment_path']).parent / 'policy-inventory.json').read_text()
    )
    reasons = {row.get('reason_code') for row in inventory['unresolved']}
    assert 'BLENDER_OR_FBX_INSPECTOR_UNAVAILABLE' in reasons
    assert 'OPENUSD_CONSUMER_UNAVAILABLE' in reasons
    assert inventory['native_executed_now'] is False
    if provided:
        for name, row in provided['consumers'].items():
            assert inventory['consumer_inputs']['consumers'][name] == row


def test_no_runtime_does_not_discover(installation):
    kw, calls = installation
    installer.install(**kw)
    assert calls == []


def test_native_build_failure_restores_registration(installation, monkeypatch):
    kw, _ = installation
    before = kw['registration'].read_bytes()

    def failed_build(**kwargs):
        raise RuntimeError('native build failed')

    monkeypatch.setattr(installer, 'build_native_bootstrap', failed_build)
    with pytest.raises(RuntimeError, match='native build failed'):
        installer.install(**kw)
    assert kw['registration'].read_bytes() == before
    assert (kw['destination'] / 'deployment.json').read_text() == 'existing pointer'


@pytest.mark.parametrize(
    'value', [None, [], 'bad', {}, {'consumers': []}, {'consumers': {'blender': None}}]
)
def test_cli_invalid_input_preserves_registration_and_pointer(installation, monkeypatch, value):
    kw, calls = installation
    path = kw['destination'].parent / 'consumers.json'
    path.write_text(json.dumps(value), encoding='utf-8')
    monkeypatch.setattr(
        sys,
        'argv',
        [
            'install',
            '--consumers',
            str(path),
            '--destination',
            str(kw['destination']),
            '--registration',
            str(kw['registration']),
        ],
    )
    before = kw['registration'].read_bytes()
    with pytest.raises(ValueError, match='CONSUMER_INPUT_INVALID'):
        installer.main()
    assert kw['registration'].read_bytes() == before
    assert (kw['destination'] / 'deployment.json').read_text() == 'existing pointer'
    assert calls == []
    assert not (kw['destination'] / 'deployments').exists()


def test_normalization_preserves_found_and_unknown_metadata():
    value = {
        'consumers': {
            'blender': {'state': 'found', 'executable': 'provided-path'},
            'custom': {'state': 'missing', 'reason_code': 'SPECIFIC'},
        },
        'metadata': {'probe': [1]},
    }
    before = deepcopy(value)
    result = policy._normalize_consumers(value)
    assert result['consumers']['blender'] == value['consumers']['blender']
    assert result['consumers']['custom'] == value['consumers']['custom']
    result['metadata']['probe'].append(2)
    assert value == before


def test_policy_none_is_missing_without_discovery(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, '_consumers', lambda: pytest.fail('compiler discovery forbidden'))
    compiled = policy.build_policy(runtime(), tmp_path, None)
    reasons = {row.get('reason_code') for row in compiled['inventory']['unresolved']}
    assert 'BLENDER_OR_FBX_INSPECTOR_UNAVAILABLE' in reasons
    assert 'OPENUSD_CONSUMER_UNAVAILABLE' in reasons
