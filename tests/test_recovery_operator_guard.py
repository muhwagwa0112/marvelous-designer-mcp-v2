"""No-spawn tests of the exact Windows serialized command allowlist."""

import subprocess

import pytest

from scripts.recovery_operator_guard import recovery_audit_guard

EXE = r'C:\Owned Environment\Scripts\python.exe'
ARGV = [EXE, '-m', 'marvd_mcp.ui_worker', '--worker']


@pytest.mark.parametrize('argv', [ARGV, tuple(ARGV), subprocess.list2cmdline(ARGV)])
def test_exact_original_worker_accepts_platform_audit_shapes(argv):
    guard = recovery_audit_guard({'name': 'recover'}, executable=EXE)
    guard('subprocess.Popen', (None, argv, None, None))
    guard('subprocess.Popen', (EXE, argv, None, None))


@pytest.mark.parametrize(
    'phase,executable,argv',
    [
        ('construct', None, subprocess.list2cmdline(ARGV)),
        ('recover', r'C:\other.exe', subprocess.list2cmdline(ARGV)),
        ('recover', None, subprocess.list2cmdline(ARGV + ['--extra'])),
        ('recover', None, subprocess.list2cmdline([EXE, '-c', 'print(1)'])),
        ('recover', None, 'cmd.exe /c ' + subprocess.list2cmdline(ARGV)),
        ('recover', None, subprocess.list2cmdline(ARGV) + ' '),
        ('recover', None, subprocess.list2cmdline(ARGV).encode()),
    ],
)
def test_unreviewed_variants_still_refuse(phase, executable, argv):
    guard = recovery_audit_guard({'name': phase}, executable=EXE)
    with pytest.raises(RuntimeError, match='UNREVIEWED_CHILD_PROCESS_FORBIDDEN'):
        guard('subprocess.Popen', (executable, argv, None, None))


@pytest.mark.parametrize(
    'event,args',
    [
        ('os.system', ('x',)),
        ('open', (r'C:\x\0.zfab', 'r', 0)),
        ('open', (r'C:\x\capture.json', 'r', 0)),
        ('open', (b'C:/x/FABRIC.ZFAB', 'r', 0)),
    ],
)
def test_shell_and_unsigned_assets_still_refuse(event, args):
    with pytest.raises(RuntimeError):
        recovery_audit_guard({'name': 'recover'}, executable=EXE)(event, args)
