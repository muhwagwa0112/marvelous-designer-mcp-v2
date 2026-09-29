"""Raw ZPRJ recovery does not use unsigned fabric assets and never supplements a failed reopen."""

from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_fixture_checkpoint_recovery
from test_fixture_checkpoint_recovery import args

from marvd_mcp.broker import fixture_recovery as recovery
from marvd_mcp.fabric_checkpoint import returned

# Shared pytest fixtures, registered in this module under their own names.
sample = test_fixture_checkpoint_recovery.sample

pytestmark = pytest.mark.parametrize('sample', [{'raw': True}], indirect=True)


def raw_args(s):
    return {k: v for k, v in args(s).items() if k != 'catalog_path'}


@pytest.mark.parametrize('change', [None, 'missing', 'extra', 'properties', 'scene'])
def test_raw_reopen_exact_observation_or_genuine_failure_without_assets(
    sample, monkeypatch, change
):
    s = sample
    h = s.h
    eid = s.catalog['entries'][0]['export_receipt']['request_id']
    h.mutate_receipt(
        eid,
        lambda r: (
            r['artifacts'][0].update(sha256=None),
            r['operation_result']['artifacts'][0].update(sha256=None),
        ),
    )
    s.mutate()
    with pytest.raises(ValueError, match='RECOVERY_SIGNED_FABRIC_DIGEST_UNAVAILABLE'):
        recovery.prepare_fixture_recovery(**args(s))
    # Even absence of the capture and zfab must not affect this separate raw-only path.
    Path(s.catalog['entries'][0]['path']).unlink()
    s.catpath.unlink()
    proof = recovery.prepare_raw_fixture_recovery(**raw_args(s))
    assert proof['checkpoint']['fabric_catalog'] is None
    assert proof['raw_checkpoint_only']['fabric_properties'] == s.info
    original = h.store.status(h.job_id)
    old = {p: p.read_bytes() for p in h.paths.receipts.glob('*.v4.json')}
    s.bridge._owner = ContextVar('owner', default=None)
    s.bridge.transactions = SimpleNamespace(owner=lambda instance: None)
    s.session.recovery_required = False
    calls = []
    state = {'restored': False}

    def catalog():
        if state['restored'] and change == 'missing':
            return []
        if state['restored'] and change == 'extra':
            return s.fabrics + [{'index': 1, 'name': 'unexpected'}]
        return s.fabrics

    def inspect():
        jid = s.bridge.job_context['job_id']
        rows = catalog()
        s.send('workflow.list_patterns', [], job_id=jid)
        s.send('workflow.list_fabrics', rows, job_id=jid)
        value = deepcopy(s.cp['snapshot'])
        value['fabrics'] = deepcopy(rows)
        value['fabrics_count'] = len(rows)
        for row in value['fabrics']:
            row['field_errors'] = {}
        value['document_observation'] = {'document_generation': s.session.document_generation}
        return SimpleNamespace(value=value)

    def call(op, **kwargs):
        cap = op['capability_id']
        calls.append(cap)
        jid = s.bridge.job_context['job_id']
        if cap == 'api.import_api.ImportZprjW':
            assert s.session._restore_authorized == s.bridge.restore_grant['grant_id']
            assert s.bridge.restore_grant['checkpoint_path'] == s.cp['path']
            state['restored'] = True
            return s.send(cap, True, op['args'], effect='applied', post='passed', job_id=jid)
        assert cap == 'api.fabric_api.GetFabricInfo'
        info = (
            {**s.info, 'rollWidth': 45.0}
            if state['restored'] and change == 'properties'
            else s.info
        )
        return s.send(cap, info, [0], job_id=jid)

    def read(workflow):
        assert workflow == 'scene_info'
        value = {'project_path': s.cp['path'], 'pattern_count': 0, 'fabric_count': 1}
        if change == 'scene':
            value['pattern_count'] = 2
        return returned(s.send('workflow.scene_info', value, job_id=s.bridge.job_context['job_id']))

    s.session.inspect = inspect
    s.session.call = call
    s.session.read = read
    s.session._accept_native_project_path = lambda result: s.cp['path']

    def transition(*a, **kw):
        s.session.document_generation += 1

    s.session.record_document_transition = transition
    if change is None:
        result = recovery.recover_raw_fixture_checkpoint(**raw_args(s))
        assert result['status'] == 'restored' and result['recovery_scope'] == 'raw_checkpoint_only'
        assert result['raw_comparison']['fabric_properties_match'] is True
        assert 'fabric_catalog' not in result['restore']
    else:
        with pytest.raises(
            ValueError, match='RECOVERY_RESTORED_SCENE_MISMATCH|RAW_RECOVERY_OBSERVATION_MISMATCH'
        ):
            recovery.recover_raw_fixture_checkpoint(**raw_args(s))
    assert calls.count('api.import_api.ImportZprjW') == 1
    assert set(calls) <= {'api.import_api.ImportZprjW', 'api.fabric_api.GetFabricInfo'}
    assert h.store.status(h.job_id) == original
    assert {p: p.read_bytes() for p in old} == old
    assert h.ownership.state(h.identity.key)['document_trust'] == 'recovery_required'


def test_raw_expected_info_must_be_original_authenticated_receipt(sample):
    s = sample
    s.mutate()
    rid = s.catalog['entries'][0]['information_receipt']['request_id']
    s.h.mutate_receipt(rid, lambda r: r.update(signature='0' * 64), resign=False)
    with pytest.raises(ValueError, match='SIGNATURE'):
        recovery.prepare_raw_fixture_recovery(**raw_args(s))
