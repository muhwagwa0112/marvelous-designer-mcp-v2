"""No-spawn registered phase audit/profile checks using real signed input references."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_registered_recovery

import marvd_mcp
from marvd_mcp.native_runtime import NativeBridge, NativeSession
from scripts.registered_recovery_operator import build_registered_phase_guards

# Shared pytest fixtures, registered in this module under their own names.
registered = test_registered_recovery.registered


def guards(s, phase):
    return build_registered_phase_guards(
        phase=phase,
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        registration_ref=s.registration,
        expected_python=sys.executable,
        expected_package_root=Path(marvd_mcp.__file__).parent,
    )


def test_prepare_allows_only_pinned_asset_reads_and_no_worker(registered):
    s = registered
    phase = {'name': 'prepare_registered'}
    audit, profile, provenance = guards(s, phase)
    for ref in provenance['expected_inputs']:
        audit('open', (ref['path'], 'r', 0))
    assert provenance['actual_child_observed'] is False and provenance['child_has_I'] is False
    with pytest.raises(ValueError, match='INPUT_FORBIDDEN'):
        audit('open', (str(s.source.parent / 'foreign.zfab'), 'r', 0))
    with pytest.raises(ValueError, match='WRITE_FORBIDDEN'):
        audit('open', (str(s.source), 'w', 1))
    with pytest.raises(ValueError, match='OUTSIDE_RECOVERY'):
        audit('subprocess.Popen', (None, 'x', None, None))
    with pytest.raises(ValueError, match='SDK_OUTSIDE_RECOVERY'):
        profile(
            SimpleNamespace(
                f_code=NativeSession.call.__code__,
                f_locals={'operation': {'capability_id': 'workflow.scene_info'}},
            ),
            'call',
            None,
        )


def test_registered_worker_string_and_restore_scope_guards(registered, monkeypatch):
    s = registered
    phase = {'name': 'recover_registered'}
    for name in ('PYTHONPATH', 'PYTHONHOME', 'PYTHONUSERBASE'):
        monkeypatch.delenv(name, raising=False)
    audit, profile, provenance = guards(s, phase)
    audit(
        'subprocess.Popen',
        (
            None,
            subprocess.list2cmdline([sys.executable, '-m', 'marvd_mcp.ui_worker', '--worker']),
            None,
            None,
        ),
    )
    with pytest.raises(ValueError, match='UNREVIEWED_CHILD'):
        audit(
            'subprocess.Popen',
            (
                None,
                subprocess.list2cmdline(
                    [sys.executable, '-m', 'marvd_mcp.ui_worker', '--worker', 'extra']
                ),
                None,
                None,
            ),
        )
    with pytest.raises(RuntimeError, match='BOOTSTRAP'):
        profile(SimpleNamespace(f_code=NativeBridge.session.__code__, f_locals={}), 'call', None)
    with pytest.raises(RuntimeError, match='UNPLANNED_SDK'):
        profile(
            SimpleNamespace(
                f_code=NativeSession.call.__code__,
                f_locals={'operation': {'capability_id': 'workflow.save_project'}},
            ),
            'call',
            None,
        )
    frame = SimpleNamespace(f_code=NativeSession.restore.__code__, f_locals={'checkpoint': s.cp})
    profile(frame, 'call', None)
    with pytest.raises(ValueError, match='REPLAY'):
        profile(frame, 'call', None)
