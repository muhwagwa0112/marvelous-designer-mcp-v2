"""One-use disposable calibration authority at the ordinary native boundary.

All state transitions use the caller's existing broker transaction. This module
is bundled into MD, so it uses only stdlib and shared modules. Raw capture files
and request flags never issue a lease.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import native_call_budget as budget
from .authoring_scope import runtime_key
from .bootstrap import observe_process_identity
from .codec import canonical_bytes, digest, loads, verify

CONTRACT = "disposable_calibration_v1"
# Export includes native DTO construction/setters and mandatory observations.
# The observed 38-field DTO costs 40 calls including ExportOBJW; observed
# admission/outer reads add 35 (75 total). Pattern cases retain their 64 cap.
DEFAULT_EXPORT_JOB_CALLS = 128
MAX_EXPORT_JOB_CALLS = 128
_NATIVE_CLAIM_ISSUER = object()


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def document_scope(observation):
    return {
        "instance": observation["instance"],
        "document_id": observation["document_id"],
        "document_epoch": observation["document_epoch"],
        "runtime_key": runtime_key(observation),
    }


def _legacy_verified(value, secret):
    if type(value) is not dict:
        return False
    raw = json.dumps(
        {k: v for k, v in value.items() if k != "signature"},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    signature = hmac.new(secret, raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(str(value.get("signature", "")), signature)


def _secret(root):
    secret = (Path(root) / "secret.bin").read_bytes()
    _require(len(secret) >= 32, "CALIBRATION_RUNTIME_SECRET_INVALID")
    return secret


def has_installed_calibration_operation(plan):
    """Recognize reserved cases even if a caller omitted their lease metadata."""
    from .calibration_cases import PATTERN_CASES

    return "calibration" in plan or any(
        op.get("workflow") in {row[0] for row in PATTERN_CASES.values()}
        for op in plan.get("operations", ())
    )


def _lease(connection, lease_id):
    _require(type(lease_id) is str and lease_id, "CALIBRATION_LEASE_ID_REQUIRED")
    row = connection.execute(
        "SELECT * FROM calibration_leases WHERE lease_id=?", (lease_id,)
    ).fetchone()
    _require(row is not None, "CALIBRATION_TRUSTED_LEASE_REQUIRED")
    value = loads(row["payload_json"])
    _require(value.get("lease_id") == lease_id, "CALIBRATION_LEASE_RECORD_CHANGED")
    return row, value


def require_live_calibration_binding(lease, *, instance, observation, runtime_root):
    """Re-observe the launch and kernel identity; policy is separately signed."""
    from .calibration_cases import require_paired_source

    require_paired_source(lease["source_case_sha256"])
    root = Path(runtime_root).resolve()
    policy = lease["host_policy"]
    secret = _secret(root)
    _require(verify(policy, secret), "CALIBRATION_HOST_POLICY_SIGNATURE_INVALID")
    # The install receipt authorizes the exact observed host, not a reusable
    # ownership flag. Reconstruct the approved installation bytes at every bind.
    approval = policy.get("approval_receipt", {})
    plan = {
        key: value
        for key, value in policy.items()
        if key not in {"signature", "approval_receipt", "expires_at"}
    }
    plan["contract"] = "disposable_calibration_host_install_v1"
    scope = {
        key: policy["document_scope"][key] for key in ("instance", "document_id", "document_epoch")
    }
    scope["output_roots"] = [policy["output_root"]]
    confirmation_scope = {key: scope[key] for key in ("instance", "document_id", "document_epoch")}
    _require(
        _legacy_verified(approval, secret)
        and approval.get("receipt_version") == 1
        and approval.get("policy_id") == "local_authoring_v1"
        and approval.get("approval_basis") == "consumed_exact_confirmation"
        and approval.get("capability_id") == "internal.calibration.install_disposable_host"
        and approval.get("risk") == "external"
        and approval.get("scope") == scope
        and approval.get("confirmation_scope") == confirmation_scope
        and approval.get("plan_sha256") == digest(plan)
        and approval.get("expires_at") == policy.get("expires_at")
        and approval.get("approval_identity")
        == digest(
            {
                "intent_id": approval.get("intent_id"),
                "plan": plan,
                "scope": scope,
                "risk": "external",
            }
        ),
        "CALIBRATION_HOST_EXACT_APPROVAL_REQUIRED",
    )
    _require(
        policy.get("contract") == "disposable_calibration_host_v1"
        and policy.get("runtime_root") == str(root)
        and policy.get("source_case_sha256") == lease["source_case_sha256"]
        and policy.get("output_root") == lease["output_root"]
        and policy.get("launch_attempt_id") == lease["launch_attempt_id"]
        and policy.get("expires_at", 0) > time.time()
        and lease.get("expires_at", 0) > time.time(),
        "CALIBRATION_HOST_POLICY_CHANGED_OR_EXPIRED",
    )
    _require(
        document_scope(observation)
        == {key: lease[key] for key in ("instance", "document_id", "document_epoch", "runtime_key")}
        == policy["document_scope"]
        and instance == lease["instance"],
        "CALIBRATION_PROCESS_DOCUMENT_CHANGED",
    )
    process = observe_process_identity(instance["pid"])
    _require(process == policy["process_identity"], "CALIBRATION_PROCESS_IDENTITY_CHANGED")
    from .pump_protocol import process_start_time

    _require(
        instance.get("pid") == process["pid"]
        and instance.get("process_start_time") == process_start_time(process["pid"])
        and type(instance.get("plugin_session_nonce")) is str
        and instance["plugin_session_nonce"],
        "CALIBRATION_DISPATCHER_PROCESS_MISMATCH",
    )
    # This path was fixed by the installed Windows observer, never by tool JSON.
    expected_marker = (
        Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        / "MarvD"
        / "MCP"
        / "application-launch"
        / "md-wmi-launch.json"
    ).resolve()
    marker_path = Path(policy["launch_marker"]).resolve()
    _require(marker_path == expected_marker, "CALIBRATION_INSTALLED_LAUNCH_RECORD_REQUIRED")
    _require(marker_path.is_file(), "CALIBRATION_LAUNCH_RECORD_MISSING")
    marker = loads(marker_path.read_bytes())
    _require(
        marker.get("state") == "created"
        and marker.get("attempt_id") == lease["launch_attempt_id"]
        and marker.get("record", {}).get("process_identity") == process
        and digest(marker) == policy["launch_record_sha256"],
        "CALIBRATION_LAUNCH_RECORD_CHANGED",
    )
    _require(
        observation.get("scene", {}).get("project_path") == policy["project_path"],
        "CALIBRATION_PROJECT_PATH_CHANGED",
    )
    descriptor = observation.get("calibration_case_contract", {})
    _require(
        descriptor.get("available") is True
        and descriptor.get("source_case_sha256") == lease["source_case_sha256"],
        "CALIBRATION_INSTALLED_CASE_UNAVAILABLE",
    )


def _operation_shape(plan, lease):
    from .calibration_cases import (
        MAX_JOB_CALLS,
        PATTERN_CASES,
        RAW_EXPORT_PROBES,
        ROLE_EXPORT_PROBES,
        pattern_case,
    )

    budget.require_admission_plan(plan)
    operations = plan.get("operations")
    _require(
        type(operations) is list and len(operations) == 2, "CALIBRATION_EXACT_FIXED_PLAN_REQUIRED"
    )
    op = operations[1]
    metadata = plan.get("calibration")
    base = {
        "contract": CONTRACT,
        "lease_id": lease["lease_id"],
        "probe_id": lease["probe_id"],
        "source_case_sha256": lease["source_case_sha256"],
    }
    limit = lease["native_call_limit"]
    maximum = MAX_EXPORT_JOB_CALLS if lease["probe_id"] in RAW_EXPORT_PROBES else MAX_JOB_CALLS
    _require(
        type(limit) is int and 1 <= limit <= maximum and plan[budget.RESULT]["limit"] == limit,
        "CALIBRATION_JOB_BUDGET_CHANGED",
    )
    _require(
        plan.get("expected_document_scope")
        == {key: lease[key] for key in ("instance", "document_id", "document_epoch", "runtime_key")}
        and plan.get("capability_key") == lease["runtime_key"],
        "CALIBRATION_EXPECTED_SCOPE_CHANGED",
    )
    _require(
        op.get("kwargs", {}).get(budget.ARGUMENT) == budget.remaining_ref(plan["stage_ids"][0]),
        "CALIBRATION_BUDGET_CHAIN_CHANGED",
    )
    if lease["probe_id"] in PATTERN_CASES:
        WORKFLOW = pattern_case(lease["probe_id"])["workflow"]
        expected = {
            "kind": "workflow",
            "capability_id": "workflow." + WORKFLOW,
            "workflow": WORKFLOW,
            "module": None,
            "function": None,
            "args": [],
            "kwargs": {
                "lease_id": lease["lease_id"],
                "source_case_sha256": lease["source_case_sha256"],
                "output_root": lease["output_root"],
                budget.ARGUMENT: op["kwargs"][budget.ARGUMENT],
            },
        }
    elif lease["probe_id"] in RAW_EXPORT_PROBES:
        require_export_option_source(lease, runtime_root=lease["host_policy"]["runtime_root"])
        if lease["probe_id"] in ROLE_EXPORT_PROBES:
            require_reference_target_source(
                lease, runtime_root=lease["host_policy"]["runtime_root"]
            )
        base.update(
            {
                key: lease[key]
                for key in (
                    "predecessor_request_id",
                    "predecessor_intent_id",
                    "predecessor_plan_sha256",
                )
            }
        )
        expected = {
            "kind": "api",
            "capability_id": "api.export_api.ExportOBJW",
            "module": "export_api",
            "function": "ExportOBJW",
            "workflow": None,
            "args": [
                lease["raw_obj_path"],
                {
                    "$codec": "native",
                    "type": "ImportExportOption",
                    "fields": lease["raw_obj_options"],
                },
            ],
            "kwargs": {budget.ARGUMENT: op["kwargs"][budget.ARGUMENT]},
        }
    else:
        raise ValueError("CALIBRATION_CASE_UNSUPPORTED")
    _require(metadata == base and op == expected, "CALIBRATION_FIXED_OPERATION_CHANGED")
    return op


def require_export_option_source(lease, *, runtime_root):
    """Reauthenticate the original fixed read when claiming an export lease.

    Kept in shared code because the in-MD entry guard cannot import the server
    issuer. The receipt, concrete descriptor inventory and intended option types
    must remain the same observations used at issuance.
    """
    from .calibration_options import CALL_LIMIT, WORKFLOW

    sources = lease.get("option_source_receipts")
    _require(type(sources) is list and len(sources) == 1, "CALIBRATION_OPTION_SOURCE_REQUIRED")
    source = sources[0]
    from .protocol import strict_uuid

    request_id = strict_uuid(source["request_id"])
    root, secret = Path(runtime_root), _secret(runtime_root)
    request = loads((root / "transport_requests" / (request_id + ".json")).read_bytes())
    receipt = loads((root / "responses" / (request_id + ".json")).read_bytes())
    from .authoring_scope import validate_legacy_request

    validate_legacy_request(request)
    operation = {
        "kind": "workflow",
        "capability_id": "workflow." + WORKFLOW,
        "workflow": WORKFLOW,
        "module": None,
        "function": None,
        "args": [],
        "kwargs": {budget.ARGUMENT: CALL_LIMIT},
    }
    _require(
        all(_legacy_verified(item, secret) for item in (request, receipt))
        and digest(request) == source["request_sha256"]
        and digest(receipt) == source["receipt_sha256"]
        and request.get("protocol_version") == 2
        and request.get("risk") == "read_only"
        and "authoring_context" not in request
        and request["operation"] == operation
        and all(
            receipt.get(key) == request.get(key)
            for key in (
                "request_id",
                "session_id",
                "protocol_version",
                "target_instance",
                "target_pid",
            )
        )
        and receipt.get("capability_id") == operation["capability_id"]
        and receipt.get("evidence_origin") == "md_native"
        and receipt.get("status") == "ok"
        and receipt.get("changed") is False
        and receipt.get("effect_state") == "none"
        and receipt.get("postcondition_state") == "passed"
        and receipt.get("native_started") is True
        and receipt.get("native_execution")
        == {
            "contract": "ordinary_fixed_option_observation_v1",
            "operation_sha256": digest(operation),
            "source_case_sha256": None,
            "lease_id": None,
        },
        "CALIBRATION_OPTION_SOURCE_CHANGED",
    )
    budget.validate_report(receipt.get(budget.RESULT), limit=CALL_LIMIT)
    value = receipt.get("result", {})
    scope = {
        key: lease[key] for key in ("instance", "document_id", "document_epoch", "runtime_key")
    }
    _require(
        value.get("contract") == "raw_export_option_observation_v1"
        and value.get("document_scope") == scope
        and request.get("target_instance") == scope["instance"]
        and value.get("observed_option_types") == lease["observed_option_types"]
        and not value.get("field_errors")
        and value.get("physical_calibration_verified") is False
        and value.get("descriptor_sha256") == digest(value.get("descriptor_fields")),
        "CALIBRATION_OPTION_OBSERVATION_CHANGED",
    )
    observed = {
        **value,
        "runtime_key": scope["runtime_key"],
        "unavailable_field_evidence": lease["unavailable_field_evidence"],
        "source_receipts": sources,
    }
    _require(
        digest(observed) == lease["option_observation_sha256"],
        "CALIBRATION_OPTION_OBSERVATION_CHANGED",
    )


def require_reference_target_source(lease, *, runtime_root):
    """Authenticate fixed native catalogue originals without issuing another read."""
    from .calibration_targets import CALL_LIMIT, WORKFLOW
    from .protocol import strict_uuid

    source = lease.get("reference_target_source", {})
    request_id = strict_uuid(source.get("request_id"))
    root = Path(runtime_root)
    request = loads((root / "transport_requests" / (request_id + ".json")).read_bytes())
    receipt = loads((root / "responses" / (request_id + ".json")).read_bytes())
    operation = {
        "kind": "workflow",
        "capability_id": "workflow." + WORKFLOW,
        "workflow": WORKFLOW,
        "module": None,
        "function": None,
        "args": [],
        "kwargs": {budget.ARGUMENT: CALL_LIMIT},
    }
    _require(
        all(_legacy_verified(value, _secret(root)) for value in (request, receipt))
        and digest(request) == source.get("request_sha256")
        and digest(receipt) == source.get("receipt_sha256")
        and request.get("protocol_version") == 2
        and request.get("risk") == "read_only"
        and request.get("operation") == operation
        and "authoring_context" not in request
        and all(
            receipt.get(key) == request.get(key)
            for key in (
                "request_id",
                "protocol_version",
                "session_id",
                "target_pid",
                "target_instance",
            )
        )
        and receipt.get("capability_id") == operation["capability_id"]
        and receipt.get("status") == "ok"
        and receipt.get("changed") is False
        and receipt.get("effect_state") == "none"
        and receipt.get("postcondition_state") == "passed"
        and receipt.get("evidence_origin") == "md_native"
        and receipt.get("native_started") is True
        and receipt.get("native_execution")
        == {
            "contract": "ordinary_fixed_reference_targets_v1",
            "operation_sha256": digest(operation),
            "source_case_sha256": None,
            "lease_id": None,
        },
        "CALIBRATION_REFERENCE_TARGET_ORIGINAL_INVALID",
    )
    budget.validate_report(receipt.get(budget.RESULT), limit=CALL_LIMIT)
    scope = {
        key: lease[key] for key in ("instance", "document_id", "document_epoch", "runtime_key")
    }
    value = receipt.get("result", {})
    targets = value.get("targets")
    _require(
        value.get("contract") == "raw_calibration_reference_targets_v1"
        and value.get("document_scope") == scope
        and request.get("target_instance") == scope["instance"]
        and targets == lease.get("reference_targets")
        and type(targets) is dict
        and set(targets) == {"garment", "avatar"}
        and all(
            type(rows) is list
            and len(rows) == 1
            and type(rows[0]) is dict
            and rows[0].get("native_index") == 0
            and type(rows[0].get("native_name")) is str
            and bool(rows[0]["native_name"])
            for rows in targets.values()
        )
        and value.get("targets_sha256") == digest(targets)
        and value.get("physical_calibration_verified") is False,
        "CALIBRATION_REFERENCE_TARGET_BINDING_CHANGED",
    )
    return targets


def bind_calibration_intent(connection, *, intent, approval_receipt, observed, grant_id):
    metadata = intent["plan"].get("calibration")
    _require(
        type(metadata) is dict and metadata.get("contract") == CONTRACT,
        "CALIBRATION_METADATA_REQUIRED",
    )
    row, lease = _lease(connection, metadata.get("lease_id"))
    _require(row["state"] == "acquired", "CALIBRATION_LEASE_NOT_AVAILABLE")
    _operation_shape(intent["plan"], lease)
    require_live_calibration_binding(
        lease,
        instance=observed["instance"],
        observation=observed,
        runtime_root=intent["runtime_root"],
    )
    _require(row["intent_id"] == intent["intent_id"], "CALIBRATION_STABLE_INTENT_CHANGED")
    from .calibration_cases import RAW_EXPORT_PROBES

    expected_risk = "external" if lease["probe_id"] in RAW_EXPORT_PROBES else "mutating"
    _require(approval_receipt["risk"] == expected_risk, "CALIBRATION_APPROVAL_RISK_CHANGED")
    roots = [Path(root).resolve() for root in approval_receipt["scope"]["output_roots"]]
    output = Path(lease["output_root"]).resolve()
    _require(
        any(root == output or root in output.parents for root in roots),
        "CALIBRATION_OUTPUT_NOT_APPROVED",
    )
    if lease["probe_id"] in RAW_EXPORT_PROBES:
        require_settled_calibration_predecessor(
            connection, lease, observed, runtime_root=intent["runtime_root"]
        )
    changed = connection.execute(
        "UPDATE calibration_leases SET state='bound',plan_sha256=?,grant_id=? "
        "WHERE lease_id=? AND state='acquired' AND intent_id=?",
        (digest(intent["plan"]), grant_id, lease["lease_id"], intent["intent_id"]),
    )
    _require(changed.rowcount == 1, "CALIBRATION_LEASE_BIND_CONFLICT")


@dataclass(frozen=True)
class NativeCalibrationClaim:
    lease_id: str
    request_id: str
    plan_sha256: str
    probe_id: str
    source_case_sha256: str
    output_root: str
    document_scope_sha256: str
    native_call_limit: int
    predecessor_sha256: str | None
    _issuer: object = field(repr=False, compare=False)


def _claim(connection, *, request, plan, grant, instance, observation, runtime_root, probe_id):
    metadata = plan.get("calibration", {})
    row, lease = _lease(connection, metadata.get("lease_id"))
    _require(
        row["state"] == "bound" and lease["probe_id"] == probe_id, "CALIBRATION_LEASE_NOT_AVAILABLE"
    )
    _operation_shape(plan, lease)
    require_live_calibration_binding(
        lease, instance=instance, observation=observation, runtime_root=runtime_root
    )
    _require(
        row["intent_id"] == grant["intent_id"]
        and row["plan_sha256"] == digest(plan)
        and row["grant_id"] == grant["grant_id"],
        "CALIBRATION_APPROVAL_CHANGED",
    )
    operation = request["operation"]
    allowance = operation.get("kwargs", {}).get(budget.ARGUMENT)
    from .calibration_cases import PATTERN_CASES, RAW_EXPORT_PROBES, pattern_case

    minimum = pattern_case(probe_id)["minimum_raw_calls"] if probe_id in PATTERN_CASES else 1
    _require(
        type(allowance) is int and minimum <= allowance <= lease["native_call_limit"],
        "CALIBRATION_REMAINING_BUDGET_INSUFFICIENT",
    )
    # admit_native already compared the resolved operation with the signed plan.
    if probe_id in RAW_EXPORT_PROBES:
        path = Path(lease["raw_obj_path"])
        _require(
            path.parent == Path(lease["output_root"]) and not path.exists(),
            "CALIBRATION_FRESH_OBJ_PATH_REQUIRED",
        )
        require_settled_calibration_predecessor(
            connection, lease, observation, runtime_root=runtime_root
        )
    changed = connection.execute(
        "UPDATE calibration_leases SET state='claimed',request_id=? "
        "WHERE lease_id=? AND state='bound'",
        (request["request_id"], lease["lease_id"]),
    )
    _require(changed.rowcount == 1, "CALIBRATION_LEASE_ALREADY_CLAIMED")
    return NativeCalibrationClaim(
        lease_id=lease["lease_id"],
        request_id=request["request_id"],
        plan_sha256=row["plan_sha256"],
        probe_id=probe_id,
        source_case_sha256=lease["source_case_sha256"],
        output_root=lease["output_root"],
        document_scope_sha256=digest(document_scope(observation)),
        native_call_limit=lease["native_call_limit"],
        predecessor_sha256=lease.get("predecessor_result_sha256"),
        _issuer=_NATIVE_CLAIM_ISSUER,
    )


def claim_native_calibration_scope(connection, **kwargs):
    return _claim(connection, probe_id=kwargs["plan"]["calibration"]["probe_id"], **kwargs)


def claim_native_export_scope(connection, **kwargs):
    return _claim(connection, probe_id=kwargs["plan"]["calibration"]["probe_id"], **kwargs)


def require_native_calibration_claim(claim, checked_args, *, probe_id="rectangle_2d_v1"):
    _require(
        type(claim) is NativeCalibrationClaim
        and claim._issuer is _NATIVE_CLAIM_ISSUER
        and claim.probe_id == probe_id,
        "CALIBRATION_NATIVE_CLAIM_REQUIRED",
    )
    _require(
        all(
            getattr(claim, key) == checked_args.get(key)
            for key in ("lease_id", "source_case_sha256", "output_root")
        ),
        "CALIBRATION_NATIVE_CLAIM_SCOPE_CHANGED",
    )
    allowance = checked_args.get(budget.ARGUMENT)
    _require(
        type(allowance) is int and 0 <= allowance <= claim.native_call_limit,
        "CALIBRATION_NATIVE_CLAIM_BUDGET_CHANGED",
    )
    return claim


def require_settled_calibration_predecessor(
    connection, lease, observation, *, runtime_root, historical=False
):
    """Recheck immutable authenticated journal bytes, not a caller's success JSON."""
    row = connection.execute(
        "SELECT l.*,d.state AS dispatch_state,d.envelope_json,d.receipt_json,d.settlement_json,"
        "d.entered_at,a.context_json,j.request_json,s.grant_json,s.approval_json,s.revoked "
        "FROM calibration_leases l JOIN authoring_dispatches d ON d.request_id=l.request_id "
        "JOIN authoring_attempts a ON a.id=d.attempt_id JOIN jobs j ON j.id=a.parent_job_id "
        "JOIN authoring_sessions s ON s.intent_id=l.intent_id WHERE l.request_id=?",
        (lease["predecessor_request_id"],),
    ).fetchone()
    _require(
        row is not None
        and row["state"] == "settled"
        and row["dispatch_state"] == "settled"
        and row["entered_at"] is not None
        and (historical is True or not row["revoked"]),
        "CALIBRATION_PREDECESSOR_UNCONFIRMED",
    )
    previous = loads(row["payload_json"])
    request, receipt, projection, parent = [
        loads(row[key])
        for key in ("envelope_json", "receipt_json", "settlement_json", "request_json")
    ]
    grant, approval = loads(row["grant_json"]), loads(row["approval_json"])
    secret = _secret(runtime_root)
    _require(
        all(_legacy_verified(value, secret) for value in (request, receipt, approval)),
        "CALIBRATION_PREDECESSOR_SIGNATURE_INVALID",
    )
    root = Path(runtime_root)
    _require(
        loads((root / "transport_requests" / (request["request_id"] + ".json")).read_bytes())
        == request
        and loads((root / "responses" / (request["request_id"] + ".json")).read_bytes()) == receipt,
        "CALIBRATION_PREDECESSOR_ORIGINAL_CHANGED",
    )
    scope = document_scope(observation)
    from .calibration_cases import PATTERN_CASES, pattern_case

    _require(
        previous["probe_id"] in PATTERN_CASES
        and all(previous[key] == lease[key] == scope[key] for key in scope)
        and row["intent_id"] == lease["predecessor_intent_id"]
        and row["plan_sha256"] == lease["predecessor_plan_sha256"] == digest(parent["plan"])
        and digest(projection) == lease["predecessor_result_sha256"]
        and loads(row["result_json"]) == projection
        and grant["plan_sha256"] == approval["plan_sha256"] == row["plan_sha256"]
        and receipt.get("authoring_context") == request["authoring_context"]
        and receipt.get("request_id") == request["request_id"] == lease["predecessor_request_id"]
        and receipt.get("target_instance") == request.get("target_instance") == lease["instance"]
        and receipt.get("evidence_origin") == "md_native"
        and projection.get("authenticated") is True
        and projection.get("status") == "ok"
        and projection.get("effect_state") == "applied"
        and projection.get("postcondition_state") == "passed"
        and projection.get("next_index") == len(parent["plan"]["operations"])
        and len(projection.get("confirmed_prefix", [])) == len(parent["plan"]["operations"]),
        "CALIBRATION_PREDECESSOR_BINDING_CHANGED",
    )
    execution = receipt.get("native_execution", {})
    _require(
        execution
        == {
            "contract": "ordinary_fixed_calibration_v1",
            "operation_sha256": digest(request["operation"]),
            "source_case_sha256": previous["source_case_sha256"],
            "lease_id": previous["lease_id"],
        }
        and request["operation"].get("workflow") == pattern_case(previous["probe_id"])["workflow"]
        and receipt.get("native_started") is True
        and all(
            receipt.get(key) == request.get(key)
            for key in ("session_id", "protocol_version", "target_pid")
        )
        and receipt.get("capability_id") == request["operation"]["capability_id"],
        "CALIBRATION_PREDECESSOR_FIXED_NATIVE_CASE_REQUIRED",
    )
    return projection


def settle_calibration_lease(connection, *, request_id, projection):
    """Called only after the existing receipt validator, in its settlement commit."""
    row = connection.execute(
        "SELECT state FROM calibration_leases WHERE request_id=?", (request_id,)
    ).fetchone()
    if row is None:
        return
    _require(row["state"] == "claimed", "CALIBRATION_LEASE_SETTLEMENT_CONFLICT")
    unknown = (
        projection["effect_state"] == "unknown"
        or projection["status"] == "unknown_outcome"
        or (
            projection["status"] == "ok"
            and projection["postcondition_state"] not in {"passed", "not_applicable"}
        )
    )
    connection.execute(
        "UPDATE calibration_leases SET state=?,result_json=? WHERE request_id=?",
        ("claimed" if unknown else "settled", canonical_bytes(projection).decode(), request_id),
    )
