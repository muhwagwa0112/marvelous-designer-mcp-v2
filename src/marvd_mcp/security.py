from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .atomic import atomic_write_bytes, atomic_write_json, canonical_json_bytes, read_json
from .config import CONFIRMATION_TTL_SECONDS, CONFIRMATIONS_PATH, SECRET_PATH
from .lock import InterProcessLock


def load_or_create_secret(path: Path = SECRET_PATH) -> bytes:
    path = Path(path)
    with InterProcessLock("secret-bootstrap", directory=path.parent / "locks"):
        if path.exists():
            secret = path.read_bytes()
            if len(secret) < 32:
                raise ValueError(f"Secret at {path} is too short")
            return secret
        secret = secrets.token_bytes(32)
        atomic_write_bytes(path, secret)
        restrict_path_to_current_user(path)
        return secret


def sign_mapping(value: dict[str, Any], secret: bytes) -> str:
    unsigned = {key: item for key, item in value.items() if key != "signature"}
    return hmac.new(secret, canonical_json_bytes(unsigned), hashlib.sha256).hexdigest()


def verify_mapping(value: dict[str, Any], secret: bytes) -> bool:
    supplied = str(value.get("signature", ""))
    return bool(supplied) and hmac.compare_digest(supplied, sign_mapping(value, secret))


def authoring_confirmation_scope(scope: dict[str, Any]) -> dict[str, Any]:
    """Snapshot only the observed native target; file output policy is separate."""
    if scope.get("scope_contract") == "native_document_generation_v1":
        value = {
            key: scope.get(key)
            for key in ("scope_contract", "instance", "document_id", "document_generation")
        }
        if (
            type(value["instance"]) is not dict
            or not value["instance"]
            or type(value["document_id"]) is not str
            or not value["document_id"]
            or type(value["document_generation"]) is not int
            or value["document_generation"] < 0
        ):
            raise ValueError("AUTHORING_CONFIRMATION_SCOPE_UNAVAILABLE")
        return json.loads(canonical_json_bytes(value))
    value = {key: scope.get(key) for key in ("instance", "document_id", "document_epoch")}
    if (
        type(value["instance"]) is not dict
        or not value["instance"]
        or type(value["document_id"]) is not str
        or not value["document_id"]
        or type(value["document_epoch"]) is not int
        or value["document_epoch"] < 0
    ):
        raise ValueError("AUTHORING_CONFIRMATION_SCOPE_UNAVAILABLE")
    return json.loads(canonical_json_bytes(value))


def authorize_intent(
    *,
    intent_id,
    plan,
    capability,
    scope,
    confirmations,
    confirmation_token=None,
    local_edits_allowed=False,
    confirmation_arguments=None,
):
    """Issue a bounded approval receipt from installed policy or an exact consumed token.

    The caller is the installed Engine. A client supplied 'approved' flag is never accepted.
    The receipt is reusable for the same immutable intent without consuming approval twice.
    """
    from .models import Risk

    identity = hashlib.sha256(
        canonical_json_bytes(
            {"intent_id": intent_id, "plan": plan, "scope": scope, "risk": capability.risk.value}
        )
    ).hexdigest()
    path = confirmations.path.parent / "authoring-approvals.json"
    with InterProcessLock("authoring-approvals", directory=path.parent / "locks"):
        registry = read_json(path, {}) or {}
        previous = registry.get(intent_id)
        if previous:
            if previous.get("approval_identity") != identity:
                raise ValueError("AUTHORING_INTENT_SCOPE_CONFLICT")
            if capability.risk in {Risk.DESTRUCTIVE, Risk.EXTERNAL} and previous.get(
                "confirmation_scope"
            ) != authoring_confirmation_scope(scope):
                raise ValueError("AUTHORING_CONFIRMATION_SCOPE_REQUIRED")
            if (
                verify_mapping(previous, confirmations.secret)
                and previous["expires_at"] > time.time()
            ):
                return previous
            raise ValueError("AUTHORING_APPROVAL_EXPIRED")
        mutating_local = capability.risk in {Risk.READ_ONLY, Risk.MUTATING} and local_edits_allowed
        basis = "installed_local_edit_policy"
        if not mutating_local:
            basis = "consumed_exact_confirmation"
            arguments = confirmation_arguments if confirmation_arguments is not None else plan
            authorized = False
            target_scope = authoring_confirmation_scope(scope)
            if confirmation_token:
                confirmations.consume(
                    confirmation_token, capability.id, arguments, scope=target_scope
                )
                with InterProcessLock(
                    "confirmations", directory=confirmations.path.parent / "locks"
                ):
                    used = read_json(confirmations.path, {}) or {}
                    record = used.get(confirmation_token) or {}
                    if (
                        record.get("state") == "used"
                        and record.get("capability_id") == capability.id
                        and confirmations._matches(
                            confirmation_token, record, capability.id, arguments, scope=target_scope
                        )
                        and record.get("expires_at", 0) >= time.time()
                        and record.get("authoring_intent_id", intent_id) == intent_id
                    ):
                        record["authoring_intent_id"] = intent_id
                        atomic_write_json(confirmations.path, used)
                        authorized = True
                if not authorized:
                    raise ValueError("AUTHORING_CONFIRMATION_REJECTED_OR_SCOPE_CHANGED")
            if not authorized:
                confirmation = confirmations.issue(
                    capability.id,
                    arguments,
                    "Approve the exact authoring intent and target scope",
                    scope=target_scope,
                )
                return {
                    "status": "input_required",
                    "confirmation_token": confirmation.token,
                    "confirmation_summary": confirmation.summary,
                    "scope": target_scope,
                    "expires_at": confirmation.expires_at,
                }
        receipt = {
            "receipt_version": 1,
            "intent_id": intent_id,
            "approval_identity": identity,
            "policy_id": "local_authoring_v1",
            "approval_basis": basis,
            "plan_sha256": hashlib.sha256(canonical_json_bytes(plan)).hexdigest(),
            "risk": capability.risk.value,
            "capability_id": capability.id,
            "scope": scope,
            "issued_at": time.time(),
            "expires_at": time.time() + 3600,
            "nonce": secrets.token_hex(32),
        }
        if basis == "consumed_exact_confirmation":
            receipt["confirmation_scope"] = target_scope
        receipt["signature"] = sign_mapping(receipt, confirmations.secret)
        registry[intent_id] = receipt
        atomic_write_json(path, registry)
        return receipt


@dataclass(frozen=True)
class Confirmation:
    token: str
    summary: str
    expires_at: int


class ConfirmationStore:
    def __init__(self, path: Path = CONFIRMATIONS_PATH, secret: bytes | None = None) -> None:
        self.path = path
        self.secret = secret or load_or_create_secret()

    def issue(
        self,
        capability_id: str,
        arguments: dict[str, Any],
        summary: str,
        *,
        scope: dict[str, Any] | None = None,
    ) -> Confirmation:
        now = int(time.time())
        payload = {
            "capability_id": capability_id,
            "arguments_hash": hashlib.sha256(canonical_json_bytes(arguments)).hexdigest(),
            "nonce": secrets.token_hex(16),
            "issued_at": now,
            "expires_at": now + CONFIRMATION_TTL_SECONDS,
        }
        if scope is not None:
            payload["scope"] = authoring_confirmation_scope(scope)
        raw = canonical_json_bytes(payload)
        mac = hmac.new(self.secret, raw, hashlib.sha256).digest()
        token = base64.urlsafe_b64encode(raw + mac).decode("ascii").rstrip("=")
        with InterProcessLock("confirmations", directory=self.path.parent / "locks"):
            registry = read_json(self.path, {}) or {}
            # Expired tokens can never be consumed; keep an hour of them for diagnostics only,
            # so the registry rewritten on every confirmation stays small.
            registry = {
                key: record
                for key, record in registry.items()
                if isinstance(record, dict) and int(record.get("expires_at", 0)) >= now - 3600
            }
            registry[token] = {"state": "issued", "summary": summary, **payload}
            atomic_write_json(self.path, registry)
        return Confirmation(token=token, summary=summary, expires_at=payload["expires_at"])

    def _matches(
        self,
        token: str,
        record: dict[str, Any],
        capability_id: str,
        arguments: dict[str, Any],
        *,
        scope: dict[str, Any] | None = None,
    ) -> bool:
        """Check the signed issued fields, including when an intent claims a used token."""
        expected_scope = authoring_confirmation_scope(scope) if scope is not None else None
        if (
            record.get("capability_id") != capability_id
            or record.get("arguments_hash")
            != hashlib.sha256(canonical_json_bytes(arguments)).hexdigest()
            or record.get("scope") != expected_scope
        ):
            return False
        try:
            decoded = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
            if len(decoded) <= 32:
                return False
            raw, supplied = decoded[:-32], decoded[-32:]
            if not hmac.compare_digest(
                supplied, hmac.new(self.secret, raw, hashlib.sha256).digest()
            ):
                return False
            payload = json.loads(raw)
            expected_fields = {
                "capability_id",
                "arguments_hash",
                "nonce",
                "issued_at",
                "expires_at",
            }
            if scope is not None:
                expected_fields.add("scope")
            return (
                type(payload) is dict
                and set(payload) == expected_fields
                and all(record.get(key) == value for key, value in payload.items())
            )
        except (binascii.Error, ValueError, UnicodeError, TypeError):
            return False

    def consume(
        self,
        token: str,
        capability_id: str,
        arguments: dict[str, Any],
        *,
        scope: dict[str, Any] | None = None,
    ) -> bool:
        with InterProcessLock("confirmations", directory=self.path.parent / "locks"):
            registry = read_json(self.path, {}) or {}
            record = registry.get(token)
            if not record or record.get("state") != "issued":
                return False
            if int(record.get("expires_at", 0)) < int(time.time()):
                record["state"] = "expired"
                atomic_write_json(self.path, registry)
                return False
            if not self._matches(token, record, capability_id, arguments, scope=scope):
                return False
            record["state"] = "used"
            record["used_at"] = int(time.time())
            atomic_write_json(self.path, registry)
            return True


def restrict_path_to_current_user(path: Path) -> None:
    """Apply a protected current-user ACL on Windows; fall back to chmod elsewhere."""
    os.chmod(path, 0o600)
    if os.name != "nt":
        return
    try:
        import ntsecuritycon
        import win32api
        import win32security

        user_name = win32api.GetUserName()
        sid, _, _ = win32security.LookupAccountName(None, user_name)
        acl = win32security.ACL()
        acl.AddAccessAllowedAce(win32security.ACL_REVISION, ntsecuritycon.FILE_ALL_ACCESS, sid)
        win32security.SetNamedSecurityInfo(
            str(path),
            win32security.SE_FILE_OBJECT,
            win32security.DACL_SECURITY_INFORMATION
            | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
            None,
            None,
            acl,
            None,
        )
    except (ImportError, OSError):
        # chmod remains a best-effort fallback during bootstrapping.
        return
