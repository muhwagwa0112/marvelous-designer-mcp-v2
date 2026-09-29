"""Immutable approval targets and one-way submission claims (not remote exactly-once)."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from ..shared.codec import canonical_bytes, digest, loads
from ..shared.protocol import (
    InstanceIdentity,
    positive_seconds,
    sha256,
    signed,
    strict_uuid,
    timestamp,
    validate_operation,
)
from .db import StateConflict, StateDatabase


def redact_result(value: Any) -> Any:
    """Redact recognized credentials recursively; never serialize arbitrary objects.

    All URL queries/userinfo are removed, including signed download URLs. This is
    a storage guard, not a claim that arbitrary unlabelled text can be declassified.
    """
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("Non-string payload key")
            normalized = re.sub(r"[^a-z0-9]", "", key.lower())
            sensitive = any(
                word in normalized
                for word in (
                    "authorization",
                    "cookie",
                    "password",
                    "passwd",
                    "bearer",
                    "apikey",
                    "accesstoken",
                    "refreshtoken",
                    "querytoken",
                    "credential",
                    "clientsecret",
                )
            ) or normalized in {"token", "secret", "confirmationtoken"}
            result[key] = "[REDACTED]" if sensitive else redact_result(item)
        return result
    if isinstance(value, list):
        return [redact_result(item) for item in value]
    if isinstance(value, str):
        if re.search(r"(?i)\b(?:bearer|basic)\s+\S+", value):
            return "[REDACTED]"
        if re.search(r"(?i)(?:authorization|cookie|password|token|api[_-]?key)\s*[:=]", value):
            return "[REDACTED]"
        if "://" in value:
            try:
                url = urlsplit(value)
                if url.query or url.username is not None or url.fragment:
                    return urlunsplit(
                        (
                            url.scheme,
                            url.netloc.rsplit("@", 1)[-1],
                            url.path,
                            "[REDACTED]" if url.query else "",
                            "",
                        )
                    )
            except ValueError:
                return "[REDACTED]"
    canonical_bytes(value)
    return value


def require_secret_free(value: Any) -> bytes:
    encoded = canonical_bytes(value)
    if canonical_bytes(redact_result(value)) != encoded:
        raise ValueError("Raw credentials/query data must be replaced by an OS secret handle")
    return encoded


def resolve_secret_handle(
    handle: str, *, expires_at: float, resolver: Callable[[str], bytes], clock: Callable[[], float]
) -> bytes:
    """Resolve only in the execution adapter. Never persist or log the returned value."""
    if not isinstance(handle, str) or re.fullmatch(r"secret://[A-Za-z0-9._/-]+", handle) is None:
        raise ValueError("Invalid opaque secret handle")
    positive_seconds(expires_at)
    if clock() >= expires_at:
        raise StateConflict("Secret handle expired")
    secret = resolver(handle)
    if not isinstance(secret, bytes) or not secret:
        raise ValueError("Secret provider returned no bytes")
    return secret


@dataclass(frozen=True)
class PreparedAction:
    id: str
    action_hash: str
    payload_bytes: bytes
    request_id: str
    callback_id: str
    job_id: str
    monitor_id: str
    expires_at: float
    state: str
    approval_id: str | None
    observation_cancelled: bool

    @property
    def payload(self) -> dict[str, Any]:
        return loads(self.payload_bytes)

    def request(self, *, deadline_at: str, secret: bytes) -> dict[str, Any]:
        if timestamp(deadline_at) > self.expires_at:
            raise StateConflict("Request outlives its prepared approval scope")
        payload = self.payload
        return signed(
            {
                "protocol_version": 3,
                "request_id": self.request_id,
                "prepared_action_id": self.id,
                "deadline_at": deadline_at,
                **{
                    key: payload[key]
                    for key in (
                        "session_id",
                        "instance",
                        "document_id",
                        "transaction_id",
                        "plan_sha256",
                        "config_sha256",
                        "contract_sha256",
                        "operation",
                    )
                },
            },
            secret,
        )


class PreparedActionStore:
    def __init__(self, database: StateDatabase):
        self.database = database

    @staticmethod
    def _record(row) -> PreparedAction:
        return PreparedAction(
            id=row["id"],
            action_hash=row["action_hash"],
            payload_bytes=bytes(row["payload"]),
            request_id=row["request_id"],
            callback_id=row["callback_id"],
            job_id=row["job_id"],
            monitor_id=row["monitor_id"],
            expires_at=row["expires_at"],
            state=row["state"],
            approval_id=row["approval_id"],
            observation_cancelled=bool(row["observation_cancelled"]),
        )

    def get(self, action_id: str) -> PreparedAction:
        strict_uuid(action_id)
        with self.database.connection() as db:
            row = db.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
        if row is None:
            raise LookupError("Prepared action not found")
        return self._record(row)

    def get_by_approval(self, approval_id: str) -> PreparedAction:
        """An existing approval ID is a lookup key, never a request to resubmit."""
        strict_uuid(approval_id)
        with self.database.connection() as db:
            row = db.execute("SELECT * FROM actions WHERE approval_id=?", (approval_id,)).fetchone()
        if row is None:
            raise LookupError("Approval not found")
        return self._record(row)

    def prepare_action(
        self,
        *,
        instance: InstanceIdentity,
        document_id: str,
        session_id: str,
        transaction_id: str,
        operation: dict[str, Any],
        outputs: list[Any],
        destination: Any,
        plan_sha256: str,
        config_sha256: str,
        contract_sha256: str,
        ttl: float = 300.0,
        secret_handles: list[dict[str, Any]] | None = None,
        action_id: str | None = None,
    ) -> PreparedAction:
        if not isinstance(instance, InstanceIdentity):
            raise ValueError("Resolve the full instance identity before preparation")
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError("Document identity required")
        strict_uuid(session_id)
        strict_uuid(transaction_id)
        validate_operation(operation)
        if not isinstance(outputs, list):
            raise ValueError("Outputs must be a list")
        for value in (plan_sha256, config_sha256, contract_sha256):
            sha256(value)
        handles = secret_handles or []
        for ref in handles:
            if not isinstance(ref, dict) or set(ref) != {"handle", "expires_at"}:
                raise ValueError("Secret reference must contain handle and expires_at")
            if (
                not isinstance(ref["handle"], str)
                or re.fullmatch(r"secret://[A-Za-z0-9._/-]+", ref["handle"]) is None
            ):
                raise ValueError("Invalid secret handle")
            positive_seconds(ref["expires_at"])
        payload = {
            "instance": instance.to_dict(),
            "document_id": document_id,
            "session_id": session_id,
            "transaction_id": transaction_id,
            "operation": operation,
            "outputs": outputs,
            "destination": destination,
            "plan_sha256": plan_sha256,
            "config_sha256": config_sha256,
            "contract_sha256": contract_sha256,
            "secret_handles": handles,
        }
        encoded = require_secret_free(payload)
        expires = self.database.clock() + positive_seconds(ttl)
        if handles:
            expires = min(expires, *(ref["expires_at"] for ref in handles))
        with self.database.transaction() as db:
            if action_id is not None:
                strict_uuid(action_id)
                row = db.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
                if row is None or bytes(row["payload"]) != encoded:
                    raise StateConflict("Prepared action missing or immutable scope changed")
                return self._record(row)
            if expires <= self.database.clock():
                raise StateConflict("Secret scope already expired")
            action_id = str(uuid4())
            db.execute(
                """INSERT INTO actions
                (id,action_hash,payload,request_id,callback_id,job_id,monitor_id,expires_at,state)
                VALUES(?,?,?,?,?,?,?,?,'prepared')""",
                (action_id, digest(payload), encoded, *(str(uuid4()) for _ in range(4)), expires),
            )
            return self._record(
                db.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
            )

    def authorize_action(
        self,
        action_id: str,
        *,
        action_hash: str,
        instance: InstanceIdentity,
        document_id: str,
        approval_id: str,
        approval_basis: str,
    ) -> PreparedAction:
        """Trusted policy/approval adapter only. Returning an ID is not user consent.

        approval_basis identifies the trusted route (client_approval/local_policy).
        The caller must have already validated that approval covers this action hash.
        """
        strict_uuid(action_id)
        strict_uuid(approval_id)
        sha256(action_hash)
        if approval_basis not in {"client_approval", "local_policy"}:
            raise ValueError("A trusted approval basis is required")
        with self.database.transaction() as db:
            row = db.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
            self._check_scope(row, action_hash, instance, document_id)
            if row["approval_id"] == approval_id and row["approval_basis"] == approval_basis:
                return self._record(row)
            if row["state"] != "prepared" or row["expires_at"] <= self.database.clock():
                raise StateConflict("Approval stale or action already claimed")
            db.execute(
                "UPDATE actions SET state='authorized',approval_id=?,approval_basis=? WHERE id=?",
                (approval_id, approval_basis, action_id),
            )
            return self._record(
                db.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
            )

    @staticmethod
    def _check_scope(row, action_hash, instance, document_id) -> None:
        if row is None or row["action_hash"] != action_hash:
            raise StateConflict("Approval action hash mismatch")
        payload = loads(bytes(row["payload"]))
        if payload["instance"] != instance.to_dict() or payload["document_id"] != document_id:
            raise StateConflict("Approval instance/document stale")

    def claim_action(
        self,
        action_id: str,
        *,
        action_hash: str,
        approval_id: str,
        instance: InstanceIdentity,
        document_id: str,
    ) -> bool:
        strict_uuid(action_id)
        strict_uuid(approval_id)
        with self.database.transaction() as db:
            row = db.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
            self._check_scope(row, action_hash, instance, document_id)
            if row["approval_id"] != approval_id:
                raise StateConflict("Approval ID mismatch")
            return (
                db.execute(
                    """UPDATE actions SET state='submitting' WHERE id=?
                AND state='authorized' AND expires_at>?""",
                    (action_id, self.database.clock()),
                ).rowcount
                == 1
            )

    def finish_action(self, action_id: str, *, state: str, result: dict[str, Any]) -> None:
        """Submission outcome only. 'submitted' does not mean remote HTTP success."""
        strict_uuid(action_id)
        if state not in {"submitted", "unknown", "rejected"}:
            raise ValueError("Invalid submission outcome")
        encoded = canonical_bytes(redact_result(result))
        with self.database.transaction() as db:
            if (
                db.execute(
                    "UPDATE actions SET state=?,result=? WHERE id=? AND state='submitting'",
                    (state, encoded, action_id),
                ).rowcount
                != 1
            ):
                raise StateConflict("Submission already finished; observation only")

    def cancel_observation(self, action_id: str) -> None:
        strict_uuid(action_id)
        with self.database.transaction() as db:
            if (
                db.execute(
                    "UPDATE actions SET observation_cancelled=1 WHERE id=?", (action_id,)
                ).rowcount
                != 1
            ):
                raise LookupError("Prepared action not found")

    def record_observation(
        self,
        action_id: str,
        *,
        callback_id: str,
        job_id: str,
        monitor_id: str,
        result: dict[str, Any],
    ) -> bool:
        """First terminal observation wins; a late callback cannot finish another job."""
        for value in (action_id, callback_id, job_id, monitor_id):
            strict_uuid(value)
        encoded = canonical_bytes(redact_result(result))
        with self.database.transaction() as db:
            return (
                db.execute(
                    """UPDATE actions SET state='observed',result=?
                WHERE id=? AND callback_id=? AND job_id=? AND monitor_id=?
                AND state IN ('submitting','submitted','unknown')""",
                    (encoded, action_id, callback_id, job_id, monitor_id),
                ).rowcount
                == 1
            )

    def resume_observation(self, action_id: str) -> dict[str, Any]:
        """Return fixed monitor identity and stored result. No executor/HTTP hook exists."""
        strict_uuid(action_id)
        with self.database.connection() as db:
            row = db.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
        if row is None:
            raise LookupError("Prepared action not found")
        return {
            "prepared_action_id": action_id,
            "callback_id": row["callback_id"],
            "job_id": row["job_id"],
            "monitor_id": row["monitor_id"],
            "submission_state": row["state"],
            "replay_allowed": False,
            "observation_allowed": row["state"] in {"submitting", "submitted", "unknown"}
            and not row["observation_cancelled"],
            "observation_cancelled": bool(row["observation_cancelled"]),
            "external_request_cancelled": False,
            "result": loads(bytes(row["result"])) if row["result"] is not None else None,
        }
