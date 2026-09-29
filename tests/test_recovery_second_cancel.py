"""A second host cancellation authenticates and retains the first revocation and consumed phase."""

from copy import deepcopy
from uuid import uuid4

import pytest
import test_fixture_checkpoint_recovery
import test_fixture_recovery_cancel
from test_fixture_recovery_cancel import cancel
from test_raw_fixture_checkpoint_recovery import raw_args

from marvd_mcp.broker import fixture_recovery as recovery
from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.shared.command_v4 import command_sha256
from marvd_mcp.shared.protocol import signed, timestamp

# Shared pytest fixtures, registered in this module under their own names.
sample = test_fixture_checkpoint_recovery.sample
pending = test_fixture_recovery_cancel.pending

pytestmark = pytest.mark.parametrize('sample', [{'raw': True}], indirect=True)


@pytest.fixture
def second(pending):
    s = pending
    h = s.h
    s.first_ref = cancel(s)['evidence_ref']
    proof = recovery.prepare_raw_fixture_resume(**raw_args(s), cancellation_ref=s.first_ref)
    s.first_id = s.pending_id
    s.first_job = s.recovery_job
    job = h.store.submit(
        'recovery.fixture_checkpoint',
        {
            'original_job_id': h.job_id,
            'checkpoint_request_id': s.cp['result']['request_id'],
            'phase': 'raw_resume',
            'cancellation_ref': s.first_ref,
        },
    )['job_id']
    h.store.claim_next()
    with h.store.connect() as db:
        h.ownership._event(
            db,
            h.identity.key,
            'raw_checkpoint_resume_started',
            {'new_job_id': job, 'cancellation_ref': s.first_ref, 'proof': proof},
        )
    h.store.transition(job, 'unknown', result={'reason_code': 'REQUEST_UNCERTAIN'})
    rid = str(uuid4())
    permit = str(uuid4())
    wire = deepcopy(s.wire)
    wire['request_id'] = rid
    wire['fence'].update(request_id=rid, job_id=job, permit_id=permit)
    wire = signed(wire, s.secret)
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
        permit_id=permit,
        policy_hash=wire['fence']['policy_grant_sha256'],
        document_id=s.cp['document_id'],
        document_generation=1,
        expires_at=timestamp(wire['deadline_at']),
    )
    h.paths.file('commands', rid).write_bytes(raw)
    s.second_job = job
    s.second_id = rid
    return s


def cancel_second(s, ref=None):
    return recovery.cancel_second_expired_recovery_read(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        recovery_job_id=s.second_job,
        request_id=s.second_id,
        first_cancellation_ref=ref or s.first_ref,
    )


def test_second_cancel_preserves_both_failures_and_first_control(second):
    s = second
    h = s.h
    before = [h.store.status(j) for j in (h.job_id, s.first_job, s.second_job)]
    receipts = {p: p.read_bytes() for p in h.paths.receipts.glob('*.v4.json')}
    consumed = [
        e
        for e in h.ownership.events(h.identity.key)
        if e['kind'] == 'raw_checkpoint_resume_started'
    ]
    result = cancel_second(s)
    assert result['cancellation_ordinal'] == 2 and result['cancellation_chain'] == [s.first_ref]
    assert [h.store.status(j) for j in (h.job_id, s.first_job, s.second_job)] == before
    assert {p: p.read_bytes() for p in receipts} == receipts
    assert [
        e
        for e in h.ownership.events(h.identity.key)
        if e['kind'] == 'raw_checkpoint_resume_started'
    ] == consumed
    assert (
        h.execution.command(s.first_id)['state']
        == h.execution.command(s.second_id)['state']
        == 'revoked'
    )
    with pytest.raises(ValueError, match='CANCELLATION_CHAIN_LIMIT_TWO'):
        cancel_second(s, result['evidence_ref'])
    with pytest.raises(ValueError, match='RAW_RESUME_ONE_CANCELLATION_ONLY'):
        recovery.prepare_raw_fixture_resume(**raw_args(s), cancellation_ref=result['evidence_ref'])


@pytest.mark.parametrize(
    'bad,reason',
    [
        ('first_entered', 'RAW_RESUME_NOT_UNENTERED_REVOCATION'),
        ('second_entered', 'CANCEL_ALREADY_ENTERED_OR_SETTLED'),
        ('missing_phase', 'SECOND_CANCEL_CONSUMED_PHASE_REQUIRED'),
        ('first_job', 'SECOND_CANCEL_FIRST_JOB_CHANGED'),
    ],
)
def test_second_cancel_refuses_broken_chain(second, bad, reason):
    s = second
    h = s.h
    if bad in {'first_entered', 'second_entered'}:
        with h.database.transaction() as db:
            db.execute(
                'UPDATE permits_v4 SET entered_at=1 WHERE request_id=?',
                (s.first_id if bad == 'first_entered' else s.second_id,),
            )
    elif bad == 'missing_phase':
        with h.store.connect() as db:
            db.execute("DELETE FROM ownership_events WHERE kind='raw_checkpoint_resume_started'")
    else:
        h.store.transition(s.first_job, 'completed', result={})
    before = h.execution.command(s.second_id), h.execution.permit(s.second_id)
    with pytest.raises(ValueError, match=reason):
        cancel_second(s)
    assert (h.execution.command(s.second_id), h.execution.permit(s.second_id)) == before
