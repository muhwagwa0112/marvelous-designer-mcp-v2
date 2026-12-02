"""Actual read-error projection into persisted plans/jobs; no native/UI actions."""

import json
from types import MethodType, SimpleNamespace
from uuid import uuid4

import pytest
import test_broker_plan_job
from test_broker_plan_job import plan_job

from marvd_mcp.broker import JobStore
from marvd_mcp.broker.worker import JobWorker, classify_job_result, read_failure_reason
from marvd_mcp.native_runtime import NativeSession
from marvd_mcp.read_failure_diagnostics import failure_fields, read_failure_diagnostic
from marvd_mcp.shared.codec import NativeCodec
from marvd_mcp.workflows.runner import WorkflowRunner

# Shared pytest fixtures, registered in this module under their own names.
wired = test_broker_plan_job.wired


def failed_result(request_id):
    return {
        'request_id': request_id,
        'reason_code': 'REQUEST_UNCERTAIN',
        'api_outcome': 'unknown',
        'transport_state': 'uncertain',
        'effect_state': 'unknown',
        'postcondition_state': 'unavailable',
        'result': {'secret': 'PAYLOAD-SECRET'},
        'raw_config': 'CONFIG-SECRET',
    }


def wake(request_id):
    return {
        'request_id': request_id,
        'attempts': 2,
        'reason_code': 'UI_WORKER_TIMEOUT',
        'trigger_attempted': True,
        'window_evidence': {'title': 'PRIVATE-TITLE'},
        'ui_worker_diagnostic': {
            'stages': ['dependency_import', 'menu_roots'],
            'frames': [
                {'file': 'C:/private-account/ui_worker.py', 'line': 128, 'function': 'roots'}
            ],
            'raw_stderr': 'SECRET-STDERR',
            'locals': {'token': 'TOKEN-SECRET'},
        },
    }


def install_read(backend):
    request_id = str(uuid4())
    backend.current_native_budget = None
    backend.wake_evidence = wake(request_id)
    backend.operation = NativeSession.operation
    backend.call = lambda operation: failed_result(request_id)
    backend.read = MethodType(NativeSession.read, backend)
    return request_id


def test_read_reason_type_and_unknown_classification_unchanged():
    session = SimpleNamespace()
    request_id = install_read(session)
    with pytest.raises(ValueError) as caught:
        session.read('list_fabrics')
    error = caught.value
    assert type(error) is ValueError and str(error) == 'REQUEST_UNCERTAIN'
    assert read_failure_reason(error) == read_failure_reason(ValueError('REQUEST_UNCERTAIN'))
    assert classify_job_result(None, exception=error, mutation=True) == classify_job_result(
        None, exception=ValueError('REQUEST_UNCERTAIN'), mutation=True
    )
    diagnostic = failure_fields(error)['host_failure_diagnostic']
    assert diagnostic['request_id'] == request_id and diagnostic['sdk_entry'] == 'unknown'
    assert diagnostic['wake']['reason_code'] == 'UI_WORKER_TIMEOUT'
    assert diagnostic['wake']['ui_worker_diagnostic']['frames'] == [
        {'file': 'ui_worker.py', 'line': 128, 'function': 'roots'}
    ]
    assert not diagnostic['authoritative']


def test_direct_native_return_failure_keeps_original_request_and_wake():
    from marvd_mcp.fabric_checkpoint import returned

    request_id = str(uuid4())
    result = {**failed_result(request_id), 'transport_meta': {'wake': wake(request_id)}}
    with pytest.raises(ValueError, match='FABRIC_CHECKPOINT_NATIVE_OUTCOME_UNSETTLED') as caught:
        returned(result)
    diagnostic = failure_fields(caught.value)['host_failure_diagnostic']
    assert diagnostic['request_id'] == request_id
    assert diagnostic['wake']['reason_code'] == 'UI_WORKER_TIMEOUT'
    assert diagnostic['reported_result_axes']['effect_state'] == 'unknown'
    assert 'PAYLOAD-SECRET' not in json.dumps(diagnostic)


def test_partial_plan_persists_read_diagnostic_into_job_after_session_closes(
    tmp_path, wired, grant_mutation
):
    backend, bridge, runtime = wired
    request_id = install_read(backend)
    backend.inspect_fabric = lambda ref: backend.read('list_fabrics')
    store = JobStore(tmp_path / 'broker')
    job = store.submit('domain.plan', grant_mutation(store, plan_job()['request']))
    result = JobWorker(store).run_once()
    assert result['state'] == 'failed' and result['result']['effect_state'] == 'partial'
    assert result['result']['reason_code'] == 'REQUEST_UNCERTAIN'
    assert (
        len(result['result']['completed_steps']) == 1
        and backend.state['patterns'][0]['name'] == 'Bodice'
    )
    assert runtime.closed
    backend.wake_evidence = None
    persisted = store.status(job['job_id'])['result']
    assert persisted['host_failure_diagnostic']['request_id'] == request_id
    plan = WorkflowRunner(backend, bridge.root / 'plans', bridge.secret).get(persisted['plan_id'])
    assert plan['host_failure_diagnostic'] == persisted['host_failure_diagnostic']
    assert plan['reason_code'] == 'REQUEST_UNCERTAIN' and plan['status'] == 'failed'


def test_read_batch_persists_unknown_without_extra_calls(tmp_path, wired):
    backend, _, runtime = wired
    request_id = install_read(backend)
    store = JobStore(tmp_path / 'broker')
    job = store.submit(
        'domain.read',
        {
            'deployment': 'D:/fixture/deployment.json',
            'pid': 1,
            'workflows': ['list_fabrics', 'list_patterns'],
        },
    )
    settled = JobWorker(store).run_once()
    assert settled['state'] == 'unknown'
    result = store.status(job['job_id'])['result']
    assert result['reason_code'] == 'READ_STOPPED_AFTER_TRANSPORT_FAILURE' and result['calls'] == 1
    assert (
        result['field_errors']['list_fabrics']['host_failure_diagnostic']['request_id']
        == request_id
    )
    assert runtime.closed


def test_uncaught_read_exception_persists_worker_diagnostic(tmp_path):
    session = SimpleNamespace()
    request_id = install_read(session)
    store = JobStore(tmp_path / 'broker')
    job = store.submit('domain.read', {})
    settled = JobWorker(store, runner=lambda job: session.read('list_fabrics')).run_once()
    assert settled['state'] == 'unknown' and settled['result']['error'] == 'ValueError'
    assert settled['result']['error_message'] == 'REQUEST_UNCERTAIN'
    assert (
        store.status(job['job_id'])['result']['host_failure_diagnostic']['request_id'] == request_id
    )


def test_redaction_bounding_and_stale_request_refusal():
    request_id = str(uuid4())
    source = wake(request_id)
    source['worker_replies'] = [
        {
            **source,
            'attempt': 999,
            'ui_worker_diagnostic': {
                'frames': source['ui_worker_diagnostic']['frames'] * 10000,
                'stages': ['menu_roots'] * 10000,
                'config': 'SECRET-CONFIG',
            },
        }
    ] * 10000
    diagnostic = read_failure_diagnostic(failed_result(request_id), source)
    raw = json.dumps(diagnostic)
    assert len(raw) < 256000 and len(diagnostic['wake']['worker_replies']) == 16
    assert all(
        len(r['ui_worker_diagnostic']['frames']) <= 32 for r in diagnostic['wake']['worker_replies']
    )
    assert not any(
        s in raw for s in ['SECRET', 'private-account', 'PRIVATE-TITLE', 'PAYLOAD', 'CONFIG']
    )
    assert 'wake' not in read_failure_diagnostic(failed_result(str(uuid4())), source)


def test_success_and_diagnostic_failure_do_not_change_read_behavior(monkeypatch):
    value = {'ok': [1, 2]}
    session = SimpleNamespace(
        call=lambda op: {'api_outcome': 'success', 'result': NativeCodec().encode(value)},
        operation=NativeSession.operation,
    )
    assert NativeSession.read(session, 'list_fabrics') == value
    assert not hasattr(session, 'host_failure_diagnostic')
    install_read(session)

    def broken(*args):
        raise RuntimeError('diagnostic broken')

    monkeypatch.setattr('marvd_mcp.read_failure_diagnostics.attach_read_failure', broken)
    with pytest.raises(ValueError, match='^REQUEST_UNCERTAIN$'):
        session.read('list_fabrics')
    assert failure_fields(ValueError('plain')) == {}


def test_v4_trigger_retains_sanitized_worker_reply_without_retry_change(monkeypatch):
    request_id = str(uuid4())
    reply = wake(request_id)
    monkeypatch.setattr(
        'marvd_mcp.shared.bootstrap.retire_expired_bootstrap_intent', lambda *a, **k: None
    )
    calls = []
    ui = SimpleNamespace(timeout=None, invoke_dispatcher=lambda rid: calls.append(rid) or reply)
    session = SimpleNamespace(
        bridge=SimpleNamespace(deployment={'sidecar_path': 'unused'}, secret=b'test'),
        instance=SimpleNamespace(pid=1),
        ui=ui,
        wake_evidence=None,
    )
    NativeSession._v4_trigger(session, request_id, 8)
    assert calls == [request_id] and session.wake_evidence['attempts'] == 1
    assert session.wake_evidence['worker_replies'][0]['reason_code'] == 'UI_WORKER_TIMEOUT'
    assert session.wake_evidence['worker_replies'][0]['ui_worker_diagnostic']['stack_observed']


def test_v4_trigger_redelivers_once_when_the_click_delivered_no_entry_input(monkeypatch):
    """A click that opened no menu cannot have triggered the entry: it is re-delivered once."""
    request_id = str(uuid4())
    monkeypatch.setattr(
        'marvd_mcp.shared.bootstrap.retire_expired_bootstrap_intent', lambda *a, **k: None
    )
    sleeps = []
    replies = [
        {
            'request_id': request_id,
            'reason_code': 'UI_TARGET_NOT_FOUND',
            'trigger_attempted': False,
            'ui_worker_diagnostic': {'stages': ['plugin_menu_input', 'menu_popup_absent']},
        },
        {'request_id': request_id, 'reason_code': None, 'trigger_attempted': True},
    ]
    calls = []
    ui = SimpleNamespace(
        timeout=None,
        invoke_dispatcher=lambda rid: (
            calls.append(rid) or replies[min(len(calls) - 1, len(replies) - 1)]
        ),
    )
    session = SimpleNamespace(
        bridge=SimpleNamespace(deployment={'sidecar_path': 'unused'}, secret=b'test'),
        instance=SimpleNamespace(pid=1),
        ui=ui,
        wake_evidence=None,
    )
    monkeypatch.setattr('marvd_mcp.native_runtime.time.sleep', lambda delay: sleeps.append(delay))
    NativeSession._v4_trigger(session, request_id, 8)
    assert calls == [request_id, request_id] and session.wake_evidence['attempts'] == 2
    assert sleeps == [0.75]
    assert session.wake_evidence['reason_code'] is None
    assert session.wake_evidence['worker_replies'][0]['reason_code'] == 'UI_TARGET_NOT_FOUND'


def _focus_reply(request_id, *, entry_clicked=False, reason='UI_FOCUS_MISMATCH'):
    return {
        'request_id': request_id,
        'reason_code': reason,
        'trigger_attempted': True,
        'observation': {
            'kind': 'unsigned_focus_observation',
            'expected_owner': 11,
            'foreground_hwnd': 22,
            'foreground_pid': 33,
            'foreground_root_owner': 22,
            'allow_owned_popup': True,
            'foreground_null': False,
            'foreground_same_process': False,
            'foreground_image': 'Claude.exe',
            'foreground_class': 'Chrome_WidgetWin_1',
            'title': 'PRIVATE-TITLE',
        },
        'ui_worker_diagnostic': {
            'stages': ['menu_popup_open', 'entry_selector'],
            'transport_trace': {
                'request_id': request_id,
                'dispatcher_entry_input_attempted': entry_clicked,
                'events': [],
            },
        },
    }


def _queue_session(tmp_path, request_id, replies, *, others=()):
    from marvd_mcp.ipc_v4 import CommandPaths
    from marvd_mcp.shared.protocol import InstanceIdentity

    instance = InstanceIdentity(
        pid=1,
        process_created_at='2026-09-28T00:00:00+00:00',
        executable_identity='a' * 64,
        plugin_session_nonce=str(uuid4()),
    )
    paths = CommandPaths(tmp_path / 'queue', instance)
    paths.ensure()
    for rid in (request_id, *others):
        paths.file('commands', rid).write_text('{}', encoding='utf-8')
    calls = []
    ui = SimpleNamespace(
        timeout=None,
        invoke_dispatcher=lambda rid: (
            calls.append(rid) or replies[min(len(calls) - 1, len(replies) - 1)]
        ),
    )
    session = SimpleNamespace(
        bridge=SimpleNamespace(
            deployment={'sidecar_path': 'unused'}, secret=b'test', root=tmp_path
        ),
        instance=instance,
        ui=ui,
        wake_evidence=None,
    )
    return session, calls


def test_focus_refusal_before_entry_click_rewakes_only_the_sole_pending_request(
    tmp_path, monkeypatch
):
    request_id = str(uuid4())
    monkeypatch.setattr(
        'marvd_mcp.shared.bootstrap.retire_expired_bootstrap_intent', lambda *a, **k: None
    )
    monkeypatch.setattr('marvd_mcp.native_runtime.time.sleep', lambda delay: None)
    session, calls = _queue_session(
        tmp_path,
        request_id,
        [
            _focus_reply(request_id),
            {'request_id': request_id, 'reason_code': None, 'trigger_attempted': True},
        ],
    )
    NativeSession._v4_trigger(session, request_id, 8)
    assert calls == [request_id, request_id] and session.wake_evidence['reason_code'] is None
    decision = session.wake_evidence['rewake_decisions'][0]
    assert decision['allowed'] is True and decision['pending_requests'] == [request_id]
    focus = session.wake_evidence['worker_replies'][0]['focus_observation']
    assert focus['foreground_image'] == 'Claude.exe' and focus['foreground_same_process'] is False
    assert 'PRIVATE-TITLE' not in json.dumps(session.wake_evidence['worker_replies'])


@pytest.mark.parametrize('case', ['entry_clicked', 'other_pending', 'other_reason'])
def test_focus_refusal_is_not_rewoken_outside_the_exact_scope(tmp_path, monkeypatch, case):
    request_id = str(uuid4())
    monkeypatch.setattr(
        'marvd_mcp.shared.bootstrap.retire_expired_bootstrap_intent', lambda *a, **k: None
    )
    monkeypatch.setattr('marvd_mcp.native_runtime.time.sleep', lambda delay: None)
    reply = _focus_reply(
        request_id,
        entry_clicked=case == 'entry_clicked',
        reason='UI_TARGET_AMBIGUOUS' if case == 'other_reason' else 'UI_FOCUS_MISMATCH',
    )
    session, calls = _queue_session(
        tmp_path, request_id, [reply], others=(str(uuid4()),) if case == 'other_pending' else ()
    )
    NativeSession._v4_trigger(session, request_id, 8)
    assert calls == [request_id]
    assert session.wake_evidence['rewake_decisions'][0]['allowed'] is False


def _state_db(root, request_id, step, state='issued'):
    import sqlite3

    with sqlite3.connect(root / 'state-v3.sqlite3') as db:
        db.execute(
            'CREATE TABLE IF NOT EXISTS commands_v4 (request_id TEXT, step_id TEXT, state TEXT)'
        )
        db.execute('INSERT INTO commands_v4 VALUES (?,?,?)', (request_id, step, state))


@pytest.mark.parametrize(
    'step,effects,others,allowed',
    [
        ('workflow.scene_info', ['scene_read'], (), True),
        ('api.pattern_api.ExportPatternJSON', ['scene_read', 'file_write'], (), True),
        ('workflow.scene_info', ['scene_read'], ('other',), False),
    ],
)
def test_retrigger_only_a_sole_pending_never_entered_command(
    tmp_path, monkeypatch, step, effects, others, allowed
):
    """r35/r39/r49: a read that MD never picked up stranded its job; one more wake is safe
    for a read.
    """
    request_id = str(uuid4())
    session, calls = _queue_session(
        tmp_path,
        request_id,
        [{'reason_code': None, 'trigger_attempted': True}],
        others=tuple(str(uuid4()) for _ in others),
    )
    session.bridge.bindings = {step: {'effects': effects}}
    session.wake_evidence = {}
    _state_db(tmp_path, request_id, step)
    monkeypatch.setattr(
        'marvd_mcp.shared.bootstrap.retire_expired_bootstrap_intent', lambda *a, **k: None
    )
    decision = NativeSession._v4_retrigger(session, request_id, 8)
    assert decision['allowed'] is allowed and (calls == [request_id]) is allowed
    assert session.wake_evidence['retrigger_decisions'][-1]['allowed'] is allowed


def test_client_retriggers_once_while_the_command_stays_issued():
    from marvd_mcp.native_runtime import RETRIGGER_AFTER_SECONDS, _retriggering_client_class

    cls = _retriggering_client_class()
    client = object.__new__(cls)
    clock = {'t': 0.0}
    client.monotonic = lambda: clock['t']
    client.sleep = lambda d: clock.__setitem__('t', clock['t'] + 1.0)
    client.observe = lambda rid: {'transport_state': 'uncertain'}
    client.execution = SimpleNamespace(
        command=lambda rid: {'state': 'issued'}, mark_unknown=lambda *a, **k: None
    )
    client.outcome = lambda rid, **k: {'transport_state': 'uncertain', 'reason': k.get('reason')}
    client._entry_state = lambda rid: 'not_entered'
    retriggers = []
    client.retrigger = lambda rid, budget: retriggers.append((rid, budget))
    result = client._wait('r', RETRIGGER_AFTER_SECONDS * 3)
    assert len(retriggers) == 1 and result['reason'] == 'REQUEST_UNCERTAIN'


def test_retrigger_refuses_a_command_that_already_entered(tmp_path, monkeypatch):
    request_id = str(uuid4())
    session, calls = _queue_session(
        tmp_path, request_id, [{'reason_code': None, 'trigger_attempted': True}]
    )
    session.bridge.bindings = {'workflow.scene_info': {'effects': ['scene_read']}}
    session.wake_evidence = {}
    _state_db(tmp_path, request_id, 'workflow.scene_info', state='entering')
    assert NativeSession._v4_retrigger(session, request_id, 8)['allowed'] is False and calls == []
