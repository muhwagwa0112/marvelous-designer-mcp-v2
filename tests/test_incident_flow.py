"""CLI admission and minimal read wiring, never live MD."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import incident_recovery as cli

ROOT = Path(__file__).resolve().parents[1]


def test_recorded_budget_caps_no_longer_block_development_entry(monkeypatch, tmp_path):
    """Retired policy: recorded repair/campaign caps are signals, not a work gate.

    The ledger still reports its recorded limits, but entry is decided by the real
    current ownership check below instead of an exhausted approval counter.
    """
    recorded = SimpleNamespace(
        status=lambda: {
            'status': 'ACTIVE',
            'wall_budget_exhausted': False,
            'used': {'transport_campaigns': 9},
            'limits': {'transport_campaigns': 3},
        }
    )
    monkeypatch.setattr(cli, 'control_for', lambda args: recorded)
    monkeypatch.setattr(
        cli,
        'owned_context',
        lambda args: (_ for _ in ()).throw(FileNotFoundError('no owned record')),
    )
    args = SimpleNamespace(
        command='probe',
        run_root=tmp_path,
        deployment=tmp_path / 'deployment.json',
        campaign=4,
        campaign_extension=None,
        run_id='run',
        package_root=tmp_path,
    )
    with pytest.raises(FileNotFoundError):
        cli.run(args)


def test_package_file_presence_no_longer_selects_ledger_mode(tmp_path, monkeypatch):
    """A past package without ROOT_CONTRACT/BUDGET must not stop current development."""
    import incident_execution

    seen = {}

    class FakeLedger:
        def __init__(self, repo, *, defect_id, hypothesis):
            seen.update(repo=repo, defect_id=defect_id, hypothesis=hypothesis)

    monkeypatch.setattr(incident_execution, 'ActionLedger', FakeLedger)
    args = SimpleNamespace(package_root=tmp_path, repo=tmp_path, defect_id='C03', hypothesis='h')
    assert isinstance(cli.ledger(args), FakeLedger)
    assert seen == {'repo': tmp_path, 'defect_id': 'C03', 'hypothesis': 'h'}


def test_historical_uncertain_action_does_not_block_the_current_run_campaign():
    """Recorded history is preserved; only this run's own unsettled mutation gates."""
    status = {
        'actions': [
            {
                'id': 'old-run:campaign-3',
                'charges': '{"transport_campaigns": 1}',
                'outcome': 'uncertain',
                'settlement_resolved': False,
            },
            {
                'id': 'new-run:build',
                'charges': '{"candidate_builds": 1}',
                'outcome': 'completed',
                'settlement_resolved': False,
            },
        ]
    }
    assert cli.campaign_admission(status, 'new-run', 1) == {
        'used_campaigns': 0,
        'unsettled_actions': [],
        'accepted': True,
    }
    unsettled = {
        'actions': [
            *status['actions'],
            {
                'id': 'new-run:campaign-1',
                'charges': '{"transport_campaigns": 1}',
                'outcome': 'uncertain',
                'settlement_resolved': False,
            },
        ]
    }
    second = cli.campaign_admission(unsettled, 'new-run', 2)
    assert second['accepted'] is False and second['unsettled_actions'] == ['new-run:campaign-1']
    assert cli.campaign_admission(unsettled, 'new-run', 1)['accepted'] is False


def test_authenticated_bootstrap_supersedes_only_commandless_setup_timeout():
    action = {
        'id': 'run:bootstrap',
        'charges': '{"setup_native_requests": 1}',
        'outcome': 'uncertain',
        'settlement_resolved': False,
        'request_ids': [],
    }
    status = {'actions': [action]}
    assert not cli.campaign_admission(status, 'run', 1)['accepted']
    assert cli.campaign_admission(status, 'run', 1, authenticated_bootstrap=True)['accepted']
    assert action['outcome'] == 'uncertain'
    action['request_ids'] = ['unsettled-native-request']
    assert not cli.campaign_admission(status, 'run', 1, authenticated_bootstrap=True)['accepted']
    action.update(id='run:fixture-create-saved', request_ids=[])
    assert not cli.campaign_admission(status, 'run', 1, authenticated_bootstrap=True)['accepted']


def test_cli_has_exact_bounded_commands_and_no_count_override():
    parser = cli.parser()
    parsed = parser.parse_args(
        [
            'probe',
            '--repo',
            '.',
            '--run-root',
            '.',
            '--package-root',
            '.',
            '--deployment',
            'x',
            '--campaign',
            '4',
        ]
    )
    assert parsed.campaign == 4 and parsed.campaign_extension is None
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                'probe',
                '--repo',
                '.',
                '--run-root',
                '.',
                '--package-root',
                '.',
                '--deployment',
                'x',
                '--campaign',
                '0',
            ]
        )
    with pytest.raises(SystemExit):
        parser.parse_args(
            [
                'probe',
                '--repo',
                '.',
                '--run-root',
                '.',
                '--package-root',
                '.',
                '--deployment',
                'x',
                '--campaign',
                '3',
                '--count',
                '100',
            ]
        )


def test_missing_owned_installation_stops_before_submit(monkeypatch, tmp_path):
    monkeypatch.setattr(
        cli,
        'control_for',
        lambda args: SimpleNamespace(
            status=lambda: {'status': 'ACTIVE', 'wall_budget_exhausted': False}
        ),
    )
    args = SimpleNamespace(
        command='probe', run_root=tmp_path, deployment=tmp_path / 'deployment.json'
    )
    with pytest.raises(FileNotFoundError):
        cli.run(args)


def test_minimal_read_has_no_inspect_fanout(monkeypatch):
    from marvd_mcp.broker.worker import _read_batch

    calls = []
    session = SimpleNamespace(read=lambda name: calls.append(name) or {'patterns': 0})
    runtime = SimpleNamespace(
        bridge=SimpleNamespace(
            session=lambda pid: session, _incident_context={'incident_id': 'offline'}
        )
    )
    job = {'job_id': 'offline', 'request': {}, 'cancel': lambda: False}
    result = _read_batch(job, runtime, ('scene_info',), max_calls=1)
    assert calls == ['scene_info'] and result['calls'] == 1 and session._incident_probe is True


def test_unsigned_campaign_cannot_authorize_fixture(tmp_path):
    from marvd_mcp.workflows.fixture_stages import require_final_probes

    with pytest.raises(FileNotFoundError):
        require_final_probes(tmp_path, None, {'candidate_id': 'untrusted'})


def test_stage_without_private_incident_context_cannot_bootstrap(tmp_path, monkeypatch):
    import marvd_mcp.shared.bootstrap as bootstrap
    from marvd_mcp.workflows.fixture_stages import preflight_stage_payload

    monkeypatch.setattr(
        bootstrap, 'bootstrap_probe', lambda *a, **k: pytest.fail('no bootstrap before context')
    )
    bridge = SimpleNamespace(verify_authority_root=lambda: tmp_path)
    with pytest.raises(FileNotFoundError):
        preflight_stage_payload(bridge, {'stage': 'raw_observe'}, 42, 'candidate')


def test_built_wheel_imports_exact_candidate_modules(tmp_path):
    receipt = os.environ.get('INCIDENT_BUILD_RESULT')
    if receipt:
        python = Path(json.loads(Path(receipt).read_text(encoding='utf-8'))['python'])
    else:
        dist = tmp_path / 'dist'
        environment = tmp_path / 'venv'
        subprocess.run(['uv', 'build', '--wheel', '--out-dir', dist], cwd=ROOT, check=True)
        (wheel,) = dist.glob('*.whl')
        subprocess.run(['uv', 'venv', '--python', sys.executable, environment], check=True)
        python = environment / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        constraints = tmp_path / 'constraints.txt'
        subprocess.run(
            [
                'uv',
                'export',
                '--frozen',
                '--no-dev',
                '--no-emit-project',
                '--output-file',
                constraints,
            ],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            check=True,
        )
        subprocess.run(
            ['uv', 'pip', 'install', '--python', python, '-c', constraints, wheel], check=True
        )
    code = (
        'import json,sysconfig,marvd_mcp.ui_worker as u,marvd_mcp.broker.request_settlement as r,'
        'marvd_mcp.workflows.fixture_stages as f; '
        'print(json.dumps([sysconfig.get_path("purelib"),u.__file__,r.__file__,f.__file__]))'
    )
    observed = subprocess.run(
        [python, '-I', '-B', '-c', code],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    import hashlib

    site_packages, *module_paths = json.loads(observed.stdout)
    assert Path(site_packages).resolve().is_relative_to(python.parents[1].resolve())
    for name in module_paths:
        path = Path(name)
        assert path.resolve().is_relative_to(Path(site_packages).resolve())
        relative = path.relative_to(Path(site_packages))
        source = ROOT / 'src' / relative
        assert (
            hashlib.sha256(path.read_bytes()).digest()
            == hashlib.sha256(source.read_bytes()).digest()
        )
