"""Compose existing candidate build/install/launch stages without entering full qualification."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

from native_driver_support import latest_attempt, write_attempt

from marvd_mcp.atomic import atomic_write_json
from marvd_mcp.broker.no_entry_settlement import _authenticated_stored
from marvd_mcp.shared.codec import loads
from marvd_mcp.shared.fence import InstanceGuard


def retire_original(args):
    """The existing hash-guarded inverse, only after authenticated quiescence and absent hosts."""
    import sqlite3

    import psutil
    from incident_original import original_context
    from native_driver_installation import rollback_registration

    from marvd_mcp.broker.request_settlement import inspect_request
    from marvd_mcp.broker.service import read_descriptor
    from marvd_mcp.qualification.host_runner import discover_host

    if not args.source_run_id or not args.original_request_id:
        raise ValueError('ORIGINAL_REGISTRATION_REFERENCE_REQUIRED')
    original_args = SimpleNamespace(**vars(args), request_id=args.original_request_id)
    client, _, _, installation = original_context(original_args)
    guard = InstanceGuard.for_instance(client.paths.instance.to_dict(), timeout_ms=0)
    if not guard.acquire().acquired:
        raise ValueError('ORIGINAL_NATIVE_GUARD_BUSY')
    try:
        observation = discover_host()
        if observation['instances']:
            raise ValueError('UNOWNED_RUNNING_MD')
        descriptor = read_descriptor(Path(client.authority_root))
        if descriptor and psutil.pid_exists(descriptor['pid']):
            raise ValueError('ORIGINAL_BROKER_STILL_RUNNING')
        from scripts.native_driver_broker import ServiceAcquisition
        from scripts.native_driver_teardown import require_original_broker_exited

        registry = loads(args.source_registry.read_bytes())
        source = registry['runs'][args.source_run_id]
        original_service = ServiceAcquisition(
            Path(source['run_root']), args.source_run_id
        ).recorded()
        if original_service is None:
            raise ValueError('ORIGINAL_BROKER_ACQUISITION_REQUIRED')
        service_exits = require_original_broker_exited(client.authority_root, original_service)
        with sqlite3.connect(
            (Path(client.authority_root) / 'jobs.sqlite3').as_uri() + '?mode=ro', uri=True
        ) as db:
            if db.execute(
                "SELECT 1 FROM jobs WHERE state IN ('queued','running') LIMIT 1"
            ).fetchone():
                raise ValueError('ORIGINAL_JOBS_NOT_QUIESCENT')
        authenticated = []
        with client.execution.database.connection() as db:
            for row in db.execute('SELECT * FROM commands_v4 ORDER BY rowid').fetchall():
                if row['instance_process_key'] != client.paths.instance.key:
                    raise ValueError('ORIGINAL_OTHER_INSTANCE_UNSETTLED')
                if row['state'] == 'receipted':
                    receipt, sha = _authenticated_stored(db, client, row)
                    if receipt['effect_state'] not in {'none', 'applied'}:
                        raise ValueError('ORIGINAL_EFFECT_UNCERTAIN')
                    authenticated.append({'request_id': row['request_id'], 'receipt_sha256': sha})
                elif row['state'] == 'revoked':
                    value = inspect_request(
                        dispatcher=client, ownership=None, request_id=row['request_id']
                    )
                    if value['classification'] != 'ISSUED_REVOKED':
                        raise ValueError('ORIGINAL_REVOCATION_NOT_AUTHENTICATED')
                else:
                    raise ValueError('ORIGINAL_REQUEST_UNSETTLED')
        registry = loads(args.source_registry.read_bytes())
        source = registry['runs'][args.source_run_id]
        result = rollback_registration(
            installation,
            run_id=args.source_run_id,
            private_root=Path(source['private_root']),
            settings_path=Path(installation['registration']['settings_path']),
        )
        return {
            **result,
            'authenticated_receipts': authenticated,
            'broker_process_exits': service_exits,
            'old_job_verdicts_preserved': True,
            'native_calls': 0,
        }
    finally:
        guard.release()


def close_readonly_candidate(args, *, rollback=False):
    """Explicit lead-only lifecycle entry for the original registry-pinned deployment.

    args supplies source_registry, source_run_id and request_id. The request identifies
    original credentials/context, never selects the history admitted for closing. This
    entry does not prepare a new candidate, settle jobs, promote trust or start a broker.
    rollback=True is a separate call after successful close, not an automatic fallback.
    """
    from incident_original import original_context

    from marvd_mcp.atomic import sha256_file
    from scripts.native_driver_installation import rollback_closed_readonly
    from scripts.native_driver_teardown import close_owned_readonly

    client, _, _, installation = original_context(args)
    registry = loads(Path(args.source_registry).read_bytes())
    source = registry["runs"][args.source_run_id]
    run_root = Path(source["run_root"]).resolve(strict=True)
    latest = latest_attempt(run_root, args.source_run_id, "install")
    if (
        latest.resolve() != (run_root / source["install_ref"]["path"]).resolve()
        or sha256_file(latest) != source["install_ref"]["sha256"]
        or loads(latest.read_bytes()) != installation
    ):
        raise ValueError("READONLY_ORIGINAL_INSTALL_LINEAGE_CHANGED")
    # Only paths are needed by the lifecycle observer. Constructing JobStore would
    # initialize/migrate a database; this entry must not do that during observation.
    ownership = SimpleNamespace(
        store=SimpleNamespace(
            root=Path(installation["authority_root"]),
            path=Path(installation["authority_root"]) / "jobs.sqlite3",
        )
    )
    shared = dict(
        run_root=run_root, run_id=args.source_run_id, dispatcher=client, ownership=ownership
    )
    if rollback:
        return rollback_closed_readonly(
            **shared,
            private_root=Path(source["private_root"]),
            settings_path=Path(installation["registration"]["settings_path"]),
        )
    return close_owned_readonly(**shared)


def retire_registered_candidate(args):
    """Retire an applied candidate registration whose run never reached the registry.

    The registration wrote its own rollback receipt beside the deployment, so the exact
    entry inverse is authenticated from the candidate's immutable install receipt rather
    than from a source-registry entry. Nothing else is changed: no job is settled, no
    trust is promoted and no broker is started. A live MD instance or this run's live
    broker refuses the retirement instead of racing it.
    """
    import psutil

    from marvd_mcp.artifacts.paths import checked_path
    from marvd_mcp.broker.service import read_descriptor
    from marvd_mcp.config import PUBLIC_PLUGIN_SETTINGS
    from marvd_mcp.qualification.host_runner import discover_host
    from scripts.native_driver_installation import rollback_registration

    run_root = Path(args.registered_run_root).resolve(strict=True)
    run_id = args.registered_run_id
    installation = loads(latest_attempt(run_root, run_id, 'install').read_bytes())
    if installation.get('run_id') != run_id or installation.get('status') != 'installed':
        raise ValueError('REGISTERED_CANDIDATE_INSTALL_SCOPE_MISMATCH')
    private_root = Path(args.registered_private_root).resolve(strict=True)
    deployment = checked_path(Path(installation['deployment_path']), (private_root,))
    record = loads(deployment.read_bytes())
    for key in ('bundle_id', 'wrapper_path', 'wrapper_sha256', 'sidecar_path'):
        if record[key] != installation[key]:
            raise ValueError('REGISTERED_CANDIDATE_DEPLOYMENT_MISMATCH')
    observation = discover_host()
    if observation['instances']:
        raise ValueError('UNOWNED_RUNNING_MD')
    descriptor = read_descriptor(Path(installation['authority_root']))
    if descriptor and psutil.pid_exists(descriptor['pid']):
        raise ValueError('REGISTERED_BROKER_STILL_RUNNING')
    settings_path = Path(getattr(args, 'settings_path', None) or PUBLIC_PLUGIN_SETTINGS)
    result = rollback_registration(
        installation, run_id=run_id, private_root=private_root, settings_path=settings_path
    )
    return {
        **result,
        'registered_run_id': run_id,
        'settings_path': str(settings_path),
        'native_calls': 0,
    }


def prepare_candidate(args, control):
    """Fresh exact run IDs; every stage uses the immutable wheel interpreter once built."""
    from marvd_mcp.atomic import sha256_file
    from marvd_mcp.config import PUBLIC_PLUGIN_SETTINGS
    from marvd_mcp.qualification.source_identity import (
        require_same_execution_inputs,
        source_manifest,
    )
    from marvd_mcp.shared.bootstrap import FINAL_CANDIDATE_PROFILE_TITLE
    from scripts.closeout_common import command, read
    from scripts.closeout_inventory import inventory
    from scripts.closeout_native_run import _seal_native
    from scripts.closeout_seal import seal
    from scripts.native_driver_installation import (
        validate_cached_registration,
        validate_candidate_preflight,
    )

    root = args.candidate_root.resolve()
    run_id = args.run_id or root.name
    run_root = root / 'native' / 'runs' / run_id
    if args.run_root.resolve() != run_root:
        raise ValueError('RUN_ROOT_MUST_MATCH_CANDIDATE_NATIVE_RUN_LAYOUT')
    # Never backfill historical preflight after any recorded launch attempt.
    if (
        (run_root / 'stages/launch').exists() or any((run_root / 'candidate').rglob('*.json'))
    ) and not (run_root / 'stages/preflight/latest.json').is_file():
        raise ValueError('ORIGINAL_PREFLIGHT_MISSING_NO_RETROACTIVE_OBSERVATION')
    root.mkdir(parents=True, exist_ok=True)
    build_path = root / 'CANDIDATE_BUILD.json'
    if not build_path.is_file():
        action = run_id + ':build'
        action = control.reserve(action, {'candidate_builds': 1}).get('action_id', action)
        try:
            inventory(args=SimpleNamespace(output_root=root))
            result = seal(
                SimpleNamespace(
                    output_root=root,
                    runtime_manifest=args.runtime_manifest,
                    environment_root=args.environment_root,
                )
            )
            if result != 0:
                raise RuntimeError('CANDIDATE_BUILD_FAILED')
            control.finish(action, 'completed')
        except BaseException:
            control.finish(action, 'failed')
            raise
    build = read(build_path)
    source = read(root / 'SOURCE_MANIFEST.json')
    # The build pins the product runtime; work-order tooling may move on while this
    # candidate is still the one being prepared, and the difference is recorded below.
    documentation_delta = require_same_execution_inputs(source, source_manifest(args.repo))
    shared = [
        '--repo',
        str(args.repo),
        '--output-root',
        str(root / 'native'),
        '--run-id',
        run_id,
        '--build-result',
        str(build_path),
        '--md-exe',
        str(args.md_exe),
    ]
    driver = args.repo / 'scripts' / 'run_native_host_cases.py'
    env = {k: v for k, v in os.environ.items() if k not in {'PYTHONPATH', 'PYTHONHOME'}}

    def validate_reuse(name, row):
        from marvd_mcp.atomic import sha256_file
        from marvd_mcp.shared.bootstrap import (
            bootstrap_probe,
            observe_process_identity,
            verify_bundle,
        )
        from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config

        if name == 'install':
            deployment = read(Path(row['deployment_path']))
            manifest = verify_bundle(Path(row['bundle_root']), row['bundle_id'])
            config = load_bridge_config(row['sidecar_path'])
            if (
                deployment['bundle_id'] != row['bundle_id']
                or deployment['config_sha256'] != compute_config_digest(config)
                or sha256_file(Path(row['wrapper_path'])) != row['wrapper_sha256']
                or manifest['server_bundle_sha256'] != row['server_bundle_sha256']
            ):
                raise ValueError('CURRENT_INSTALLATION_CHANGED')
            validate_cached_registration(row)
        elif name == 'preflight':
            validate_candidate_preflight(
                row,
                run_id=run_id,
                md_executable=args.md_exe,
                md_exe_sha256=sha256_file(Path(args.md_exe)),
                candidate_snapshot=build['snapshot'],
                deployment_destination=root / 'native/private' / run_id,
            )
        elif name == 'launch':
            actual = observe_process_identity(row['pid'])
            if (
                actual['process_created_at'] != row['creation_time']
                or actual['executable_identity'] != row['md_exe_sha256']
            ):
                raise ValueError('OWNED_PROCESS_CHANGED')
        elif name == 'bootstrap':
            installed = read(latest_attempt(run_root, run_id, 'install'))
            launched = read(latest_attempt(run_root, run_id, 'launch'))
            actual = bootstrap_probe(
                installed['sidecar_path'],
                pid=launched['pid'],
                wrapper_path=installed['wrapper_path'],
                bundle_id=installed['bundle_id'],
                expected_wrapper_sha256=installed['wrapper_sha256'],
                expected_instance=row['probe']['instance'],
            )
            if actual['instance']['process_created_at'] != launched['creation_time']:
                raise ValueError('OWNED_PROCESS_CHANGED')

    def stage(name, charges, extra=()):
        try:
            existing = latest_attempt(run_root, run_id, name)
        except FileNotFoundError:
            existing = None
        if existing is not None:
            row = read(existing)
            if (
                row.get('status')
                != {
                    'install': 'installed',
                    'preflight': 'clean',
                    'launch': 'owned',
                    'bootstrap': 'ready',
                }[name]
            ):
                raise ValueError('PRIOR_SETUP_FAILURE_REQUIRES_SETTLEMENT:' + name)
            validate_reuse(name, row)
            return row
        action = run_id + ':' + name
        action = control.reserve(action, charges).get('action_id', action)
        try:
            result = command(
                root,
                'setup-' + name,
                [build['python'], '-I', str(driver), name, *shared, *extra],
                cwd=args.repo,
                env=env,
                timeout=300,
            )
            if result['returncode'] != 0:
                raise RuntimeError('CANDIDATE_SETUP_FAILED:' + name)
            row = read(latest_attempt(run_root, run_id, name))
            if (
                row.get('status')
                != {
                    'install': 'installed',
                    'preflight': 'clean',
                    'launch': 'owned',
                    'bootstrap': 'ready',
                }[name]
            ):
                raise ValueError('SETUP_STAGE_STATUS_INVALID:' + name)
            validate_reuse(name, row)
            control.finish(action, 'completed')
            return row
        except BaseException:
            control.finish(action, 'uncertain')
            raise

    if not (run_root / 'stages/install/latest.json').exists():
        settings = Path(PUBLIC_PLUGIN_SETTINGS)
        entries = (
            loads(settings.read_text(encoding='utf-8-sig')).get('plugins', [])
            if settings.exists()
            else []
        )
        if any(e.get('m_PlugInTitle') == FINAL_CANDIDATE_PROFILE_TITLE for e in entries):
            action = run_id + ':retire-original'
            action = control.reserve(action, {'candidate_retirements': 1}).get('action_id', action)
            try:
                retirement = retire_original(args)
                write_attempt(run_root, run_id, 'retire-original', retirement)
                control.finish(action, 'completed')
            except BaseException:
                control.finish(action, 'failed')
                raise
    installation = stage(
        'install', {'candidate_activations': 1}, ['--runtime-manifest', str(args.runtime_manifest)]
    )
    seal_path = root / 'NATIVE_RUNTIME_MANIFEST.json'
    if not seal_path.exists():

        def invoke(label, argv):
            result = command(root, label, argv, cwd=args.repo, env=env, timeout=60)
            if result['returncode'] != 0:
                raise RuntimeError('INSTALLED_IDENTITY_OBSERVATION_FAILED')
            return result

        _seal_native(root, build, source, installation, invoke)
    preflight = stage('preflight', {'candidate_preflights': 1})
    prelaunch_path = run_root / 'stages/prelaunch/latest.json'
    if not prelaunch_path.exists():
        if (run_root / 'stages/launch').exists() or any((run_root / 'candidate').rglob('*.json')):
            raise ValueError('ORIGINAL_PRELAUNCH_BINDING_MISSING')
        write_attempt(
            run_root,
            run_id,
            'prelaunch',
            {
                'candidate_id': read(seal_path)['candidate_id'],
                'preflight_ref': read(run_root / 'stages/preflight/latest.json'),
                'install_ref': read(run_root / 'stages/install/latest.json'),
                'candidate_snapshot': build['snapshot'],
                'md_executable': str(Path(args.md_exe).resolve()),
                'md_exe_sha256': sha256_file(Path(args.md_exe)),
            },
        )
    binding = read(latest_attempt(run_root, run_id, 'prelaunch'))
    if (
        binding['candidate_id'] != read(seal_path)['candidate_id']
        or binding['preflight_ref'] != read(run_root / 'stages/preflight/latest.json')
        or binding['install_ref'] != read(run_root / 'stages/install/latest.json')
        or binding['md_exe_sha256'] != sha256_file(Path(args.md_exe))
    ):
        raise ValueError('PRELAUNCH_BINDING_CHANGED')
    launch = stage('launch', {'owned_md_launches': 1}, ['--sealed-runtime', str(seal_path)])
    validate_candidate_preflight(
        preflight,
        run_id=run_id,
        md_executable=args.md_exe,
        md_exe_sha256=binding['md_exe_sha256'],
        candidate_snapshot=build['snapshot'],
        deployment_destination=root / 'native/private' / run_id,
        launch=launch,
    )
    if launch['candidate_id'] != binding['candidate_id']:
        raise ValueError('PRELAUNCH_CANDIDATE_CHANGED')
    bootstrap = stage(
        'bootstrap', {'setup_native_requests': 1}, ['--sealed-runtime', str(seal_path)]
    )
    broker_code = (
        'import sys,json; from pathlib import Path; '
        'sys.path.insert(0,sys.argv[1]); '
        'from native_driver_broker import ServiceAcquisition; '
        'print(json.dumps(ServiceAcquisition(Path(sys.argv[2]),sys.argv[3]).ensure()))'
    )
    broker_result = command(
        root,
        'setup-broker-service',
        [
            build['python'],
            '-I',
            '-c',
            broker_code,
            str(args.repo / 'scripts'),
            str(run_root),
            run_id,
        ],
        cwd=args.repo,
        env=env,
        timeout=60,
    )
    if broker_result['returncode'] != 0:
        raise RuntimeError('CANDIDATE_BROKER_ACQUISITION_FAILED')
    service = json.loads((root / broker_result['stdout']['path']).read_text(encoding='utf-8'))
    registry = read(args.source_registry)
    install_ref = read(run_root / 'stages/install/latest.json')
    entry = {
        'run_root': str(run_root),
        'private_root': str(root / 'native/private' / run_id),
        'install_ref': {'path': install_ref['path'], 'sha256': install_ref['sha256']},
    }
    previous = registry['runs'].get(run_id)
    if previous is not None and previous != entry:
        raise ValueError('SOURCE_RUN_REGISTRY_IMMUTABLE_ENTRY')
    registry['runs'][run_id] = entry
    atomic_write_json(args.source_registry, registry)
    result = {
        'goal_status': 'ACTIVE',
        'product_ready': False,
        'run_id': run_id,
        'deployment': installation['deployment_path'],
        'sealed_runtime': str(seal_path),
        'launch': launch,
        'bootstrap': bootstrap,
        'broker_service': service,
        'documentation_delta': documentation_delta,
    }
    write_attempt(run_root, run_id, 'candidate-ready', result)
    return result
