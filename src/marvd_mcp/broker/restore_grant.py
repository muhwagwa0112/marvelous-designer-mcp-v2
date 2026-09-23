"""Broker-issued own-checkpoint restore grants (M03 D-M03.4, D12).

A boolean is not authority. Restoring an owned checkpoint is allowed only while holding a grant
that the broker signed for this exact physical instance, document generation, checkpoint hash,
owned fixture, output scope and expiry. A grant kept from an earlier generation, aimed at another
checkpoint or simply old refuses before any native import is attempted, which is what turns
"restore is switched off in the runtime" into "restore happens when the broker actually permits
it".
"""
from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import uuid4

from ..shared.codec import canonical_bytes, sign, verify

GRANT_FIELDS = frozenset({
    "grant_id", "instance_key", "document_id", "document_generation", "checkpoint_sha256",
    "checkpoint_path", "fixture_ref", "allowed_output_roots", "issued_at", "expires_at",
    "broker_instance_id", "broker_epoch", "signature"})
DEFAULT_GRANT_TTL_SECONDS = 300.0


def _sha256_text(value: Any, name: str) -> str:
    text = str(value or "")
    if len(text) != 64 or any(character not in "0123456789abcdef" for character in text):
        raise ValueError("RESTORE_GRANT_" + name.upper() + "_INVALID")
    return text


def issue_restore_grant(*, secret: bytes, instance_key: str, document_id: str,
                        document_generation: int, checkpoint: Mapping[str, Any],
                        fixture_ref: str | None, allowed_output_roots: Sequence[str],
                        broker_instance_id: str, broker_epoch: int,
                        ttl_seconds: float = DEFAULT_GRANT_TTL_SECONDS,
                        now: float | None = None) -> dict[str, Any]:
    """Sign one grant for one checkpoint of one document generation."""
    if not isinstance(secret, bytes) or not secret:
        raise ValueError("RESTORE_GRANT_SECRET_REQUIRED")
    checkpoint_sha256 = _sha256_text(checkpoint.get("sha256"),
                                     "checkpoint_sha256")
    path = checkpoint.get("path")
    if not isinstance(path, str) or not path:
        raise ValueError("RESTORE_GRANT_CHECKPOINT_PATH_INVALID")
    if checkpoint.get("document_id") != document_id:
        raise ValueError("RESTORE_GRANT_DOCUMENT_MISMATCH")
    moment = float(now if now is not None else time.time())
    ttl = float(ttl_seconds)
    if not 0 < ttl <= 3600:
        raise ValueError("RESTORE_GRANT_TTL_INVALID")
    payload = {"grant_id": str(uuid4()), "instance_key": str(instance_key),
               "document_id": str(document_id), "document_generation": int(document_generation),
               "checkpoint_sha256": checkpoint_sha256, "checkpoint_path": path,
               "fixture_ref": fixture_ref if isinstance(fixture_ref, str) else None,
               "allowed_output_roots": [str(root) for root in allowed_output_roots],
               "issued_at": moment, "expires_at": moment + ttl,
               "broker_instance_id": str(broker_instance_id),
               "broker_epoch": int(broker_epoch)}
    return {**payload, "signature": sign(payload, secret)}


def verify_restore_grant(grant: Mapping[str, Any], *, secret: bytes, instance_key: str,
                         document_id: str, document_generation: int,
                         checkpoint: Mapping[str, Any], fixture_ref: str | None = None,
                         now: float | None = None) -> dict[str, Any]:
    """Every binding of the grant is checked; the first mismatch refuses before native."""
    if not isinstance(grant, Mapping) or set(grant) != GRANT_FIELDS:
        raise ValueError("RESTORE_GRANT_FIELDS_INVALID")
    if not verify(dict(grant), secret):
        raise ValueError("RESTORE_GRANT_SIGNATURE_INVALID")
    if str(grant["instance_key"]) != str(instance_key):
        raise ValueError("RESTORE_GRANT_INSTANCE_MISMATCH")
    if str(grant["document_id"]) != str(document_id):
        raise ValueError("RESTORE_GRANT_DOCUMENT_MISMATCH")
    if int(grant["document_generation"]) != int(document_generation):
        raise ValueError("RESTORE_GRANT_GENERATION_STALE")
    expected_sha = _sha256_text(checkpoint.get("sha256"), "checkpoint_sha256")
    if str(grant["checkpoint_sha256"]) != expected_sha:
        raise ValueError("RESTORE_GRANT_CHECKPOINT_MISMATCH")
    if str(grant["checkpoint_path"]) != str(checkpoint.get("path")):
        raise ValueError("RESTORE_GRANT_CHECKPOINT_MISMATCH")
    if fixture_ref is not None and grant.get("fixture_ref") != fixture_ref:
        raise ValueError("RESTORE_GRANT_FIXTURE_MISMATCH")
    expires_at = float(grant["expires_at"])
    moment = float(now if now is not None else time.time())
    if expires_at <= moment:
        raise ValueError("RESTORE_GRANT_EXPIRED")
    canonical_bytes(dict(grant))
    return dict(grant)
