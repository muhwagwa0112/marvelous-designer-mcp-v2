"""Preserve current owned interrupted-state files before restoring the original checkpoint.

This certifies retained SDK artifacts/observables, NOT original material equality or hidden
fidelity.
"""

import hashlib
import json
import time
import zipfile
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from uuid import UUID, uuid4

from ..fabric_checkpoint import FabricCatalogCheckpoint, material_properties, operation, returned
from ..scene.restoration import compare_restored_snapshot
from ..shared.codec import digest
from ..shared.fence import InstanceGuard
from .checkpoint_authority import checkpoint_row, persist_envelope, pin, require, validate_catalog
from .registered_prefix_recovery import prefix_history, prepare_registered_prefix_recovery
from .registered_recovery import _verify_restore_receipts
from .registered_recovery_evidence import (
    native_snapshot,
    observation_from_history,
    read_registered_ref,
    scene_equal,
)

PURPOSE = 'preserve_interrupted_owned_fixture_then_restore_original'


def _ref(path):
    path = Path(path).resolve()
    raw = path.read_bytes()
    return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw)}


def _unchanged(refs):
    for ref in refs:
        require(_ref(ref['path']) == ref, 'PRESERVATION_PROTECTED_BYTES_CHANGED')


def _source_refs(ownership, proof):
    from ..policy.fixture_refs import manifest_digest
    from ..workorder.policy import FIXTURE_MANIFEST_FILE, fixture_directory, load_fixture_manifest

    policy = proof['policy']
    manifest = load_fixture_manifest(ownership.store.root, policy['fixture_ref'])
    require(
        manifest and manifest_digest(manifest) == policy['fixture_manifest_sha256'],
        'PRESERVATION_SOURCE_MANIFEST_CHANGED',
    )
    source = Path(manifest['canonical_path'])
    require(_ref(source)['sha256'] == manifest['sha256'], 'PRESERVATION_SOURCE_CHANGED')
    refs = [
        _ref(source),
        _ref(
            fixture_directory(ownership.store.root, policy['fixture_ref']) / FIXTURE_MANIFEST_FILE
        ),
    ]
    for name, sha in (manifest.get('files') or {}).items():
        path = (Path(manifest['staging_root']) / name).resolve()
        require(
            path.is_relative_to(Path(manifest['staging_root']).resolve())
            and _ref(path)['sha256'] == sha,
            'PRESERVATION_SOURCE_CHANGED',
        )
        refs.append(_ref(path))
    cp = proof['checkpoint']
    refs.extend([_ref(cp['path']), _ref(Path(cp['fabric_catalog']['directory']) / 'capture.json')])
    refs.extend(_ref(e['path']) for e in cp['fabric_catalog']['entries'])
    return refs


def _same_current(session, proof, snapshot, scene, info, *, backup_path=None):
    anchor = proof['material_observation_comparison']
    require(
        session.document_id == proof['checkpoint']['document_id']
        and session.document_generation == proof['generation'],
        'PRESERVATION_DOCUMENT_CHANGED',
    )
    expected = native_snapshot(anchor['snapshot'])
    mapping = {r['index']: r['index'] for r in expected['fabrics']}
    require(
        compare_restored_snapshot(expected, native_snapshot(snapshot), mapping)['matches'],
        'PRESERVATION_OBSERVED_SCOPE_CHANGED',
    )
    require(
        material_properties(returned(info)) == anchor['material_projection'],
        'PRESERVATION_CURRENT_PROJECTION_CHANGED',
    )
    if backup_path is None:
        require(scene_equal(scene, anchor['scene']), 'PRESERVATION_SCENE_CHANGED')
    else:

        def strip(v):
            return {k: x for k, x in v.items() if k not in {'project_path', 'project_name'}}

        require(
            Path(scene['project_path']).resolve() == Path(backup_path).resolve()
            and scene['project_name'] == Path(backup_path).stem
            and strip(scene) == strip(anchor['scene']),
            'PRESERVATION_SAVE_ALIAS_CHANGED_SCOPE',
        )


def _structures(backup):
    from ..artifacts.paths import InspectionLimits, relative_name
    from ..artifacts.zprj import inspect_zprj

    limits = InspectionLimits()
    project = inspect_zprj(Path(backup['path']), limits)
    require(
        project.structure == 'passed' and project.reference_state != 'failed',
        'PRESERVATION_PROJECT_STRUCTURE_OR_CLOSURE_FAILED',
    )
    catalogs = []
    for entry in backup['fabric_catalog']['entries']:
        path = Path(entry['path'])
        require(path.stat().st_size <= limits.max_file_bytes, 'PRESERVATION_ARCHIVE_LIMIT')
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            names = [relative_name(i.filename.rstrip('/')) for i in members]
            require(
                members
                and len(members) <= limits.max_files
                and len(set(n.casefold() for n in names)) == len(names)
                and all(
                    not i.flag_bits & 1 and i.file_size <= limits.max_file_bytes for i in members
                )
                and sum(i.file_size for i in members) <= limits.max_total_bytes,
                'PRESERVATION_ARCHIVE_LIMIT_OR_LAYOUT',
            )
            require(archive.testzip() is None, 'PRESERVATION_ZFAB_CRC_FAILED')
        catalogs.append(
            {
                'path': str(path),
                'structure': 'passed',
                'scope': 'bounded_zip_member_crc_only',
                'semantics': 'unqualified',
            }
        )
    project_record = asdict(project)
    project_record['references'] = list(project.references)
    return {
        'project': project_record,
        'catalogs': catalogs,
        'hidden_properties_verified': False,
        'external_texture_closure_verified': False,
    }


def _backup_proof(session, client, proof, job_id, backup, history, protected, existed):
    require(
        backup.get('valid') is True and backup.get('reopen_verified') is False,
        'PRESERVATION_CHECKPOINT_UNCERTAIN',
    )
    path = Path(backup['path']).resolve()
    UUID(path.stem)
    require(
        path.parent == session.bridge.root / 'checkpoints'
        and str(path) not in existed
        and path != Path(proof['checkpoint']['path']).resolve(),
        'PRESERVATION_NEW_CHECKPOINT_REQUIRED',
    )
    catalog = backup['fabric_catalog']
    require(
        Path(catalog['directory']).resolve()
        == session.bridge.output_roots[0] / 'checkpoint-fabrics' / path.stem,
        'PRESERVATION_NEW_CATALOG_SCOPE',
    )
    require(
        all(str(Path(e['path']).resolve()) not in existed for e in catalog['entries']),
        'PRESERVATION_OVERWRITE_FORBIDDEN',
    )
    FabricCatalogCheckpoint(session).validate(catalog)
    row, saved, sha = checkpoint_row(history, backup['result']['request_id'])
    require(
        saved == path
        and sha == backup['sha256']
        and backup['document_id'] == proof['checkpoint']['document_id']
        and backup['instance'] == session.instance.to_dict(),
        'PRESERVATION_CHECKPOINT_BINDING_CHANGED',
    )
    validate_catalog(catalog, history, row, durable=False)
    require(
        catalog['entries'][0]['properties']
        == proof['material_observation_comparison']['material_projection'],
        'PRESERVATION_CAPTURE_PROJECTION_CHANGED',
    )
    before = proof['original_receipts']
    require(
        [pin(r) for r in history[: len(before)]] == before, 'PRESERVATION_ORIGINAL_HISTORY_CHANGED'
    )
    rows = history[len(before) :]
    saves = []
    exports = []
    for item in rows:
        r = item['receipt']
        op = item['command']['operation']
        b = session.bridge.bindings.get(op['capability_id'], {})
        require(
            r['job_id'] == job_id
            and r['document_id'] == proof['checkpoint']['document_id']
            and r['document_generation'] == proof['generation']
            and r['config_sha256'] == session.bridge.config_sha256
            and r['contract_sha256'] == b.get('contract_sha256')
            and all(op[k] == b.get(k) for k in ('kind', 'module', 'function', 'workflow'))
            and r['native_entry_state'] == 'returned'
            and r['return_kind'] == 'synchronous'
            and r['transport_state'] == 'responded'
            and r['api_outcome'] == 'success'
            and r['operation_result']['native_started'] is True,
            'PRESERVATION_NATIVE_SCOPE_OR_OUTCOME_CHANGED',
        )
        cap = op['capability_id']
        if cap == 'workflow.checkpoint':
            saves.append(item)
            require(item is row or pin(item) == pin(row), 'PRESERVATION_EXTRA_SAVE')
        elif cap == 'api.fabric_api.ExportZFabW':
            require(
                r['effect_state'] == 'applied' and r['postcondition_state'] == 'passed',
                'PRESERVATION_EXPORT_UNVERIFIED',
            )
            exports.append(item)
        else:
            require(
                cap
                in {
                    'workflow.runtime_manifest',
                    'workflow.scene_info',
                    'workflow.list_patterns',
                    'workflow.list_fabrics',
                    'api.fabric_api.GetFabricInfo',
                }
                and b['effects'] == ['scene_read']
                and r['effect_state'] == 'none'
                and r['postcondition_state'] == 'not_applicable',
                'PRESERVATION_UNEXPECTED_MUTATION',
            )
    require(
        len(saves) == 1
        and {r['receipt']['request_id'] for r in exports}
        == {e['export_receipt']['request_id'] for e in catalog['entries']},
        'PRESERVATION_EXPORT_SET_CHANGED',
    )
    observed, _ = observation_from_history(
        history[: history.index(row)], session.instance, proof['checkpoint']['document_id']
    )
    mapping = {r['index']: r['index'] for r in backup['snapshot']['fabrics']}
    require(
        compare_restored_snapshot(native_snapshot(backup['snapshot']), observed, mapping)[
            'matches'
        ],
        'PRESERVATION_BACKUP_SNAPSHOT_UNAUTHENTICATED',
    )
    require(
        compare_restored_snapshot(
            native_snapshot(proof['material_observation_comparison']['snapshot']),
            native_snapshot(backup['snapshot']),
            mapping,
        )['matches'],
        'PRESERVATION_BACKUP_SCOPE_DRIFT',
    )
    refs = [
        _ref(path),
        _ref(Path(catalog['directory']) / 'capture.json'),
        *[_ref(e['path']) for e in catalog['entries']],
    ]
    structure = _structures(backup)
    _unchanged(refs)
    _unchanged(protected)
    return {
        'complete': True,
        'backup': backup,
        'artifact_refs': refs,
        'structure': structure,
        'native_receipts': [pin(r) for r in rows],
        'reopen_verified': False,
        'scope': 'SDK_saved_project_plus_entire_catalog_bytes_and_observed_scope',
        'current_material_original_match': False,
        'current_material_untampered_claimed': False,
    }


def prepare_preserving_prefix_recovery(
    *, session, client, ownership, registration_ref, host_control_ref, observation_ref
):
    proof = prepare_registered_prefix_recovery(
        session=session,
        client=client,
        ownership=ownership,
        registration_ref=registration_ref,
        host_control_ref=host_control_ref,
        observation_ref=observation_ref,
    )
    require(
        proof['material_observation_comparison']['scope_comparison']['matches'],
        'PRESERVATION_FOREIGN_OR_DRIFTED_SCOPE',
    )
    require(
        proof['material_observation_comparison']['checkpoint_material_comparison']['equal']
        is False,
        'PRESERVATION_DIFFERENT_MATERIAL_BRANCH_REQUIRED',
    )
    return {
        'purpose': PURPOSE,
        'proof': proof,
        'protected_refs': _source_refs(ownership, proof),
        'backup_required_before_import': True,
        'material_original_match': False,
        'restore_authorized': False,
    }


def _inventory(session):
    return {str(p.resolve()) for p in (session.bridge.root / 'checkpoints').glob('*.zprj')} | {
        str(p.resolve())
        for p in (session.bridge.output_roots[0] / 'checkpoint-fabrics').glob('*/*')
        if p.is_file()
    }


def preserve_and_restore_registered_prefix(
    *, session, client, ownership, registration_ref, host_control_ref, observation_ref
):
    from ..native_runtime import NativeSession
    from .worker import issue_job_restore_grant

    require(
        isinstance(session, NativeSession) and session.bridge.job_context is None,
        'PRESERVATION_ORIGINAL_IDLE_SESSION_REQUIRED',
    )
    guard = InstanceGuard.for_instance(session.instance.to_dict(), timeout_ms=0)
    acquired = guard.acquire()
    require(acquired.acquired, 'PRESERVATION_GUARD_BUSY')
    stack = ExitStack()
    started = False
    job_id = None
    backup_ref = None
    grant_before = session.bridge.restore_grant
    existed = _inventory(session)
    try:
        require(not acquired.abandoned, 'PRESERVATION_ABANDONED_GUARD')
        prepared = prepare_preserving_prefix_recovery(
            session=session,
            client=client,
            ownership=ownership,
            registration_ref=registration_ref,
            host_control_ref=host_control_ref,
            observation_ref=observation_ref,
        )
        proof = prepared['proof']
        protected = prepared['protected_refs']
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
                'PRESERVATION_OTHER_JOB_ACTIVE',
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
                    'recovery.preserved_registered_fixture',
                    json.dumps(
                        {
                            'purpose': PURPOSE,
                            'registration_ref': registration_ref,
                            'observation_ref': observation_ref,
                        }
                    ),
                    now,
                    now,
                ),
            )
            require(
                db.execute(
                    "UPDATE ownership SET workflow_job_id=? WHERE instance_key=? AND "
                    "native_state='idle' AND workflow_job_id IS NULL",
                    (job_id, session.instance.key),
                ).rowcount
                == 1,
                'PRESERVATION_OWNER_CHANGED',
            )
            ownership._event(
                db,
                session.instance.key,
                'registered_checkpoint_recovery_started',
                {'registration_ref': registration_ref, 'job_id': job_id, 'purpose': PURPOSE},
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
        scene = session.read('scene_info')
        info = session.call(operation('GetFabricInfo', [0]))
        _same_current(session, proof, current, scene, info)
        backup = session.checkpoint({'purpose': PURPOSE, 'registration_ref': registration_ref})
        return_ref = persist_envelope(
            ownership.store.root / 'preserved-prefix-recovery',
            'preservation_checkpoint_return',
            {'job_id': job_id, 'backup': backup},
            client.secret,
        )
        require(backup.get('valid') is True, 'PRESERVATION_CHECKPOINT_UNCERTAIN')
        post = session.inspect().value
        post_scene = session.read('scene_info')
        post_info = session.call(operation('GetFabricInfo', [0]))
        _same_current(session, proof, post, post_scene, post_info, backup_path=backup['path'])
        history = prefix_history(client, proof)
        preservation = _backup_proof(
            session, client, proof, job_id, backup, history, protected, existed
        )
        backup_ref = persist_envelope(
            ownership.store.root / 'preserved-prefix-recovery',
            'interrupted_fixture_preserved',
            {
                'job_id': job_id,
                'return_ref': return_ref,
                'preservation': preservation,
                'post_save_scene': post_scene,
                'post_save_snapshot': post,
                'source_proof': proof,
                'protected_refs': protected,
            },
            client.secret,
        )
        # Rehash both independent preserved files and original inputs immediately before authority.
        _unchanged(preservation['artifact_refs'])
        _unchanged(protected)
        FabricCatalogCheckpoint(session).validate(proof['checkpoint']['fabric_catalog'])
        restore_proof = {**proof, 'original_receipts': [pin(r) for r in history]}
        record = {
            'checkpoint': proof['checkpoint'],
            'snapshot': post,
            'approval_scope': session.approval_scope(
                {'plan_sha256': digest(proof['checkpoint']), 'output_path': None}, post
            ),
        }
        session.bridge.restore_grant = issue_job_restore_grant(
            record, binding=context, bridge=session.bridge
        )
        authority = persist_envelope(
            ownership.store.root / 'preserved-prefix-recovery',
            'preserved_original_restore_authority',
            {
                'job_id': job_id,
                'preservation_ref': backup_ref,
                'restore_proof': restore_proof,
                'grant': session.bridge.restore_grant,
            },
            client.secret,
        )
        session.authorize_restore(record)
        _unchanged(preservation['artifact_refs'])
        _unchanged(protected)
        restored = session.restore(proof['checkpoint'])
        restore_return = persist_envelope(
            ownership.store.root / 'preserved-prefix-recovery',
            'preserved_original_restore_return',
            {'job_id': job_id, 'authority_ref': authority, 'restore': restored},
            client.secret,
        )
        require(
            restored.get('valid') is True
            and restored.get('fabric_catalog', {}).get('status') == 'completed',
            'PRESERVATION_ORIGINAL_RESTORE_UNVERIFIED',
        )
        after = session.inspect().value
        after_scene = session.read('scene_info')
        history = prefix_history(client, proof)
        verified = _verify_restore_receipts(
            session, client, restore_proof, job_id, restored, after, after_scene, history
        )
        _unchanged(preservation['artifact_refs'])
        _unchanged(protected)
        result = {
            'status': 'original_observables_restored_interrupted_artifacts_preserved',
            'purpose': PURPOSE,
            'preservation_ref': backup_ref,
            'preservation_artifact_refs': preservation['artifact_refs'],
            'authority_ref': authority,
            'restore_return_ref': restore_return,
            'restore_verification': verified,
            'original_material_comparison': proof['material_observation_comparison'][
                'checkpoint_material_comparison'
            ],
            'original_job_id': proof['original_job_id'],
            'original_job_unchanged': True,
            'document_trust_unchanged': True,
            'material_untampered_claimed': False,
            'backup_reopen_verified': False,
        }
        result['verification_ref'] = persist_envelope(
            ownership.store.root / 'preserved-prefix-recovery',
            'preserved_prefix_recovery_verified',
            result,
            client.secret,
        )
        ownership.store.transition(job_id, 'completed', result=result)
        return result
    except Exception as error:
        if started:
            diagnostic = {
                'job_id': job_id,
                'reason_code': str(error),
                'preservation_ref': backup_ref,
                'residual_file_candidates': sorted(_inventory(session) - existed),
                'residual_candidates_are_not_verified_preservation': True,
                'wake_evidence': getattr(session, 'wake_evidence', None),
                'no_retry': True,
                'original_job_unchanged': True,
            }
            ref = persist_envelope(
                ownership.store.root / 'preserved-prefix-recovery',
                'preserved_prefix_recovery_failed',
                diagnostic,
                client.secret,
            )
            ownership.store.transition(
                job_id,
                'unknown',
                result={
                    'reason_code': str(error),
                    'diagnostic_ref': ref,
                    'preservation_ref': backup_ref,
                },
            )
        raise
    finally:
        if guard.held:
            guard.release()
        session.bridge.restore_grant = grant_before
        stack.close()
        if started:
            ownership.release_workflow(session.instance.key, job_id)


def _verified_chain(client, ownership, verification_ref):
    root = ownership.store.root / 'preserved-prefix-recovery'
    value = read_registered_ref(
        verification_ref, client.secret, root, 'preserved_prefix_recovery_verified'
    )['value']
    require(
        value['status'] == 'original_observables_restored_interrupted_artifacts_preserved'
        and value['purpose'] == PURPOSE
        and value['original_material_comparison']['equal'] is False
        and value['material_untampered_claimed'] is False
        and value['backup_reopen_verified'] is False,
        'PRESERVED_CLOSE_RESULT_SCOPE',
    )
    preserved = read_registered_ref(
        value['preservation_ref'], client.secret, root, 'interrupted_fixture_preserved'
    )['value']
    authority = read_registered_ref(
        value['authority_ref'], client.secret, root, 'preserved_original_restore_authority'
    )['value']
    returned_restore = read_registered_ref(
        value['restore_return_ref'], client.secret, root, 'preserved_original_restore_return'
    )['value']
    backup_return = read_registered_ref(
        preserved['return_ref'], client.secret, root, 'preservation_checkpoint_return'
    )['value']
    require(
        authority['preservation_ref'] == value['preservation_ref']
        and returned_restore['authority_ref'] == value['authority_ref']
        and preserved['job_id']
        == authority['job_id']
        == returned_restore['job_id']
        == backup_return['job_id']
        and backup_return['backup'] == preserved['preservation']['backup'],
        'PRESERVED_CLOSE_CHAIN_CHANGED',
    )
    return value, preserved, authority, returned_restore


def preserved_terminal_history(*, client, ownership, verification_ref):
    """Authenticated native rows plus the original separately verified prefix revocation."""
    _, preserved, _, _ = _verified_chain(client, ownership, verification_ref)
    return prefix_history(client, preserved['source_proof'])


def _verify_preserved_records(
    *, session, client, ownership, verification_ref, _terminal_context=None
):
    """Reauthenticate actual preserved-prefix schema; no SDK, job mutation, or trust promotion."""
    from ..shared.bootstrap import verify_bundle
    from ..shared.config_codec import compute_config_digest, load_bridge_config, read_secret
    from ..shared.fence import physical_instance_key
    from .prefix_material_observation import validate_observation_suffix
    from .registered_recovery_evidence import observation_from_history
    from .restore_grant import verify_restore_grant

    b = session.bridge
    i = session.instance
    require(
        client.paths.instance == i
        and Path(client.authority_root).resolve() == ownership.store.root.resolve()
        and Path(client.execution.database.path).resolve()
        == Path(b.database.path).resolve()
        == b.root / 'state-v3.sqlite3',
        'PRESERVED_CLOSE_ROOT_SCOPE',
    )
    cfg = load_bridge_config(b.deployment['sidecar_path'])
    require(
        read_secret(cfg) == client.secret == b.secret
        and compute_config_digest(cfg) == b.config_sha256,
        'PRESERVED_CLOSE_CONFIG_CHANGED',
    )
    verify_bundle(b.bundle_root, b.deployment['bundle_id'])
    value, preserved, authority, returned_restore = _verified_chain(
        client, ownership, verification_ref
    )
    job = ownership.store.status(authority['job_id'])
    source = preserved['source_proof']
    restore_proof = authority['restore_proof']
    cp = source['checkpoint']
    require(
        job['kind'] == 'recovery.preserved_registered_fixture'
        and job['state'] == 'completed'
        and job['result'] == {**value, 'verification_ref': verification_ref}
        and value['original_job_id'] == source['original_job_id']
        and ownership.store.status(source['original_job_id'])['state'] == 'unknown',
        'PRESERVED_CLOSE_JOB_CHANGED',
    )
    require(
        cp['instance'] == i.to_dict()
        and cp['document_id'] == session.document_id
        and session.document_generation == source['generation'] + 1,
        'PRESERVED_CLOSE_DOCUMENT_CHANGED',
    )
    registration = read_registered_ref(
        source['registration_ref'],
        client.secret,
        ownership.store.root / 'fixture-checkpoints',
        'fixture_checkpoint_registered_before_mutation',
    )['value']
    require(
        registration['checkpoint'] == cp
        and registration['job_context']['job_id'] == source['original_job_id']
        and registration['job_context']['policy_grant'] == source['policy']
        and registration['instance'] == i.to_dict()
        and registration['config_sha256'] == b.config_sha256,
        'PRESERVED_CLOSE_REGISTRATION_CHANGED',
    )
    with ownership.store.connect() as db:
        require(
            db.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[
                0
            ]
            == 0,
            'PRESERVED_CLOSE_JOB_PENDING',
        )
        owners = db.execute('SELECT * FROM ownership').fetchall()
        require(
            len(owners) == 1
            and owners[0]['instance_key'] == i.key
            and owners[0]['native_state'] == 'idle'
            and owners[0]['workflow_job_id'] is None,
            'PRESERVED_CLOSE_OWNER_UNSETTLED',
        )
        require(
            db.execute('SELECT COUNT(*) FROM permits').fetchone()[0] == 0,
            'PRESERVED_CLOSE_LEGACY_PERMIT',
        )
        docs = db.execute(
            'SELECT * FROM document_sessions WHERE document_id=?', (cp['document_id'],)
        ).fetchall()
        require(
            docs
            and all(
                d['generation'] == source['generation'] + 1
                and d['confirmed'] == 1
                and d['instance_process_key'] == physical_instance_key(i)
                and d['plugin_nonce'] == i.plugin_session_nonce
                for d in docs
            ),
            'PRESERVED_CLOSE_DOCUMENT_REGISTRY_CHANGED',
        )
    with b.database.connection() as db:
        require(
            db.execute('SELECT COUNT(*) FROM writers').fetchone()[0] == 0,
            'PRESERVED_CLOSE_WRITER_PRESENT',
        )
    history = prefix_history(client, source)
    count = len(restore_proof['original_receipts']) + len(
        value['restore_verification']['new_receipts']
    )
    extra = 0
    if _terminal_context is not None:
        from .terminal_inspection import _TerminalHistory

        require(
            type(_terminal_context) is _TerminalHistory, 'PRESERVED_CLOSE_TYPED_TERMINAL_REQUIRED'
        )
        extra = 5 * len(_terminal_context.job_ids)
        require(
            extra in {5, 10}
            and {r['receipt']['job_id'] for r in history[count:]} == _terminal_context.job_ids,
            'PRESERVED_CLOSE_TERMINAL_SCOPE',
        )
    require(len(history) == count + extra, 'PRESERVED_CLOSE_NEW_NATIVE_HISTORY')
    original_history = history[: len(source['original_receipts'])]
    observed = validate_observation_suffix(
        session=session,
        client=client,
        ownership=ownership,
        registration_ref=source['registration_ref'],
        host_control_ref=source['host_revocation_ref'],
        observation_ref=source['material_observation_ref'],
        history=original_history,
    )
    require(
        source
        == {
            **observed['prefix_proof'],
            'original_receipts': [pin(r) for r in original_history],
            'material_observation_ref': source['material_observation_ref'],
            'material_observation_comparison': observed['observed'],
        },
        'PRESERVED_CLOSE_SOURCE_PROOF_CHANGED',
    )
    backup_history = history[: len(restore_proof['original_receipts'])]
    require(
        restore_proof == {**source, 'original_receipts': [pin(r) for r in backup_history]},
        'PRESERVED_CLOSE_RESTORE_BOUNDARY_CHANGED',
    )
    _unchanged(preserved['protected_refs'])
    _unchanged(value['preservation_artifact_refs'])
    require(
        _source_refs(ownership, source) == preserved['protected_refs'],
        'PRESERVED_CLOSE_SOURCE_REFS_CHANGED',
    )
    backup = preserved['preservation']['backup']
    checked = _backup_proof(
        session,
        client,
        source,
        authority['job_id'],
        backup,
        backup_history,
        preserved['protected_refs'],
        {ref['path'] for ref in preserved['protected_refs']},
    )
    require(
        checked == preserved['preservation']
        and checked['artifact_refs'] == value['preservation_artifact_refs'],
        'PRESERVED_CLOSE_BACKUP_PROOF_CHANGED',
    )
    signed_snapshot, signed_scene = observation_from_history(backup_history, i, cp['document_id'])
    require(
        compare_restored_snapshot(
            native_snapshot(preserved['post_save_snapshot']), signed_snapshot, {0: 0}
        )['matches']
        and scene_equal(preserved['post_save_scene'], signed_scene),
        'PRESERVED_CLOSE_POST_SAVE_UNBOUND',
    )

    def nonidentity(s):
        return {k: v for k, v in s.items() if k not in {'project_path', 'project_name'}}

    require(
        Path(signed_scene['project_path']).resolve() == Path(backup['path']).resolve()
        and signed_scene['project_name'] == Path(backup['path']).stem
        and nonidentity(signed_scene)
        == nonidentity(source['material_observation_comparison']['scene']),
        'PRESERVED_CLOSE_SAVE_ALIAS_CHANGED',
    )
    info = [
        r
        for r in backup_history
        if r['command']['operation']['capability_id'] == 'api.fabric_api.GetFabricInfo'
        and r['receipt']['job_id'] == authority['job_id']
    ]
    require(
        info
        and material_properties(returned(info[-1]['receipt']['operation_result']))
        == source['material_observation_comparison']['material_projection'],
        'PRESERVED_CLOSE_POST_SAVE_MATERIAL_CHANGED',
    )
    grant = authority['grant']
    verify_restore_grant(
        grant,
        secret=client.secret,
        instance_key=i.key,
        document_id=cp['document_id'],
        document_generation=source['generation'],
        checkpoint=cp,
        fixture_ref=source['policy']['fixture_ref'],
        now=grant['issued_at'],
    )
    computed = _verify_restore_receipts(
        session,
        client,
        restore_proof,
        authority['job_id'],
        returned_restore['restore'],
        value['restore_verification']['restored_snapshot'],
        value['restore_verification']['restored_scene'],
        history[:count],
    )
    require(computed == value['restore_verification'], 'PRESERVED_CLOSE_RESTORE_EVIDENCE_CHANGED')
    require(
        computed['catalog_index_map'] == {'0': 0}, 'PRESERVED_CLOSE_CATALOG_MAPPING_UNSUPPORTED'
    )
    return {
        'status': 'verified_preserved_prefix_recovery',
        'baseline_kind': 'preserved_prefix_recovery',
        'verification_ref': verification_ref,
        'original_checkpoint': cp,
        'restored_snapshot': computed['restored_snapshot'],
        'restored_scene': computed['restored_scene'],
        'native_receipts': [pin(r) for r in history],
        'host_revocation_ref': source['host_revocation_ref'],
        'preservation_artifact_refs': value['preservation_artifact_refs'],
        'original_material_comparison': value['original_material_comparison'],
        'material_untampered_claimed': False,
        'backup_reopen_verified': False,
        'hidden_properties_verified': False,
        'external_texture_closure_verified': False,
        'normal_close_authorized': False,
        'global_trust_promoted': False,
    }


def verify_preserved_prefix_recovery(
    *, session, client, ownership, verification_ref, _terminal_context=None
):
    from ..shared.bootstrap import observe_process_identity

    observed = observe_process_identity(session.instance.pid)
    require(
        all(
            observed[k] == session.instance.to_dict()[k]
            for k in ('pid', 'process_created_at', 'executable_identity')
        ),
        'PRESERVED_CLOSE_PROCESS_CHANGED',
    )
    return _verify_preserved_records(
        session=session,
        client=client,
        ownership=ownership,
        verification_ref=verification_ref,
        _terminal_context=_terminal_context,
    )
