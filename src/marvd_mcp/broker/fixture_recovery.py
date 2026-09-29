"""One-shot recovery of an empty owned fixture after one synchronous ReplaceFabric.

New authority is issued now, never backfilled. Original jobs/receipts/trust are retained.
The native slot may settle from authenticated completion; semantic effect stays unknown.
"""

import hashlib
import json
import time
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from ..fabric_checkpoint import FabricCatalogCheckpoint, returned
from ..shared.codec import NativeCodec, digest, loads, verify
from .checkpoint_authority import (
    authenticated_history,
    checkpoint_row,
    persist_envelope,
    pin,
    require,
    validate_catalog,
)

READS = {
    'workflow.scene_info',
    'workflow.runtime_manifest',
    'workflow.list_patterns',
    'workflow.list_fabrics',
    'api.fabric_api.GetFabricInfo',
}
FILES = {'workflow.checkpoint', 'api.fabric_api.ExportZFabW'}
REPLACE = 'api.fabric_api.ReplaceFabric'


def _cold_start_prefix(history, checkpoint, job_id):
    """Admit only the authenticated runtime_manifest -> scene_info gen0 prebinding pair.

    The runtime catalog contributes process capabilities only. Document expectations
    come from subsequent checkpoint-bound reads, correlated with the prefix scene read.
    """
    own = [r for r in history if r['receipt']['job_id'] == job_id]
    bound = (checkpoint['receipt']['document_id'], checkpoint['receipt']['document_generation'])

    def scope(row):
        return (row['receipt']['document_id'], row['receipt']['document_generation'])

    if all(scope(row) == bound for row in own):
        return None
    require(len(own) >= 3 and bound[1] == 1, 'RECOVERY_COLD_PREFIX_SHAPE_INVALID')
    prefix = own[:2]
    ephemeral = scope(prefix[0])
    require(
        ephemeral[0] != bound[0]
        and type(ephemeral[1]) is int
        and ephemeral[1] == 0
        and scope(prefix[1]) == ephemeral
        and all(scope(row) == bound for row in own[2:]),
        'RECOVERY_COLD_PREFIX_DOCUMENT_SEQUENCE_INVALID',
    )
    expected = ('workflow.runtime_manifest', 'workflow.scene_info')

    def publisher(row):
        return (
            row['receipt']['broker_id'],
            row['receipt']['epoch'],
            row['command']['session_id'],
        )

    require(
        all(publisher(row) == publisher(checkpoint) for row in own),
        'RECOVERY_COLD_PREFIX_PUBLISHER_CHANGED',
    )
    for row, capability in zip(prefix, expected, strict=True):
        op = row['command']['operation']
        r = row['receipt']
        require(
            op
            == {
                'kind': 'workflow',
                'capability_id': capability,
                'module': None,
                'function': None,
                'workflow': capability.removeprefix('workflow.'),
                'args': [],
                'kwargs': {},
            },
            'RECOVERY_COLD_PREFIX_OPERATION_INVALID',
        )
        require(
            r['native_entry_state'] == 'returned'
            and r['return_kind'] == 'synchronous'
            and r['transport_state'] == 'responded'
            and r['api_outcome'] == 'success'
            and r['effect_state'] == 'none'
            and r['postcondition_state'] == 'not_applicable'
            and r['operation_result']['native_started'] is True
            and r['artifacts'] == []
            and r['operation_result']['artifacts'] == [],
            'RECOVERY_COLD_PREFIX_NOT_READ_ONLY_RETURN',
        )
    subsequent = own[2 : own.index(checkpoint)]
    scene = next(
        (
            row
            for row in subsequent
            if row['command']['operation']['capability_id'] == 'workflow.scene_info'
        ),
        None,
    )
    require(
        scene is not None
        and all(
            row['command']['operation']['capability_id'] in READS
            for row in subsequent[: subsequent.index(scene) + 1]
        ),
        'RECOVERY_COLD_PREFIX_BOUND_SCENE_REQUIRED',
    )
    # Exact native scene fields, including path/counts, not path-only or metadata correlation.
    first_scene = returned(prefix[1]['receipt']['operation_result'])
    bound_scene = returned(scene['receipt']['operation_result'])
    require(
        isinstance(first_scene, dict)
        and first_scene
        and digest(first_scene) == digest(bound_scene),
        'RECOVERY_COLD_PREFIX_SCENE_MISMATCH',
    )
    return {
        'kind': 'authenticated_cold_start_read_prefix',
        'ephemeral_document_id': ephemeral[0],
        'ephemeral_generation': 0,
        'bound_document_id': bound[0],
        'bound_generation': bound[1],
        'receipts': [pin(row) for row in prefix],
        'bound_scene_ref': pin(scene),
        'scene_sha256': digest(bound_scene),
        'runtime_manifest_scope': 'process_catalog_only',
    }


def _prepare_fixture_recovery(
    *,
    session,
    client,
    ownership,
    original_job_id,
    checkpoint_request_id,
    catalog_path=None,
    registration=None,
    raw_checkpoint_only=False,
    _resume=None,
):
    """Read/authenticate only. Caller holds InstanceGuard before any later state transition."""
    from ..shared.bootstrap import observe_process_identity, verify_bundle
    from ..shared.config_codec import compute_config_digest, load_bridge_config, read_secret
    from ..shared.fence import physical_instance_key
    from .ownership import validate_policy_grant
    from .worker import JobWorker

    bridge = session.bridge
    instance = session.instance
    require(
        client.paths.instance == instance
        and Path(client.authority_root).resolve() == ownership.store.root.resolve()
        and Path(client.execution.database.path).resolve()
        == (bridge.root / 'state-v3.sqlite3').resolve(),
        'RECOVERY_ROOT_SCOPE_MISMATCH',
    )
    config = load_bridge_config(bridge.deployment['sidecar_path'])
    require(
        read_secret(config) == client.secret == bridge.secret
        and compute_config_digest(config) == bridge.config_sha256,
        'RECOVERY_ORIGINAL_CONFIG_REQUIRED',
    )
    verify_bundle(bridge.bundle_root, bridge.deployment['bundle_id'])
    require(
        loads((bridge.bundle_root / 'native_bindings.json').read_bytes()) == bridge.bindings,
        'RECOVERY_BINDINGS_CHANGED',
    )
    observed = observe_process_identity(instance.pid)
    require(
        all(
            observed[k] == instance.to_dict()[k]
            for k in ('pid', 'process_created_at', 'executable_identity')
        ),
        'RECOVERY_PROCESS_CHANGED',
    )
    require(
        _resume is None or type(_resume) in (_ValidatedRawResume, _ValidatedFinalRaw),
        'RECOVERY_RESUME_CONTEXT_INVALID',
    )
    history = authenticated_history(client) if _resume is None else _resume.history
    cp, path, sha = checkpoint_row(history, checkpoint_request_id)
    require(
        path.parent == (bridge.root / 'checkpoints').resolve()
        and cp['receipt']['job_id'] == original_job_id,
        'RECOVERY_CHECKPOINT_SCOPE_MISMATCH',
    )
    cold_prefix = _cold_start_prefix(history, cp, original_job_id)
    cold_ids = {r['request_id'] for r in cold_prefix['receipts']} if cold_prefix else set()
    original = ownership.store.status(original_job_id)
    require(
        original['kind'] == 'qualification.fixture' and original['state'] in {'unknown', 'failed'},
        'RECOVERY_ORIGINAL_JOB_INVALID',
    )
    policy = JobWorker(ownership.store)._resolve_policy(
        original_job_id, original['kind'], original['request']
    )
    if isinstance(policy, Exception):
        raise policy
    policy = policy.as_dict()
    grant_hash = validate_policy_grant(policy)
    require(policy['mutation'] is True and policy['fixture_ref'], 'RECOVERY_OWNED_POLICY_REQUIRED')
    with ownership.store.connect() as db:
        jobs = db.execute('SELECT id,kind,state FROM jobs').fetchall()
        require(
            all(r['state'] in {'completed', 'failed', 'unknown'} for r in jobs),
            'RECOVERY_JOBS_NOT_QUIESCENT',
        )
        require(
            {r['id'] for r in jobs}
            == {r['receipt']['job_id'] for r in history}
            | (_resume.failed_job_ids if _resume else set()),
            'RECOVERY_UNBOUND_JOB',
        )
        document = db.execute(
            'SELECT * FROM document_sessions WHERE document_id=?', (cp['receipt']['document_id'],)
        ).fetchone()
        require(
            document is not None
            and document['generation'] == cp['receipt']['document_generation']
            and document['instance_process_key'] == physical_instance_key(instance)
            and document['plugin_nonce'] == instance.plugin_session_nonce
            and document['confirmed'] == 1,
            'RECOVERY_DOCUMENT_GENERATION_CHANGED',
        )
    owner = ownership.state(instance.key)
    require(
        owner['broker_instance_id'] == client.broker_id
        and owner['leadership_epoch'] == client.epoch
        and owner['native_state'] == ('idle' if _resume else 'unknown')
        and owner['workflow_job_id'] is None,
        'RECOVERY_CURRENT_OWNER_INVALID',
    )
    with bridge.database.connection() as db:
        require(
            db.execute('SELECT COUNT(*) FROM writers').fetchone()[0] == 0, 'RECOVERY_WRITER_PRESENT'
        )
    mutations = []
    for row in history:
        r = row['receipt']
        op = row['command']['operation']
        cap = op['capability_id']
        binding = bridge.bindings.get(cap, {})
        require(
            r['config_sha256'] == bridge.config_sha256
            and r['contract_sha256'] == binding.get('contract_sha256')
            and all(op[k] == binding.get(k) for k in ('kind', 'module', 'function', 'workflow')),
            'RECOVERY_CONTRACT_MISMATCH',
        )
        require(
            r['return_kind'] == 'synchronous'
            and r['native_entry_state'] == 'returned'
            and r['transport_state'] == 'responded'
            and r['api_outcome'] == 'success'
            and r['operation_result']['native_started'] is True,
            'RECOVERY_NATIVE_ENTRY_NOT_FINISHED',
        )
        if r['job_id'] == original_job_id:
            require(
                row['policy_hash'] == grant_hash
                and (
                    r['request_id'] in cold_ids
                    or r['document_id'] == cp['receipt']['document_id']
                    and r['document_generation'] == cp['receipt']['document_generation']
                ),
                'RECOVERY_ORIGINAL_SCOPE_CHANGED',
            )
        if cap == REPLACE:
            require(
                binding.get('signature') == 'ReplaceFabric(arg0: int, arg1: str) -> bool'
                and binding.get('return_rule') == 'BooleanSuccess'
                and binding.get('effects') == ['scene_write']
                and binding.get('required_postconditions') == []
                and r['effect_state'] == 'unknown'
                and r['postcondition_state'] == 'not_applicable'
                and NativeCodec().decode(r['operation_result']['result']) is True
                and op['args'][0] == 0
                and type(op['args'][0]) is int
                and len(op['args']) == 2
                and r['artifacts'] == []
                and r['job_id'] == original_job_id,
                'RECOVERY_REPLACE_CONTRACT_NOT_SUPPORTED',
            )
            mutations.append(row)
        else:
            require(
                cap in READS | FILES
                and (
                    binding.get('effects') == ['scene_read']
                    if cap in READS
                    else set(binding.get('effects', [])) == {'scene_read', 'file_write'}
                ),
                'RECOVERY_OTHER_MUTATION',
            )
            require(
                r['effect_state'] in {'none', 'applied'}
                and r['postcondition_state'] in {'passed', 'not_applicable'},
                'RECOVERY_PRIOR_UNKNOWN',
            )
    require(
        len(mutations) == 1
        and history[-1] is mutations[0]
        and history.index(cp) < history.index(mutations[0]),
        'RECOVERY_MUTATION_HISTORY_NOT_BOUNDED',
    )
    last = mutations[0]['receipt']
    require(
        last['broker_id'] == client.broker_id and last['epoch'] == client.epoch,
        'RECOVERY_LAST_PUBLISHER_MISMATCH',
    )
    unknown = [
        e
        for e in ownership.events(instance.key)
        if e['kind'] in {'native_unknown', 'native_end'}
        and (e['kind'] == 'native_unknown' or (e.get('detail') or {}).get('outcome') == 'unknown')
    ]
    require(
        unknown
        and all(
            (e.get('detail') or {}).get('evidence', {}).get('request_id') == last['request_id']
            for e in unknown
        ),
        'RECOVERY_UNBOUND_UNKNOWN_EVENT',
    )
    catalog = None
    if not raw_checkpoint_only:
        catalog = loads(Path(catalog_path).read_bytes())
        durable = None
        if registration is not None:
            raw = Path(registration['path']).read_bytes()
            require(
                hashlib.sha256(raw).hexdigest() == registration['sha256'],
                'RECOVERY_REGISTRATION_HASH_CHANGED',
            )
            envelope = loads(raw)
            require(
                verify(envelope, client.secret)
                and envelope['kind'] == 'fixture_checkpoint_registered_before_mutation',
                'RECOVERY_REGISTRATION_SIGNATURE_INVALID',
            )
            durable = envelope['value']
            require(
                envelope['recorded_at'] < mutations[0]['created_at']
                and durable['instance'] == instance.to_dict()
                and durable['config_sha256'] == bridge.config_sha256
                and durable['bundle_id'] == bridge.deployment['bundle_id']
                and durable['job_context']['job_id'] == original_job_id
                and durable['document_generation'] == cp['receipt']['document_generation'],
                'RECOVERY_REGISTRATION_SCOPE_CHANGED',
            )
            pins = {r['request_id']: r for r in durable['original_receipts']}
            require(
                all(
                    pins.get(r['receipt']['request_id']) == pin(r)
                    for r in history[: history.index(cp) + 1]
                ),
                'RECOVERY_REGISTRATION_HISTORY_CHANGED',
            )
            require(durable['checkpoint']['fabric_catalog'] == catalog, 'RECOVERY_CATALOG_CHANGED')
        validate_catalog(catalog, history, cp, durable=durable is not None)
        FabricCatalogCheckpoint(session).validate(catalog)
    own_prior = [
        r for r in history[: history.index(cp)] if r['receipt']['job_id'] == original_job_id
    ]
    prior = [r for r in own_prior if r['receipt']['request_id'] not in cold_ids]

    def read(name):
        # Only runtime process metadata may come from an ephemeral prefix.
        source = own_prior if name == 'runtime_manifest' else prior
        return returned(
            next(
                r['receipt']['operation_result']
                for r in reversed(source)
                if r['command']['operation']['capability_id'] == 'workflow.' + name
            )
        )

    require(read('list_patterns') == [], 'RECOVERY_ONLY_EMPTY_FIXTURE_SUPPORTED')
    from ..contracts import runtime_fingerprint
    from ..scene import collect_snapshot

    snapshot = collect_snapshot(
        document_id=cp['receipt']['document_id'],
        instance=instance.to_dict(),
        runtime_fingerprint=runtime_fingerprint(read('runtime_manifest')),
        read=read,
        observed_at='authenticated_history',
        source=session,
    ).value
    expected_raw = None
    if raw_checkpoint_only:
        own_prior = [r for r in prior if r['receipt']['job_id'] == original_job_id]
        require(
            len(snapshot['fabrics']) == 1 and snapshot['fabrics'][0]['index'] == 0,
            'RAW_RECOVERY_ORIGINAL_DEFAULT_FABRIC_REQUIRED',
        )
        infos = [
            r
            for r in own_prior
            if r['command']['operation']['capability_id'] == 'api.fabric_api.GetFabricInfo'
            and r['command']['operation']['args'] == [0]
            and r['command']['operation']['kwargs'] == {}
        ]
        scenes = [
            r
            for r in own_prior
            if r['command']['operation']['capability_id'] == 'workflow.scene_info'
        ]
        require(infos and scenes, 'RAW_RECOVERY_SIGNED_OBSERVATIONS_REQUIRED')
        from ..fabric_checkpoint import material_properties

        info = returned(infos[-1]['receipt']['operation_result'])
        expected_raw = {
            'fabric_information': info,
            'fabric_properties': material_properties(info),
            'scene': returned(scenes[-1]['receipt']['operation_result']),
            'information_ref': pin(infos[-1]),
            'scene_ref': pin(scenes[-1]),
            'supplemental_assets': 'not_read_or_used',
        }
    checkpoint = {
        'valid': True,
        'path': str(path),
        'sha256': sha,
        'instance': instance.to_dict(),
        'document_id': cp['receipt']['document_id'],
        'snapshot': snapshot,
        'fabric_catalog': catalog,
        'fixture_ref': policy['fixture_ref'],
    }
    return {
        'checkpoint': checkpoint,
        'policy': policy,
        'generation': cp['receipt']['document_generation'],
        'original_job_id': original_job_id,
        'receipts': [pin(r) for r in history],
        'last_request_id': last['request_id'],
        **({'cold_start_prefix': cold_prefix} if cold_prefix else {}),
        **({'resume_host_control': _resume.control_proof} if _resume else {}),
        **({'raw_checkpoint_only': expected_raw} if raw_checkpoint_only else {}),
    }


def _recover_fixture_checkpoint(
    *,
    session,
    client,
    ownership,
    original_job_id,
    checkpoint_request_id,
    catalog_path=None,
    registration=None,
    raw_checkpoint_only=False,
    _resume_ref=None,
    _final_input=None,
):
    """Broker-only one-shot API.

    No caller callback, no source/plugin hotpatch, no old outcome rewrite.

    The instance guard protects admission and execution settlement; a writer and workflow
    reservation then protect restore. The guard must be released for the native dispatcher.
    """
    from ..native_runtime import NativeSession
    from ..scene.restoration import compare_restored_snapshot
    from ..shared.fence import InstanceGuard
    from .worker import issue_job_restore_grant

    require(isinstance(session, NativeSession), 'RECOVERY_NATIVE_SESSION_REQUIRED')
    guard = InstanceGuard.for_instance(session.instance.to_dict(), timeout_ms=0)
    require(guard.acquire().acquired, 'RECOVERY_NATIVE_GUARD_BUSY')
    stack = ExitStack()
    job_id = None
    previous_grant = session.bridge.restore_grant
    started_at = time.time()
    try:
        resume = (
            _validate_raw_resume(
                session=session,
                client=client,
                ownership=ownership,
                cancellation_ref=_resume_ref,
                original_job_id=original_job_id,
                checkpoint_request_id=checkpoint_request_id,
            )
            if _resume_ref is not None
            else None
        )
        if _final_input is not None:
            require(resume is None, 'FINAL_PHASE_NOT_GENERIC_RESUME')
            resume = _validate_final_raw(
                session=session,
                client=client,
                ownership=ownership,
                original_job_id=original_job_id,
                checkpoint_request_id=checkpoint_request_id,
                **_final_input,
            )
        require(resume is None or raw_checkpoint_only, 'RAW_RESUME_ONLY')
        proof = _prepare_fixture_recovery(
            session=session,
            client=client,
            ownership=ownership,
            original_job_id=original_job_id,
            checkpoint_request_id=checkpoint_request_id,
            catalog_path=catalog_path,
            registration=registration,
            raw_checkpoint_only=raw_checkpoint_only,
            _resume=resume,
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
                'RECOVERY_JOB_RACE',
            )
            if type(resume) is _ValidatedFinalRaw:
                require(
                    db.execute(
                        "SELECT COUNT(*) FROM ownership_events WHERE "
                        "kind='raw_checkpoint_final_started'"
                    ).fetchone()[0]
                    == 0
                    and db.execute(
                        "SELECT COUNT(*) FROM jobs WHERE kind='recovery.fixture_checkpoint'"
                    ).fetchone()[0]
                    == 2,
                    'FINAL_LEGACY_EXECUTION_LIMIT_REACHED',
                )
            if resume:
                prior_resumes = db.execute(
                    'SELECT detail_json FROM ownership_events WHERE kind=?', (resume.event_kind,)
                ).fetchall()
                require(
                    not any(
                        loads(r[0])['cancellation_ref'] == resume.cancellation_ref
                        for r in prior_resumes
                    ),
                    'RAW_RESUME_ALREADY_ATTEMPTED',
                )
            db.execute(
                "INSERT INTO jobs(id,kind,request_json,state,created_at,updated_at) "
                "VALUES(?,?,?,'running',?,?)",
                (
                    job_id,
                    'recovery.fixture_checkpoint',
                    json.dumps(
                        {
                            'original_job_id': original_job_id,
                            'checkpoint_request_id': checkpoint_request_id,
                            **(
                                {'phase': resume.phase, 'cancellation_ref': resume.cancellation_ref}
                                if resume
                                else {}
                            ),
                        }
                    ),
                    now,
                    now,
                ),
            )
            require(
                db.execute(
                    "UPDATE ownership SET native_state='idle',native_job_id=NULL,"
                    "native_step_id=NULL,workflow_job_id=? WHERE instance_key=? AND "
                    "native_state=? AND workflow_job_id IS NULL",
                    (job_id, session.instance.key, 'idle' if resume else 'unknown'),
                ).rowcount
                == 1,
                'RECOVERY_OWNERSHIP_CHANGED',
            )
            if resume:
                ownership._event(
                    db,
                    session.instance.key,
                    resume.event_kind,
                    {
                        'new_job_id': job_id,
                        'cancellation_ref': resume.cancellation_ref,
                        'proof': proof,
                    },
                )
            else:
                ownership._event(
                    db,
                    session.instance.key,
                    'synchronous_entry_completed_for_checkpoint_restore',
                    proof,
                )
            db.execute('COMMIT')
        binding = {
            'job_id': job_id,
            'broker_instance_id': client.broker_id,
            'broker_epoch': client.epoch,
            'policy_grant': proof['policy'],
        }
        stack.enter_context(session.bridge.job(binding))
        guard.release()
        # New readback before import verifies current document binding; never assign it from JSON.
        current = session.inspect().value
        cp = proof['checkpoint']
        require(
            current['patterns'] == []
            and len(current['fabrics']) == 1
            and current['fabrics'][0]['index'] == 0,
            'RECOVERY_SCENE_OUTSIDE_ORIGINAL_EMPTY_FIXTURE',
        )
        from ..fabric_checkpoint import operation

        before_info = session.call(operation('GetFabricInfo', [0]))
        returned(before_info)
        pre_restore = persist_envelope(
            ownership.store.root / 'fixture-recovery',
            'authorized_recovery_read_before_restore',
            {
                'snapshot': current,
                'fabric_information_receipt': before_info,
                'original_proof': proof,
                'semantic_replace_outcome': 'unknown',
                'scope': 'catalog_and_GetFabricInfo_only_no_hidden_physical_or_texture',
            },
            client.secret,
        )
        require(
            current['document_id'] == cp['document_id']
            and session.document_generation == proof['generation'],
            'RECOVERY_CURRENT_DOCUMENT_CHANGED',
        )
        record = {
            'checkpoint': cp,
            'snapshot': current,
            'approval_scope': session.approval_scope(
                {'plan_sha256': digest(cp), 'output_path': None}, current
            ),
        }
        session.bridge.restore_grant = issue_job_restore_grant(
            record, binding=binding, bridge=session.bridge
        )
        authority = persist_envelope(
            ownership.store.root / 'fixture-recovery',
            'new_fixture_restore_authority',
            {'proof': proof, 'grant': session.bridge.restore_grant, 'new_job_id': job_id},
            client.secret,
        )
        session.authorize_restore(record)
        restored = session.restore(cp)
        require(restored.get('valid') is True, 'RECOVERY_RESTORE_UNVERIFIED')
        after = session.inspect().value
        raw_comparison = None
        if raw_checkpoint_only:
            # Raw reopen has no catalog supplement. Do not repair missing/default/extra entries.
            actual_scene = session.read('scene_info')
            actual_info = None
            if len(after['fabrics']) == 1 and after['fabrics'][0]['index'] == 0:
                actual_info = session.call(operation('GetFabricInfo', [0]))
            from ..fabric_checkpoint import material_properties

            expected_raw = proof['raw_checkpoint_only']

            # Save/reopen necessarily changes the path. Verify that path separately below;
            # all other observed scene fields and all exposed material properties stay exact.
            def scene_fields(value):
                return {k: v for k, v in value.items() if k != 'project_path'}

            raw_comparison = {
                'scene_matches': scene_fields(actual_scene) == scene_fields(expected_raw['scene']),
                'checkpoint_path_matches': isinstance(actual_scene.get('project_path'), str)
                and Path(actual_scene['project_path']).resolve() == Path(cp['path']).resolve(),
                'fabric_properties_match': actual_info is not None
                and material_properties(returned(actual_info)) == expected_raw['fabric_properties'],
                'actual_scene': actual_scene,
                'actual_information_receipt': actual_info,
                'supplemental_assets': 'not_read_or_used',
            }
            mapping = (
                {0: 0} if len(after['fabrics']) == 1 and after['fabrics'][0]['index'] == 0 else {}
            )
        else:
            mapping = {int(k): v for k, v in restored['fabric_catalog']['index_map'].items()}
        # Legacy reconstruction has no host document-observation bookkeeping. Compare
        # all native snapshot fields; document/instance/generation are checked separately.
        require(
            after['document_id'] == cp['document_id']
            and after['instance'] == cp['instance']
            and session.document_generation == proof['generation'] + 1,
            'RECOVERY_RESTORED_DOCUMENT_MISMATCH',
        )
        comparison = compare_restored_snapshot(
            cp['snapshot'],
            {k: v for k, v in after.items() if k not in {'document_observation', 'expected_state'}},
            mapping,
        )
        readback_ref = persist_envelope(
            ownership.store.root / 'fixture-recovery',
            'fixture_restore_readback',
            {
                'restored': restored,
                'after': after,
                'comparison': comparison,
                'raw_comparison': raw_comparison,
            },
            client.secret,
        )
        require(comparison['matches'] is True, 'RECOVERY_RESTORED_SCENE_MISMATCH')
        if raw_checkpoint_only:
            require(
                all(
                    raw_comparison[k] is True
                    for k in ('scene_matches', 'checkpoint_path_matches', 'fabric_properties_match')
                ),
                'RAW_RECOVERY_OBSERVATION_MISMATCH',
            )
        # Authenticate the new native receipts as well. Preserve the historical unknown result.
        history = (
            authenticated_history(client)
            if resume is None
            else _final_history(client, resume.first_control, resume.control, new_job_id=job_id)[0]
            if type(resume) is _ValidatedFinalRaw
            else _resume_history(client, resume.control, new_job_id=job_id)[0]
        )
        require(
            [pin(r) for r in history[: len(proof['receipts'])]] == proof['receipts'],
            'RECOVERY_ORIGINAL_HISTORY_CHANGED',
        )
        new = [r for r in history if r['receipt']['job_id'] == job_id]
        require(
            new
            and all(
                r['receipt']['native_entry_state'] == 'returned'
                and r['receipt']['return_kind'] == 'synchronous'
                and r['receipt']['api_outcome'] == 'success'
                and r['receipt']['effect_state'] in {'none', 'applied'}
                and r['receipt']['postcondition_state'] in {'passed', 'not_applicable'}
                for r in new
            ),
            'RECOVERY_NEW_RECEIPTS_UNVERIFIED',
        )
        result = {
            'status': 'restored',
            'recovery_scope': 'raw_checkpoint_only'
            if raw_checkpoint_only
            else 'checkpoint_with_catalog',
            'raw_comparison': raw_comparison,
            **({'resume_host_control': resume.control_proof} if resume else {}),
            'restored_new_state': after,
            'comparison': comparison,
            'restore': restored,
            'authority_ref': authority,
            'pre_restore_ref': pre_restore,
            'readback_ref': readback_ref,
            'original_job_preserved': original_job_id,
            'new_receipts': [pin(r) for r in new],
            'document_trust_unchanged': True,
            'observation_scope': 'catalog_and_GetFabricInfo_only_no_hidden_physical_or_texture',
            'recovery_code': {
                Path(p).name: hashlib.sha256(Path(p).read_bytes()).hexdigest()
                for p in (
                    __file__,
                    __import__('marvd_mcp.broker.checkpoint_authority', fromlist=['']).__file__,
                )
            },
        }
        result['evidence_ref'] = persist_envelope(
            ownership.store.root / 'fixture-recovery',
            'verified_fixture_restoration',
            result,
            client.secret,
        )
        ownership.store.transition(job_id, 'completed', result=result)
        ownership.record_resolution(
            session.instance.key, 'fixture_checkpoint_restored', detail=result
        )
        return result
    except Exception as error:
        if job_id is not None:
            diagnostic = {}
            try:
                diagnostic['failure_diagnostic_ref'] = record_recovery_failure_diagnostic(
                    session=session,
                    client=client,
                    ownership=ownership,
                    recovery_job_id=job_id,
                    error=error,
                    started_at=started_at,
                )
            except Exception as diagnostic_error:
                diagnostic['failure_diagnostic_error'] = type(diagnostic_error).__name__
            ownership.store.transition(
                job_id,
                'unknown',
                result={
                    'reason_code': str(error),
                    'original_job_preserved': original_job_id,
                    **diagnostic,
                },
            )
        raise
    finally:
        if guard.held:
            guard.release()
        session.bridge.restore_grant = previous_grant
        stack.close()
        if job_id is not None:
            ownership.release_workflow(session.instance.key, job_id)


def prepare_fixture_recovery(
    *,
    session,
    client,
    ownership,
    original_job_id,
    checkpoint_request_id,
    catalog_path,
    registration=None,
):
    return _prepare_fixture_recovery(
        session=session,
        client=client,
        ownership=ownership,
        original_job_id=original_job_id,
        checkpoint_request_id=checkpoint_request_id,
        catalog_path=catalog_path,
        registration=registration,
    )


def recover_fixture_checkpoint(
    *,
    session,
    client,
    ownership,
    original_job_id,
    checkpoint_request_id,
    catalog_path,
    registration=None,
):
    return _recover_fixture_checkpoint(
        session=session,
        client=client,
        ownership=ownership,
        original_job_id=original_job_id,
        checkpoint_request_id=checkpoint_request_id,
        catalog_path=catalog_path,
        registration=registration,
    )


def prepare_raw_fixture_recovery(
    *, session, client, ownership, original_job_id, checkpoint_request_id
):
    """Same strict history admission, but no capture JSON/zfab input or supplemental authority."""
    return _prepare_fixture_recovery(
        session=session,
        client=client,
        ownership=ownership,
        original_job_id=original_job_id,
        checkpoint_request_id=checkpoint_request_id,
        raw_checkpoint_only=True,
    )


def recover_raw_fixture_checkpoint(
    *, session, client, ownership, original_job_id, checkpoint_request_id
):
    """Import only the signed ZPRJ.

    Missing/different fabric after reopen is failure, never repair.
    """
    return _recover_fixture_checkpoint(
        session=session,
        client=client,
        ownership=ownership,
        original_job_id=original_job_id,
        checkpoint_request_id=checkpoint_request_id,
        raw_checkpoint_only=True,
    )


def record_recovery_failure_diagnostic(
    *, session, client, ownership, recovery_job_id, error, started_at
):
    """Capture available failure context, never native-work or cancellation authority."""
    with session.bridge.database.connection() as db:
        row = db.execute(
            'SELECT request_id,created_at,state,command_sha256,permit_id FROM commands_v4 '
            'WHERE job_id=? ORDER BY rowid DESC LIMIT 1',
            (recovery_job_id,),
        ).fetchone()
        command = dict(row) if row is not None else None
    since = command['created_at'] if command else started_at
    wake = getattr(session, 'wake_evidence', None)
    value = {
        'authoritative': False,
        'evidence_origin': 'host_failure_diagnostic',
        'not_native_receipt': True,
        'not_no_entry_proof': True,
        'not_retry_authority': True,
        'recovery_job_id': recovery_job_id,
        'error_type': type(error).__name__,
        'reason_code': str(error),
        'last_command': command,
        'wake_evidence': wake,
        'wake_matches_last_request': bool(
            command and isinstance(wake, dict) and wake.get('request_id') == command['request_id']
        ),
        'kernel_fault': session._kernel_fault(since=since),
        'transport_meta': getattr(error, 'transport_meta', None),
        'transport_meta_limit': (
            'Returned operation result is unavailable after NativeSession.read raises; no '
            'reconstruction.'
        ),
        'original_jobs_and_receipts_unchanged': True,
    }
    return persist_envelope(
        ownership.store.root / 'fixture-recovery',
        'nonauthoritative_recovery_failure',
        value,
        client.secret,
    )


def _cancel_expired_recovery_read(
    *, session, client, ownership, recovery_job_id, request_id, _first_cancellation_ref=None
):
    """One host cancellation, not a receipt or recovery retry. No automatic resume.

    The kernel's SAME InstanceGuard plus exact signed command/permit and an issued->revoked
    CAS exclude entry; absence of a marker alone never establishes no-entry.
    """
    import sqlite3

    from ..shared.bootstrap import observe_process_identity, verify_bundle
    from ..shared.command_v4 import parse_command
    from ..shared.config_codec import compute_config_digest, load_bridge_config, read_secret
    from ..shared.fence import InstanceGuard
    from ..shared.protocol import timestamp
    from .no_entry_settlement import _authenticated_stored

    instance = session.instance
    bridge = session.bridge
    require(
        client.paths.instance == instance
        and Path(client.execution.database.path).resolve()
        == (bridge.root / 'state-v3.sqlite3').resolve()
        and Path(client.authority_root).resolve() == ownership.store.root.resolve(),
        'CANCEL_RECOVERY_ROOT_MISMATCH',
    )
    config = load_bridge_config(bridge.deployment['sidecar_path'])
    require(
        read_secret(config) == client.secret == bridge.secret
        and compute_config_digest(config) == bridge.config_sha256,
        'CANCEL_ORIGINAL_CONFIG_REQUIRED',
    )
    verify_bundle(bridge.bundle_root, bridge.deployment['bundle_id'])
    require(
        loads((bridge.bundle_root / 'native_bindings.json').read_bytes()) == bridge.bindings,
        'CANCEL_BINDINGS_CHANGED',
    )
    guard = InstanceGuard.for_instance(instance.to_dict(), timeout_ms=0)
    acquired = guard.acquire()
    require(acquired.acquired, 'CANCEL_NATIVE_GUARD_BUSY')
    try:
        require(not acquired.abandoned, 'CANCEL_ABANDONED_GUARD')
        observed = observe_process_identity(instance.pid)
        require(
            all(
                observed[k] == instance.to_dict()[k]
                for k in ('pid', 'process_created_at', 'executable_identity')
            ),
            'CANCEL_PROCESS_CHANGED',
        )
        owner = ownership.state(instance.key)
        require(
            owner['native_state'] == 'idle'
            and owner['workflow_job_id'] is None
            and owner['broker_instance_id'] == client.broker_id
            and owner['leadership_epoch'] == client.epoch,
            'CANCEL_CURRENT_OWNER_UNSETTLED',
        )
        require(
            not any(
                e['kind'] == 'raw_checkpoint_final_started' for e in ownership.events(instance.key)
            ),
            'CANCELLATION_LEGACY_EXECUTION_LIMIT_REACHED',
        )
        job = ownership.store.status(recovery_job_id)
        require(
            job['kind'] == 'recovery.fixture_checkpoint' and job['state'] == 'unknown',
            'CANCEL_RECOVERY_JOB_REQUIRED',
        )
        original_job = job['request']['original_job_id']
        first_control = None
        if _first_cancellation_ref is not None:
            first_control = _second_cancellation_prefix(
                session=session,
                client=client,
                ownership=ownership,
                job=job,
                request_id=request_id,
                first_ref=_first_cancellation_ref,
            )
        with ownership.store.connect() as jobs:
            require(
                jobs.execute(
                    "SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')"
                ).fetchone()[0]
                == 0,
                'CANCEL_OTHER_JOB_ACTIVE',
            )
        with sqlite3.connect(
            Path(client.execution.database.path).resolve().as_uri() + '?mode=ro', uri=True
        ) as db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN')
            for table in ('requests', 'actions', 'journal', 'writers'):
                require(
                    db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0,
                    'CANCEL_LEGACY_OR_WRITER_PRESENT',
                )
            commands = db.execute('SELECT * FROM commands_v4 ORDER BY rowid').fetchall()
            targets = [r for r in commands if r['job_id'] == recovery_job_id]
            require(
                len(targets) == 1 and targets[0]['request_id'] == request_id,
                'CANCEL_NOT_SINGLE_INITIAL_READ',
            )
            row = targets[0]
            wire = loads(bytes(row['raw_bytes']))
            parsed = parse_command(
                wire,
                client.secret,
                instance=instance,
                authority_root=client.authority_root,
                authorize_entry=False,
                accepted_versions=client.accepted_versions,
            )
            fence = parsed.fence
            require(
                wire['operation']
                == {
                    'kind': 'workflow',
                    'capability_id': 'workflow.runtime_manifest',
                    'module': None,
                    'function': None,
                    'workflow': 'runtime_manifest',
                    'args': [],
                    'kwargs': {},
                },
                'CANCEL_NOT_INITIAL_RECOVERY_READ',
            )
            binding = bridge.bindings['workflow.runtime_manifest']
            require(
                binding['effects'] == ['scene_read']
                and binding.get('paths') == []
                and wire['contract_sha256'] == binding['contract_sha256']
                and wire['config_sha256'] == bridge.config_sha256,
                'CANCEL_READ_CONTRACT_MISMATCH',
            )
            expected = {
                'request_id': request_id,
                'command_sha256': parsed.command_sha256,
                'permit_id': fence.permit_id,
                'instance_process_key': instance.key,
                'plugin_nonce': instance.plugin_session_nonce,
                'broker_id': client.broker_id,
                'epoch': client.epoch,
                'job_id': recovery_job_id,
                'step_id': fence.step_id,
                'document_id': wire['document_id'],
                'document_generation': fence.document_generation,
                'policy_hash': fence.policy_grant_sha256,
            }
            require(
                fence.broker_instance_id == client.broker_id
                and fence.epoch == client.epoch
                and fence.job_id == recovery_job_id
                and fence.request_id == request_id
                and fence.step_id == 'workflow.runtime_manifest'
                and all(row[k] == v for k, v in expected.items()),
                'CANCEL_COMMAND_SCOPE_MISMATCH',
            )
            permit = db.execute(
                'SELECT * FROM permits_v4 WHERE request_id=?', (request_id,)
            ).fetchone()
            expected_permit = {
                k: v
                for k, v in expected.items()
                if k
                in {
                    'request_id',
                    'command_sha256',
                    'permit_id',
                    'broker_id',
                    'epoch',
                    'job_id',
                    'step_id',
                    'document_generation',
                }
            }
            expected_permit.update(
                physical_instance_key=instance.key, grant_hash=fence.policy_grant_sha256
            )
            require(
                permit is not None and all(permit[k] == v for k, v in expected_permit.items()),
                'CANCEL_PERMIT_SCOPE_MISMATCH',
            )
            require(
                row['state'] == 'issued'
                and row['native_return_kind'] is None
                and row['receipt_hash'] is None
                and permit['state'] == 'issued'
                and permit['entered_at'] is None,
                'CANCEL_ALREADY_ENTERED_OR_SETTLED',
            )
            require(
                permit['expires_at'] == timestamp(wire['deadline_at'])
                and permit['expires_at'] <= time.time(),
                'CANCEL_NOT_EXPIRED',
            )
            require(
                db.execute(
                    'SELECT COUNT(*) FROM receipts_v4 WHERE request_id=?', (request_id,)
                ).fetchone()[0]
                == 0
                and not client.paths.file('receipts', request_id).exists()
                and not client.paths.file('markers', request_id).exists(),
                'CANCEL_RECEIPT_OR_ENTRY_PRESENT',
            )
            require(
                all(
                    r['kind'] in {'issued', 'unknown'}
                    for r in db.execute(
                        'SELECT kind FROM execution_events_v4 WHERE request_id=?', (request_id,)
                    )
                ),
                'CANCEL_ENTRY_HISTORY_PRESENT',
            )
            prior = []
            for other in commands:
                if (
                    other['request_id'] == request_id
                    or first_control
                    and other['request_id'] == first_control['request_id']
                ):
                    continue
                require(
                    other['instance_process_key'] == instance.key
                    and other['plugin_nonce'] == instance.plugin_session_nonce,
                    'CANCEL_OTHER_INSTANCE_HISTORY',
                )
                receipt, sha = _authenticated_stored(db, client, other)
                require(
                    client.paths.file('commands', other['request_id']).read_bytes()
                    == bytes(other['raw_bytes'])
                    and hashlib.sha256(
                        client.paths.file('receipts', other['request_id']).read_bytes()
                    ).hexdigest()
                    == sha,
                    'CANCEL_ORIGINAL_QUEUE_CHANGED',
                )
                prior.append(
                    {
                        'request_id': receipt['request_id'],
                        'command_sha256': receipt['command_sha256'],
                        'receipt_sha256': sha,
                    }
                )
            require(
                client.paths.file('commands', request_id).read_bytes() == bytes(row['raw_bytes']),
                'CANCEL_COMMAND_BYTES_CHANGED',
            )
            ids = {r['request_id'] for r in commands}
            require(
                {p.stem for p in client.paths.commands.glob('*.json')} == ids,
                'CANCEL_UNBOUND_QUEUE',
            )
            require(
                {p.name.removesuffix('.v4.json') for p in client.paths.receipts.glob('*.v4.json')}
                == ids - {request_id} - ({first_control['request_id']} if first_control else set()),
                'CANCEL_UNBOUND_RECEIPT',
            )
            for table in ('permits_v4', 'execution_events_v4'):
                require(
                    {r[0] for r in db.execute('SELECT request_id FROM ' + table)} == ids,
                    'CANCEL_UNBOUND_EXECUTION',
                )
            require(
                {r[0] for r in db.execute('SELECT request_id FROM receipts_v4')}
                == ids - {request_id} - ({first_control['request_id']} if first_control else set()),
                'CANCEL_UNBOUND_RECEIPT',
            )
        admissions = [
            e
            for e in ownership.events(instance.key)
            if e['kind'] == 'synchronous_entry_completed_for_checkpoint_restore'
            and (e.get('detail') or {}).get('original_job_id') == original_job
        ]
        require(
            admissions and admissions[-1]['detail']['receipts'] == prior,
            'CANCEL_ORIGINAL_ADMISSION_MISMATCH',
        )
        admission = admissions[-1]['detail']
        cp = admission['checkpoint']
        require(
            wire['document_id'] == cp['document_id']
            and fence.document_generation == admission['generation'],
            'CANCEL_RECOVERY_DOCUMENT_MISMATCH',
        )
        require(
            ownership.store.status(original_job)['state'] == 'unknown',
            'CANCEL_ORIGINAL_JOB_CHANGED',
        )
        # Public cancellation performs the issued permit CAS, while the kernel's OS guard
        # excludes entry.
        cancelled = client.cancel_queued(
            request_id, reason_code='EXPIRED_INITIAL_RECOVERY_READ_HOST_CANCEL'
        )
        require(
            cancelled.get('revoked') is True
            and client.execution.command(request_id)['state'] == 'revoked'
            and client.execution.permit(request_id)['state'] == 'revoked',
            'CANCEL_CAS_NOT_CONFIRMED',
        )
        value = {
            'kind': 'host_control_cancellation',
            'request_id': request_id,
            'recovery_job_id': recovery_job_id,
            'command_sha256': parsed.command_sha256,
            'permit_id': fence.permit_id,
            'original_receipts': prior,
            'no_native_receipt_created': True,
            'jobs_and_document_trust_unchanged': True,
            'automatic_resume': False,
            **(
                {'cancellation_chain': [dict(_first_cancellation_ref)], 'cancellation_ordinal': 2}
                if first_control
                else {}
            ),
        }
        ref = persist_envelope(
            ownership.store.root / 'fixture-recovery',
            'expired_recovery_read_cancelled',
            value,
            client.secret,
        )
        ownership.record_resolution(
            instance.key,
            'expired_recovery_read_cancelled',
            request_id=request_id,
            detail={**value, 'evidence_ref': ref},
        )
        return {**value, 'status': 'cancelled', 'evidence_ref': ref}
    finally:
        guard.release()


class _ValidatedRawResume:
    """Private authenticated context; never deserialized from caller policy or a boolean."""

    def __init__(self, token, *, history, control, cancellation_ref):
        require(token is _RAW_RESUME_TOKEN, 'RAW_RESUME_PRIVATE_CONTEXT_REQUIRED')
        self.history = history
        self.control = control
        self.cancellation_ref = dict(cancellation_ref)
        self.failed_job_id = control['recovery_job_id']
        self.failed_job_ids = {self.failed_job_id}
        self.phase = 'raw_resume'
        self.event_kind = 'raw_checkpoint_resume_started'
        self.control_proof = {
            'kind': 'verified_host_revocation_not_md_receipt',
            'cancellation_ref': dict(cancellation_ref),
            'cancelled_request_id': control['request_id'],
            'command_sha256': control['command_sha256'],
            'permit_id': control['permit_id'],
            'failed_recovery_job_id': self.failed_job_id,
            'record_retained': True,
        }


_RAW_RESUME_TOKEN = object()


def _resume_history(
    client,
    control,
    *,
    new_job_id=None,
    _pending_second_read=None,
    _paired_control=None,
    _terminal_context=None,
):
    """Exhaustive history.

    Authenticate every native receipt and account for exactly one host revoke.
    """
    import sqlite3

    from ..shared.command_v4 import parse_command
    from ..shared.protocol import timestamp
    from .no_entry_settlement import _authenticated_stored

    rid = control['request_id']
    instance = client.paths.instance
    paired_id = _paired_control['request_id'] if _paired_control else None
    terminal_job_ids = frozenset()
    if _terminal_context is not None:
        from .terminal_inspection import _TerminalHistory

        require(type(_terminal_context) is _TerminalHistory, 'TERMINAL_PRIVATE_HISTORY_REQUIRED')
        terminal_job_ids = _terminal_context.job_ids
    with sqlite3.connect(
        Path(client.execution.database.path).resolve().as_uri() + '?mode=ro', uri=True
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        for table in ('requests', 'actions', 'journal'):
            require(
                db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0,
                'RAW_RESUME_LEGACY_HISTORY',
            )
        commands = db.execute('SELECT * FROM commands_v4 ORDER BY rowid').fetchall()
        matches = [r for r in commands if r['request_id'] == rid]
        require(len(matches) == 1, 'RAW_RESUME_REVOKED_COMMAND_MISSING')
        row = matches[0]
        wire = loads(bytes(row['raw_bytes']))
        parsed = parse_command(
            wire,
            client.secret,
            instance=instance,
            authority_root=client.authority_root,
            authorize_entry=False,
            accepted_versions=client.accepted_versions,
        )
        fence = parsed.fence
        require(
            wire['operation']
            == {
                'kind': 'workflow',
                'capability_id': 'workflow.runtime_manifest',
                'module': None,
                'function': None,
                'workflow': 'runtime_manifest',
                'args': [],
                'kwargs': {},
            },
            'RAW_RESUME_CANCELLED_OPERATION_INVALID',
        )
        scope = {
            'request_id': rid,
            'permit_id': control['permit_id'],
            'command_sha256': control['command_sha256'],
            'instance_process_key': instance.key,
            'plugin_nonce': instance.plugin_session_nonce,
            'broker_id': client.broker_id,
            'epoch': client.epoch,
            'job_id': control['recovery_job_id'],
            'step_id': 'workflow.runtime_manifest',
            'document_id': wire['document_id'],
            'document_generation': fence.document_generation,
            'policy_hash': fence.policy_grant_sha256,
        }
        require(
            parsed.command_sha256 == control['command_sha256']
            and fence.request_id == rid
            and fence.permit_id == control['permit_id']
            and fence.job_id == control['recovery_job_id']
            and fence.broker_instance_id == client.broker_id
            and fence.epoch == client.epoch
            and fence.step_id == 'workflow.runtime_manifest'
            and all(row[k] == v for k, v in scope.items()),
            'RAW_RESUME_CANCELLED_SCOPE_MISMATCH',
        )
        permit = db.execute('SELECT * FROM permits_v4 WHERE request_id=?', (rid,)).fetchone()
        ps = {
            k: v
            for k, v in scope.items()
            if k
            in {
                'request_id',
                'permit_id',
                'command_sha256',
                'broker_id',
                'epoch',
                'job_id',
                'step_id',
                'document_generation',
            }
        }
        ps.update(physical_instance_key=instance.key, grant_hash=fence.policy_grant_sha256)
        require(
            permit is not None
            and all(permit[k] == v for k, v in ps.items())
            and permit['state'] == 'revoked'
            and permit['entered_at'] is None
            and row['state'] == 'revoked'
            and row['receipt_hash'] is None
            and row['native_return_kind'] is None,
            'RAW_RESUME_NOT_UNENTERED_REVOCATION',
        )
        deadline = timestamp(wire['deadline_at'])
        require(
            permit['expires_at'] == deadline and deadline <= row['updated_at'] <= time.time(),
            'RAW_RESUME_REVOCATION_NOT_EXPIRED',
        )
        events = db.execute(
            'SELECT kind,detail_json FROM execution_events_v4 WHERE request_id=? ORDER BY seq',
            (rid,),
        ).fetchall()
        revokes = [e for e in events if e['kind'] == 'permit_revoked']
        require(
            len(revokes) == 1
            and loads(revokes[0]['detail_json']).get('reason_code')
            == 'EXPIRED_INITIAL_RECOVERY_READ_HOST_CANCEL'
            and all(e['kind'] in {'issued', 'unknown', 'permit_revoked'} for e in events),
            'RAW_RESUME_REVOCATION_CAS_HISTORY_INVALID',
        )
        require(
            not client.paths.file('receipts', rid).exists()
            and not client.paths.file('markers', rid).exists(),
            'RAW_RESUME_NATIVE_ENTRY_OR_RECEIPT_PRESENT',
        )
        history = []
        for command in commands:
            require(
                command['instance_process_key'] == instance.key
                and command['plugin_nonce'] == instance.plugin_session_nonce,
                'RAW_RESUME_OTHER_INSTANCE',
            )
            require(
                client.paths.file('commands', command['request_id']).read_bytes()
                == bytes(command['raw_bytes']),
                'RAW_RESUME_QUEUE_CHANGED',
            )
            if command['request_id'] in {rid, _pending_second_read, paired_id}:
                continue
            receipt, sha = _authenticated_stored(db, client, command)
            require(
                hashlib.sha256(
                    client.paths.file('receipts', command['request_id']).read_bytes()
                ).hexdigest()
                == sha,
                'RAW_RESUME_RECEIPT_CHANGED',
            )
            history.append(
                {
                    'command': loads(bytes(command['raw_bytes'])),
                    'receipt': receipt,
                    'receipt_sha256': sha,
                    'created_at': command['created_at'],
                    'policy_hash': command['policy_hash'],
                }
            )
        original = control['original_receipts']
        require(
            [pin(r) for r in history[: len(original)]] == original,
            'RAW_RESUME_ORIGINAL_HISTORY_CHANGED',
        )
        require(
            commands[
                len(original)
                + (1 if _paired_control and control.get('cancellation_ordinal') == 2 else 0)
            ]['request_id']
            == rid,
            'RAW_RESUME_CANCELLATION_ORDER_CHANGED',
        )
        if _pending_second_read is not None:
            require(
                new_job_id is not None
                and len(commands) == len(original) + 2
                and commands[-1]['request_id'] == _pending_second_read
                and commands[-1]['job_id'] == new_job_id
                and commands[-1]['state'] == 'issued',
                'SECOND_CANCEL_HISTORY_NOT_EXACT',
            )
        excluded = (
            {rid}
            | ({_pending_second_read} if _pending_second_read else set())
            | ({paired_id} if paired_id else set())
        )
        tail = history[len(original) :]
        require(
            (
                not tail
                if new_job_id is None
                else all(r['receipt']['job_id'] in ({new_job_id} | terminal_job_ids) for r in tail)
            ),
            'RAW_RESUME_ADDITIONAL_HISTORY',
        )
        ids = {r['request_id'] for r in commands}
        require(
            {p.stem for p in client.paths.commands.glob('*.json')} == ids
            and {p.name.removesuffix('.v4.json') for p in client.paths.receipts.glob('*.v4.json')}
            == ids - excluded,
            'RAW_RESUME_UNBOUND_QUEUE',
        )
        for table in ('permits_v4', 'execution_events_v4'):
            require(
                {r[0] for r in db.execute('SELECT request_id FROM ' + table)} == ids,
                'RAW_RESUME_UNBOUND_EXECUTION',
            )
        require(
            {r[0] for r in db.execute('SELECT request_id FROM receipts_v4')} == ids - excluded,
            'RAW_RESUME_UNBOUND_RECEIPT',
        )
        require(
            all(
                p.parent.parent.parent.name == instance.key
                for p in client.paths.root.glob('*/v4/commands/*.json')
            ),
            'RAW_RESUME_OTHER_QUEUE_INSTANCE',
        )
        return history, wire


def _validate_raw_resume(
    *, session, client, ownership, cancellation_ref, original_job_id, checkpoint_request_id
):
    control = _recorded_cancellation(client, ownership, cancellation_ref)
    require(not control.get('cancellation_chain'), 'RAW_RESUME_ONE_CANCELLATION_ONLY')
    job = ownership.store.status(control['recovery_job_id'])
    require(
        job['kind'] == 'recovery.fixture_checkpoint'
        and job['state'] == 'unknown'
        and job['request']
        == {'original_job_id': original_job_id, 'checkpoint_request_id': checkpoint_request_id},
        'RAW_RESUME_FAILED_JOB_SCOPE_CHANGED',
    )
    require(
        ownership.store.status(original_job_id)['state'] == 'unknown',
        'RAW_RESUME_ORIGINAL_JOB_CHANGED',
    )
    history, wire = _resume_history(client, control)
    admissions = [
        e
        for e in ownership.events(client.paths.instance.key)
        if e['kind'] == 'synchronous_entry_completed_for_checkpoint_restore'
        and (e.get('detail') or {}).get('original_job_id') == original_job_id
    ]
    require(
        admissions and admissions[-1]['detail']['receipts'] == control['original_receipts'],
        'RAW_RESUME_PRIOR_ADMISSION_REQUIRED',
    )
    admission = admissions[-1]['detail']
    from .ownership import validate_policy_grant

    binding = session.bridge.bindings['workflow.runtime_manifest']
    require(
        wire['config_sha256'] == session.bridge.config_sha256
        and wire['contract_sha256'] == binding['contract_sha256']
        and binding['effects'] == ['scene_read']
        and binding.get('paths') == []
        and wire['fence']['policy_grant_sha256'] == validate_policy_grant(admission['policy']),
        'RAW_RESUME_CANCELLED_CONTRACT_CHANGED',
    )
    require(
        wire['document_id'] == admission['checkpoint']['document_id']
        and wire['fence']['document_generation'] == admission['generation'],
        'RAW_RESUME_CANCELLED_DOCUMENT_CHANGED',
    )
    require(
        not any(
            e['kind'] == 'raw_checkpoint_resume_started'
            and (e.get('detail') or {}).get('cancellation_ref') == cancellation_ref
            for e in ownership.events(client.paths.instance.key)
        ),
        'RAW_RESUME_ALREADY_ATTEMPTED',
    )
    return _ValidatedRawResume(
        _RAW_RESUME_TOKEN, history=history, control=control, cancellation_ref=cancellation_ref
    )


def prepare_raw_fixture_resume(
    *, session, client, ownership, original_job_id, checkpoint_request_id, cancellation_ref
):
    """Diagnostic read-only admission; execution revalidates all facts under its OS guard."""
    context = _validate_raw_resume(
        session=session,
        client=client,
        ownership=ownership,
        cancellation_ref=cancellation_ref,
        original_job_id=original_job_id,
        checkpoint_request_id=checkpoint_request_id,
    )
    return _prepare_fixture_recovery(
        session=session,
        client=client,
        ownership=ownership,
        original_job_id=original_job_id,
        checkpoint_request_id=checkpoint_request_id,
        raw_checkpoint_only=True,
        _resume=context,
    )


def resume_raw_fixture_checkpoint(
    *, session, client, ownership, original_job_id, checkpoint_request_id, cancellation_ref
):
    """Explicit one-shot new phase; never an automatic retry or an unknown-state reset."""
    return _recover_fixture_checkpoint(
        session=session,
        client=client,
        ownership=ownership,
        original_job_id=original_job_id,
        checkpoint_request_id=checkpoint_request_id,
        raw_checkpoint_only=True,
        _resume_ref=cancellation_ref,
    )


def _recorded_cancellation(client, ownership, cancellation_ref):
    path = Path(cancellation_ref['path']).resolve(strict=True)
    require(
        path.parent == (ownership.store.root / 'fixture-recovery').resolve(),
        'RAW_RESUME_CONTROL_ROOT_MISMATCH',
    )
    raw = path.read_bytes()
    require(
        len(raw) == cancellation_ref['size']
        and hashlib.sha256(raw).hexdigest() == cancellation_ref['sha256'],
        'RAW_RESUME_CONTROL_HASH_MISMATCH',
    )
    envelope = loads(raw)
    require(
        verify(envelope, client.secret) and envelope['kind'] == 'expired_recovery_read_cancelled',
        'RAW_RESUME_CONTROL_SIGNATURE_INVALID',
    )
    control = envelope['value']
    require(control.get('kind') == 'host_control_cancellation', 'RAW_RESUME_NOT_HOST_CONTROL')
    resolutions = ownership.resolutions(client.paths.instance.key)
    require(
        any(
            r['kind'] == 'expired_recovery_read_cancelled'
            and r['request_id'] == control['request_id']
            and r['detail'].get('evidence_ref') == cancellation_ref
            and all(r['detail'].get(k) == v for k, v in control.items())
            for r in resolutions
        ),
        'RAW_RESUME_CONTROL_NOT_RECORDED',
    )
    return control


def _second_cancellation_prefix(*, session, client, ownership, job, request_id, first_ref):
    first = _recorded_cancellation(client, ownership, first_ref)
    require(
        not first.get('cancellation_chain') and first.get('cancellation_ordinal', 1) == 1,
        'CANCELLATION_CHAIN_LIMIT_TWO',
    )
    original_job = job['request']['original_job_id']
    cp_id = job['request']['checkpoint_request_id']
    require(
        job['request']
        == {
            'original_job_id': original_job,
            'checkpoint_request_id': cp_id,
            'phase': 'raw_resume',
            'cancellation_ref': first_ref,
        },
        'SECOND_CANCEL_RESUME_JOB_SCOPE_MISMATCH',
    )
    failed = ownership.store.status(first['recovery_job_id'])
    require(
        failed['kind'] == 'recovery.fixture_checkpoint'
        and failed['state'] == 'unknown'
        and failed['request'] == {'original_job_id': original_job, 'checkpoint_request_id': cp_id},
        'SECOND_CANCEL_FIRST_JOB_CHANGED',
    )
    markers = [
        e
        for e in ownership.events(client.paths.instance.key)
        if e['kind'] == 'raw_checkpoint_resume_started'
    ]
    require(
        len(markers) == 1
        and markers[0]['detail']['new_job_id'] == job['job_id']
        and markers[0]['detail']['cancellation_ref'] == first_ref,
        'SECOND_CANCEL_CONSUMED_PHASE_REQUIRED',
    )
    proof = markers[0]['detail']['proof']
    require(
        proof['original_job_id'] == original_job
        and proof['receipts'] == first['original_receipts']
        and proof['resume_host_control']['cancelled_request_id'] == first['request_id'],
        'SECOND_CANCEL_ORIGINAL_PROOF_CHANGED',
    )
    _, wire = _resume_history(
        client, first, new_job_id=job['job_id'], _pending_second_read=request_id
    )
    binding = session.bridge.bindings['workflow.runtime_manifest']
    from .ownership import validate_policy_grant

    require(
        wire['config_sha256'] == session.bridge.config_sha256
        and wire['contract_sha256'] == binding['contract_sha256']
        and binding['effects'] == ['scene_read']
        and binding.get('paths') == []
        and wire['document_id'] == proof['checkpoint']['document_id']
        and wire['fence']['document_generation'] == proof['generation']
        and wire['fence']['policy_grant_sha256'] == validate_policy_grant(proof['policy']),
        'SECOND_CANCEL_FIRST_SCOPE_CHANGED',
    )
    return first


def cancel_expired_recovery_read(*, session, client, ownership, recovery_job_id, request_id):
    return _cancel_expired_recovery_read(
        session=session,
        client=client,
        ownership=ownership,
        recovery_job_id=recovery_job_id,
        request_id=request_id,
    )


def cancel_second_expired_recovery_read(
    *, session, client, ownership, recovery_job_id, request_id, first_cancellation_ref
):
    """At most two host cancellations. Preserves the consumed first resume phase; no retry."""
    return _cancel_expired_recovery_read(
        session=session,
        client=client,
        ownership=ownership,
        recovery_job_id=recovery_job_id,
        request_id=request_id,
        _first_cancellation_ref=first_cancellation_ref,
    )


class _ValidatedFinalRaw(_ValidatedRawResume):
    def __init__(
        self, token, *, history, first_control, control, cancellation_ref, harness_evidence
    ):
        super().__init__(token, history=history, control=control, cancellation_ref=cancellation_ref)
        self.first_control = first_control
        self.failed_job_ids.add(first_control['recovery_job_id'])
        self.phase = 'corrected_harness_final'
        self.event_kind = 'raw_checkpoint_final_started'
        self.control_proof.update(
            kind='verified_two_revocations_final_phase',
            previous_cancellation_refs=control['cancellation_chain'],
            legacy_execution_ordinal=3,
            legacy_execution_limit=3,
            harness_correction=harness_evidence,
        )


def _final_history(client, first, second, *, new_job_id=None, _terminal_context=None):
    require(
        first['request_id'] != second['request_id']
        and first['recovery_job_id'] != second['recovery_job_id']
        and first['original_receipts'] == second['original_receipts'],
        'FINAL_CANCEL_CHAIN_SCOPE_MISMATCH',
    )
    history, wire1 = _resume_history(
        client,
        first,
        new_job_id=new_job_id,
        _paired_control=second,
        _terminal_context=_terminal_context,
    )
    second_history, wire2 = _resume_history(
        client,
        second,
        new_job_id=new_job_id,
        _paired_control=first,
        _terminal_context=_terminal_context,
    )
    require(
        [pin(r) for r in history] == [pin(r) for r in second_history],
        'FINAL_HISTORY_CHANGED_DURING_READ',
    )
    return history, (wire1, wire2)


def _pin_harness_correction(evidence):
    """Code/probe provenance only. It is NOT current UI delivery or native success evidence."""
    from ..shared.codec import canonical_bytes

    def checked(ref):
        raw = Path(ref['path']).read_bytes()
        require(
            len(raw) == ref['size'] and hashlib.sha256(raw).hexdigest() == ref['sha256'],
            'FINAL_HARNESS_INPUT_CHANGED',
        )
        return raw

    require(
        set(evidence) == {'guard_ref', 'probe_ref', 'runner_ref', 'backup_refs'},
        'FINAL_HARNESS_EVIDENCE_FIELDS',
    )
    checked(evidence['runner_ref'])
    checked(evidence['guard_ref'])
    require(
        evidence['guard_ref']['sha256']
        == 'a6d5bbee1a94f4f3bfad53dbb2fdaa986b7a4378e6aade277275b1cfddcfdfc0',
        'FINAL_REVIEWED_GUARD_REQUIRED',
    )
    probe = loads(checked(evidence['probe_ref']))
    require(
        probe.get('kind') == 'current_deterministic_no_spawn_reproduction'
        and probe.get('child_created') is False
        and probe.get('ui_calls') == 0
        and probe.get('sdk_calls') == 0,
        'FINAL_NO_SPAWN_PROBE_REQUIRED',
    )
    require(
        len(evidence['backup_refs']) == 2
        and len({r['original_path'] for r in evidence['backup_refs']}) == 2,
        'FINAL_TWO_ORIGINAL_RUNNER_BACKUPS_REQUIRED',
    )
    for ref in evidence['backup_refs']:
        checked(ref)
        require(
            probe['original_runner_hashes'].get(ref['original_path']) == ref['sha256'],
            'FINAL_RUNNER_BACKUP_MISMATCH',
        )
    # Freeze a canonical copy; caller changes cannot change the signed authority record.
    return {
        'kind': 'pinned_harness_correction_not_native_evidence',
        'inputs': loads(canonical_bytes(evidence)),
        'current_ui_delivery_verified': False,
        'current_native_result_verified': False,
        'historical_failure_reclassified': False,
        'guard_fix': 'exact_list2cmdline_allowlist_type_correction',
    }


def _validate_final_raw(
    *,
    session,
    client,
    ownership,
    original_job_id,
    checkpoint_request_id,
    second_cancellation_ref,
    harness_evidence,
):
    events = ownership.events(client.paths.instance.key)
    require(
        not any(e['kind'] == 'raw_checkpoint_final_started' for e in events),
        'FINAL_LEGACY_EXECUTION_LIMIT_REACHED',
    )
    second = _recorded_cancellation(client, ownership, second_cancellation_ref)
    require(
        second.get('cancellation_ordinal') == 2 and len(second.get('cancellation_chain', [])) == 1,
        'FINAL_SECOND_CANCELLATION_REQUIRED',
    )
    first_ref = second['cancellation_chain'][0]
    first = _recorded_cancellation(client, ownership, first_ref)
    require(
        not first.get('cancellation_chain') and first.get('cancellation_ordinal', 1) == 1,
        'FINAL_CHAIN_LIMIT_TWO',
    )
    first_job = ownership.store.status(first['recovery_job_id'])
    second_job = ownership.store.status(second['recovery_job_id'])
    original = ownership.store.status(original_job_id)
    require(
        original['state'] == first_job['state'] == second_job['state'] == 'unknown'
        and first_job['kind'] == second_job['kind'] == 'recovery.fixture_checkpoint',
        'FINAL_THREE_UNKNOWN_JOBS_REQUIRED',
    )
    require(
        first_job['request']
        == {'original_job_id': original_job_id, 'checkpoint_request_id': checkpoint_request_id}
        and second_job['request']
        == {
            'original_job_id': original_job_id,
            'checkpoint_request_id': checkpoint_request_id,
            'phase': 'raw_resume',
            'cancellation_ref': first_ref,
        },
        'FINAL_FAILED_JOB_SCOPE_CHANGED',
    )
    with ownership.store.connect() as db:
        recovery_ids = {
            r[0] for r in db.execute("SELECT id FROM jobs WHERE kind='recovery.fixture_checkpoint'")
        }
    require(
        recovery_ids == {first_job['job_id'], second_job['job_id']},
        'FINAL_LEGACY_EXECUTION_COUNT_CHANGED',
    )
    originals = [
        e for e in events if e['kind'] == 'synchronous_entry_completed_for_checkpoint_restore'
    ]
    resumes = [e for e in events if e['kind'] == 'raw_checkpoint_resume_started']
    require(
        len(originals) == len(resumes) == 1
        and originals[0]['detail']['original_job_id'] == original_job_id
        and originals[0]['detail']['receipts'] == first['original_receipts']
        and resumes[0]['detail']['new_job_id'] == second_job['job_id']
        and resumes[0]['detail']['cancellation_ref'] == first_ref
        and resumes[0]['detail']['proof']['receipts'] == first['original_receipts'],
        'FINAL_TWO_CONSUMED_ATTEMPTS_REQUIRED',
    )
    history, wires = _final_history(client, first, second)
    admission = originals[0]['detail']
    binding = session.bridge.bindings['workflow.runtime_manifest']
    from .ownership import validate_policy_grant

    for wire in wires:
        require(
            wire['document_id'] == admission['checkpoint']['document_id']
            and wire['fence']['document_generation'] == admission['generation']
            and wire['config_sha256'] == session.bridge.config_sha256
            and wire['contract_sha256'] == binding['contract_sha256']
            and binding['effects'] == ['scene_read']
            and binding.get('paths') == []
            and wire['fence']['policy_grant_sha256'] == validate_policy_grant(admission['policy']),
            'FINAL_CANCELLED_SCOPE_CHANGED',
        )
    correction = _pin_harness_correction(harness_evidence)
    return _ValidatedFinalRaw(
        _RAW_RESUME_TOKEN,
        history=history,
        first_control=first,
        control=second,
        cancellation_ref=second_cancellation_ref,
        harness_evidence=correction,
    )


def prepare_final_raw_fixture_recovery(
    *,
    session,
    client,
    ownership,
    original_job_id,
    checkpoint_request_id,
    second_cancellation_ref,
    harness_evidence,
):
    """Read-only admission for exactly the third/final corrected-harness legacy attempt."""
    context = _validate_final_raw(
        session=session,
        client=client,
        ownership=ownership,
        original_job_id=original_job_id,
        checkpoint_request_id=checkpoint_request_id,
        second_cancellation_ref=second_cancellation_ref,
        harness_evidence=harness_evidence,
    )
    return _prepare_fixture_recovery(
        session=session,
        client=client,
        ownership=ownership,
        original_job_id=original_job_id,
        checkpoint_request_id=checkpoint_request_id,
        raw_checkpoint_only=True,
        _resume=context,
    )


def recover_final_raw_fixture_checkpoint(
    *,
    session,
    client,
    ownership,
    original_job_id,
    checkpoint_request_id,
    second_cancellation_ref,
    harness_evidence,
):
    """One third attempt only.

    Failure consumes it; no fourth execution or new cancellation chain.
    """
    return _recover_fixture_checkpoint(
        session=session,
        client=client,
        ownership=ownership,
        original_job_id=original_job_id,
        checkpoint_request_id=checkpoint_request_id,
        raw_checkpoint_only=True,
        _final_input={
            'second_cancellation_ref': second_cancellation_ref,
            'harness_evidence': harness_evidence,
        },
    )
