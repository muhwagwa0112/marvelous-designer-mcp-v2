"""One-shot full registered-checkpoint recovery, never the legacy raw fallback.

Preserves failed job/receipts/document trust. Uses original NativeSession.restore with
its complete authenticated catalog. A new result describes observed restoration only.
"""

import hashlib
import json
import time
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from ..fabric_checkpoint import FabricCatalogCheckpoint, material_properties, operation, returned
from ..scene.restoration import compare_restored_snapshot
from ..shared.codec import digest
from ..shared.fence import InstanceGuard
from .checkpoint_authority import authenticated_history, persist_envelope, pin, require
from .registered_recovery_evidence import (
    authenticate_registered_checkpoint,
    native_snapshot,
    read_registered_ref,
    scene_equal,
)


def prepare_registered_fixture_recovery(*, session, client, ownership, registration_ref):
    """Read-only preparation; execution repeats authentication under the actual OS guard."""
    return authenticate_registered_checkpoint(
        session=session, client=client, ownership=ownership, registration_ref=registration_ref
    )


def _check_current_scope(session, proof, current, info):
    cp = proof['checkpoint']
    require(
        current['document_id'] == cp['document_id']
        and current['instance'] == cp['instance']
        and session.document_generation == proof['generation'],
        'REGISTERED_CURRENT_DOCUMENT_CHANGED',
    )
    require(
        len(current['fabrics']) == len(cp['fabric_catalog']['entries']),
        'REGISTERED_CURRENT_CATALOG_SIZE_CHANGED',
    )
    require(
        digest([{'index': r['index'], 'name': r['name']} for r in current['fabrics']])
        == proof['stop_after_catalog_sha256'],
        'REGISTERED_CURRENT_CATALOG_CHANGED',
    )
    require(
        digest(material_properties(returned(info))) == digest(proof['stop_after_properties']),
        'REGISTERED_CURRENT_MATERIAL_CHANGED',
    )
    expected = deepcopy(proof['current_expected_snapshot'])
    # Only ReplaceFabric's exact target catalog/properties can differ; those were
    # checked against the original signed postcondition above. Patterns remain exact.
    expected['fabrics'] = deepcopy(current['fabrics'])
    mapping = {r['index']: r['index'] for r in current['fabrics']}
    require(
        compare_restored_snapshot(native_snapshot(expected), native_snapshot(current), mapping)[
            'matches'
        ],
        'REGISTERED_CURRENT_PATTERNS_CHANGED',
    )


def _verify_restore_receipts(
    session, client, proof, recovery_job_id, restored, after, scene, history
):
    original = proof['original_receipts']
    require(
        [pin(r) for r in history[: len(original)]] == original,
        'REGISTERED_ORIGINAL_RECEIPTS_CHANGED',
    )
    rows = history[len(original) :]
    require(
        rows and all(r['receipt']['job_id'] == recovery_job_id for r in rows),
        'REGISTERED_RECOVERY_FOREIGN_HISTORY',
    )
    imports = [
        r
        for r in rows
        if r['command']['operation']['capability_id'] == 'api.import_api.ImportZprjW'
    ]
    require(len(imports) == 1, 'REGISTERED_SINGLE_IMPORT_REQUIRED')
    imported = imports[0]
    pos = rows.index(imported)
    cp = proof['checkpoint']
    from ..adapters.project import compile_open_project

    op = deepcopy(imported['command']['operation'])
    op['kwargs'].pop('__marvd_guard_v3', None)
    require(op == compile_open_project(cp['path']), 'REGISTERED_IMPORT_OUTSIDE_CHECKPOINT')
    require(
        imported['receipt']['request_id'] == restored['result']['request_id'],
        'REGISTERED_RESTORE_RESULT_UNBOUND',
    )
    catalogs = [
        r
        for r in rows[pos + 1 :]
        if r['command']['operation']['capability_id'] == 'workflow.list_fabrics'
    ]
    raw_scenes = [
        r
        for r in rows[pos + 1 :]
        if r['command']['operation']['capability_id'] == 'workflow.scene_info'
    ]
    require(catalogs and raw_scenes, 'REGISTERED_RAW_REOPEN_OBSERVATION_MISSING')
    raw_catalog = returned(catalogs[0]['receipt']['operation_result'])
    allowed_reads = {
        'workflow.runtime_manifest',
        'workflow.scene_info',
        'workflow.list_patterns',
        'workflow.list_fabrics',
        'api.fabric_api.GetFabricInfo',
    }
    added_indices = {}
    raw_names = {r['name'] for r in raw_catalog}
    require(
        raw_names <= {e['name'] for e in cp['fabric_catalog']['entries']},
        'REGISTERED_RAW_CATALOG_UNEXPECTED',
    )
    for row in rows:
        r = row['receipt']
        operation_ = row['command']['operation']
        cap = operation_['capability_id']
        binding = session.bridge.bindings.get(cap, {})
        require(
            r['config_sha256'] == session.bridge.config_sha256
            and r['contract_sha256'] == binding.get('contract_sha256')
            and all(
                operation_[k] == binding.get(k) for k in ('kind', 'module', 'function', 'workflow')
            ),
            'REGISTERED_RECOVERY_CONTRACT_CHANGED',
        )
        require(
            r['native_entry_state'] == 'returned'
            and r['return_kind'] == 'synchronous'
            and r['transport_state'] == 'responded'
            and r['api_outcome'] == 'success'
            and r['effect_state'] in {'none', 'applied'}
            and r['postcondition_state'] in {'passed', 'not_applicable'}
            and r['operation_result']['native_started'] is True
            and r['document_id'] == cp['document_id']
            and r['document_generation'] in {proof['generation'], proof['generation'] + 1},
            'REGISTERED_RECOVERY_RECEIPT_UNSETTLED',
        )
        if cap in allowed_reads:
            require(
                binding['effects'] == ['scene_read'] and r['effect_state'] == 'none',
                'REGISTERED_RECOVERY_READ_MUTATION',
            )
        elif row is imported:
            require(r['postcondition_state'] == 'passed', 'REGISTERED_IMPORT_UNVERIFIED')
        elif cap == 'api.fabric_api.AddFabric':
            matches = [
                e
                for e in cp['fabric_catalog']['entries']
                if operation_['args'] == [e['path']] and e['name'] not in raw_names
            ]
            added = returned(r['operation_result'])
            require(
                rows.index(row) > rows.index(catalogs[0])
                and len(matches) == 1
                and type(added) is int
                and added >= 0
                and added not in added_indices
                and added not in {r['index'] for r in raw_catalog}
                and matches[0]['name'] not in {e['name'] for e in added_indices.values()}
                and r['effect_state'] == 'applied'
                and r['postcondition_state'] == 'passed',
                'REGISTERED_SUPPLEMENT_SOURCE_OUTSIDE_CHECKPOINT',
            )
            added_indices[added] = matches[0]
        elif cap == 'api.fabric_api.SetFabricNameW':
            require(
                len(operation_['args']) == 2
                and operation_['args'][0] in added_indices
                and operation_['args'][1] == added_indices[operation_['args'][0]]['name']
                and r['effect_state'] == 'applied'
                and r['postcondition_state'] == 'passed',
                'REGISTERED_SUPPLEMENT_NAME_OUTSIDE_CHECKPOINT',
            )
        else:
            raise ValueError('REGISTERED_RECOVERY_UNEXPECTED_MUTATION')
    require(
        restored.get('valid') is True
        and restored.get('fabric_catalog', {}).get('status') == 'completed',
        'REGISTERED_FULL_CATALOG_RESTORE_REQUIRED',
    )
    mapping = {int(k): v for k, v in restored['fabric_catalog']['index_map'].items()}
    require(
        after['document_id'] == cp['document_id']
        and after['instance'] == cp['instance']
        and session.document_generation == proof['generation'] + 1,
        'REGISTERED_RESTORED_DOCUMENT_CHANGED',
    )
    from .registered_recovery_evidence import observation_from_history

    signed_after, _ = observation_from_history(history, session.instance, cp['document_id'])
    require(
        compare_restored_snapshot(
            native_snapshot(after), signed_after, {r['index']: r['index'] for r in after['fabrics']}
        )['matches'],
        'REGISTERED_HOST_SNAPSHOT_NOT_NATIVE_READBACK',
    )
    comparison = compare_restored_snapshot(
        native_snapshot(cp['snapshot']), native_snapshot(after), mapping
    )
    require(comparison['matches'], 'REGISTERED_RESTORED_SNAPSHOT_MISMATCH')
    require(scene_equal(proof['saved_alias_scene'], scene), 'REGISTERED_RESTORED_SCENE_MISMATCH')
    require(
        scene_equal(returned(raw_scenes[-1]['receipt']['operation_result']), scene),
        'REGISTERED_HOST_SCENE_NOT_NATIVE_READBACK',
    )
    # Require the actual signed property getters for every restored mapped entry.
    for entry in cp['fabric_catalog']['entries']:
        reads = [
            r
            for r in rows[pos + 1 :]
            if r['command']['operation']['capability_id'] == 'api.fabric_api.GetFabricInfo'
            and r['command']['operation']['args'] == [mapping[entry['index']]]
        ]
        require(
            reads
            and digest(material_properties(returned(reads[-1]['receipt']['operation_result'])))
            == digest(entry['properties']),
            'REGISTERED_RESTORED_MATERIAL_MISMATCH',
        )
    return {
        'comparison': comparison,
        'raw_reopen_scene': returned(raw_scenes[0]['receipt']['operation_result']),
        'raw_reopen_catalog': raw_catalog,
        'raw_reopen_refs': [pin(raw_scenes[0]), pin(catalogs[0])],
        'restored_snapshot': after,
        'restored_scene': scene,
        'catalog_index_map': {str(k): v for k, v in mapping.items()},
        'new_receipts': [pin(r) for r in rows],
        'scope': (
            'full_observed_snapshot_and_GetFabricInfo_projection_no_hidden_physical_or_texture'
        ),
    }


def _recover_registered(
    *, session, client, ownership, registration_ref, _prefix_control=None, _prefix_observation=None
):
    from ..native_runtime import NativeSession
    from .worker import issue_job_restore_grant

    require(
        isinstance(session, NativeSession) and session.bridge.job_context is None,
        'REGISTERED_EXISTING_IDLE_SESSION_REQUIRED',
    )
    guard = InstanceGuard.for_instance(session.instance.to_dict(), timeout_ms=0)
    acquired = guard.acquire()
    require(acquired.acquired, 'REGISTERED_INSTANCE_GUARD_BUSY')
    stack = ExitStack()
    job_id = None
    started = False
    previous_grant = session.bridge.restore_grant
    try:
        require(not acquired.abandoned, 'REGISTERED_ABANDONED_GUARD')
        if _prefix_control is None:
            proof = authenticate_registered_checkpoint(
                session=session,
                client=client,
                ownership=ownership,
                registration_ref=registration_ref,
            )
        else:
            from .registered_prefix_recovery import prepare_registered_prefix_recovery

            proof = prepare_registered_prefix_recovery(
                session=session,
                client=client,
                ownership=ownership,
                registration_ref=registration_ref,
                host_control_ref=_prefix_control,
                observation_ref=_prefix_observation,
            )
        if proof.get('material_observation_ref') is not None:
            observed = proof['material_observation_comparison']
            require(observed['scope_comparison']['matches'], 'PREFIX_OBSERVATION_SCOPE_DRIFT')
            require(
                observed['checkpoint_material_comparison']['equal'],
                'PREFIX_INDEPENDENT_MATERIAL_EXPECTATION_REQUIRED',
            )
        stack.enter_context(session.writer())
        job_id = str(uuid4())
        now = time.time()
        with ownership.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            require(
                db.execute(
                    "SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')"
                ).fetchone()[0]
                == 0,
                'REGISTERED_JOB_RACE',
            )
            require(
                not any(
                    json.loads(r[0]).get('registration_ref') == registration_ref
                    for r in db.execute(
                        "SELECT detail_json FROM ownership_events WHERE "
                        "kind='registered_checkpoint_recovery_started'"
                    )
                ),
                'REGISTERED_RECOVERY_ALREADY_ATTEMPTED',
            )
            db.execute(
                "INSERT INTO jobs(id,kind,request_json,state,created_at,updated_at) "
                "VALUES(?,?,?,'running',?,?)",
                (
                    job_id,
                    'recovery.registered_fixture',
                    json.dumps(
                        {
                            'registration_ref': registration_ref,
                            'original_job_id': proof['original_job_id'],
                        }
                    ),
                    now,
                    now,
                ),
            )
            if _prefix_control is not None:
                require(
                    db.execute(
                        "UPDATE ownership SET workflow_job_id=? WHERE instance_key=? AND "
                        "native_state='idle' AND workflow_job_id IS NULL",
                        (job_id, session.instance.key),
                    ).rowcount
                    == 1,
                    'PREFIX_OWNER_CHANGED_UNDER_GUARD',
                )
            else:
                require(
                    db.execute(
                        "UPDATE ownership SET native_state='idle',native_job_id=NULL,"
                        "native_step_id=NULL,workflow_job_id=? "
                        "WHERE instance_key=? AND native_state='unknown' AND workflow_job_id IS "
                        "NULL",
                        (job_id, session.instance.key),
                    ).rowcount
                    == 1,
                    'REGISTERED_OWNER_CHANGED_UNDER_GUARD',
                )
            ownership._event(
                db,
                session.instance.key,
                'registered_checkpoint_recovery_started',
                {
                    'registration_ref': registration_ref,
                    'new_job_id': job_id,
                    'proof': proof,
                    'execution_completion_only': _prefix_control is None,
                    'original_semantic_outcome_preserved': True,
                },
            )
            db.execute('COMMIT')
        started = True
        context = {
            'job_id': job_id,
            'policy_grant': proof['policy'],
            'broker_instance_id': client.broker_id,
            'broker_epoch': client.epoch,
        }
        stack.enter_context(session.bridge.job(context))
        guard.release()
        current = session.inspect().value
        info = session.call(
            operation('GetFabricInfo', [proof['checkpoint']['snapshot']['fabrics'][0]['index']])
        )
        _check_current_scope(session, proof, current, info)
        current_scene = session.read('scene_info')
        require(
            scene_equal(current_scene, proof['current_expected_scene']),
            'REGISTERED_CURRENT_SCENE_CHANGED',
        )
        # Revalidate every pinned input immediately before issuing the new authority/import.
        FabricCatalogCheckpoint(session).validate(proof['checkpoint']['fabric_catalog'])
        if _prefix_control is None:
            require(
                hashlib.sha256(Path(proof['replace_source_ref']['path']).read_bytes()).hexdigest()
                == proof['replace_source_ref']['sha256'],
                'REGISTERED_REPLACE_SOURCE_CHANGED',
            )
        record = {
            'checkpoint': proof['checkpoint'],
            'snapshot': current,
            'approval_scope': session.approval_scope(
                {'plan_sha256': digest(proof['checkpoint']), 'output_path': None}, current
            ),
        }
        session.bridge.restore_grant = issue_job_restore_grant(
            record, binding=context, bridge=session.bridge
        )
        authority_ref = persist_envelope(
            ownership.store.root / 'registered-recovery',
            'registered_restore_authority',
            {
                'registration_ref': registration_ref,
                'job_id': job_id,
                'proof': proof,
                'grant': session.bridge.restore_grant,
                'observed_before_restore': current,
                'before_information_receipt': info,
                'before_scene': current_scene,
            },
            client.secret,
        )
        session.authorize_restore(record)
        restored = session.restore(proof['checkpoint'])  # complete catalog, no raw-only fallback
        return_ref = persist_envelope(
            ownership.store.root / 'registered-recovery',
            'registered_restore_return',
            {'job_id': job_id, 'authority_ref': authority_ref, 'restore': restored},
            client.secret,
        )
        require(
            restored.get('valid') is True
            and restored.get('fabric_catalog', {}).get('status') == 'completed',
            'REGISTERED_RESTORE_FAILED_NO_FURTHER_READS',
        )
        after = session.inspect().value
        scene = session.read('scene_info')
        evidence_ref = persist_envelope(
            ownership.store.root / 'registered-recovery',
            'registered_restore_observation',
            {
                'job_id': job_id,
                'authority_ref': authority_ref,
                'return_ref': return_ref,
                'restore': restored,
                'after': after,
                'scene': scene,
            },
            client.secret,
        )
        history = _recovery_history(client, proof)
        verified = _verify_restore_receipts(
            session, client, proof, job_id, restored, after, scene, history
        )
        require(
            hashlib.sha256(Path(proof['checkpoint']['path']).read_bytes()).hexdigest()
            == proof['checkpoint']['sha256'],
            'REGISTERED_CHECKPOINT_CHANGED_AFTER_RESTORE',
        )
        result = {
            'status': 'restored_registered_checkpoint',
            'recovery_kind': 'registered_fixture_checkpoint',
            'original_job_id': proof['original_job_id'],
            'original_job_unchanged': True,
            'document_trust_unchanged': True,
            'authority_ref': authority_ref,
            'observation_ref': evidence_ref,
            **verified,
        }
        result['verification_ref'] = persist_envelope(
            ownership.store.root / 'registered-recovery',
            'registered_restoration_verified',
            result,
            client.secret,
        )
        ownership.store.transition(job_id, 'completed', result=result)
        ownership.record_resolution(
            session.instance.key,
            'registered_fixture_restored',
            detail={'new_job_id': job_id, 'verification_ref': result['verification_ref']},
        )
        return result
    except Exception as error:
        if started:
            diagnostic = {
                'kind': 'host_failure_diagnostic',
                'authoritative': False,
                'reason_code': str(error),
                'wake_evidence': getattr(session, 'wake_evidence', None),
                'no_replay': True,
            }
            ref = persist_envelope(
                ownership.store.root / 'registered-recovery',
                'registered_recovery_failed',
                diagnostic,
                client.secret,
            )
            ownership.store.transition(
                job_id,
                'unknown',
                result={
                    'reason_code': str(error),
                    'diagnostic_ref': ref,
                    'original_job_unchanged': True,
                },
            )
        raise
    finally:
        if guard.held:
            guard.release()
        session.bridge.restore_grant = previous_grant
        stack.close()
        if started:
            ownership.release_workflow(session.instance.key, job_id)


def verify_registered_restoration(
    *, session, client, ownership, verification_ref, _terminal_context=None
):
    """Reauthenticate an actual registered restore result, without invoking MD or changing jobs."""
    require(
        client.paths.instance == session.instance
        and Path(client.authority_root).resolve() == ownership.store.root.resolve()
        and Path(client.execution.database.path).resolve()
        == (session.bridge.root / 'state-v3.sqlite3').resolve(),
        'REGISTERED_VERIFIER_ROOT_SCOPE_CHANGED',
    )
    root = ownership.store.root / 'registered-recovery'
    value = read_registered_ref(
        verification_ref, client.secret, root, 'registered_restoration_verified'
    )['value']
    auth = read_registered_ref(
        value['authority_ref'], client.secret, root, 'registered_restore_authority'
    )['value']
    obs = read_registered_ref(
        value['observation_ref'], client.secret, root, 'registered_restore_observation'
    )['value']
    raw_return = read_registered_ref(
        obs['return_ref'], client.secret, root, 'registered_restore_return'
    )['value']
    require(
        raw_return['job_id'] == auth['job_id'] and raw_return['restore'] == obs['restore'],
        'REGISTERED_RESTORE_RETURN_CHANGED',
    )
    require(
        obs['job_id'] == auth['job_id'] and obs['authority_ref'] == value['authority_ref'],
        'REGISTERED_VERIFICATION_LINK_CHANGED',
    )
    job = ownership.store.status(auth['job_id'])
    require(
        job['state'] == 'completed' and job['result']['verification_ref'] == verification_ref,
        'REGISTERED_VERIFIED_JOB_CHANGED',
    )
    require(
        ownership.store.status(auth['proof']['original_job_id'])['state'] == 'unknown',
        'REGISTERED_ORIGINAL_JOB_CHANGED',
    )
    registration = read_registered_ref(
        auth['registration_ref'],
        client.secret,
        ownership.store.root / 'fixture-checkpoints',
        'fixture_checkpoint_registered_before_mutation',
    )['value']
    require(
        registration['checkpoint'] == auth['proof']['checkpoint']
        and registration['instance'] == session.instance.to_dict()
        and registration['job_context']['job_id'] == auth['proof']['original_job_id']
        and registration['job_context']['policy_grant'] == auth['proof']['policy'],
        'REGISTERED_VERIFIER_REGISTRATION_CHANGED',
    )
    from ..shared.bootstrap import observe_process_identity

    actual = observe_process_identity(session.instance.pid)
    require(
        all(
            actual[k] == session.instance.to_dict()[k]
            for k in ('pid', 'process_created_at', 'executable_identity')
        ),
        'REGISTERED_CURRENT_PROCESS_CHANGED',
    )
    from .restore_grant import verify_restore_grant

    grant = auth['grant']
    cp = auth['proof']['checkpoint']
    verify_restore_grant(
        grant,
        secret=client.secret,
        instance_key=session.instance.key,
        document_id=cp['document_id'],
        document_generation=auth['proof']['generation'],
        checkpoint=cp,
        fixture_ref=auth['proof']['policy']['fixture_ref'],
        now=grant['issued_at'],
    )
    from ..shared.bootstrap import verify_bundle
    from ..shared.config_codec import compute_config_digest, load_bridge_config, read_secret

    cfg = load_bridge_config(session.bridge.deployment['sidecar_path'])
    require(
        read_secret(cfg) == client.secret == session.bridge.secret
        and compute_config_digest(cfg) == session.bridge.config_sha256,
        'REGISTERED_CONFIG_CHANGED',
    )
    verify_bundle(session.bridge.bundle_root, session.bridge.deployment['bundle_id'])
    require(
        hashlib.sha256(Path(cp['path']).read_bytes()).hexdigest() == cp['sha256'],
        'REGISTERED_CHECKPOINT_CHANGED_AFTER_RESTORE',
    )
    FabricCatalogCheckpoint(session).validate(cp['fabric_catalog'])
    with ownership.store.connect() as db:
        require(
            db.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[
                0
            ]
            == 0,
            'REGISTERED_OTHER_JOB_ACTIVE',
        )
    require(
        ownership.state(session.instance.key)['native_state'] == 'idle',
        'REGISTERED_NATIVE_NOT_IDLE',
    )
    history = _recovery_history(client, auth['proof'])
    restoration_history = history
    if _terminal_context is not None:
        from .terminal_inspection import _TerminalHistory

        require(
            type(_terminal_context) is _TerminalHistory,
            'REGISTERED_TYPED_TERMINAL_CONTEXT_REQUIRED',
        )
        count = 5 * len(_terminal_context.job_ids)
        require(count in {5, 10} and len(history) > count, 'REGISTERED_TERMINAL_HISTORY_INVALID')
        tail = history[-count:]
        require(
            {r['receipt']['job_id'] for r in tail} == _terminal_context.job_ids
            and all(
                r['receipt']['job_id'] not in _terminal_context.job_ids for r in history[:-count]
            ),
            'REGISTERED_TERMINAL_HISTORY_INTERLEAVED',
        )
        restoration_history = history[:-count]
    with ownership.store.connect() as db:
        jobs = db.execute('SELECT id,state FROM jobs').fetchall()
        require(
            {r['id'] for r in jobs} == {r['receipt']['job_id'] for r in history},
            'REGISTERED_FOREIGN_JOB',
        )
        docs = db.execute(
            'SELECT * FROM document_sessions WHERE document_id=?', (cp['document_id'],)
        ).fetchall()
        from ..shared.fence import physical_instance_key

        require(
            docs
            and all(
                r['generation'] == auth['proof']['generation'] + 1
                and r['confirmed'] == 1
                and r['instance_process_key'] == physical_instance_key(session.instance)
                and r['plugin_nonce'] == session.instance.plugin_session_nonce
                for r in docs
            ),
            'REGISTERED_CURRENT_DOCUMENT_CHANGED',
        )
    with session.bridge.database.connection() as db:
        require(
            db.execute('SELECT COUNT(*) FROM writers').fetchone()[0] == 0,
            'REGISTERED_WRITER_PRESENT',
        )
    result = _verify_restore_receipts(
        session,
        client,
        auth['proof'],
        auth['job_id'],
        obs['restore'],
        obs['after'],
        obs['scene'],
        restoration_history,
    )
    require(result['new_receipts'] == value['new_receipts'], 'REGISTERED_VERIFIED_HISTORY_CHANGED')
    return {
        'status': 'verified_registered_restoration',
        'restoration_kind': 'registered_fixture_checkpoint',
        'registration_ref': auth['registration_ref'],
        'verification_ref': verification_ref,
        'checkpoint': cp,
        'recovery_job_id': auth['job_id'],
        'original_job_id': auth['proof']['original_job_id'],
        'current_instance': session.instance.to_dict(),
        'native_receipts': [pin(r) for r in history],
        'restoration_receipts': [pin(r) for r in restoration_history],
        **result,
        'normal_close_authorized': False,
        'global_trust_promoted': False,
    }


def _recovery_history(client, proof):
    if proof.get('recovery_basis') == 'compiled_six_write_prefix':
        from .registered_prefix_recovery import prefix_history

        return prefix_history(client, proof)
    return authenticated_history(client)


def recover_registered_fixture_checkpoint(*, session, client, ownership, registration_ref):
    """Existing failed-Replace admission stays unchanged."""
    return _recover_registered(
        session=session, client=client, ownership=ownership, registration_ref=registration_ref
    )
