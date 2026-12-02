"""F08 orchestration tests. No venv install, production registration, or MD execution."""

import importlib.util
import json
import sys
import zipfile
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    'verify_final_installation',
    Path(__file__).resolve().parents[1] / 'scripts/verify_final_installation.py',
)
f08 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(f08)


@pytest.fixture
def inputs(tmp_path):
    snapshot = tmp_path / 'snapshot'
    snapshot.mkdir()
    (snapshot / 'uv.lock').write_text('locked')
    (snapshot / 'constraints.txt').write_text('example==1.0\n')
    (snapshot / 'source.py').write_text('value=1\n')
    f08.write_new(
        snapshot / 'input-inventory.json',
        {'source.py': f08.sha(snapshot / 'source.py'), 'uv.lock': f08.sha(snapshot / 'uv.lock')},
    )
    wheel = snapshot / 'candidate.whl'
    wheel.write_bytes(b'test wheel identity only')
    build = tmp_path / 'CANDIDATE_BUILD.json'
    bindings = tmp_path / 'bindings.json'
    domains = tmp_path / 'domain-profiles.json'
    f08.write_new(
        bindings,
        {
            'workflow.runtime_manifest': {'runtime_fingerprint': 'test'},
            'workflow.fixture': {'kind': 'workflow'},
        },
    )
    f08.write_new(domains, {'qualification': {'fixture': 'required'}})
    f08.write_new(
        build,
        dict(
            bindings=str(bindings),
            bindings_sha256=f08.sha(bindings),
            domain_profiles=str(domains),
            domain_profiles_sha256=f08.sha(domains),
            snapshot=str(snapshot),
            python=sys.executable,
            wheel=str(wheel),
            wheel_sha256=f08.sha(wheel),
            extras=[],
        ),
    )
    runtime = tmp_path / 'observed-runtime.json'
    f08.write_new(runtime, {'observed': 'test'})
    return build, runtime, tmp_path / 'fresh output'


def test_plan_is_read_only(inputs, capsys):
    assert (
        f08.main(
            [
                '--build-result',
                str(inputs[0]),
                '--runtime-manifest',
                str(inputs[1]),
                '--output-root',
                str(inputs[2]),
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report['status'] == 'NOT_RUN' and report['native_executed_now'] is False
    assert not inputs[2].exists()


@pytest.mark.parametrize('what', ['wheel', 'source', 'fresh'])
def test_input_identity_and_freshness(inputs, what):
    build = f08.read(inputs[0])
    if what == 'wheel':
        Path(build['wheel']).write_bytes(b'changed')
    if what == 'source':
        (Path(build['snapshot']) / 'source.py').write_text('changed')
    if what == 'fresh':
        inputs[2].mkdir()
    with pytest.raises(ValueError):
        f08.load_inputs(*inputs)


def test_qt_candidate_uses_same_extras_as_builder(inputs):
    from marvd_mcp.shared.codec import digest

    receipt = f08.read(inputs[0])
    receipt['extras'] = ['qt', 'usd']
    inputs[0].write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match='SEALED_QT_INPUT_REQUIRED'):
        f08.load_inputs(*inputs)
    shim = inputs[0].parent / 'python3.dll'
    shim.write_bytes(b'fixture shim')
    manifest = inputs[0].parent / 'qt-manifest.json'
    files = {'code.py': 'a' * 64, 'dependencies/qt/python3.dll': f08.sha(shim)}
    f08.write_new(manifest, {'files': files})
    for key, path in [('qt_bundle_manifest', manifest), ('python_stable_abi_dll', shim)]:
        receipt[key] = str(path)
        receipt[key + '_sha256'] = f08.sha(path)
    inputs[0].write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match='QT_BUNDLE_RUNTIME_MISMATCH'):
        f08.load_inputs(*inputs)
    inputs[1].write_text(json.dumps({'plugin_hash': digest({'code.py': 'a' * 64})}))
    assert f08.load_inputs(*inputs)['build']['extras'] == ['qt', 'usd']
    shim.write_bytes(b'changed')
    with pytest.raises(ValueError, match='SEALED_QT_INPUT_CHANGED'):
        f08.load_inputs(*inputs)
    receipt['extras'].append('unreviewed')
    inputs[0].write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match='UNSUPPORTED_EXTRAS'):
        f08.load_inputs(*inputs)


def test_production_rollback_helpers_only_in_sandbox(tmp_path):
    result = f08.rollback_sandbox(tmp_path / 'sandbox')
    assert result['status'] == 'passed'
    assert result['inverse']['unrelated_settings_preserved'] is True
    assert result['strict']['configuration_restored'] is True


def test_changed_candidate_entry_refused(tmp_path):
    from marvd_mcp.installation_rollback import rollback_added_entries

    root = tmp_path / 'sandbox'
    f08.rollback_sandbox(root)
    installed = f08.read(root / 'after.json')
    installed['plugins'][-1]['m_SourcePath'] = 'third-party-change.py'
    (root / 'pluginSettings.json').write_text(json.dumps(installed))
    before = (root / 'pluginSettings.json').read_bytes()
    with pytest.raises(ValueError, match='CANDIDATE_ENTRY_CHANGED'):
        rollback_added_entries(root / 'receipt.json')
    assert (root / 'pluginSettings.json').read_bytes() == before


def test_portable_export_excludes_private_state(tmp_path):
    root = tmp_path / 'bundle'
    root.mkdir()
    (root / 'code.py').write_text('value=1')
    (root / 'secret-v3.bin').write_bytes(b'LIVE_SECRET_NEVER_EXPORT')
    (root / 'bridge-v3.json').write_text('live_token')
    (root / 'dispatch_v3.py').write_text('private sidecar path')
    f08.write_new(root / 'manifest.json', {'files': {'code.py': f08.sha(root / 'code.py')}})
    report = f08.export_portable(root, tmp_path / 'portable.zip', {'register': False})
    with zipfile.ZipFile(report['path']) as archive:
        assert set(archive.namelist()) == {
            'bundle/code.py',
            'bundle/manifest.json',
            'install-recipe.json',
        }
        assert all(b'LIVE_SECRET_NEVER_EXPORT' not in archive.read(n) for n in archive.namelist())


@pytest.mark.parametrize('name', ['../secret.bin', 'secret-v3.bin', 'bridge-v3.json'])
def test_portable_refuses_private_or_escaping_manifest(tmp_path, name):
    (tmp_path / 'secret-v3.bin').write_bytes(b'private')
    f08.write_new(tmp_path / 'manifest.json', {'files': {name: '0' * 64}})
    with pytest.raises(ValueError):
        f08.export_portable(tmp_path, tmp_path / 'bad.zip', {})


def test_command_timeout_records_owned_process(tmp_path):
    with pytest.raises(RuntimeError, match='OWNED_CHILD_TIMEOUT'):
        f08.run_command(
            [sys.executable, '-c', 'import time; time.sleep(30)'],
            tmp_path,
            tmp_path / 'timeout.log',
            timeout=0.05,
        )
    result = f08.read(tmp_path / 'timeout.log.process.json')
    assert result['timed_out'] is True and result['remaining_owned_children'] == []
    assert result['returncode'] is not None


def test_orchestration_uses_two_isolated_installed_workers(inputs, monkeypatch):
    observed = []

    def fake_command(command, cwd, log, timeout=180):
        args = [str(x) for x in command]
        observed.append(args)
        if '--worker-request' in args:
            request = f08.read(args[-1])
            base = Path(request['base'])
            bundle = base / 'bundle'
            bundle.mkdir()
            (bundle / 'code.py').write_text('same-code')
            f08.write_new(
                bundle / 'manifest.json', {'files': {'code.py': f08.sha(bundle / 'code.py')}}
            )
            f08.write_new(
                base / 'clean-install.json',
                dict(
                    status='passed',
                    server_bundle_sha256='a',
                    runtime_fingerprint='b',
                    native_bindings_sha256='c',
                    installed_domain_profiles_sha256='e',
                    bindings_sha256=request['bindings_sha256'],
                    domain_profiles_sha256=request['domain_profiles_sha256'],
                    bundle_files={'code.py': 'd'},
                    bundle_root=str(bundle),
                ),
            )

    monkeypatch.setattr(f08, 'run_command', fake_command)
    report = f08.execute(f08.load_inputs(*inputs))
    assert report['status'] == 'passed' and report['product_ready'] is False
    workers = [c for c in observed if '--worker-request' in c]
    assert len(workers) == 2 and all(c[1] == '-I' for c in workers)
    assert workers[0][0] != workers[1][0]
    installs = [c for c in observed if c[:3] == ['uv', 'pip', 'install']]
    assert len(installs) == 2 and installs[0][-1] == installs[1][-1]
    assert report['native_read'] == {
        'status': 'NOT_RUN',
        'reason': 'ARTIFACT_INSTALL_CHECK_DOES_NOT_RUN_MD',
    }
    assert report['native_plan_job'] == report['native_read']
    assert report['native_integration']['stage'] == 'F05/F08'
    assert report['clean_install_paths'] == [
        str((inputs[2] / label / 'clean-install.json').resolve())
        for label in ('clean', 'relocated path')
    ]


def test_failure_receipt_is_preserved(inputs, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError('owned install failure')

    monkeypatch.setattr(f08, 'run_command', fail)
    with pytest.raises(RuntimeError):
        f08.execute(f08.load_inputs(*inputs))
    report = f08.read(inputs[2] / 'relocated-reinstall.json')
    assert report['status'] == 'failed' and report['error'] == 'owned install failure'


@pytest.mark.parametrize('key', ['bindings', 'domain_profiles'])
def test_sealed_policy_tamper_is_rejected(inputs, key):
    loaded = f08.load_inputs(*inputs)
    Path(loaded[key]).write_text('{"changed":true}')
    with pytest.raises(ValueError, match='SEALED_INPUT_HASH_MISMATCH'):
        f08.read_sealed_policy(loaded)
    with pytest.raises(ValueError, match='SEALED_INPUT_HASH_MISMATCH'):
        f08.load_inputs(*inputs)


def test_exact_sealed_policy_retains_fixture_and_domains(inputs, tmp_path):
    from marvd_mcp.shared.codec import canonical_bytes

    loaded = f08.load_inputs(*inputs)
    bindings, domains = f08.read_sealed_policy(loaded)
    assert 'workflow.fixture' in bindings and 'qualification' in domains
    bundle = tmp_path / 'installed'
    bundle.mkdir()
    (bundle / 'native_bindings.json').write_bytes(canonical_bytes(bindings))
    (bundle / 'domain_profiles.json').write_bytes(canonical_bytes(domains))
    f08.verify_installed_policy(bundle, bindings, domains)
    (bundle / 'native_bindings.json').write_bytes(
        canonical_bytes({'workflow.runtime_manifest': bindings['workflow.runtime_manifest']})
    )
    with pytest.raises(ValueError, match='INSTALLED_SEALED_POLICY_MISMATCH'):
        f08.verify_installed_policy(bundle, bindings, domains)


def test_sealed_policy_required_no_first_edit_fallback(inputs):
    build = f08.read(inputs[0])
    build.pop('bindings_sha256')
    inputs[0].write_text(json.dumps(build))
    with pytest.raises(ValueError, match='SEALED_INPUT_REQUIRED:bindings'):
        f08.load_inputs(*inputs)
