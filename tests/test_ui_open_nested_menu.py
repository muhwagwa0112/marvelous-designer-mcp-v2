"""Run the actual production menu-phase AST with fake IO; no Windows imports or input.

The isolated statements include the real nested closures, selector calls, process/focus
guards and uncertainty handlers. No copy of the menu control flow is implemented here.
"""
import ast
import inspect
from types import SimpleNamespace

import pytest

from marvd_mcp import ui_worker as worker
from test_ui_menu_roots import Window


def menu_phase():
    function = ast.parse(inspect.getsource(worker._windows_action)).body[0]
    blocks = [node.body for node in ast.walk(function) if isinstance(node, ast.With)]
    for body in blocks:
        for index, node in enumerate(body):
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name) and node.targets[0].id == 'menu_opened'):
                phase = ast.parse('def run():\n    pass\n')
                phase.body[0].body = body[index:]
                return compile(ast.fix_missing_locations(phase), worker.__file__, 'exec')
    raise AssertionError('Production menu phase not found')


def run_phase(initial, fault=None):
    state = {'phase': initial, 'events': [], 'root_reads': []}
    identity = {'pid': 9, 'process_created_at': 'original', 'executable_identity': 'original-hash'}

    class Item(Window):
        def __init__(self, title, runtime, action):
            super().__init__('MenuItem', runtime, title=title)
            self.action = action
        def click_input(self):
            state['events'].append(self.action)
            if self.action == 'top':
                state['phase'] = 'top_open' if state['phase'] == 'closed' else 'closed'
            elif self.action == 'nested':
                state['phase'] = 'leaf_ready'

    top = Item('Plugin', (1,), 'top')
    nested = Item('Plugin', (2,), 'nested')
    bar = Window('MenuBar', (10,), children=[top])

    def roots():
        state['root_reads'].append(state['phase'])
        nodes = []
        if state['phase'] == 'top_open':
            nodes = [nested]
        elif state['phase'] == 'leaf_ready' and fault != 'missing':
            # New wrapper on every read: selection must use the current live tree.
            nodes = [Item('Candidate', (3,), 'leaf')]
            if fault == 'ambiguous': nodes.append(Item('Candidate', (4,), 'other-leaf'))
        return [Window('Menu', (20,), children=nodes)]

    def focus(**kwargs):
        assert kwargs == {'allow_owned_popup': True}
        if state['phase'] == 'leaf_ready' and fault == 'focus_stale':
            raise worker.UIWorkerError('UI_WINDOW_GENERATION_CHANGED')

    def process(pid):
        assert pid == identity['pid']
        return {**identity, 'process_created_at': 'reused'} if fault == 'process_stale' else dict(identity)

    namespace = {'Any': worker.Any, 'UIWorkerError': worker.UIWorkerError, 'window': object(), 'deadline': 8.0,
        'payload': {'plugin_title': 'Candidate'}, 'identity': identity, 'PLUGIN_TITLE': worker.PLUGIN_TITLE,
        '_menu_bars': lambda *a, **k: [bar], 'roots': roots,
        'resolve_scoped_selector': worker.resolve_scoped_selector,
        'owned_menu_popup': lambda hwnd: initial != 'closed',
        'user32': SimpleNamespace(GetForegroundWindow=lambda: 1),
        'check_focus': focus, 'observe_process_identity': process,
        '_diagnostic_stage': lambda name: None,
        'time': SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda delay: None)}
    # The real selector uses the real clock; give it a finite, current deadline.
    namespace['deadline'] = worker.time.monotonic() + 8
    namespace['time'].monotonic = worker.time.monotonic
    exec(menu_phase(), namespace)
    return namespace['run'], state


def test_open_nested_menu_reacquires_leaf_without_toggling_top():
    run, state = run_phase('top_open')
    run()
    assert state['events'] == ['nested', 'leaf']
    assert state['root_reads'] == ['top_open', 'top_open', 'leaf_ready']


@pytest.mark.parametrize('fault,reason', [('missing', 'UI_TARGET_NOT_FOUND'),
    ('ambiguous', 'UI_TARGET_AMBIGUOUS'), ('focus_stale', 'UI_WINDOW_GENERATION_CHANGED'),
    ('process_stale', 'UI_PROCESS_IDENTITY_MISMATCH')])
def test_open_nested_menu_refuses_stale_or_ambiguous_state_without_top_retry(fault, reason):
    run, state = run_phase('top_open', fault)
    with pytest.raises(worker.UIWorkerError, match=reason) as error:
        run()
    assert state['events'] == ['nested']
    assert error.value.delivery_uncertain is True


def test_already_visible_leaf_remains_direct():
    run, state = run_phase('leaf_ready')
    run()
    assert state['events'] == ['leaf']


def test_original_closed_top_path_still_opens_top_then_nested_then_leaf():
    run, state = run_phase('closed')
    run()
    assert state['events'] == ['top', 'nested', 'leaf']
