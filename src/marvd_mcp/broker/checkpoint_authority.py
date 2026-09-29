"""Durable own-fixture checkpoint provenance; never retrospectively attest asset bytes."""

import hashlib
import os
import sqlite3
import time
from pathlib import Path

from ..fabric_checkpoint import (
    FabricCatalogCheckpoint,
    checked_catalog,
    material_properties,
    returned,
)
from ..shared.codec import (  # noqa: F401 - re-exported
    NativeCodec,
    canonical_bytes,
    digest,
    loads,
    sign,
    verify,
)
from .no_entry_settlement import _authenticated_stored


def require(value, reason):
    if not value:
        raise ValueError(reason)


def dispatcher_for(session):
    from ..ipc_v4 import CommandPaths, DispatcherClientV4
    from ..state.execution import ExecutionStore

    context = session.bridge.job_context or {}
    return DispatcherClientV4(
        CommandPaths(session.bridge.root / 'queue', session.instance),
        ExecutionStore(session.bridge.database),
        secret=session.bridge.secret,
        broker_id=context['broker_instance_id'],
        epoch=context['broker_epoch'],
        authority_root=str(session.bridge.verify_authority_root()),
        trigger=None,
        clock=time.time,
        monotonic=time.monotonic,
        sleep=time.sleep,
    )


def authenticated_history(client):
    """Authenticate the complete physical-instance queue, not caller-supplied projections."""
    with sqlite3.connect(
        Path(client.execution.database.path).resolve().as_uri() + '?mode=ro', uri=True
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        for table in ('requests', 'actions', 'journal'):
            require(
                db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0,
                'RECOVERY_LEGACY_HISTORY_PRESENT',
            )
        rows = db.execute('SELECT * FROM commands_v4 ORDER BY rowid').fetchall()
        require(rows, 'RECOVERY_HISTORY_REQUIRED')
        history = []
        for row in rows:
            require(
                row['instance_process_key'] == client.paths.instance.key
                and row['plugin_nonce'] == client.paths.instance.plugin_session_nonce,
                'RECOVERY_OTHER_INSTANCE',
            )
            receipt, sha = _authenticated_stored(db, client, row)
            require(
                client.paths.file('commands', row['request_id']).read_bytes()
                == bytes(row['raw_bytes'])
                and hashlib.sha256(
                    client.paths.file('receipts', row['request_id']).read_bytes()
                ).hexdigest()
                == sha,
                'RECOVERY_QUEUE_BYTES_CHANGED',
            )
            history.append(
                {
                    'command': loads(bytes(row['raw_bytes'])),
                    'receipt': receipt,
                    'receipt_sha256': sha,
                    'created_at': row['created_at'],
                    'policy_hash': row['policy_hash'],
                }
            )
        ids = {r['receipt']['request_id'] for r in history}
        for table in ('permits_v4', 'receipts_v4', 'execution_events_v4'):
            require(
                {r[0] for r in db.execute('SELECT request_id FROM ' + table)} == ids,
                'RECOVERY_ORPHAN_EXECUTION_HISTORY',
            )
        require(
            {p.stem for p in client.paths.commands.glob('*.json')} == ids
            and {p.name.removesuffix('.v4.json') for p in client.paths.receipts.glob('*.v4.json')}
            == ids,
            'RECOVERY_UNBOUND_QUEUE_HISTORY',
        )
        require(
            all(
                p.parent.parent.parent.name == client.paths.instance.key
                for p in client.paths.root.glob('*/v4/commands/*.json')
            ),
            'RECOVERY_OTHER_QUEUE_INSTANCE',
        )
        return history


def pin(row):
    r = row['receipt']
    return {
        'request_id': r['request_id'],
        'command_sha256': r['command_sha256'],
        'receipt_sha256': row['receipt_sha256'],
    }


def checkpoint_row(history, request_id):
    matches = [r for r in history if r['receipt']['request_id'] == request_id]
    require(len(matches) == 1, 'RECOVERY_CHECKPOINT_REQUEST_MISSING')
    row = matches[0]
    receipt = row['receipt']
    op = row['command']['operation']
    require(
        op['capability_id'] == 'workflow.checkpoint'
        and op['kind'] == 'workflow'
        and op['workflow'] == 'checkpoint'
        and receipt['native_entry_state'] == 'returned'
        and receipt['return_kind'] == 'synchronous'
        and receipt['api_outcome'] == 'success'
        and receipt['effect_state'] == 'applied'
        and receipt['postcondition_state'] == 'passed'
        and receipt['operation_result']['native_started'] is True,
        'RECOVERY_CHECKPOINT_NOT_VERIFIED',
    )
    path = Path(op['kwargs']['path']).resolve()
    assets = [a for a in receipt['artifacts'] if Path(a['path']).resolve() == path]
    require(
        len(assets) == 1 and assets[0].get('sha256'), 'RECOVERY_CHECKPOINT_SIGNED_DIGEST_REQUIRED'
    )
    require(
        path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == assets[0]['sha256'],
        'RECOVERY_CHECKPOINT_CHANGED',
    )
    return row, path, assets[0]['sha256']


def validate_catalog(catalog, history, checkpoint, *, durable=False):
    """Unsigned captures need signed content digests.

    Durable broker capture pins replace that gap.
    """
    require(
        catalog.get('complete') is True and catalog.get('schema_version') == 1,
        'RECOVERY_CATALOG_INCOMPLETE',
    )
    entries = checked_catalog(catalog['entries'])
    require(
        len(entries) <= 1 and (not entries or entries[0]['index'] == 0),
        'RECOVERY_ONLY_EMPTY_FIXTURE_SUPPORTED',
    )
    before = history[: history.index(checkpoint)]
    by_id = {r['receipt']['request_id']: r for r in before}
    for entry in entries:
        info = by_id.get(entry['information_receipt']['request_id'])
        export = by_id.get(entry['export_receipt']['request_id'])
        require(info is not None and export is not None, 'RECOVERY_CATALOG_RECEIPTS_MISSING')
        for row in (info, export):
            require(
                row['receipt']['job_id'] == checkpoint['receipt']['job_id']
                and row['receipt']['document_id'] == checkpoint['receipt']['document_id']
                and row['receipt']['document_generation']
                == checkpoint['receipt']['document_generation'],
                'RECOVERY_CATALOG_SCOPE_MISMATCH',
            )
        require(
            info['command']['operation']['capability_id'] == 'api.fabric_api.GetFabricInfo'
            and info['command']['operation']['args'] == [entry['index']]
            and returned(info['receipt']['operation_result']) == entry['information']
            and material_properties(entry['information']) == entry['properties'],
            'RECOVERY_CATALOG_INFORMATION_MISMATCH',
        )
        path = Path(entry['path']).resolve()
        require(
            export['command']['operation']['capability_id'] == 'api.fabric_api.ExportZFabW'
            and export['command']['operation']['args'] == [str(path), entry['index']]
            and Path(returned(export['receipt']['operation_result'])).resolve() == path,
            'RECOVERY_CATALOG_EXPORT_MISMATCH',
        )
        if not durable:
            assets = [
                a for a in export['receipt']['artifacts'] if Path(a['path']).resolve() == path
            ]
            require(
                len(assets) == 1 and assets[0].get('sha256'),
                'RECOVERY_SIGNED_FABRIC_DIGEST_UNAVAILABLE',
            )
            require(assets[0]['sha256'] == entry['sha256'], 'RECOVERY_CATALOG_SIGNED_HASH_MISMATCH')
        require(
            path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == entry['sha256'],
            'RECOVERY_FABRIC_ASSET_CHANGED',
        )
    fabric_reads = [
        r for r in before if r['command']['operation']['capability_id'] == 'workflow.list_fabrics'
    ]
    require(fabric_reads, 'RECOVERY_CATALOG_RECEIPTS_MISSING')
    if not entries:
        # In particular, [] in an unsigned capture is not evidence of an empty catalog.
        # Retain the original signed observations in the registration history and bind
        # the last read of each kind to this exact checkpoint's owner and document.
        observations = {}
        for capability in (
            'workflow.list_fabrics',
            'workflow.list_patterns',
            'workflow.scene_info',
        ):
            reads = [r for r in before if r['command']['operation']['capability_id'] == capability]
            require(reads, 'RECOVERY_EMPTY_OBSERVATION_MISSING')
            observed = reads[-1]
            require(
                all(
                    observed['receipt'][field] == checkpoint['receipt'][field]
                    for field in (
                        'job_id',
                        'document_id',
                        'document_generation',
                        'physical_instance_key',
                        'plugin_nonce',
                        'config_sha256',
                    )
                ),
                'RECOVERY_CATALOG_SCOPE_MISMATCH',
            )
            require(
                observed['receipt']['native_entry_state'] == 'returned'
                and observed['receipt']['return_kind'] == 'synchronous'
                and observed['receipt']['effect_state'] == 'none',
                'RECOVERY_EMPTY_OBSERVATION_UNCONFIRMED',
            )
            observations[capability] = returned(observed['receipt']['operation_result'])
        fabrics = checked_catalog(observations['workflow.list_fabrics'])
        scene = observations['workflow.scene_info']
        require(
            observations['workflow.list_patterns'] == []
            and type(scene.get('pattern_count')) is int
            and scene['pattern_count'] == 0
            and type(scene.get('fabric_count')) is int
            and scene['fabric_count'] == len(entries),
            'RECOVERY_ONLY_EMPTY_FIXTURE_SUPPORTED',
        )
        require(
            [{'index': r['index'], 'name': r['name']} for r in fabrics]
            == [{'index': e['index'], 'name': e['name']} for e in entries],
            'RECOVERY_CATALOG_NAMES_MISMATCH',
        )
    else:
        require(
            [
                {'index': r['index'], 'name': r['name']}
                for r in returned(fabric_reads[-1]['receipt']['operation_result'])
            ]
            == [{'index': e['index'], 'name': e['name']} for e in entries],
            'RECOVERY_CATALOG_NAMES_MISMATCH',
        )


def persist_envelope(root, kind, value, secret):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    envelope = {'kind': kind, 'recorded_at': time.time(), 'value': value}
    envelope['signature'] = sign(envelope, secret)
    raw = canonical_bytes(envelope)
    path = root / (digest(envelope) + '.json')
    with path.open('xb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw)}


def register_fixture_checkpoint(session, checkpoint):
    """Called synchronously before the FIRST scene mutation, while the fixture owns its writer."""
    from .ownership import validate_policy_grant
    from .store import JobStore

    client = dispatcher_for(session)
    history = authenticated_history(client)
    request_id = checkpoint['result']['request_id']
    row, path, sha = checkpoint_row(history, request_id)
    context = session.bridge.job_context or {}
    policy = context.get('policy_grant') or {}
    policy_hash = validate_policy_grant(policy)
    require(
        policy.get('mutation') is True
        and policy.get('fixture_ref')
        and row['receipt']['job_id'] == context.get('job_id'),
        'RECOVERY_OWNED_JOB_REQUIRED',
    )
    require(
        checkpoint['valid'] is True
        and checkpoint['sha256'] == sha
        and checkpoint['instance'] == session.instance.to_dict()
        and checkpoint['document_id'] == session.document_id,
        'RECOVERY_CHECKPOINT_SCOPE_MISMATCH',
    )
    require(
        path.parent == (session.bridge.root / 'checkpoints').resolve(),
        'RECOVERY_CHECKPOINT_ROOT_MISMATCH',
    )
    # A fresh owned document may have no fabric, or one native default fabric.
    snapshot_fabrics = checked_catalog(checkpoint['snapshot']['fabrics'])
    require(
        checkpoint['snapshot']['patterns'] == [] and len(snapshot_fabrics) <= 1,
        'RECOVERY_ONLY_EMPTY_FIXTURE_SUPPORTED',
    )
    FabricCatalogCheckpoint(session).validate(checkpoint['fabric_catalog'])
    validate_catalog(checkpoint['fabric_catalog'], history, row, durable=True)
    require(
        [{'index': r['index'], 'name': r['name']} for r in snapshot_fabrics]
        == [
            {'index': r['index'], 'name': r['name']}
            for r in checkpoint['fabric_catalog']['entries']
        ],
        'RECOVERY_CATALOG_NAMES_MISMATCH',
    )
    for item in history:
        require(
            item['receipt']['api_outcome'] == 'success'
            and item['receipt']['effect_state'] in {'none', 'applied'}
            and item['receipt']['postcondition_state'] in {'passed', 'not_applicable'},
            'RECOVERY_REGISTRATION_PRIOR_UNKNOWN',
        )
        op = item['command']['operation']
        binding = session.bridge.bindings.get(op['capability_id'], {})
        require(
            binding.get('contract_sha256') == item['receipt']['contract_sha256'],
            'RECOVERY_CONTRACT_MISMATCH',
        )
        require(
            set(binding.get('effects', [])) <= {'scene_read', 'file_write'},
            'RECOVERY_REGISTRATION_AFTER_MUTATION',
        )
        if item['receipt']['job_id'] == context['job_id']:
            require(item['policy_hash'] == policy_hash, 'RECOVERY_POLICY_MISMATCH')
    store = JobStore(client.authority_root)
    require(
        store.status(context['job_id'])['state'] == 'running',
        'RECOVERY_REGISTRATION_JOB_NOT_RUNNING',
    )
    value = {
        'checkpoint': checkpoint,
        'document_generation': session.document_generation,
        'instance': session.instance.to_dict(),
        'job_context': context,
        'config_sha256': session.bridge.config_sha256,
        'bundle_id': session.bridge.deployment['bundle_id'],
        'original_receipts': [pin(r) for r in history],
    }
    ref = persist_envelope(
        store.root / 'fixture-checkpoints',
        'fixture_checkpoint_registered_before_mutation',
        value,
        client.secret,
    )
    with store.connect() as db:
        store._event(db, context['job_id'], 'fixture_checkpoint_registered', ref)
    return ref
