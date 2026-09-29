"""Verification only: saved-alias correction over existing signed raw-restore evidence.

No SDK, state mutation, retry, trust promotion, or close permission is provided here.
"""

import hashlib
import os
from pathlib import Path

from ..fabric_checkpoint import material_properties, returned
from ..shared.codec import NativeCodec, canonical_bytes, digest, loads, verify
from .checkpoint_authority import checkpoint_row, pin, require
from .fixture_recovery import READS, REPLACE, _final_history, _recorded_cancellation


def _scene_identity(scene):
    require(
        isinstance(scene, dict) and isinstance(scene.get('project_path'), str),
        'VERIFY_SCENE_PATH_REQUIRED',
    )
    value = dict(scene)
    value['project_path'] = os.path.normcase(str(Path(value['project_path']).resolve()))
    return value


def saved_alias_expectation(history, *, checkpoint_request_id, original_job_id):
    """No field is discarded from final comparison; only SaveAs identity changes are admitted."""
    checkpoint, path, sha = checkpoint_row(history, checkpoint_request_id)
    own = [r for r in history if r['receipt']['job_id'] == original_job_id]
    start = own.index(checkpoint)
    mutation = next(
        i for i, r in enumerate(own) if r['command']['operation']['capability_id'] == REPLACE
    )
    require(start < mutation, 'VERIFY_CHECKPOINT_ORDER_INVALID')

    def scenes(rows):
        return [
            r for r in rows if r['command']['operation']['capability_id'] == 'workflow.scene_info'
        ]

    before = scenes(own[:start])
    after = scenes(own[start + 1 : mutation])
    require(before and after, 'VERIFY_SIGNED_SAVED_ALIAS_SCENE_REQUIRED')
    pre = returned(before[-1]['receipt']['operation_result'])
    post = returned(after[0]['receipt']['operation_result'])
    cp_result = NativeCodec().decode(checkpoint['receipt']['operation_result']['result'])
    active = (
        (cp_result.get('postcondition') or {}).get('active_path')
        if isinstance(cp_result, dict)
        else None
    )
    require(
        isinstance(active, str) and Path(active).resolve() == path,
        'VERIFY_CHECKPOINT_ACTIVE_PATH_MISMATCH',
    )
    require(
        Path(post.get('project_path', '')).resolve() == path, 'VERIFY_SAVED_ALIAS_PATH_MISMATCH'
    )

    def nonidentity(scene):
        return {k: v for k, v in scene.items() if k not in {'project_name', 'project_path'}}

    require(
        digest(nonidentity(pre)) == digest(nonidentity(post)),
        'VERIFY_SAVE_CHANGED_NONIDENTITY_FIELDS',
    )
    for row in after:
        receipt = row['receipt']
        require(
            receipt['document_id'] == checkpoint['receipt']['document_id']
            and receipt['document_generation'] == checkpoint['receipt']['document_generation']
            and receipt['native_entry_state'] == 'returned'
            and receipt['return_kind'] == 'synchronous'
            and receipt['effect_state'] == 'none'
            and receipt['api_outcome'] == 'success',
            'VERIFY_ALIAS_RECEIPT_SCOPE_INVALID',
        )
        require(
            digest(_scene_identity(returned(receipt['operation_result'])))
            == digest(_scene_identity(post)),
            'VERIFY_SAVED_ALIAS_CHANGED_BEFORE_MUTATION',
        )
    infos = [
        r
        for r in own[:start]
        if r['command']['operation']['capability_id'] == 'api.fabric_api.GetFabricInfo'
        and r['command']['operation']['args'] == [0]
    ]
    require(infos, 'VERIFY_ORIGINAL_FABRIC_INFORMATION_REQUIRED')
    return {
        'scene': post,
        'scene_ref': pin(after[0]),
        'pre_save_scene_ref': pin(before[-1]),
        'checkpoint_path': str(path),
        'checkpoint_sha256': sha,
        'fabric_properties': material_properties(
            returned(infos[-1]['receipt']['operation_result'])
        ),
        'fabric_information_ref': pin(infos[-1]),
    }


def compare_saved_alias(expected, actual_scene, actual_information):
    """Exact project name and all scene fields; path separator/case uses host path equivalence."""
    return {
        'scene_matches': digest(_scene_identity(expected['scene']))
        == digest(_scene_identity(actual_scene)),
        'checkpoint_path_matches': Path(actual_scene['project_path']).resolve()
        == Path(expected['checkpoint_path']).resolve(),
        'fabric_properties_match': digest(material_properties(actual_information))
        == digest(expected['fabric_properties']),
    }


def _signed_host(ref, secret, kind, root):
    path = Path(ref['path']).resolve(strict=True)
    require(path.parent == Path(root).resolve(), 'VERIFY_HOST_RECORD_ROOT_MISMATCH')
    raw = path.read_bytes()
    require(
        len(raw) == ref['size'] and hashlib.sha256(raw).hexdigest() == ref['sha256'],
        'VERIFY_HOST_RECORD_HASH_MISMATCH',
    )
    envelope = loads(raw)
    require(
        verify(envelope, secret) and envelope['kind'] == kind,
        'VERIFY_HOST_RECORD_SIGNATURE_INVALID',
    )
    return envelope['value']


def verify_recorded_raw_restoration(
    *,
    session,
    client,
    ownership,
    final_job_id,
    readback_ref,
    authority_ref,
    second_cancellation_ref,
    _terminal_context=None,
):
    """Return a NEW verification result. Reads existing evidence only, never fixes old records."""
    from ..adapters.project import compile_open_project
    from ..contracts import runtime_fingerprint
    from ..scene import collect_snapshot
    from ..scene.restoration import compare_restored_snapshot
    from ..shared.bootstrap import observe_process_identity, verify_bundle
    from ..shared.config_codec import compute_config_digest, load_bridge_config, read_secret
    from ..shared.fence import physical_instance_key

    bridge = session.bridge
    instance = session.instance
    root = ownership.store.root / 'fixture-recovery'
    require(
        client.paths.instance == instance
        and Path(client.authority_root).resolve() == ownership.store.root.resolve()
        and Path(client.execution.database.path).resolve()
        == (bridge.root / 'state-v3.sqlite3').resolve(),
        'VERIFY_ORIGINAL_ROOT_REQUIRED',
    )
    config = load_bridge_config(bridge.deployment['sidecar_path'])
    require(
        read_secret(config) == client.secret == bridge.secret
        and compute_config_digest(config) == bridge.config_sha256,
        'VERIFY_ORIGINAL_CONFIG_REQUIRED',
    )
    verify_bundle(bridge.bundle_root, bridge.deployment['bundle_id'])
    require(
        loads((bridge.bundle_root / 'native_bindings.json').read_bytes()) == bridge.bindings,
        'VERIFY_INSTALLED_BINDINGS_CHANGED',
    )
    observed = observe_process_identity(instance.pid)
    require(
        all(
            observed[k] == instance.to_dict()[k]
            for k in ('pid', 'process_created_at', 'executable_identity')
        ),
        'VERIFY_CURRENT_PROCESS_CHANGED',
    )
    second = _recorded_cancellation(client, ownership, second_cancellation_ref)
    require(
        second.get('cancellation_ordinal') == 2 and len(second.get('cancellation_chain', [])) == 1,
        'VERIFY_TWO_HOST_CONTROLS_REQUIRED',
    )
    first = _recorded_cancellation(client, ownership, second['cancellation_chain'][0])
    history, _ = _final_history(
        client, first, second, new_job_id=final_job_id, _terminal_context=_terminal_context
    )
    job = ownership.store.status(final_job_id)
    require(
        job['kind'] == 'recovery.fixture_checkpoint'
        and job['state'] == 'unknown'
        and job['request'].get('phase') == 'corrected_harness_final'
        and job['request'].get('cancellation_ref') == second_cancellation_ref,
        'VERIFY_ORIGINAL_FINAL_FAILURE_REQUIRED',
    )
    original_job = job['request']['original_job_id']
    cp_id = job['request']['checkpoint_request_id']
    events = ownership.events(instance.key)
    markers = [e for e in events if e['kind'] == 'raw_checkpoint_final_started']
    require(
        len(markers) == 1
        and markers[0]['detail']['new_job_id'] == final_job_id
        and markers[0]['detail']['cancellation_ref'] == second_cancellation_ref,
        'VERIFY_CONSUMED_FINAL_PHASE_REQUIRED',
    )
    admission = markers[0]['detail']['proof']
    require(
        admission['receipts'] == first['original_receipts'], 'VERIFY_ORIGINAL_ADMISSION_CHANGED'
    )
    with ownership.store.connect() as db:
        jobs = db.execute('SELECT id,state FROM jobs').fetchall()
        require(
            all(r['state'] in {'unknown', 'failed', 'completed'} for r in jobs),
            'VERIFY_PENDING_JOB',
        )
        require(
            {r['id'] for r in jobs}
            == {r['receipt']['job_id'] for r in history}
            | {first['recovery_job_id'], second['recovery_job_id']},
            'VERIFY_FOREIGN_JOB',
        )
        docs = db.execute(
            'SELECT * FROM document_sessions WHERE document_id=?',
            (admission['checkpoint']['document_id'],),
        ).fetchall()
        require(
            docs
            and all(
                r['generation'] == admission['generation'] + 1
                and r['confirmed'] == 1
                and r['instance_process_key'] == physical_instance_key(instance)
                and r['plugin_nonce'] == instance.plugin_session_nonce
                for r in docs
            ),
            'VERIFY_CURRENT_DOCUMENT_CHANGED',
        )
    for jid in (original_job, first['recovery_job_id'], second['recovery_job_id']):
        require(ownership.store.status(jid)['state'] == 'unknown', 'VERIFY_OLD_UNKNOWN_JOB_CHANGED')
    owner = ownership.state(instance.key)
    require(
        owner['native_state'] == 'idle'
        and owner['workflow_job_id'] is None
        and owner['broker_instance_id'] == client.broker_id
        and owner['leadership_epoch'] == client.epoch,
        'VERIFY_CURRENT_OWNER_UNSETTLED',
    )
    with bridge.database.connection() as db:
        require(
            db.execute('SELECT COUNT(*) FROM writers').fetchone()[0] == 0, 'VERIFY_WRITER_PRESENT'
        )
    readback = _signed_host(readback_ref, client.secret, 'fixture_restore_readback', root)
    authority = _signed_host(authority_ref, client.secret, 'new_fixture_restore_authority', root)
    require(
        authority['new_job_id'] == final_job_id and authority['proof'] == admission,
        'VERIFY_AUTHORITY_SCOPE_CHANGED',
    )
    checkpoint, path, sha = checkpoint_row(history, cp_id)
    expected = saved_alias_expectation(
        history, checkpoint_request_id=cp_id, original_job_id=original_job
    )
    from .restore_grant import verify_restore_grant

    grant = authority['grant']
    verify_restore_grant(
        grant,
        secret=client.secret,
        instance_key=instance.key,
        document_id=checkpoint['receipt']['document_id'],
        document_generation=admission['generation'],
        checkpoint=admission['checkpoint'],
        fixture_ref=admission['checkpoint']['fixture_ref'],
        now=grant['issued_at'],
    )
    require(
        grant['checkpoint_sha256'] == sha and Path(grant['checkpoint_path']).resolve() == path,
        'VERIFY_IMPORT_SOURCE_HASH_BINDING_CHANGED',
    )
    new = [r for r in history if r['receipt']['job_id'] == final_job_id]
    imports = [
        r for r in new if r['command']['operation']['capability_id'] == 'api.import_api.ImportZprjW'
    ]
    require(len(imports) == 1, 'VERIFY_EXACTLY_ONE_IMPORT_REQUIRED')
    imported = imports[0]
    index = new.index(imported)
    expected_op = compile_open_project(str(path))
    actual_op = loads(canonical_bytes(imported['command']['operation']))
    guard = actual_op['kwargs'].pop('__marvd_guard_v3', None)
    require(
        actual_op == expected_op
        and isinstance(guard, dict)
        and Path(guard['project_path']).resolve() == path,
        'VERIFY_IMPORT_OPERATION_CHANGED',
    )
    require(
        grant['issued_at'] <= imported['created_at'] < grant['expires_at'],
        'VERIFY_IMPORT_OUTSIDE_GRANT_LIFETIME',
    )
    decoded = NativeCodec().decode(imported['receipt']['operation_result']['result'])
    require(
        isinstance(decoded, dict)
        and decoded.get('native_return') is True
        and Path(decoded['postcondition']['active_path']).resolve() == path,
        'VERIFY_IMPORT_READBACK_UNCONFIRMED',
    )
    # Old NativeSession._accept_native_project_path performs exactly one scene read
    # after import, before record_document_transition advances the generation.
    require(index + 1 < len(new), 'VERIFY_IMPORT_PATH_READ_MISSING')
    path_read = new[index + 1]
    require(
        path_read['command']['operation']
        == {
            'kind': 'workflow',
            'capability_id': 'workflow.scene_info',
            'module': None,
            'function': None,
            'workflow': 'scene_info',
            'args': [],
            'kwargs': {},
        }
        and Path(returned(path_read['receipt']['operation_result'])['project_path']).resolve()
        == path,
        'VERIFY_IMPORT_PATH_TRANSITION_READ_INVALID',
    )
    for i, row in enumerate(new):
        r = row['receipt']
        op = row['command']['operation']
        cap = op['capability_id']
        binding = bridge.bindings.get(cap, {})
        require(
            r['config_sha256'] == bridge.config_sha256
            and r['contract_sha256'] == binding.get('contract_sha256')
            and all(op[k] == binding.get(k) for k in ('kind', 'module', 'function', 'workflow')),
            'VERIFY_NATIVE_CONTRACT_CHANGED',
        )
        require(
            r['native_entry_state'] == 'returned'
            and r['return_kind'] == 'synchronous'
            and r['transport_state'] == 'responded'
            and r['api_outcome'] == 'success'
            and r['operation_result']['native_started'] is True
            and r['document_id'] == checkpoint['receipt']['document_id']
            and r['document_generation'] == admission['generation'] + (1 if i > index + 1 else 0),
            'VERIFY_NATIVE_OUTCOME_OR_SCOPE_CHANGED',
        )
        require(
            (
                row is imported
                and r['effect_state'] == 'applied'
                and r['postcondition_state'] == 'passed'
            )
            or (
                cap in READS
                and binding['effects'] == ['scene_read']
                and r['effect_state'] == 'none'
                and r['postcondition_state'] == 'not_applicable'
            ),
            'VERIFY_FOREIGN_MUTATION_OR_UNKNOWN',
        )
    after = new[index + 2 :]

    def last(cap):
        rows = [r for r in after if r['command']['operation']['capability_id'] == cap]
        require(rows, 'VERIFY_POST_IMPORT_READ_MISSING:' + cap)
        return rows[-1]

    scene = last('workflow.scene_info')
    info = last('api.fabric_api.GetFabricInfo')
    require(
        info['command']['operation']['args'] == [0]
        and info['command']['operation']['kwargs'] == {},
        'VERIFY_FABRIC_TARGET_CHANGED',
    )
    actual_scene = returned(scene['receipt']['operation_result'])
    actual_info = returned(info['receipt']['operation_result'])
    raw_comparison = compare_saved_alias(expected, actual_scene, actual_info)
    reads = {
        name: returned(last('workflow.' + name)['receipt']['operation_result'])
        for name in ('list_patterns', 'list_fabrics')
    }
    require(
        reads['list_patterns'] == []
        and len(reads['list_fabrics']) == 1
        and reads['list_fabrics'][0]['index'] == 0,
        'VERIFY_RAW_CATALOG_SCOPE_CHANGED',
    )
    runtime_rows = [
        r for r in new if r['command']['operation']['capability_id'] == 'workflow.runtime_manifest'
    ]
    require(runtime_rows, 'VERIFY_RUNTIME_CATALOG_MISSING')
    actual_snapshot = collect_snapshot(
        document_id=checkpoint['receipt']['document_id'],
        instance=instance.to_dict(),
        runtime_fingerprint=runtime_fingerprint(
            returned(runtime_rows[0]['receipt']['operation_result'])
        ),
        read=lambda name: reads[name],
        observed_at='existing_authenticated_receipts',
        source=session,
    ).value
    full = compare_restored_snapshot(admission['checkpoint']['snapshot'], actual_snapshot, {0: 0})
    host_match = compare_restored_snapshot(
        actual_snapshot,
        {
            k: v
            for k, v in readback['after'].items()
            if k not in {'document_observation', 'expected_state'}
        },
        {0: 0},
    )
    require(
        readback['after']['document_observation']['document_generation']
        == admission['generation'] + 1,
        'VERIFY_HOST_DOCUMENT_GENERATION_CHANGED',
    )
    require(
        readback['restored']['result']['request_id'] == imported['receipt']['request_id']
        and readback['restored']['result']['receipt_ref']['receipt_hash']
        == imported['receipt_sha256'],
        'VERIFY_HOST_IMPORT_REF_CHANGED',
    )
    require(
        digest(_scene_identity(readback['raw_comparison']['actual_scene']))
        == digest(_scene_identity(actual_scene)),
        'VERIFY_HOST_SCENE_CHANGED',
    )
    require(
        hashlib.sha256(path.read_bytes()).hexdigest() == sha,
        'VERIFY_CHECKPOINT_CHANGED_DURING_VERIFICATION',
    )
    passed = full['matches'] and host_match['matches'] and all(raw_comparison.values())
    return {
        'kind': 'new_verification_of_recorded_raw_restore',
        'status': 'verified_observed_restoration' if passed else 'observation_mismatch',
        'sdk_calls': 0,
        'db_writes': 0,
        'historical_final_job_state': job['state'],
        'historical_result_unchanged': True,
        'saved_alias_expectation': expected,
        'raw_comparison': raw_comparison,
        'full_snapshot_comparison': full,
        'host_snapshot_comparison': host_match,
        'native_receipt_count': len(history),
        'final_native_receipt_count': len(new),
        'native_receipts': [pin(r) for r in history],
        'host_revoked_controls': [second['cancellation_chain'][0], second_cancellation_ref],
        'readback_ref': readback_ref,
        'authority_ref': authority_ref,
        'current_instance': instance.to_dict(),
        'source_hash_evidence': {
            'signed_checkpoint_sha256': sha,
            'signed_restore_grant_sha256': grant['checkpoint_sha256'],
            'current_checkpoint_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'native_import_attested_content_hash': False,
        },
        'scope': (
            'observed_full_snapshot_and_GetFabricInfo_properties_no_hidden_physical_or_texture'
        ),
        'normal_close_authorized': False,
        'document_trust_unchanged': True,
        'verifier_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
