"""Authenticate a completed fixture after driver timeout, without replay or state repair."""

import hashlib
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from marvd_mcp.broker.checkpoint_authority import (
    authenticated_history,
    checkpoint_row,
    pin,
    require,
)
from marvd_mcp.fabric_checkpoint import FabricCatalogCheckpoint, material_properties, returned
from marvd_mcp.shared.codec import digest, loads, sign, verify

try:
    from .native_driver_support import latest_attempt, sealed_runtime_identity, write_attempt
except ImportError:
    from native_driver_support import latest_attempt, sealed_runtime_identity, write_attempt


def file_ref(path):
    p = Path(path).resolve()
    raw = p.read_bytes()
    return {'path': str(p), 'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw)}


def read_ref(ref):
    p = Path(ref['path'])
    raw = p.read_bytes()
    require(
        not p.is_symlink()
        and len(raw) == ref['size']
        and hashlib.sha256(raw).hexdigest() == ref['sha256'],
        'LATE_FIXTURE_REFERENCE_CHANGED',
    )
    return loads(raw)


def _stage(root, run_id, name):
    ref = file_ref(latest_attempt(root, run_id, name))
    value = read_ref(ref)
    require(value['run_id'] == run_id and value['stage'] == name, 'LATE_FIXTURE_STAGE_SCOPE')
    return value, ref


def _original(root, run_id):
    original, ref = _stage(root, run_id, 'fixture')
    require(
        original['status'] == 'stopped'
        and original['reason_code'] == 'OWNED_FIXTURE_NOT_COMPLETED'
        and original['fixture'] == {}
        and original['settled']['state'] in {'queued', 'running'}
        and original['job']['job_id'] == original['settled']['job_id'],
        'LATE_FIXTURE_ORIGINAL_TIMEOUT_REQUIRED',
    )
    deps = {}
    for entry in original['dependencies']:
        p = (root / entry['path']).resolve()
        require(
            p.is_relative_to(root.resolve()) and entry['run_id'] == run_id,
            'LATE_FIXTURE_DEPENDENCY_SCOPE',
        )
        value = read_ref({**entry, 'path': str(p)})
        require(
            value['stage'] == entry['stage'] and value['run_id'] == run_id,
            'LATE_FIXTURE_DEPENDENCY_SCOPE',
        )
        deps[entry['stage']] = (value, file_ref(p))
    require({'install', 'launch', 'prepare'} <= deps.keys(), 'LATE_FIXTURE_DEPENDENCIES_REQUIRED')
    return original, ref, deps


def _terminal_history(client, session, job, policy_hash):
    history = authenticated_history(client)
    own = [r for r in history if r['receipt']['job_id'] == job['job_id']]
    require(own and history[-len(own) :] == own, 'LATE_FIXTURE_FOREIGN_OR_INTERLEAVED_HISTORY')
    for row in history:
        r = row['receipt']
        op = row['command']['operation']
        binding = session.bridge.bindings.get(op['capability_id'], {})
        require(
            r['config_sha256'] == session.bridge.config_sha256
            and r['contract_sha256'] == binding.get('contract_sha256')
            and all(op[k] == binding.get(k) for k in ('kind', 'module', 'function', 'workflow')),
            'LATE_FIXTURE_CONTRACT_CHANGED',
        )
        require(
            r['native_entry_state'] == 'returned'
            and r['return_kind'] == 'synchronous'
            and r['operation_result']['native_started'] is True
            and r['transport_state'] == 'responded'
            and r['api_outcome'] == 'success'
            and r['effect_state'] in {'none', 'applied'}
            and r['postcondition_state'] in {'passed', 'not_applicable'},
            'LATE_FIXTURE_NATIVE_NOT_SUCCESSFUL',
        )
        if row in own:
            require(row['policy_hash'] == policy_hash, 'LATE_FIXTURE_POLICY_MISMATCH')
        else:
            require(set(binding['effects']) == {'scene_read'}, 'LATE_FIXTURE_FOREIGN_MUTATION')
    return history, own


def _cached_runtime(session, rows, readback_row, expected_fingerprint):
    """Only authenticated observations from this same fixture job/session may seed its cache.

    Caller supplies rows from _terminal_history (production signed command/receipt parsers,
    installed binding/config verification). No unsigned session cache or expected JSON input.
    Runtime describes the process, so a legitimate document generation transition is allowed.
    """
    from marvd_mcp.contracts import runtime_fingerprint

    candidates = [
        r
        for r in rows[: rows.index(readback_row) + 1]
        if r['command']['operation']['capability_id'] == 'workflow.runtime_manifest'
    ]
    require(candidates, 'LATE_FIXTURE_AUTHENTICATED_RUNTIME_REQUIRED')
    for row in candidates:
        command = row['command']
        receipt = row['receipt']
        anchor = readback_row['receipt']
        require(
            command['instance'] == session.instance.to_dict()
            and command['session_id'] == readback_row['command']['session_id']
            and all(
                receipt[k] == anchor[k]
                for k in (
                    'job_id',
                    'physical_instance_key',
                    'plugin_nonce',
                    'config_sha256',
                    'broker_id',
                    'epoch',
                )
            ),
            'LATE_FIXTURE_RUNTIME_SCOPE_MISMATCH',
        )
        runtime = returned(receipt['operation_result'])
        require(
            runtime_fingerprint(runtime) == expected_fingerprint, 'LATE_FIXTURE_RUNTIME_MISMATCH'
        )
    return returned(candidates[-1]['receipt']['operation_result'])


def _fixture_evidence(session, fixture, rows, config):
    """Derive the output catalog/geometry from stored signed native bytes, not check booleans."""
    from marvd_mcp.adapters.md2026_geometry import parse_observed_geometry
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.geometry_probe import observed_pattern_unit
    from marvd_mcp.workflows.fixture import FixtureRunner
    from marvd_mcp.workflows.fixture_observation import dimensions_from_geometry

    by_id = {r['receipt']['request_id']: r for r in rows}

    def projection(value):
        row = by_id.get(value.get('request_id'))
        require(row is not None, 'LATE_FIXTURE_RESULT_REQUEST_MISMATCH')
        r = row['receipt']
        ref = value.get('receipt_ref') or {}
        require(
            ref.get('receipt_hash') == row['receipt_sha256']
            and ref.get('request_id') == r['request_id']
            and ref.get('stored') in {'db', 'file'},
            'LATE_FIXTURE_RESULT_REFERENCE_MISMATCH',
        )
        require(
            digest(returned(value)) == digest(returned(r['operation_result'])),
            'LATE_FIXTURE_RESULT_VALUE_MISMATCH',
        )
        return row

    def captured(catalog):
        FabricCatalogCheckpoint(session).validate(catalog)
        for e in catalog['entries']:
            info = projection(e['information_receipt'])
            export = projection(e['export_receipt'])
            previous = [
                r
                for r in rows[: rows.index(info)]
                if r['command']['operation']['capability_id'] == 'workflow.list_fabrics'
            ]
            require(
                previous
                and any(
                    f['index'] == e['index'] and f['name'] == e['name']
                    for f in returned(previous[-1]['receipt']['operation_result'])
                ),
                'LATE_FIXTURE_CATALOG_NAME_MISMATCH',
            )
            require(
                all(
                    info['receipt'][k] == export['receipt'][k]
                    for k in ('job_id', 'document_id', 'document_generation')
                ),
                'LATE_FIXTURE_CATALOG_SCOPE_MISMATCH',
            )
            require(
                info['command']['operation']['capability_id'] == 'api.fabric_api.GetFabricInfo'
                and info['command']['operation']['args'] == [e['index']]
                and returned(info['receipt']['operation_result']) == e['information']
                and material_properties(e['information']) == e['properties'],
                'LATE_FIXTURE_CATALOG_INFORMATION_MISMATCH',
            )
            require(
                export['command']['operation']['capability_id'] == 'api.fabric_api.ExportZFabW'
                and export['command']['operation']['args'] == [e['path'], e['index']]
                and any(
                    a['path'] == e['path'] and a.get('sha256') == e['sha256']
                    for a in export['receipt']['artifacts']
                ),
                'LATE_FIXTURE_CATALOG_SIGNED_HASH_REQUIRED',
            )
        return [
            file_ref(Path(catalog['directory']) / 'capture.json'),
            *[file_ref(e['path']) for e in catalog['entries']],
        ]

    refs = captured(fixture['fabric_checkpoint']) + captured(
        fixture['checkpoint']['fabric_catalog']
    )
    cp = fixture['checkpoint']
    _, path, sha = checkpoint_row(rows, cp['result']['request_id'])
    require(
        str(path) == str(Path(cp['path']).resolve()) and sha == cp['sha256'],
        'LATE_FIXTURE_CHECKPOINT_CHANGED',
    )
    refs.append(file_ref(path))
    artifact = fixture['artifact']
    ref = file_ref(artifact['path'])
    require(
        ref['sha256'] == artifact['sha256'] and ref['size'] == artifact['size'],
        'LATE_FIXTURE_ARTIFACT_CHANGED',
    )
    require(
        any(
            any(
                a['path'] == artifact['path'] and a.get('sha256') == artifact['sha256']
                for a in r['receipt']['artifacts']
            )
            for r in rows
        ),
        'LATE_FIXTURE_SIGNED_ARTIFACT_REQUIRED',
    )
    imports = [
        r
        for r in rows
        if r['command']['operation']['capability_id'] == 'api.import_api.ImportZprjW'
        and Path(r['command']['operation']['args'][0]).resolve() == Path(artifact['path']).resolve()
    ]
    require(len(imports) == 1, 'LATE_FIXTURE_REOPEN_REQUIRED')
    tail = rows[rows.index(imports[0]) + 1 :]

    def last(cap):
        matches = [r for r in tail if r['command']['operation']['capability_id'] == cap]
        require(matches, 'LATE_FIXTURE_READBACK_MISSING:' + cap)
        return matches[-1]

    rb = fixture['readback']
    pattern_row = last('workflow.list_patterns')
    fabric_row = last('workflow.list_fabrics')
    patterns = returned(pattern_row['receipt']['operation_result'])
    fabrics = returned(fabric_row['receipt']['operation_result'])
    require(
        rb['instance'] == session.instance.to_dict()
        and rb['document_id'] == pattern_row['receipt']['document_id']
        and rb['document_observation']['document_generation']
        == pattern_row['receipt']['document_generation'],
        'LATE_FIXTURE_READBACK_SCOPE',
    )
    runtime = _cached_runtime(session, rows, pattern_row, rb['runtime_fingerprint'])
    require(
        rb['runtime_fingerprint'] == runtime_fingerprint(runtime), 'LATE_FIXTURE_RUNTIME_MISMATCH'
    )
    require(
        [{k: p.get(k) for k in ('index', 'name', 'fabric_index', 'area')} for p in patterns]
        == [
            {k: p.get(k) for k in ('index', 'name', 'fabric_index', 'area')} for p in rb['patterns']
        ]
        and [{'index': f['index'], 'name': f['name']} for f in fabrics] == rb['fabrics'],
        'LATE_FIXTURE_READBACK_CHANGED',
    )
    for p in rb['patterns']:
        dims = p['dimensions']
        evidence = [projection(r) for r in dims['native_receipts']]
        require(
            len(evidence) == 3
            and [r['command']['operation']['function'] for r in evidence]
            == ['GetPatternInputInformation', 'GetPatternLineInfo', 'GetPatternInputInformation']
            and all(
                r in tail and r['command']['operation']['args'] == [p['index']] for r in evidence
            ),
            'LATE_FIXTURE_GEOMETRY_SCOPE',
        )
        values = [returned(r['receipt']['operation_result']) for r in evidence]
        require(digest(values[0]) == digest(values[2]), 'LATE_FIXTURE_GEOMETRY_CHANGED')
        unit = observed_pattern_unit(runtime, session.instance)
        geometry = parse_observed_geometry(
            values[0], values[1], pattern_index=p['index'], expected_name=p['name']
        )
        measured = dimensions_from_geometry(
            {'geometry': geometry, 'unit_binding': unit, 'native_receipts': dims['native_receipts']}
        )
        require(digest(measured) == digest(dims), 'LATE_FIXTURE_GEOMETRY_PROJECTION_CHANGED')
    assigned = sorted({p['fabric_index'] for p in patterns})
    require(
        rb['pattern_count'] == len(patterns)
        and rb['fabric_count'] == len(fabrics)
        and rb['assigned_fabric_indices'] == assigned
        and rb['unassigned_fabric_indices']
        == sorted(f['index'] for f in fabrics if f['index'] not in assigned),
        'LATE_FIXTURE_COUNTS_CHANGED',
    )
    runner = FixtureRunner(session, config)
    checks = runner._checks(fixture, expect=None)
    require(
        checks and all(v is True for v in checks.values()), 'LATE_FIXTURE_READBACK_CHECK_FAILED'
    )
    require(
        fixture['restored_reopen_observation'] == rb, 'LATE_FIXTURE_RESTORED_OBSERVATION_CHANGED'
    )
    refs.append(ref)
    refs.extend(file_ref(e['path']) for e in fixture['fabric_assets'])
    require(
        all(file_ref(e['path'])['sha256'] == e['sha256'] for e in fixture['fabric_assets']),
        'LATE_FIXTURE_SOURCE_ASSET_CHANGED',
    )
    return refs, checks


def reconcile_late_fixture(
    *, session, client, ownership, run_root, run_id, sealed_runtime, source_root
):
    """No SDK/job changes. Write only a NEW signed immutable continuation stage."""
    from marvd_mcp.broker.ownership import validate_policy_grant
    from marvd_mcp.broker.registered_recovery_evidence import (
        _creation_identities,
        read_registered_ref,
    )
    from marvd_mcp.broker.worker import JobWorker, verified_creation_evidence
    from marvd_mcp.policy.fixture_refs import manifest_digest
    from marvd_mcp.shared.bootstrap import verify_bundle
    from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config, read_secret
    from marvd_mcp.shared.fence import InstanceGuard
    from marvd_mcp.workorder.policy import load_fixture_manifest

    root = Path(run_root)
    original, original_ref, deps = _original(root, run_id)
    install = deps['install'][0]
    launch = deps['launch'][0]
    deps['prepare'][0]  # a prepare dependency record is required
    sealed = sealed_runtime_identity(
        Path(sealed_runtime), repo=Path(source_root), deployment=Path(install['deployment_path'])
    )
    require(
        launch['candidate_id'] == sealed['candidate_id']
        and launch['status'] == 'owned'
        and launch['pid'] == session.instance.pid
        and launch['creation_time'] == session.instance.process_created_at
        and launch['md_exe_sha256'] == session.instance.executable_identity,
        'LATE_FIXTURE_CANDIDATE_OR_INSTANCE_MISMATCH',
    )
    b = session.bridge
    require(
        client.paths.instance == session.instance
        and Path(client.authority_root).resolve()
        == ownership.store.root.resolve()
        == Path(install['authority_root']).resolve()
        and Path(b.database.path).resolve() == Path(client.execution.database.path).resolve()
        and b.root.resolve() == Path(install['state_root']).resolve()
        and b.bundle_root.resolve() == Path(install['bundle_root']).resolve(),
        'LATE_FIXTURE_AUTHORITY_MISMATCH',
    )
    cfg = load_bridge_config(install['sidecar_path'])
    require(
        read_secret(cfg) == client.secret == b.secret
        and compute_config_digest(cfg) == b.config_sha256,
        'LATE_FIXTURE_CONFIG_CHANGED',
    )
    verify_bundle(b.bundle_root, install['bundle_id'])
    require(
        loads((b.bundle_root / 'native_bindings.json').read_bytes()) == b.bindings,
        'LATE_FIXTURE_BINDINGS_CHANGED',
    )
    guard = InstanceGuard.for_instance(session.instance.to_dict(), timeout_ms=0)
    acquired = guard.acquire()
    require(acquired.acquired, 'LATE_FIXTURE_GUARD_BUSY')
    try:
        require(not acquired.abandoned, 'LATE_FIXTURE_ABANDONED_GUARD')
        job = ownership.store.status(original['job']['job_id'])
        require(
            job['state'] == 'completed'
            and job['kind'] == 'qualification.fixture'
            and job['request'] == original['request'],
            'LATE_FIXTURE_EXACT_COMPLETED_JOB_REQUIRED',
        )
        require(
            job['request']['deployment'] == install['deployment_path']
            and job['request']['pid'] == launch['pid'],
            'LATE_FIXTURE_REQUEST_SCOPE',
        )
        policy = JobWorker(ownership.store)._resolve_policy(
            job['job_id'], job['kind'], job['request']
        )
        if isinstance(policy, Exception):
            raise policy
        policy = policy.as_dict()
        _creation_identities(job['request'], policy)
        history, rows = _terminal_history(
            client, session, job, validate_policy_grant(policy, mutation=True)
        )
        with ownership.store.connect() as db:
            require(
                db.execute(
                    "SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')"
                ).fetchone()[0]
                == 0,
                'LATE_FIXTURE_JOB_INFLIGHT',
            )
        require(
            ownership.state(session.instance.key)['native_state'] == 'idle',
            'LATE_FIXTURE_NATIVE_NOT_IDLE',
        )
        with b.database.connection() as db:
            require(
                db.execute('SELECT COUNT(*) FROM writers').fetchone()[0] == 0,
                'LATE_FIXTURE_WRITER_PRESENT',
            )
        result = job['result']
        fixture = result['fixture']
        require(
            result['status'] == 'ok'
            and result['failed_checks'] == []
            and result['postcondition_state'] == 'passed'
            and fixture['fixture_ref'] == job['request']['payload']['fixture_ref'],
            'LATE_FIXTURE_RESULT_NOT_SUCCESSFUL',
        )
        registration = read_registered_ref(
            fixture['checkpoint_registration'],
            client.secret,
            ownership.store.root / 'fixture-checkpoints',
            'fixture_checkpoint_registered_before_mutation',
        )['value']
        require(
            registration['checkpoint'] == fixture['checkpoint']
            and registration['job_context']['job_id'] == job['job_id']
            and registration['job_context']['policy_grant'] == policy
            and registration['config_sha256'] == b.config_sha256
            and registration['instance'] == session.instance.to_dict()
            and registration['original_receipts']
            == [pin(r) for r in history[: len(registration['original_receipts'])]],
            'LATE_FIXTURE_CHECKPOINT_REGISTRATION_CHANGED',
        )
        config = loads((b.bundle_root / 'domain_profiles.json').read_bytes())['qualification'][
            job['request']['profile_id']
        ]
        refs, checks = _fixture_evidence(session, fixture, rows, config)
        require(
            fixture['readback']['document_id'] == session.document_id
            and fixture['readback']['document_observation']['document_generation']
            == session.document_generation,
            'LATE_FIXTURE_CURRENT_DOCUMENT_CHANGED',
        )
        require(
            all(
                r['receipt']['broker_id'] == registration['job_context']['broker_instance_id']
                and r['receipt']['epoch'] == registration['job_context']['broker_epoch']
                for r in rows
            ),
            'LATE_FIXTURE_PUBLISHER_CHANGED',
        )
        creation = verified_creation_evidence(fixture=fixture, policy=policy)
        manifest = load_fixture_manifest(ownership.store.root, fixture['fixture_ref'])
        require(
            creation['verified'] is True
            and manifest
            and manifest['native']['created_by_job'] == job['job_id']
            and manifest['sha256'] == fixture['artifact']['sha256']
            and manifest_digest(manifest) == result['fixture_registration']['manifest_sha256'],
            'LATE_FIXTURE_OWNED_MANIFEST_CHANGED',
        )
        refs += [
            original_ref,
            *[v[1] for v in deps.values()],
            fixture['checkpoint_registration'],
            file_ref(sealed_runtime),
        ]
        value = {
            'kind': 'late_fixture_continuation',
            'run_id': run_id,
            'candidate_id': sealed['candidate_id'],
            'source_commit': sealed['source_commit'],
            'source_root': str(Path(source_root).resolve()),
            'sealed_runtime': str(Path(sealed_runtime).resolve()),
            'execution_inputs_sha256': sealed['execution_inputs_sha256'],
            'source_content_manifest_sha256': sealed['source_content_manifest_sha256'],
            'original_timeout_ref': original_ref,
            'original_stage_status': original['status'],
            'original_stage_passed': False,
            'job_id': job['job_id'],
            'request': job['request'],
            'result': result,
            'result_sha256': digest(result),
            'instance': session.instance.to_dict(),
            'authority_root': str(ownership.store.root),
            'state_database': str(b.database.path),
            'accepted_versions': list(client.accepted_versions),
            'queue_root': str(b.root / 'queue'),
            'native_receipts': [pin(r) for r in history],
            'validated_refs': refs,
            'checks_recomputed': checks,
            'sdk_calls': 0,
            'jobs_submitted': 0,
        }
        value['signature'] = sign(value, client.secret)
        receipt = write_attempt(
            root,
            run_id,
            'fixture-continuation',
            {
                'status': 'late_completed_authenticated',
                'original_stage_passed': False,
                'context_envelope': value,
            },
        )
        return {
            'status': 'late_completed_authenticated',
            'continuation_ref': file_ref(receipt),
            'original_timeout_ref': original_ref,
        }
    finally:
        guard.release()


def load_fixture_continuation(*, path, run_root, run_id, installation, host_control_refs=()):
    """Explicit downstream input; authenticate stored bytes again, never replace fixture stage."""
    from marvd_mcp.ipc_v4 import CommandPaths
    from marvd_mcp.shared.config_codec import load_bridge_config, read_secret
    from marvd_mcp.shared.protocol import InstanceIdentity

    root = Path(run_root).resolve()
    path = Path(path).resolve()
    require(
        path.is_relative_to(root / 'stages' / 'fixture-continuation'),
        'LATE_FIXTURE_CONTINUATION_ROOT',
    )
    record = loads(path.read_bytes())
    value = record['context_envelope']
    secret = read_secret(load_bridge_config(installation['sidecar_path']))
    require(
        verify(value, secret)
        and value['kind'] == 'late_fixture_continuation'
        and value['run_id'] == run_id
        and record['stage'] == 'fixture-continuation'
        and record['run_id'] == run_id,
        'LATE_FIXTURE_CONTINUATION_SIGNATURE',
    )
    original, ref, deps = _original(root, run_id)
    sealed = sealed_runtime_identity(
        Path(value['sealed_runtime']),
        repo=Path(value['source_root']),
        deployment=Path(installation['deployment_path']),
    )
    require(
        sealed['candidate_id'] == value['candidate_id']
        and sealed['source_commit'] == value['source_commit']
        and sealed['execution_inputs_sha256'] == value['execution_inputs_sha256'],
        'LATE_FIXTURE_SEALED_SCOPE_CHANGED',
    )
    require(
        value['original_timeout_ref'] == ref
        and value['job_id'] == original['job']['job_id']
        and value['request'] == original['request']
        and deps['install'][0] == installation
        and deps['launch'][0]['candidate_id'] == value['candidate_id'],
        'LATE_FIXTURE_CONTINUATION_SCOPE',
    )
    for ref in value['validated_refs']:
        # Some refs are binary assets, so verify bytes without JSON decoding.
        require(
            file_ref(ref['path']) == {k: ref[k] for k in ('path', 'sha256', 'size')},
            'LATE_FIXTURE_REFERENCE_CHANGED',
        )
    with sqlite3.connect(
        Path(value['authority_root'], 'jobs.sqlite3').resolve().as_uri() + '?mode=ro', uri=True
    ) as db:
        row = db.execute(
            'SELECT state,request_json,result_json FROM jobs WHERE id=?', (value['job_id'],)
        ).fetchone()
        require(
            row
            and row[0] == 'completed'
            and loads(row[1]) == value['request']
            and digest(loads(row[2])) == value['result_sha256'],
            'LATE_FIXTURE_COMPLETED_JOB_CHANGED',
        )
    client = SimpleNamespace(
        paths=CommandPaths(Path(value['queue_root']), InstanceIdentity(**value['instance'])),
        execution=SimpleNamespace(database=SimpleNamespace(path=Path(value['state_database']))),
        secret=secret,
        authority_root=value['authority_root'],
        accepted_versions=tuple(value['accepted_versions']),
    )
    try:
        from .native_driver_continuation_history import classify_continuation_history
    except ImportError:
        from native_driver_continuation_history import classify_continuation_history
    history = classify_continuation_history(
        client=client,
        baseline=value,
        installation=installation,
        host_control_refs=host_control_refs,
    )
    return {
        'fixture': value['result']['fixture'],
        'registration': value['result']['fixture_registration'],
        'continuation_ref': file_ref(path),
        'original_timeout_ref': value['original_timeout_ref'],
        'original_stage_passed': False,
        'history_classification': {
            'commands': list(history.commands),
            'producer_receipts': list(history.producer_receipts),
            'native_suffix': list(history.native_suffix),
            'host_controls': list(history.host_controls),
            'next_native_admission_required': history.next_native_admission_required,
        },
    }
