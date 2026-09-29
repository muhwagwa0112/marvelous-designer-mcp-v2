"""Bounded host diagnostics and real issued-permit CAS; no live MD or state."""

import json
import time
from uuid import uuid4

import pytest
import test_fixture_checkpoint_recovery
from test_fixture_checkpoint_recovery import args

from marvd_mcp.broker import fixture_recovery as recovery
from marvd_mcp.broker.ownership import validate_policy_grant
from marvd_mcp.shared.codec import canonical_bytes, verify
from marvd_mcp.shared.command_v4 import command_sha256, envelope_v4
from marvd_mcp.shared.protocol import iso_time, signed, timestamp

# Shared pytest fixtures, registered in this module under their own names.
sample = test_fixture_checkpoint_recovery.sample


@pytest.fixture
def pending(sample):
    s = sample
    h = s.h
    s.mutate()
    proof = recovery.prepare_fixture_recovery(**args(s))
    job = h.store.submit(
        'recovery.fixture_checkpoint',
        {'original_job_id': h.job_id, 'checkpoint_request_id': s.cp['result']['request_id']},
    )['job_id']
    h.store.claim_next()
    with h.store.connect() as db:
        db.execute(
            "UPDATE ownership SET native_state='idle' WHERE instance_key=?", (h.identity.key,)
        )
        h.ownership._event(
            db, h.identity.key, 'synchronous_entry_completed_for_checkpoint_restore', proof
        )
    h.store.transition(job, 'unknown', result={'reason_code': 'REQUEST_UNCERTAIN'})
    rid = str(uuid4())
    pid = str(uuid4())
    b = s.bridge.bindings['workflow.runtime_manifest']
    req = signed(
        {
            **h.request(request_id=rid),
            'document_id': s.cp['document_id'],
            'config_sha256': s.bridge.config_sha256,
            'contract_sha256': b['contract_sha256'],
            'deadline_at': iso_time(time.time() - 10),
            'operation': {
                'kind': 'workflow',
                'capability_id': 'workflow.runtime_manifest',
                'module': None,
                'function': None,
                'workflow': 'runtime_manifest',
                'args': [],
                'kwargs': {},
            },
        },
        s.secret,
    )
    grant = validate_policy_grant(proof['policy'])
    fence = {
        'broker_instance_id': h.broker_id,
        'epoch': 1,
        'job_id': job,
        'step_id': 'workflow.runtime_manifest',
        'permit_id': pid,
        'request_id': rid,
        'document_generation': 1,
        'policy_grant_sha256': grant,
    }
    wire = envelope_v4(req, fence=fence, broker_root=h.authority, secret=s.secret)
    raw = canonical_bytes(wire)
    sha = command_sha256(wire)
    h.execution.record_command(
        request_id=rid,
        command_sha256=sha,
        raw_bytes=raw,
        instance_process_key=h.identity.key,
        plugin_nonce=h.identity.plugin_session_nonce,
        job_id=job,
        step_id='workflow.runtime_manifest',
        broker_id=h.broker_id,
        epoch=1,
        permit_id=pid,
        policy_hash=grant,
        document_id=s.cp['document_id'],
        document_generation=1,
        expires_at=timestamp(req['deadline_at']),
    )
    h.paths.file('commands', rid).write_bytes(raw)
    s.recovery_job = job
    s.pending_id = rid
    s.wire = wire
    return s


def cancel(s):
    return recovery.cancel_expired_recovery_read(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        recovery_job_id=s.recovery_job,
        request_id=s.pending_id,
    )


def test_cancel_expired_read_uses_real_cas_preserves_jobs_and_original_receipts(pending):
    s = pending
    h = s.h
    before = (
        [h.store.status(j) for j in (h.job_id, s.recovery_job)],
        h.ownership.state(h.identity.key),
    )
    receipts = {p: p.read_bytes() for p in h.paths.receipts.glob('*.v4.json')}
    commands = {p: p.read_bytes() for p in h.paths.commands.glob('*.json')}
    result = cancel(s)
    assert result['status'] == 'cancelled' and result['automatic_resume'] is False
    assert (
        h.execution.permit(s.pending_id)['state']
        == h.execution.command(s.pending_id)['state']
        == 'revoked'
    )
    assert {p: p.read_bytes() for p in receipts} == receipts and {
        p: p.read_bytes() for p in commands
    } == commands
    assert not h.paths.file('receipts', s.pending_id).exists()
    assert (
        [h.store.status(j) for j in (h.job_id, s.recovery_job)],
        h.ownership.state(h.identity.key),
    ) == before


@pytest.mark.parametrize(
    'bad,reason',
    [
        ('entered', 'CANCEL_ALREADY_ENTERED_OR_SETTLED'),
        ('signature', 'SIGNATURE'),
        ('notexpired', 'CANCEL_NOT_EXPIRED'),
        ('write', 'CANCEL_NOT_INITIAL_RECOVERY_READ'),
        ('permit', 'CANCEL_PERMIT_SCOPE_MISMATCH'),
        ('receipt', 'CANCEL_RECEIPT_OR_ENTRY_PRESENT'),
    ],
)
def test_cancel_refuses_without_changing_target(pending, bad, reason):
    s = pending
    h = s.h
    rid = s.pending_id
    if bad in {'signature', 'notexpired', 'write'}:
        wire = s.wire
        if bad == 'notexpired':
            wire['deadline_at'] = iso_time(time.time() + 600)
        if bad == 'write':
            wire['operation'].update(capability_id='workflow.save_project', workflow='save_project')
        wire = signed(wire, s.secret)
        if bad == 'signature':
            wire['signature'] = '0' * 64
        raw = canonical_bytes(wire)
        sha = command_sha256(wire)
        h.paths.file('commands', rid).write_bytes(raw)
        with h.database.transaction() as db:
            db.execute(
                'UPDATE commands_v4 SET raw_bytes=?,command_sha256=? WHERE request_id=?',
                (raw, sha, rid),
            )
            db.execute(
                'UPDATE permits_v4 SET command_sha256=?,expires_at=? WHERE request_id=?',
                (sha, timestamp(wire['deadline_at']), rid),
            )
    elif bad == 'receipt':
        h.paths.file('receipts', rid).write_text('{}')
    else:
        with h.database.transaction() as db:
            if bad == 'entered':
                db.execute(
                    "UPDATE permits_v4 SET state='entered',entered_at=? WHERE request_id=?",
                    (time.time(), rid),
                )
            else:
                db.execute('UPDATE permits_v4 SET job_id=? WHERE request_id=?', (str(uuid4()), rid))
    before = h.execution.command(rid), h.execution.permit(rid)
    with pytest.raises(ValueError, match=reason):
        cancel(s)
    assert (h.execution.command(rid), h.execution.permit(rid)) == before


def test_failure_diagnostic_keeps_wake_fault_and_last_request_nonauthoritative(pending):
    s = pending
    s.session.wake_evidence = {
        'request_id': s.pending_id,
        'attempts': 2,
        'reason_code': 'UI_TIMEOUT',
    }
    s.session._kernel_fault = lambda **kw: {'reason_code': 'EXAMPLE_KERNEL_FAULT', 'observed': True}
    ref = recovery.record_recovery_failure_diagnostic(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        recovery_job_id=s.recovery_job,
        error=ValueError('REQUEST_UNCERTAIN'),
        started_at=time.time() - 20,
    )
    envelope = json.loads(__import__('pathlib').Path(ref['path']).read_bytes())
    assert verify(envelope, s.secret)
    value = envelope['value']
    assert value['authoritative'] is False and value['not_no_entry_proof'] is True
    assert (
        value['last_command']['request_id'] == s.pending_id
        and value['wake_matches_last_request'] is True
    )
    assert (
        value['kernel_fault']['reason_code'] == 'EXAMPLE_KERNEL_FAULT'
        and value['transport_meta'] is None
    )
    assert s.h.execution.command(s.pending_id)['state'] == 'issued'
