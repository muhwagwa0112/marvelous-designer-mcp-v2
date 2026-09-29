"""Original-request settlement only; never publishes, wakes, or promotes job truth."""

from __future__ import annotations

import hashlib
import json

from ..shared.codec import canonical_bytes, digest, loads
from ..shared.command_v4 import parse_command, read_command, validate_receipt_v4
from ..shared.fence import InstanceGuard
from .no_entry_settlement import _authenticated_stored, _no_sdk_entry, reconcile_no_entry_receipts

INCIDENT_ID = 'MD-MCP-INCIDENT-20260927-r1'
REASON = 'INCIDENT_READ_ENTRY_REVOKED'


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _original(client, request_id):
    command = client.execution.command(request_id)
    permit = client.execution.permit(request_id)
    if command is None or permit is None:
        raise LookupError('ORIGINAL_COMMAND_OR_PERMIT_MISSING')
    raw = bytes(command['raw_bytes'])
    parsed = parse_command(
        loads(raw),
        client.secret,
        instance=client.paths.instance,
        authority_root=client.authority_root,
        authorize_entry=False,
        accepted_versions=client.accepted_versions,
    )
    _require(client.paths.file('commands', request_id).read_bytes() == raw, 'COMMAND_BYTES_CHANGED')
    fence = parsed.fence
    expected = {
        'request_id': request_id,
        'command_sha256': parsed.command_sha256,
        'broker_id': fence.broker_instance_id,
        'epoch': fence.epoch,
        'job_id': fence.job_id,
        'step_id': fence.step_id,
        'permit_id': fence.permit_id,
        'document_generation': fence.document_generation,
    }
    _require(
        parsed.request_id == request_id
        and all(command[k] == v and permit[k] == v for k, v in expected.items()),
        'COMMAND_PERMIT_SCOPE_MISMATCH',
    )
    _require(
        command['instance_process_key']
        == permit['physical_instance_key']
        == client.paths.instance.key
        and command['plugin_nonce'] == client.paths.instance.plugin_session_nonce
        and command['policy_hash'] == permit['grant_hash'] == fence.policy_grant_sha256
        and command['document_id'] == parsed.request_view['document_id'],
        'ORIGINAL_SCOPE_MISMATCH',
    )
    return command, permit, parsed


def inspect_request(*, dispatcher, ownership, request_id):
    result = {
        'request_id': request_id,
        'incident_id': INCIDENT_ID,
        'native_calls': 0,
        'ui_wakes': 0,
        'future_entry_blocked': False,
        'native_receipt_generated': False,
    }
    try:
        command, permit, parsed = _original(dispatcher, request_id)
        result.update(
            command_sha256=parsed.command_sha256,
            job_id=command['job_id'],
            command_state=command['state'],
            permit_state=permit['state'],
        )
        _require(
            not any(dispatcher.paths.quarantine.glob(request_id + '*')),
            'QUARANTINED_ORIGINAL_EVIDENCE',
        )
        events = dispatcher.execution.events(request_id)
        if any(e['kind'] == 'conflicting_terminal' for e in events):
            raise ValueError('CONFLICTING_TERMINAL')
        stored = dispatcher.execution.receipt(request_id)
        if stored is not None or dispatcher.paths.file('receipts', request_id).exists():
            if stored is not None:
                with dispatcher.execution.database.connection() as db:
                    receipt, sha = _authenticated_stored(db, dispatcher, command)
            else:
                receipt = validate_receipt_v4(
                    read_command(dispatcher.paths.file('receipts', request_id)),
                    parsed,
                    secret=dispatcher.secret,
                    **dispatcher._receipt_scope(),
                )
                sha = hashlib.sha256(canonical_bytes(receipt)).hexdigest()
            observed = dispatcher.outcome(
                request_id,
                submitted=True,
                reason=None,
                responded=True,
                native_entry_state=receipt['native_entry_state'],
                result=receipt['operation_result'],
                receipt_ref={
                    'stored': 'db' if stored else 'file',
                    'receipt_hash': sha,
                    'request_id': request_id,
                },
                command_state=command['state'],
                transport_meta=dispatcher._transport_meta(receipt),
            )
            result.update(
                classification='SIGNED_NO_SDK_ENTRY'
                if _no_sdk_entry(receipt)
                else 'AUTHENTIC_RECEIPT',
                receipt_hash=sha,
                observation=observed,
            )
            return result
        entered = (
            command['state'] in {'entering', 'unknown'}
            or permit['state'] == 'entered'
            or permit['entered_at'] is not None
            or any(e['kind'] == 'entered' for e in events)
            or dispatcher.paths.file('markers', request_id).exists()
        )
        if entered:
            result['classification'] = 'ENTERED_UNRESOLVED'
        elif command['state'] == permit['state'] == 'issued':
            result['classification'] = 'ISSUED_REVOCABLE'
        elif command['state'] == permit['state'] == 'revoked':
            _require(
                any(
                    e['kind'] == 'permit_revoked'
                    and (e['detail'] or {}).get('reason_code') == REASON
                    for e in events
                ),
                'REVOCATION_PROVENANCE_MISSING',
            )
            result.update(
                classification='ISSUED_REVOKED', future_entry_blocked=True, not_admitted=True
            )
        else:
            raise ValueError('COMMAND_PERMIT_STATE_CONFLICT')
    except (LookupError, FileNotFoundError) as error:
        result.update(classification='MISSING_OR_UNVERIFIABLE', reason_code=type(error).__name__)
    except (ValueError, TypeError, KeyError, OSError) as error:
        result.update(classification='CONFLICT_OR_INVALID', reason_code=type(error).__name__)
    return result


def _project(ownership, result):
    """Second DB transaction; repeatable after a crash without replaying the original request."""
    store = ownership.store
    detail = {k: v for k, v in result.items() if k != 'observation'}
    key = digest(
        {
            'request_id': result['request_id'],
            'command': result['command_sha256'],
            'terminal': result.get('receipt_hash') or REASON,
        }
    )
    detail['idempotency_key'] = key
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            _require(
                db.execute('SELECT 1 FROM jobs WHERE id=?', (result['job_id'],)).fetchone(),
                'JOB_MISSING',
            )
            rows = db.execute(
                "SELECT detail_json FROM events WHERE job_id=? AND kind='incident_request_settled'",
                (result['job_id'],),
            ).fetchall()
            if not any(json.loads(row[0]).get('idempotency_key') == key for row in rows):
                store._event(db, result['job_id'], 'incident_request_settled', detail)
            db.execute('COMMIT')
        except BaseException:
            db.execute('ROLLBACK')
            raise


def settle_request(
    *,
    dispatcher,
    ownership,
    request_id,
    allow_revoke_issued=False,
    binding=None,
    config_sha256=None,
):
    """binding/config come from authenticated broker installation, never CLI request fields."""
    guard = InstanceGuard.for_instance(dispatcher.paths.instance.to_dict(), timeout_ms=0)
    _require(guard.acquire().acquired, 'NATIVE_GUARD_BUSY')
    try:
        before = inspect_request(dispatcher=dispatcher, ownership=ownership, request_id=request_id)
        if before['classification'] == 'ISSUED_REVOCABLE' and allow_revoke_issued:
            command, permit, parsed = _original(dispatcher, request_id)
            op = parsed.request_view['operation']
            # Authenticate API getters as well as workflows. Operation names alone are
            # never read authority: the original sealed contract must match every selector.
            workflow_read = (
                op.get('kind') == 'workflow'
                and op.get('module') is None
                and op.get('function') is None
                and op.get('capability_id') == 'workflow.' + str(op.get('workflow'))
            )
            api_read = (
                isinstance(binding, dict)
                and op.get('kind') == binding.get('kind') == 'api'
                and op.get('workflow') is None
                and binding.get('workflow') is None
                and isinstance(op.get('module'), str)
                and isinstance(op.get('function'), str)
                and op['module'] == binding.get('module')
                and op['function'] == binding.get('function')
                and op.get('capability_id') == 'api.' + op['module'] + '.' + op['function']
            )
            _require(workflow_read or api_read, 'EXACT_READ_REQUIRED')
            _require(
                isinstance(binding, dict)
                and binding.get('effects') == ['scene_read']
                and binding.get('workflow') == op.get('workflow')
                and binding.get('contract_sha256') == parsed.request_view['contract_sha256']
                and config_sha256 == parsed.request_view['config_sha256'],
                'AUTHENTICATED_READ_BINDING_REQUIRED',
            )
            state = ownership.state(dispatcher.paths.instance.key)
            _require(
                state
                and state['broker_instance_id'] == dispatcher.broker_id == command['broker_id']
                and state['leadership_epoch'] == dispatcher.epoch == command['epoch'],
                'LEADERSHIP_SCOPE_MISMATCH',
            )
            dispatcher.execution.revoke_issued(request_id, reason_code=REASON)
        result = inspect_request(dispatcher=dispatcher, ownership=ownership, request_id=request_id)
        if result['classification'] == 'AUTHENTIC_RECEIPT':
            dispatcher.observe(request_id)
            result = inspect_request(
                dispatcher=dispatcher, ownership=ownership, request_id=request_id
            )
        if result['classification'] in {'AUTHENTIC_RECEIPT', 'ISSUED_REVOKED'}:
            _project(ownership, result)
        # The existing no-entry reconciler owns its own guard/lock order.
    finally:
        guard.release()
    if result['classification'] == 'SIGNED_NO_SDK_ENTRY':
        result['settlement'] = reconcile_no_entry_receipts(
            client=dispatcher, ownership=ownership, request_ids=[request_id]
        )
        _project(ownership, result)
    return result
