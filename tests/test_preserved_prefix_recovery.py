"""Real NativeSession checkpoint/catalog/restore algorithms with signed sandbox SDK returns."""

import hashlib
import json
import zipfile
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_fixture_checkpoint_recovery
import test_prefix_material_observation
import test_registered_prefix_recovery
from test_prefix_material_observation import observe

from marvd_mcp.broker import preserved_prefix_recovery as preserve
from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.scene import collect_snapshot

# Shared pytest fixtures, registered in this module under their own names.
sample = test_fixture_checkpoint_recovery.sample
ready = test_prefix_material_observation.ready
pending = test_registered_prefix_recovery.pending


@pytest.fixture
def state(tmp_path, monkeypatch):
    import test_registered_recovery

    original_sample = sample.__wrapped__

    def actual_source(tmp, mp, request):
        return original_sample(
            tmp,
            mp,
            SimpleNamespace(param={**request.param, 'owned_output': True, 'source_manifest': True}),
        )

    monkeypatch.setattr(
        test_registered_recovery, 'sample', SimpleNamespace(__wrapped__=actual_source)
    )
    s = pending.__wrapped__(tmp_path, monkeypatch)
    s = ready.__wrapped__(s, monkeypatch)
    observation = observe(s)
    s.observation_ref = observation['observation_ref']
    s.calls = []
    s.mode = None
    s.current_info = deepcopy(s.values[3])
    s.active_path = s.cp['path']
    s.session._active_path = s.active_path
    s.session._path_observed = True
    s.session.original_path = s.active_path
    s.session.topology_epoch = 0
    s.session.recovery_required = False
    s.current_fabrics = [{**r, 'field_errors': {}} for r in s.current_fabrics]
    runtime = {
        'md_build': 'test',
        'python_abi': 'test',
        'plugin_hash': 'test',
        'modules': {},
        'option_types': [],
    }

    def scene():
        return {
            'project_name': Path(s.active_path).stem,
            'project_path': s.active_path,
            'version': None,
            'pattern_count': len(s.current_patterns),
            'fabric_count': len(s.current_fabrics),
        }

    def call(op, **kw):
        cap = op['capability_id']
        s.calls.append(cap)
        effect = 'none'
        post = 'not_applicable'
        artifacts = []
        if cap == 'workflow.runtime_manifest':
            value = runtime
        elif cap == 'workflow.scene_info':
            value = scene()
        elif cap == 'workflow.list_patterns':
            value = deepcopy(s.current_patterns)
        elif cap == 'workflow.list_fabrics':
            value = deepcopy(s.current_fabrics)
        elif cap == 'api.fabric_api.GetFabricInfo':
            value = deepcopy(s.current_info)
        elif cap == 'api.fabric_api.ExportZFabW':
            path = Path(op['args'][0])
            assert not path.exists()
            with zipfile.ZipFile(path, 'x') as z:
                z.writestr('0.fab', json.dumps(s.current_info))
            s.exported = path
            value = {'native_return': str(path)}
            effect = 'applied'
            post = 'passed'
            if s.mode == 'export_unverified':
                effect = 'none'
                post = 'not_applicable'
            artifacts = [
                {
                    'path': str(path),
                    'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                    'verification_level': 'presence',
                }
            ]
        elif cap == 'workflow.checkpoint':
            path = Path(op['kwargs']['path'])
            assert not path.exists() and path != Path(s.cp['path'])
            if s.mode == 'save_uncertain':
                value = None
                effect = 'unknown'
                post = 'not_checked'
            else:
                with zipfile.ZipFile(path, 'x') as z:
                    z.writestr('saved.xml', b'opaque saved current patterns and project')
                    z.writestr('saved.zpac', b'opaque scene payload')
                if s.mode == 'bad_crc':
                    path.write_bytes(b'not a container')
                s.active_path = str(path)
                value = {'native_return': str(path), 'postcondition': {'active_path': str(path)}}
                effect = 'applied'
                post = 'passed'
                artifacts = [
                    {
                        'path': str(path),
                        'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                        'verification_level': 'presence',
                    }
                ]
                if s.mode == 'tamper_asset':
                    s.exported.write_bytes(b'changed after receipt')
                if s.mode == 'save_drift':
                    s.current_patterns[0]['name'] = 'user changed during backup'
        elif cap == 'api.import_api.ImportZprjW':
            assert (
                s.session._restore_authorized == s.bridge.restore_grant['grant_id']
                and op['args'][0] == s.cp['path']
            )
            s.current_patterns = []
            s.current_fabrics = [{**r, 'field_errors': {}} for r in s.fabrics]
            s.current_info = deepcopy(s.info)
            s.active_path = s.cp['path']
            value = {'native_return': True, 'postcondition': {'active_path': s.active_path}}
            effect = 'applied'
            post = 'passed'
        else:
            raise AssertionError(cap)
        return s.send(
            cap,
            value,
            op['args'],
            kwargs=op['kwargs'],
            effect=effect,
            post=post,
            artifacts=artifacts,
            job_id=s.bridge.job_context['job_id'],
            generation=s.session.document_generation,
        )

    s.session.call = call

    def read(name):
        return returned(call(s.session.operation(name)))

    s.session.read = read

    def inspect():
        read('runtime_manifest')
        read('scene_info')
        patterns = read('list_patterns')
        fabrics = read('list_fabrics')
        value = collect_snapshot(
            document_id=s.session.document_id,
            instance=s.session.instance.to_dict(),
            runtime_fingerprint=runtime_fingerprint(runtime),
            read=lambda name: patterns if name == 'list_patterns' else fabrics,
            observed_at='sandbox_native',
            source=s.session,
        ).value
        value['document_observation'] = {'document_generation': s.session.document_generation}
        return SimpleNamespace(value=value)

    s.session.inspect = inspect

    def transition(kind, **kw):
        if kind != 'save_as':
            s.session.document_generation += 1
            s.session.topology_epoch += 1
        s.session._active_path = kw['observed_path']
        s.session._path_observed = True
        with s.h.store.connect() as db:
            db.execute(
                'UPDATE document_sessions SET generation=?', (s.session.document_generation,)
            )
        return {'generation': s.session.document_generation, 'kind': kind}

    s.session.record_document_transition = transition
    s.args = dict(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        registration_ref=s.registration,
        host_control_ref=s.control,
        observation_ref=s.observation_ref,
    )
    s.oldjob = s.h.store.status(s.h.job_id)
    s.oldcp = Path(s.cp['path']).read_bytes()
    return s


def test_native_backup_before_original_restore_retains_material_mismatch(state):
    s = state
    result = preserve.preserve_and_restore_registered_prefix(**s.args)
    assert result['status'] == 'original_observables_restored_interrupted_artifacts_preserved'
    assert (
        result['original_material_comparison']['equal'] is False
        and result['material_untampered_claimed'] is False
    )
    assert (
        not result['backup_reopen_verified']
        and result['restore_verification']['comparison']['matches']
    )
    assert (
        s.calls.index('api.fabric_api.ExportZFabW')
        < s.calls.index('workflow.checkpoint')
        < s.calls.index('api.import_api.ImportZprjW')
    )
    assert s.calls.count('api.import_api.ImportZprjW') == 1
    for ref in result['preservation_artifact_refs']:
        assert preserve._ref(ref['path']) == ref
    assert s.h.store.status(s.h.job_id) == s.oldjob and Path(s.cp['path']).read_bytes() == s.oldcp
    assert s.h.ownership.state(s.h.identity.key)['document_trust'] == 'unknown'
    value = json.loads(Path(result['preservation_ref']['path']).read_bytes())['value'][
        'preservation'
    ]
    assert value['complete'] and value['structure']['project']['structure'] == 'passed'
    assert (
        value['structure']['project']['reference_state'] == 'unavailable'
        and not value['structure']['external_texture_closure_verified']
    )


@pytest.mark.parametrize(
    'mode', ['save_uncertain', 'tamper_asset', 'bad_crc', 'save_drift', 'export_unverified']
)
def test_backup_failure_stops_before_original_import_and_keeps_files(state, mode):
    s = state
    s.mode = mode
    with pytest.raises(ValueError):
        preserve.preserve_and_restore_registered_prefix(**s.args)
    assert (
        'api.import_api.ImportZprjW' not in s.calls and Path(s.cp['path']).read_bytes() == s.oldcp
    )
    assert s.h.store.status(s.h.job_id) == s.oldjob and s.exported.exists()
    assert any((s.h.store.root / 'preserved-prefix-recovery').glob('*.json'))


def test_foreign_observed_scope_stops_before_backup(state):
    s = state
    s.current_patterns[0]['name'] = 'foreign pattern'
    with pytest.raises(ValueError, match='OBSERVED_SCOPE_CHANGED'):
        preserve.preserve_and_restore_registered_prefix(**s.args)
    assert (
        'workflow.checkpoint' not in s.calls
        and 'api.fabric_api.ExportZFabW' not in s.calls
        and 'api.import_api.ImportZprjW' not in s.calls
    )
    assert s.h.store.status(s.h.job_id) == s.oldjob


def test_preservation_operator_refuses_import_before_checkpoint_and_original_writes(state):
    import sys

    import marvd_mcp
    from marvd_mcp.native_runtime import NativeSession
    from scripts.registered_recovery_operator import build_preserved_prefix_guards

    s = state
    phase = {'name': 'preserve_restore_prefix'}
    audit, profile, meta = build_preserved_prefix_guards(
        **s.args,
        request_id=s.pending,
        phase=phase,
        expected_python=sys.executable,
        expected_package_root=Path(marvd_mcp.__file__).parent,
    )
    with pytest.raises(ValueError, match='ONLY_ORIGINAL_RESTORE'):
        profile(
            SimpleNamespace(f_code=NativeSession.restore.__code__, f_locals={'checkpoint': s.cp}),
            'call',
            None,
        )
    with pytest.raises(ValueError, match='WRITE_FORBIDDEN'):
        audit('open', (s.cp['path'], 'w', 1))
    profile(SimpleNamespace(f_code=NativeSession.checkpoint.__code__, f_locals={}), 'call', None)
    with pytest.raises(ValueError, match='CHECKPOINT_REPLAY'):
        profile(
            SimpleNamespace(f_code=NativeSession.checkpoint.__code__, f_locals={}), 'call', None
        )
    with pytest.raises(RuntimeError, match='UNPLANNED_SDK'):
        profile(
            SimpleNamespace(
                f_code=NativeSession.call.__code__,
                f_locals={'operation': {'capability_id': 'api.fabric_api.ReplaceFabric'}},
            ),
            'call',
            None,
        )
    assert not meta['backup_reopen_allowed']
