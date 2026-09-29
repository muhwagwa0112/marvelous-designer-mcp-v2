"""Action-local close guards. Native verifier/service acquisition are isolated seams;
original launch/bootstrap signatures, SQL snapshots, bound shutdown and rollback are real.
No actual OS/UI input is performed.
"""

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_no_recorded_work_abort

from scripts import close_verified_restored_fixture as close
from scripts import native_driver_teardown as cleanup

# Shared pytest fixtures, registered in this module under their own names.
owned = test_no_recorded_work_abort.owned


@pytest.fixture
def restored(owned, monkeypatch):
    o = owned
    h = o.h
    with h.store.connect() as db:
        db.execute('CREATE TABLE document_sessions(document_id TEXT,generation INTEGER)')
    cp = h.database.path.parent / 'checkpoints' / 'known-owned.zprj'
    cp.parent.mkdir()
    cp.write_bytes(b'checkpoint')
    restoration = {
        'status': 'verified_observed_restoration',
        'native_receipts': [],
        'host_revoked_controls': [],
        'readback_ref': {},
        'authority_ref': {},
        'current_instance': o.instance.to_dict(),
        'saved_alias_expectation': {
            'checkpoint_path': str(cp),
            'checkpoint_sha256': hashlib.sha256(cp.read_bytes()).hexdigest(),
        },
    }
    baseline = o.root / 'verification.json'
    baseline.write_text(json.dumps(restoration))
    raw = baseline.read_bytes()
    o.verification_ref = {
        'path': str(baseline),
        'sha256': hashlib.sha256(raw).hexdigest(),
        'size': len(raw),
    }
    o.session = SimpleNamespace(instance=o.instance, bridge=SimpleNamespace(database=h.database))
    o.verifier_calls = []

    def verifier(**kwargs):
        o.verifier_calls.append(kwargs)
        return json.loads(json.dumps(restoration))

    monkeypatch.setattr(close, 'verify_recorded_raw_restoration', verifier)
    monkeypatch.setattr(
        close, '_recheck_history', lambda *args, **kwargs: None
    )  # native-auth recheck is covered by verifier tests

    class Acquisition:
        def __init__(self, *args):
            pass

        def recorded(self):
            return {'service': o.service}

        def cleanup_owners(self):
            return [o.service]

    monkeypatch.setattr(close, 'ServiceAcquisition', Acquisition)
    o.windows = {
        77: {
            'pid': o.instance.pid,
            'title': 'known-owned - Marvelous Designer',
            'owner': 0,
            'visible': True,
            'enabled': True,
            'root': 77,
            'class': 'main',
        }
    }
    w = o.windows
    gui = SimpleNamespace(
        GetWindowText=lambda hwnd: w[hwnd]['title'],
        IsWindow=lambda hwnd: hwnd in w,
        IsWindowVisible=lambda hwnd: w[hwnd]['visible'],
        IsWindowEnabled=lambda hwnd: w[hwnd]['enabled'],
        GetWindow=lambda hwnd, flag: w[hwnd]['owner'],
        GetAncestor=lambda hwnd, flag: w[hwnd]['root'],
        GetClassName=lambda hwnd: w[hwnd]['class'],
        EnumWindows=lambda fn, arg: [fn(hwnd, arg) for hwnd in w],
    )
    monkeypatch.setitem(sys.modules, 'win32gui', gui)
    monkeypatch.setitem(
        sys.modules,
        'win32process',
        SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (1, w[hwnd]['pid'])),
    )
    monkeypatch.setitem(sys.modules, 'win32con', SimpleNamespace(GW_OWNER=4, GA_ROOT=2))
    return o


def arguments(o):
    return dict(
        run_root=o.root,
        run_id=o.run_id,
        session=o.session,
        client=o.h.client,
        ownership=o.h.ownership,
        verification_ref=o.verification_ref,
        verification_inputs={},
    )


def test_explicit_restored_close_and_hash_guarded_rollback_leave_trust_and_job_unchanged(restored):
    o = restored
    before = o.h.store.status(o.h.job_id), o.h.ownership.state(o.instance.key)
    with pytest.raises(ValueError):
        cleanup.settled_scope(o.instance, o.h.database.path, o.h.store.path)
    result = close.close_verified_restored_fixture(**arguments(o))
    assert result['status'] == 'closed_normally', result
    assert o.calls == ['bound_broker_shutdown', 'normal_WM_CLOSE'] and len(o.verifier_calls) == 2
    rolled = close.rollback_closed_verified_fixture(
        run_root=o.root,
        run_id=o.run_id,
        session=o.session,
        client=o.h.client,
        ownership=o.h.ownership,
        close_ref=result['close_ref'],
        private_root=o.private,
        settings_path=o.settings,
    )
    assert rolled['status'] == 'rolled_back', rolled
    assert (o.h.store.status(o.h.job_id), o.h.ownership.state(o.instance.key)) == before
    assert all(not g.held for g in o.guards)


@pytest.mark.parametrize(
    'bad', ['title', 'dirty', 'modal', 'extra_root', 'pid', 'pending', 'baseline']
)
def test_close_stops_before_any_close_when_freshness_or_scope_is_unknown(
    restored, monkeypatch, bad
):
    o = restored
    if bad == 'title':
        o.windows[77]['title'] = 'other - Marvelous Designer'
    elif bad == 'dirty':
        o.windows[77]['title'] = '*known-owned - Marvelous Designer'
    elif bad in {'modal', 'extra_root'}:
        o.windows[88] = {
            **o.windows[77],
            'root': 88,
            'owner': 77 if bad == 'modal' else 0,
            'class': '#32770' if bad == 'modal' else 'main',
        }
    elif bad == 'pid':
        o.windows[77]['pid'] += 1
    elif bad == 'pending':
        o.h.store.submit('domain.read', {})
    else:
        Path(o.verification_ref['path']).write_text('{}')
    result = close.close_verified_restored_fixture(**arguments(o))
    assert result['status'] == 'residual', result
    assert 'normal_WM_CLOSE' not in o.calls and o.states['md_alive']


def test_save_prompt_preserves_process_registration_and_never_answers(restored):
    o = restored
    o.states['prompt'] = True
    settings = o.settings.read_bytes()
    result = close.close_verified_restored_fixture(**arguments(o))
    assert (
        result['status'] == 'residual'
        and result['reason_code'] == 'CLOSE_PROMPT_OR_PROCESS_DID_NOT_EXIT'
    )
    assert (
        o.calls.count('normal_WM_CLOSE') == 1
        and o.states['md_alive']
        and o.settings.read_bytes() == settings
    )


def test_history_change_during_broker_shutdown_prevents_close(restored, monkeypatch):
    o = restored
    shutdown = close.teardown.shutdown_run_broker

    def changed(*args):
        result = shutdown(*args)
        with o.h.store.connect() as db:
            db.execute("UPDATE document_sessions SET generation=2")
        o.h.store.submit('domain.read', {})
        return result

    monkeypatch.setattr(close.teardown, 'shutdown_run_broker', changed)
    result = close.close_verified_restored_fixture(**arguments(o))
    assert result['status'] == 'residual' and 'normal_WM_CLOSE' not in o.calls


def test_rollback_refuses_any_new_job_after_exit(restored):
    o = restored
    result = close.close_verified_restored_fixture(**arguments(o))
    assert result['status'] == 'closed_normally'
    before = o.settings.read_bytes()
    o.h.store.submit('domain.read', {})
    rollback = close.rollback_closed_verified_fixture(
        run_root=o.root,
        run_id=o.run_id,
        session=o.session,
        client=o.h.client,
        ownership=o.h.ownership,
        close_ref=result['close_ref'],
        private_root=o.private,
        settings_path=o.settings,
    )
    assert rollback['status'] == 'residual' and o.settings.read_bytes() == before
