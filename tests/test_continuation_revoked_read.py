"""Signed sandbox suffix + real cancellation CAS; no MD/SDK calls."""

import hashlib
import json
import time
from pathlib import Path
from uuid import uuid4

import pytest
import test_late_fixture_completion
from test_late_fixture_completion import reconcile

from marvd_mcp.broker.ownership import validate_policy_grant
from marvd_mcp.shared.codec import canonical_bytes, digest, sign
from marvd_mcp.shared.command_v4 import command_sha256, envelope_v4
from marvd_mcp.shared.fence import InstanceGuard
from marvd_mcp.shared.protocol import iso_time, signed, timestamp
from scripts import native_driver_late_fixture as late

# Shared pytest fixtures, registered in this module under their own names.
complete = test_late_fixture_completion.complete


@pytest.fixture
def continuation(complete):
    s = complete
    h = s.h
    produced = reconcile(s)
    s.continuation = produced['continuation_ref']
    s.continuation_bytes = Path(s.continuation['path']).read_bytes()
    value = json.loads(s.continuation_bytes)['context_envelope']
    s.baseline = value
    job = h.store.submit(
        'domain.plan',
        {
            'deployment': s.install['deployment_path'],
            'pid': h.identity.pid,
            'owned_fixture_ref': 'cdwo-owned',
            'output_path': str(Path(s.install['authority_root']) / 'outputs/edit.zprj'),
        },
    )['job_id']
    plan_id = str(uuid4())
    h.store.transition(job, 'failed', result={'plan_id': plan_id, 'effect_state': 'partial'})
    s.send(
        'workflow.scene_info',
        {'project_path': value['result']['fixture']['artifact']['path']},
        job_id=job,
    )
    rid = str(uuid4())
    permit_id = str(uuid4())
    binding = s.bridge.bindings['workflow.list_fabrics']
    req = signed(
        {
            **h.request(request_id=rid),
            'document_id': s.cp['document_id'],
            'config_sha256': s.bridge.config_sha256,
            'contract_sha256': binding['contract_sha256'],
            'deadline_at': iso_time(time.time() - 10),
            'operation': {
                'kind': 'workflow',
                'capability_id': 'workflow.list_fabrics',
                'module': None,
                'function': None,
                'workflow': 'list_fabrics',
                'args': [],
                'kwargs': {},
            },
        },
        s.secret,
    )
    grant = validate_policy_grant(s.bridge.job_context['policy_grant'])
    fence = {
        'broker_instance_id': h.broker_id,
        'epoch': 1,
        'job_id': job,
        'step_id': 'workflow.list_fabrics',
        'permit_id': permit_id,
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
        step_id='workflow.list_fabrics',
        broker_id=h.broker_id,
        epoch=1,
        permit_id=permit_id,
        policy_hash=grant,
        document_id=s.cp['document_id'],
        document_generation=1,
        expires_at=timestamp(req['deadline_at']),
    )
    h.paths.file('commands', rid).write_bytes(raw)

    def raw_events():
        with h.database.connection() as db:
            return [
                dict(r)
                for r in db.execute(
                    'SELECT * FROM execution_events_v4 WHERE request_id=? ORDER BY seq', (rid,)
                )
            ]

    events = raw_events()
    guard = InstanceGuard.for_instance(h.identity.to_dict(), timeout_ms=0)
    assert guard.acquire().acquired
    try:
        cancel = h.client.cancel_queued(rid, reason_code='AUTHORIZED_EXPIRED_PLAN_READ_CANCEL')
    finally:
        guard.release()
    request = h.store.status(job)['request']
    scope = {
        'instance': h.identity.to_dict(),
        'document_id': s.cp['document_id'],
        'config_sha256': s.bridge.config_sha256,
        'output_path': request['output_path'],
        'plan_sha256': 'e' * 64,
    }
    plan = {
        'id': plan_id,
        'kind': 'sealed_live_plan',
        'status': 'failed',
        'approval_scope': scope,
        'approval_sha256': digest(scope),
        'intent': {'plan_sha256': 'e' * 64},
        'snapshot': {
            'instance': h.identity.to_dict(),
            'document_id': s.cp['document_id'],
            'document_observation': {'active_path': value['result']['fixture']['artifact']['path']},
        },
    }
    plan['signature'] = sign(plan, s.secret)
    plan_dir = s.bridge.root / 'plans'
    plan_dir.mkdir(exist_ok=True)
    plan_path = plan_dir / (plan_id + '.json')
    plan_path.write_bytes(canonical_bytes(plan))
    control = {
        'kind': 'guarded_host_expired_plan_read_cancellation',
        'request_id': rid,
        'job_id': job,
        'plan_id': plan_id,
        'original_command_sha256': sha,
        'raw_command_sha256': hashlib.sha256(raw).hexdigest(),
        'permit_id': permit_id,
        'deadline': timestamp(req['deadline_at']),
        'original_events': events,
        'result': cancel,
        'after_command_state': 'revoked',
        'after_permit_state': 'revoked',
        'events_after': raw_events(),
        'receipt_count': len(value['native_receipts']) + 1,
        'plan_sha256': hashlib.sha256(plan_path.read_bytes()).hexdigest(),
        'source_sha256': value['result']['fixture']['artifact']['sha256'],
        'recorded_at': time.time(),
        'no_native_receipt_created': True,
    }
    control['signature'] = sign(control, s.secret)
    s.control_path = s.run / 'HOST_CONTROL.json'
    s.control_path.write_bytes(canonical_bytes(control))
    s.control = control
    s.revoked = rid
    s.wire = wire
    s.failed_job = job
    rollback = h.store.submit(
        'domain.rollback',
        {
            'deployment': s.install['deployment_path'],
            'pid': h.identity.pid,
            'owned_fixture_ref': 'cdwo-owned',
            'plan_id': plan_id,
        },
    )['job_id']
    s.send(
        'api.import_api.ImportZprjW',
        True,
        [value['result']['fixture']['artifact']['path']],
        job_id=rollback,
        effect='applied',
        post='passed',
    )
    s.send('workflow.list_fabrics', [{'index': 0, 'name': 'FA'}], job_id=rollback)
    h.store.transition(rollback, 'completed', result={'status': 'rolled_back'})
    plan['status'] = 'rolled_back'
    plan['signature'] = sign(plan, s.secret)
    plan_path.write_bytes(canonical_bytes(plan))
    s.before_jobs = [h.store.status(j) for j in (h.job_id, job, rollback)]
    s.jobs = (h.job_id, job, rollback)
    return s


def load(s, controls=True):
    return late.load_fixture_continuation(
        path=s.continuation['path'],
        run_root=s.run,
        run_id=s.run_id,
        installation=s.install,
        host_control_refs=[late.file_ref(s.control_path)] if controls else [],
    )


def test_explicit_control_and_native_suffix_classification_preserve_originals(continuation):
    s = continuation
    value = load(s)
    history = value['history_classification']
    assert history['producer_receipts'] == s.baseline['native_receipts']
    assert len(history['commands']) == len(s.baseline['native_receipts']) + 4
    assert len(history['native_suffix']) == 3 and len(history['host_controls']) == 1
    control = history['host_controls'][0]
    assert control['native_receipt'] is None and control['native_pass'] is False
    assert control['historical_plan_sha256'] != control['current_signed_plan_sha256']
    assert history['next_native_admission_required'] and value['original_stage_passed'] is False
    assert (
        s.timeout.read_bytes() == s.timeout_bytes
        and Path(s.continuation['path']).read_bytes() == s.continuation_bytes
    )
    assert [s.h.store.status(j) for j in s.jobs] == s.before_jobs
    assert not s.h.paths.file('receipts', s.revoked).exists()


@pytest.mark.parametrize(
    'bad,reason',
    [
        ('missing', 'DECLARED_CONTROL'),
        ('control', 'SIGNATURE'),
        ('prefix', 'PREFIX_CHANGED'),
        ('entered', 'UNENTERED'),
        ('unknown', 'UNSETTLED'),
        ('mutating', 'ONLY_EXPIRED'),
        ('foreign', 'JOB_PLAN_SCOPE'),
    ],
)
def test_revocation_consumer_refuses_invalid_history(continuation, bad, reason):
    s = continuation
    h = s.h
    if bad == 'control':
        s.control['signature'] = '0' * 64
        s.control_path.write_bytes(canonical_bytes(s.control))
    elif bad == 'prefix':
        h.mutate_receipt(
            s.baseline['native_receipts'][0]['request_id'],
            lambda r: r['operation_result'].update(reason_code='changed'),
        )
    elif bad == 'entered':
        with h.database.transaction() as db:
            db.execute(
                'UPDATE permits_v4 SET entered_at=? WHERE request_id=?', (time.time(), s.revoked)
            )
    elif bad == 'unknown':
        with h.database.transaction() as db:
            db.execute(
                "UPDATE commands_v4 SET state='unknown' WHERE request_id="
                "(SELECT request_id FROM commands_v4 ORDER BY rowid DESC LIMIT 1)"
            )
    elif bad == 'foreign':
        s.control['plan_id'] = str(uuid4())
        s.control['signature'] = sign(s.control, s.secret)
        s.control_path.write_bytes(canonical_bytes(s.control))
    elif bad == 'mutating':
        b = s.bridge.bindings['workflow.save_project']
        s.wire.update(contract_sha256=b['contract_sha256'])
        s.wire['operation'].update(capability_id='workflow.save_project', workflow='save_project')
        s.wire = signed(s.wire, s.secret)
        raw = canonical_bytes(s.wire)
        sha = command_sha256(s.wire)
        h.paths.file('commands', s.revoked).write_bytes(raw)
        with h.database.transaction() as db:
            db.execute(
                'UPDATE commands_v4 SET raw_bytes=?,command_sha256=? WHERE request_id=?',
                (raw, sha, s.revoked),
            )
            db.execute(
                'UPDATE permits_v4 SET command_sha256=? WHERE request_id=?', (sha, s.revoked)
            )
        s.control.update(
            original_command_sha256=sha, raw_command_sha256=hashlib.sha256(raw).hexdigest()
        )
        s.control['signature'] = sign(s.control, s.secret)
        s.control_path.write_bytes(canonical_bytes(s.control))
    with pytest.raises(ValueError, match=reason):
        load(s, controls=bad != 'missing')
    assert Path(s.continuation['path']).read_bytes() == s.continuation_bytes
    assert [h.store.status(j) for j in s.jobs] == s.before_jobs
