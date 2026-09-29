"""Exactly one corrected-harness third phase; no new success for the old unknown outcomes."""

import hashlib
import json
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_fixture_checkpoint_recovery
import test_fixture_recovery_cancel
import test_recovery_second_cancel
from test_raw_fixture_checkpoint_recovery import raw_args
from test_recovery_second_cancel import cancel_second

from marvd_mcp.broker import fixture_recovery as recovery
from marvd_mcp.fabric_checkpoint import returned

# Shared pytest fixtures, registered in this module under their own names.
sample = test_fixture_checkpoint_recovery.sample
pending = test_fixture_recovery_cancel.pending
second = test_recovery_second_cancel.second

pytestmark = pytest.mark.parametrize('sample', [{'raw': True}], indirect=True)


@pytest.fixture
def final_case(second, tmp_path):
    s = second
    s.second_ref = cancel_second(s)['evidence_ref']

    def ref(path):
        raw = path.read_bytes()
        return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw)}

    guard = tmp_path / 'guard.py'
    guard.write_bytes(
        (Path(__file__).resolve().parents[1] / 'scripts/recovery_operator_guard.py')
        .read_text()
        .encode()
    )
    runner = tmp_path / 'new_runner.py'
    runner.write_text('# corrected runner code pin only; not executed\n')
    backups = []
    for name in ('old_raw', 'old_resume'):
        path = tmp_path / (name + '.py')
        path.write_text('# original failed runner ' + name)
        backups.append({**ref(path), 'original_path': name})
    probe = tmp_path / 'probe.json'
    probe.write_text(
        json.dumps(
            {
                'kind': 'current_deterministic_no_spawn_reproduction',
                'child_created': False,
                'ui_calls': 0,
                'sdk_calls': 0,
                'original_runner_hashes': {r['original_path']: r['sha256'] for r in backups},
            }
        )
    )
    s.harness = {
        'guard_ref': ref(guard),
        'probe_ref': ref(probe),
        'runner_ref': ref(runner),
        'backup_refs': backups,
    }
    return s


def final_args(s):
    return {**raw_args(s), 'second_cancellation_ref': s.second_ref, 'harness_evidence': s.harness}


def install_scripted_native(s, fail=False):
    s.bridge._owner = ContextVar('owner', default=None)
    s.bridge.transactions = SimpleNamespace(owner=lambda i: None)
    s.session.recovery_required = False
    s.session.wake_evidence = None
    s.session._kernel_fault = lambda **kw: None
    calls = []

    def inspect():
        if fail:
            raise ValueError('SCRIPTED_DELIVERY_FAILURE')
        job = s.bridge.job_context['job_id']
        s.send('workflow.list_patterns', [], job_id=job)
        s.send('workflow.list_fabrics', s.fabrics, job_id=job)
        value = deepcopy(s.cp['snapshot'])
        value['document_observation'] = {'document_generation': s.session.document_generation}
        return SimpleNamespace(value=value)

    def call(op, **kwargs):
        cap = op['capability_id']
        calls.append(cap)
        job = s.bridge.job_context['job_id']
        if cap == 'api.import_api.ImportZprjW':
            assert s.session._restore_authorized == s.bridge.restore_grant['grant_id']
            return s.send(cap, True, op['args'], effect='applied', post='passed', job_id=job)
        assert cap == 'api.fabric_api.GetFabricInfo'
        return s.send(cap, s.info, [0], job_id=job)

    s.session.inspect = inspect
    s.session.call = call
    s.session.read = lambda name: returned(
        s.send(
            'workflow.scene_info',
            {'project_path': s.cp['path'], 'pattern_count': 0, 'fabric_count': 1},
            job_id=s.bridge.job_context['job_id'],
        )
    )
    s.session._accept_native_project_path = lambda result: s.cp['path']

    def transition(*a, **kw):
        s.session.document_generation += 1

    s.session.record_document_transition = transition
    return calls


def test_exact_third_phase_success_keeps_three_old_unknown_jobs_and_consumed_markers(final_case):
    s = final_case
    h = s.h
    old = [h.store.status(j) for j in (h.job_id, s.first_job, s.second_job)]
    markers = [
        e
        for e in h.ownership.events(h.identity.key)
        if e['kind'] == 'raw_checkpoint_resume_started'
    ]
    proof = recovery.prepare_final_raw_fixture_recovery(**final_args(s))
    assert proof['resume_host_control']['legacy_execution_ordinal'] == 3
    assert (
        proof['resume_host_control']['harness_correction']['current_native_result_verified']
        is False
    )
    calls = install_scripted_native(s)
    result = recovery.recover_final_raw_fixture_checkpoint(**final_args(s))
    assert result['status'] == 'restored' and calls.count('api.import_api.ImportZprjW') == 1
    assert [h.store.status(j) for j in (h.job_id, s.first_job, s.second_job)] == old
    assert [
        e
        for e in h.ownership.events(h.identity.key)
        if e['kind'] == 'raw_checkpoint_resume_started'
    ] == markers
    assert (
        len(
            [
                e
                for e in h.ownership.events(h.identity.key)
                if e['kind'] == 'raw_checkpoint_final_started'
            ]
        )
        == 1
    )
    with pytest.raises(ValueError, match='FINAL_LEGACY_EXECUTION_LIMIT_REACHED'):
        recovery.recover_final_raw_fixture_checkpoint(**final_args(s))
    with pytest.raises(ValueError, match='CANCELLATION_LEGACY_EXECUTION_LIMIT_REACHED'):
        cancel_second(s)


def test_failed_third_phase_still_consumed_with_durable_diagnostics(final_case):
    s = final_case
    install_scripted_native(s, fail=True)
    with pytest.raises(ValueError, match='SCRIPTED_DELIVERY_FAILURE'):
        recovery.recover_final_raw_fixture_checkpoint(**final_args(s))
    event = next(
        e
        for e in s.h.ownership.events(s.h.identity.key)
        if e['kind'] == 'raw_checkpoint_final_started'
    )
    failed = s.h.store.status(event['detail']['new_job_id'])
    assert (
        failed['state'] == 'unknown'
        and Path(failed['result']['failure_diagnostic_ref']['path']).is_file()
    )
    with pytest.raises(ValueError, match='FINAL_LEGACY_EXECUTION_LIMIT_REACHED'):
        recovery.prepare_final_raw_fixture_recovery(**final_args(s))


@pytest.mark.parametrize(
    'bad,reason',
    [
        ('asset', 'FINAL_HARNESS_INPUT_CHANGED'),
        ('guard', 'FINAL_REVIEWED_GUARD_REQUIRED'),
        ('first_only', 'FINAL_SECOND_CANCELLATION_REQUIRED'),
        ('job', 'FINAL_THREE_UNKNOWN_JOBS_REQUIRED'),
        ('history', 'RAW_RESUME_NOT_UNENTERED_REVOCATION'),
    ],
)
def test_final_refuses_missing_compound_facts_without_consuming_phase(final_case, bad, reason):
    s = final_case
    kw = final_args(s)
    if bad == 'asset':
        Path(s.harness['backup_refs'][0]['path']).write_text('modified')
    elif bad == 'guard':
        s.harness['guard_ref'] = dict(s.harness['runner_ref'])
    elif bad == 'first_only':
        kw['second_cancellation_ref'] = s.first_ref
    elif bad == 'job':
        s.h.store.transition(s.first_job, 'completed', result={})
    else:
        with s.h.database.transaction() as db:
            db.execute("UPDATE permits_v4 SET entered_at=1 WHERE request_id=?", (s.first_id,))
    with pytest.raises(ValueError, match=reason):
        recovery.prepare_final_raw_fixture_recovery(**kw)
    assert not any(
        e['kind'] == 'raw_checkpoint_final_started' for e in s.h.ownership.events(s.h.identity.key)
    )
