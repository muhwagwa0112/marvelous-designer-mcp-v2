"""Settle authenticated synchronous dispatcher refusals without promoting document/job truth.

The dispatcher entry CAS is not SDK entry. Only the original signed, stored operation result
can prove the latter did not occur. No caller-supplied boolean or diagnostic JSON is proof.
"""

from __future__ import annotations

import hashlib
import json

from ..shared.codec import canonical_bytes, loads
from ..shared.command_v4 import parse_command, validate_receipt_v4
from ..shared.fence import InstanceGuard


class NoEntrySettlementBlocked(ValueError):
    """Insufficient, changed or conflicting evidence; no ownership projection was changed."""


def _require(value, reason):
    if not value:
        raise NoEntrySettlementBlocked(reason)


def _no_sdk_entry(receipt):
    operation = receipt["operation_result"]
    return (
        receipt["transport_state"] == "responded"
        and receipt["return_kind"] == "synchronous"
        and receipt["native_entry_state"] in {"not_entered", "entry_committed"}
        and operation.get("native_started") is False
        and operation.get("api_outcome") == "not_called"
        and operation.get("effect_state") == "none"
        and operation.get("postcondition_state") == "not_checked"
        and operation.get("evidence_origin") == "host_observation"
        and isinstance(operation.get("reason_code"), str)
        and bool(operation["reason_code"])
        and receipt["artifacts"] == []
    )


def _authenticated_stored(db, client, command):
    """Use the production parsers and actual signed bytes, not the projected falsey value."""
    instance = client.paths.instance
    parsed = parse_command(
        loads(bytes(command["raw_bytes"])),
        client.secret,
        instance=instance,
        authority_root=client.authority_root,
        authorize_entry=False,
        accepted_versions=client.accepted_versions,
    )
    _require(command["state"] == "receipted", "V4_COMMAND_UNSETTLED")
    _require(command["command_sha256"] == parsed.command_sha256, "COMMAND_STORE_HASH_MISMATCH")
    fence = parsed.fence
    expected = {
        "request_id": parsed.request_id,
        "instance_process_key": instance.key,
        "plugin_nonce": instance.plugin_session_nonce,
        "broker_id": fence.broker_instance_id,
        "epoch": fence.epoch,
        "job_id": fence.job_id,
        "step_id": fence.step_id,
        "permit_id": fence.permit_id,
    }
    _require(all(command[k] == v for k, v in expected.items()), "COMMAND_STORE_SCOPE_MISMATCH")
    row = db.execute(
        "SELECT * FROM receipts_v4 WHERE request_id=?", (parsed.request_id,)
    ).fetchone()
    _require(row is not None and row["conflicting"] == 0, "FINAL_RECEIPT_MISSING_OR_CONFLICTING")
    receipt = validate_receipt_v4(
        loads(row["receipt_json"]),
        parsed,
        secret=client.secret,
        physical_instance_key=instance.key,
        plugin_nonce=instance.plugin_session_nonce,
    )
    receipt_hash = hashlib.sha256(canonical_bytes(receipt)).hexdigest()
    _require(
        row["receipt_hash"] == command["receipt_hash"] == receipt_hash,
        "RECEIPT_STORE_HASH_MISMATCH",
    )
    _require(row["command_sha256"] == parsed.command_sha256, "RECEIPT_STORE_SCOPE_MISMATCH")
    _require(command["native_return_kind"] == receipt["return_kind"], "RETURN_KIND_STORE_MISMATCH")
    permit = db.execute(
        "SELECT * FROM permits_v4 WHERE request_id=?", (parsed.request_id,)
    ).fetchone()
    _require(
        permit is not None
        and all(
            permit[k] == v
            for k, v in {
                "request_id": parsed.request_id,
                "permit_id": fence.permit_id,
                "command_sha256": parsed.command_sha256,
                "physical_instance_key": instance.key,
                "broker_id": fence.broker_instance_id,
                "epoch": fence.epoch,
                "job_id": fence.job_id,
                "step_id": fence.step_id,
            }.items()
        ),
        "PERMIT_STORE_SCOPE_MISMATCH",
    )
    _require(
        all(
            row[k] == receipt[k]
            for k in ("native_entry_state", "transport_state", "api_outcome", "effect_state")
        ),
        "RECEIPT_STORE_AXES_MISMATCH",
    )
    return receipt, receipt_hash


def _match_projection(result, receipt, receipt_hash):
    ref = result.get("receipt_ref")
    _require(
        isinstance(ref, dict)
        and ref.get("stored") in {"file", "db"}
        and ref.get("request_id") == receipt["request_id"]
        and ref.get("receipt_hash") == receipt_hash,
        "VERIFIED_STORED_RECEIPT_REF_REQUIRED",
    )
    _require(
        result.get("request_id") == receipt["request_id"] and result.get("native_started") is False,
        "STRICT_FALSE_PROJECTION_REQUIRED",
    )
    _require(
        all(
            result.get(k) == receipt[k]
            for k in (
                "transport_state",
                "api_outcome",
                "effect_state",
                "postcondition_state",
                "native_entry_state",
            )
        ),
        "RECEIPT_PROJECTION_MISMATCH",
    )
    meta = result.get("transport_meta") or {}
    _require(
        all(
            meta.get(k) == receipt[k]
            for k in (
                "return_kind",
                "physical_instance_key",
                "plugin_nonce",
                "job_id",
                "step_id",
                "permit_id",
            )
        ),
        "RECEIPT_PROJECTION_SCOPE_MISMATCH",
    )


def _settle_locked(client, ownership, observations, *, terminal_jobs, expected_scope=None):
    instance = client.paths.instance
    # Native guard -> execution DB -> job DB. No native/transport calls inside these transactions.
    with client.execution.database.transaction() as state_db, ownership.store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            owner = ownership._row(db, instance.key)
            _require(
                owner["broker_instance_id"] == client.broker_id
                and owner["leadership_epoch"] == client.epoch,
                "CURRENT_OWNER_SCOPE_MISMATCH",
            )
            legacy = state_db.execute(
                "SELECT state, native_started FROM requests WHERE instance_key=?", (instance.key,)
            ).fetchall()
            _require(
                all(
                    row["state"] in {"responded", "cancelled"} and row["native_started"] == 0
                    for row in legacy
                ),
                "LEGACY_UNSETTLED_OR_NATIVE_HISTORY",
            )
            commands = state_db.execute(
                "SELECT * FROM commands_v4 WHERE instance_process_key=? ORDER BY rowid",
                (instance.key,),
            ).fetchall()
            proofs = {}
            for command in commands:
                receipt, receipt_hash = _authenticated_stored(state_db, client, command)
                no_entry = _no_sdk_entry(receipt)
                operation = receipt["operation_result"]
                known_return = (
                    receipt["return_kind"] == "synchronous"
                    and receipt["native_entry_state"] == "returned"
                    and operation.get("native_started") is True
                    and receipt["api_outcome"] == "success"
                    and receipt["effect_state"] in {"none", "applied"}
                    and receipt["postcondition_state"] in {"passed", "not_applicable"}
                )
                _require(no_entry or known_return, "PRIOR_OR_CURRENT_NATIVE_EFFECT_UNRESOLVED")
                proofs[receipt["request_id"]] = (receipt, receipt_hash, no_entry)
            selected = []
            for request_id, observation in observations.items():
                _require(request_id in proofs, "REQUEST_OUTSIDE_INSTANCE_SCOPE")
                receipt, receipt_hash, no_entry = proofs[request_id]
                _require(no_entry, "SYNCHRONOUS_NO_SDK_ENTRY_PROOF_REQUIRED")
                _match_projection(observation, receipt, receipt_hash)
                _require(
                    receipt["broker_id"] == client.broker_id and receipt["epoch"] == client.epoch,
                    "RECEIPT_OWNER_SCOPE_MISMATCH",
                )
                if expected_scope is not None:
                    _require(
                        all(receipt[k] == v for k, v in expected_scope.items()),
                        "LIVE_REQUEST_SCOPE_MISMATCH",
                    )
                job = db.execute(
                    "SELECT state FROM jobs WHERE id=?", (receipt["job_id"],)
                ).fetchone()
                _require(job is not None, "RECEIPT_JOB_MISSING")
                if terminal_jobs:
                    _require(
                        job["state"] in {"completed", "failed", "cancelled", "unknown"},
                        "JOB_NOT_TERMINAL",
                    )
                else:
                    _require(job["state"] == "running", "LIVE_JOB_NOT_RUNNING")
                selected.append(
                    {
                        "request_id": request_id,
                        "receipt_hash": receipt_hash,
                        "job_id": receipt["job_id"],
                        "step_id": receipt["step_id"],
                        "permit_id": receipt["permit_id"],
                        "reason_code": receipt["operation_result"]["reason_code"],
                    }
                )
            _require(bool(selected), "REQUEST_IDS_REQUIRED")
            if terminal_jobs:
                _require(
                    db.execute(
                        "SELECT 1 FROM jobs WHERE state IN ('queued','running') LIMIT 1"
                    ).fetchone()
                    is None,
                    "BROKER_NOT_QUIESCENT",
                )
            else:
                _require(
                    owner["native_state"] in {"idle", "executing"},
                    "PRIOR_NATIVE_UNKNOWN_REQUIRES_RECOVERY",
                )
            if owner["native_state"] == "executing":
                _require(
                    any(
                        owner["native_job_id"] == row["job_id"]
                        and owner["native_step_id"] == row["step_id"]
                        for row in selected
                    ),
                    "EXECUTING_SLOT_SCOPE_MISMATCH",
                )
            # Old finish_native('unknown') clears the job/step columns. Its event is the surviving
            # binding.
            events = db.execute(
                "SELECT kind, detail_json FROM ownership_events WHERE instance_key=? ORDER BY seq",
                (instance.key,),
            ).fetchall()
            unknown_requests = []
            for event in events:
                detail = json.loads(event["detail_json"]) if event["detail_json"] else {}
                if (
                    event["kind"] == "native_unknown"
                    or event["kind"] == "native_end"
                    and detail.get("outcome") == "unknown"
                ):
                    event_evidence = detail.get("evidence") or {}
                    ref = event_evidence.get("request_id")
                    _require(ref in proofs, "PRIOR_UNKNOWN_WITHOUT_AUTHENTICATED_REQUEST")
                    if "permit_id" in event_evidence:
                        _require(
                            event_evidence["permit_id"] == proofs[ref][0]["permit_id"],
                            "UNKNOWN_EVENT_SCOPE_MISMATCH",
                        )
                    unknown_requests.append(ref)
            if owner["native_state"] == "unknown":
                _require(
                    unknown_requests and unknown_requests[-1] in observations,
                    "UNKNOWN_SLOT_SCOPE_MISMATCH",
                )
                _require(proofs[unknown_requests[-1]][2], "UNKNOWN_SLOT_NOT_NO_ENTRY")
            _require(
                owner["native_state"] in {"idle", "executing", "unknown"},
                "NATIVE_SLOT_STATE_UNSUPPORTED",
            )
            changed = owner["native_state"] != "idle"
            if changed:
                db.execute(
                    "UPDATE ownership SET native_state='idle', native_job_id=NULL, "
                    "native_step_id=NULL, "
                    "updated_at=? WHERE instance_key=?",
                    (ownership.clock(), instance.key),
                )
            # One event per changed slot or first live rejection; repeated reconciliation is
            # idempotent.
            last = db.execute(
                "SELECT detail_json FROM ownership_events WHERE instance_key=? AND "
                "kind='native_no_sdk_entry_settled' ORDER BY seq DESC LIMIT 1",
                (instance.key,),
            ).fetchone()
            evidence = {
                "receipts": selected,
                "native_calls": 0,
                "document_trust_unchanged": True,
                "job_outcomes_preserved": True,
            }
            if changed or last is None or json.loads(last[0]) != evidence:
                ownership._event(db, instance.key, "native_no_sdk_entry_settled", evidence)
            db.execute("COMMIT")
            return {
                "status": "settled" if changed else "already_idle",
                "native_state": "idle",
                "document_trust": owner["document_trust"],
                "document_reason": owner["document_reason"],
                **evidence,
            }
        except BaseException:
            db.execute("ROLLBACK")
            raise


def settle_live_no_entry(*, client, ownership, result, job_id, step_id, permit_id):
    """Narrow future projection, using this call's existing authenticated dispatcher result."""
    guard = InstanceGuard.for_instance(client.paths.instance.to_dict(), timeout_ms=0)
    _require(guard.acquire().acquired, "NATIVE_GUARD_BUSY")
    try:
        return _settle_locked(
            client,
            ownership,
            {result.get("request_id"): result},
            terminal_jobs=False,
            expected_scope={"job_id": job_id, "step_id": step_id, "permit_id": permit_id},
        )
    finally:
        guard.release()


def reconcile_no_entry_receipts(*, client, ownership, request_ids):
    """Recover old projections with original deployment credentials, never replay or promote.

    client is a production DispatcherClientV4 bound to the original instance/secret/authority
    and current recorded broker/epoch. The broker may be alive, but every job must be terminal
    while its store is locked. All scoped command/receipt history is authenticated again.
    """
    _require(
        bool(request_ids) and len(set(request_ids)) == len(request_ids),
        "UNIQUE_REQUEST_IDS_REQUIRED",
    )
    guard = InstanceGuard.for_instance(client.paths.instance.to_dict(), timeout_ms=0)
    _require(guard.acquire().acquired, "NATIVE_GUARD_BUSY")
    try:
        observations = {request_id: client.observe(request_id) for request_id in request_ids}
        return _settle_locked(client, ownership, observations, terminal_jobs=True)
    finally:
        guard.release()
