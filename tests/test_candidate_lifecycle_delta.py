"""Bounded lifecycle delta: real files/verifiers, scripted OS discovery only.

NOT native evidence. Bundle bytes are inert test data. Exit tests exercise the
shared refusal predicate, not the complete WM_CLOSE/rollback orchestration.
No full prepare/install/build or physical process exit is covered here.
"""
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace

import psutil
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from scripts.native_driver_installation import validate_cached_registration, validate_candidate_preflight
from scripts.native_driver_teardown import require_original_broker_exited
from scripts.incident_candidate import prepare_candidate
from marvd_mcp.atomic import atomic_write_json, sha256_file
from marvd_mcp.shared.codec import digest
from marvd_mcp.shared.bootstrap import FINAL_CANDIDATE_PROFILE_TITLE, BootstrapMismatch


@pytest.mark.parametrize('changed', ['absent', 'other_wrapper'])
def test_cached_registration_rechecks_current_settings_without_repair(tmp_path, changed):
    bundle = tmp_path / 'bundle'
    required = ['marvd_mcp_v3.py', 'marvd_mcp_dispatcher.py', 'shared/codec.py',
        'shared/config_codec.py', 'shared/bootstrap.py', 'shared/protocol.py',
        'ipc_v3.py', 'state/db.py', 'state/coordinator.py', 'state/prepared.py',
        'results.py', 'contracts/model.py', 'contracts/return_rules.py',
        'docs_api/types.py', 'native_bindings.json']
    files = {}
    for relative in required:
        path = bundle / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(('inert fixture bytes: ' + relative).encode())
        files[relative] = sha256_file(path)
    manifest = {'schema_version': 1, 'protocol_version': 3, 'files': files,
        'profile': {'version': 4, 'accepted_command_versions': [4],
                    'authority_root': str(tmp_path / 'authority'), 'title': FINAL_CANDIDATE_PROFILE_TITLE}}
    atomic_write_json(bundle / 'manifest.json', manifest)
    wrapper = bundle / 'marvd_mcp_v3.py'
    settings = tmp_path / 'pluginSettings.json'
    entry = {'m_PlugInTitle': FINAL_CANDIDATE_PROFILE_TITLE, 'm_SourceType': 'script',
             'm_SourcePath': str(wrapper), 'm_PlugInFileName': str(wrapper)}
    atomic_write_json(settings, {'plugins': [entry]})
    installation = {'bundle_root': str(bundle), 'bundle_id': digest(manifest),
        'plugin_title': FINAL_CANDIDATE_PROFILE_TITLE, 'wrapper_path': str(wrapper),
        'wrapper_sha256': sha256_file(wrapper), 'registration': {'settings_path': str(settings)}}
    validate_cached_registration(installation)  # Genuine verifier positive control.
    original_wrapper = wrapper.read_bytes()
    if changed == 'absent':
        entries = []
    else:
        other = tmp_path / 'other.py'
        other.write_bytes(original_wrapper)  # Same bytes do not authorize another path.
        entries = [{**entry, 'm_SourcePath': str(other), 'm_PlugInFileName': str(other)}]
    atomic_write_json(settings, {'plugins': entries})
    original_settings = settings.read_bytes()
    with pytest.raises(BootstrapMismatch, match='REGISTERED_WRAPPER_MISMATCH'):
        validate_cached_registration(installation)
    assert settings.read_bytes() == original_settings
    assert wrapper.read_bytes() == original_wrapper


@pytest.mark.parametrize('changed', ['run', 'exe_path', 'exe_hash', 'snapshot', 'deployment', 'late'])
def test_preflight_requires_exact_scope_and_prelaunch_observation(tmp_path, changed):
    exe = tmp_path / 'owned.exe'
    exe.write_bytes(b'inert executable fixture')
    scope = {'run_id': 'original-run', 'md_executable': str(exe), 'md_exe_sha256': sha256_file(exe),
             'candidate_snapshot': str(tmp_path / 'snapshot'),
             'deployment_destination': str(tmp_path / 'deployment')}
    preflight = {**scope, 'stage': 'preflight', 'status': 'clean', 'instances': [],
                 'md_installed': True, 'observed_at': '2026-09-27T00:00:00+00:00'}
    launch = {'run_id': scope['run_id'], 'md_executable': str(exe), 'md_exe_sha256': scope['md_exe_sha256'],
              'launched_at': '2026-09-27T00:00:01+00:00', 'creation_time': '2026-09-27T00:00:02+00:00'}
    validate_candidate_preflight(preflight, **scope, launch=launch)
    wrong = deepcopy(preflight)
    field, value = {
        'run': ('run_id', 'other-run'), 'exe_path': ('md_executable', str(tmp_path / 'other.exe')),
        'exe_hash': ('md_exe_sha256', 'f' * 64), 'snapshot': ('candidate_snapshot', str(tmp_path / 'other-snapshot')),
        'deployment': ('deployment_destination', str(tmp_path / 'other-deployment')),
        'late': ('observed_at', '2026-09-27T00:00:03+00:00'),
    }[changed]
    wrong[field] = value
    reason = 'CANDIDATE_PREFLIGHT_NOT_BEFORE_LAUNCH' if changed == 'late' else 'CANDIDATE_PREFLIGHT_SCOPE_MISMATCH'
    with pytest.raises(ValueError, match=reason):
        validate_candidate_preflight(wrong, **scope, launch=launch)


def test_prepare_cannot_backfill_missing_preflight_after_launch(tmp_path):
    root = tmp_path / 'candidate'
    run = root / 'native' / 'runs' / 'old-run'
    launch = run / 'stages' / 'launch' / 'original.json'
    launch.parent.mkdir(parents=True)
    launch.write_bytes(b'{"historic_launch": true}')
    original = launch.read_bytes()
    args = SimpleNamespace(candidate_root=root, run_id='old-run', run_root=run)
    with pytest.raises(ValueError, match='ORIGINAL_PREFLIGHT_MISSING_NO_RETROACTIVE_OBSERVATION'):
        prepare_candidate(args, None)
    assert launch.read_bytes() == original
    assert not (run / 'stages' / 'preflight').exists()
    assert not (root / 'CANDIDATE_BUILD.json').exists()


@pytest.mark.parametrize('alive_role', ['service', 'launcher'])
def test_missing_broker_descriptor_cannot_substitute_for_original_exit(tmp_path, monkeypatch, alive_role):
    import marvd_mcp.shared.bootstrap as bootstrap
    from marvd_mcp.broker.client import BrokerClient
    def identity(pid):
        return {'pid': pid, 'process_created_at': '2026-09-27T00:00:00+00:00',
                'executable_identity': 'a' * 64, 'executable_path': str(tmp_path / 'python.exe')}
    record = {'authority_root': str(tmp_path), 'process': identity(44001),
              'launcher_process': identity(44002), 'service': {}}
    alive_pid = 44001 if alive_role == 'service' else 44002
    live = set()
    monkeypatch.setattr(psutil, 'pid_exists', lambda pid: pid in live)
    monkeypatch.setattr(bootstrap, 'observe_process_identity', identity)
    monkeypatch.setattr(BrokerClient, 'descriptor', lambda self: None)
    monkeypatch.setattr(BrokerClient, 'live', lambda self: None)
    # Absent service AND launcher is admissible; missing discovery alone is not.
    require_original_broker_exited(tmp_path, record)
    live.add(alive_pid)
    with pytest.raises(ValueError, match='ORIGINAL_BROKER_PROCESS_STILL_ALIVE:' + alive_role):
        require_original_broker_exited(tmp_path, record)
    waits = []
    def wait(timeout):
        waits.append(timeout)
        raise psutil.TimeoutExpired(timeout, pid=alive_pid)
    handle = SimpleNamespace(pid=alive_pid, wait=wait)
    with pytest.raises(ValueError, match='ORIGINAL_BROKER_PROCESS_DID_NOT_EXIT:' + alive_role):
        require_original_broker_exited(tmp_path, record, processes={alive_role: handle}, timeout=0)
    assert waits == [0.0]
