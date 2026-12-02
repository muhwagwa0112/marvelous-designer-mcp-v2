"""Reauthenticated ordinary native DTO observations for installed lease issuers."""

from dataclasses import dataclass, field
from pathlib import Path

from .models import Risk
from .shared import native_call_budget as budget
from .shared.authoring_scope import validate_legacy_request
from .shared.calibration_options import CALL_LIMIT, WORKFLOW
from .shared.codec import canonical_bytes, digest, loads

_ISSUER = object()


@dataclass(frozen=True)
class OrdinaryExportOptionObservation:
    request_id: str
    runtime_root: str
    payload_sha256: str
    _issuer: object = field(repr=False, compare=False)


def _authenticate(request_id, root, expected_scope):
    from .broker.authoring import _secret, _trusted_root
    from .security import verify_mapping
    from .shared.protocol import strict_uuid

    strict_uuid(request_id)
    root = _trusted_root(root)
    request = loads((root / "transport_requests" / (request_id + ".json")).read_bytes())
    receipt = loads((root / "responses" / (request_id + ".json")).read_bytes())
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
    if (
        not all(verify_mapping(value, _secret(root)) for value in (request, receipt))
        or request["request_id"] != request_id
        or request["protocol_version"] != 2
        or request["risk"] != "read_only"
        or request["operation"] != operation
        or "authoring_context" in request
        or any(
            receipt.get(key) != request.get(key)
            for key in (
                "request_id",
                "session_id",
                "protocol_version",
                "target_instance",
                "target_pid",
            )
        )
        or receipt.get("capability_id") != operation["capability_id"]
        or receipt.get("evidence_origin") != "md_native"
        or receipt.get("status") != "ok"
        or receipt.get("changed") is not False
        or receipt.get("effect_state") != "none"
        or receipt.get("postcondition_state") != "passed"
        or receipt.get("native_started") is not True
    ):
        raise ValueError("EXPORT_OPTION_SIGNED_NATIVE_OBSERVATION_REQUIRED")
    budget.validate_report(receipt.get(budget.RESULT), limit=CALL_LIMIT)
    value = receipt["result"]
    from .shared.calibration_options import AUTHENTICATION_FIELD

    if AUTHENTICATION_FIELD in value.get("defaults", {}):
        raise ValueError("EXPORT_OPTION_CAPTURE_CONTAINS_AUTHENTICATION_FIELD")
    if (
        value.get("contract") != "raw_export_option_observation_v1"
        or type(expected_scope) is not dict
        or value.get("document_scope") != expected_scope
        or request["target_instance"] != expected_scope["instance"]
        or value.get("field_errors")
        or value.get("physical_calibration_verified") is not False
        or value.get("descriptor_sha256") != digest(value.get("descriptor_fields"))
        or receipt.get("native_execution")
        != {
            "contract": "ordinary_fixed_option_observation_v1",
            "operation_sha256": digest(operation),
            "source_case_sha256": None,
            "lease_id": None,
        }
    ):
        raise ValueError("EXPORT_OPTION_OBSERVATION_SCOPE_OR_FIELDS_UNAVAILABLE")
    from .presets.export_profiles import EXPORT_FIELD_TYPES

    absent = set(EXPORT_FIELD_TYPES) - set(value["descriptor_fields"])
    observed = {
        **loads(canonical_bytes(value)),
        "runtime_key": expected_scope["runtime_key"],
        "unavailable_field_evidence": {
            name: {
                "kind": "observed_descriptor_absent",
                "request_id": request_id,
                "descriptor_sha256": value["descriptor_sha256"],
            }
            for name in absent
        },
        "source_receipts": [
            {
                "request_id": request_id,
                "request_sha256": digest(request),
                "receipt_sha256": digest(receipt),
            }
        ],
    }
    return observed


def observe_ordinary_export_options(engine, *, pid, timeout=30):
    if engine.context.mode != "windows_legacy" or engine.context.bridge is not None:
        raise ValueError("EXPORT_OPTION_ORDINARY_RUNTIME_REQUIRED")
    response = engine.workflow(
        WORKFLOW, {budget.ARGUMENT: CALL_LIMIT}, pid=pid, timeout=timeout, risk=Risk.READ_ONLY
    )
    if response.get("authenticated_response") is not True or response.get("status") != "ok":
        raise ValueError("EXPORT_OPTION_OBSERVATION_UNCONFIRMED_OBSERVE_ONLY")
    scope = response.get("result", {}).get("document_scope")
    value = _authenticate(response["request_id"], engine.context.state_root, scope)
    return OrdinaryExportOptionObservation(
        response["request_id"],
        str(Path(engine.context.state_root).resolve()),
        digest(value),
        _ISSUER,
    )


def authenticate_ordinary_export_options(observation, *, runtime_root, expected_scope):
    if (
        type(observation) is not OrdinaryExportOptionObservation
        or observation._issuer is not _ISSUER
        or observation.runtime_root != str(Path(runtime_root).resolve())
    ):
        raise ValueError("EXPORT_OPTION_INSTALLED_OBSERVER_REQUIRED")
    value = _authenticate(observation.request_id, runtime_root, expected_scope)
    if digest(value) != observation.payload_sha256:
        raise ValueError("EXPORT_OPTION_ORIGINAL_OBSERVATION_CHANGED")
    return value
