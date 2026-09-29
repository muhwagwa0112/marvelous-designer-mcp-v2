"""Signed file/receipt boundaries using real v4 stores; SDK effects are scripted."""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_full_completion_fixture_resume import prepared_save
from test_ipc_v4 import SECRET, scripted_result
from test_no_entry_settlement import RefusalHarness

from marvd_mcp.atomic import atomic_write_json, sha256_file
from marvd_mcp.broker.checkpoint_authority import persist_envelope
from marvd_mcp.broker.worker import classify_job_result, record_created_fixture
from marvd_mcp.bundle import compute_server_bundle_digest
from marvd_mcp.fabric_checkpoint import REQUIRED_BINDINGS
from marvd_mcp.shared.protocol import signed
from marvd_mcp.workflows.fixture_stages import FixtureStages


def setup(tmp_path):
    h = RefusalHarness(tmp_path)
    checksum = compute_server_bundle_digest()
    bridge = SimpleNamespace(
        root=tmp_path,
        secret=SECRET,
        database=h.database,
        verify_authority_root=lambda: Path(h.authority),
        job_context={'job_id': h.job_id, 'broker_instance_id': h.broker_id, 'broker_epoch': 1},
        server_bundle_sha256=checksum,
        config={'server_bundle_sha256': checksum},
        config_sha256='c' * 64,
        deployment={'bundle_id': 'b' * 64},
        manifest={},
        bindings={name: {} for name in REQUIRED_BINDINGS},
        output_roots=[tmp_path],
    )
    session = SimpleNamespace(
        instance=h.identity, bridge=bridge, document_id='fixture-document', document_generation=3
    )
    stages = FixtureStages(session, {'recipe': 'offline'}, str(uuid4()))
    source = tmp_path / 'saved.zprj'
    source.write_bytes(b'scripted saved bytes')
    ref = {'path': str(source), 'sha256': sha256_file(source), 'size': source.stat().st_size}
    request = h.request()
    request['operation'] = {
        'kind': 'workflow',
        'capability_id': 'workflow.save_project',
        'module': None,
        'function': None,
        'workflow': 'save_project',
        'args': [],
        'kwargs': {'path': str(source)},
    }
    request = signed(request, SECRET)

    def save(rid, budget):
        with h.port.claim(rid) as claimed:
            h.port.write_receipt(
                claimed,
                {
                    **scripted_result(rid),
                    'artifacts': [
                        {
                            'path': ref['path'],
                            'sha256': ref['sha256'],
                            'verification_level': 'presence',
                        }
                    ],
                },
            )

    h.client.trigger = save
    saved = h.publish(request, fence_fields={'job_id': h.job_id})
    catalog_dir = tmp_path / 'catalog'
    catalog_dir.mkdir()
    catalog = {'schema_version': 1, 'complete': True, 'entries': [], 'directory': str(catalog_dir)}
    atomic_write_json(catalog_dir / 'capture.json', catalog)
    checkpoint_ref = persist_envelope(
        Path(h.authority) / 'fixture-checkpoints',
        'fixture_checkpoint_registered_before_mutation',
        {'checkpoint': ref, 'instance': h.identity.to_dict()},
        SECRET,
    )
    record = {
        'artifact': ref,
        'fabric_assets': [],
        'fabric_checkpoint': catalog,
        'checkpoint': ref,
        'checkpoint_registration': checkpoint_ref,
        'save_result': {'valid': True, 'result': saved},
    }
    return h, session, stages, record


def setup_saved(tmp_path):
    """Arrange a valid SAVED boundary; keep primitive-only fixtures unchanged."""
    case = prepared_save(tmp_path)
    return case.h, case.session, case.stages, case.record


def test_saved_file_recovers_missing_index_without_native(tmp_path, monkeypatch):
    import marvd_mcp.workflows.fixture_stages as module

    h, session, stages, record = setup_saved(tmp_path)
    original = module.atomic_write_json
    monkeypatch.setattr(
        module, 'atomic_write_json', lambda *a: (_ for _ in ()).throw(OSError('index crash'))
    )
    with pytest.raises(OSError):
        stages.complete('SAVED', record)
    before = list(h.native_calls)
    monkeypatch.setattr(module, 'atomic_write_json', original)
    restarted = FixtureStages(session, stages.recipe, stages.execution_id)
    ref = restarted.existing('SAVED')
    assert ref and (restarted.root / 'SAVED.index.json').exists()
    assert restarted.complete('SAVED', record) == ref
    assert restarted.load(ref)['fixture_complete'] is False and h.native_calls == before


@pytest.mark.parametrize('changed', ['bytes', 'signature', 'instance', 'candidate', 'path'])
def test_changed_boundary_refuses_before_native(tmp_path, changed):
    h, session, stages, record = setup_saved(tmp_path)
    ref = stages.complete('SAVED', record)
    if changed == 'bytes':
        Path(record['artifact']['path']).write_bytes(b'changed')
    elif changed == 'signature':
        Path(ref['path']).write_bytes(b'{}')
    elif changed == 'instance':
        from marvd_mcp.shared.protocol import InstanceIdentity

        session.instance = InstanceIdentity(
            h.identity.pid,
            h.identity.process_created_at,
            h.identity.executable_identity,
            str(uuid4()),
        )
    elif changed == 'candidate':
        session.bridge.bindings['changed'] = {}
    else:
        ref = {**ref, 'path': str(tmp_path / 'outside.json')}
    with pytest.raises((ValueError, OSError)):
        stages.load(ref)
    assert h.native_calls == []


def test_file_presence_without_signed_save_is_not_saved(tmp_path):
    h, _, stages, record = setup_saved(tmp_path)
    record['save_result']['result'] = {'request_id': str(uuid4())}
    with pytest.raises((LookupError, ValueError)):
        stages.complete('SAVED', record)
    assert stages.existing('SAVED') is None


def test_original_primitive_receipt_survives_observer_restart(tmp_path):
    h, session, stages, _ = setup(tmp_path)
    operation = {
        'kind': 'api',
        'capability_id': 'api.fabric_api.AddFabric',
        'module': 'fabric_api',
        'function': 'AddFabric',
        'workflow': None,
        'args': ['asset.zfab'],
        'kwargs': {},
    }
    request = signed({**h.request(), 'operation': operation}, SECRET)
    key = (stages.execution_id, 'RESTORED', 'a' * 64, 'AddFabric', 0)
    with stages.primitive(key, operation) as cached:
        assert cached is None
        session._fixture_request_anchor(request)
        first = h.publish(request, fence_fields={'job_id': h.job_id})
    restarted = FixtureStages(session, stages.recipe, stages.execution_id)
    with restarted.primitive(key, operation) as cached:
        assert cached['request_id'] == first['request_id']
    assert len([e for e in h.execution.events(request['request_id']) if e['kind'] == 'issued']) == 1
    with (
        pytest.raises(ValueError, match='PRIMITIVE_CHANGED'),
        restarted.primitive(key, {**operation, 'args': ['different.zfab']}),
    ):
        pass


def test_entered_unknown_primitive_never_replays(tmp_path):
    h, session, stages, _ = setup(tmp_path)
    operation = h.request()['operation']
    request = signed({**h.request(), 'operation': operation}, SECRET)
    key = (stages.execution_id, 'RESTORED', 'a' * 64, 'AddFabric', 0)

    def enter(rid, budget):
        with h.port.claim(rid):
            pass

    h.client.trigger = enter
    with stages.primitive(key, operation):
        session._fixture_request_anchor(request)
        h.publish(request, timeout=0.1, fence_fields={'job_id': h.job_id})
    with pytest.raises(ValueError, match='UNCERTAIN'), stages.primitive(key, operation):
        pytest.fail('must not admit a replay')


def test_phase_completion_cannot_register_whole_fixture(tmp_path):
    result = {
        'status': 'ok',
        'phase_completed': 'SAVED',
        'fixture_complete': False,
        'native_started': True,
        'postcondition_state': 'passed',
        'effect_state': 'applied',
        'fixture': {'action': 'create'},
    }
    assert classify_job_result(result, mutation=True)['state'] == 'completed'
    assert (
        record_created_fixture(
            kind='qualification.fixture', request={}, result=result, root=tmp_path
        )['status']
        == 'not_registered'
    )
