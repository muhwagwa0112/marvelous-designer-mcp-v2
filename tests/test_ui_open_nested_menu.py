"""Run the actual production menu-phase AST with fake IO; no Windows imports or input.

The isolated statements include the real nested closures, selector calls, process/focus
guards and uncertainty handlers. No copy of the menu control flow is implemented here.
"""

import ast
import inspect
from types import SimpleNamespace

import pytest
from test_ui_menu_roots import Window

from marvd_mcp import ui_worker as worker


def menu_phase():
    function = ast.parse(inspect.getsource(worker._windows_action)).body[0]
    blocks = [node.body for node in ast.walk(function) if isinstance(node, ast.With)]
    for body in blocks:
        for index, node in enumerate(body):
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == 'menu_opened'
            ):
                phase = ast.parse('def run():\n    pass\n')
                phase.body[0].body = body[index:]
                return compile(ast.fix_missing_locations(phase), worker.__file__, 'exec')
    raise AssertionError('Production menu phase not found')


def run_phase(
    initial, fault=None, *, delay=0.0, direct=False, clock=None, budget=8.0, menu_appears=True
):
    state = {'phase': initial, 'events': [], 'root_reads': []}
    identity = {'pid': 9, 'process_created_at': 'original', 'executable_identity': 'original-hash'}

    class Item(Window):
        def __init__(self, title, runtime, action):
            super().__init__('MenuItem', runtime, title=title)
            self.action = action

        def click_input(self):
            state['events'].append(self.action)
            if self.action == 'top':
                state['phase'] = (
                    ('top_open' if menu_appears else 'closed')
                    if state['phase'] == 'closed'
                    else 'closed'
                )
            elif self.action == 'nested':
                state['phase'] = 'leaf_ready'

    top = Item('Plugin', (1,), 'top')
    nested = Item('Plugin', (2,), 'nested')
    bar = Window('MenuBar', (10,), children=[top])

    def roots():
        state['root_reads'].append(state['phase'])
        nodes = []
        if state['phase'] == 'top_open':
            nodes = [nested] if not direct else [Item('Candidate', (3,), 'leaf')]
        elif state['phase'] == 'leaf_ready' and fault != 'missing':
            # New wrapper on every read: selection must use the current live tree.
            nodes = [Item('Candidate', (3,), 'leaf')]
            if fault == 'ambiguous':
                nodes.append(Item('Candidate', (4,), 'other-leaf'))
        if clock is not None and clock.monotonic() < delay:
            for item in nodes:
                if item.title == 'Candidate':
                    item.visible = False
        if state['phase'] == 'closed' and not menu_appears:
            # The reviewed click was dropped by a busy UI: no popup ever opened, so no entry
            # input could have been delivered and the menu tree holds only its menu bar.
            return [bar]
        return [Window('Menu', (20,), children=nodes)]

    def focus(**kwargs):
        assert kwargs == {'allow_owned_popup': True}
        if state['phase'] == 'leaf_ready' and fault == 'focus_stale':
            raise worker.UIWorkerError('UI_WINDOW_GENERATION_CHANGED')

    def process(pid):
        assert pid == identity['pid']
        return (
            {**identity, 'process_created_at': 'reused'}
            if fault == 'process_stale'
            else dict(identity)
        )

    namespace = {
        'Any': worker.Any,
        'UIWorkerError': worker.UIWorkerError,
        'window': object(),
        'deadline': 8.0,
        'payload': {'plugin_title': 'Candidate'},
        'identity': identity,
        'PLUGIN_TITLE': worker.PLUGIN_TITLE,
        '_menu_bars': lambda *a, **k: [bar],
        'roots': roots,
        'resolve_scoped_selector': worker.resolve_scoped_selector,
        '_passive_menu_selector': worker._passive_menu_selector,
        'owned_menu_popup': lambda hwnd: initial != 'closed',
        'user32': SimpleNamespace(GetForegroundWindow=lambda: 1),
        'check_focus': focus,
        'observe_process_identity': process,
        '_diagnostic_stage': lambda name: None,
        'time': SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda delay: None),
    }
    # The real selector uses the real clock; give it a finite, current deadline.
    namespace['deadline'] = worker.time.monotonic() + budget
    namespace['time'] = clock or worker.time
    exec(menu_phase(), namespace)
    return namespace['run'], state


def test_open_nested_menu_reacquires_leaf_without_toggling_top():
    run, state = run_phase('top_open')
    run()
    assert state['events'] == ['nested', 'leaf']
    assert state['root_reads'][-1] == 'leaf_ready'
    assert state['root_reads'].count('top_open') >= 2


@pytest.mark.parametrize(
    'fault,reason',
    [
        ('missing', 'UI_TARGET_NOT_FOUND'),
        ('ambiguous', 'UI_TARGET_AMBIGUOUS'),
        ('focus_stale', 'UI_WINDOW_GENERATION_CHANGED'),
        ('process_stale', 'UI_PROCESS_IDENTITY_MISMATCH'),
    ],
)
def test_open_nested_menu_refuses_stale_or_ambiguous_state_without_top_retry(fault, reason):
    run, state = run_phase('top_open', fault)
    with pytest.raises(worker.UIWorkerError, match=reason) as error:
        run()
    assert state['events'] == ([] if fault == 'process_stale' else ['nested'])
    assert error.value.delivery_uncertain is True


def test_already_visible_leaf_remains_direct():
    run, state = run_phase('leaf_ready')
    run()
    assert state['events'] == ['leaf']


def test_original_closed_top_path_still_opens_top_then_nested_then_leaf():
    run, state = run_phase('closed')
    run()
    assert state['events'] == ['top', 'nested', 'leaf']


def test_click_that_opened_no_menu_is_not_a_delivered_entry_input():
    """A click a busy UI dropped cannot have activated the entry, so the caller may wake again."""
    run, state = run_phase('closed', menu_appears=False)
    with pytest.raises(worker.UIWorkerError) as error:
        run()
    assert state['events'] == ['top']
    assert error.value.delivery_uncertain is False


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def monotonic_ns(self):
        return int(self.now * 1e9)

    def sleep(self, delay):
        self.sleeps.append(delay)
        self.now += delay


@pytest.mark.parametrize(
    'initial,direct,expected',
    [
        ('closed', True, ['top', 'leaf']),
        ('closed', False, ['top', 'nested', 'leaf']),
        ('top_open', False, ['nested', 'leaf']),
    ],
)
def test_delayed_leaf_publication_passive_same_input_sequence(
    monkeypatch, initial, direct, expected
):
    clock = Clock()
    monkeypatch.setattr(worker, 'time', clock)
    run, state = run_phase(initial, delay=0.4 if direct else 0.9, direct=direct, clock=clock)
    run()
    assert state['events'] == expected and state['events'].count('leaf') == 1
    assert clock.sleeps and clock.now < 8


def test_global_deadline_never_clicks_late_leaf_or_fallback(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(worker, 'time', clock)
    run, state = run_phase('closed', delay=1, direct=True, clock=clock, budget=0.2)
    with pytest.raises(worker.UIWorkerError, match='UI_SEARCH_TIMEOUT') as error:
        run()
    assert state['events'] == ['top'] and error.value.delivery_uncertain
    assert clock.now <= 0.2


def test_ambiguous_open_entry_never_falls_back_or_clicks(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(worker, 'time', clock)
    run, state = run_phase('leaf_ready', fault='ambiguous', clock=clock)
    with pytest.raises(worker.UIWorkerError, match='UI_TARGET_AMBIGUOUS'):
        run()
    assert state['events'] == [] and clock.sleeps == []


def test_passive_scope_failure_stops_without_retry(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(worker, 'time', clock)
    calls = []

    def guard():
        calls.append('guard')
        if len(calls) > 1:
            raise worker.UIWorkerError('UI_FOCUS_MISMATCH')

    def resolve():
        raise worker.UIWorkerError('UI_TARGET_NOT_FOUND')

    with pytest.raises(worker.UIWorkerError, match='UI_FOCUS_MISMATCH'):
        worker._passive_menu_selector(resolve, guard, deadline=8)
    assert len(calls) == 2 and len(clock.sleeps) == 1


def test_selector_diagnostic_is_bounded_sanitized_and_propagates(monkeypatch):
    from marvd_mcp.read_failure_diagnostics import worker_reply

    nodes = [
        Window('MenuItem', (i,), title='secret-private-file', visible=False, enabled=False)
        for i in range(20)
    ]
    root = Window('Menu', (99,), children=nodes)
    with pytest.raises(worker.UIWorkerError) as error:
        worker.resolve_scoped_selector(
            [root], titles={'Plugin'}, deadline=worker.time.monotonic() + 8, diagnostic='nested'
        )
    reply = worker_reply(
        {'reason_code': error.value.reason_code, 'observation': error.value.observation}
    )
    observed = reply['selector_observation']
    assert (
        observed['selector_phase'] == 'nested'
        and observed['truncated']
        and len(observed['candidates']) == 16
    )
    assert all(
        r['label'] == '<other_menu_label>' and r['visible'] is False for r in observed['candidates']
    )
    assert observed['authoritative'] is False and observed['input_delivery'] == 'unknown'
    assert (
        'nested_selector' in worker._stderr_diagnostic(b'MARVD_UI_STAGE nested_selector')['stages']
    )
