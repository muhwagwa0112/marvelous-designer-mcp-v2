"""F08 clean/relocated installed-wheel stdio evidence; never register or launch MD.

Default is a read-only plan. --execute requires a fresh output root and performs real
venv installs. Child actions run with the installed interpreter's -I; no PYTHONPATH.
Native read and F05 journey are deliberately NOT_RUN, separate from install/stdio.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write_new(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)


def safe_member(root, name):
    if (
        not isinstance(name, str)
        or not name
        or '\\' in name
        or ':' in name
        or PurePosixPath(name).is_absolute()
        or any(p in ('', '.', '..') for p in name.split('/'))
    ):
        raise ValueError('UNSAFE_BUNDLE_MEMBER')
    path = Path(root)
    for part in name.split('/'):
        path = path / part
        if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
            raise ValueError('BUNDLE_REPARSE_REFUSED')
    if not path.resolve().is_relative_to(Path(root).resolve()) or not path.is_file():
        raise ValueError('UNSAFE_BUNDLE_MEMBER')
    return path


def sealed_qt_dependencies(inputs, runtime):
    from marvd_mcp.shared.codec import digest

    for key in ('qt_bundle_manifest', 'python_stable_abi_dll'):
        if not inputs.get(key) or not inputs.get(key + '_sha256'):
            raise ValueError('SEALED_QT_INPUT_REQUIRED:' + key)
        if sha(inputs[key]) != inputs[key + '_sha256']:
            raise ValueError('SEALED_QT_INPUT_CHANGED:' + key)
    files = read(inputs['qt_bundle_manifest'])['files']
    if digest({n: h for n, h in files.items() if n.endswith('.py')}) != runtime.get('plugin_hash'):
        raise ValueError('QT_BUNDLE_RUNTIME_MISMATCH')
    dependencies = {n: h for n, h in files.items() if n.startswith('dependencies/qt/')}
    if dependencies.get('dependencies/qt/python3.dll') != inputs['python_stable_abi_dll_sha256']:
        raise ValueError('QT_BUNDLE_SHIM_MISMATCH')
    return dependencies


def load_inputs(build_result, runtime_manifest, output_root, bindings=None, domain_profiles=None):
    build = read(build_result)
    required = ('snapshot', 'python', 'wheel', 'wheel_sha256')
    if not isinstance(build, dict) or any(not build.get(k) for k in required):
        raise ValueError('CANDIDATE_BUILD_FIELDS_REQUIRED')
    wheel = Path(build['wheel']).resolve(strict=True)
    snapshot = Path(build['snapshot']).resolve(strict=True)
    constraints = snapshot / 'constraints.txt'
    inventory_path = snapshot / 'input-inventory.json'
    inventory = read(inventory_path)
    if not isinstance(inventory, dict) or not inventory:
        raise ValueError('SOURCE_INVENTORY_REQUIRED')
    for name, expected in inventory.items():
        if sha(safe_member(snapshot, name)) != expected:
            raise ValueError('SOURCE_SNAPSHOT_HASH_MISMATCH:' + name)
    if sha(wheel) != build['wheel_sha256']:
        raise ValueError('WHEEL_HASH_MISMATCH')
    if not constraints.is_file() or not Path(build['python']).is_file():
        raise ValueError('BUILD_ENVIRONMENT_OR_CONSTRAINTS_MISSING')
    extras = build.get('extras', [])
    if not isinstance(extras, list) or any(extra not in ('usd', 'qt') for extra in extras):
        raise ValueError('UNSUPPORTED_EXTRAS')
    output = Path(output_root).resolve()
    if output.exists():
        raise ValueError('FRESH_OUTPUT_ROOT_REQUIRED')
    runtime = Path(runtime_manifest).resolve(strict=True)
    runtime_data = read(runtime)
    if 'qt' in extras:
        sealed_qt_dependencies(build, runtime_data)
    sealed = {}
    for name, supplied in (('bindings', bindings), ('domain_profiles', domain_profiles)):
        location = supplied or build.get(name)
        expected = build.get(name + '_sha256')
        if not location or not isinstance(expected, str) or len(expected) != 64:
            raise ValueError('SEALED_INPUT_REQUIRED:' + name)
        path = Path(location).resolve(strict=True)
        raw_hash = sha(path)
        if raw_hash != expected:
            raise ValueError('SEALED_INPUT_HASH_MISMATCH:' + name)
        value = read(path)
        if not isinstance(value, dict) or not value:
            raise ValueError('SEALED_INPUT_MAPPING_REQUIRED:' + name)
        sealed[name] = str(path)
        sealed[name + '_sha256'] = raw_hash
    artifact_roots = build.get('artifact_roots', [])
    if artifact_roots and (
        len(artifact_roots) != 1
        or not Path(artifact_roots[0]).resolve().is_relative_to(output.parent)
    ):
        raise ValueError('SEALED_ARTIFACT_ROOT_OUTSIDE_RUN')
    return dict(
        **sealed,
        build=build,
        artifact_roots=artifact_roots,
        wheel=str(wheel),
        constraints=str(constraints),
        runtime=str(runtime),
        output_root=str(output),
        wheel_sha256=sha(wheel),
        constraints_sha256=sha(constraints),
        runtime_manifest_sha256=sha(runtime),
        source_inventory_sha256=sha(inventory_path),
        lockfile_sha256=sha(snapshot / 'uv.lock'),
        source_commit=build.get('source_commit'),
        build_result_sha256=sha(build_result),
    )


def run_command(command, cwd, log, timeout=180):
    """Bounded child lifetime; kill only descendants of this exact owned Popen."""
    env = {k: v for k, v in os.environ.items() if k not in {'PYTHONPATH', 'PYTHONHOME'}}
    process = subprocess.Popen(
        [str(x) for x in command],
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        raw, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        import psutil

        children = psutil.Process(process.pid).children(recursive=True)
        for child in reversed(children):
            with contextlib.suppress(psutil.NoSuchProcess):
                child.kill()
        process.kill()
        raw, _ = process.communicate(timeout=10)
        _, alive = psutil.wait_procs(children, timeout=10)
        Path(log).write_bytes(raw)
        write_new(
            str(log) + '.process.json',
            dict(
                pid=process.pid,
                returncode=process.returncode,
                timed_out=True,
                remaining_owned_children=[p.pid for p in alive],
            ),
        )
        raise RuntimeError('OWNED_CHILD_TIMEOUT:' + str(log)) from None
    Path(log).write_bytes(raw)
    write_new(
        str(log) + '.process.json',
        dict(pid=process.pid, returncode=process.returncode, timed_out=False),
    )
    if process.returncode:
        raise RuntimeError('CHILD_FAILED:' + str(log))


def export_portable(bundle_root, target, recipe):
    """Export only manifest-owned code/bindings; no wrapper, sidecar, state or token."""
    root = Path(bundle_root)
    manifest = read(root / 'manifest.json')
    members = []
    for name, expected in manifest['files'].items():
        if (
            any(
                word in name.lower()
                for word in ('secret', 'token', 'sidecar', 'bridge-v3', 'deployment')
            )
            and name != 'secret_store.py'
        ):
            raise ValueError('PRIVATE_BUNDLE_MEMBER_REFUSED:' + name)
        path = safe_member(root, name)
        if sha(path) != expected:
            raise ValueError('BUNDLE_FILE_HASH_MISMATCH:' + name)
        members.append((name, path))
    # No recursive directory export: even unlisted secret files can never enter the ZIP.
    with zipfile.ZipFile(target, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, path in members:
            archive.write(path, 'bundle/' + name)
        archive.write(root / 'manifest.json', 'bundle/manifest.json')
        archive.writestr('install-recipe.json', json.dumps(recipe, indent=2))
    return dict(
        path=str(target),
        sha256=sha(target),
        files=len(members) + 2,
        includes_secret=False,
        includes_live_sidecar=False,
        relocation=(
            'regenerate deployment/sidecar/wrapper with shadow_install; archived authority is '
            'historical'
        ),
    )


def rollback_sandbox(root):
    """Exercise production rollback helpers exclusively against task-owned config copies."""
    from marvd_mcp.install_v3 import rollback_shadow
    from marvd_mcp.installation_rollback import rollback_added_entries

    root = Path(root)
    root.mkdir(parents=True, exist_ok=False)
    before = {'plugins': [{'m_PlugInTitle': 'user'}], 'version': 2}
    installed = {
        'plugins': before['plugins'] + [{'m_PlugInTitle': 'candidate', 'm_SourcePath': 'owned.py'}],
        'version': 2,
    }
    target = root / 'pluginSettings.json'
    backup = root / 'before.json'
    post = root / 'after.json'
    write_new(backup, before)
    write_new(post, installed)
    write_new(target, installed)
    receipt = dict(
        mode='shadow_v3',
        shadow_name='f08-candidate',
        targets=[
            dict(
                path=str(target),
                backup=str(backup),
                post_backup=str(post),
                pre_sha256=sha(backup),
                post_sha256=sha(post),
            )
        ],
    )
    receipt_path = root / 'receipt.json'
    write_new(receipt_path, receipt)
    strict = rollback_shadow(receipt_path)
    if target.read_bytes() != backup.read_bytes():
        raise ValueError('STRICT_ROLLBACK_BYTES_MISMATCH')
    third_party = {
        **installed,
        'theme': 'third-party',
        'plugins': installed['plugins'] + [{'m_PlugInTitle': 'later-user'}],
    }
    target.write_text(json.dumps(third_party), encoding='utf-8')
    try:
        rollback_shadow(receipt_path)
    except ValueError as error:
        if str(error) != 'CONFIG_CHANGED_SINCE_INSTALL':
            raise
    else:
        raise ValueError('HASH_GUARD_DID_NOT_REFUSE')
    inverse = rollback_added_entries(receipt_path)
    if read(target) != {
        **before,
        'theme': 'third-party',
        'plugins': before['plugins'] + [{'m_PlugInTitle': 'later-user'}],
    }:
        raise ValueError('UNRELATED_CONFIG_CHANGED')
    return dict(status='passed', scope='task_owned_sandbox_only', strict=strict, inverse=inverse)


async def installed_stdio(python, deployment):
    from datetime import timedelta

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=str(python), args=['-I', '-m', 'marvd_mcp', '--deployment', str(deployment)]
    )
    async with asyncio.timeout(120):
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(
                reader, writer, read_timeout_seconds=timedelta(seconds=30)
            ) as client:
                initialize = await client.initialize()
                listing = await client.list_tools()
                names = [tool.name for tool in listing.tools]
                if not {'md_status', 'md_scene_inspect', 'md_plan_apply'}.issubset(names):
                    raise ValueError('REQUIRED_INSTALLED_TOOLS_MISSING')
                status = await client.call_tool('md_status', {})
                if status.isError:
                    raise ValueError('INSTALLED_STATUS_FAILED')
                resource = await client.read_resource('md://status')
                if not resource.contents:
                    raise ValueError('INSTALLED_RESOURCE_EMPTY')
                return dict(
                    status='passed',
                    initialize=initialize.model_dump(mode='json'),
                    tools=names,
                    status_response=status.model_dump(mode='json'),
                    read=resource.model_dump(mode='json'),
                    native_read={
                        'status': 'NOT_RUN',
                        'reason': 'ARTIFACT_INSTALL_CHECK_DOES_NOT_RUN_MD',
                    },
                    native_plan_job={
                        'status': 'NOT_RUN',
                        'reason': 'ARTIFACT_INSTALL_CHECK_DOES_NOT_RUN_MD',
                    },
                    native_executed_now=False,
                )


def read_sealed_policy(request):
    """Build-result hashes pin exact input bytes; never regenerate a smaller profile."""
    result = []
    for name in ('bindings', 'domain_profiles'):
        path = Path(request[name])
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != request[name + '_sha256']:
            raise ValueError('SEALED_INPUT_HASH_MISMATCH:' + name)
        value = json.loads(raw.decode('utf-8-sig'))
        if not isinstance(value, dict) or not value:
            raise ValueError('SEALED_INPUT_MAPPING_REQUIRED:' + name)
        result.append(value)
    return tuple(result)


def verify_installed_policy(bundle, bindings, domain_profiles):
    # Installer serializes canonically. Preserve raw input hashes separately from
    # canonical installed hashes, and refuse even a silent added default binding.
    from marvd_mcp.shared.codec import canonical_bytes

    for filename, value in (
        ('native_bindings.json', bindings),
        ('domain_profiles.json', domain_profiles),
    ):
        if (Path(bundle) / filename).read_bytes() != canonical_bytes(value):
            raise ValueError('INSTALLED_SEALED_POLICY_MISMATCH:' + filename)


def installed_worker(request):
    """Runs only under installed python -I; uses wheel resources, never checkout source_root."""
    import sysconfig

    import marvd_mcp
    from marvd_mcp.bundle import compute_server_bundle_digest
    from marvd_mcp.config import PUBLIC_PLUGIN_SETTINGS
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.install import CODEX_CONFIG
    from marvd_mcp.install_v3 import shadow_install
    from marvd_mcp.shared.codec import digest

    base = Path(request['base'])
    environment = Path(sys.prefix).resolve()
    module = Path(marvd_mcp.__file__).resolve()
    if environment != Path(request['environment']).resolve() or not module.is_relative_to(
        environment
    ):
        raise ValueError('INSTALLED_IMPORT_OUTSIDE_VENV')
    configs = [Path(PUBLIC_PLUGIN_SETTINGS), Path(CODEX_CONFIG)]

    def production_hashes():
        return {str(p): sha(p) if p.is_file() else None for p in configs}

    before = production_hashes()
    report = {'status': 'failed', 'production_before': before}
    try:
        runtime = read(request['runtime'])
        expected_qt = (
            sealed_qt_dependencies(request, runtime) if 'qt' in request.get('extras', []) else {}
        )
        fingerprint = runtime_fingerprint(runtime)
        bindings, domain_profiles = read_sealed_policy(request)
        if not fingerprint:
            raise ValueError('RUNTIME_FINGERPRINT_MISSING')
        from marvd_mcp.qualification.fixture_layout import (
            artifact_only_install_layout,
            provision_fixture_authority,
        )

        local_layout = artifact_only_install_layout(base)
        provision_fixture_authority(local_layout)
        artifact_root = Path(local_layout['artifact_root'])
        record = shadow_install(
            destination=base / 'candidate',
            artifact_root=artifact_root,
            native_bindings=bindings,
            domain_profiles=domain_profiles,
            profile_id='final-candidate',
            qt_dependency_root=(
                Path(sysconfig.get_path('platlib')) if 'qt' in request.get('extras', []) else None
            ),
            python_stable_abi_dll=Path(request['python_stable_abi_dll']) if expected_qt else None,
            profile_version=4,
            authority_root=Path(local_layout['authority_root']),
            register=False,
        )
        if record.get('registration_performed'):
            raise ValueError('REGISTRATION_FORBIDDEN')
        deployed = Path(record['deployment_path'])
        bundle = Path(record['bundle_root'])
        manifest = read(bundle / 'manifest.json')
        installed_qt = {
            n: h for n, h in manifest['files'].items() if n.startswith('dependencies/qt/')
        }
        if installed_qt != expected_qt:
            raise ValueError('INSTALLED_QT_DEPENDENCY_BYTES_MISMATCH')
        plugin_hash = digest(
            {name: sha(bundle / name) for name in manifest['files'] if name.endswith('.py')}
        )
        if runtime.get('plugin_hash') != plugin_hash:
            raise ValueError('INSTALLED_RUNTIME_PLUGIN_HASH_MISMATCH')
        read(bundle / 'native_bindings.json')
        if any(b.get('runtime_fingerprint') not in (None, fingerprint) for b in bindings.values()):
            raise ValueError('INSTALLED_RUNTIME_BINDING_MISMATCH')
        verify_installed_policy(bundle, bindings, domain_profiles)
        server_digest = compute_server_bundle_digest()
        if manifest['server_bundle_sha256'] != server_digest:
            raise ValueError('INSTALLED_SERVER_BUNDLE_MISMATCH')
        smoke = asyncio.run(installed_stdio(sys.executable, deployed))
        write_new(base / 'installed-stdio-smoke.json', smoke)
        rollback = rollback_sandbox(base / 'rollback-sandbox')
        write_new(base / 'rollback.json', rollback)
        report.update(
            status='passed',
            installation_layout=local_layout,
            sealed_artifact_root=request.get('artifact_root'),
            module_path=str(module),
            module_sha256=sha(module),
            environment=str(environment),
            server_bundle_sha256=server_digest,
            plugin_hash=plugin_hash,
            runtime_fingerprint=fingerprint,
            runtime_observation='provided_existing_manifest_not_live_MD',
            bindings_sha256=request['bindings_sha256'],
            domain_profiles_sha256=request['domain_profiles_sha256'],
            native_bindings_sha256=sha(bundle / 'native_bindings.json'),
            installed_domain_profiles_sha256=sha(bundle / 'domain_profiles.json'),
            bundle_id=record['bundle_id'],
            bundle_manifest_sha256=sha(bundle / 'manifest.json'),
            bundle_files=manifest['files'],
            bundle_root=str(bundle),
            deployment_path=str(deployed),
            deployment_manifest_sha256=sha(deployed),
            registration_performed=False,
            profile_version=4,
            native_executed_now=False,
            native_read=smoke['native_read'],
            native_plan_job=smoke['native_plan_job'],
            rollback_scope='sandbox_only_no_production_registration',
            residue={
                'retained': True,
                'root': str(base),
                'reason': 'isolated evidence and private candidate retained; not zero residue',
            },
        )
    except Exception as error:
        report.update(error_type=type(error).__name__, error=str(error))
        raise
    finally:
        report['production_after'] = production_hashes()
        report['production_unchanged'] = before == report['production_after']
        if not report['production_unchanged']:
            report['status'] = 'failed'
        write_new(base / 'clean-install.json', report)
    if not report['production_unchanged']:
        raise ValueError('PRODUCTION_CONFIG_HASH_CHANGED')


def execute(inputs):
    root = Path(inputs['output_root'])
    root.mkdir(parents=True, exist_ok=False)
    reports = []
    report = {
        'status': 'failed',
        'inputs': inputs,
        'native_executed_now': False,
        'clean_install_paths': [],
        'native_integration': {
            'status': 'NOT_RUN',
            'stage': 'F05/F08',
            'reason': 'PENDING_INTEGRATION_EXECUTION',
        },
    }
    try:
        for label in ('clean', 'relocated path'):
            base = root / label
            base.mkdir()
            environment = base / 'venv'
            run_command(
                ['uv', 'venv', '--python', inputs['build']['python'], str(environment)],
                base,
                base / 'venv.log',
            )
            python = environment / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
            extras = inputs['build'].get('extras', [])
            package = (
                f"marvd-mcp[{','.join(extras)}] @ {Path(inputs['wheel']).as_uri()}"
                if extras
                else inputs['wheel']
            )
            if (
                sha(inputs['wheel']) != inputs['wheel_sha256']
                or sha(inputs['constraints']) != inputs['constraints_sha256']
                or sha(inputs['runtime']) != inputs['runtime_manifest_sha256']
            ):
                raise ValueError('EXECUTION_INPUT_CHANGED')
            run_command(
                [
                    'uv',
                    'pip',
                    'install',
                    '--python',
                    python,
                    '--constraint',
                    inputs['constraints'],
                    package,
                ],
                base,
                base / 'pip.log',
                timeout=300,
            )
            read_sealed_policy(inputs)
            request = base / 'request.json'
            write_new(
                request,
                dict(
                    base=str(base),
                    environment=str(environment),
                    extras=extras,
                    **{
                        key: inputs['build'][key]
                        for key in (
                            'qt_bundle_manifest',
                            'qt_bundle_manifest_sha256',
                            'python_stable_abi_dll',
                            'python_stable_abi_dll_sha256',
                        )
                        if 'qt' in extras
                    },
                    runtime=inputs['runtime'],
                    artifact_root=(inputs.get('artifact_roots') or [None])[0],
                    **{
                        key: inputs[key]
                        for key in (
                            'bindings',
                            'bindings_sha256',
                            'domain_profiles',
                            'domain_profiles_sha256',
                        )
                    },
                ),
            )
            run_command(
                [python, '-I', str(Path(__file__).resolve()), '--worker-request', request],
                base,
                base / 'worker.log',
                timeout=180,
            )
            installed = read(base / 'clean-install.json')
            reports.append(installed)
            report['clean_install_paths'].append(str((base / 'clean-install.json').resolve()))
            if installed['status'] != 'passed':
                raise ValueError('INSTALLATION_NOT_PASSED')
        keys = (
            'server_bundle_sha256',
            'runtime_fingerprint',
            'native_bindings_sha256',
            'installed_domain_profiles_sha256',
            'bindings_sha256',
            'domain_profiles_sha256',
            'bundle_files',
        )
        if any(reports[0][key] != reports[1][key] for key in keys):
            raise ValueError('RELOCATED_RUNTIME_MISMATCH')
        # Whole bundle IDs intentionally differ: v4 authority_root is deployment-specific.
        portable = export_portable(
            reports[0]['bundle_root'],
            root / 'candidate-bundle.zip',
            dict(
                profile_version=4,
                register=False,
                wheel_sha256=inputs['wheel_sha256'],
                constraints_sha256=inputs['constraints_sha256'],
                runtime_manifest_sha256=inputs['runtime_manifest_sha256'],
                bindings_sha256=inputs['bindings_sha256'],
                domain_profiles_sha256=inputs['domain_profiles_sha256'],
                installer='marvd_mcp.install_v3.shadow_install',
                source_root=None,
                extras=inputs['build'].get('extras', []),
                **(
                    dict(
                        qt_dependency_root='site-packages of the new locked Qt environment',
                        python_stable_abi_dll='bundle/dependencies/qt/python3.dll',
                        python_stable_abi_dll_sha256=inputs['build'][
                            'python_stable_abi_dll_sha256'
                        ],
                        observed_bundle_manifest_sha256=inputs['build'][
                            'qt_bundle_manifest_sha256'
                        ],
                        qt_dependency_hashes={
                            n: h
                            for n, h in reports[0]['bundle_files'].items()
                            if n.startswith('dependencies/qt/')
                        },
                    )
                    if 'qt' in inputs['build'].get('extras', [])
                    else {}
                ),
                required_inputs=[
                    'same wheel',
                    'same constraints',
                    'observed runtime manifest',
                    'sealed bindings JSON',
                    'sealed domain profiles JSON',
                    'fresh destination',
                    'fresh authority_root',
                ],
                note=(
                    'Regenerate local deployment and private secret; never reuse archived '
                    'authority_root or wrapper.'
                ),
            ),
        )
        report.update(
            status='passed',
            scope='artifact_installation_and_non_native_stdio_only',
            installs=reports,
            portable_bundle=portable,
            relocated_identity_keys=list(keys),
            native_read={'status': 'NOT_RUN', 'reason': 'ARTIFACT_INSTALL_CHECK_DOES_NOT_RUN_MD'},
            native_plan_job={
                'status': 'NOT_RUN',
                'reason': 'ARTIFACT_INSTALL_CHECK_DOES_NOT_RUN_MD',
            },
            product_ready=False,
        )
    except Exception as error:
        report.update(error_type=type(error).__name__, error=str(error), installs=reports)
        raise
    finally:
        write_new(root / 'relocated-reinstall.json', report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-result', type=Path)
    parser.add_argument('--runtime-manifest', type=Path)
    parser.add_argument('--output-root', type=Path)
    parser.add_argument(
        '--bindings',
        type=Path,
        help='sealed JSON; expected bindings_sha256 comes from build result',
    )
    parser.add_argument(
        '--domain-profiles',
        type=Path,
        help='sealed JSON; expected domain_profiles_sha256 comes from build result',
    )
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--worker-request', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker_request:
        installed_worker(read(args.worker_request))
        return 0
    if not all((args.build_result, args.runtime_manifest, args.output_root)):
        parser.error('--build-result, --runtime-manifest and --output-root are required')
    inputs = load_inputs(
        args.build_result,
        args.runtime_manifest,
        args.output_root,
        args.bindings,
        args.domain_profiles,
    )
    if args.execute:
        result = execute(inputs)
    else:
        result = dict(
            status='NOT_RUN',
            mode='plan',
            inputs=inputs,
            registration_performed=False,
            native_executed_now=False,
            required_execution='rerun with --execute after final candidate seal',
        )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
