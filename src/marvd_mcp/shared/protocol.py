"""Pure v3 wire contract. No v2 fallback, process discovery, or secret creation.

The package's OperationResult is the *body* of a signed correlated receipt;
it is not by itself an authenticated transport response.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from .codec import canonical_bytes, digest, sign, verify


class ProtocolError(ValueError):
    pass


def strict_uuid(value: Any) -> str:
    if not isinstance(value, str):
        raise ProtocolError("Expected a canonical UUID")
    try:
        parsed = UUID(value)
    except ValueError as exc:
        raise ProtocolError("Expected a canonical UUID") from exc
    if str(parsed) != value or parsed.int == 0:
        raise ProtocolError("Expected a nonzero, lowercase hyphenated UUID")
    return value


def sha256(value: Any) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ProtocolError("Expected a SHA-256 digest")
    return value


def timestamp(value: Any) -> float:
    if (
        not isinstance(value, str)
        or re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})", value
        )
        is None
    ):
        raise ProtocolError("Expected an explicit timezone date-time")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError) as exc:
        raise ProtocolError("Invalid date-time") from exc


def iso_time(value: float) -> str:
    return datetime.fromtimestamp(value, UTC).isoformat()


def positive_seconds(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise ProtocolError("Expected positive finite seconds")
    if not math.isfinite(value) or value <= 0:
        raise ProtocolError("Expected positive finite seconds")
    return float(value)


def _text(value: Any) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ProtocolError("Expected nonempty text")


def _fields(value: Any, fields: set[str]) -> None:
    if not isinstance(value, dict) or set(value) != fields:
        raise ProtocolError("Unexpected or missing envelope fields")


@dataclass(frozen=True)
class InstanceIdentity:
    pid: int
    process_created_at: str
    executable_identity: str
    plugin_session_nonce: str

    def __post_init__(self) -> None:
        if type(self.pid) is not int or self.pid < 1:
            raise ProtocolError("A resolved positive PID is required")
        timestamp(self.process_created_at)
        sha256(self.executable_identity)
        strict_uuid(self.plugin_session_nonce)

    @classmethod
    def from_mapping(cls, value: Any) -> InstanceIdentity:
        _fields(value, {"pid", "process_created_at", "executable_identity", "plugin_session_nonce"})
        return cls(**value)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def key(self) -> str:
        return digest(self.to_dict())


def signed(value: Mapping[str, Any], secret: bytes) -> dict[str, Any]:
    if not isinstance(secret, bytes) or not secret:
        raise ProtocolError("An existing v3 secret is required")
    body = {key: item for key, item in value.items() if key != "signature"}
    return {**body, "signature": sign(body, secret)}


def _authenticated(value: dict[str, Any], secret: bytes) -> None:
    sha256(value.get("signature"))
    if not secret or not verify(value, secret):
        raise ProtocolError("Signature rejected")


def validate_operation(operation: Any) -> None:
    _fields(
        operation, {"kind", "capability_id", "module", "function", "workflow", "args", "kwargs"}
    )
    _text(operation["capability_id"])
    if not isinstance(operation["args"], list) or not isinstance(operation["kwargs"], dict):
        raise ProtocolError("Invalid operation arguments")
    if operation["kind"] == "api":
        for key in ("module", "function"):
            _text(operation[key])
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", operation[key]) is None:
                raise ProtocolError("API names are identifiers, not import paths")
        if operation["workflow"] is not None:
            raise ProtocolError("API operation cannot also select a workflow")
    elif operation["kind"] == "workflow":
        _text(operation["workflow"])
        if operation["module"] is not None or operation["function"] is not None:
            raise ProtocolError("Workflow operation cannot also select an API")
    else:
        raise ProtocolError("Unsupported operation kind")
    # Dispatch still requires a reviewed binding/policy, not arbitrary callable lookup.
    canonical_bytes(operation)


def validate_request(
    value: Any,
    secret: bytes | None = None,
    *,
    instance: InstanceIdentity | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    fields = {
        "protocol_version",
        "request_id",
        "session_id",
        "instance",
        "document_id",
        "transaction_id",
        "prepared_action_id",
        "plan_sha256",
        "config_sha256",
        "contract_sha256",
        "deadline_at",
        "operation",
        "signature",
    }
    if isinstance(value, dict) and "native_call_budget" in value:
        fields.add("native_call_budget")
    _fields(value, fields)
    if type(value["protocol_version"]) is not int or value["protocol_version"] != 3:
        raise ProtocolError("Only protocol v3 is accepted")
    for key in ("request_id", "session_id", "transaction_id", "prepared_action_id"):
        strict_uuid(value[key])
    actual = InstanceIdentity.from_mapping(value["instance"])
    if instance is not None and actual != instance:
        raise ProtocolError("Instance identity mismatch")
    _text(value["document_id"])
    for key in ("plan_sha256", "config_sha256", "contract_sha256"):
        sha256(value[key])
    deadline = timestamp(value["deadline_at"])
    if now is not None and deadline <= now:
        raise ProtocolError("Request deadline expired")
    validate_operation(value["operation"])
    if "native_call_budget" in value:
        validate_native_budget_request(value["native_call_budget"])
    sha256(value["signature"])
    canonical_bytes(value)
    if secret is not None:
        _authenticated(value, secret)
    return value


def correlation(request: Mapping[str, Any]) -> dict[str, Any]:
    return {
        **(
            {"native_call_budget": request["native_call_budget"]}
            if "native_call_budget" in request
            else {}
        ),
        **{
            key: request[key]
            for key in (
                "protocol_version",
                "request_id",
                "session_id",
                "instance",
                "document_id",
                "transaction_id",
                "prepared_action_id",
                "plan_sha256",
                "config_sha256",
                "contract_sha256",
            )
        },
        "capability_id": request["operation"]["capability_id"],
        "request_sha256": digest(request),
    }


def validate_result(result: Any, request_id: str) -> None:
    fields = {
        "protocol_version",
        "request_id",
        "transport_state",
        "api_outcome",
        "postcondition_state",
        "effect_state",
        "native_started",
        "reason_code",
        "result",
        "evidence_origin",
        "artifacts",
    }
    if isinstance(result, dict) and "native_call_budget" in result:
        fields.add("native_call_budget")
    _fields(result, fields)
    if "native_call_budget" in result:
        from .native_call_budget import validate_report

        try:
            validate_report(
                result["native_call_budget"], limit=result["native_call_budget"].get("limit")
            )
        except (ValueError, AttributeError) as error:
            raise ProtocolError("NATIVE_JOB_BUDGET_REPORT_INVALID") from error
    if type(result["protocol_version"]) is not int or result["protocol_version"] != 3:
        raise ProtocolError("Invalid result version")
    if result["request_id"] != request_id:
        raise ProtocolError("Result request mismatch")
    axes = {
        "transport_state": {"not_submitted", "uncertain", "responded"},
        "api_outcome": {"not_called", "success", "failed", "unknown"},
        "postcondition_state": {"passed", "failed", "not_checked", "not_applicable", "unavailable"},
        "effect_state": {"none", "partial", "applied", "unknown"},
        "evidence_origin": {"synthetic", "scripted", "md_native", "host_observation"},
    }
    for key, options in axes.items():
        if not isinstance(result[key], str) or result[key] not in options:
            raise ProtocolError("Invalid result axis")
    if type(result["native_started"]) is not bool:
        raise ProtocolError("Invalid native_started")
    if result["reason_code"] is not None:
        _text(result["reason_code"])
    if not result["native_started"] and result["api_outcome"] in {"success", "failed"}:
        raise ProtocolError("An unstarted call cannot have a native result")
    if result["native_started"] and result["api_outcome"] == "not_called":
        raise ProtocolError("Started call cannot be not_called")
    if not isinstance(result["artifacts"], list):
        raise ProtocolError("Invalid artifacts")
    for artifact in result["artifacts"]:
        _fields(artifact, {"path", "verification_level", "sha256"})
        _text(artifact["path"])
        if artifact["verification_level"] not in {
            "presence",
            "structure",
            "dependency_closure",
            "consumer",
        }:
            raise ProtocolError("Invalid artifact verification level")
        if artifact["sha256"] is not None:
            sha256(artifact["sha256"])
    canonical_bytes(result)


def make_receipt(request: dict[str, Any], result: dict[str, Any], secret: bytes) -> dict[str, Any]:
    validate_result(result, request["request_id"])
    validate_native_budget_result(result, request)
    if result["transport_state"] != "responded":
        raise ProtocolError("A final receipt must be responded")
    return signed({**correlation(request), "operation_result": result}, secret)


def validate_receipt(value: Any, request: dict[str, Any], secret: bytes) -> dict[str, Any]:
    expected = correlation(request)
    _fields(value, set(expected) | {"operation_result", "signature"})
    _authenticated(value, secret)
    if any(canonical_bytes(value[key]) != canonical_bytes(item) for key, item in expected.items()):
        raise ProtocolError("Receipt correlation mismatch")
    validate_result(value["operation_result"], request["request_id"])
    validate_native_budget_result(value["operation_result"], request)
    if value["operation_result"]["transport_state"] != "responded":
        raise ProtocolError("Not a final receipt")
    return value


def validate_native_budget_request(value):
    """Opt-in exact parent scope; no budget fields enter SDK kwargs."""
    from .native_call_budget import CONTRACT

    _fields(
        value,
        {
            "contract",
            "parent_job_id",
            "parent_limit",
            "sequence",
            "limit",
            "previous_receipt_sha256",
        },
    )
    if (
        value["contract"] != CONTRACT
        or any(
            type(value[key]) is not int or value[key] < 0
            for key in ("parent_limit", "sequence", "limit")
        )
        or value["limit"] > value["parent_limit"]
    ):
        raise ProtocolError("NATIVE_JOB_BUDGET_SCOPE_INVALID")
    strict_uuid(value["parent_job_id"])
    if value["sequence"] == 0:
        if value["previous_receipt_sha256"] is not None or value["limit"] != value["parent_limit"]:
            raise ProtocolError("NATIVE_JOB_BUDGET_INITIAL_SCOPE_INVALID")
    else:
        sha256(value["previous_receipt_sha256"])
    return value


def validate_native_budget_result(result, request):
    if "native_call_budget" not in request:
        if "native_call_budget" in result:
            raise ProtocolError("NATIVE_JOB_BUDGET_UNREQUESTED_REPORT")
        return
    from .native_call_budget import validate_report

    scope = validate_native_budget_request(request["native_call_budget"])
    try:
        validate_report(result.get("native_call_budget"), limit=scope["limit"])
    except ValueError as error:
        raise ProtocolError("NATIVE_JOB_BUDGET_REPORT_MISSING_OR_INVALID") from error


def make_marker(request: dict[str, Any], stage: str, at: float, secret: bytes) -> dict[str, Any]:
    if stage not in {"claimed", "native_started"}:
        raise ProtocolError("Invalid marker stage")
    return signed({**correlation(request), "stage": stage, "at": iso_time(at)}, secret)


def validate_marker(value: Any, request: dict[str, Any], secret: bytes) -> dict[str, Any]:
    expected = correlation(request)
    _fields(value, set(expected) | {"stage", "at", "signature"})
    _authenticated(value, secret)
    if any(canonical_bytes(value[key]) != canonical_bytes(item) for key, item in expected.items()):
        raise ProtocolError("Marker correlation mismatch")
    if value["stage"] not in {"claimed", "native_started"}:
        raise ProtocolError("Invalid marker stage")
    timestamp(value["at"])
    return value
