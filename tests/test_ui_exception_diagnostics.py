"""Caught UI exceptions across real worker serializers; fake menu IO, no live UI."""

import io
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_ui_open_nested_menu import Clock, run_phase
from test_ui_worker_diagnostics import client

from marvd_mcp import ui_worker as worker
from marvd_mcp.native_runtime import NativeSession
from marvd_mcp.read_failure_diagnostics import failure_fields, record_failure_fields
from marvd_mcp.shared.codec import canonical_bytes


class COMError(Exception):
    hresult = -2147220991


def provider_failure():
    # A real Python traceback with an approved provider basename and private path.
    exec(
        compile(
            "def probe():\n    raise cause\nprobe()",
            'C:/private-secret/uia_element_info.py',
            'exec',
        ),
        {'cause': COMError('credential-message-never-retain')},
    )


def worker_response(monkeypatch, action):
    rid = str(uuid4())
    payload = {
        'action': 'dispatcher',
        'request_id': rid,
        'instance': client().instance,
        'owner_hwnd': None,
        'timeout': 8,
        'bootstrap': None,
    }
    output = io.BytesIO()
    with monkeypatch.context() as context:
        context.setattr(
            worker.sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(canonical_bytes(payload)))
        )
        context.setattr(worker.sys, 'stdout', SimpleNamespace(buffer=output))
        context.setattr(worker, '_arm_timeout_trace', lambda budget: False)
        context.setattr(worker, 'invoke_bounded_action', lambda payload: action())
        worker._worker_main()
    return json.loads(output.getvalue())


def test_generic_nested_exception_survives_worker_parent_and_read_failure(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(worker, 'time', clock)
    original = worker.resolve_scoped_selector

    def select(*args, **kwargs):
        if kwargs.get('excluded_runtime_id') is not None:
            provider_failure()
        return original(*args, **kwargs)

    monkeypatch.setattr(worker, 'resolve_scoped_selector', select)
    run, state = run_phase('closed', clock=clock)
    reply = worker_response(monkeypatch, run)
    assert state['events'] == ['top']
    assert reply['reason_code'] == 'UI_TRIGGER_UNCERTAIN' and reply['trigger_attempted'] is True
    assert reply['action_verified'] is False
    reply = worker._with_diagnostic(reply, b'MARVD_UI_STAGE nested_selector\n')
    rid = reply['request_id']
    calls = []
    monkeypatch.setattr(
        'marvd_mcp.shared.bootstrap.retire_expired_bootstrap_intent', lambda *a, **k: None
    )
    session = SimpleNamespace(
        bridge=SimpleNamespace(deployment={'sidecar_path': 'unused'}, secret=b'test'),
        instance=SimpleNamespace(pid=1),
        ui=SimpleNamespace(invoke_dispatcher=lambda request_id: calls.append(request_id) or reply),
        current_native_budget=None,
        wake_evidence=None,
        operation=NativeSession.operation,
    )
    NativeSession._v4_trigger(session, rid, 8)
    session.call = lambda op: {
        'request_id': rid,
        'api_outcome': 'unknown',
        'transport_state': 'uncertain',
        'effect_state': 'unknown',
        'reason_code': 'REQUEST_UNCERTAIN',
        'transport_meta': {'wake': session.wake_evidence},
    }
    with pytest.raises(ValueError, match='^REQUEST_UNCERTAIN$') as caught:
        NativeSession.read(session, 'list_patterns', {'details': True})
    durable = record_failure_fields(failure_fields(caught.value))['host_failure_diagnostic']
    details = durable['wake']['ui_worker_diagnostic']['caught_exception']
    cause = next(row for row in details['exceptions'] if row['exception_type'] == 'COMError')
    assert cause['hresult'] == -2147220991
    assert any(
        f['file'] == 'uia_element_info.py' and f['function'] == 'probe' for f in cause['frames']
    )
    text = json.dumps(durable)
    assert 'credential-message' not in text and 'private-secret' not in text and 'C:/' not in text
    assert calls == [rid] and durable['sdk_entry'] == 'unknown' and not details['authoritative']


@pytest.mark.parametrize('hresult', [True, '0x80000001', 2**40, None])
def test_hresult_requires_actual_bounded_integer(hresult):
    error = COMError('do not retain')
    error.hresult = hresult
    detail = worker._caught_exception(error)
    assert 'hresult' not in detail['exceptions'][0]


def test_structured_exception_diagnostic_is_strict_and_bounded():
    row = {
        'exception_type': 'COMError',
        'hresult': -1,
        'message': 'secret-message',
        'locals': {'password': 'secret'},
        'frames': [
            {'file': 'ui_worker.py', 'line': 1, 'function': 'resolve_nested', 'locals': 'secret'}
        ]
        * 10000,
    }
    raw = {'exceptions': [row] * 1000}
    safe = worker.sanitize_caught_exception(raw)
    assert len(safe['exceptions']) == 4 and sum(len(r['frames']) for r in safe['exceptions']) == 32
    assert safe['truncated'] and len(json.dumps(safe)) < 10000 and 'secret' not in json.dumps(safe)
    rejected = worker.sanitize_caught_exception(
        {
            'exceptions': [
                {
                    'exception_type': 'COMError',
                    'frames': [
                        {'file': 'C:/secret/ui_worker.py', 'line': 1, 'function': 'x'},
                        {'file': 'unapproved_secret.py', 'line': 1, 'function': 'x'},
                    ],
                }
            ]
        }
    )
    assert rejected['exceptions'][0]['frames'] == []


@pytest.mark.parametrize('failure', [False, True])
def test_unavailable_exception_diagnostic_does_not_change_worker_result(monkeypatch, failure):
    def unavailable(error):
        raise RuntimeError('diagnostic-secret')

    monkeypatch.setattr(worker, '_caught_exception', unavailable)

    def action():
        if failure:
            raise RuntimeError('native-secret')
        return worker.collect_action_evidence(str(uuid4()), None, attempted=True)

    reply = worker_response(monkeypatch, action)
    assert reply['reason_code'] == ('UI_WORKER_UNCERTAIN' if failure else None)
    assert reply['trigger_attempted'] is True and reply['action_verified'] is False
    assert 'secret' not in json.dumps(reply)
