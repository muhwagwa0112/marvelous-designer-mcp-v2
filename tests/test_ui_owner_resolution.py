"""The reviewed click's owner is the window that carries the menu, not the first one visible.

Extracted from the production owner-resolution statements of `_windows_action`; the fake clock and
window set replace the live process, and no Windows import or input is involved.
"""

import ast
import inspect
from types import SimpleNamespace

import pytest

from marvd_mcp import ui_worker as worker


def owner_phase():
    function = ast.parse(inspect.getsource(worker._windows_action)).body[0]
    body = function.body
    start = end = None
    for index, node in enumerate(body):
        if (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == '_diagnostic_stage'
            and node.value.args
            and isinstance(node.value.args[0], ast.Constant)
            and node.value.args[0].value == 'owner_resolution'
        ):
            start = index + 1
        elif start is not None and isinstance(node, ast.If) and 'IsWindow' in ast.dump(node.test):
            end = index
            break
    assert start is not None and end is not None, 'production owner phase not found'
    phase = ast.parse('def run():\n    pass\n')
    # The statements assign function-locals, so the resolved owner is returned for the caller.
    returned = ast.parse('def f():\n    return owner, owner_evidence\n').body[0].body
    phase.body[0].body = body[start:end] + returned
    return compile(ast.fix_missing_locations(phase), worker.__file__, 'exec')


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, delay):
        self.sleeps.append(delay)
        self.now += delay


def run_phase(steps, *, hosts_by_step, budget=60.0):
    clock = Clock()
    state = {'step': 0}

    def windows():
        index = min(state['step'], len(steps) - 1)
        return list(steps[index])

    def menu_bar_host(hwnd):
        index = min(state['step'], len(hosts_by_step) - 1)
        return hwnd in hosts_by_step[index]

    def sleep(delay):
        clock.sleep(delay)
        state['step'] += 1

    namespace = {
        'Any': worker.Any,
        'UIWorkerError': worker.UIWorkerError,
        'OWNER_HOST_WAIT_SECONDS': worker.OWNER_HOST_WAIT_SECONDS,
        'OWNER_HOST_POLL_SECONDS': worker.OWNER_HOST_POLL_SECONDS,
        'payload': {'owner_hwnd': None},
        'windows': windows,
        'menu_bar_host': menu_bar_host,
        'deadline': clock.now + budget,
        'user32': SimpleNamespace(GetWindow=lambda hwnd, index: 0),
        'time': SimpleNamespace(monotonic=clock.monotonic, sleep=sleep),
        'identity': {'pid': 7},
        'pid_of': lambda hwnd: 7,
    }
    exec(owner_phase(), namespace)
    return namespace, clock, state


def test_startup_window_is_waited_out_for_the_menu_host():
    namespace, clock, state = run_phase(
        [[11], [11, 22], [11, 22]], hosts_by_step=[set(), {22}, {22}]
    )
    owner, evidence = namespace['run']()
    assert owner == 22
    assert evidence['selection'] == 'unique_menu_bar_host'
    assert evidence['menu_bar_hosts'] == [22]
    assert evidence['host_wait_seconds'] > 0
    assert state['step'] == 1, 'the wait stops as soon as the host is there'


def test_two_hosts_are_refused_without_waiting():
    namespace, clock, state = run_phase([[11, 22]], hosts_by_step=[{11, 22}])
    with pytest.raises(worker.UIWorkerError, match='UI_OWNER_WINDOW_AMBIGUOUS') as error:
        namespace['run']()
    assert error.value.observation['menu_bar_hosts'] == [11, 22]
    assert clock.sleeps == []


def test_a_window_that_never_carries_the_menu_is_refused_at_the_wait_budget():
    namespace, clock, state = run_phase([[11]], hosts_by_step=[set()])
    with pytest.raises(worker.UIWorkerError, match='UI_OWNER_WINDOW_REQUIRED') as error:
        namespace['run']()
    assert error.value.observation['host_wait_seconds'] >= worker.OWNER_HOST_WAIT_SECONDS
    assert sum(clock.sleeps) <= worker.OWNER_HOST_WAIT_SECONDS + worker.OWNER_HOST_POLL_SECONDS
    assert error.value.observation['selection'] is None


def test_no_visible_window_is_refused_immediately():
    namespace, _, _ = run_phase([[]], hosts_by_step=[set()])
    with pytest.raises(worker.UIWorkerError, match='UI_OWNER_WINDOW_REQUIRED'):
        namespace['run']()
