"""Ordinary document authoring through the existing broker and legacy native transport.

This module issues a separate grant. It never relaxes qualification fixture policy.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from ..atomic import canonical_json_bytes, read_json
from ..models import DispatchOperation, Risk
from ..security import verify_mapping
from ..shared.authoring_refs import (
    operation_units,
    require_runtime_refs,
    resolve_operation,
    validate_plan_refs,
)
from ..shared.authoring_scope import runtime_key, validate_authoring_grant
from ..shared.codec import digest, loads

AUTHORING_KINDS = frozenset(
    {"authoring.batch", "authoring.simulation", "authoring.operation", "authoring.garment"}
)
AUTHORING_ADMISSION_CONTRACT = "physical_authoring_admission_v1"
_LOADED_SOURCE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
class AuthoringWriterOwnedError(ValueError):
    """Raised when an MD instance's authoring writer lock is still held."""

    def __init__(
        self,
        message: str,
        *,
        owner_state: str | None = None,
        grant_id: str | None = None,
        job_id: str | None = None,
        job_state: str | None = None,
    ) -> None:
        super().__init__(message)
        self.owner_state = owner_state
        self.grant_id = grant_id
        self.job_id = job_id
        self.job_state = job_state


REQUEST_FIELDS = frozenset(
    {
        "runtime_root",
        "intent_id",
        "plan",
        "grant_id",
        "approval_receipt",
        "timeout",
        "checkpoint",
        "authoring_continuation",
    }
)


@dataclass(frozen=True)
class AuthoringPolicy:
    grant: dict
    mutation: bool = True

    def as_dict(self):
        return dict(self.grant)


def _trusted_root(runtime_root):
    from ..config import STATE_ROOT

    if Path(runtime_root).resolve() != Path(STATE_ROOT).resolve():
        raise ValueError("AUTHORING_RUNTIME_NOT_REGISTERED")
    return Path(STATE_ROOT).resolve()


def _secret(root):
    value = (Path(root) / "secret.bin").read_bytes()
    if len(value) < 32:
        raise ValueError("AUTHORING_SECRET_INVALID")
    return value


def validate_request(kind, request):
    if kind not in AUTHORING_KINDS or type(request) is not dict or set(request) - REQUEST_FIELDS:
        raise ValueError("AUTHORING_REQUEST_SCHEMA_INVALID")
    for key in REQUEST_FIELDS - {"authoring_continuation"}:
        if key not in request:
            raise ValueError("AUTHORING_REQUEST_MISSING:" + key)
    if type(request["intent_id"]) is not str or not request["intent_id"]:
        raise ValueError("AUTHORING_INTENT_ID_INVALID")
    if type(request["plan"]) is not dict or not request["plan"]:
        raise ValueError("AUTHORING_PLAN_INVALID")
    validate_plan_refs(request["plan"])
    from ..shared.native_call_budget import require_admission_plan

    require_admission_plan(request["plan"])
    from ..shared.protocol import positive_seconds

    positive_seconds(request["timeout"])
    if request["checkpoint"] not in (None, True, False):
        raise ValueError("AUTHORING_CHECKPOINT_INVALID")
    _trusted_root(request["runtime_root"])
    digest(request)
    return request


def observe_authoring(root, pid, *, resident_only=False):
    from ..bootstrap import create_windows_runtime
    from ..engine import Engine

    runtime = create_windows_runtime(root)
    if resident_only:
        factory = runtime.dispatcher_factory

        def existing_dispatcher(target):
            client = factory(target)
            client.bootstrap = None
            return client

        runtime.dispatcher_factory = existing_dispatcher
    engine = Engine(runtime)
    try:
        observed = engine.workflow("authoring_context", pid=pid, risk=Risk.READ_ONLY, timeout=20)
        if observed.get("status") != "ok" or observed.get("authenticated_response") is not True:
            from ..authoring_activation import AuthoringContextUnavailable

            raise AuthoringContextUnavailable(observed)
        value = observed.get("result") or {}
        if (
            value.get("mutation_ownership_contract") != "authoring_v1"
            or not value.get("document_id")
            or type(value.get("document_epoch")) is not int
            or value.get("instance") != observed.get("target_instance")
        ):
            raise ValueError("AUTHORING_OWNERSHIP_CONTRACT_UNAVAILABLE")
        return value
    finally:
        engine.close()


def register_authoring_session(intent, approval_receipt, observed_instance, *, store):
    from ..authoring_activation import authoring_admission

    with authoring_admission(store, observed_instance):
        return _register_authoring_session_locked(
            intent, approval_receipt, observed_instance, store=store
        )


@contextmanager
def calibration_not_submitted(store, *, intent_id, lease_id):
    """Prove a still-acquired calibration intent never entered the durable issuer.

    The caller may update its coordinator journal while these locks are held.
    No authority row is reset, deleted or rewritten. This is not a retry grant.
    The updated resident broker must use this same physical admission contract.
    """
    from ..authoring_activation import (
        _require_no_owner,
        _require_service_contract,
        authoring_admission,
    )

    if str(uuid.UUID(intent_id)) != intent_id or str(uuid.UUID(lease_id)) != lease_id:
        raise ValueError("CALIBRATION_NOT_SUBMITTED_IDENTITY_INVALID")
    _require_service_contract(store)  # RPC before either local lock/transaction.
    with store.connect() as connection:
        initial = connection.execute(
            "SELECT payload_json FROM calibration_leases WHERE lease_id=? AND intent_id=?",
            (lease_id, intent_id),
        ).fetchone()
    if initial is None:
        raise ValueError("CALIBRATION_NOT_SUBMITTED_LEASE_MISSING")
    original = loads(initial["payload_json"])
    with authoring_admission(store, original["instance"]):
        _require_no_owner(store, original["instance"])
        with store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM calibration_leases WHERE lease_id=? AND intent_id=?",
                    (lease_id, intent_id),
                ).fetchone()
                if (
                    row is None
                    or row["state"] != "acquired"
                    or digest(loads(row["payload_json"])) != digest(original)
                    or any(
                        row[key] is not None
                        for key in ("plan_sha256", "grant_id", "request_id", "result_json")
                    )
                ):
                    raise ValueError("CALIBRATION_NOT_SUBMITTED_LEASE_ALREADY_BOUND")
                for table in ("authoring_intents", "authoring_parents", "authoring_sessions"):
                    # Table identifiers are this fixed tuple, never caller input.
                    if (
                        connection.execute(
                            "SELECT 1 FROM " + table + " WHERE intent_id=?",
                            (intent_id,),
                        ).fetchone()
                        is not None
                    ):
                        raise ValueError("CALIBRATION_NOT_SUBMITTED_AUTHORITY_EXISTS:" + table)
                # Existing issuers persist canonical UUIDs literally in canonical
                # JSON. Filter candidates, then compare structured identities.
                jobs = connection.execute(
                    "SELECT request_json FROM jobs WHERE kind LIKE 'authoring.%' "
                    "AND (instr(request_json, ?) > 0 OR instr(request_json, ?) > 0)",
                    (intent_id, lease_id),
                ).fetchall()
                for job in jobs:
                    request = loads(job["request_json"])
                    metadata = request.get("plan", {}).get("calibration", {})
                    if (
                        request.get("intent_id") == intent_id
                        or metadata.get("lease_id") == lease_id
                    ):
                        raise ValueError("CALIBRATION_NOT_SUBMITTED_JOB_EXISTS")
                dispatches = connection.execute(
                    "SELECT envelope_json FROM authoring_dispatches "
                    "WHERE instr(envelope_json, ?) > 0 OR instr(envelope_json, ?) > 0",
                    (intent_id, lease_id),
                ).fetchall()
                for dispatch in dispatches:
                    envelope = loads(dispatch["envelope_json"])
                    context = envelope.get("authoring_context") or {}
                    kwargs = envelope.get("operation", {}).get("kwargs") or {}
                    if context.get("intent_id") == intent_id or kwargs.get("lease_id") == lease_id:
                        raise ValueError("CALIBRATION_NOT_SUBMITTED_DISPATCH_EXISTS")
                # bind_calibration_intent commits acquired->bound with its grant;
                # native entry requires that grant and a committed dispatch. No
                # supported cleanup restores acquired or prunes those records.
                yield {
                    "state": "not_submitted",
                    "intent_id": intent_id,
                    "lease_id": lease_id,
                    "lease_sha256": digest(original),
                    "basis": "acquired_lease_without_grant_job_or_dispatch",
                }
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise


def _register_authoring_session_locked(intent, approval_receipt, observed_instance, *, store):
    """Broker-only issuer; admission is re-observed, signed approval scope is exact."""
    root = _trusted_root(intent["runtime_root"])
    receipt = approval_receipt
    if not verify_mapping(receipt, _secret(root)) or receipt.get("expires_at", 0) <= time.time():
        raise ValueError("AUTHORING_APPROVAL_REJECTED")
    if (
        receipt.get("intent_id") != intent["intent_id"]
        or receipt.get("plan_sha256") != digest(intent["plan"])
        or receipt.get("policy_id") != "local_authoring_v1"
        or receipt.get("approval_basis")
        not in {"installed_local_edit_policy", "consumed_exact_confirmation"}
    ):
        raise ValueError("AUTHORING_APPROVAL_SCOPE_MISMATCH")
    scope = receipt["scope"]
    actual = observe_authoring(root, observed_instance["pid"])
    require_runtime_refs(intent["plan"], actual)
    if (
        actual["instance"] != observed_instance
        or scope["instance"] != actual["instance"]
        or scope["document_id"] != actual["document_id"]
        or scope["document_epoch"] != actual["document_epoch"]
    ):
        raise ValueError("AUTHORING_DOCUMENT_CHANGED_BEFORE_SUBMIT")
    allowed = intent["plan"].get("operations")
    if type(allowed) is not list or not allowed:
        raise ValueError("AUTHORING_OPERATIONS_REQUIRED")
    validate_plan_refs(intent["plan"])
    from ..shared.native_call_budget import require_admission_plan

    require_admission_plan(intent["plan"])
    for operation in allowed:
        DispatchOperation.model_validate(operation)
    key = digest(actual["instance"])
    with store.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            from ..generated_worker_lifecycle import require_worker_not_fenced

            require_worker_not_fenced(store.root, instance=actual["instance"], db=connection)
            existing = connection.execute(
                "SELECT * FROM authoring_sessions WHERE intent_id=?", (intent["intent_id"],)
            ).fetchone()
            if existing:
                if json.loads(existing["approval_json"]) != receipt:
                    raise ValueError("AUTHORING_APPROVAL_REUSE_CONFLICT")
                if existing["revoked"]:
                    raise ValueError("AUTHORING_GRANT_REVOKED")
                connection.execute("COMMIT")
                return json.loads(existing["grant_json"])
            owner = connection.execute(
                "SELECT * FROM authoring_owners WHERE instance_key=?", (key,)
            ).fetchone()
            if owner and owner["state"] != "released":
                owner_state = owner["state"]
                owner_grant = owner["grant_id"]
                job_id, job_state = None, None
                sess = connection.execute(
                    "SELECT intent_id FROM authoring_sessions WHERE grant_id=?",
                    (owner_grant,),
                ).fetchone()
                if sess:
                    intent_row = connection.execute(
                        "SELECT job_id FROM authoring_intents WHERE intent_id=?",
                        (sess["intent_id"],),
                    ).fetchone()
                    if intent_row:
                        job_id = intent_row["job_id"]
                        jrow = connection.execute(
                            "SELECT state FROM jobs WHERE id=?", (job_id,)
                        ).fetchone()
                        if jrow:
                            job_state = jrow["state"]
                detail = f"AUTHORING_WRITER_OWNED (owner_state={owner_state}"
                if job_id:
                    detail += f", blocking_job_id={job_id}, blocking_job_state={job_state}"
                detail += ")"
                raise AuthoringWriterOwnedError(
                    detail,
                    owner_state=owner_state,
                    grant_id=owner_grant,
                    job_id=job_id,
                    job_state=job_state,
                )
            generation = owner["generation"] + 1 if owner else 1
            grant = {
                "policy_type": "authoring_v1",
                "policy_id": receipt["policy_id"],
                "grant_id": str(uuid.uuid5(uuid.NAMESPACE_URL, receipt["signature"])),
                "intent_id": intent["intent_id"],
                "plan_sha256": digest(intent["plan"]),
                "risk": receipt["risk"],
                "instance": actual["instance"],
                "document_id": actual["document_id"],
                "document_epoch": actual["document_epoch"],
                "owner_generation": generation,
                "allowed_operations": allowed,
                "allowed_output_roots": scope["output_roots"],
                "expires_at": receipt["expires_at"],
                "runtime_root": str(root),
                "mutation": True,
            }
            from ..shared.calibration_scope import (
                bind_calibration_intent,
                has_installed_calibration_operation,
            )

            if has_installed_calibration_operation(intent["plan"]):
                bind_calibration_intent(
                    connection,
                    intent=intent,
                    approval_receipt=receipt,
                    observed=actual,
                    grant_id=grant["grant_id"],
                )
            connection.execute(
                "INSERT INTO authoring_sessions VALUES(?,?,?,?,?,0)",
                (
                    grant["grant_id"],
                    intent["intent_id"],
                    receipt["policy_id"],
                    canonical_json_bytes(receipt).decode(),
                    canonical_json_bytes(grant).decode(),
                ),
            )
            connection.execute(
                'INSERT INTO authoring_owners VALUES(?,?,?,?,NULL) ON CONFLICT(instance_key)'
                ' DO UPDATE SET '
                "grant_id=excluded.grant_id,generation=excluded.generation,state='idle',active_request=NULL",
                (key, grant["grant_id"], generation, "idle"),
            )
            connection.execute("COMMIT")
            return grant
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise


def revoke_unsubmitted_grant(store, grant):
    """Release only an idle grant with no durable intent, in the same write transaction.

    A submit may commit before raising or losing its acknowledgement. An existing
    job always retains ownership; cleanup is never permission to run it again.
    """
    with store.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            submitted = connection.execute(
                "SELECT job_id FROM authoring_intents WHERE intent_id=?", (grant["intent_id"],)
            ).fetchone()
            owner = connection.execute(
                "SELECT * FROM authoring_owners WHERE instance_key=?", (digest(grant["instance"]),)
            ).fetchone()
            if (
                submitted
                or not owner
                or owner["grant_id"] != grant["grant_id"]
                or owner["state"] != "idle"
                or owner["active_request"] is not None
            ):
                connection.execute("COMMIT")
                return False
            session = connection.execute(
                "SELECT * FROM authoring_sessions WHERE grant_id=?", (grant["grant_id"],)
            ).fetchone()
            if not session or json.loads(session["grant_json"]) != grant:
                raise ValueError("AUTHORING_CLEANUP_GRANT_MISMATCH")
            connection.execute(
                "UPDATE authoring_sessions SET revoked=1 WHERE grant_id=?", (grant["grant_id"],)
            )
            connection.execute(
                "UPDATE authoring_owners SET state='released' WHERE instance_key=? AND grant_id=?",
                (digest(grant["instance"]), grant["grant_id"]),
            )
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise


def _budget_policy_scope(job, grant, store, *, confirmed_context=None):
    """A writer may follow only its immediately preceding settled native read.

    Admission itself is read-only and performs the original fresh native fence.
    Before it runs, only the registered grant is checked; no writer is dispatched
    from that provisional check. No extra unjournaled native probe is issued.
    """
    from ..shared.native_call_budget import ADMISSION_PREFIX, require_admission_plan

    plan = job["request"]["plan"]
    require_admission_plan(plan)
    context = confirmed_context
    if context is None:
        parent_id = (job["request"].get("authoring_continuation") or {}).get(
            "parent_job_id", job["job_id"]
        )
        with store.connect() as connection:
            row = connection.execute(
                "SELECT a.context_json FROM authoring_parents p LEFT JOIN authoring_attempts a "
                "ON a.id=p.current_attempt_id WHERE p.job_id=?",
                (parent_id,),
            ).fetchone()
        context = (
            json.loads(row[0]) if row and row[0] else {"slice_start": 0, "confirmed_prefix": []}
        )
    index, local = _position(plan, context["slice_start"])
    if local != 0 or index >= len(plan["operations"]):
        raise ValueError("AUTHORING_NATIVE_CALL_ADMISSION_POSITION_INVALID")
    if index % 2 == 0:
        return None
    preceding = plan["stage_ids"][index - 1]
    if preceding != ADMISSION_PREFIX + plan["stage_ids"][index]:
        raise ValueError("AUTHORING_NATIVE_CALL_ADMISSION_PLAN_INVALID")
    rows = [
        row
        for row in context["confirmed_prefix"]
        if type(row) is dict
        and type(row.get("operation_index")) is int
        and row["operation_index"] == index - 1
        and row.get("stage_id") == preceding
        and row.get("result_state") == "confirmed"
    ]
    if len(rows) != 1 or type(rows[0].get("result")) is not dict:
        raise ValueError("AUTHORING_NATIVE_CALL_ADMISSION_RECEIPT_REQUIRED")
    actual = rows[0]["result"]
    # Resolution independently checks the complete signed counter chain too.
    resolve_operation(plan, index, context["confirmed_prefix"])
    if (
        actual.get("mutation_ownership_contract") != "authoring_v1"
        or actual.get("instance") != grant["instance"]
        or actual.get("document_id") != grant["document_id"]
        or actual.get("document_epoch") != grant["document_epoch"]
    ):
        raise ValueError("AUTHORING_NATIVE_CALL_ADMISSION_SCOPE_CHANGED")
    return actual


def resolve_authoring_policy(job, *, store, observe=True, _confirmed_context=None):
    request = validate_request(job["kind"], job["request"])
    with store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM authoring_sessions WHERE grant_id=?", (request["grant_id"],)
        ).fetchone()
        if not row:
            raise ValueError("AUTHORING_GRANT_MISSING")
        grant = json.loads(row["grant_json"])
        owner = connection.execute(
            "SELECT * FROM authoring_owners WHERE instance_key=?", (digest(grant["instance"]),)
        ).fetchone()
    from ..shared.native_call_budget import require_admission_plan

    budgeted = require_admission_plan(request["plan"]) is not None
    actual = (
        _budget_policy_scope(job, grant, store, confirmed_context=_confirmed_context)
        if budgeted
        else observe_authoring(request["runtime_root"], grant["instance"]["pid"])
        if observe
        else None
    )
    if actual is None and not budgeted:
        raise ValueError("AUTHORING_OBSERVATION_REQUIRED")
    if actual is not None:
        require_runtime_refs(request["plan"], actual)
        if request["plan"].get("capability_key") != runtime_key(actual):
            raise ValueError("AUTHORING_RUNTIME_CONTRACT_CHANGED")
    if (
        grant["plan_sha256"] != digest(request["plan"])
        or grant["intent_id"] != request["intent_id"]
        or not owner
        or owner["grant_id"] != grant["grant_id"]
    ):
        raise ValueError("AUTHORING_GRANT_SCOPE_MISMATCH")
    validate_authoring_grant(
        grant,
        admission={
            "instance": (actual or grant)["instance"],
            "document_id": (actual or grant)["document_id"],
            "document_epoch": (actual or grant)["document_epoch"],
            "owner_generation": owner["generation"],
            "grant_id": row["grant_id"],
            "grant_sha256": digest(grant),
            "revoked": bool(row["revoked"]),
            "policy_id": row["policy_id"],
        },
    )
    return AuthoringPolicy(grant)


def create_authoring_runtime(job):
    from ..bootstrap import create_windows_runtime

    root = _trusted_root(job["request"]["runtime_root"])
    if job["policy"].get("policy_type") != "authoring_v1":
        raise ValueError("AUTHORING_POLICY_REQUIRED")
    return create_windows_runtime(root)


def _native_budget_settlement(envelope, receipt, context, plan):
    """Counters come from signed native envelopes and prior settled stage rows."""
    from ..shared.native_call_budget import (
        ARGUMENT,
        CONTRACT,
        RESULT,
        validate_plan_budget,
        validate_report,
    )

    declared = validate_plan_budget(plan) if type(plan) is dict else None
    allowance = envelope["operation"].get("kwargs", {}).get(ARGUMENT)
    if declared is None and ARGUMENT not in envelope["operation"].get("kwargs", {}):
        return None
    limit = allowance
    if declared is not None:
        index, local = _position(plan, context["slice_start"])
        if (
            local != 0
            or index >= len(plan["operations"])
            or digest(resolve_operation(plan, index, context["confirmed_prefix"]))
            != digest(envelope["operation"])
        ):
            raise ValueError("AUTHORING_NATIVE_CALL_BUDGET_OPERATION_MISMATCH")
        limit = declared["limit"]
        for prior in range(index):
            rows = [
                row
                for row in context["confirmed_prefix"]
                if type(row) is dict
                and type(row.get("operation_index")) is int
                and row["operation_index"] == prior
                and row.get("result_state") == "confirmed"
            ]
            if len(rows) != 1:
                raise ValueError("AUTHORING_NATIVE_CALL_BUDGET_PREFIX_INVALID")
            prior_counter = rows[0].get(RESULT)
            if prior_counter is None and type(rows[0].get("result")) is dict:
                prior_counter = rows[0]["result"].get(RESULT)
            limit = validate_report(prior_counter, limit=limit)
        if type(allowance) is not int or allowance != limit:
            raise ValueError("AUTHORING_NATIVE_CALL_BUDGET_CHAIN_INVALID")
    remaining = validate_report(receipt.get(RESULT), limit=limit)
    payload = receipt.get("result")
    if (
        envelope["operation"].get("kind") == "workflow"
        and type(payload) is dict
        and digest(payload.get(RESULT)) != digest(receipt[RESULT])
    ):
        raise ValueError("AUTHORING_NATIVE_CALL_BUDGET_RESULT_MISMATCH")
    if declared is None:
        return {
            **receipt[RESULT],
            "scope": "dispatch_native_calls",
            "prepare_discovery_included": False,
        }
    return {
        "contract": CONTRACT,
        "enforced": True,
        "limit": declared["limit"],
        "used": declared["limit"] - remaining,
        "remaining": remaining,
        "scope": "authoring_job_native_calls",
        "prepare_discovery_included": False,
    }


def authenticated_settlement(
    envelope, receipt, context, *, secret, plan=None, observe_saved_file=False
):
    if not verify_mapping(receipt, secret):
        raise ValueError("AUTHORING_RECEIPT_SIGNATURE_INVALID")
    for key in (
        "request_id",
        "session_id",
        "protocol_version",
        "target_pid",
        "target_instance",
        "authoring_context_version",
        "authoring_context",
    ):
        if receipt.get(key) != envelope.get(key):
            raise ValueError("AUTHORING_RECEIPT_CORRELATION_INVALID:" + key)
    if receipt.get("capability_id") != envelope["operation"]["capability_id"]:
        raise ValueError("AUTHORING_RECEIPT_CAPABILITY_INVALID")
    native_budget = _native_budget_settlement(envelope, receipt, context, plan)
    from ..shared.workflow_results import project_workflow_result

    result = project_workflow_result(envelope["operation"].get("workflow"), receipt)
    if (
        observe_saved_file
        and envelope["operation"].get("workflow") in {"checkpoint", "save_project"}
        and result.get("status") == "ok"
    ):
        path = Path(envelope["operation"]["kwargs"]["path"])
        output = receipt.get("result")
        try:
            present = path.is_file() and path.stat().st_size > 0
            returned_path = output.get("path") if isinstance(output, dict) else None
            path_matches = (
                isinstance(returned_path, str)
                and bool(returned_path)
                and os.path.normcase(str(Path(returned_path).resolve()))
                == os.path.normcase(str(path.resolve()))
            )
        except OSError:
            present = False
            path_matches = False
        if path_matches and present:
            result = {**result, "effect_state": "applied", "postcondition_state": "passed"}
        else:
            result = {**result, "status": "error", "postcondition_state": "failed"}
    payload = result.get("result") or {}
    prefix = list(context["confirmed_prefix"])
    next_index = context["slice_start"]
    carry = context["carry"]
    workflow = envelope["operation"].get("workflow")
    if workflow == "api_batch" and isinstance(payload, dict):
        rows = payload.get("results") or []
        kwargs = envelope["operation"]["kwargs"]
        calls, local_start = kwargs["calls"], kwargs.get("start", 0)
        if type(rows) is not list or len(rows) > len(calls) - local_start:
            raise ValueError("AUTHORING_BATCH_RECEIPT_ROWS_INVALID")
        successful = []
        for offset, row in enumerate(rows):
            call_index = local_start + offset
            call = calls[call_index]
            if (
                type(row) is not dict
                or type(row.get("ok")) is not bool
                or row.get("id") != str(call.get("id", call_index))
                or (
                    "function" in row and row["function"] != call["module"] + "." + call["function"]
                )
            ):
                raise ValueError("AUTHORING_BATCH_RECEIPT_CALL_MISMATCH")
            if row.get("ok") is not True:
                break
            # Native batch rows intentionally have no index. Bind them to the
            # immutable call list here; never trust a host/client index marker.
            successful.append({**row, "index": call_index, "explicit_id": "id" in call})
        prefix.extend(successful)
        next_index += len(successful)
        if any(row.get("ok") is not True for row in rows):
            result["status"] = "error"
        else:
            carry = payload.get("carry", {})
    elif workflow == "simulate_for" and result.get("status") in {"ok", "error"}:
        count = payload.get("steps_done")
        if type(count) is not int or count < 0 or (count == 0 and result.get("status") == "ok"):
            raise ValueError("AUTHORING_SIMULATION_PROGRESS_INVALID")
        next_index += count
        if count:
            prefix.append({"request_id": envelope["request_id"], "steps_done": count})
    elif result.get("status") == "ok":
        row = {"request_id": envelope["request_id"], "result": result.get("result")}
        if native_budget is not None:
            # Keep scalar/list API values intact. This counter is projected from
            # the signed outer envelope, never an added field in a native value.
            row["native_call_budget"] = receipt["native_call_budget"]
        if plan is not None and "stage_ids" in plan:
            index, local = _position(plan, context["slice_start"])
            if (
                local != 0
                or index >= len(plan["operations"])
                or digest(resolve_operation(plan, index, context["confirmed_prefix"]))
                != digest(envelope["operation"])
            ):
                raise ValueError("AUTHORING_STAGE_RECEIPT_OPERATION_MISMATCH")
            # A signed return alone is insufficient. Only a fully settled direct
            # producer can supply an address/value to a subsequent approved stage.
            if result.get("effect_state") in {"none", "applied", "partial"} and result.get(
                "postcondition_state"
            ) in {"passed", "not_applicable"}:
                row.update(
                    stage_id=plan["stage_ids"][index],
                    operation_index=index,
                    result_state="confirmed",
                )
        prefix.append(row)
        next_index += 1
    if not context["slice_start"] <= next_index <= context["slice_end"]:
        raise ValueError("AUTHORING_RECEIPT_PREFIX_INVALID")
    settlement = {
        "authenticated": True,
        "request_id": envelope["request_id"],
        "status": result["status"],
        "native_started": result.get("native_started") is True,
        "effect_state": result.get("effect_state", "unknown"),
        "postcondition_state": result.get("postcondition_state", "not_checked"),
        "confirmed_prefix": prefix,
        "next_index": next_index,
        "carry": carry,
        "result": result,
    }
    if native_budget is not None:
        settlement["native_call_budget"] = native_budget
    return settlement


def authenticated_transport_settlement(envelope, receipt, context, *, secret):
    """Adopt only the original signed proof that this exact request was never published.

    This is a transport receipt, not a native response. Queue absence, a return
    boolean, and prepared/publishing journal states cannot establish non-entry.
    """
    if (
        type(receipt) is not dict
        or set(receipt) != {"request_id", "request_signature", "phase", "signature"}
        or receipt.get("phase") != "not_submitted"
    ):
        raise ValueError("AUTHORING_TRANSPORT_RECEIPT_SCHEMA_INVALID")
    if not verify_mapping(receipt, secret):
        raise ValueError("AUTHORING_TRANSPORT_RECEIPT_SIGNATURE_INVALID")
    if type(envelope) is not dict or not verify_mapping(envelope, secret):
        raise ValueError("AUTHORING_TRANSPORT_ENVELOPE_SIGNATURE_INVALID")
    request_id = envelope.get("request_id")
    if (
        type(request_id) is not str
        or str(uuid.UUID(request_id)) != request_id
        or receipt["request_id"] != request_id
        or receipt["request_signature"] != envelope.get("signature")
    ):
        raise ValueError("AUTHORING_TRANSPORT_RECEIPT_CORRELATION_INVALID")
    result = {
        "status": "precondition_failed",
        "transport_state": "not_submitted",
        "receipt_kind": "transport_publication",
        "request_id": request_id,
        "native_started": False,
        "effect_state": "none",
        "postcondition_state": "not_checked",
        "reason_code": "AUTHORING_REQUEST_NOT_PUBLISHED",
        "automatic_retry_allowed": False,
        "transport_receipt": receipt,
    }
    return {
        "authenticated": True,
        "request_id": request_id,
        "receipt_kind": "transport_publication",
        "status": "precondition_failed",
        "native_started": False,
        "effect_state": "none",
        "postcondition_state": "not_checked",
        "confirmed_prefix": context["confirmed_prefix"],
        "next_index": context["slice_start"],
        "carry": context["carry"],
        "result": result,
    }


def _transport_receipt(client, envelope):
    from ..ipc import _read_bounded_bytes

    request_id = envelope.get("request_id")
    if type(request_id) is not str or str(uuid.UUID(request_id)) != request_id:
        raise ValueError("AUTHORING_TRANSPORT_REQUEST_ID_INVALID")
    try:
        raw = _read_bounded_bytes(client.publication_dir / (request_id + ".json"), 4097)
    except FileNotFoundError:
        return None
    if len(raw) > 4096:
        raise ValueError("AUTHORING_TRANSPORT_RECEIPT_TOO_LARGE")
    return loads(raw)


def _finish_transport_failure(job, attempt, *, store):
    """Settle non-entry without ever manufacturing a native receipt or continuation."""
    dispatch = attempt["dispatches"][-1]
    settlement = dispatch["settlement"]
    if settlement.get("receipt_kind") != "transport_publication" or attempt["state"] not in {
        "failed",
        "cancelled",
    }:
        raise ValueError("AUTHORING_TRANSPORT_FAILURE_REQUIRED")
    release_native(store, job["policy"], dispatch["request_id"], release=True)
    parent = store.status(attempt["parent_job_id"])
    state = "cancelled" if parent["cancel_requested"] else "failed"
    prefix = settlement["confirmed_prefix"]
    value = {
        **settlement["result"],
        "job_state": state,
        "confirmed_prefix": prefix,
        "carry": settlement["carry"],
        "next_index": settlement["next_index"],
        "request_native_started": False,
        "request_effect_state": "none",
        "native_started": bool(prefix),
        "effect_state": "partial" if prefix else "none",
    }
    outcome = store.transition(parent["job_id"], state, result=value)
    if job["job_id"] != parent["job_id"]:
        store.transition(job["job_id"], state, result=value)
    return outcome


def release_native(store, grant, request_id, *, release=False):
    with store.connect() as connection:
        connection.execute(
            'UPDATE authoring_owners SET state=?,active_request=NULL WHERE instance_key=? '
            'AND grant_id=? AND (active_request=? OR active_request IS NULL)',
            (
                "released" if release else "idle",
                digest(grant["instance"]),
                grant["grant_id"],
                request_id,
            ),
        )


def _units(operation):
    return operation_units(operation)


def _position(plan, cursor):
    base = 0
    for index, operation in enumerate(plan["operations"]):
        count = _units(operation)
        if base <= cursor < base + count:
            return index, cursor - base
        base += count
    return len(plan["operations"]), 0


def initial_context(job):
    grant, plan = job["policy"], job["request"]["plan"]
    from ..shared.native_call_budget import require_admission_plan

    require_admission_plan(plan)
    return {
        "compiled_plan_sha256": digest(plan),
        "capability_key": plan["capability_key"],
        "document_identity": {"instance": grant["instance"], "document_id": grant["document_id"]},
        "document_epoch": grant["document_epoch"],
        "owner_generation": grant["owner_generation"],
        "checkpoint_id": plan.get("checkpoint_path"),
        "slice_start": 0,
        "slice_end": sum(_units(operation) for operation in plan["operations"]),
        "carry": {},
        "confirmed_prefix": [],
        "grant_id": grant["grant_id"],
        "local_start": 0,
    }


def wire_context(job, attempt):
    context = attempt["context"]
    return {
        "parent_job_id": attempt["parent_job_id"],
        "attempt_id": attempt["id"],
        "stage_id": attempt["stage_id"],
        "intent_id": job["request"]["intent_id"],
        "compiled_plan_sha256": context["compiled_plan_sha256"],
        "document_id": job["policy"]["document_id"],
        "document_epoch": context["document_epoch"],
        "owner_generation": context["owner_generation"],
        "grant_id": context["grant_id"],
        "grant_sha256": digest(job["policy"]),
        "slice_start": context["slice_start"],
        "confirmed_prefix_sha256": digest(context["confirmed_prefix"]),
    }


def _receipt_projection(envelope, receipt, context, *, secret, plan=None):
    return authenticated_settlement(
        envelope, receipt, context, secret=secret, plan=plan, observe_saved_file=True
    )


def _continue_or_finish(job, attempt, *, store):
    dispatch = attempt["dispatches"][-1]
    settlement = dispatch["settlement"]
    parent_id = attempt["parent_job_id"]
    grant = job["policy"]
    if attempt["state"] == "unknown":
        return store.transition(
            parent_id,
            "unknown",
            result={
                "status": "unknown_outcome",
                "effect_state": "unknown",
                "request_id": dispatch["request_id"],
                "attempt_id": attempt["id"],
                "automatic_retry_allowed": False,
                "confirmed_prefix": attempt["context"]["confirmed_prefix"],
                "native_receipt": dispatch["receipt"],
            },
        )
    release_native(store, grant, dispatch["request_id"])
    parent = store.status(parent_id)
    if attempt["state"] != "confirmed" or parent["cancel_requested"]:
        release_native(store, grant, dispatch["request_id"], release=True)
        state = "cancelled" if parent["cancel_requested"] else "failed"
        return store.transition(
            parent_id,
            state,
            result={
                **(settlement.get("result") or {}),
                "job_state": state,
                "native_receipt": dispatch["receipt"],
                "confirmed_prefix": settlement.get("confirmed_prefix"),
                **(
                    {"native_call_budget": settlement["native_call_budget"]}
                    if "native_call_budget" in settlement
                    else {}
                ),
            },
        )
    next_index = settlement["next_index"]
    if job["kind"] == "authoring.garment":
        from ..ordinary_garment_phases import evaluate_ordinary_phase

        evaluated = evaluate_ordinary_phase(job, attempt, store=store)
        if evaluated is not None:
            unknown = (
                evaluated.get("status") == "unknown_outcome"
                or evaluated.get("effect_state") == "unknown"
            )
            if not unknown:
                release_native(store, grant, dispatch["request_id"], release=True)
            return store.transition(
                parent_id,
                "unknown" if unknown else "failed",
                result={
                    **evaluated,
                    "confirmed_prefix": settlement["confirmed_prefix"],
                    "native_receipt": dispatch["receipt"],
                    "automatic_retry_allowed": False,
                    **(
                        {"native_call_budget": settlement["native_call_budget"]}
                        if "native_call_budget" in settlement
                        else {}
                    ),
                },
            )
        # A trusted consumer may run while cancellation arrives. Its settled
        # result remains recorded, but no later operation or completion follows.
        if store.status(parent_id)["cancel_requested"]:
            release_native(store, grant, dispatch["request_id"], release=True)
            return store.transition(
                parent_id,
                "cancelled",
                result={
                    **(settlement.get("result") or {}),
                    "job_state": "cancelled",
                    "confirmed_prefix": settlement["confirmed_prefix"],
                    "native_receipt": dispatch["receipt"],
                    **(
                        {"native_call_budget": settlement["native_call_budget"]}
                        if "native_call_budget" in settlement
                        else {}
                    ),
                },
            )
    if next_index >= attempt["context"]["slice_end"]:
        prefix = settlement["confirmed_prefix"]
        plan = job["request"]["plan"]
        if job["kind"] == "authoring.batch":
            calls = [row for row in prefix if "index" in row]
            mode = plan.get("return_values", "all")
            if mode == "errors":
                calls = [row for row in calls if not row.get("ok")]
            elif mode == "refs":
                calls = [
                    row
                    if row.get("explicit_id")
                    else {k: v for k, v in row.items() if k != "value"}
                    for row in calls
                ]
            payload = {
                "status": "ok",
                "results": calls,
                "executed": len(prefix) - int(bool(plan.get("checkpoint_path"))),
                "succeeded": len(prefix) - int(bool(plan.get("checkpoint_path"))),
                "failed_at": None,
            }
        elif job["kind"] == "authoring.simulation":
            done = sum(row.get("steps_done", 0) for row in prefix)
            payload = {
                "phase": "completed_steps",
                "completed_steps": done,
                "remaining_steps": 0,
                "quality_state": "not_evaluated",
            }
        else:
            payload = settlement["result"].get("result")
        with store.connect() as connection:
            projections = [
                json.loads(row[0])
                for row in connection.execute(
                    'SELECT d.settlement_json FROM authoring_dispatches d JOIN '
                    'authoring_attempts a '
                    "ON a.id=d.attempt_id WHERE a.parent_job_id=? AND d.state='settled' "
                    "AND d.settlement_json IS NOT NULL",
                    (parent_id,),
                )
            ]
        applied = any(item.get("effect_state") in {"applied", "partial"} for item in projections)
        result = {
            "status": "ok",
            "job_state": "completed",
            "result": payload,
            "execution_state": "completed",
            "quality_state": "not_evaluated",
            "delivery_state": "unverified",
            "native_started": any(item.get("native_started") is True for item in projections),
            "changed": applied,
            "effect_state": "applied" if applied else "none",
            "postcondition_state": "passed",
            "success_scope": "native_solver_steps_returned"
            if job["kind"] == "authoring.simulation"
            else "native_calls_returned"
            if job["kind"] == "authoring.batch"
            else settlement["result"].get("success_scope", "native_calls_returned"),
            "confirmed_prefix": prefix,
            "native_receipt": dispatch["receipt"],
        }
        if "native_call_budget" in settlement:
            result["native_call_budget"] = settlement["native_call_budget"]
        if job["kind"] == "authoring.garment":
            from ..ordinary_garment_phases import ordinary_phase_summary

            result.update(ordinary_phase_summary(job, store=store))
        release_native(store, grant, dispatch["request_id"], release=True)
        return store.transition(parent_id, "completed", result=result)
    context = {
        **attempt["context"],
        "slice_start": next_index,
        "confirmed_prefix": settlement["confirmed_prefix"],
        "carry": settlement["carry"],
    }
    old_index, _ = _position(job["request"]["plan"], attempt["context"]["slice_start"])
    index, local = _position(job["request"]["plan"], next_index)
    context["local_start"] = local
    if index != old_index:
        context["carry"] = {}

    def validate(old, new, confirmed):
        from ..shared.native_call_budget import validate_plan_budget

        if validate_plan_budget(job["request"]["plan"]) is not None:
            resolve_authoring_policy(job, store=store, _confirmed_context=new)
            # The immutable document identity is still fenced again by the next
            # journaled native admission. No extra read is hidden in this CAS.
            actual = grant
        else:
            resolve_authoring_policy(job, store=store)
            actual = grant
        return {
            **new,
            "document_identity": {
                "instance": actual["instance"],
                "document_id": actual["document_id"],
            },
            "document_epoch": actual["document_epoch"],
            "grant_valid": True,
            "ownership_valid": True,
            "prefix_valid": confirmed["confirmed_prefix"] == new["confirmed_prefix"],
        }

    # A phase transition needs no dynamic carry. The settled receipt records exactly that.
    # Only batch slices keep a carry; it is never provided by the external client.
    if index != old_index and settlement["carry"]:
        raise ValueError("AUTHORING_PHASE_CARRY_UNEXPECTED")
    continued = store.create_continuation(
        attempt["id"],
        expected_version=attempt["version"],
        context=context,
        validate_context=validate,
    )
    return {
        "status": "running",
        "state": "running",
        "job_id": parent_id,
        "broker_continuation": continued["job_id"],
        "attempt_id": continued["id"],
    }


def _finish_continuation_not_admitted(
    job, settled, *, error, store, continuation: bool = False
):
    """Fail cleanly when an already-settled slice cannot admit its next continuation.

    Because the preceding native dispatch already settled cleanly (non-unknown),
    its effects are verified in confirmed_prefix and the instance writer lock can
    be released without leaving the MD session stuck in unknown_outcome.
    """
    if settled.get("state") == "unknown":
        raise error
    dispatch = settled["dispatches"][-1]
    settlement = dispatch.get("settlement") or {}
    prefix = settlement.get("confirmed_prefix")
    if prefix is None:
        prefix = settled.get("context", {}).get("confirmed_prefix")
    applied = bool(prefix) or settlement.get("effect_state") in {"applied", "partial"}
    release_native(store, job["policy"], dispatch["request_id"], release=True)
    err_text = str(error)
    value = {
        "status": "precondition_failed",
        "reason_code": "AUTHORING_CONTINUATION_NOT_ADMITTED",
        "error": err_text,
        "effect_state": "partial" if applied else "none",
        "changed": applied,
        "native_started": bool(settlement.get("native_started") or applied),
        "attempt_id": settled["id"],
        "request_id": dispatch["request_id"],
        "automatic_retry_allowed": False,
        "native_receipt": dispatch["receipt"],
        "confirmed_prefix": prefix,
    }
    if "document_epoch" in err_text:
        value["recovery_hint"] = (
            "The MD document_epoch advanced (e.g. spontaneous UI mouse/keyboard/wheel "
            "input in MD) between slices. Already-confirmed work is preserved in "
            "confirmed_prefix and the authoring writer lock has been released; inspect "
            "the scene and continue remaining work safely."
        )
    parent_id = settled["parent_job_id"]
    outcome = store.transition(parent_id, "failed", result=value)
    if continuation and job["job_id"] != parent_id:
        store.transition(job["job_id"], "failed", result=value)
    return outcome


def run_authoring_job(job):
    """Execute one bounded slice. The broker schedules each next confirmed attempt."""
    from ..lock import InterProcessLock

    store = job["_store"]
    request, grant = job["request"], job["policy"]
    continuation = request.get("authoring_continuation")
    attempt, runtime = None, None
    parent_id = continuation["parent_job_id"] if continuation else job["job_id"]
    publication_attempted = False
    dispatch = None
    try:
        attempt = (
            store.inspect_attempt(continuation["attempt_id"])
            if continuation
            else store.begin_attempt(job["job_id"], "authoring", context=initial_context(job))
        )
        parent_id = attempt["parent_job_id"]
        runtime = create_authoring_runtime(job)
        with InterProcessLock(
            "authoring-" + digest(grant["instance"]), timeout=0, directory=store.root / "locks"
        ):
            resolve_authoring_policy(job, store=store)
            if job["cancel"]():
                release_native(store, grant, None, release=True)
                store.transition(
                    attempt["parent_job_id"],
                    "cancelled",
                    result={"status": "cancelled", "effect_state": "none"},
                )
                return {"authoring_handled": True, "job_id": job["job_id"]}
            index, local = _position(request["plan"], attempt["context"]["slice_start"])
            operation = resolve_operation(
                request["plan"], index, attempt["context"]["confirmed_prefix"]
            )
            kwargs = dict(operation.get("kwargs") or {})
            if operation.get("workflow") == "api_batch":
                kwargs.update(
                    start=local,
                    seed=attempt["context"]["carry"],
                    budget_ms=3000,
                    return_values="all",
                )
            elif operation.get("workflow") == "simulate_for":
                kwargs.update(steps=kwargs["steps"] - local, budget_ms=1500)
            operation["kwargs"] = kwargs
            from ..ordinary_garment_phases import prepare_ordinary_phase

            prepare_ordinary_phase(job, attempt, operation, runtime=runtime, store=store)
            client = runtime.dispatcher_factory(grant["instance"]["pid"])
            from ..shared.native_call_budget import ADMISSION_CONTRACT

            admission = (
                request["plan"].get("native_call_admission_contract") == ADMISSION_CONTRACT
                and index % 2 == 0
            )
            prepared = client.prepare_request(
                DispatchOperation.model_validate(operation),
                Risk.READ_ONLY if admission else Risk(grant["risk"]),
                ownership_context=wire_context(job, attempt),
                timeout=request["timeout"],
            )
            dispatch = store.record_prepared(
                attempt["id"], prepared.envelope, expected_version=attempt["version"]
            )
            publication_attempted = True
            result = client.submit_prepared(prepared, journal_dispatch_id=dispatch["id"])
            raw = read_json(client.responses_dir / f"{prepared.request_id}.json")
            if not isinstance(raw, dict):
                marker = _transport_receipt(client, prepared.envelope)
                if marker is not None:
                    current = store.inspect_attempt(attempt["id"])
                    settled = store.settle_attempt(
                        attempt["id"],
                        request_id=prepared.request_id,
                        receipt=marker,
                        expected_version=current["version"],
                        validate_receipt=lambda e, r, c: authenticated_transport_settlement(
                            e, r, c, secret=client.secret
                        ),
                    )
                    return {
                        "authoring_handled": True,
                        **_finish_transport_failure(job, settled, store=store),
                    }
                store.transition(
                    attempt["parent_job_id"],
                    "unknown",
                    result={
                        **result,
                        "status": "unknown_outcome",
                        "effect_state": "unknown",
                        "native_started": None,
                        "transport_state": "unknown",
                        "reason_code": "AUTHORING_NO_AUTHENTICATED_RECEIPT",
                        "request_id": prepared.request_id,
                        "attempt_id": attempt["id"],
                        "automatic_retry_allowed": False,
                    },
                )
                return {"authoring_handled": True, "job_id": job["job_id"]}
            current = store.inspect_attempt(attempt["id"])
            settled = store.settle_attempt(
                attempt["id"],
                request_id=prepared.request_id,
                receipt=raw,
                expected_version=current["version"],
                validate_receipt=lambda e, r, c: _receipt_projection(
                    e, r, c, secret=client.secret, plan=request["plan"]
                ),
            )
            try:
                outcome = _continue_or_finish(job, settled, store=store)
            except (ValueError, OSError, RuntimeError) as error:
                if settled["state"] == "unknown":
                    raise
                outcome = _finish_continuation_not_admitted(
                    job,
                    settled,
                    error=error,
                    store=store,
                    continuation=bool(continuation),
                )
                return {"authoring_handled": True, **outcome}
            if continuation:
                store.transition(
                    job["job_id"],
                    "unknown" if settled["state"] == "unknown" else "completed",
                    result=outcome,
                )
            return {"authoring_handled": True, **outcome}
    except Exception as error:
        if not publication_attempted:
            release_native(store, grant, None, release=True)
        value = {
            "status": "unknown_outcome" if publication_attempted else "precondition_failed",
            "effect_state": "unknown" if publication_attempted else "none",
            "native_started": None if publication_attempted else False,
            "attempt_id": attempt["id"] if attempt else None,
            "error": f"{type(error).__name__}: {error}",
            "automatic_retry_allowed": False,
        }
        if dispatch:
            value["request_id"] = dispatch["request_id"]
        state = "unknown" if publication_attempted else "failed"
        outcome = store.transition(parent_id, state, result=value)
        if continuation:
            store.transition(job["job_id"], state, result=value)
        return {"authoring_handled": True, **outcome}
    finally:
        if runtime is not None:
            runtime.close()


def reconcile_pending(store, *, max_requests=8, deadline=None):
    """Read existing receipts only; this is called by the broker scheduler, never status."""
    from ..ipc import DispatcherClient

    deadline = time.monotonic() + 1 if deadline is None else deadline
    reconciled = []
    for dispatch in store.pending_dispatches(limit=max_requests):
        if time.monotonic() >= deadline:
            break
        attempt = store.inspect_attempt(dispatch["attempt_id"])
        parent = store.status(attempt["parent_job_id"])
        request = parent["request"]
        if parent["kind"] not in AUTHORING_KINDS:
            continue
        root = _trusted_root(request["runtime_root"])
        observer = DispatcherClient.observer(root, pid=dispatch["envelope"].get("target_pid"))
        # Observer checks original signed provenance and receipt; no bootstrap or publication.
        try:
            observed = observer.observe(dispatch["request_id"])
        except LookupError:
            # Transport retention can expire before a late receipt arrives.
            # Keep this dispatch unresolved and inspect the other originals.
            continue
        transport_only = observed.get("authenticated_response") is not True
        if transport_only:
            try:
                receipt = _transport_receipt(observer, dispatch["envelope"])
                if receipt is None:
                    continue
                # Validate before selecting this route; an invalid marker leaves uncertainty intact.
                authenticated_transport_settlement(
                    dispatch["envelope"], receipt, attempt["context"], secret=observer.secret
                )
            except (ValueError, OSError):
                continue
        else:
            receipt = read_json(observer.responses_dir / f"{dispatch['request_id']}.json")
        if receipt == dispatch.get("receipt"):
            continue

        def validate_receipt(
            envelope,
            response,
            context,
            *,
            secret=observer.secret,
            transport_only=transport_only,
            plan=request["plan"],
        ):
            if transport_only:
                return authenticated_transport_settlement(
                    envelope, response, context, secret=secret
                )
            return _receipt_projection(envelope, response, context, secret=secret, plan=plan)

        settled = store.settle_attempt(
            attempt["id"],
            request_id=dispatch["request_id"],
            receipt=receipt,
            expected_version=attempt["version"],
            validate_receipt=validate_receipt,
        )
        with store.connect() as connection:
            session = connection.execute(
                "SELECT grant_json FROM authoring_sessions WHERE grant_id=?", (request["grant_id"],)
            ).fetchone()
        job = {
            "job_id": parent["job_id"],
            "kind": parent["kind"],
            "request": request,
            "policy": json.loads(session[0]),
            "_store": store,
        }
        if transport_only:
            reconciled.append(_finish_transport_failure(job, settled, store=store))
            continue
        try:
            reconciled.append(_continue_or_finish(job, settled, store=store))
        except (ValueError, OSError, RuntimeError) as error:
            if settled["state"] == "unknown":
                raise
            # Retain late evidence even when the document no longer admits continuation.
            reconciled.append(
                _finish_continuation_not_admitted(job, settled, error=error, store=store)
            )
    return reconciled


def issue_v4_authoring_grant(
    bridge,
    *,
    intent_id: str,
    plan: dict,
    checkpoint_root: str | Path,
    pid: int | None = None,
    session=None,
    protected_original: str | Path | None = None,
    allow_in_place_overwrite: bool = False,
    ttl_seconds: float = 600.0,
) -> dict:
    """Issue a signed ``ordinary_authoring_v1`` grant for durable V4 ordinary document edits.

    Unlike ``fixture_v1`` grants, this binds to the live observed MD document without requiring
    a pre-registered ``project_copy`` fixture manifest, while keeping full broker WAL, fence,
    HMAC signature, and protected-original safeguards intact.
    """
    from ..security import sign_mapping
    from ..shared.protocol import positive_seconds
    from ..workorder.native_garment_policy import native_scope

    if type(intent_id) is not str or not 0 < len(intent_id) <= 256:
        raise ValueError("AUTHORING_V4_INTENT_ID_INVALID")
    if type(plan) is not dict or not plan:
        raise ValueError("AUTHORING_V4_PLAN_INVALID")
    positive_seconds(ttl_seconds)
    session = session if session is not None else bridge.session(pid)
    snapshot = session.inspect().value
    scope = native_scope(session, snapshot)
    now = time.time()
    grant = {
        "policy_type": "ordinary_authoring_v1",
        "policy_id": "local_authoring_v1",
        "mutation": True,
        "intent_id": intent_id,
        "plan_sha256": hashlib.sha256(canonical_json_bytes(plan)).hexdigest(),
        "scope": scope,
        "checkpoint_root": str(Path(checkpoint_root).resolve()),
        "protected_original": (
            str(Path(protected_original).resolve()) if protected_original is not None else None
        ),
        "allow_in_place_overwrite": bool(allow_in_place_overwrite),
        "issued_at": now,
        "expires_at": now + float(ttl_seconds),
    }
    secret = _secret(bridge.root)
    return {**grant, "signature": sign_mapping(grant, secret)}


def validate_v4_authoring_grant(
    grant: dict,
    *,
    bridge,
    intent_id: str | None = None,
    plan: dict | None = None,
    observed_document_id: str | None = None,
    observed_generation: int | None = None,
) -> dict:
    """Verify signature, TTL, intent/plan digest, and live document scope of a V4 grant."""
    if type(grant) is not dict:
        raise ValueError("AUTHORING_V4_GRANT_INVALID")
    secret = _secret(bridge.root)
    if not verify_mapping(grant, secret):
        raise ValueError("AUTHORING_V4_GRANT_SIGNATURE_INVALID")
    if grant.get("policy_type") != "ordinary_authoring_v1":
        raise ValueError("AUTHORING_V4_GRANT_TYPE_INVALID")
    if type(grant.get("expires_at")) not in (int, float) or grant["expires_at"] <= time.time():
        raise ValueError("AUTHORING_V4_GRANT_EXPIRED")
    if intent_id is not None and grant.get("intent_id") != intent_id:
        raise ValueError("AUTHORING_V4_GRANT_INTENT_MISMATCH")
    if plan is not None:
        expected_sha = hashlib.sha256(canonical_json_bytes(plan)).hexdigest()
        if grant.get("plan_sha256") != expected_sha:
            raise ValueError("AUTHORING_V4_GRANT_PLAN_MISMATCH")
    scope = grant.get("scope")
    if (
        type(scope) is not dict
        or scope.get("config_sha256") != bridge.config_sha256
        or scope.get("contracts_sha256") != digest(bridge.bindings)
    ):
        raise ValueError("AUTHORING_V4_GRANT_SCOPE_MISMATCH")
    if observed_document_id is not None and scope.get("document_id") != observed_document_id:
        raise ValueError("AUTHORING_V4_GRANT_DOCUMENT_CHANGED")
    if observed_generation is not None and scope.get("document_generation") != observed_generation:
        raise ValueError("AUTHORING_V4_GRANT_GENERATION_STALE")
    return grant
