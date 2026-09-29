"""Explicit resume after one verified host cancellation; original failures never rewritten."""

import json
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_fixture_checkpoint_recovery
import test_fixture_recovery_cancel
from test_fixture_recovery_cancel import cancel
from test_raw_fixture_checkpoint_recovery import raw_args

from marvd_mcp.broker import fixture_recovery as recovery
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.shared.codec import canonical_bytes

# Shared pytest fixtures, registered in this module under their own names.
sample = test_fixture_checkpoint_recovery.sample
pending = test_fixture_recovery_cancel.pending

pytestmark = pytest.mark.parametrize('sample', [{'raw': True, 'cold': True}], indirect=True)


def test_one_explicit_resume_preserves_originals_and_cancelled_read(pending):
    s = pending
    h = s.h
    cancelled = cancel(s)
    ref = cancelled['evidence_ref']
    kw = {**raw_args(s), 'cancellation_ref': ref}
    before = [h.store.status(j) for j in (h.job_id, s.recovery_job)]
    proof = recovery.prepare_raw_fixture_resume(**kw)
    assert proof['cold_start_prefix']['ephemeral_generation'] == 0
    assert proof['resume_host_control']['cancelled_request_id'] == s.pending_id
    with pytest.raises(ValueError):
        recovery.prepare_raw_fixture_recovery(**raw_args(s))
    s.bridge._owner = ContextVar('owner', default=None)
    s.bridge.transactions = SimpleNamespace(owner=lambda i: None)
    s.session.recovery_required = False
    calls = []

    def inspect():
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
    s.session.read = lambda workflow: returned(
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
    result = recovery.resume_raw_fixture_checkpoint(**kw)
    assert (
        result['status'] == 'restored'
        and result['resume_host_control']['kind'] == 'verified_host_revocation_not_md_receipt'
    )
    assert calls.count('api.import_api.ImportZprjW') == 1
    assert [h.store.status(j) for j in (h.job_id, s.recovery_job)] == before
    assert (
        h.execution.command(s.pending_id)['state'] == 'revoked'
        and not h.paths.file('receipts', s.pending_id).exists()
    )
    assert h.ownership.state(h.identity.key)['native_state'] == 'idle'
    assert h.ownership.state(h.identity.key)['document_trust'] == 'recovery_required'
    with pytest.raises(ValueError):
        recovery.resume_raw_fixture_checkpoint(**kw)
    assert calls.count('api.import_api.ImportZprjW') == 1


@pytest.mark.parametrize(
    'bad,reason',
    [
        ('signature', 'RAW_RESUME_CONTROL_SIGNATURE_INVALID'),
        ('permit', 'RAW_RESUME_NOT_UNENTERED_REVOCATION'),
        ('receipt', 'RAW_RESUME_NATIVE_ENTRY_OR_RECEIPT_PRESENT'),
        ('history', 'V4_COMMAND_UNSETTLED'),
        ('idle_without_cancel', 'RAW_RESUME_NOT_UNENTERED_REVOCATION'),
        ('old_job', 'RAW_RESUME_ORIGINAL_JOB_CHANGED'),
    ],
)
def test_resume_requires_compound_original_cancel_facts(pending, bad, reason):
    s = pending
    h = s.h
    ref = cancel(s)['evidence_ref']
    if bad == 'signature':
        raw = json.loads(Path(ref['path']).read_bytes())
        raw['signature'] = '0' * 64
        encoded = canonical_bytes(raw)
        Path(ref['path']).write_bytes(encoded)
        ref = {
            **ref,
            'size': len(encoded),
            'sha256': __import__('hashlib').sha256(encoded).hexdigest(),
        }
    elif bad == 'receipt':
        h.paths.file('receipts', s.pending_id).write_text('{}')
    elif bad == 'old_job':
        h.store.transition(h.job_id, 'completed', result={})
    else:
        with h.database.transaction() as db:
            if bad == 'permit':
                db.execute("UPDATE permits_v4 SET entered_at=1 WHERE request_id=?", (s.pending_id,))
            elif bad == 'idle_without_cancel':
                db.execute(
                    "UPDATE commands_v4 SET state='issued' WHERE request_id=?", (s.pending_id,)
                )
                db.execute(
                    "UPDATE permits_v4 SET state='issued' WHERE request_id=?", (s.pending_id,)
                )
            else:
                db.execute(
                    "UPDATE commands_v4 SET state='unknown' WHERE request_id=?",
                    (s.cp['result']['request_id'],),
                )
    before = (
        [h.store.status(j) for j in (h.job_id, s.recovery_job)],
        h.ownership.state(h.identity.key),
    )
    with pytest.raises(ValueError, match=reason):
        recovery.prepare_raw_fixture_resume(**raw_args(s), cancellation_ref=ref)
    assert (
        [h.store.status(j) for j in (h.job_id, s.recovery_job)],
        h.ownership.state(h.identity.key),
    ) == before
