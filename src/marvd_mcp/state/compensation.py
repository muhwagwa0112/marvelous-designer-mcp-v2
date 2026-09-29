"""Explicit operator compensation decisions; never rewrite the failed receipt.

This trusted administrative boundary is deliberately not an MCP tool. Evidence
describes operator recovery, not successful execution of the original request.
Two adapters exist: a returned scene-local mutation (see
``CHECKPOINT_RECOVERABLE_ROUTES``) and a request that provably never reached the plugin
native entry (declared only in its own inbox, with no claim marker, no native-start
marker and no response). Other effects need their own recovery adapter; a checkpoint
cannot undo uploads, published files or external transmission, and those routes are
deliberately absent from the list.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from ..shared.codec import canonical_bytes, digest, loads, verify
from ..shared.protocol import (
    InstanceIdentity,
    signed,
    strict_uuid,
    validate_receipt,
    validate_request,
)
from .db import StateConflict
from .prepared import require_secret_free

# Checkpoint-recoverable routes: reviewed scene-local mutations whose only observed
# effect is document geometry/relation state that importing the owned checkpoint
# restores. Exports, imports, destructive and external routes must never be added here.
CHECKPOINT_RECOVERABLE_ROUTES = (
    ('api', 'fabric_api', 'AddFabric'),
    ('api', 'pattern_api', 'CreatePatternWithPoints'),
    ('api', 'pattern_api', 'SetPatternPieceName'),
    ('api', 'pattern_api', 'CreateInternalShapeWithPoints'),
    ('api', 'pattern_api', 'AddSeamlinePairGroup'),
)


# Read-only routes whose whole documented job is to return a value. A request on one of
# these routes can lose its value (an unencodable return) without any possibility of a
# scene effect, so an operator can settle the writer without guessing at state. Every
# route is listed explicitly: a scene_read binding is not by itself enough, because the
# retirement claims that no effect can exist, not merely that none was declared.
READ_ONLY_RETIREMENT_ROUTES = (
    ('api', 'utility_api', 'GetStartAnimationFrame'),
    ('api', 'utility_api', 'GetEndAnimationFrame'),
    ('api', 'utility_api', 'GetTotalEndAnimationFrame'),
    ('api', 'utility_api', 'GetCurrentAnimationFrame'),
    ('api', 'utility_api', 'GetAnimationLayerFrameRange'),
)


# Reviewed workflow capabilities whose binding declares scene_read only. A UI menu path that
# is documented to change no document state can lose its semantic observation the same way a
# pure getter can lose its value, so the same operator retirement applies - and the declared
# effects, read from the installed bundle, are what justify it.
READ_ONLY_WORKFLOW_RETIREMENT_CAPABILITIES = (
    'ui.animation_editor_open',
    'ui.animation_record_on',
    'ui.animation_record_off',
)


# Application-mode toggles whose documented inverse call can undo them and whose state has
# no native getter on this build. Recovery is the recorded inverse call plus the owned
# checkpoint restore - never a readback claim, because none is possible here.
INVERSE_ACTION_ROUTES = (('api', 'utility_api', 'SetAnimationRecording'),)
INVERSE_MODE_TOGGLE_LIMITS = (
    "MD 2026.1.149.58486 exposes SetAnimationRecording(bool) but no getter that "
    "distinguishes armed from disarmed recording, so the inverse call's own legacy "
    "receipt is the only mode evidence and the mode state stays unobserved"
)


def record_compensation(
    coordinator,
    *,
    request_id: str,
    instance: InstanceIdentity,
    owner_token: str,
    checkpoint_request_id: str,
    decision_id: str,
    approval_id: str,
    operator_evidence: dict,
    secret: bytes,
) -> dict:
    """Record a trusted operator's bounded recovery decision, without unlocking.

    The caller must collect live recovery evidence and an explicit approval for
    this recovery scope. A supplied UUID or this signed record is not evidence of
    human approval. This function authenticates the original native receipts and
    binds the decision to their immutable bytes. Ownership release remains a
    separate operation, and unknown requests remain unknown forever.

    Only routes in ``CHECKPOINT_RECOVERABLE_ROUTES`` are accepted, and the capability
    id must still name that function (reviewed overload suffixes such as
    ``api.pattern_api.AddSeamlinePairGroup.inner`` are allowed).
    """
    for value in (request_id, checkpoint_request_id, decision_id, approval_id, owner_token):
        strict_uuid(value)
    failed = coordinator.get_request(request_id)
    checkpoint = coordinator.get_request(checkpoint_request_id)
    for row in (failed, checkpoint):
        if row['instance_key'] != instance.key or row['receipt'] is None:
            raise StateConflict('RECOVERY_AUTHENTICATED_FINAL_RECEIPT_REQUIRED')
        validate_receipt(row['receipt'], row['payload'], secret)
    operation = failed['payload']['operation']
    route = (operation['kind'], operation['module'], operation['function'])
    capability = operation['capability_id']
    if (
        route not in CHECKPOINT_RECOVERABLE_ROUTES
        or not isinstance(capability, str)
        or not capability.startswith(f"api.{route[1]}.{route[2]}")
    ):
        raise StateConflict('RECOVERY_OPERATION_UNSUPPORTED')
    result = failed['receipt']['operation_result']
    if (
        failed['state'] != 'unknown'
        or result['transport_state'] != 'responded'
        or not result['native_started']
    ):
        raise StateConflict('RECOVERY_NATIVE_RETURN_REQUIRED')
    saved = checkpoint['receipt']['operation_result']
    save_operation = checkpoint['payload']['operation']
    is_checkpoint = (
        save_operation['kind'] == 'workflow'
        and save_operation['workflow'] == 'checkpoint'
        and save_operation['capability_id'] == 'workflow.checkpoint'
    ) or (
        save_operation['kind'] == 'api'
        and save_operation['module'] == 'export_api'
        and save_operation['function'] in {'ExportZPrj', 'ExportZPrjW'}
    )
    if (
        not is_checkpoint
        or saved['api_outcome'] != 'success'
        or saved['postcondition_state'] != 'passed'
        or saved['transport_state'] != 'responded'
        or checkpoint['payload']['document_id'] != failed['payload']['document_id']
        or checkpoint['updated_at'] >= failed['updated_at']
    ):
        raise StateConflict('RECOVERY_CHECKPOINT_SCOPE_MISMATCH')
    evidence = loads(require_secret_free(operator_evidence))
    if (
        evidence.get('kind') != 'operator_owned_checkpoint_recovery'
        or evidence.get('user_reported_manual_edits') is not False
        or evidence.get('original_file_preserved') is not True
        or evidence.get('original_v3_request_unchanged') is not True
        or evidence.get('v3_rollback_verified') is not False
    ):
        raise StateConflict('RECOVERY_OPERATOR_SCOPE_REQUIRED')
    artifact = {
        'path': evidence.get('checkpoint_path'),
        'sha256': evidence.get('checkpoint_sha256'),
    }
    if not any(
        all(item.get(key) == value for key, value in artifact.items())
        for item in saved['artifacts']
    ):
        raise StateConflict('RECOVERY_CHECKPOINT_ARTIFACT_MISMATCH')
    body = signed(
        {
            'schema_version': 1,
            'kind': 'operator_checkpoint_compensation',
            'request_id': request_id,
            'instance': instance.to_dict(),
            'decision_id': decision_id,
            'approval_id': approval_id,
            'original_receipt_sha256': digest(failed['receipt']),
            'checkpoint_receipt_sha256': digest(checkpoint['receipt']),
            'checkpoint_request_id': checkpoint_request_id,
            'operator_evidence': evidence,
            'original_outcome_preserved': True,
            'v3_rollback_verified': False,
            'replay_allowed': False,
        },
        secret,
    )
    encoded = require_secret_free(body)
    with coordinator.database.transaction() as db:
        coordinator._owner(db, instance, owner_token, active=False)
        current = db.execute('SELECT * FROM requests WHERE id=?', (request_id,)).fetchone()
        if (
            current['state'] != 'unknown'
            or current['owner_token'] != owner_token
            or bytes(current['receipt']) != canonical_bytes(failed['receipt'])
        ):
            raise StateConflict('RECOVERY_REQUEST_CHANGED')
        prior = db.execute(
            'SELECT payload FROM recovery_decisions WHERE request_id=?', (request_id,)
        ).fetchone()
        if prior is not None:
            if bytes(prior['payload']) != encoded:
                raise StateConflict('RECOVERY_DECISION_IMMUTABLE')
            return body
        db.execute(
            'INSERT INTO recovery_decisions VALUES(?,?,?,?)',
            (request_id, decision_id, encoded, coordinator.database.clock()),
        )
        coordinator.database.event(
            db, request_id, 'operator_compensated', 'ORIGINAL_OUTCOME_PRESERVED'
        )
    return body


def retire_compensated_instance(
    coordinator,
    *,
    instance: InstanceIdentity,
    owner_token: str,
    decision: dict,
    live_observation: dict,
    secret: bytes,
) -> dict:
    """Retire this plugin identity after trusted operator recovery, never reopen it.

    A retired instance cannot acquire another writer. New work needs a new plugin
    session and the ordinary approval route. The caller is a trusted host adapter,
    not JSON received from a tool client; it must perform the fixed live reads.
    """
    if not verify(decision, secret) or decision.get('instance') != instance.to_dict():
        raise StateConflict('RECOVERY_DECISION_SIGNATURE_INVALID')
    evidence = decision['operator_evidence']
    observation = loads(require_secret_free(live_observation))
    now = coordinator.database.clock()
    observed_at = observation.get('observed_at')
    if (
        type(observed_at) not in (int, float)
        or not 0 <= now - observed_at <= 30
        or observation.get('instance') != instance.to_dict()
        or observation.get('checkpoint_sha256') != evidence['checkpoint_sha256']
        or observation.get('checkpoint_path') != evidence['checkpoint_path']
        or observation.get('original_file_preserved') is not True
        or observation.get('restore_returned_true') is not True
        or observation.get('active_path_matches') is not True
        or observation.get('pattern_count') != evidence['observed_restore_scope']['pattern_count']
        or observation.get('global_fabric_count') != evidence['global_fabric_count']
        or observation.get('avatar_count') != evidence['avatar_count']
    ):
        raise StateConflict('RECOVERY_LIVE_OBSERVATION_MISMATCH')
    body = signed(
        {
            'kind': 'operator_recovered_instance_retirement',
            'instance': instance.to_dict(),
            'decision_id': decision['decision_id'],
            'decision_sha256': digest(decision),
            'live_observation': observation,
            'original_outcome_preserved': True,
            'v3_rollback_verified': False,
            'replay_allowed': False,
        },
        secret,
    )
    with coordinator.database.transaction() as db:
        coordinator._owner(db, instance, owner_token, active=False)
        stored = db.execute(
            'SELECT payload FROM recovery_decisions WHERE request_id=?', (decision['request_id'],)
        ).fetchone()
        if stored is None or bytes(stored['payload']) != canonical_bytes(decision):
            raise StateConflict('RECOVERY_DECISION_NOT_RECORDED')
        pending = db.execute(
            "SELECT * FROM requests WHERE instance_key=? AND state NOT IN "
            "('responded','cancelled')",
            (instance.key,),
        ).fetchall()
        if (
            len(pending) != 1
            or pending[0]['id'] != decision['request_id']
            or pending[0]['state'] != 'unknown'
            or pending[0]['owner_token'] != owner_token
            or pending[0]['receipt'] is None
            or digest(loads(bytes(pending[0]['receipt']))) != decision['original_receipt_sha256']
        ):
            raise StateConflict('RECOVERY_OTHER_UNRESOLVED_REQUESTS')
        db.execute(
            'INSERT INTO retired_instances VALUES(?,?,?)',
            (instance.key, require_secret_free(body), now),
        )
        db.execute(
            'DELETE FROM writers WHERE instance_key=? AND owner_token=?',
            (instance.key, owner_token),
        )
        coordinator.database.event(
            db, decision['request_id'], 'instance_retired', 'ORIGINAL_OUTCOME_PRESERVED'
        )
    return body


def observe_non_delivery(
    instance: InstanceIdentity, request_id: str, payload: dict, queue_root: str | Path
) -> dict:
    """Prove from queue bytes alone that the plugin never entered native.

    Only the coordinator CAS moves a request past dispatching, only the plugin
    writes the claim/native-start markers and the final response, and rejected
    envelopes are preserved under quarantine. An untouched inbox payload with
    every later artifact absent therefore proves that no native call was made.
    """
    from ..ipc_v3 import QueuePaths

    paths = QueuePaths(Path(queue_root), instance)
    inbox = paths.file("inbox", request_id)
    observation = {
        "request_id": request_id,
        "inbox_path": str(inbox),
        "inbox_present": inbox.is_file(),
        "inbox_bytes": None,
        "inbox_sha256": None,
        "inbox_matches_journal_payload": False,
        "processing_present": paths.file("processing", request_id).exists(),
        "claimed_marker_present": paths.file("markers", request_id, ".claimed.json").exists(),
        "native_started_marker_present": paths.file(
            "markers", request_id, ".native_started.json"
        ).exists(),
        "response_present": paths.file("responses", request_id).exists(),
        "quarantine_entries": sorted(item.name for item in paths.quarantine.glob(request_id + "*"))
        if paths.quarantine.is_dir()
        else [],
    }
    if observation["inbox_present"]:
        raw = inbox.read_bytes()
        observation["inbox_bytes"] = len(raw)
        observation["inbox_sha256"] = hashlib.sha256(raw).hexdigest()
        observation["inbox_matches_journal_payload"] = raw == canonical_bytes(payload)
    return observation


def _require_non_delivery(observation: dict) -> None:
    if not observation["inbox_present"] or not observation["inbox_matches_journal_payload"]:
        raise StateConflict("RETIREMENT_INBOX_PAYLOAD_REQUIRED")
    if any(
        observation[key]
        for key in (
            "processing_present",
            "claimed_marker_present",
            "native_started_marker_present",
            "response_present",
        )
    ):
        raise StateConflict("RETIREMENT_NATIVE_ENTRY_EVIDENCE_PRESENT")
    if observation["quarantine_entries"]:
        raise StateConflict("RETIREMENT_QUARANTINE_EVIDENCE_PRESENT")


def _prior_decision(coordinator, request_id: str) -> dict | None:
    with coordinator.database.connection() as db:
        row = db.execute(
            "SELECT payload FROM recovery_decisions WHERE request_id=?", (request_id,)
        ).fetchone()
    return loads(bytes(row["payload"])) if row is not None else None


def retire_unstarted_request(
    coordinator,
    *,
    request_id: str,
    instance: InstanceIdentity,
    owner_token: str,
    decision_id: str,
    approval_id: str,
    operator_evidence: dict,
    queue_root: str | Path,
    config_sha256: str,
    secret: bytes,
) -> dict:
    """Cancel a provably never-delivered request and release exactly its writer lease.

    Fail-closed: the journal must still be unknown with no native start and no receipt,
    the authenticated payload must still be the exact inbox bytes, every later queue
    artifact (processing copy, both markers, response, quarantine) must be absent, and
    the request deadline must already have passed. Only then is the request moved to
    cancelled - the state whose meaning is that pre-publication cancellation is certain -
    because the coordinator CAS never left dispatching and the plugin's claim path is
    the only route into native. The receipt column, the payload bytes and the original
    unknown journal event are never rewritten, replay stays forbidden, and the signed
    decision is append-only, so a later run resumes it instead of replacing it. This is
    an operator recovery record, not evidence that the original call succeeded.
    """
    for value in (request_id, decision_id, approval_id, owner_token):
        strict_uuid(value)
    evidence = loads(require_secret_free(operator_evidence))
    if (
        evidence.get("kind") != "operator_unstarted_request_retirement"
        or evidence.get("user_reported_manual_edits") is not False
        or evidence.get("original_v3_request_unchanged") is not True
    ):
        raise StateConflict("RETIREMENT_OPERATOR_SCOPE_REQUIRED")
    observed = coordinator.get_request(request_id)
    if observed["instance_key"] != instance.key:
        raise StateConflict("RETIREMENT_INSTANCE_MISMATCH")
    if observed["owner_token"] != owner_token:
        raise StateConflict("RETIREMENT_OWNER_MISMATCH")
    if (
        observed["state"] != "unknown"
        or observed["native_started"]
        or observed["receipt"] is not None
    ):
        raise StateConflict("RETIREMENT_REQUIRES_UNSTARTED_UNKNOWN_REQUEST")
    payload = observed["payload"]
    request = validate_request(payload, secret, instance=instance)
    if request["request_id"] != request_id or request["config_sha256"] != config_sha256:
        raise StateConflict("RETIREMENT_REQUEST_SCOPE_MISMATCH")
    from ..shared.protocol import timestamp

    now = coordinator.database.clock()
    if timestamp(request["deadline_at"]) > now:
        raise StateConflict("RETIREMENT_REQUEST_STILL_IN_FLIGHT")
    queue = observe_non_delivery(instance, request_id, payload, queue_root)
    _require_non_delivery(queue)
    payload_sha256 = hashlib.sha256(canonical_bytes(payload)).hexdigest()
    prior = _prior_decision(coordinator, request_id)
    if prior is None:
        body = signed(
            {
                "schema_version": 1,
                "kind": "operator_unstarted_request_retirement",
                "request_id": request_id,
                "instance": instance.to_dict(),
                "decision_id": decision_id,
                "approval_id": approval_id,
                "journal_state": "unknown",
                "native_started": False,
                "receipt_present": False,
                "request_payload_sha256": payload_sha256,
                "request_sha256": digest(request),
                "config_sha256": config_sha256,
                "capability_id": request["operation"]["capability_id"],
                "deadline_at": request["deadline_at"],
                "decided_at": now,
                "queue_observation": queue,
                "non_delivery_proof": "inbox_payload_intact_and_no_claim_marker_no_native_start_"
                "marker_"
                "no_response_no_quarantine",
                "effect_state": "none",
                "resulting_state": "cancelled",
                "native_call_attempted_by_this_boundary": False,
                "operator_evidence": evidence,
                "original_outcome_preserved": True,
                "v3_rollback_verified": False,
                "replay_allowed": False,
            },
            secret,
        )
    else:
        if (
            not verify(prior, secret)
            or prior.get("kind") != "operator_unstarted_request_retirement"
            or prior.get("request_id") != request_id
            or prior.get("instance") != instance.to_dict()
            or prior.get("request_payload_sha256") != payload_sha256
            or prior.get("config_sha256") != config_sha256
            or prior.get("capability_id") != request["operation"]["capability_id"]
            or prior.get("journal_state") != "unknown"
            or prior.get("native_started") is not False
            or prior.get("receipt_present") is not False
            or prior.get("replay_allowed") is not False
        ):
            raise StateConflict("RETIREMENT_DECISION_MISMATCH")
        _require_non_delivery(prior["queue_observation"])
        body = prior
    encoded = require_secret_free(body)
    with coordinator.database.transaction() as db:
        # Resume-safe: an earlier admin run of this same decision may already have
        # released the lease. A different writer for this instance is still refused.
        lease = db.execute(
            "SELECT 1 FROM writers WHERE instance_key=? AND owner_token=?",
            (instance.key, owner_token),
        ).fetchone()
        if lease is not None:
            coordinator._owner(db, instance, owner_token, active=False)
        elif (
            db.execute("SELECT 1 FROM writers WHERE instance_key=?", (instance.key,)).fetchone()
            is not None
        ):
            raise StateConflict("RETIREMENT_OTHER_WRITER_PRESENT")
        current = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if (
            current is None
            or current["state"] != "unknown"
            or current["native_started"]
            or current["receipt"] is not None
            or current["owner_token"] != owner_token
            or bytes(current["payload"]) != canonical_bytes(payload)
        ):
            raise StateConflict("RETIREMENT_REQUEST_CHANGED")
        stored = db.execute(
            "SELECT payload FROM recovery_decisions WHERE request_id=?", (request_id,)
        ).fetchone()
        if stored is None:
            db.execute(
                "INSERT INTO recovery_decisions VALUES(?,?,?,?)",
                (request_id, body["decision_id"], encoded, now),
            )
        elif bytes(stored["payload"]) != encoded:
            raise StateConflict("RETIREMENT_DECISION_IMMUTABLE")
        db.execute(
            "UPDATE requests SET state='cancelled', updated_at=? WHERE id=?", (now, request_id)
        )
        db.execute(
            "DELETE FROM writers WHERE instance_key=? AND owner_token=?",
            (instance.key, owner_token),
        )
        coordinator.database.event(
            db, request_id, "operator_cancelled_unstarted", "NO_NATIVE_ENTRY_PROVEN"
        )
    return body


def retire_settled_read_request(
    coordinator,
    *,
    request_id: str,
    instance: InstanceIdentity,
    owner_token: str,
    decision_id: str,
    approval_id: str,
    operator_evidence: dict,
    config_sha256: str,
    secret: bytes,
) -> dict:
    """Retire a delivered read-only request whose returned value could not be encoded.

    This is the narrow counterpart of :func:`retire_unstarted_request`: the call DID reach
    native and the receipt IS present, but the value never crossed the wire and the journal
    therefore keeps the request unknown. Only reviewed pure-getter routes can be retired
    here, the receipt must show a responded transport with native_started true and no
    effect, and the decision is appended while the payload, the receipt column and the
    original unknown journal event stay byte-identical. The writer lease of exactly this
    instance is released; the instance is never reopened, and no native call is made by
    this boundary.
    """
    for value in (request_id, decision_id, approval_id, owner_token):
        strict_uuid(value)
    evidence = loads(require_secret_free(operator_evidence))
    if (
        evidence.get("kind") != "operator_read_only_value_lost_retirement"
        or evidence.get("user_reported_manual_edits") is not False
        or evidence.get("original_v3_request_unchanged") is not True
    ):
        raise StateConflict("READ_RETIREMENT_OPERATOR_SCOPE_REQUIRED")
    observed = coordinator.get_request(request_id)
    if observed["instance_key"] != instance.key:
        raise StateConflict("READ_RETIREMENT_INSTANCE_MISMATCH")
    if observed["owner_token"] != owner_token:
        raise StateConflict("READ_RETIREMENT_OWNER_MISMATCH")
    if (
        observed["state"] != "unknown"
        or not observed["native_started"]
        or observed["receipt"] is None
    ):
        raise StateConflict("READ_RETIREMENT_REQUIRES_DELIVERED_UNKNOWN_REQUEST")
    payload = observed["payload"]
    request = validate_request(payload, secret, instance=instance)
    if request["request_id"] != request_id or request["config_sha256"] != config_sha256:
        raise StateConflict("READ_RETIREMENT_REQUEST_SCOPE_MISMATCH")
    operation = request["operation"]
    route = (operation["kind"], operation["module"], operation["function"])
    capability = operation["capability_id"]
    reviewed_api = (
        route in READ_ONLY_RETIREMENT_ROUTES
        and isinstance(capability, str)
        and capability.startswith(f"api.{route[1]}.{route[2]}")
    )
    reviewed_workflow = (
        route[0] == "workflow" and capability in READ_ONLY_WORKFLOW_RETIREMENT_CAPABILITIES
    )
    if not (reviewed_api or reviewed_workflow):
        raise StateConflict("READ_RETIREMENT_ROUTE_UNREVIEWED")
    receipt = observed["receipt"]
    validate_receipt(receipt, payload, secret)
    result = receipt["operation_result"]
    # A pure getter always reports effect none; a reviewed read-only UI workflow reports
    # unknown when its semantic observation never ran, and the declared scene_read binding
    # is what proves no document effect was possible.
    allowed_effects = {"none"} if reviewed_api else {"none", "unknown"}
    allowed_outcomes = {"unknown"} if reviewed_api else {"unknown", "failed"}
    if (
        result["transport_state"] != "responded"
        or result["native_started"] is not True
        or result["effect_state"] not in allowed_effects
        or result["api_outcome"] not in allowed_outcomes
    ):
        raise StateConflict("READ_RETIREMENT_RECEIPT_SCOPE_MISMATCH")
    with coordinator.database.connection() as db:
        others = [
            row["id"]
            for row in db.execute(
                "SELECT id FROM requests WHERE instance_key=? AND state NOT IN "
                "('responded','cancelled')",
                (instance.key,),
            )
        ]
    if others != [request_id]:
        raise StateConflict("READ_RETIREMENT_OTHER_UNRESOLVED_REQUESTS")
    payload_sha256 = hashlib.sha256(canonical_bytes(payload)).hexdigest()
    receipt_sha256 = digest(receipt)
    prior = _prior_decision(coordinator, request_id)
    if prior is None:
        body = signed(
            {
                "schema_version": 1,
                "kind": "operator_read_only_value_lost_retirement",
                "request_id": request_id,
                "instance": instance.to_dict(),
                "decision_id": decision_id,
                "approval_id": approval_id,
                "journal_state": "unknown",
                "native_started": True,
                "receipt_present": True,
                "request_payload_sha256": payload_sha256,
                "receipt_sha256": receipt_sha256,
                "request_sha256": digest(request),
                "config_sha256": config_sha256,
                "capability_id": operation["capability_id"],
                "contract_sha256": request["contract_sha256"],
                "declared_route": list(route),
                "outcome": {
                    key: result[key]
                    for key in (
                        "transport_state",
                        "api_outcome",
                        "postcondition_state",
                        "effect_state",
                        "native_started",
                        "reason_code",
                    )
                },
                "retirement_basis": (
                    "reviewed pure-getter route: the documented job is to return a value, "
                    "the authenticated receipt shows a responded transport with native "
                    "started and no effect, and only the returned value was lost to result "
                    "encoding; no scene effect is possible on this route"
                ),
                "resulting_state": "cancelled",
                "effect_state": "none",
                "native_call_attempted_by_this_boundary": False,
                "operator_evidence": evidence,
                "original_outcome_preserved": True,
                "v3_rollback_verified": False,
                "replay_allowed": False,
            },
            secret,
        )
    else:
        if (
            not verify(prior, secret)
            or prior.get("kind") != "operator_read_only_value_lost_retirement"
            or prior.get("request_id") != request_id
            or prior.get("instance") != instance.to_dict()
            or prior.get("request_payload_sha256") != payload_sha256
            or prior.get("receipt_sha256") != receipt_sha256
            or prior.get("config_sha256") != config_sha256
            or prior.get("capability_id") != operation["capability_id"]
            or prior.get("journal_state") != "unknown"
            or prior.get("native_started") is not True
            or prior.get("receipt_present") is not True
            or prior.get("replay_allowed") is not False
        ):
            raise StateConflict("READ_RETIREMENT_DECISION_MISMATCH")
        body = prior
    encoded = require_secret_free(body)
    now = coordinator.database.clock()

    with coordinator.database.transaction() as db:
        lease = db.execute(
            "SELECT 1 FROM writers WHERE instance_key=? AND owner_token=?",
            (instance.key, owner_token),
        ).fetchone()
        if lease is not None:
            coordinator._owner(db, instance, owner_token, active=False)
        elif (
            db.execute("SELECT 1 FROM writers WHERE instance_key=?", (instance.key,)).fetchone()
            is not None
        ):
            raise StateConflict("READ_RETIREMENT_OTHER_WRITER_PRESENT")
        current = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if (
            current is None
            or current["state"] != "unknown"
            or not current["native_started"]
            or current["owner_token"] != owner_token
            or bytes(current["payload"]) != canonical_bytes(payload)
        ):
            raise StateConflict("READ_RETIREMENT_REQUEST_CHANGED")
        stored = db.execute(
            "SELECT payload FROM recovery_decisions WHERE request_id=?", (request_id,)
        ).fetchone()
        if stored is None:
            db.execute(
                "INSERT INTO recovery_decisions VALUES(?,?,?,?)",
                (request_id, body["decision_id"], encoded, now),
            )
        elif bytes(stored["payload"]) != encoded:
            raise StateConflict("READ_RETIREMENT_DECISION_IMMUTABLE")
        db.execute(
            "UPDATE requests SET state='cancelled', updated_at=? WHERE id=?", (now, request_id)
        )
        db.execute(
            "DELETE FROM writers WHERE instance_key=? AND owner_token=?",
            (instance.key, owner_token),
        )
        coordinator.database.event(
            db,
            request_id,
            "operator_retired_read_only_unknown",
            "NO_EFFECT_POSSIBLE_ON_REVIEWED_GETTER",
        )
    return body


def record_inverse_action_compensation(
    coordinator,
    *,
    request_id: str,
    instance: InstanceIdentity,
    owner_token: str,
    checkpoint_request_id: str,
    decision_id: str,
    approval_id: str,
    operator_evidence: dict,
    secret: bytes,
) -> dict:
    """Record an operator's inverse-action recovery for an unobservable mode toggle.

    Some reviewed calls change application mode rather than document content, and this build
    exposes no getter for that mode: MD documents SetAnimationRecording(bool) but nothing
    reads the armed state back, so the v3 evaluator must classify the call as an unknown
    effect and quarantine the writer. The recovery therefore cannot be a readback. It is the
    documented inverse call (recorded raw through the legacy operator route) plus the owned
    checkpoint restore, and the signed decision states the exact verification limit instead
    of claiming the mode was observed. Only routes listed in INVERSE_ACTION_ROUTES are
    accepted, and the checkpoint artifact identity must match the stored receipt.
    """
    for value in (request_id, checkpoint_request_id, decision_id, approval_id, owner_token):
        strict_uuid(value)
    failed = coordinator.get_request(request_id)
    checkpoint = coordinator.get_request(checkpoint_request_id)
    for row in (failed, checkpoint):
        if row['instance_key'] != instance.key or row['receipt'] is None:
            raise StateConflict('RECOVERY_AUTHENTICATED_FINAL_RECEIPT_REQUIRED')
        validate_receipt(row['receipt'], row['payload'], secret)
    operation = failed['payload']['operation']
    route = (operation['kind'], operation['module'], operation['function'])
    capability = operation['capability_id']
    if (
        route not in INVERSE_ACTION_ROUTES
        or not isinstance(capability, str)
        or not capability.startswith(f"api.{route[1]}.{route[2]}")
    ):
        raise StateConflict('RECOVERY_OPERATION_UNSUPPORTED')
    result = failed['receipt']['operation_result']
    if (
        failed['state'] != 'unknown'
        or result['transport_state'] != 'responded'
        or result['api_outcome'] != 'success'
        or not result['native_started']
        or result['effect_state'] != 'unknown'
    ):
        raise StateConflict('RECOVERY_NATIVE_RETURN_REQUIRED')
    saved = checkpoint['receipt']['operation_result']
    save_operation = checkpoint['payload']['operation']
    is_checkpoint = (
        save_operation['kind'] == 'workflow'
        and save_operation['workflow'] == 'checkpoint'
        and save_operation['capability_id'] == 'workflow.checkpoint'
    ) or (
        save_operation['kind'] == 'api'
        and save_operation['module'] == 'export_api'
        and save_operation['function'] in {'ExportZPrj', 'ExportZPrjW'}
    )
    if (
        not is_checkpoint
        or saved['api_outcome'] != 'success'
        or saved['postcondition_state'] != 'passed'
        or saved['transport_state'] != 'responded'
        or checkpoint['payload']['document_id'] != failed['payload']['document_id']
        or checkpoint['updated_at'] >= failed['updated_at']
    ):
        raise StateConflict('RECOVERY_CHECKPOINT_SCOPE_MISMATCH')
    evidence = loads(require_secret_free(operator_evidence))
    if (
        evidence.get('kind') != 'operator_inverse_action_recovery'
        or evidence.get('user_reported_manual_edits') is not False
        or evidence.get('original_file_preserved') is not True
        or evidence.get('original_v3_request_unchanged') is not True
        or evidence.get('v3_rollback_verified') is not False
        or evidence.get('verification_limits') != INVERSE_MODE_TOGGLE_LIMITS
    ):
        raise StateConflict('RECOVERY_OPERATOR_SCOPE_REQUIRED')
    inverse = evidence.get('inverse_action')
    if (
        type(inverse) is not dict
        or inverse.get('capability_id') != capability
        or inverse.get('arguments') != [False]
        or inverse.get('status') != 'ok'
        or not inverse.get('request_id')
        or evidence.get('inverse_route') != 'legacy_v2_operator'
    ):
        raise StateConflict('RECOVERY_INVERSE_ACTION_REQUIRED')
    artifact = {
        'path': evidence.get('checkpoint_path'),
        'sha256': evidence.get('checkpoint_sha256'),
    }
    if not any(
        all(item.get(key) == value for key, value in artifact.items())
        for item in saved['artifacts']
    ):
        raise StateConflict('RECOVERY_CHECKPOINT_ARTIFACT_MISMATCH')
    body = signed(
        {
            'schema_version': 1,
            'kind': 'operator_inverse_action_compensation',
            'request_id': request_id,
            'instance': instance.to_dict(),
            'decision_id': decision_id,
            'approval_id': approval_id,
            'original_receipt_sha256': digest(failed['receipt']),
            'checkpoint_receipt_sha256': digest(checkpoint['receipt']),
            'checkpoint_request_id': checkpoint_request_id,
            'operator_evidence': evidence,
            'inverse_action': inverse,
            'verification_limits': INVERSE_MODE_TOGGLE_LIMITS,
            'original_outcome_preserved': True,
            'v3_rollback_verified': False,
            'replay_allowed': False,
        },
        secret,
    )
    encoded = require_secret_free(body)
    with coordinator.database.transaction() as db:
        coordinator._owner(db, instance, owner_token, active=False)
        current = db.execute('SELECT * FROM requests WHERE id=?', (request_id,)).fetchone()
        if (
            current['state'] != 'unknown'
            or current['owner_token'] != owner_token
            or bytes(current['receipt']) != canonical_bytes(failed['receipt'])
        ):
            raise StateConflict('RECOVERY_REQUEST_CHANGED')
        prior = db.execute(
            'SELECT payload FROM recovery_decisions WHERE request_id=?', (request_id,)
        ).fetchone()
        if prior is not None:
            if bytes(prior['payload']) != encoded:
                raise StateConflict('RECOVERY_DECISION_IMMUTABLE')
            return body
        db.execute(
            'INSERT INTO recovery_decisions VALUES(?,?,?,?)',
            (request_id, decision_id, encoded, coordinator.database.clock()),
        )
        coordinator.database.event(
            db, request_id, 'operator_inverse_action_compensated', 'ORIGINAL_OUTCOME_PRESERVED'
        )
    return body
