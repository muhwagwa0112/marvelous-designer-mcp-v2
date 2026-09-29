"""Offline child/parent/report contracts; no MD/UI input."""

import json
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp import ui_worker as ui
from marvd_mcp.read_failure_diagnostics import read_failure_diagnostic, record_failure_fields


def test_partial_selector_keeps_original_exception_without_repeating_getters():
    calls = []

    class Item:
        element_info = SimpleNamespace(control_type='MenuItem', runtime_id=[1])

        def children(self):
            return []

        def window_text(self):
            calls.append('title')
            return 'private garment title'

        def is_visible(self):
            calls.append('visible')
            return True

        def is_enabled(self):
            calls.append('enabled')
            raise OSError('private path')

    with pytest.raises(OSError) as caught:
        ui.resolve_scoped_selector(
            [Item()], titles={'Plugin'}, deadline=time.monotonic() + 8, diagnostic='nested'
        )
    assert calls == ['title', 'visible', 'enabled']
    observation = caught.value.observation
    assert observation['substep'] == 'enabled'
    assert observation['candidates'] == [
        {
            'label': '<other_menu_label>',
            'control_type': 'MenuItem',
            'visible': True,
            'enabled': None,
        }
    ]
    try:
        raise ui.UIWorkerError('UI_TRIGGER_UNCERTAIN', delivery_uncertain=True) from caught.value
    except ui.UIWorkerError as error:
        reply = ui._with_caught_exception({}, error)
    assert reply['selector_observation'] == observation
    assert 'private' not in json.dumps(reply)


def test_one_clock_and_trace_survive_all_report_projections(monkeypatch, capsys):
    rid = str(uuid4())
    monkeypatch.setattr(ui, '_diagnostic_active', True)
    monkeypatch.setattr(ui, '_diagnostic_stage_count', 0)
    monkeypatch.setattr(
        ui,
        '_diagnostic_context',
        {'request_id': rid, 'start_ns': 1000000000, 'deadline_ns': 9000000000, 'events': []},
    )
    ticks = iter([2000000000, 3000000000, 8000000000])
    monkeypatch.setattr(ui.time, 'monotonic_ns', lambda: next(ticks))
    for phase in ('focus', 'plugin_menu_input', 'nested_selector'):
        ui._diagnostic_stage(phase)
    raw = capsys.readouterr().err.encode()
    reply = ui._with_diagnostic({'request_id': rid}, raw)
    report = read_failure_diagnostic({'request_id': rid}, {**reply, 'attempts': 1})
    second = record_failure_fields({'host_failure_diagnostic': report})['host_failure_diagnostic']
    trace = second['wake']['ui_worker_diagnostic']['transport_trace']
    assert [e['remaining_budget_ms'] for e in trace['events']] == [7000, 6000, 1000]
    assert trace['request_id'] == rid and trace['top_menu_input_attempted']
    assert not trace['dispatcher_entry_input_attempted'] and trace['sdk_entry'] == 'unknown'


def test_trace_limits_types_and_exception_budget():
    event = {
        'sequence': 0,
        'phase': 'focus',
        'monotonic_ns': 1,
        'elapsed_ms': 0,
        'remaining_budget_ms': 8000,
    }
    rows = [{**event, 'sequence': i} for i in range(100)]
    trace = ui.sanitize_transport_trace({'request_id': str(uuid4()), 'events': rows})
    assert len(trace['events']) == 64 and trace['truncated']
    rows[0]['sequence'] = False
    assert ui.sanitize_transport_trace({'request_id': str(uuid4()), 'events': rows})['events'] == []
    exc = ui.sanitize_caught_exception(
        {
            'exceptions': [
                {
                    'exception_type': 'OSError',
                    'hresult': True,
                    'frames': [{'file': 'ui_worker.py', 'line': 1, 'function': 'run'}] * 50,
                }
            ]
            * 5
        }
    )
    assert len(exc['exceptions']) == 4 and exc['truncated']
    assert sum(len(e['frames']) for e in exc['exceptions']) <= 32
    assert all('hresult' not in e for e in exc['exceptions'])
    assert len(json.dumps({'trace': trace, 'exception': exc}).encode()) < 32768


def test_incident_wake_never_redelivers_preinput_failure(monkeypatch):
    import marvd_mcp.shared.bootstrap as bootstrap
    from marvd_mcp.native_runtime import NativeSession

    calls = []
    monkeypatch.setattr(bootstrap, 'retire_expired_bootstrap_intent', lambda *a, **k: None)
    session = object.__new__(NativeSession)
    session._incident_probe = True
    session.bridge = SimpleNamespace(deployment={'sidecar_path': 'unused'}, secret=b'test')
    session.instance = SimpleNamespace(pid=123)
    session.ui = SimpleNamespace(
        invoke_dispatcher=lambda rid: (
            calls.append(rid) or {'reason_code': 'UI_TARGET_NOT_FOUND', 'trigger_attempted': False}
        )
    )
    session._v4_trigger(str(uuid4()), 8)
    assert len(calls) == 1 and session.wake_evidence['attempts'] == 1
