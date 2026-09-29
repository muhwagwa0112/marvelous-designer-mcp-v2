"""Exactly six successful fixture writes followed by one expired unentered pattern read.

Separate authority from failed Replace recovery. Never invent a failed mutation/receipt.
"""

import hashlib
import sqlite3
import time
from pathlib import Path

from ..fabric_checkpoint import FabricCatalogCheckpoint, returned
from ..scene.restoration import compare_restored_snapshot
from ..shared.codec import digest, loads
from ..shared.command_v4 import parse_command
from ..shared.fence import InstanceGuard
from ..shared.protocol import timestamp
from .checkpoint_authority import checkpoint_row, persist_envelope, pin, require, validate_catalog
from .no_entry_settlement import _authenticated_stored
from .registered_recovery_evidence import (
    _operation,
    native_snapshot,
    observation_from_history,
    read_registered_ref,
)

_TOKEN = object()
KIND = 'registered_fixture_prefix_read_revoked'


class _PrefixStop:
    def __init__(self, token, history, command, ref):
        require(token is _TOKEN, 'PREFIX_PRIVATE_PROOF_REQUIRED')
        self.history, self.command, self.ref = history, command, ref
        self.observation = None


def _history(client, request_id, *, control_ref=None):
    control = None
    if control_ref is not None:
        control = read_registered_ref(
            control_ref,
            client.secret,
            Path(client.authority_root) / 'registered-prefix-recovery',
            KIND,
        )['value']
        require(control['request_id'] == request_id, 'PREFIX_CONTROL_REQUEST_CHANGED')
    with sqlite3.connect(
        Path(client.execution.database.path).resolve().as_uri() + '?mode=ro', uri=True
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        for table in ('requests', 'actions', 'journal'):
            require(
                db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0,
                'PREFIX_LEGACY_HISTORY',
            )
        commands = db.execute('SELECT * FROM commands_v4 ORDER BY rowid').fetchall()
        matches = [r for r in commands if r['request_id'] == request_id]
        require(len(matches) == 1, 'PREFIX_STOP_MISSING')
        pending = matches[0]
        wire = loads(bytes(pending['raw_bytes']))
        parsed = parse_command(
            wire,
            client.secret,
            instance=client.paths.instance,
            authority_root=client.authority_root,
            authorize_entry=False,
            accepted_versions=client.accepted_versions,
        )
        f = parsed.fence
        require(
            wire['operation']
            == {
                'kind': 'workflow',
                'capability_id': 'workflow.list_patterns',
                'module': None,
                'function': None,
                'workflow': 'list_patterns',
                'args': [],
                'kwargs': {'details': True},
            },
            'PREFIX_STOP_NOT_READ_ONLY_PATTERN_INSPECTION',
        )
        scope = {
            'request_id': request_id,
            'permit_id': f.permit_id,
            'command_sha256': parsed.command_sha256,
            'instance_process_key': client.paths.instance.key,
            'plugin_nonce': client.paths.instance.plugin_session_nonce,
            'broker_id': client.broker_id,
            'epoch': client.epoch,
            'job_id': f.job_id,
            'step_id': 'workflow.list_patterns',
            'document_id': wire['document_id'],
            'document_generation': f.document_generation,
            'policy_hash': f.policy_grant_sha256,
        }
        require(
            all(pending[k] == v for k, v in scope.items())
            and f.broker_instance_id == client.broker_id
            and f.epoch == client.epoch,
            'PREFIX_STOP_SCOPE_CHANGED',
        )
        permit = db.execute('SELECT * FROM permits_v4 WHERE request_id=?', (request_id,)).fetchone()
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
        ps.update(physical_instance_key=client.paths.instance.key, grant_hash=f.policy_grant_sha256)
        state = 'revoked' if control else 'issued'
        require(
            permit is not None
            and all(permit[k] == v for k, v in ps.items())
            and permit['state'] == pending['state'] == state
            and permit['entered_at'] is None
            and pending['receipt_hash'] is None
            and pending['native_return_kind'] is None,
            'PREFIX_STOP_ENTERED_OR_UNSETTLED',
        )
        deadline = timestamp(wire['deadline_at'])
        require(
            permit['expires_at'] == deadline and deadline <= time.time(), 'PREFIX_STOP_NOT_EXPIRED'
        )
        require(
            not client.paths.file('markers', request_id).exists()
            and not client.paths.file('receipts', request_id).exists(),
            'PREFIX_STOP_NATIVE_EVIDENCE_PRESENT',
        )
        events = [
            dict(r)
            for r in db.execute(
                'SELECT * FROM execution_events_v4 WHERE request_id=? ORDER BY seq', (request_id,)
            )
        ]
        kinds = [r['kind'] for r in events]
        require(
            kinds
            in (
                (['issued', 'unknown', 'permit_revoked'], ['issued', 'permit_revoked'])
                if control
                else (['issued'], ['issued', 'unknown'])
            ),
            'PREFIX_STOP_EVENT_HISTORY_CHANGED',
        )
        if control:
            require(
                control['command_sha256'] == parsed.command_sha256
                and control['command_file_sha256']
                == hashlib.sha256(bytes(pending['raw_bytes'])).hexdigest()
                and control['scope'] == scope
                and control['events_after'] == events
                and control['original_events'] == events[:-1]
                and loads(events[-1]['detail_json'])
                == {'reason_code': 'EXPIRED_REGISTERED_FIXTURE_PREFIX_READ_CANCEL'}
                and deadline <= events[-1]['at'] <= control['cancel_recorded_at']
                and control['cancel_result'] == {'revoked': True, 'reason_code': None},
                'PREFIX_HOST_CONTROL_CHANGED',
            )
        history = []
        for row in commands:
            rid = row['request_id']
            require(
                row['instance_process_key'] == client.paths.instance.key
                and row['plugin_nonce'] == client.paths.instance.plugin_session_nonce
                and client.paths.file('commands', rid).read_bytes() == bytes(row['raw_bytes']),
                'PREFIX_FOREIGN_OR_CHANGED_COMMAND',
            )
            if rid == request_id:
                continue
            receipt, sha = _authenticated_stored(db, client, row)
            require(
                hashlib.sha256(client.paths.file('receipts', rid).read_bytes()).hexdigest() == sha,
                'PREFIX_RECEIPT_FILE_CHANGED',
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
        ids = {r['request_id'] for r in commands}
        native_ids = ids - {request_id}
        for table in ('permits_v4', 'execution_events_v4'):
            require(
                {r[0] for r in db.execute('SELECT request_id FROM ' + table)} == ids,
                'PREFIX_ORPHAN_STATE',
            )
        require(
            {r[0] for r in db.execute('SELECT request_id FROM receipts_v4')} == native_ids
            and {p.stem for p in client.paths.commands.glob('*.json')} == ids
            and {p.name.removesuffix('.v4.json') for p in client.paths.receipts.glob('*.v4.json')}
            == native_ids,
            'PREFIX_ORPHAN_QUEUE',
        )
        require(
            all(
                p.parent.parent.parent.name == client.paths.instance.key
                for p in client.paths.root.glob('*/v4/commands/*.json')
            ),
            'PREFIX_OTHER_INSTANCE_QUEUE',
        )
        if control:
            prefix = control['native_receipts']
            require(
                [pin(r) for r in history[: len(prefix)]] == prefix
                and commands[len(prefix)]['request_id'] == request_id,
                'PREFIX_ORIGINAL_HISTORY_CHANGED',
            )
        else:
            require(commands[-1]['request_id'] == request_id, 'PREFIX_PENDING_NOT_LAST')
        return history, {
            'wire': wire,
            'scope': scope,
            'events': events,
            'deadline': deadline,
            'control': control,
        }


def _proof(
    session, client, ownership, registration_ref, request_id, control_ref=None, observation_ref=None
):
    from .registered_recovery_evidence import authenticate_registered_checkpoint

    history, stop = _history(client, request_id, control_ref=control_ref)
    observation = None
    original_history = history
    if control_ref:
        require(
            stop['control']['registration_ref'] == registration_ref,
            'PREFIX_ADDITIONAL_HISTORY_OR_REGISTRATION_CHANGED',
        )
        count = len(stop['control']['native_receipts'])
        if observation_ref is None:
            require(len(history) == count, 'PREFIX_ADDITIONAL_HISTORY_OR_REGISTRATION_CHANGED')
        else:
            from .prefix_material_observation import validate_observation_suffix

            observation = validate_observation_suffix(
                session=session,
                client=client,
                ownership=ownership,
                registration_ref=registration_ref,
                host_control_ref=control_ref,
                observation_ref=observation_ref,
                history=history,
            )
            original_history = history[:count]
    else:
        require(observation_ref is None, 'PREFIX_OBSERVATION_REQUIRES_REVOCATION')
    typed = _PrefixStop(_TOKEN, original_history, stop, control_ref)
    typed.observation = observation
    proof = authenticate_registered_checkpoint(
        session=session,
        client=client,
        ownership=ownership,
        registration_ref=registration_ref,
        _prefix=typed,
    )
    if observation is not None:
        require(proof == observation['prefix_proof'], 'PREFIX_OBSERVATION_ORIGINAL_PROOF_CHANGED')
        proof = {
            **proof,
            'original_receipts': [pin(r) for r in history],
            'material_observation_ref': observation_ref,
            'material_observation_comparison': observation['observed'],
        }
    return proof


def compile_prefix_proof(
    session,
    client,
    ownership,
    registration_ref,
    envelope,
    history,
    tail,
    cp,
    policy,
    config,
    creation,
    stop,
):
    from ..workflows.fixture import FixtureRunner
    from .registered_recovery_evidence import READS

    runner = FixtureRunner(session, config)
    ctx = envelope['value']['job_context']
    generation = envelope['value']['document_generation']
    scope = stop.command['scope']
    wire = stop.command['wire']
    binding = session.bridge.bindings['workflow.list_patterns']
    require(
        scope['job_id'] == ctx['job_id']
        and scope['document_id'] == cp['document_id']
        and scope['document_generation'] == generation
        and scope['policy_hash'] == digest(policy)
        and wire['config_sha256'] == session.bridge.config_sha256
        and wire['contract_sha256'] == binding['contract_sha256']
        and binding['effects'] == ['scene_read'],
        'PREFIX_PENDING_AUTHORITY_CHANGED',
    )
    writes = [r for r in tail if r['command']['operation']['capability_id'] not in READS]
    require(len(writes) == 6, 'PREFIX_EXACT_SIX_WRITES_REQUIRED')
    created = []
    default = cp['snapshot']['fabrics'][0]['index']
    for pos, spec in enumerate(runner.patterns):
        create, name = writes[2 * pos : 2 * pos + 2]
        index = returned(create['receipt']['operation_result'])
        require(
            _operation(create) == runner._creation_operation(spec)
            and type(index) is int
            and index >= 0
            and index not in [p['index'] for p in created]
            and _operation(name)
            == runner._api('pattern_api', 'SetPatternPieceName', [index, spec['name']]),
            'PREFIX_COMPILED_CREATE_NAME_CHANGED',
        )
        created.append({'index': index, 'name': spec['name'], 'fabric_index': default})
    for pos, p in enumerate(created):
        require(
            _operation(writes[4 + pos])
            == runner._api('fabric_api', 'AssignFabricToPattern', [default, p['index'], 1]),
            'PREFIX_COMPILED_ASSIGN_CHANGED',
        )
    require(
        all(
            r['receipt']['api_outcome'] == 'success'
            and r['receipt']['effect_state'] == 'applied'
            and r['receipt']['postcondition_state'] == 'passed'
            for r in writes
        ),
        'PREFIX_UNCONFIRMED_MUTATION',
    )
    require(
        all(
            r['receipt']['api_outcome'] == 'success'
            and r['receipt']['effect_state'] in {'none', 'applied'}
            and r['receipt']['postcondition_state'] in {'passed', 'not_applicable'}
            for r in history
        ),
        'PREFIX_UNKNOWN_NATIVE_OUTCOME',
    )
    require(
        all(
            r in writes
            or session.bridge.bindings[r['command']['operation']['capability_id']]['effects']
            == ['scene_read']
            and r['receipt']['effect_state'] == 'none'
            for r in tail
        ),
        'PREFIX_OTHER_EFFECT',
    )
    require(
        not any(r['created_at'] > writes[-1]['created_at'] and r in writes for r in tail),
        'PREFIX_WRITE_ORDER_CHANGED',
    )
    checkpoint, _, _ = checkpoint_row(history, cp['result']['request_id'])
    FabricCatalogCheckpoint(session).validate(cp['fabric_catalog'])
    validate_catalog(cp['fabric_catalog'], history, checkpoint, durable=False)
    reconstructed, _ = observation_from_history(
        history[: history.index(checkpoint)], session.instance, cp['document_id']
    )
    mapping = {e['index']: e['index'] for e in cp['fabric_catalog']['entries']}
    require(
        compare_restored_snapshot(native_snapshot(cp['snapshot']), reconstructed, mapping)[
            'matches'
        ],
        'PREFIX_REGISTERED_SNAPSHOT_CHANGED',
    )
    current, scene = observation_from_history(history, session.instance, cp['document_id'])
    require(
        len(current['patterns']) == 2
        and sorted((p['index'], p['name']) for p in current['patterns'])
        == sorted((p['index'], p['name']) for p in created),
        'PREFIX_NAMED_PATTERNS_UNOBSERVED',
    )
    # Final inspection did not return. Only the exact signed passed AssignFabricToPattern
    # effects advance these assignments; fresh recovery inspection must verify the full snapshot.
    for row in current['patterns']:
        row['fabric_index'] = default
    require(current['fabrics'] == reconstructed['fabrics'], 'PREFIX_CATALOG_CHANGED')
    _, alias = observation_from_history(
        history[: len(envelope['value']['original_receipts'])], session.instance, cp['document_id']
    )
    require(
        Path(scene['project_path']).resolve() == Path(cp['path']).resolve()
        and Path(alias['project_path']).resolve() == Path(cp['path']).resolve(),
        'PREFIX_SCENE_PATH_CHANGED',
    )
    require(
        not any(
            e['kind'] == 'registered_checkpoint_recovery_started'
            and e['detail'].get('registration_ref') == registration_ref
            for e in ownership.events(session.instance.key)
        ),
        'REGISTERED_RECOVERY_ALREADY_ATTEMPTED',
    )
    return {
        'recovery_basis': 'compiled_six_write_prefix',
        'registration_ref': registration_ref,
        'original_job_id': ctx['job_id'],
        'checkpoint': cp,
        'generation': generation,
        'policy': policy,
        'original_receipts': [pin(r) for r in history],
        'host_revocation_ref': stop.ref,
        'stopped_read_request_id': scope['request_id'],
        'current_expected_snapshot': current,
        'current_expected_scene': scene,
        'saved_alias_scene': alias,
        'stop_after_properties': cp['fabric_catalog']['entries'][0]['properties'],
        'stop_after_catalog_sha256': digest(
            [{'index': r['index'], 'name': r['name']} for r in current['fabrics']]
        ),
        'created_patterns': created,
        'creation_identity': creation,
        'original_job_unchanged': True,
        'native_state_preserved': 'idle',
    }


def cancel_expired_registered_prefix_read(
    *, session, client, ownership, registration_ref, request_id
):
    """Volta-only execution: exact public CAS under InstanceGuard; no SDK or owner/job edits."""
    guard = InstanceGuard.for_instance(session.instance.to_dict(), timeout_ms=0)
    acquired = guard.acquire()
    require(acquired.acquired, 'PREFIX_GUARD_BUSY')
    try:
        require(not acquired.abandoned, 'PREFIX_ABANDONED_GUARD')
        proof = _proof(session, client, ownership, registration_ref, request_id)
        history, stop = _history(client, request_id)
        result = client.cancel_queued(
            request_id, reason_code='EXPIRED_REGISTERED_FIXTURE_PREFIX_READ_CANCEL'
        )
        require(result == {'revoked': True, 'reason_code': None}, 'PREFIX_CANCEL_CAS_REFUSED')
        with client.execution.database.connection() as db:
            events = [
                dict(r)
                for r in db.execute(
                    'SELECT * FROM execution_events_v4 WHERE request_id=? ORDER BY seq',
                    (request_id,),
                )
            ]
        value = {
            'request_id': request_id,
            'registration_ref': registration_ref,
            'scope': stop['scope'],
            'command_sha256': stop['scope']['command_sha256'],
            'command_file_sha256': hashlib.sha256(
                client.paths.file('commands', request_id).read_bytes()
            ).hexdigest(),
            'original_events': stop['events'],
            'events_after': events,
            'cancel_result': result,
            'cancel_recorded_at': time.time(),
            'native_receipts': proof['original_receipts'],
            'original_job_unchanged': True,
            'diagnostic_is_authority': False,
        }
        ref = persist_envelope(
            ownership.store.root / 'registered-prefix-recovery', KIND, value, client.secret
        )
        _history(client, request_id, control_ref=ref)
        return {
            'status': 'revoked_expired_registered_prefix_read',
            'host_control_ref': ref,
            'sdk_calls': 0,
        }
    finally:
        guard.release()


def prepare_registered_prefix_recovery(
    *, session, client, ownership, registration_ref, host_control_ref, observation_ref=None
):
    control = read_registered_ref(
        host_control_ref, client.secret, ownership.store.root / 'registered-prefix-recovery', KIND
    )['value']
    return _proof(
        session,
        client,
        ownership,
        registration_ref,
        control['request_id'],
        host_control_ref,
        observation_ref,
    )


def prefix_history(client, proof):
    history, _ = _history(
        client, proof['stopped_read_request_id'], control_ref=proof['host_revocation_ref']
    )
    return history


def recover_registered_prefix_checkpoint(
    *, session, client, ownership, registration_ref, host_control_ref, observation_ref=None
):
    from .registered_recovery import _recover_registered

    return _recover_registered(
        session=session,
        client=client,
        ownership=ownership,
        registration_ref=registration_ref,
        _prefix_control=host_control_ref,
        _prefix_observation=observation_ref,
    )


def inspect_registered_prefix_stop(*, session, client, ownership, registration_ref, request_id):
    """Read-only pre-CAS preview; not restore authority and no diagnostic-based inference."""
    guard = InstanceGuard.for_instance(session.instance.to_dict(), timeout_ms=0)
    acquired = guard.acquire()
    require(acquired.acquired, 'PREFIX_GUARD_BUSY')
    try:
        require(not acquired.abandoned, 'PREFIX_ABANDONED_GUARD')
        proof = _proof(session, client, ownership, registration_ref, request_id)
        return {
            'status': 'authenticated_prefix_awaiting_read_revocation',
            'restore_authorized': False,
            'sdk_calls': 0,
            'proof': proof,
        }
    finally:
        guard.release()
