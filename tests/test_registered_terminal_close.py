"""Registered result schema -> authenticated terminal group -> owned normal close."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_registered_recovery
from test_registered_recovery import exercise_restore

import marvd_mcp
from marvd_mcp.broker import terminal_inspection as terminal
from marvd_mcp.broker.ownership import validate_policy_grant
from marvd_mcp.native_runtime import NativeSession
from marvd_mcp.workorder.policy import resolve_execution_policy

# Shared pytest fixtures, registered in this module under their own names.
registered = test_registered_recovery.registered


@pytest.fixture
def restored(registered, monkeypatch):
    s = registered
    result, verified = exercise_restore(s)
    s.verification_result = verified
    s.verification_inputs = {'registered_verification_ref': result['verification_ref']}
    s.bridge.deployment_path = Path(s.bridge.deployment['sidecar_path']).parent / 'deployment.json'

    def resolve(self, jid, kind, request):
        return resolve_execution_policy(
            job_kind=kind,
            request=request,
            installation_policy={
                'policy_id': 'terminal-reads',
                'allowed_job_kinds': ['domain.read'],
                'allowed_output_roots': [],
            },
        )

    monkeypatch.setattr('marvd_mcp.broker.worker.JobWorker._resolve_policy', resolve)
    s.calls = []

    def call(op, **kw):
        ctx = s.bridge.job_context
        s.calls.append(op)
        values = [
            {
                'md_build': 'test',
                'python_abi': 'test',
                'plugin_hash': 'test',
                'modules': {},
                'option_types': [],
            },
            s.scene(),
            s.current_patterns,
            s.current_fabrics,
            s.info,
        ]
        return s.send(
            op['capability_id'],
            values[terminal._operations().index(op)],
            op['args'],
            kwargs=op['kwargs'],
            job_id=ctx['job_id'],
            generation=s.session.document_generation,
            policy_hash=validate_policy_grant(ctx['policy_grant'], mutation=False),
        )

    s.session.call = call
    return s


def produce(s, previous=None):
    return terminal.inspect_registered_restoration_for_close(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        registered_verification_ref=s.verification_inputs['registered_verification_ref'],
        previous_terminal_ref=previous,
    )


def verify(s, result):
    return terminal.verify_terminal_inspection(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        terminal_ref=result['terminal_ref'],
    )


def test_registered_terminal_and_normal_close_preserve_unknown_and_trust(restored, monkeypatch):
    from test_terminal_inspection import exercise_terminal_close

    s = restored
    old = s.h.store.status(s.h.job_id)
    result = produce(s)
    admission = verify(s, result)
    assert admission.restoration['status'] == 'verified_registered_restoration'
    assert (
        not {'host_revoked_controls', 'final_job_id', 'saved_alias_expectation'}
        & admission.restoration.keys()
    )
    assert (
        len(admission.restoration['native_receipts'])
        == len(s.verification_result['native_receipts']) + 5
    )
    exercise_terminal_close(s, result, monkeypatch)
    assert s.h.store.status(s.h.job_id) == old
    assert s.h.ownership.state(s.h.identity.key)['document_trust'] == 'recovery_required'


@pytest.mark.parametrize('bad', ['write', 'import', 'uncertain', 'material', 'failed_recovery'])
def test_registered_terminal_rejects_unsafe_or_failed_paths(restored, bad):
    s = restored
    if bad == 'write':
        s.bridge.bindings['workflow.scene_info']['effects'] = ['scene_write']
    elif bad == 'import':
        s.bridge.bindings['workflow.scene_info'].update(
            kind='api', module='import_api', function='ImportZprjW', workflow=None
        )
    elif bad == 'uncertain':
        s.session.call = lambda *a, **kw: (_ for _ in ()).throw(ValueError('REQUEST_UNCERTAIN'))
    elif bad == 'material':
        s.info = {**s.info, 'rollWidth': 99.0}
    else:
        with s.h.store.connect() as db:
            db.execute(
                "UPDATE jobs SET state='unknown' WHERE id=?",
                (s.verification_result['recovery_job_id'],),
            )
    with pytest.raises(ValueError):
        produce(s)


@pytest.mark.parametrize('bad', ['signature', 'expired'])
def test_registered_terminal_tamper_and_ttl_refuse(restored, monkeypatch, bad):
    s = restored
    result = produce(s)
    if bad == 'signature':
        with s.h.database.connection() as db:
            rid = db.execute(
                'SELECT request_id FROM commands_v4 WHERE job_id=? ORDER BY rowid DESC LIMIT 1',
                (result['job_id'],),
            ).fetchone()[0]
        s.h.mutate_receipt(rid, lambda r: r.update(signature='0' * 64), resign=False)
    else:
        now = terminal.time.time()
        monkeypatch.setattr(terminal.time, 'time', lambda: now + 61)
    with pytest.raises(ValueError, match='SIGNATURE|FRESHNESS_EXPIRED'):
        verify(s, result)


def test_registered_two_group_limit(restored):
    s = restored
    first = produce(s)
    second = produce(s, first['terminal_ref'])
    proof = verify(s, second)
    assert len(proof.history_context.job_ids) == 2 and len(s.calls) == 10
    with pytest.raises(ValueError, match='CHAIN_LIMIT_TWO'):
        produce(s, second['terminal_ref'])
    assert len(s.calls) == 10


def test_registered_operator_exact_five_and_no_restore(restored):
    from scripts.registered_recovery_operator import build_registered_terminal_guards

    s = restored
    phase = {'name': 'registered_terminal_read'}
    audit, profile, _ = build_registered_terminal_guards(
        phase=phase,
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        registration_ref=s.registration,
        registered_verification_ref=s.verification_inputs['registered_verification_ref'],
        expected_python=sys.executable,
        expected_package_root=Path(marvd_mcp.__file__).parent,
    )
    for op in terminal._operations():
        profile(
            SimpleNamespace(f_code=NativeSession.call.__code__, f_locals={'operation': op}),
            'call',
            None,
        )
    with pytest.raises(ValueError, match='EXTRA_OR_UNREVIEWED'):
        profile(
            SimpleNamespace(
                f_code=NativeSession.call.__code__,
                f_locals={'operation': terminal._operations()[0]},
            ),
            'call',
            None,
        )
    with pytest.raises(RuntimeError, match='UNPLANNED_WRITE'):
        profile(SimpleNamespace(f_code=NativeSession.restore.__code__, f_locals={}), 'call', None)
    phase['name'] = 'registered_close'
    audit('open', (s.catalog['entries'][0]['path'], 'r', 0))
    with pytest.raises(ValueError, match='INPUT_FORBIDDEN'):
        audit('open', (str(s.source.parent / 'foreign.zfab'), 'r', 0))
