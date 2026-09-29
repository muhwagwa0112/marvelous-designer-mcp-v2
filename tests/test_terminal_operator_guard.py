"""No-spawn harness checks for the independent exact-five-read phase."""

import subprocess
from types import SimpleNamespace

import pytest

from marvd_mcp.broker.terminal_inspection import _operations
from marvd_mcp.native_runtime import NativeBridge, NativeSession
from scripts.terminal_operator_guard import terminal_read_audit_guard, terminal_read_profile_guard


def test_terminal_phase_accepts_same_reviewed_windows_worker_only():
    exe = r'C:\Original Python\python.exe'
    phase = {'name': 'terminal_read'}
    guard = terminal_read_audit_guard(phase, executable=exe)
    guard(
        'subprocess.Popen',
        (None, subprocess.list2cmdline([exe, '-m', 'marvd_mcp.ui_worker', '--worker']), None, None),
    )
    phase['name'] = 'recover'
    with pytest.raises(RuntimeError, match='OUTSIDE_READ_PHASE'):
        guard(
            'subprocess.Popen',
            (
                None,
                subprocess.list2cmdline([exe, '-m', 'marvd_mcp.ui_worker', '--worker']),
                None,
                None,
            ),
        )


def test_terminal_profile_allows_exact_five_then_stops():
    profile = terminal_read_profile_guard({'name': 'terminal_read'})
    for op in _operations():
        profile(
            SimpleNamespace(f_code=NativeSession.call.__code__, f_locals={'operation': op}),
            'call',
            None,
        )
    with pytest.raises(RuntimeError, match='EXTRA_SDK_CALL'):
        profile(
            SimpleNamespace(
                f_code=NativeSession.call.__code__, f_locals={'operation': _operations()[0]}
            ),
            'call',
            None,
        )


@pytest.mark.parametrize(
    'code',
    [
        NativeBridge.session.__code__,
        NativeSession.restore.__code__,
        NativeSession.checkpoint.__code__,
        NativeSession.save_copy.__code__,
    ],
)
def test_terminal_profile_rejects_bootstrap_and_mutation_methods(code):
    with pytest.raises(RuntimeError, match='BOOTSTRAP_OR_MUTATION'):
        terminal_read_profile_guard({'name': 'terminal_read'})(
            SimpleNamespace(f_code=code, f_locals={}), 'call', None
        )


@pytest.mark.parametrize(
    'code',
    [
        NativeBridge.session.__code__,
        NativeSession.restore.__code__,
        NativeSession.checkpoint.__code__,
        NativeSession.save_copy.__code__,
    ],
)
def test_equal_but_nonidentical_forbidden_code_still_refuses(code):
    clone = code.replace()
    assert clone == code and clone is not code
    with pytest.raises(RuntimeError, match='BOOTSTRAP_OR_MUTATION'):
        terminal_read_profile_guard({'name': 'terminal_read'})(
            SimpleNamespace(f_code=clone, f_locals={}), 'call', None
        )
