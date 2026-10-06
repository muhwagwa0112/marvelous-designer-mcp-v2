from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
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


@dataclass(frozen=True)
class Confirmation:
    token: str
    summary: str
    expires_at: int


class ConfirmationStore:
    def __init__(self, path: Path = CONFIRMATIONS_PATH, secret: bytes | None = None) -> None:
        self.path = path
        self.secret = secret or load_or_create_secret()

    def issue(self, capability_id: str, arguments: dict[str, Any], summary: str) -> Confirmation:
        now = int(time.time())
        payload = {
            "capability_id": capability_id,
            "arguments_hash": hashlib.sha256(canonical_json_bytes(arguments)).hexdigest(),
            "nonce": secrets.token_hex(16),
            "issued_at": now,
            "expires_at": now + CONFIRMATION_TTL_SECONDS,
        }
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

    def consume(self, token: str, capability_id: str, arguments: dict[str, Any]) -> bool:
        with InterProcessLock("confirmations", directory=self.path.parent / "locks"):
            registry = read_json(self.path, {}) or {}
            record = registry.get(token)
            if not record or record.get("state") != "issued":
                return False
            if int(record.get("expires_at", 0)) < int(time.time()):
                record["state"] = "expired"
                atomic_write_json(self.path, registry)
                return False
            expected_hash = hashlib.sha256(canonical_json_bytes(arguments)).hexdigest()
            if (
                record.get("capability_id") != capability_id
                or record.get("arguments_hash") != expected_hash
            ):
                return False
            padded = token + "=" * (-len(token) % 4)
            try:
                decoded = base64.urlsafe_b64decode(padded)
            except (binascii.Error, ValueError):
                return False
            if len(decoded) <= hashlib.sha256().digest_size:
                return False
            raw, supplied = decoded[:-32], decoded[-32:]
            expected = hmac.new(self.secret, raw, hashlib.sha256).digest()
            if not hmac.compare_digest(supplied, expected):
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
