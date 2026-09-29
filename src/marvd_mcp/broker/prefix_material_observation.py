"""One independent signed read-only acquisition; observations never grant restore authority."""

import json
import time
from contextlib import ExitStack
from pathlib import Path  # noqa: F401 - re-exported
from uuid import uuid4

from ..fabric_checkpoint import material_properties, returned
from ..scene import collect_snapshot
from ..scene.restoration import compare_restored_snapshot
from ..shared.codec import digest
from ..shared.fence import InstanceGuard
from .checkpoint_authority import persist_envelope, pin, require
from .ownership import validate_policy_grant
from .registered_recovery_evidence import native_snapshot, read_registered_ref, scene_equal
from .worker import JobWorker

KIND = 'registered_prefix_material_observation'


def operations():
    def read(name):
        return {
            'kind': 'workflow',
            'capability_id': 'workflow.' + name,
            'workflow': name,
            'module': None,
            'function': None,
            'args': [],
            'kwargs': {'details': True} if name == 'list_patterns' else {},
        }

    return [
        read('scene_info'),
        read('list_patterns'),
        read('list_fabrics'),
        {
            'kind': 'api',
            'capability_id': 'api.fabric_api.GetFabricInfo',
            'module': 'fabric_api',
            'function': 'GetFabricInfo',
            'workflow': None,
            'args': [0],
            'kwargs': {},
        },
        read('scene_info'),
    ]


def _contracts(session):
    for op in operations():
        b = session.bridge.bindings.get(op['capability_id'], {})
        require(
            all(b.get(k) == op[k] for k in ('kind', 'module', 'function', 'workflow'))
            and b.get('effects') == ['scene_read']
            and b.get('return_rule') == 'GetterValue'
            and b.get('paths') == []
            and b.get('required_postconditions') == []
            and not b.get('invalidates_topology'),
            'PREFIX_OBSERVATION_EXACT_READ_CONTRACT_REQUIRED',
        )


def _compare(proof, values, instance):
    require(scene_equal(values[0], values[4]), 'PREFIX_OBSERVATION_SCENE_CHANGED_DURING_READ')
    expected = proof['current_expected_snapshot']
    snapshot = collect_snapshot(
        document_id=expected['document_id'],
        instance=instance.to_dict(),
        runtime_fingerprint=expected['runtime_fingerprint'],
        read=lambda name: values[1] if name == 'list_patterns' else values[2],
        observed_at='signed_prefix_material_acquisition',
        source=None,
    ).value
    comparison = compare_restored_snapshot(
        native_snapshot(expected), snapshot, {r['index']: r['index'] for r in expected['fabrics']}
    )
    scope_matches = (
        scene_equal(values[0], proof['current_expected_scene']) and comparison['matches']
    )
    projection = material_properties(values[3])
    original = proof['checkpoint']['fabric_catalog']['entries'][0]['properties']
    return {
        'scene': values[0],
        'snapshot': snapshot,
        'material_raw': values[3],
        'material_projection': projection,
        'scope_comparison': {
            'matches': scope_matches,
            'snapshot_mismatches': comparison['mismatches'],
        },
        'checkpoint_material_comparison': {
            'equal': digest(projection) == digest(original),
            'expected_basis': 'original_signed_empty_checkpoint',
        },
        'historical_comparison': {
            'status': 'not_compared',
            'reason': 'no independently bound same-asset historical expectation supplied',
        },
        'restore_authorized': False,
        'observed_is_expected': False,
        'hidden_properties_verified': False,
        'runtime_fingerprint_source': 'original_authenticated_prefix_cache_not_requeried',
    }


def _rows(session, rows, admission):
    _contracts(session)
    grant = validate_policy_grant(admission['policy'], mutation=False)
    require(len(rows) == 5, 'PREFIX_OBSERVATION_EXACT_FIVE_REQUIRED')
    for row, op in zip(rows, operations(), strict=True):
        c = row['command']
        r = row['receipt']
        b = session.bridge.bindings[op['capability_id']]
        require(
            c['operation'] == op
            and r['job_id'] == admission['job_id']
            and r['step_id'] == op['capability_id']
            and r['document_id'] == admission['document_id']
            and r['document_generation'] == admission['generation']
            and c['instance'] == admission['instance'] == session.instance.to_dict()
            and c['session_id'] == admission['session_id']
            and row['policy_hash'] == grant
            and r['broker_id'] == admission['broker_id']
            and r['epoch'] == admission['epoch']
            and r['config_sha256'] == session.bridge.config_sha256
            and r['contract_sha256'] == b['contract_sha256'],
            'PREFIX_OBSERVATION_SCOPE_CHANGED',
        )
        require(
            r['native_entry_state'] == 'returned'
            and r['return_kind'] == 'synchronous'
            and r['transport_state'] == 'responded'
            and r['api_outcome'] == 'success'
            and r['effect_state'] == 'none'
            and r['postcondition_state'] == 'not_applicable'
            and r['operation_result']['native_started'] is True
            and r['artifacts'] == [],
            'PREFIX_OBSERVATION_READ_UNVERIFIED',
        )
    return _compare(
        admission['prefix_proof'],
        [returned(r['receipt']['operation_result']) for r in rows],
        session.instance,
    )


def validate_observation_suffix(
    *, session, client, ownership, registration_ref, host_control_ref, observation_ref, history
):
    root = ownership.store.root / 'prefix-material-observation'
    value = read_registered_ref(observation_ref, client.secret, root, KIND)['value']
    admission = read_registered_ref(
        value['admission_ref'], client.secret, root, 'registered_prefix_material_admission'
    )['value']
    require(
        admission['registration_ref'] == registration_ref
        and admission['host_control_ref'] == host_control_ref
        and value['job_id'] == admission['job_id'],
        'PREFIX_OBSERVATION_ORIGIN_CHANGED',
    )
    job = ownership.store.status(value['job_id'])
    require(
        job['kind'] == 'domain.read'
        and job['state'] == 'completed'
        and job['request'] == admission['request']
        and job['result']['observation_ref'] == observation_ref,
        'PREFIX_OBSERVATION_COMPLETED_JOB_REQUIRED',
    )
    policy = JobWorker(ownership.store)._resolve_policy(
        value['job_id'], 'domain.read', job['request']
    )
    if isinstance(policy, Exception):
        raise policy
    require(policy.as_dict() == admission['policy'], 'PREFIX_OBSERVATION_POLICY_CHANGED')
    before = admission['prefix_proof']['original_receipts']
    require(
        [pin(r) for r in history[: len(before)]] == before,
        'PREFIX_OBSERVATION_ORIGINAL_HISTORY_CHANGED',
    )
    rows = history[len(before) :]
    measured = _rows(session, rows, admission)
    require(
        [pin(r) for r in rows] == value['native_receipts'] and measured == value['observed'],
        'PREFIX_OBSERVATION_EVIDENCE_CHANGED',
    )
    return {
        'job_id': value['job_id'],
        'prefix_proof': admission['prefix_proof'],
        'observed': measured,
        'ref': observation_ref,
    }


def observe_registered_prefix_material(
    *, session, client, ownership, registration_ref, host_control_ref
):
    """Volta-only execution.

    Five reads in one separately reserved domain.read job, no recovery marker.
    """
    from ..native_runtime import NativeSession
    from .registered_prefix_recovery import _history, prepare_registered_prefix_recovery

    require(
        isinstance(session, NativeSession)
        and session.bridge.job_context is None
        and session.document_bound,
        'PREFIX_OBSERVATION_ORIGINAL_IDLE_SESSION_REQUIRED',
    )
    _contracts(session)
    guard = InstanceGuard.for_instance(session.instance.to_dict(), timeout_ms=0)
    acquired = guard.acquire()
    require(acquired.acquired, 'PREFIX_OBSERVATION_GUARD_BUSY')
    stack = ExitStack()
    job_id = None
    started = False
    try:
        require(not acquired.abandoned, 'PREFIX_OBSERVATION_ABANDONED_GUARD')
        proof = prepare_registered_prefix_recovery(
            session=session,
            client=client,
            ownership=ownership,
            registration_ref=registration_ref,
            host_control_ref=host_control_ref,
        )
        document = proof['checkpoint']['document_id']
        generation = proof['generation']
        require(
            session.document_id == document and session.document_generation == generation,
            'PREFIX_OBSERVATION_DOCUMENT_CHANGED',
        )
        job_id = str(uuid4())
        request = {
            'deployment': str(session.bridge.deployment_path),
            'pid': session.instance.pid,
            'document_session_ref': f'{document}:{generation}',
            'payload': {
                'inspection': 'registered_prefix_material_scope',
                'registration_ref': registration_ref,
            },
        }
        policy = JobWorker(ownership.store)._resolve_policy(job_id, 'domain.read', request)
        if isinstance(policy, Exception):
            raise policy
        policy = policy.as_dict()
        validate_policy_grant(policy, mutation=False)
        require(
            policy['job_kind'] == 'domain.read' and policy['fixture_ref'] is None,
            'PREFIX_OBSERVATION_READ_POLICY_REQUIRED',
        )
        stack.enter_context(session.writer())
        now = time.time()
        with ownership.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            require(
                db.execute(
                    "SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')"
                ).fetchone()[0]
                == 0,
                'PREFIX_OBSERVATION_OTHER_JOB_ACTIVE',
            )
            require(
                not any(
                    json.loads(r[0]).get('payload', {}).get('inspection')
                    == 'registered_prefix_material_scope'
                    for r in db.execute("SELECT request_json FROM jobs WHERE kind='domain.read'")
                ),
                'PREFIX_OBSERVATION_ALREADY_ATTEMPTED',
            )
            db.execute(
                "INSERT INTO jobs(id,kind,request_json,state,created_at,updated_at) "
                "VALUES(?,?,?,'running',?,?)",
                (job_id, 'domain.read', json.dumps(request), now, now),
            )
            require(
                db.execute(
                    "UPDATE ownership SET workflow_job_id=? WHERE instance_key=? AND "
                    "native_state='idle' AND workflow_job_id IS NULL",
                    (job_id, session.instance.key),
                ).rowcount
                == 1,
                'PREFIX_OBSERVATION_RESERVATION_CHANGED',
            )
            ownership._event(
                db,
                session.instance.key,
                'registered_prefix_material_read_reserved',
                {'job_id': job_id, 'registration_ref': registration_ref},
            )
            db.execute('COMMIT')
        started = True
        admission = {
            'registration_ref': registration_ref,
            'host_control_ref': host_control_ref,
            'prefix_proof': proof,
            'job_id': job_id,
            'request': request,
            'policy': policy,
            'document_id': document,
            'generation': generation,
            'instance': session.instance.to_dict(),
            'session_id': session.bridge.session_id,
            'broker_id': client.broker_id,
            'epoch': client.epoch,
        }
        admission_ref = persist_envelope(
            ownership.store.root / 'prefix-material-observation',
            'registered_prefix_material_admission',
            admission,
            client.secret,
        )
        context = {
            'job_id': job_id,
            'policy_grant': policy,
            'broker_instance_id': client.broker_id,
            'broker_epoch': client.epoch,
        }
        stack.enter_context(session.bridge.job(context))
        guard.release()
        results = []
        for op in operations():
            require(
                session.document_id == document and session.document_generation == generation,
                'PREFIX_OBSERVATION_DOCUMENT_CHANGED',
            )
            result = session.call(op, timeout=120)
            results.append(result)
            require(
                result.get('native_started') is True
                and result.get('api_outcome') == 'success'
                and result.get('effect_state') == 'none'
                and result.get('postcondition_state') == 'not_applicable',
                'PREFIX_OBSERVATION_READ_UNVERIFIED',
            )
        history, _ = _history(
            client, proof['stopped_read_request_id'], control_ref=host_control_ref
        )
        n = len(proof['original_receipts'])
        require(
            [pin(r) for r in history[:n]] == proof['original_receipts'],
            'PREFIX_OBSERVATION_ORIGINAL_HISTORY_CHANGED',
        )
        rows = history[n:]
        observed = _rows(session, rows, admission)
        require(
            [r['receipt']['request_id'] for r in rows] == [r['request_id'] for r in results],
            'PREFIX_OBSERVATION_RECEIPT_REFERENCE_MISMATCH',
        )
        value = {
            'job_id': job_id,
            'admission_ref': admission_ref,
            'native_receipts': [pin(r) for r in rows],
            'observed': observed,
            'sdk_calls': 5,
            'mutation_calls': 0,
            'restore_authorized': False,
            'scope_status': 'matches' if observed['scope_comparison']['matches'] else 'drift',
        }
        ref = persist_envelope(
            ownership.store.root / 'prefix-material-observation', KIND, value, client.secret
        )
        ownership.store.transition(
            job_id,
            'completed',
            result={'status': 'observed', 'observation_ref': ref, 'restore_authorized': False},
        )
        return {**value, 'observation_ref': ref}
    except Exception as error:
        if started:
            diagnostic = persist_envelope(
                ownership.store.root / 'prefix-material-observation',
                'registered_prefix_material_failure',
                {
                    'job_id': job_id,
                    'reason_code': str(error),
                    'wake_evidence': getattr(session, 'wake_evidence', None),
                    'authoritative': False,
                    'no_retry': True,
                },
                client.secret,
            )
            ownership.store.transition(
                job_id,
                'unknown',
                result={
                    'reason_code': str(error),
                    'diagnostic_ref': diagnostic,
                    'restore_authorized': False,
                },
            )
        raise
    finally:
        if guard.held:
            guard.release()
        stack.close()
        if started:
            ownership.release_workflow(session.instance.key, job_id)


def verify_registered_prefix_material(
    *, session, client, ownership, registration_ref, host_control_ref, observation_ref
):
    """Reauthenticate the original prefix and the exact completed read suffix; no SDK calls."""
    from .registered_prefix_recovery import prepare_registered_prefix_recovery

    proof = prepare_registered_prefix_recovery(
        session=session,
        client=client,
        ownership=ownership,
        registration_ref=registration_ref,
        host_control_ref=host_control_ref,
        observation_ref=observation_ref,
    )
    return {
        'status': 'authenticated_readonly_observation',
        'observation_ref': observation_ref,
        'material_comparison': proof['material_observation_comparison'],
        'restore_authorized': False,
    }
