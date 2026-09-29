"""Real temporary file readbacks; no SDK calls, signing claims or installations."""

import hashlib
import uuid

import pytest
import test_candidate_profile_v4

from marvd_mcp.policy.fixture_refs import verify_fixture_source
from marvd_mcp.shared.codec import NativeCodec

# Shared pytest fixtures, registered in this module under their own names.
plugin = test_candidate_profile_v4.plugin


def setup_export(plugin, tmp_path, module='fabric_api', function='ExportZFabW'):
    path = tmp_path / 'export.bin'
    operation = {
        'kind': 'api',
        'module': module,
        'function': function,
        'workflow': None,
        'capability_id': 'api.' + module + '.' + function,
        'args': [str(path), 0] if module == 'fabric_api' else [str(path)],
        'kwargs': {},
    }
    binding = {
        'required_postconditions': ['artifact_presence'],
        'return_rule': 'NonEmptyPath',
        'effects': ['scene_read', 'file_write'],
    }
    readback = plugin._prepare_postcondition(
        operation, binding, {'artifact_roots': [str(tmp_path)]}
    )
    return path, operation, binding, readback


@pytest.mark.parametrize(
    'module,function',
    [
        ('fabric_api', 'ExportZFabW'),
        *[
            ('export_api', name)
            for name in ('ExportOBJW', 'ExportFBXW', 'ExportUSDW', 'ExportAlembicW', 'ExportZPrjW')
        ],
    ],
)
def test_allowed_export_branch_captures_exact_file_hash_at_presence_level(
    plugin, tmp_path, module, function
):
    path, _, _, observe = setup_export(plugin, tmp_path, module, function)
    data = b'actual temporary bytes\x00\xff'
    path.write_bytes(data)
    result = observe(str(path))
    assert result['matched']
    assert result['artifacts'] == [
        {
            'path': str(path),
            'verification_level': 'presence',
            'sha256': hashlib.sha256(data).hexdigest(),
        }
    ]
    assert result['observation']['dependency_closure_verified'] is False
    assert result['observation']['verification_level'] == 'presence'


def test_all_returned_dependency_files_hashed_without_claiming_closure(plugin, tmp_path):
    path, _, _, observe = setup_export(plugin, tmp_path, 'export_api', 'ExportOBJW')
    texture = tmp_path / 'texture.bin'
    path.write_bytes(b'obj')
    texture.write_bytes(b'texture')
    result = observe([str(path), [str(texture)]])
    assert {a['path']: a['sha256'] for a in result['artifacts']} == {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (path, texture)
    }
    assert not result['observation']['dependency_closure_verified']


def test_existing_fixture_verifier_rejects_changed_bytes_without_rewriting_receipt(
    plugin, tmp_path
):
    path, _, _, observe = setup_export(plugin, tmp_path)
    path.write_bytes(b'original')
    artifact = observe(str(path))['artifacts'][0]
    recorded_hash = artifact['sha256']
    assert (
        verify_fixture_source(tmp_path, canonical_path=str(path), sha256=recorded_hash)['status']
        == 'resolved'
    )
    path.write_bytes(b'tampered')
    verified = verify_fixture_source(tmp_path, canonical_path=str(path), sha256=recorded_hash)
    assert (
        verified['status'] == 'rejected'
        and 'FIXTURE_FILE_HASH_MISMATCH' in verified['reason_codes']
    )
    assert artifact['sha256'] == recorded_hash


@pytest.mark.parametrize('fault', ['missing', 'read_error', 'unstable'])
def test_failed_hash_readback_never_produces_success_or_none_hash(
    plugin, tmp_path, monkeypatch, fault
):
    path, operation, binding, observe = setup_export(plugin, tmp_path)
    if fault != 'missing':
        path.write_bytes(b'initial')
    original = plugin.file_digest
    if fault == 'read_error':

        def unreadable(value):
            raise OSError('controlled read error')

        monkeypatch.setattr(plugin, 'file_digest', unreadable)
    elif fault == 'unstable':

        def changing(value):
            checksum = original(value)
            value.write_bytes(value.read_bytes() + b'changed')
            return checksum

        monkeypatch.setattr(plugin, 'file_digest', changing)
    with pytest.raises((OSError, ValueError)):
        observe(str(path))
    # The same native-return evaluator preserves the API return but refuses completed effects.
    result = plugin._evaluate_call(
        {'request_id': str(uuid.uuid4()), 'operation': operation},
        binding,
        lambda: str(path),
        observe,
        NativeCodec(),
    )
    assert result['postcondition_state'] == 'unavailable'
    assert result['effect_state'] == 'unknown' and result['artifacts'] == []
