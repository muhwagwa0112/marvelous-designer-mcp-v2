"""Five exact v4 reads in an existing session, solely for terminal owned-close freshness.

Not a restore/recovery retry. No new wire, broker, bootstrap or document trust promotion.
"""

import json
import time
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from ..fabric_checkpoint import returned
from ..shared.codec import digest, loads
from ..shared.fence import InstanceGuard
from .checkpoint_authority import persist_envelope, pin, require
from .fixture_recovery import (
    _final_history,
    _recorded_cancellation,
    record_recovery_failure_diagnostic,
)
from .ownership import validate_policy_grant
from .raw_restore_verification import (
    _signed_host,
    compare_saved_alias,
    verify_recorded_raw_restoration,
)
from .worker import JobWorker

TERMINAL_MAX_AGE_SECONDS = 60.0
_TOKEN = object()


def _operations():
    return [
        {
            'kind': 'workflow',
            'capability_id': 'workflow.' + name,
            'module': None,
            'function': None,
            'workflow': name,
            'args': [],
            'kwargs': {'details': True} if name == 'list_patterns' else {},
        }
        for name in ('runtime_manifest', 'scene_info', 'list_patterns', 'list_fabrics')
    ] + [
        {
            'kind': 'api',
            'capability_id': 'api.fabric_api.GetFabricInfo',
            'module': 'fabric_api',
            'function': 'GetFabricInfo',
            'workflow': None,
            'args': [0],
            'kwargs': {},
        }
    ]


def _contracts(bridge):
    for op in _operations():
        b = bridge.bindings.get(op['capability_id'], {})
        require(
            all(b.get(k) == op[k] for k in ('kind', 'module', 'function', 'workflow'))
            and b.get('effects') == ['scene_read']
            and b.get('paths') == []
            and b.get('return_rule') == 'GetterValue'
            and b.get('required_postconditions') == []
            and not b.get('invalidates_topology'),
            'TERMINAL_EXACT_READ_CONTRACT_REQUIRED',
        )


class _TerminalHistory:
    def __init__(self, token, job_id, previous_job_id=None):
        require(token is _TOKEN, 'TERMINAL_PRIVATE_HISTORY_REQUIRED')
        self.job_id = job_id
        self.job_ids = frozenset({job_id} | ({previous_job_id} if previous_job_id else set()))
        require(1 <= len(self.job_ids) <= 2, 'TERMINAL_CHAIN_LIMIT_TWO')


class _ValidatedTerminalAdmission:
    def __init__(
        self,
        token,
        *,
        history_context,
        restoration,
        terminal_ref,
        value,
        verification_inputs,
        expires_at,
    ):
        require(token is _TOKEN, 'TERMINAL_PRIVATE_ADMISSION_REQUIRED')
        self.history_context = history_context
        self.restoration = restoration
        self.terminal_ref = terminal_ref
        self.value = value
        self.verification_inputs = verification_inputs
        self.expires_at = expires_at


def _policy(ownership, job_id, request):
    policy = JobWorker(ownership.store)._resolve_policy(job_id, 'domain.read', request)
    if isinstance(policy, Exception):
        raise policy
    value = policy.as_dict()
    validate_policy_grant(value, mutation=False)
    require(
        value['job_kind'] == 'domain.read' and value['fixture_ref'] is None,
        'TERMINAL_READ_POLICY_REQUIRED',
    )
    return value


def _registered_source(inputs):
    return set(inputs) == {'registered_verification_ref'}


def _verify_source(session, client, ownership, inputs, hc=None):
    if set(inputs) == {'preserved_prefix_ref'}:
        from .preserved_prefix_recovery import verify_preserved_prefix_recovery

        return verify_preserved_prefix_recovery(
            session=session,
            client=client,
            ownership=ownership,
            verification_ref=inputs['preserved_prefix_ref'],
            _terminal_context=hc,
        )
    if set(inputs) == {'saved_artifact_ref'}:
        from .saved_artifact_close import verify_saved_artifact

        return verify_saved_artifact(
            session=session,
            client=client,
            ownership=ownership,
            saved_artifact_ref=inputs['saved_artifact_ref'],
            _terminal_context=hc,
        )
    if _registered_source(inputs):
        from .registered_recovery import verify_registered_restoration

        result = verify_registered_restoration(
            session=session,
            client=client,
            ownership=ownership,
            verification_ref=inputs['registered_verification_ref'],
            _terminal_context=hc,
        )
        require(
            result['status'] == 'verified_registered_restoration',
            'TERMINAL_REGISTERED_RESTORE_NOT_VERIFIED',
        )
        # Existing exact-five machinery observes the sole restored default slot. Other
        # catalog mappings are not silently treated as slot zero.
        require(
            result['catalog_index_map'] == {'0': 0}, 'TERMINAL_REGISTERED_INDEX_MAPPING_UNSUPPORTED'
        )
        return result
    return verify_recorded_raw_restoration(
        session=session, client=client, ownership=ownership, **inputs, _terminal_context=hc
    )


def _verified_status(restoration):
    if restoration.get('baseline_kind') == 'preserved_prefix_recovery':
        return restoration.get('status') == 'verified_preserved_prefix_recovery'
    if restoration.get('baseline_kind') == 'owned_saved_artifact':
        return restoration.get('status') == 'verified_owned_saved_artifact'
    return restoration.get('status') == (
        'verified_registered_restoration'
        if restoration.get('restoration_kind') == 'registered_fixture_checkpoint'
        else 'verified_observed_restoration'
    )


def _compare(values, restoration, expected_snapshot, instance, document_id):
    if restoration.get('baseline_kind') == 'owned_saved_artifact':
        from .saved_artifact_close import compare_saved_artifact

        return compare_saved_artifact(values, restoration, instance, document_id)
    from ..contracts import runtime_fingerprint
    from ..scene import collect_snapshot
    from ..scene.restoration import compare_restored_snapshot

    require(
        values[2] == [] and len(values[3]) == 1 and values[3][0]['index'] == 0,
        'TERMINAL_DISPOSABLE_FIXTURE_SCOPE_CHANGED',
    )
    if (
        restoration.get('restoration_kind') == 'registered_fixture_checkpoint'
        or restoration.get('baseline_kind') == 'preserved_prefix_recovery'
    ):
        from ..fabric_checkpoint import material_properties
        from .registered_recovery_evidence import scene_equal

        cp = (
            restoration['original_checkpoint']
            if restoration.get('baseline_kind') == 'preserved_prefix_recovery'
            else restoration['checkpoint']
        )
        raw = {
            'scene_matches': scene_equal(restoration['restored_scene'], values[1]),
            'checkpoint_path_matches': Path(values[1]['project_path']).resolve()
            == Path(cp['path']).resolve(),
            'fabric_properties_match': digest(material_properties(values[4]))
            == digest(cp['fabric_catalog']['entries'][0]['properties']),
        }
    else:
        raw = compare_saved_alias(restoration['saved_alias_expectation'], values[1], values[4])
    snapshot = collect_snapshot(
        document_id=document_id,
        instance=instance.to_dict(),
        runtime_fingerprint=runtime_fingerprint(values[0]),
        read=lambda name: values[2] if name == 'list_patterns' else values[3],
        observed_at='terminal_authenticated_read',
        source=None,
    ).value
    expected = {
        k: v
        for k, v in expected_snapshot.items()
        if k not in {'document_observation', 'expected_state'}
    }
    full = compare_restored_snapshot(expected, snapshot, {0: 0})
    require(all(raw.values()) and full['matches'], 'TERMINAL_CURRENT_DOCUMENT_OR_MATERIAL_CHANGED')
    return {'raw_comparison': raw, 'full_snapshot_comparison': full, 'snapshot': snapshot}


def _produce_terminal_inspection(
    *, session, client, ownership, verification_inputs, previous_terminal_ref=None
):
    """One new read-only domain.read subtype. Existing session supplied; never reopen/bootstrap."""
    from ..native_runtime import NativeSession

    require(isinstance(session, NativeSession), 'TERMINAL_ORIGINAL_SESSION_REQUIRED')
    require(
        session.bridge.job_context is None and session.document_bound,
        'TERMINAL_IDLE_BOUND_SESSION_REQUIRED',
    )
    _contracts(session.bridge)
    guard = InstanceGuard.for_instance(session.instance.to_dict(), timeout_ms=0)
    acquired = guard.acquire()
    require(acquired.acquired, 'TERMINAL_GUARD_BUSY')
    stack = ExitStack()
    job_id = None
    registered = False
    started = time.time()
    try:
        require(not acquired.abandoned, 'TERMINAL_ABANDONED_GUARD')
        previous = None
        if previous_terminal_ref is not None:
            prior_hc, prior_admission, previous = terminal_history_context(
                session=session,
                client=client,
                ownership=ownership,
                terminal_ref=previous_terminal_ref,
                require_fresh=False,
            )
            require(
                prior_admission.get('previous_terminal_ref') is None and len(prior_hc.job_ids) == 1,
                'TERMINAL_CHAIN_LIMIT_TWO',
            )
            require(
                prior_admission['verification_inputs'] == verification_inputs,
                'TERMINAL_REFRESH_RESTORATION_SCOPE_CHANGED',
            )
            restoration = _verify_source(session, client, ownership, verification_inputs, prior_hc)
        else:
            restoration = _verify_source(session, client, ownership, verification_inputs)
        require(_verified_status(restoration), 'TERMINAL_RESTORATION_NOT_VERIFIED')
        if set(verification_inputs) == {'saved_artifact_ref'}:
            expected_snapshot = restoration['snapshot']
        elif _registered_source(verification_inputs) or set(verification_inputs) == {
            'preserved_prefix_ref'
        }:
            expected_snapshot = restoration['restored_snapshot']
        else:
            expected_snapshot = _signed_host(
                verification_inputs['readback_ref'],
                client.secret,
                'fixture_restore_readback',
                ownership.store.root / 'fixture-recovery',
            )['after']
        generation = expected_snapshot['document_observation']['document_generation']
        document = expected_snapshot['document_id']
        require(
            session.document_id == document and session.document_generation == generation,
            'TERMINAL_SESSION_BINDING_CHANGED',
        )
        job_id = str(uuid4())
        request = {
            'deployment': str(session.bridge.deployment_path),
            'pid': session.instance.pid,
            'document_session_ref': f'{document}:{generation}',
            'payload': {'inspection': 'terminal_owned_close'},
        }
        policy = _policy(ownership, job_id, request)
        stack.enter_context(session.writer())
        now = time.time()
        with ownership.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            require(
                db.execute(
                    "SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')"
                ).fetchone()[0]
                == 0,
                'TERMINAL_OTHER_JOB_ACTIVE',
            )
            db.execute(
                "INSERT INTO jobs(id,kind,request_json,state,created_at,updated_at) "
                "VALUES(?,?,?,'running',?,?)",
                (job_id, 'domain.read', json.dumps(request), now, now),
            )
            require(
                db.execute(
                    "UPDATE ownership SET workflow_job_id=? WHERE instance_key=? AND "
                    "workflow_job_id IS NULL AND native_state='idle'",
                    (job_id, session.instance.key),
                ).rowcount
                == 1,
                'TERMINAL_WORKFLOW_UNAVAILABLE',
            )
            ownership._event(
                db,
                session.instance.key,
                'terminal_read_reserved',
                {'job_id': job_id, 'purpose': 'owned_close_freshness_only'},
            )
            db.execute('COMMIT')
        registered = True
        context = {
            'job_id': job_id,
            'broker_instance_id': client.broker_id,
            'broker_epoch': client.epoch,
            'policy_grant': policy,
        }
        admission = {
            'job_id': job_id,
            'request': request,
            'policy': policy,
            'document_id': document,
            'generation': generation,
            'instance': session.instance.to_dict(),
            'restoration': restoration,
            'verification_inputs': verification_inputs,
            'expected_snapshot': expected_snapshot,
            'native_receipts_before': restoration['native_receipts'],
            **(
                {'previous_terminal_ref': previous_terminal_ref, 'chain_ordinal': 2}
                if previous
                else {}
            ),
        }
        admission_ref = persist_envelope(
            ownership.store.root / 'fixture-recovery',
            'terminal_read_admission',
            admission,
            client.secret,
        )
        with ownership.store.connect() as db:
            ownership.store._event(db, job_id, 'terminal_read_admitted', admission_ref)
        stack.enter_context(session.bridge.job(context))
        # kernel acquires the physical guard per read; writer/workflow stay reserved
        guard.release()
        results = []
        for op in _operations():
            require(
                session.document_id == document and session.document_generation == generation,
                'TERMINAL_SESSION_BINDING_CHANGED',
            )
            result = session.call(op, timeout=120)
            results.append(result)
            require(
                result.get('native_started') is True
                and result.get('effect_state') == 'none'
                and result.get('api_outcome') == 'success'
                and result.get('postcondition_state') == 'not_applicable',
                'TERMINAL_READ_NOT_VERIFIED',
            )
        values = [returned(r) for r in results]
        comparison = _compare(values, restoration, expected_snapshot, session.instance, document)
        # Exact native receipt verification occurs before completion, not a JSON success flag.
        hc = _TerminalHistory(_TOKEN, job_id, previous['job_id'] if previous else None)
        rows = _terminal_rows(client, ownership, admission, hc, session=session)
        require(
            [r['receipt']['request_id'] for r in rows] == [r['request_id'] for r in results],
            'TERMINAL_RESULT_RECEIPT_MISMATCH',
        )
        value = {
            'job_id': job_id,
            'admission_ref': admission_ref,
            'native_receipts': [pin(r) for r in rows],
            'comparison': comparison,
            'document_id': document,
            'generation': generation,
            'instance': session.instance.to_dict(),
            'purpose': 'terminal_read_only_owned_close',
            'restoration_attempt': False,
            'sdk_calls': 5,
            'mutation_calls': 0,
        }
        ref = persist_envelope(
            ownership.store.root / 'fixture-recovery',
            'terminal_read_verified',
            value,
            client.secret,
        )
        ownership.store.transition(
            job_id,
            'completed',
            result={'status': 'observed', 'terminal_ref': ref, 'effect_state': 'none'},
        )
        return {
            'status': 'observed',
            'terminal_ref': ref,
            'job_id': job_id,
            'sdk_calls': 5,
            'mutation_calls': 0,
        }
    except Exception as error:
        if registered and ownership.store.status(job_id)['state'] == 'running':
            diagnostic = {}
            try:
                diagnostic['failure_diagnostic_ref'] = record_recovery_failure_diagnostic(
                    session=session,
                    client=client,
                    ownership=ownership,
                    recovery_job_id=job_id,
                    error=error,
                    started_at=started,
                )
            except Exception as capture_error:
                diagnostic['failure_diagnostic_error'] = type(capture_error).__name__
            ownership.store.transition(
                job_id, 'unknown', result={'reason_code': str(error), **diagnostic}
            )
        raise
    finally:
        if guard.held:
            guard.release()
        stack.close()
        if registered:
            ownership.release_workflow(session.instance.key, job_id)


def _terminal_rows(client, ownership, admission, hc, session=None):
    inputs = admission['verification_inputs']
    if set(inputs) == {'preserved_prefix_ref'}:
        from .preserved_prefix_recovery import preserved_terminal_history

        history = preserved_terminal_history(
            client=client, ownership=ownership, verification_ref=inputs['preserved_prefix_ref']
        )
    elif set(inputs) == {'saved_artifact_ref'}:
        from .saved_artifact_close import saved_artifact_history

        history = saved_artifact_history(
            session=session,
            client=client,
            ownership=ownership,
            saved_artifact_ref=inputs['saved_artifact_ref'],
            hc=hc,
        )
    elif _registered_source(inputs):
        from .checkpoint_authority import authenticated_history

        history = authenticated_history(client)
    else:
        second = _recorded_cancellation(client, ownership, inputs['second_cancellation_ref'])
        first = _recorded_cancellation(client, ownership, second['cancellation_chain'][0])
        history, _ = _final_history(
            client, first, second, new_job_id=inputs['final_job_id'], _terminal_context=hc
        )
    if admission.get('previous_terminal_ref') is not None:
        require(session is not None, 'TERMINAL_REFRESH_SESSION_REQUIRED')
        previous_admission, previous_value = _load_terminal_record(
            session, client, ownership, admission['previous_terminal_ref']
        )
        require(
            previous_admission.get('previous_terminal_ref') is None
            and admission.get('chain_ordinal') == 2
            and hc.job_ids == frozenset({admission['job_id'], previous_value['job_id']}),
            'TERMINAL_CHAIN_LIMIT_TWO',
        )
        require(
            previous_admission['verification_inputs'] == admission['verification_inputs']
            and previous_admission['document_id'] == admission['document_id']
            and previous_admission['generation'] == admission['generation'],
            'TERMINAL_REFRESH_SCOPE_CHANGED',
        )
        previous_before = previous_admission['native_receipts_before']
        require(
            admission['native_receipts_before']
            == previous_before + previous_value['native_receipts'],
            'TERMINAL_CHAIN_HISTORY_CHANGED',
        )
        previous_rows = history[len(previous_before) : len(previous_before) + 5]
        _validate_terminal_group(session, client, previous_admission, previous_value, previous_rows)
        require(
            [pin(r) for r in history[: len(previous_before)]] == previous_before,
            'TERMINAL_PRIOR_HISTORY_CHANGED',
        )
    before = admission['native_receipts_before']
    require([pin(r) for r in history[: len(before)]] == before, 'TERMINAL_PRIOR_HISTORY_CHANGED')
    tail = history[len(before) :]
    require(
        len(tail) == 5 and all(r['receipt']['job_id'] == hc.job_id for r in tail),
        'TERMINAL_NOT_EXACT_FIVE_READS',
    )
    grant_hash = validate_policy_grant(admission['policy'], mutation=False)
    for row, op in zip(tail, _operations(), strict=True):
        r = row['receipt']
        require(
            row['command']['operation'] == op and r['step_id'] == op['capability_id'],
            'TERMINAL_OPERATION_MIXED_OR_REORDERED',
        )
        require(
            row['policy_hash'] == grant_hash
            and r['document_id'] == admission['document_id']
            and r['document_generation'] == admission['generation']
            and r['broker_id'] == client.broker_id
            and r['epoch'] == client.epoch,
            'TERMINAL_RECEIPT_SCOPE_MISMATCH',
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
            'TERMINAL_READ_NOT_VERIFIED',
        )
    return tail


def _load_terminal_record(session, client, ownership, terminal_ref):
    root = ownership.store.root / 'fixture-recovery'
    value = _signed_host(terminal_ref, client.secret, 'terminal_read_verified', root)
    admission = _signed_host(value['admission_ref'], client.secret, 'terminal_read_admission', root)
    require(
        value['purpose'] == 'terminal_read_only_owned_close'
        and value['job_id'] == admission['job_id']
        and value['instance'] == admission['instance'] == session.instance.to_dict(),
        'TERMINAL_ENVELOPE_SCOPE_CHANGED',
    )
    job = ownership.store.status(value['job_id'])
    require(
        job['kind'] == 'domain.read'
        and job['state'] == 'completed'
        and job['request'] == admission['request']
        and job['result']['terminal_ref'] == terminal_ref,
        'TERMINAL_JOB_NOT_COMPLETED',
    )
    require(
        any(
            e['kind'] == 'terminal_read_admitted' and e['detail'] == value['admission_ref']
            for e in ownership.store.events(value['job_id'])
        ),
        'TERMINAL_ADMISSION_NOT_RECORDED',
    )
    require(
        _policy(ownership, value['job_id'], job['request']) == admission['policy'],
        'TERMINAL_READ_POLICY_CHANGED',
    )
    _contracts(session.bridge)
    return admission, value


def _validate_terminal_group(session, client, admission, value, rows):
    require(
        len(rows) == 5 and [pin(r) for r in rows] == value['native_receipts'],
        'TERMINAL_RECEIPTS_CHANGED',
    )
    policy_hash = validate_policy_grant(admission['policy'], mutation=False)
    for row, op in zip(rows, _operations(), strict=True):
        r = row['receipt']
        binding = session.bridge.bindings[op['capability_id']]
        require(
            row['command']['operation'] == op
            and r['job_id'] == value['job_id']
            and r['step_id'] == op['capability_id']
            and row['policy_hash'] == policy_hash
            and r['document_id'] == admission['document_id']
            and r['document_generation'] == admission['generation']
            and r['broker_id'] == client.broker_id
            and r['epoch'] == client.epoch,
            'TERMINAL_RECEIPT_SCOPE_MISMATCH',
        )
        require(
            r['config_sha256'] == session.bridge.config_sha256
            and r['contract_sha256'] == binding['contract_sha256'],
            'TERMINAL_INSTALLED_CONTRACT_CHANGED',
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
            'TERMINAL_READ_NOT_VERIFIED',
        )
    comparison = _compare(
        [returned(r['receipt']['operation_result']) for r in rows],
        admission['restoration'],
        admission['expected_snapshot'],
        session.instance,
        admission['document_id'],
    )
    require(comparison == value['comparison'], 'TERMINAL_COMPARISON_CHANGED')


def terminal_history_context(*, session, client, ownership, terminal_ref, require_fresh=True):
    """Full two-group authentication; expiry is ignored only for historical chain links."""
    admission, value = _load_terminal_record(session, client, ownership, terminal_ref)
    previous_id = None
    if admission.get('previous_terminal_ref') is not None:
        prior, prior_value = _load_terminal_record(
            session, client, ownership, admission['previous_terminal_ref']
        )
        require(
            prior.get('previous_terminal_ref') is None and admission.get('chain_ordinal') == 2,
            'TERMINAL_CHAIN_LIMIT_TWO',
        )
        previous_id = prior_value['job_id']
        require(previous_id != value['job_id'], 'TERMINAL_CHAIN_JOB_REUSED')
    hc = _TerminalHistory(_TOKEN, value['job_id'], previous_id)
    rows = _terminal_rows(client, ownership, admission, hc, session=session)
    _validate_terminal_group(session, client, admission, value, rows)
    if require_fresh:
        envelope = loads(Path(terminal_ref['path']).read_bytes())
        require(
            0 <= time.time() - envelope['recorded_at'] <= TERMINAL_MAX_AGE_SECONDS,
            'TERMINAL_FRESHNESS_EXPIRED',
        )
    return hc, admission, value


def verify_terminal_inspection(*, session, client, ownership, terminal_ref):
    hc, admission, value = terminal_history_context(
        session=session, client=client, ownership=ownership, terminal_ref=terminal_ref
    )
    restoration = _verify_source(session, client, ownership, admission['verification_inputs'], hc)
    require(
        _verified_status(restoration)
        and restoration['native_receipts'][: len(admission['native_receipts_before'])]
        == admission['native_receipts_before'],
        'TERMINAL_RESTORATION_LINK_CHANGED',
    )
    recorded_at = loads(Path(terminal_ref['path']).read_bytes())['recorded_at']
    require(
        0 <= time.time() - recorded_at <= TERMINAL_MAX_AGE_SECONDS, 'TERMINAL_FRESHNESS_EXPIRED'
    )
    return _ValidatedTerminalAdmission(
        _TOKEN,
        history_context=hc,
        restoration=restoration,
        terminal_ref=terminal_ref,
        value=value,
        verification_inputs=admission['verification_inputs'],
        expires_at=recorded_at + TERMINAL_MAX_AGE_SECONDS,
    )


def produce_terminal_inspection(*, session, client, ownership, verification_inputs):
    return _produce_terminal_inspection(
        session=session, client=client, ownership=ownership, verification_inputs=verification_inputs
    )


def refresh_terminal_inspection(
    *, session, client, ownership, verification_inputs, previous_terminal_ref
):
    """One explicit fresh five-read group, retaining/revalidating the previous completed group.

    No service ensure/autostart and no automatic retry. A third group is always refused.
    """
    return _produce_terminal_inspection(
        session=session,
        client=client,
        ownership=ownership,
        verification_inputs=verification_inputs,
        previous_terminal_ref=previous_terminal_ref,
    )


def inspect_registered_restoration_for_close(
    *, session, client, ownership, registered_verification_ref, previous_terminal_ref=None
):
    """Registered-success baseline; no synthetic legacy cancellation/final-phase fields."""
    return _produce_terminal_inspection(
        session=session,
        client=client,
        ownership=ownership,
        verification_inputs={'registered_verification_ref': registered_verification_ref},
        previous_terminal_ref=previous_terminal_ref,
    )


def inspect_saved_artifact_for_close(
    *, session, client, ownership, saved_artifact_ref, previous_terminal_ref=None
):
    """Fresh exact-five observation of an authenticated saved/raw-imported owned artifact."""
    return _produce_terminal_inspection(
        session=session,
        client=client,
        ownership=ownership,
        verification_inputs={'saved_artifact_ref': saved_artifact_ref},
        previous_terminal_ref=previous_terminal_ref,
    )


def inspect_preserved_prefix_for_close(
    *, session, client, ownership, preserved_prefix_ref, previous_terminal_ref=None
):
    """Fresh read-only terminal proof for genuinely preserved-then-restored original observables."""
    return _produce_terminal_inspection(
        session=session,
        client=client,
        ownership=ownership,
        verification_inputs={'preserved_prefix_ref': preserved_prefix_ref},
        previous_terminal_ref=previous_terminal_ref,
    )
