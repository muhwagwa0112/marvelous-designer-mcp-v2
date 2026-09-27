"""CLI admission and minimal read wiring, never live MD."""
import json
import os
import subprocess
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import incident_recovery as cli


def test_closed_budget_prevents_context_and_publish(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, 'ledger', lambda args: SimpleNamespace(status=lambda: {'status': 'HALTED_BUDGET', 'wall_budget_exhausted': True}))
    monkeypatch.setattr(cli, 'owned_context', lambda args: pytest.fail('must not touch owned/live context'))
    with pytest.raises(ValueError, match='CLOSED_OR_EXPIRED'):
        cli.run(SimpleNamespace(command='probe'))


def test_cli_has_exact_bounded_commands_and_no_count_override():
    parser = cli.parser()
    with pytest.raises(SystemExit):
        parser.parse_args(['probe', '--repo', '.', '--run-root', '.', '--package-root', '.',
                          '--deployment', 'x', '--campaign', '4'])
    with pytest.raises(SystemExit):
        parser.parse_args(['probe', '--repo', '.', '--run-root', '.', '--package-root', '.',
                          '--deployment', 'x', '--campaign', '3', '--count', '100'])


def test_missing_owned_installation_stops_before_submit(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, 'ledger', lambda args: SimpleNamespace(status=lambda: {'status': 'ACTIVE', 'wall_budget_exhausted': False}))
    args = SimpleNamespace(command='probe', run_root=tmp_path, deployment=tmp_path / 'deployment.json')
    with pytest.raises(FileNotFoundError): cli.run(args)


def test_minimal_read_has_no_inspect_fanout(monkeypatch):
    from marvd_mcp.broker.worker import _read_batch
    calls = []
    session = SimpleNamespace(read=lambda name: calls.append(name) or {'patterns': 0})
    runtime = SimpleNamespace(bridge=SimpleNamespace(session=lambda pid: session, _incident_context={'incident_id': 'offline'}))
    job = {'job_id': 'offline', 'request': {}, 'cancel': lambda: False}
    result = _read_batch(job, runtime, ('scene_info',), max_calls=1)
    assert calls == ['scene_info'] and result['calls'] == 1 and session._incident_probe is True


def test_unsigned_campaign_cannot_authorize_fixture(tmp_path):
    from marvd_mcp.workflows.fixture_stages import require_final_probes
    with pytest.raises(FileNotFoundError):
        require_final_probes(tmp_path, None, {'candidate_id': 'untrusted'})


def test_stage_without_private_incident_context_cannot_bootstrap(tmp_path, monkeypatch):
    from marvd_mcp.workflows.fixture_stages import preflight_stage_payload
    import marvd_mcp.shared.bootstrap as bootstrap
    monkeypatch.setattr(bootstrap, 'bootstrap_probe', lambda *a, **k: pytest.fail('no bootstrap before context'))
    bridge = SimpleNamespace(verify_authority_root=lambda: tmp_path)
    with pytest.raises(FileNotFoundError):
        preflight_stage_payload(bridge, {'stage': 'raw_observe'}, 42, 'candidate')


def test_built_wheel_imports_exact_candidate_modules():
    build = json.loads(Path(os.environ['INCIDENT_BUILD_RESULT']).read_text(encoding='utf-8'))
    code = ('import json,marvd_mcp.ui_worker as u,marvd_mcp.broker.request_settlement as r,'
            'marvd_mcp.workflows.fixture_stages as f; '
            'print(json.dumps([u.__file__,r.__file__,f.__file__]))')
    observed = subprocess.run([build['python'], '-I', '-B', '-c', code],
                              capture_output=True, text=True, check=True, timeout=30)
    import hashlib
    for name in json.loads(observed.stdout):
        path = Path(name)
        assert path.resolve().is_relative_to(Path(build['python']).parents[1].resolve())
        relative = path.relative_to(Path(build['python']).parents[1] / 'Lib' / 'site-packages')
        source = ROOT / 'src' / relative
        assert hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(source.read_bytes()).digest()
