"""Protocol v4 command envelope: raw wire and unsigned execution view are separate (N02 / 04).

A v3 request validator accepts exactly its own field set, so a fence cannot ride inside it. The v4
envelope carries the unchanged v3 core plus the fence and the authority root under a single
signature. ``parse_command`` is the only parser: it returns a :class:`ParsedCommand` whose
``raw_envelope`` is the signed wire bytes and whose ``request_view`` never contains a signature, so
the view can never be re-submitted as a v3 signed request (CD-015). Accepted versions are an input:
the candidate profile accepts ``[4]`` and rejects v3 outright (CD-016), while a legacy reader may
still accept ``[3]`` for read/preserve-only handling.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .codec import canonical_bytes, verify
from .fence import FenceV4
from .protocol import (
    InstanceIdentity,
    ProtocolError,
    sha256,
    signed,
    timestamp,
    validate_native_budget_result,
    validate_request,
    validate_result,
)

COMMAND_VERSION = 4
LEGACY_COMMAND_VERSION = 3
CANDIDATE_ACCEPTED_VERSIONS = (COMMAND_VERSION,)
V3_FIELDS = (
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
)
V4_FIELDS = (*V3_FIELDS, "fence", "broker_root")
V4_ENVELOPE_FIELDS = frozenset((*V4_FIELDS, "protocol_version", "signature"))


def _core_fields(value):
    return (*V3_FIELDS, "native_call_budget") if "native_call_budget" in value else V3_FIELDS


NATIVE_ENTRY_STATES = ("not_entered", "entry_committed", "returned", "async_pending")
RETURN_KINDS = ("synchronous", "starts_async_job", "persistent_mode")
V4_RECEIPT_FIELDS = frozenset(
    {
        "protocol_version",
        "request_id",
        "command_sha256",
        "permit_id",
        "broker_id",
        "epoch",
        "job_id",
        "step_id",
        "physical_instance_key",
        "plugin_nonce",
        "document_id",
        "document_generation",
        "contract_sha256",
        "config_sha256",
        "native_entry_state",
        "transport_state",
        "api_outcome",
        "postcondition_state",
        "effect_state",
        "return_kind",
        "artifacts",
        "operation_result",
        "signature",
    }
)


@dataclass(frozen=True)
class ParsedCommand:
    wire_version: int
    raw_envelope: Mapping[str, Any]
    command_sha256: str
    verified_signature: str
    request_view: Mapping[str, Any]
    fence: FenceV4 | None
    authority_ref: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "wire_version": self.wire_version,
            "command_sha256": self.command_sha256,
            "verified_signature": self.verified_signature,
            "request_view": dict(self.request_view),
            "fence": self.fence.as_dict() if self.fence else None,
            "authority_ref": self.authority_ref,
        }

    @property
    def request_id(self) -> str:
        return str(self.request_view["request_id"])

    @property
    def deadline_at(self) -> float:
        return timestamp(str(self.request_view["deadline_at"]))

    def authorize_entry(self, now: float) -> None:
        """Entry-time freshness: the one place a deadline is judged against the clock."""
        if self.deadline_at <= float(now):
            raise ProtocolError("REQUEST_DEADLINE_EXPIRED")


def command_sha256(envelope: Mapping[str, Any]) -> str:
    """Hash of the canonical unsigned outer envelope (signature excluded)."""
    unsigned = {key: value for key, value in envelope.items() if key != "signature"}
    return hashlib.sha256(canonical_bytes(unsigned)).hexdigest()


def is_v4(value: Any) -> bool:
    return isinstance(value, Mapping) and value.get("protocol_version") == COMMAND_VERSION


def _authorize_deadline(envelope: Mapping[str, Any], now: float | None) -> None:
    """One reason code for a command that is authentic but no longer enterable at entry time."""
    if now is None:
        return
    if timestamp(str(envelope["deadline_at"])) <= float(now):
        raise ProtocolError("REQUEST_DEADLINE_EXPIRED")


def envelope_v4(
    request: Mapping[str, Any],
    *,
    fence: FenceV4 | Mapping[str, Any],
    broker_root: str,
    secret: bytes,
) -> dict[str, Any]:
    """Sign a v3 request as a v4 command carrying the fence and the authority root."""
    validate_request(dict(request))
    resolved = fence if isinstance(fence, FenceV4) else FenceV4.from_mapping(dict(fence))
    if not isinstance(broker_root, str) or not broker_root.strip():
        raise ValueError("FENCE_AUTHORITY_REQUIRED")
    payload = {key: request[key] for key in _core_fields(request)}
    payload.update(
        {
            "protocol_version": COMMAND_VERSION,
            "fence": resolved.as_dict(),
            "broker_root": broker_root,
        }
    )
    return signed(payload, secret)


def _frozen(value: Mapping[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(dict(value))


def parse_command(
    value: Any,
    secret: bytes,
    *,
    accepted_versions: tuple[int, ...] = CANDIDATE_ACCEPTED_VERSIONS,
    instance: InstanceIdentity | None = None,
    now: float | None = None,
    authority_root: str | None = None,
    authorize_entry: bool = True,
) -> ParsedCommand:
    # Two different questions live here (M02 D-M02.2). Authentication - structure, signature,
    # instance and authority scope - is what makes a stored command or receipt trustworthy at any
    # later time. Entry authorization - is this command still inside its deadline - belongs to the
    # kernel that is about to call native. authorize_entry=False therefore authenticates a
    # historic command without judging it against the current clock, which is what lets a late but
    # authentic receipt be settled instead of being re-read as an expired command (D08).
    """Validate one command and return ``(raw wire, unsigned view, fence)``."""
    if not isinstance(value, Mapping):
        raise ProtocolError("COMMAND_MUST_BE_AN_OBJECT")
    version = value.get("protocol_version")
    if version == LEGACY_COMMAND_VERSION:
        if LEGACY_COMMAND_VERSION not in accepted_versions:
            raise ProtocolError("LEGACY_COMMAND_VERSION_REJECTED")
        if authorize_entry:
            _authorize_deadline(value, now)
        request = validate_request(dict(value), secret, instance=instance, now=None)
        return ParsedCommand(
            wire_version=LEGACY_COMMAND_VERSION,
            raw_envelope=_frozen(value),
            command_sha256=command_sha256(value),
            verified_signature=str(value["signature"]),
            request_view=_frozen({key: request[key] for key in _core_fields(request)}),
            fence=None,
            authority_ref=None,
        )
    if version != COMMAND_VERSION:
        raise ProtocolError("UNSUPPORTED_PROTOCOL_VERSION")
    if COMMAND_VERSION not in accepted_versions:
        raise ProtocolError("COMMAND_VERSION_NOT_ACCEPTED")
    fields = V4_ENVELOPE_FIELDS | (
        {"native_call_budget"} if "native_call_budget" in value else set()
    )
    if set(value) != fields:
        raise ProtocolError("V4_COMMAND_FIELDS_INVALID")
    if not verify(dict(value), secret):
        raise ProtocolError("V4_COMMAND_SIGNATURE_INVALID")
    request_view = {key: value[key] for key in _core_fields(value)}
    if authorize_entry:
        _authorize_deadline(request_view, now)
    validate_request(
        {**request_view, "protocol_version": LEGACY_COMMAND_VERSION, "signature": "0" * 64},
        None,
        instance=instance,
        now=None,
    )
    try:
        fence = FenceV4.from_mapping(value["fence"])
    except ValueError as error:
        raise ProtocolError(str(error)) from None
    root = value["broker_root"]
    if not isinstance(root, str) or not root.strip():
        raise ProtocolError("FENCE_AUTHORITY_REQUIRED")
    if authority_root is None:
        raise ProtocolError("FENCE_AUTHORITY_REQUIRED")
    if str(authority_root) != root:
        raise ProtocolError("FENCE_AUTHORITY_MISMATCH")
    return ParsedCommand(
        wire_version=COMMAND_VERSION,
        raw_envelope=_frozen(value),
        command_sha256=command_sha256(value),
        verified_signature=str(value["signature"]),
        fence=fence,
        request_view=_frozen(request_view),
        authority_ref=root,
    )


def read_command(path: str | Any, *, max_bytes: int = 4 * 1024 * 1024) -> Mapping[str, Any]:
    """Strict envelope read: duplicate keys, NaN/Infinity and oversize are refused (CD-019)."""
    from pathlib import Path

    source = Path(path)
    if source.is_symlink():
        raise ProtocolError("SYMLINK_ENVELOPE_REJECTED")
    with source.open("rb") as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ProtocolError("ENVELOPE_TOO_LARGE")
    return parse_strict_json(data)


def parse_strict_json(data: bytes | str) -> Mapping[str, Any]:
    import json
    import math

    def no_duplicates(pairs):
        seen = {}
        for key, value in pairs:
            if key in seen:
                raise ProtocolError("DUPLICATE_JSON_KEY")
            seen[key] = value
        return seen

    def reject_constant(name: str):
        raise ProtocolError(f"NON_FINITE_JSON:{name}")

    try:
        value = json.loads(data, object_pairs_hook=no_duplicates, parse_constant=reject_constant)
    except ProtocolError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProtocolError("JSON_MALFORMED") from error
    if not isinstance(value, dict):
        raise ProtocolError("ENVELOPE_MUST_BE_AN_OBJECT")
    _reject_non_finite(value, math)
    return value


def make_receipt_v4(
    parsed: ParsedCommand,
    result: Mapping[str, Any],
    *,
    secret: bytes,
    native_entry_state: str,
    physical_instance_key: str,
    plugin_nonce: str,
    document_id: str,
    return_kind: str = "synchronous",
) -> dict[str, Any]:
    """Immutable signed v4 receipt; ``native_entry_state`` never claims completion (04.E)."""
    if parsed.fence is None or parsed.wire_version != COMMAND_VERSION:
        raise ProtocolError("V4_RECEIPT_REQUIRES_A_V4_COMMAND")
    if native_entry_state not in NATIVE_ENTRY_STATES:
        raise ProtocolError("NATIVE_ENTRY_STATE_INVALID")
    if return_kind not in RETURN_KINDS:
        raise ProtocolError("RETURN_KIND_INVALID")
    validate_result(dict(result), parsed.request_id)
    validate_native_budget_result(result, parsed.request_view)
    if result["transport_state"] != "responded":
        raise ProtocolError("A final receipt must be responded")
    payload = {
        "protocol_version": COMMAND_VERSION,
        "request_id": parsed.request_id,
        "command_sha256": parsed.command_sha256,
        "permit_id": parsed.fence.permit_id,
        "broker_id": parsed.fence.broker_instance_id,
        "epoch": parsed.fence.epoch,
        "job_id": parsed.fence.job_id,
        "step_id": parsed.fence.step_id,
        "physical_instance_key": physical_instance_key,
        "plugin_nonce": plugin_nonce,
        "document_id": document_id,
        "document_generation": parsed.fence.document_generation,
        "config_sha256": parsed.request_view["config_sha256"],
        "contract_sha256": parsed.request_view["contract_sha256"],
        "native_entry_state": native_entry_state,
        "transport_state": result["transport_state"],
        "api_outcome": result["api_outcome"],
        "postcondition_state": result["postcondition_state"],
        "effect_state": result["effect_state"],
        "return_kind": return_kind,
        "artifacts": list(result.get("artifacts") or []),
        "operation_result": dict(result),
    }
    return signed(payload, secret)


def validate_receipt_v4(
    value: Any,
    parsed: ParsedCommand,
    *,
    secret: bytes,
    physical_instance_key: str | None = None,
    plugin_nonce: str | None = None,
) -> dict[str, Any]:
    """Exact-field, signed, correlation-checked receipt; a foreign receipt never matches.

    Correlation is not optional (M02 D-M02.3, RW-016): the caller states the physical instance key
    and plugin nonce it expects, the outer receipt axes must agree with the operation_result they
    carry, and a receipt that is signed with the right key while describing another document,
    another session or another set of axes is refused instead of being accepted as probably ours.
    """
    if parsed.fence is None:
        raise ProtocolError("V4_RECEIPT_REQUIRES_A_V4_COMMAND")
    if not isinstance(value, Mapping) or set(value) != V4_RECEIPT_FIELDS:
        raise ProtocolError("V4_RECEIPT_FIELDS_INVALID")
    if not verify(dict(value), secret):
        raise ProtocolError("V4_RECEIPT_SIGNATURE_INVALID")
    fence = parsed.fence
    expected = {
        "protocol_version": COMMAND_VERSION,
        "request_id": parsed.request_id,
        "command_sha256": parsed.command_sha256,
        "permit_id": fence.permit_id,
        "broker_id": fence.broker_instance_id,
        "epoch": fence.epoch,
        "job_id": fence.job_id,
        "step_id": fence.step_id,
        "document_generation": fence.document_generation,
        "config_sha256": parsed.request_view["config_sha256"],
        "contract_sha256": parsed.request_view["contract_sha256"],
    }
    if physical_instance_key is None and plugin_nonce is None:
        raise ProtocolError("RECEIPT_SCOPE_REQUIRED")
    if physical_instance_key is not None:
        expected["physical_instance_key"] = physical_instance_key
    if plugin_nonce is not None:
        expected["plugin_nonce"] = plugin_nonce
    for key, item in expected.items():
        if value[key] != item:
            raise ProtocolError("V4_RECEIPT_CORRELATION_MISMATCH:" + key)
    if value["document_id"] != parsed.request_view["document_id"]:
        raise ProtocolError("V4_RECEIPT_CORRELATION_MISMATCH:document_id")
    operation = dict(value["operation_result"])
    for axis in ("transport_state", "api_outcome", "postcondition_state", "effect_state"):
        if value[axis] != operation.get(axis):
            raise ProtocolError("V4_RECEIPT_AXES_DISAGREE:" + axis)
    if list(value["artifacts"]) != list(operation.get("artifacts") or []):
        raise ProtocolError("V4_RECEIPT_AXES_DISAGREE:artifacts")
    entry_state = str(value["native_entry_state"])
    if entry_state == "returned" and operation.get("transport_state") != "responded":
        raise ProtocolError("V4_RECEIPT_ENTRY_STATE_INCONSISTENT")
    if entry_state == "not_entered" and operation.get("native_started") is True:
        raise ProtocolError("V4_RECEIPT_ENTRY_STATE_INCONSISTENT")
    if entry_state == "async_pending" and value["return_kind"] == "synchronous":
        raise ProtocolError("V4_RECEIPT_ENTRY_STATE_INCONSISTENT")
    if value["native_entry_state"] not in NATIVE_ENTRY_STATES:
        raise ProtocolError("NATIVE_ENTRY_STATE_INVALID")
    if value["return_kind"] not in RETURN_KINDS:
        raise ProtocolError("RETURN_KIND_INVALID")
    validate_result(dict(value["operation_result"]), parsed.request_id)
    validate_native_budget_result(value["operation_result"], parsed.request_view)
    if value["transport_state"] != "responded":
        raise ProtocolError("Not a final receipt")
    sha256(value["signature"])
    return dict(value)


def _reject_non_finite(value: Any, math_module) -> None:
    if isinstance(value, float) and not math_module.isfinite(value):
        raise ProtocolError("NON_FINITE_JSON")
    if isinstance(value, dict):
        for item in value.values():
            _reject_non_finite(item, math_module)
    elif isinstance(value, list):
        for item in value:
            _reject_non_finite(item, math_module)
