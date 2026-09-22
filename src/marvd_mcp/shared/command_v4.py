"""Protocol v4 command envelope: a v3 request plus an explicit native fence (R2).

The v3 request validator accepts exactly its own field set, so a fence cannot be smuggled into it -
that is why the fenced command needs its own version. A v4 envelope carries the unchanged v3 request
fields, the fence (epoch + broker instance + permit + optional job/step) and the broker state root
the kernel must check the fence against, all under one signature. A v3-only kernel refuses v4
(fail-closed); this module is the single place that parses either version, so the server and the
kernel cannot disagree about the boundary.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .codec import verify
from .fence import Fence
from .protocol import InstanceIdentity, ProtocolError, signed, validate_request

COMMAND_VERSION = 4
V3_FIELDS = ("request_id", "session_id", "instance", "document_id", "transaction_id",
             "prepared_action_id", "plan_sha256", "config_sha256", "contract_sha256",
             "deadline_at", "operation")
V4_EXTRA_FIELDS = ("fence", "broker_root")


def is_v4(value: Any) -> bool:
    return isinstance(value, Mapping) and value.get("protocol_version") == COMMAND_VERSION


def envelope_v4(request: Mapping[str, Any], *, fence: Fence | Mapping[str, Any],
                broker_root: str, secret: bytes) -> dict[str, Any]:
    """Re-sign a v3 request as a v4 command carrying the fence and the authority root."""
    validate_request(dict(request))                       # structure of the v3 part
    fence_fields = fence.as_dict() if isinstance(fence, Fence) else dict(fence)
    Fence.from_mapping(fence_fields)                      # exactness of the fence itself
    if not isinstance(broker_root, str) or not broker_root.strip():
        raise ValueError("FENCE_AUTHORITY_REQUIRED")
    payload = {key: request[key] for key in V3_FIELDS}
    payload.update({"protocol_version": COMMAND_VERSION, "fence": fence_fields,
                    "broker_root": broker_root})
    return signed(payload, secret)


def parse_command(value: Any, secret: bytes, *, instance: InstanceIdentity | None = None,
                  now: float | None = None) -> tuple[dict[str, Any], Fence | None]:
    """Validate either protocol version and return ``(v3_request, fence_or_None)``."""
    if not isinstance(value, Mapping):
        raise ProtocolError("COMMAND_MUST_BE_AN_OBJECT")
    version = value.get("protocol_version")
    if version == 3:
        return validate_request(dict(value), secret, instance=instance, now=now), None
    if version != COMMAND_VERSION:
        raise ProtocolError("UNSUPPORTED_PROTOCOL_VERSION")
    expected = set(V3_FIELDS) | set(V4_EXTRA_FIELDS) | {"protocol_version", "signature"}
    if set(value) != expected:
        raise ProtocolError("V4_COMMAND_FIELDS_INVALID")
    # ``verify`` recomputes the signature over the envelope minus the signature field itself, so it
    # takes the whole command - not a pre-stripped copy.
    if not verify(dict(value), secret):
        raise ProtocolError("V4_COMMAND_SIGNATURE_INVALID")
    request = {key: value[key] for key in V3_FIELDS}
    request["protocol_version"] = 3
    request["signature"] = value["signature"]
    # Structure only: the v4 signature was already checked above, and the v3 signature covers the
    # v3 fields.
    validate_request(request, None, instance=instance, now=now)
    try:
        fence = Fence.from_mapping(value["fence"])
    except ValueError as error:
        raise ProtocolError(str(error)) from None
    if fence is None:
        raise ProtocolError("FENCE_MISSING")
    root = value["broker_root"]
    if not isinstance(root, str) or not root.strip():
        raise ProtocolError("FENCE_AUTHORITY_REQUIRED")
    request["broker_root"] = root
    return request, fence
