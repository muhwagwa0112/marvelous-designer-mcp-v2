"""Terminal producer -> signed exact five-read proof -> separate typed close admission."""

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_fixture_checkpoint_recovery
import test_fixture_final_raw_phase
import test_fixture_recovery_cancel
import test_recovery_second_cancel
from test_raw_restore_verification import build_recorded_restoration

from marvd_mcp.broker import terminal_inspection as terminal
from marvd_mcp.broker.ownership import validate_policy_grant
from marvd_mcp.workorder.policy import resolve_execution_policy

# Shared pytest fixtures, registered in this module under their own names.
sample = test_fixture_checkpoint_recovery.sample
final_case = test_fixture_final_raw_phase.final_case
pending = test_fixture_recovery_cancel.pending
second = test_recovery_second_cancel.second

pytestmark = pytest.mark.parametrize('sample', [{'raw': True, 'saved_alias': True}], indirect=True)


@pytest.fixture
def ready(final_case, monkeypatch):
    s = build_recorded_restoration(final_case)
    s.bridge.deployment_path = Path(s.bridge.deployment['sidecar_path']).parent / 'deployment.json'

    def resolve(self, jid, kind, request):
        return resolve_execution_policy(
            job_kind=kind,
            request=request,
            installation_policy={
                'policy_id': 'terminal-reads',
                'allowed_job_kinds': ['domain.read'],
                'allowed_output_roots': [],
            },
        )

    monkeypatch.setattr('marvd_mcp.broker.worker.JobWorker._resolve_policy', resolve)
    s.terminal_calls = []

    def call(op, **kw):
        context = s.bridge.job_context
        assert context['policy_grant']['mutation'] is False
        assert s.h.ownership.state(s.h.identity.key)['workflow_job_id'] == context['job_id']
        s.terminal_calls.append(op)
        values = [
            {
                'md_build': 'test',
                'python_abi': 'test',
                'plugin_hash': 'test',
                'modules': {},
                'option_types': [],
            },
            {
                'project_path': s.cp['path'],
                'project_name': Path(s.cp['path']).stem,
                'version': None,
                'pattern_count': 0,
                'fabric_count': 1,
            },
            [],
            s.fabrics,
            s.info,
        ]
        index = terminal._operations().index(op)
        return s.send(
            op['capability_id'],
            values[index],
            op['args'],
            kwargs=op['kwargs'],
            job_id=context['job_id'],
            generation=s.session.document_generation,
            policy_hash=validate_policy_grant(context['policy_grant'], mutation=False),
        )

    s.session.call = call
    return s


def produce(s):
    return terminal.produce_terminal_inspection(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        verification_inputs=s.verification_inputs,
    )


def inspect(s, ref):
    return terminal.verify_terminal_inspection(
        session=s.session, client=s.h.client, ownership=s.h.ownership, terminal_ref=ref
    )


def test_five_read_producer_and_typed_admission_preserve_originals(ready):
    s = ready
    h = s.h
    old = [
        h.store.status(j)
        for j in (h.job_id, s.first_job, s.second_job, s.verification_inputs['final_job_id'])
    ]
    result = produce(s)
    assert result['sdk_calls'] == 5 and result['mutation_calls'] == 0
    admission = inspect(s, result['terminal_ref'])
    assert type(admission) is terminal._ValidatedTerminalAdmission
    assert (
        len(admission.restoration['native_receipts'])
        == len(s.verification_result['native_receipts']) + 5
    )
    assert [
        h.store.status(j)
        for j in (h.job_id, s.first_job, s.second_job, s.verification_inputs['final_job_id'])
    ] == old
    assert h.ownership.state(h.identity.key)['document_trust'] == 'recovery_required'
    assert [o['capability_id'] for o in s.terminal_calls] == [
        o['capability_id'] for o in terminal._operations()
    ]


@pytest.mark.parametrize('bad', ['scene_write', 'import', 'checkpoint', 'uncertain', 'material'])
def test_write_restore_or_failed_read_never_produces_close_authority(ready, bad):
    s = ready
    if bad in {'scene_write', 'import', 'checkpoint'}:
        binding = s.bridge.bindings['workflow.scene_info']
        if bad == 'scene_write':
            binding['effects'] = ['scene_write']
        elif bad == 'import':
            binding.update(kind='api', module='import_api', function='ImportZprjW', workflow=None)
        else:
            binding['workflow'] = 'checkpoint'
    elif bad == 'uncertain':
        s.session.call = lambda *a, **kw: (_ for _ in ()).throw(ValueError('REQUEST_UNCERTAIN'))
    else:
        s.info = {**s.info, 'rollWidth': 99.0}
    with pytest.raises(ValueError):
        produce(s)
    records = [
        json.loads(p.read_bytes()) for p in (s.h.store.root / 'fixture-recovery').glob('*.json')
    ]
    assert not any(r['kind'] == 'terminal_read_verified' for r in records)


def test_terminal_signature_drift_or_new_history_refuses(ready):
    s = ready
    result = produce(s)
    with s.h.database.connection() as db:
        rid = db.execute(
            'SELECT request_id FROM commands_v4 WHERE job_id=? ORDER BY rowid DESC LIMIT 1',
            (result['job_id'],),
        ).fetchone()[0]
    s.h.mutate_receipt(rid, lambda r: r.update(signature='0' * 64), resign=False)
    with pytest.raises(ValueError, match='SIGNATURE'):
        inspect(s, result['terminal_ref'])


def test_generic_root_is_only_ready_when_terminal_signature_proof_is_present(ready, monkeypatch):
    from scripts import close_verified_restored_fixture as close

    s = ready
    result = produce(s)
    proof = inspect(s, result['terminal_ref'])
    gui = SimpleNamespace(
        GetWindowText=lambda h: 'Marvelous Designer Personal',
        IsWindow=lambda h: True,
        IsWindowVisible=lambda h: True,
        IsWindowEnabled=lambda h: True,
        GetWindow=lambda h, f: 0,
        GetAncestor=lambda h, f: h,
        GetClassName=lambda h: 'root',
        EnumWindows=lambda fn, arg: fn(77, arg),
    )
    monkeypatch.setitem(sys.modules, 'win32gui', gui)
    monkeypatch.setitem(
        sys.modules,
        'win32process',
        SimpleNamespace(GetWindowThreadProcessId=lambda h: (1, s.session.instance.pid)),
    )
    monkeypatch.setitem(sys.modules, 'win32con', SimpleNamespace(GW_OWNER=4, GA_ROOT=2))
    launch = {'pid': s.session.instance.pid, '_abort_main_hwnd': 77}
    with pytest.raises(ValueError, match='CLOSE_MAIN_TITLE'):
        close._fresh_window(launch, s.cp['path'])
    with pytest.raises(ValueError, match='CLOSE_TYPED'):
        close._fresh_window(launch, s.cp['path'], {'passed': True})
    assert (
        close._fresh_window(launch, s.cp['path'], proof)['title'] == 'Marvelous Designer Personal'
    )


def exercise_terminal_close(s, terminal_result, monkeypatch):
    import psutil

    from scripts import close_verified_restored_fixture as close

    h = s.h
    trust_before = h.ownership.state(h.identity.key)['document_trust']
    with pytest.raises(ValueError, match='CLOSE_TERMINAL_REFERENCE_REQUIRED'):
        close.close_after_terminal_inspection(
            run_root=h.store.root,
            run_id='owned',
            session=s.session,
            client=h.client,
            ownership=h.ownership,
            verification_ref={},
            verification_inputs=s.verification_inputs,
            terminal_ref=None,
        )
    states = {'alive': True, 'broker': False}
    posts = []
    if 'preserved_prefix_ref' in s.verification_inputs:
        vref = s.verification_inputs['preserved_prefix_ref']
    elif 'saved_artifact_ref' in s.verification_inputs:
        vref = s.verification_inputs['saved_artifact_ref']
    elif 'registered_verification_ref' in s.verification_inputs:
        vref = s.verification_inputs['registered_verification_ref']
    else:
        baseline = h.store.root / 'original-verification.json'
        baseline.write_text(json.dumps(s.verification_result))
        raw = baseline.read_bytes()
        vref = {'path': str(baseline), 'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
    launch = {'pid': s.session.instance.pid, '_abort_main_hwnd': 77}
    installation = {'authority_root': str(h.store.root)}
    monkeypatch.setattr(
        close.teardown,
        '_abort_anchors',
        lambda *a: (launch, installation, {'test': 'original_owned_anchor_boundary'}),
    )

    class Acquisition:
        def __init__(self, *a):
            pass

        def recorded(self):
            return {'original': 'service_acquisition'}

        def cleanup_owners(self):
            return [{'original': 'service_acquisition'}]

    monkeypatch.setattr(close, 'ServiceAcquisition', Acquisition)

    def shutdown(*a):
        states['broker'] = False
        return {'status': 'stopped', 'stopped': True}

    monkeypatch.setattr(close.teardown, 'shutdown_run_broker', shutdown)
    monkeypatch.setattr(
        close.teardown,
        '_require_broker_absent',
        lambda root: None if not states['broker'] else pytest.fail('broker still alive'),
    )
    gui = SimpleNamespace(
        GetWindowText=lambda h: 'Marvelous Designer Personal',
        IsWindow=lambda h: True,
        IsWindowVisible=lambda h: True,
        IsWindowEnabled=lambda h: True,
        GetWindow=lambda h, f: 0,
        GetAncestor=lambda h, f: h,
        GetClassName=lambda h: 'root',
        EnumWindows=lambda fn, arg: fn(77, arg),
    )
    monkeypatch.setitem(sys.modules, 'win32gui', gui)
    monkeypatch.setitem(
        sys.modules,
        'win32process',
        SimpleNamespace(GetWindowThreadProcessId=lambda h: (1, s.session.instance.pid)),
    )
    monkeypatch.setitem(sys.modules, 'win32con', SimpleNamespace(GW_OWNER=4, GA_ROOT=2))
    monkeypatch.setattr(close, '_normal_close', lambda launch: posts.append(77))

    class Process:
        def __init__(self, pid):
            assert pid == s.session.instance.pid

        def wait(self, timeout):
            states['alive'] = False

    monkeypatch.setattr(psutil, 'Process', Process)
    monkeypatch.setattr(psutil, 'pid_exists', lambda pid: states['alive'])
    result = close.close_after_terminal_inspection(
        run_root=h.store.root,
        run_id='owned',
        session=s.session,
        client=h.client,
        ownership=h.ownership,
        verification_ref=vref,
        verification_inputs=s.verification_inputs,
        terminal_ref=terminal_result['terminal_ref'],
    )
    assert result['status'] == 'closed_normally', result
    assert posts == [77]
    assert {'first_admit', 'broker_shutdown', 'second_admit', 'normal_close_post'} <= set(
        result['host_phase_seconds']
    )
    # The unchanged hash-guarded rollback implementation is separately tested; this checks
    # new terminal-history reauthentication reaches that boundary only after normal exit.
    monkeypatch.setattr(close, 'rollback_registration', lambda *a, **kw: {'status': 'rolled_back'})
    rollback = close.rollback_closed_verified_fixture(
        run_root=h.store.root,
        run_id='owned',
        session=s.session,
        client=h.client,
        ownership=h.ownership,
        close_ref=result['close_ref'],
        private_root=h.store.root,
        settings_path=h.store.root / 'unused.json',
    )
    assert rollback['status'] == 'rolled_back', rollback
    assert h.ownership.state(h.identity.key)['document_trust'] == trust_before


def test_terminal_proof_connects_normal_close_and_postexit_history_recheck(ready, monkeypatch):
    exercise_terminal_close(ready, produce(ready), monkeypatch)
