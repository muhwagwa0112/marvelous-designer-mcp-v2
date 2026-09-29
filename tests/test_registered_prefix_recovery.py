"""Exact signed six-write prefix and real public CAS; SDK/OS are sandbox seams."""

import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import test_registered_recovery
from test_registered_recovery import exercise_restore

from marvd_mcp.broker import registered_prefix_recovery as prefix
from marvd_mcp.broker.ownership import validate_policy_grant
from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.shared.command_v4 import command_sha256, envelope_v4
from marvd_mcp.shared.protocol import iso_time, signed, timestamp

# Shared pytest fixtures, registered in this module under their own names.
registered = test_registered_recovery.registered


@pytest.fixture
def pending(tmp_path, monkeypatch):
    s = registered.__wrapped__(tmp_path, monkeypatch, SimpleNamespace(param='prefix'))
    h = s.h
    context = __import__('json').loads(Path(s.registration['path']).read_bytes())['value'][
        'job_context'
    ]
    grant = validate_policy_grant(context['policy_grant'])
    rid = str(uuid4())
    permit = str(uuid4())
    b = s.bridge.bindings['workflow.list_patterns']
    request = signed(
        {
            **h.request(request_id=rid),
            'document_id': s.session.document_id,
            'config_sha256': s.bridge.config_sha256,
            'contract_sha256': b['contract_sha256'],
            'deadline_at': iso_time(time.time() - 10),
            'operation': {
                'kind': 'workflow',
                'capability_id': 'workflow.list_patterns',
                'workflow': 'list_patterns',
                'module': None,
                'function': None,
                'args': [],
                'kwargs': {'details': True},
            },
        },
        s.secret,
    )
    fence = {
        'broker_instance_id': h.broker_id,
        'epoch': 1,
        'job_id': h.job_id,
        'step_id': 'workflow.list_patterns',
        'permit_id': permit,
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
        job_id=h.job_id,
        step_id='workflow.list_patterns',
        broker_id=h.broker_id,
        epoch=1,
        permit_id=permit,
        policy_hash=grant,
        document_id=s.session.document_id,
        document_generation=s.session.document_generation,
        expires_at=timestamp(request['deadline_at']),
    )
    h.paths.file('commands', rid).write_bytes(raw)
    s.pending = rid
    s.wire = wire
    return s


def args(s):
    return dict(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        registration_ref=s.registration,
    )


def cancel(s):
    return prefix.cancel_expired_registered_prefix_read(**args(s), request_id=s.pending)[
        'host_control_ref'
    ]


def test_actual_six_success_prefix_cancel_and_full_restore(pending):
    s = pending
    old = s.h.store.status(s.h.job_id)
    owner = s.h.ownership.state(s.h.identity.key)
    assert owner['native_state'] == 'idle' and owner['document_trust'] == 'unknown'
    control = cancel(s)
    assert s.h.store.status(s.h.job_id) == old and s.h.ownership.state(s.h.identity.key) == owner
    proof = prefix.prepare_registered_prefix_recovery(**args(s), host_control_ref=control)
    assert (
        proof['recovery_basis'] == 'compiled_six_write_prefix'
        and len(proof['created_patterns']) == 2
    )
    assert not {'failed_request_id', 'failed_receipt', 'replace_source_ref'} & proof.keys()
    assert not s.h.paths.file('receipts', s.pending).exists()
    result, verified = exercise_restore(
        s,
        recover=lambda **kw: prefix.recover_registered_prefix_checkpoint(
            **kw, host_control_ref=control
        ),
    )
    assert (
        result['status'] == 'restored_registered_checkpoint'
        and verified['status'] == 'verified_registered_restoration'
    )
    assert (
        s.h.store.status(s.h.job_id) == old
        and s.h.ownership.state(s.h.identity.key)['document_trust'] == 'unknown'
    )


@pytest.mark.parametrize(
    'bad,reason',
    [
        ('mutating', 'STOP_NOT_READ_ONLY'),
        ('entered', 'ENTERED_OR_UNSETTLED'),
        ('notexpired', 'NOT_EXPIRED'),
        ('scope', 'PENDING_AUTHORITY'),
        ('foreign', 'STOP_SCOPE'),
        ('checkpoint', 'CHECKPOINT_CHANGED'),
    ],
)
def test_prefix_cancel_refuses_without_state_changes(pending, bad, reason):
    s = pending
    h = s.h
    if bad in {'mutating', 'notexpired', 'scope', 'foreign'}:
        if bad == 'mutating':
            s.wire['operation'].update(
                capability_id='workflow.save_project', workflow='save_project'
            )
        elif bad == 'notexpired':
            s.wire['deadline_at'] = iso_time(time.time() + 600)
        elif bad == 'scope':
            s.wire['config_sha256'] = 'f' * 64
        else:
            s.wire['fence']['job_id'] = str(uuid4())
        s.wire = signed(s.wire, s.secret)
        raw = canonical_bytes(s.wire)
        sha = command_sha256(s.wire)
        h.paths.file('commands', s.pending).write_bytes(raw)
        with h.database.transaction() as db:
            db.execute(
                'UPDATE commands_v4 SET raw_bytes=?,command_sha256=? WHERE request_id=?',
                (raw, sha, s.pending),
            )
            db.execute(
                'UPDATE permits_v4 SET command_sha256=?,expires_at=? WHERE request_id=?',
                (sha, timestamp(s.wire['deadline_at']), s.pending),
            )
    elif bad == 'checkpoint':
        Path(s.cp['path']).write_bytes(b'changed')
    else:
        with h.database.transaction() as db:
            db.execute(
                "UPDATE permits_v4 SET state='entered',entered_at=? WHERE request_id=?",
                (time.time(), s.pending),
            )
    before = (
        h.execution.command(s.pending),
        h.execution.permit(s.pending),
        h.store.status(h.job_id),
        h.ownership.state(h.identity.key),
    )
    with pytest.raises(ValueError, match=reason):
        cancel(s)
    assert before == (
        h.execution.command(s.pending),
        h.execution.permit(s.pending),
        h.store.status(h.job_id),
        h.ownership.state(h.identity.key),
    )


def test_prefix_fresh_scope_drift_stops_before_import(pending, monkeypatch):
    from marvd_mcp.broker import registered_recovery as recovery

    s = pending
    ref = cancel(s)
    called = []
    original = recovery._check_current_scope

    def changed(session, proof, current, info):
        current['patterns'][0]['name'] = 'user-edit'
        return original(session, proof, current, info)

    monkeypatch.setattr(recovery, '_check_current_scope', changed)
    # The restore helper configures a scripted session; observe import independently.
    original_restore = s.session.restore
    s.session.restore = lambda cp: (called.append(cp), original_restore(cp))[1]
    with pytest.raises(ValueError, match='CURRENT_PATTERNS_CHANGED'):
        exercise_restore(
            s,
            recover=lambda **kw: prefix.recover_registered_prefix_checkpoint(
                **kw, host_control_ref=ref
            ),
        )
    assert called == [] and s.h.store.status(s.h.job_id)['state'] == 'unknown'


def test_prefix_operator_reads_only_original_checkpoint_and_blocks_sdk_in_cancel(pending):
    import sys

    import marvd_mcp
    from marvd_mcp.native_runtime import NativeSession
    from scripts.registered_recovery_operator import build_registered_prefix_guards

    s = pending
    phase = {'name': 'cancel_registered_prefix'}
    audit, profile, provenance = build_registered_prefix_guards(
        **args(s),
        phase=phase,
        request_id=s.pending,
        expected_python=sys.executable,
        expected_package_root=Path(marvd_mcp.__file__).parent,
    )
    for ref in provenance['expected_inputs']:
        audit('open', (ref['path'], 'r', 0))
    with pytest.raises(ValueError, match='INPUT_FORBIDDEN'):
        audit('open', (str(s.source), 'r', 0))
    with pytest.raises(ValueError, match='SDK_OUTSIDE_RECOVERY'):
        profile(
            SimpleNamespace(
                f_code=NativeSession.call.__code__,
                f_locals={'operation': {'capability_id': 'workflow.scene_info'}},
            ),
            'call',
            None,
        )
    with pytest.raises(ValueError, match='OUTSIDE_RECOVERY'):
        audit('subprocess.Popen', (None, 'unexpected', None, None))
