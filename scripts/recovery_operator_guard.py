"""Operator audit allowlist for the existing recovery UI worker, without spawning anything."""
import os
from pathlib import PureWindowsPath
import subprocess
import sys


def recovery_audit_guard(phase, *, executable=None):
    """Install with sys.addaudithook; retain the runner's separate SDK/phase profile guard.

    CPython Windows audits Popen after list2cmdline, so argv is a string. Only the
    exact serialization of the already allowed four arguments is accepted.
    """
    executable = sys.executable if executable is None else executable
    if type(executable) is not str or not executable:
        raise ValueError('EXACT_INSTALLED_EXECUTABLE_REQUIRED')
    expected = [executable, '-m', 'marvd_mcp.ui_worker', '--worker']
    windows_command = subprocess.list2cmdline(expected)

    def audit(event, args):
        if event == 'open' and args and isinstance(args[0], (str, bytes, os.PathLike)):
            path = os.fsdecode(os.fspath(args[0]))
            if path.lower().endswith('.zfab') or PureWindowsPath(path).name.lower() == 'capture.json':
                raise RuntimeError('UNSIGNED_FABRIC_SUPPLEMENT_READ_FORBIDDEN')
        if event in {'os.system', 'os.exec', 'os.posix_spawn'}:
            raise RuntimeError('SHELL_CALL_FORBIDDEN')
        if event == 'subprocess.Popen':
            if len(args) != 4:
                raise RuntimeError('UNREVIEWED_CHILD_PROCESS_FORBIDDEN')
            selected, argv, _, _ = args
            argv_ok = (argv == windows_command if type(argv) is str else
                       type(argv) in (list, tuple) and list(argv) == expected)
            if phase.get('name') != 'recover' or selected not in (None, executable) or not argv_ok:
                raise RuntimeError('UNREVIEWED_CHILD_PROCESS_FORBIDDEN')
    return audit
