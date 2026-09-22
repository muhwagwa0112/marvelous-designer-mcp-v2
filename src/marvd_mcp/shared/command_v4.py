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
from .protocol import InstanceIdentity, ProtocolError, signed, validate_request

COMMAND_VERSION = 4
LEGACY_COMMAND_VERSION = 3
CANDIDATE_ACCEPTED_VERSIONS = (COMMAND_VERSION,)
V3_FIELDS = ("request_id", "session_id", "instance", "document_id", "transaction_id",
             "prepared_action_id", "plan_sha256", "config_sha256", "contract_sha256",
             "deadline_at", "operation")
V4_FIELDS = (*V3_FIELDS, "fence", "broker_root")
V4_ENVELOPE_FIELDS = frozenset((*V4_FIELDS, "protocol_version", "signature"))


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
        return {"wire_version": self.wire_version, "command_sha256": self.command_sha256,
                "verified_signature": self.verified_signature,
                "request_view": dict(self.request_view),
                "fence": self.fence.as_dict() if self.fence else None,
                "authority_ref": self.authority_ref}

    @property
    def request_id(self) -> str:
        return str(self.request_view["request_id"])


def command_sha256(envelope: Mapping[str, Any]) -> str:
    """Hash of the canonical unsigned outer envelope (signature excluded)."""
    unsigned = {key: value for key, value in envelope.items() if key != "signature"}
    return hashlib.sha256(canonical_bytes(unsigned)).hexdigest()


def is_v4(value: Any) -> bool:
    return isinstance(value, Mapping) and value.get("protocol_version") == COMMAND_VERSION


def envelope_v4(request: Mapping[str, Any], *, fence: FenceV4 | Mapping[str, Any],
                broker_root: str, secret: bytes) -> dict[str, Any]:
    """Sign a v3 request as a v4 command carrying the fence and the authority root."""
    validate_request(dict(request))
    resolved = fence if isinstance(fence, FenceV4) else FenceV4.from_mapping(dict(fence))
    if not isinstance(broker_root, str) or not broker_root.strip():
        raise ValueError("FENCE_AUTHORITY_REQUIRED")
    payload = {key: request[key] for key in V3_FIELDS}
    payload.update({"protocol_version": COMMAND_VERSION, "fence": resolved.as_dict(),
                    "broker_root": broker_root})
    return signed(payload, secret)


def _frozen(value: Mapping[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(dict(value))


def parse_command(value: Any, secret: bytes, *,
                  accepted_versions: tuple[int, ...] = CANDIDATE_ACCEPTED_VERSIONS,
                  instance: InstanceIdentity | None = None, now: float | None = None,
                  authority_root: str | None = None) -> ParsedCommand:
    """Validate one command and return ``(raw wire, unsigned view, fence)``."""
    if not isinstance(value, Mapping):
        raise ProtocolError("COMMAND_MUST_BE_AN_OBJECT")
    version = value.get("protocol_version")
    if version == LEGACY_COMMAND_VERSION:
        if LEGACY_COMMAND_VERSION not in accepted_versions:
            raise ProtocolError("LEGACY_COMMAND_VERSION_REJECTED")
        request = validate_request(dict(value), secret, instance=instance, now=now)
        return ParsedCommand(wire_version=LEGACY_COMMAND_VERSION, raw_envelope=_frozen(value),
                             command_sha256=command_sha256(value),
                             verified_signature=str(value["signature"]),
                             request_view=_frozen({key: request[key] for key in V3_FIELDS}),
                             fence=None, authority_ref=None)
    if version != COMMAND_VERSION:
        raise ProtocolError("UNSUPPORTED_PROTOCOL_VERSION")
    if COMMAND_VERSION not in accepted_versions:
        raise ProtocolError("COMMAND_VERSION_NOT_ACCEPTED")
    if set(value) != V4_ENVELOPE_FIELDS:
        raise ProtocolError("V4_COMMAND_FIELDS_INVALID")
    if not verify(dict(value), secret):
        raise ProtocolError("V4_COMMAND_SIGNATURE_INVALID")
    request_view = {key: value[key] for key in V3_FIELDS}
    validate_request({**request_view, "protocol_version": LEGACY_COMMAND_VERSION,
                      "signature": "0" * 64}, None, instance=instance, now=now)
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
    return ParsedCommand(wire_version=COMMAND_VERSION, raw_envelope=_frozen(value),
                         command_sha256=command_sha256(value),
                         verified_signature=str(value["signature"]), fence=fence,
                         request_view=_frozen(request_view), authority_ref=root)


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


def _reject_non_finite(value: Any, math_module) -> None:
    if isinstance(value, float) and not math_module.isfinite(value):
        raise ProtocolError("NON_FINITE_JSON")
    if isinstance(value, dict):
        for item in value.values():
            _reject_non_finite(item, math_module)
    elif isinstance(value, list):
        for item in value:
            _reject_non_finite(item, math_module)
