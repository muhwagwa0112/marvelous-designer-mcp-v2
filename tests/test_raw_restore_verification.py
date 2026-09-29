"""Verification-only saved alias correction over real signed stored histories."""

import hashlib
import json
from pathlib import Path

import pytest
import test_fixture_checkpoint_recovery
import test_fixture_final_raw_phase
import test_fixture_recovery_cancel
import test_recovery_second_cancel
from test_fixture_final_raw_phase import final_args, install_scripted_native

from marvd_mcp.broker import fixture_recovery as recovery
from marvd_mcp.broker import raw_restore_verification as verifier
from marvd_mcp.broker.checkpoint_authority import authenticated_history
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.shared.codec import NativeCodec  # noqa: F401 - re-exported

# Shared pytest fixtures, registered in this module under their own names.
sample = test_fixture_checkpoint_recovery.sample
final_case = test_fixture_final_raw_phase.final_case
pending = test_fixture_recovery_cancel.pending
second = test_recovery_second_cancel.second

pytestmark = pytest.mark.parametrize('sample', [{'raw': True, 'saved_alias': True}], indirect=True)


def expected(s):
    return verifier.saved_alias_expectation(
        authenticated_history(s.h.client),
        checkpoint_request_id=s.cp['result']['request_id'],
        original_job_id=s.h.job_id,
    )


def test_saved_alias_includes_exact_project_name_from_signed_post_save_scene(sample):
    s = sample
    s.mutate()
    e = expected(s)
    assert e['scene']['project_name'] == Path(s.cp['path']).stem
    actual = {**e['scene'], 'project_path': s.cp['path'].replace('\\', '/')}
    assert all(verifier.compare_saved_alias(e, actual, s.info).values())


@pytest.mark.parametrize('change', ['name', 'scene', 'material'])
def test_wrong_saved_name_scene_or_material_is_not_ignored(sample, change):
    s = sample
    s.mutate()
    e = expected(s)
    scene = dict(e['scene'])
    info = dict(s.info)
    if change == 'name':
        scene['project_name'] = 'Untitled_MD'
    elif change == 'scene':
        scene['pattern_count'] = 1
    else:
        info['rollWidth'] = 45.0
    assert not all(verifier.compare_saved_alias(e, scene, info).values())


def test_original_post_save_scene_signature_drift_refuses(sample):
    s = sample
    s.mutate()
    history = authenticated_history(s.h.client)
    alias = next(
        r
        for r in history
        if r['command']['operation']['capability_id'] == 'workflow.scene_info'
        and returned(r['receipt']['operation_result']).get('project_name')
        == Path(s.cp['path']).stem
    )
    s.h.mutate_receipt(
        alias['receipt']['request_id'], lambda r: r.update(signature='0' * 64), resign=False
    )
    with pytest.raises(ValueError, match='SIGNATURE'):
        expected(s)


def build_recorded_restoration(s):
    h = s.h
    install_scripted_native(s)
    send = s.send

    def tracked_send(cap, value, *a, **kw):
        if kw.get('job_id'):
            kw['generation'] = s.session.document_generation
        if cap == 'api.import_api.ImportZprjW':
            value = {'native_return': True, 'postcondition': {'active_path': s.cp['path']}}
            kw['kwargs'] = {'__marvd_guard_v3': {'project_path': s.cp['path']}}
        return send(cap, value, *a, **kw)

    s.send = tracked_send
    original_inspect = s.session.inspect
    catalog_seen = []

    def inspect_with_catalog():
        if not catalog_seen:
            s.send(
                'workflow.runtime_manifest',
                {
                    'md_build': 'test',
                    'python_abi': 'test',
                    'plugin_hash': 'test',
                    'modules': {},
                    'option_types': [],
                },
                job_id=s.bridge.job_context['job_id'],
            )
            catalog_seen.append(True)
        return original_inspect()

    s.session.inspect = inspect_with_catalog
    s.session.read = lambda name: returned(
        s.send(
            'workflow.scene_info',
            {
                'project_path': s.cp['path'],
                'project_name': Path(s.cp['path']).stem,
                'version': None,
                'pattern_count': 0,
                'fabric_count': 1,
            },
            job_id=s.bridge.job_context['job_id'],
        )
    )

    def accept_project_path(result):
        s.session.read('scene_info')
        return s.cp['path']

    s.session._accept_native_project_path = accept_project_path

    def transition(*a, **kw):
        s.session.document_generation += 1
        with h.store.connect() as db:
            db.execute(
                'UPDATE document_sessions SET generation=?', (s.session.document_generation,)
            )

    s.session.record_document_transition = transition
    with pytest.raises(ValueError, match='RAW_RECOVERY_OBSERVATION_MISMATCH'):
        recovery.recover_final_raw_fixture_checkpoint(**final_args(s))
    marker = next(
        e for e in h.ownership.events(h.identity.key) if e['kind'] == 'raw_checkpoint_final_started'
    )
    final_id = marker['detail']['new_job_id']

    def host_ref(kind):
        paths = [
            p
            for p in (h.store.root / 'fixture-recovery').glob('*.json')
            if json.loads(p.read_bytes())['kind'] == kind
        ]
        assert len(paths) == 1
        raw = paths[0].read_bytes()
        return {'path': str(paths[0]), 'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}

    before = (
        h.store.status(final_id),
        h.ownership.state(h.identity.key),
        h.execution.events(s.second_id),
    )
    s.session.call = lambda *a, **kw: pytest.fail('verification must not call SDK')
    result = verifier.verify_recorded_raw_restoration(
        session=s.session,
        client=h.client,
        ownership=h.ownership,
        final_job_id=final_id,
        readback_ref=host_ref('fixture_restore_readback'),
        authority_ref=host_ref('new_fixture_restore_authority'),
        second_cancellation_ref=s.second_ref,
    )
    assert (
        result['status'] == 'verified_observed_restoration'
        and result['raw_comparison']['scene_matches'] is True
    )
    assert (
        result['normal_close_authorized'] is False
        and result['source_hash_evidence']['native_import_attested_content_hash'] is False
    )
    assert result['sdk_calls'] == result['db_writes'] == 0
    assert (
        h.store.status(final_id),
        h.ownership.state(h.identity.key),
        h.execution.events(s.second_id),
    ) == before

    s.verification_result = result
    s.verification_inputs = dict(
        final_job_id=final_id,
        readback_ref=host_ref('fixture_restore_readback'),
        authority_ref=host_ref('new_fixture_restore_authority'),
        second_cancellation_ref=s.second_ref,
    )
    return s


def test_new_verification_authenticates_completed_import_without_rerun_or_job_rewrite(final_case):
    build_recorded_restoration(final_case)
