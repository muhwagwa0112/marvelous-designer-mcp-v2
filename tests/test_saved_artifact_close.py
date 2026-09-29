"""Real signed sandbox save/import/control lineage; UI/SDK physical seams scripted."""

import hashlib
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import test_continuation_revoked_read
import test_late_fixture_completion

from marvd_mcp.broker import saved_artifact_close as saved
from marvd_mcp.broker import terminal_inspection as terminal
from marvd_mcp.broker.ownership import validate_policy_grant
from marvd_mcp.shared.codec import canonical_bytes, digest, sign
from marvd_mcp.shared.command_v4 import command_sha256, envelope_v4
from marvd_mcp.shared.protocol import iso_time, signed, timestamp
from scripts import native_driver_late_fixture as late

# Shared pytest fixtures, registered in this module under their own names.
continuation = test_continuation_revoked_read.continuation
complete = test_late_fixture_completion.complete


@pytest.fixture
def loaded(continuation, monkeypatch):
    s = continuation
    h = s.h
    source = s.baseline['result']['fixture']['artifact']
    target = Path(source['path']).with_name('edit-result.zprj')
    target.write_bytes(b'completed saved copy')
    artifact = {'path': str(target), 'sha256': hashlib.sha256(target.read_bytes()).hexdigest()}
    planid = str(uuid4())
    job = h.store.submit(
        'domain.plan',
        {
            'deployment': s.install['deployment_path'],
            'pid': h.identity.pid,
            'owned_fixture_ref': 'cdwo-owned',
            'output_path': str(target),
        },
    )['job_id']
    sr = s.send(
        'workflow.save_project',
        str(target),
        effect='applied',
        post='passed',
        artifacts=[{**artifact, 'verification_level': 'presence'}],
        job_id=job,
    )
    h.store.transition(job, 'completed', result={'plan_id': planid, 'status': 'completed'})
    patterns = [
        {'index': 0, 'name': 'A-edited', 'fabric_index': 0, 'area': 200.0},
        {'index': 1, 'name': 'B', 'fabric_index': 0, 'area': 200.0},
    ]
    for pattern in patterns:
        pattern['information'] = {'uuid': str(uuid4()), 'id': pattern['index']}
    fabrics = [{'index': 0, 'name': 'FA'}]
    plan = {
        'id': planid,
        'apply_status': 'completed',
        'save_result': {'valid': True, 'path': str(target), 'result': sr},
        'observed_after': {'patterns': patterns, 'fabrics': fabrics},
    }
    plan['signature'] = sign(plan, s.secret)
    (s.bridge.root / 'plans' / (planid + '.json')).write_bytes(canonical_bytes(plan))
    req = {
        'deployment': s.install['deployment_path'],
        'pid': h.identity.pid,
        'owned_fixture_ref': 'cdwo-owned',
        'payload': {'action': 'reopen', 'path': str(target)},
    }
    fj = h.store.submit('qualification.fixture', req)['job_id']
    runtime = {
        'md_build': 'test',
        'python_abi': 'test',
        'plugin_hash': 'test',
        'modules': {},
        'option_types': [],
    }
    s.send('workflow.runtime_manifest', runtime, job_id=fj)
    imported = s.send(
        'api.import_api.ImportZprjW',
        True,
        [str(target)],
        job_id=fj,
        effect='applied',
        post='passed',
    )
    scene = {
        'project_path': str(target),
        'project_name': target.stem,
        'version': None,
        'pattern_count': 2,
        'fabric_count': 1,
    }
    s.send('workflow.scene_info', scene, job_id=fj)
    s.send('workflow.list_patterns', patterns, kwargs={'details': True}, job_id=fj)
    s.send('workflow.list_fabrics', fabrics, job_id=fj)
    rid = str(uuid4())
    pid = str(uuid4())
    b = s.bridge.bindings['workflow.scene_info']
    grant = validate_policy_grant(s.bridge.job_context['policy_grant'])
    request = signed(
        {
            **h.request(request_id=rid),
            'document_id': s.session.document_id,
            'config_sha256': s.bridge.config_sha256,
            'contract_sha256': b['contract_sha256'],
            'deadline_at': iso_time(time.time() - 10),
            'operation': {
                'kind': 'workflow',
                'capability_id': 'workflow.scene_info',
                'module': None,
                'function': None,
                'workflow': 'scene_info',
                'args': [],
                'kwargs': {},
            },
        },
        s.secret,
    )
    fence = {
        'broker_instance_id': h.broker_id,
        'epoch': 1,
        'job_id': fj,
        'step_id': 'workflow.scene_info',
        'permit_id': pid,
        'request_id': rid,
        'document_generation': s.session.document_generation,
        'policy_grant_sha256': grant,
    }
    wire = envelope_v4(request, fence=fence, broker_root=h.authority, secret=s.secret)
    raw = canonical_bytes(wire)
    sha = command_sha256(wire)
    h.execution.record_command(
        request_id=rid,
        command_sha256=sha,
        raw_bytes=raw,
        instance_process_key=h.identity.key,
        plugin_nonce=h.identity.plugin_session_nonce,
        job_id=fj,
        step_id='workflow.scene_info',
        broker_id=h.broker_id,
        epoch=1,
        permit_id=pid,
        policy_hash=grant,
        document_id=s.session.document_id,
        document_generation=s.session.document_generation,
        expires_at=timestamp(request['deadline_at']),
    )
    h.paths.file('commands', rid).write_bytes(raw)

    def events():
        with h.database.connection() as db:
            return [
                dict(r)
                for r in db.execute(
                    'SELECT * FROM execution_events_v4 WHERE request_id=? ORDER BY seq', (rid,)
                )
            ]

    before = events()
    permit = h.execution.permit(rid)
    from marvd_mcp.shared.fence import InstanceGuard

    guard = InstanceGuard.for_instance(h.identity.to_dict(), timeout_ms=0)
    assert guard.acquire().acquired
    try:
        cancel = h.client.cancel_queued(rid, reason_code='AUTHORIZED_EXPIRED_FIXTURE_READ_CANCEL')
    finally:
        guard.release()
    source_manifest = s.sealed.parent / 'SOURCE_MANIFEST.json'
    source_manifest.write_bytes(b'{"source":"offline"}')
    with h.database.connection() as db:
        count = db.execute('SELECT COUNT(*) FROM receipts_v4').fetchone()[0]
    c = {
        'kind': 'guarded_host_expired_fixture_read_cancellation',
        'request_id': rid,
        'job_id': fj,
        'request': req,
        'request_digest': digest(req),
        'permit_id': pid,
        'original_command_sha256': sha,
        'raw_command_sha256': hashlib.sha256(raw).hexdigest(),
        'deadline': timestamp(request['deadline_at']),
        'original_events': before,
        'events_after': events(),
        'result': cancel,
        'after_command_state': 'revoked',
        'after_permit_state': 'revoked',
        'recorded_at': time.time(),
        'receipt_count': count,
        'permit_before': permit,
        'permit_before_sha256': digest(permit),
        'import_request_id': imported['request_id'],
        'import_command_sha256': h.execution.command(imported['request_id'])['command_sha256'],
        'import_receipt_ref': late.file_ref(h.paths.file('receipts', imported['request_id'])),
        'imported_artifact': artifact,
        'instance': h.identity.to_dict(),
        'config_sha256': s.bridge.config_sha256,
        'original_source_commit': s.baseline['source_commit'],
        'source_manifest_sha256': hashlib.sha256(source_manifest.read_bytes()).hexdigest(),
        'prior_control_sha256': late.file_ref(s.control_path)['sha256'],
        'source_sha256': source['sha256'],
    }
    c['signature'] = sign(c, s.secret)
    s.control2 = s.run / 'control2.json'
    s.control2.write_bytes(canonical_bytes(c))
    h.store.transition(fj, 'unknown', result={'reason_code': 'REQUEST_UNCERTAIN'})
    s.bridge.job_context = None
    s.bridge._owner = __import__('contextvars').ContextVar('owner', default=None)
    s.bridge.transactions = SimpleNamespace(owner=lambda i: None)
    s.bridge.deployment_path = Path(s.install['deployment_path'])
    s.inputs = dict(
        session=s.session,
        client=h.client,
        ownership=h.ownership,
        continuation_ref=s.continuation,
        host_control_refs=[late.file_ref(s.control_path), late.file_ref(s.control2)],
        installation=s.install,
        plan_id=planid,
    )
    s.values = [runtime, scene, patterns, fabrics, s.info]
    s.calls = []

    def call(op, **kw):
        ctx = s.bridge.job_context
        s.calls.append(op)
        return s.send(
            op['capability_id'],
            s.values[terminal._operations().index(op)],
            op['args'],
            kwargs=op['kwargs'],
            job_id=ctx['job_id'],
            generation=s.session.document_generation,
            policy_hash=validate_policy_grant(ctx['policy_grant'], mutation=False),
        )

    s.session.call = call
    from marvd_mcp.workorder.policy import resolve_execution_policy

    original = __import__(
        'marvd_mcp.broker.worker', fromlist=['JobWorker']
    ).JobWorker._resolve_policy

    def resolve(self, jid, kind, request):
        if kind != 'domain.read':
            return original(self, jid, kind, request)
        return resolve_execution_policy(
            job_kind=kind,
            request=request,
            installation_policy={
                'policy_id': 'terminal',
                'allowed_job_kinds': ['domain.read'],
                'allowed_output_roots': [],
            },
        )

    monkeypatch.setattr('marvd_mcp.broker.worker.JobWorker._resolve_policy', resolve)
    s.saved_job = job
    s.fixture_job = fj
    s.artifact = target
    return s


def prepare(s):
    return saved.prepare_saved_artifact_close(**s.inputs)['saved_artifact_ref']


def inspect(s, ref, previous=None):
    return terminal.inspect_saved_artifact_for_close(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        saved_artifact_ref=ref,
        previous_terminal_ref=previous,
    )


def test_saved_raw_copy_terminal_and_normal_close(loaded, monkeypatch):
    from test_terminal_inspection import exercise_terminal_close

    s = loaded
    old = s.h.store.status(s.fixture_job)
    ref = prepare(s)
    result = inspect(s, ref)
    proof = terminal.verify_terminal_inspection(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        terminal_ref=result['terminal_ref'],
    )
    assert (
        proof.restoration['baseline_kind'] == 'owned_saved_artifact'
        and not proof.restoration['full_catalog_restoration_claimed']
    )
    assert (
        len(proof.restoration['snapshot']['patterns']) == 2
        and len(proof.restoration['snapshot']['fabrics']) == 1
    )
    s.verification_inputs = {'saved_artifact_ref': ref}
    s.verification_result = proof.restoration
    assert s.h.ownership.state(s.h.identity.key)['document_trust'] == 'unknown'
    exercise_terminal_close(s, result, monkeypatch)
    assert s.h.ownership.state(s.h.identity.key)['document_trust'] == 'unknown'
    assert s.h.store.status(s.fixture_job) == old and len(s.calls) == 5


@pytest.mark.parametrize(
    'bad', ['missing_control', 'file_changed', 'save_incomplete', 'later_write']
)
def test_saved_baseline_refuses_unproven_ownership_or_state(loaded, bad):
    s = loaded
    if bad == 'missing_control':
        s.inputs['host_control_refs'] = s.inputs['host_control_refs'][:1]
    elif bad == 'file_changed':
        s.artifact.write_bytes(b'changed')
    elif bad == 'save_incomplete':
        s.h.store.transition(s.saved_job, 'unknown', result={})
    else:
        s.send(
            'api.fabric_api.AddFabric',
            2,
            [str(s.artifact)],
            job_id=s.fixture_job,
            effect='applied',
            post='passed',
        )
    with pytest.raises(ValueError):
        prepare(s)
    assert not s.calls


@pytest.mark.parametrize('bad', ['name', 'material', 'scene', 'uncertain', 'expiry'])
def test_saved_terminal_refuses_drift_failure_or_expiry(loaded, bad, monkeypatch):
    s = loaded
    ref = prepare(s)
    if bad == 'name':
        s.values[2] = [{**p, 'name': 'other'} for p in s.values[2]]
    elif bad == 'material':
        s.values[4] = {'rollWidth': 99, 'styleChipList': []}
    elif bad == 'scene':
        s.values[1] = {**s.values[1], 'project_path': 'D:/user.zprj'}
    elif bad == 'uncertain':
        s.session.call = lambda *a, **k: (_ for _ in ()).throw(ValueError('REQUEST_UNCERTAIN'))
    if bad != 'expiry':
        with pytest.raises(ValueError):
            inspect(s, ref)
    else:
        r = inspect(s, ref)
        now = time.time()
        monkeypatch.setattr(terminal.time, 'time', lambda: now + 61)
        with pytest.raises(ValueError, match='FRESHNESS_EXPIRED'):
            terminal.verify_terminal_inspection(
                session=s.session,
                client=s.h.client,
                ownership=s.h.ownership,
                terminal_ref=r['terminal_ref'],
            )


def test_terminal_rejects_foreign_writer_token(loaded):
    s = loaded
    ref = prepare(s)
    call = s.session.call

    def changed(op, **kw):
        result = call(op, **kw)
        if op == terminal._operations()[-1]:
            s.bridge._owner.set((s.session.instance, str(uuid4())))
        return result

    s.session.call = changed
    with pytest.raises(ValueError, match='SAVED_FOREIGN_WRITER'):
        inspect(s, ref)
