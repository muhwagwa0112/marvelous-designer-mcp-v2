"""F09 serial native orchestration. Called only after the caller freezes source.

No entrypoint runs this module on import. All process outcomes use closeout_common
command receipts. Native gates remain judgments of their existing producers/verifiers.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from scripts.closeout_common import REPO, SPEC, command, read, write
from scripts.native_driver_support import latest_attempt


class NativeStop(RuntimeError):
    def __init__(self, requirement, code=2):
        super().__init__(requirement)
        self.code = code


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _stage(run_root, run_id, name):
    path = latest_attempt(run_root, run_id, name)
    payload = read(path)
    if payload.get('run_id') != run_id:
        raise NativeStop('STAGE_RUN_MISMATCH:' + name)
    return path, payload


def _validated_packet(packet_path, export_root, installation, runtime):
    from marvd_mcp.qualification.native_evidence import NativeValidationContext, validate_native_run
    from marvd_mcp.shared.codec import verify
    from marvd_mcp.shared.protocol import InstanceIdentity

    payload = read(packet_path)
    ref = payload.get('validation_context_ref')
    if not isinstance(ref, dict):
        raise NativeStop('SIGNED_VALIDATION_CONTEXT_MISSING')
    relative = Path(ref['path'])
    context_path = Path(export_root) / relative
    if relative.is_absolute() or not context_path.resolve().is_relative_to(
        Path(export_root).resolve()
    ):
        raise NativeStop('CONTEXT_PATH_ESCAPE', 1)
    raw = context_path.read_bytes()
    if len(raw) != ref['size'] or hashlib.sha256(raw).hexdigest() != ref['sha256']:
        raise NativeStop('CONTEXT_HASH_MISMATCH', 1)
    envelope = read(context_path)['context_envelope']
    secret = Path(installation['secret_path']).read_bytes()
    if envelope.get('kind') != 'native_admission_context' or not verify(envelope, secret):
        raise NativeStop('ORIGINAL_HOST_CONTEXT_SIGNATURE_INVALID', 1)
    fields = dict(envelope['context'])
    if (
        fields.get('candidate_id') != runtime['candidate_id']
        or fields.get('run_id') != Path(export_root).name
    ):
        raise NativeStop('PACKET_CANDIDATE_RUN_MISMATCH', 1)
    fields['instance'] = InstanceIdentity.from_mapping(fields['instance'])
    fields['secret'] = secret
    validate_native_run(payload, export_root=export_root, context=NativeValidationContext(**fields))
    return payload, context_path


def _seal_native(root, build, sealed_source, installation, invoke):
    from marvd_mcp.qualification.source_identity import runtime_manifest
    from marvd_mcp.shared.bootstrap import FINAL_CANDIDATE_PROFILE_TITLE, verify_bundle

    if installation.get('plugin_title') != FINAL_CANDIDATE_PROFILE_TITLE:
        raise NativeStop('FINAL_CANDIDATE_TITLE_REQUIRED', 1)
    bundle = Path(installation['bundle_root'])
    verify_bundle(bundle, installation['bundle_id'])
    probe = invoke(
        'native-import-observation',
        [
            build['python'],
            '-I',
            '-c',
            'import json,sys,pathlib,marvd_mcp; p=pathlib.Path(marvd_mcp.__file__).resolve(); '
            'e=pathlib.Path(sys.prefix).resolve(); '
            'print(json.dumps(dict(module_path=str(p),environment=str(e),'
            'installed=p.is_relative_to(e))))',
        ],
    )
    observed = json.loads((root / probe['stdout']['path']).read_text(encoding='utf-8').strip())
    wheel = root / 'install' / Path(build['wheel']).name
    wheel.parent.mkdir(parents=True, exist_ok=True)
    if wheel.exists():
        if _hash(wheel) != build['wheel_sha256']:
            raise NativeStop('SEALED_WHEEL_COPY_CHANGED', 1)
    else:
        with wheel.open('xb') as output:
            output.write(Path(build['wheel']).read_bytes())
    if _hash(wheel) != build['wheel_sha256']:
        raise NativeStop('BUILD_WHEEL_CHANGED', 1)
    runtime = runtime_manifest(
        source=sealed_source,
        inputs=read(root / 'EXECUTION_INPUT_MANIFEST.json'),
        wheel=wheel,
        bundle=bundle / 'manifest.json',
        deployment=Path(installation['deployment_path']),
        runtime_fingerprint=installation['bindings_fingerprint'],
        import_observation=observed,
        root=root,
    )
    write(root / 'NATIVE_RUNTIME_MANIFEST.json', runtime)
    return runtime


def run_native_qualification(root, build_result, sealed_source):
    """Return 0 complete selected execution, 1 failure, 2 unqualified/residual.

    Writes NATIVE_RECORD_LOCATIONS.json once, even after failure. Caller supplies
    root/CANDIDATE_BUILD.json and frozen SOURCE/EXECUTION_INPUT manifests. This
    function does not rebuild policy, run offline suites, or authorize old CDWO use.
    """
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    if (root / 'NATIVE_RECORD_LOCATIONS.json').exists():
        raise FileExistsError('NATIVE_RUN_ALREADY_RECORDED')
    build = read(build_result) if isinstance(build_result, (str, Path)) else dict(build_result)
    run_id = root.name
    export_root = root / 'native' / 'runs' / run_id
    outcomes = []
    packets = []
    missing = []
    cleanup = []
    runtime = None
    installation = None
    surface_report = None
    exit_code = 0
    uncertain = False
    completed = []
    shared = [
        '--repo',
        str(REPO),
        '--output-root',
        str(root / 'native'),
        '--run-id',
        run_id,
        '--build-result',
        str(root / 'CANDIDATE_BUILD.json'),
    ]
    driver = REPO / 'scripts/run_native_host_cases.py'
    env = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'PYTHONHOME')}

    def invoke(label, argv, *, cleanup_call=False):
        result = command(root, label, [str(x) for x in argv], cwd=REPO, env=env, timeout=900)
        outcomes.append(dict(stage=label, **result))
        if result.get('returncode') != 0 and not cleanup_call:
            raise NativeStop(
                'COMMAND_NOT_SUCCESSFUL:' + label,
                1 if result.get('returncode') not in (None, 2) else 2,
            )
        return result

    def stage(name, *, extra=(), receipt_name=None, label=None, cleanup_call=False):
        args = [build['python'], '-I', str(driver), name, *shared, *extra]
        if runtime is not None:
            args += ['--sealed-runtime', str(root / 'NATIVE_RUNTIME_MANIFEST.json')]
        result = invoke(label or name, args, cleanup_call=cleanup_call)
        try:
            path, payload = _stage(export_root, run_id, receipt_name or name)
        except (ValueError, KeyError, OSError) as error:
            if cleanup_call:
                return dict(
                    stage=name,
                    returncode=result.get('returncode'),
                    status='residual',
                    reason=str(error),
                )
            raise NativeStop('MISSING_STAGE_RECEIPT:' + name) from error
        fact = dict(
            stage=name,
            path=str(path),
            sha256=_hash(path),
            returncode=result.get('returncode'),
            status=payload.get('status'),
        )
        outcomes.append(fact)
        if cleanup_call:
            fact['receipt'] = payload
            return fact
        status = payload.get('status')
        if status not in {
            'clean',
            'current',
            'ready',
            'prepared',
            'completed',
            'installed',
            'owned',
            'built',
            'reused',
            'recorded',
            'observed_unknown',
            'available',
        }:
            raise NativeStop(
                'STAGE_NOT_QUALIFIED:' + name + ':' + str(status),
                1 if status in {'failed', 'stopped'} else 2,
            )
        completed.append(label or name)
        return payload

    def record(label, required, mutation_kind=None):
        stage('record', label=label)
        path, _ = _stage(export_root, run_id, 'record')
        payload, context_path = _validated_packet(path, export_root, installation, runtime)
        rows = {r['case_id']: r for r in payload['cases']}
        absent = sorted(set(required) - set(rows))
        packets.append(
            dict(
                phase=label,
                packet_path=str(path),
                packet_sha256=_hash(path),
                validation_context_path=str(context_path),
                validation_context_sha256=_hash(context_path),
                deployment=installation['deployment_path'],
                run_id=run_id,
                export_root=str(export_root),
                candidate_id=runtime['candidate_id'],
                case_ids=sorted(rows),
            )
        )
        if absent:
            raise NativeStop('REQUIRED_RECORD_CASES_MISSING:' + ','.join(absent))
        if any(rows[c]['passed'] is not True for c in required):
            raise NativeStop('RECORDED_CASE_FAILURE:' + label, 1)
        if mutation_kind and rows['RW-052']['actual'].get('mutation_kind') != mutation_kind:
            raise NativeStop('FAULT_RECORD_VARIANT_MISMATCH:' + label, 1)

    try:
        if read(root / 'CANDIDATE_BUILD.json') != build:
            raise NativeStop('BUILD_RESULT_ARGUMENT_MISMATCH', 1)
        if read(root / 'SOURCE_MANIFEST.json') != sealed_source:
            raise NativeStop('SEALED_SOURCE_ARGUMENT_MISMATCH', 1)
        for name in ('preflight', 'build'):
            stage(name)
        installation = stage(
            'install', extra=['--runtime-manifest', str(root / 'execution-inputs/runtime.json')]
        )
        runtime = _seal_native(root, build, sealed_source, installation, invoke)
        for name in (
            'launch',
            'bootstrap',
            'read',
            'prepare',
            'fixture',
            'edit',
            'readback',
            'disconnect',
        ):
            receipt = {
                'edit': 'rw-049-journey',
                'readback': 'rw-049-readback',
                'disconnect': 'rw-051-disconnect',
            }.get(name, name)
            stage(name, receipt_name=receipt)
        record('record-before-fault', ('RW-044', 'RW-049', 'RW-050', 'RW-051'))
        _, fixture = _stage(export_root, run_id, 'fixture')
        source = fixture['fixture']['artifact']['path']

        def reset(label):
            stage(
                'readback',
                extra=['--reopen-path', source, '--reopen-expect', 'fixture'],
                receipt_name='reopen-fixture',
                label=label,
            )

        reset('reset-before-surface')
        from scripts.run_native_surface_cases import inputs_from_native_run

        inputs = inputs_from_native_run(
            REPO, root, export_root, root / 'NATIVE_RUNTIME_MANIFEST.json'
        )
        surface_root = root / 'native-surface'
        surface_report = surface_root / run_id / 'case-results.json'
        surface_outcome = invoke(
            'native-surface',
            [
                build['python'],
                '-I',
                str(REPO / 'scripts/run_native_surface_cases.py'),
                '--repo',
                str(REPO),
                '--scope-lock',
                str(REPO / 'docs/final_closeout_20260926/inherited-scope-lock.json'),
                '--surface-scope',
                str(SPEC / 'SURFACE_SCOPE.json'),
                '--output-root',
                str(surface_root),
                '--run-id',
                run_id,
                '--inputs',
                inputs['report_paths']['inputs'],
                '--execute',
            ],
            cleanup_call=True,
        )
        surface_report = surface_root / run_id / 'case-results.json'
        if surface_outcome['returncode'] not in (0, 2):
            raise NativeStop('COMMAND_NOT_SUCCESSFUL:native-surface', 1)
        if not surface_report.is_file():
            raise NativeStop('SURFACE_REPORT_MISSING')
        if surface_outcome['returncode'] != 0:
            scenarios = read(surface_root / run_id / 'native-domain-scenarios.json')['scenarios']
            if any(row.get('status') == 'FAILED' for row in scenarios):
                raise NativeStop('SURFACE_NATIVE_FAILURE_REQUIRES_RECONCILIATION', 1)
            missing.append('SURFACE_REQUIREMENTS_UNQUALIFIED')
            exit_code = 2
        for kind in ('rename', 'save'):
            reset('reset-before-' + kind)
            stage(
                'late',
                extra=['--fault-capability', kind, '--fault-phase', 'receipt'],
                receipt_name='rw-052-late-receipt',
                label='late-' + kind,
            )
            record('record-' + kind, ('RW-052',), kind)
        reset('reset-before-no-receipt')
        uncertain = True
        stage(
            'late',
            extra=['--fault-capability', 'rename', '--fault-phase', 'no-receipt'],
            receipt_name='fc-043-unknown-without-receipt',
            label='late-no-receipt',
        )
    except NativeStop as error:
        missing.append(str(error))
        exit_code = error.code
        uncertain = True
    except (OSError, ValueError, KeyError, TypeError) as error:
        missing.append(type(error).__name__ + ':' + str(error))
        exit_code = 1
        uncertain = True
    finally:
        for name in ('teardown', 'rollback-installation'):
            try:
                extra = ['--close-md'] if name == 'teardown' and not uncertain else []
                result = stage(name, extra=extra, cleanup_call=True)
                cleanup.append(result)
                if result.get('returncode') != 0 or result.get('status') not in {
                    'torn_down',
                    'rolled_back',
                    'restored',
                }:
                    missing.append('CLEANUP_RESIDUE:' + name)
                    exit_code = exit_code or 2
            except Exception as error:
                cleanup.append(dict(stage=name, status='residual', reason=str(error)))
                missing.append('CLEANUP_NOT_CONFIRMED:' + name)
                exit_code = exit_code or 2
        required_labels = [
            'preflight',
            'build',
            'install',
            'launch',
            'bootstrap',
            'read',
            'prepare',
            'fixture',
            'edit',
            'readback',
            'disconnect',
            'record-before-fault',
            'reset-before-surface',
            'reset-before-rename',
            'late-rename',
            'record-rename',
            'reset-before-save',
            'late-save',
            'record-save',
            'reset-before-no-receipt',
            'late-no-receipt',
        ]
        missing.extend('STAGE_NOT_COMPLETED:' + s for s in required_labels if s not in completed)
        if len(packets) != 3:
            missing.append('THREE_VALIDATED_CASE_PACKETS_REQUIRED')
        if surface_report is None or not surface_report.is_file():
            missing.append('SURFACE_REPORT_REQUIRED')
            surface_report = None
        if missing and exit_code == 0:
            exit_code = 2
        write(
            root / 'NATIVE_RECORD_LOCATIONS.json',
            dict(
                run_id=run_id,
                exit_code=exit_code,
                records=packets,
                surface_report=str(surface_report) if surface_report else None,
                outcomes=outcomes,
                cleanup=cleanup,
                missing_requirements=missing,
                completed_stages=completed,
                native_runtime_manifest=str(root / 'NATIVE_RUNTIME_MANIFEST.json')
                if runtime
                else None,
                interpretation=(
                    'Pointers and native producer outcomes only; no independent pass assertion'
                ),
                uncertain_native_state=uncertain,
            ),
        )
    return exit_code
