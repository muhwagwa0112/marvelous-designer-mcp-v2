"""Per-instance durable writer exclusion and append-only transition journal."""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import uuid4

from ..shared.codec import canonical_bytes, loads
from ..shared.protocol import (
    InstanceIdentity,
    positive_seconds,
    strict_uuid,
    timestamp,
    validate_receipt,
    validate_request,
)
from .db import InstanceBusy, StateConflict, StateDatabase
from .prepared import require_secret_free


class InstanceCoordinator:
    def __init__(self, database: StateDatabase):
        self.database = database

    def claim_instance(
        self, instance: InstanceIdentity, session_id: str, *, lease_seconds: float = 30.0
    ) -> str:
        strict_uuid(session_id)
        lease_seconds = positive_seconds(lease_seconds)
        now = self.database.clock()
        with self.database.transaction() as db:
            from ..shared.generated_worker_fence import require_runtime_not_fenced

            require_runtime_not_fenced(db, instance)
            if db.execute(
                'SELECT 1 FROM retired_instances WHERE instance_key=?', (instance.key,)
            ).fetchone():
                raise InstanceBusy(
                    'INSTANCE_RETIRED: a fresh plugin session and approval are required'
                )
            row = db.execute(
                "SELECT * FROM writers WHERE instance_key=?", (instance.key,)
            ).fetchone()
            if row is not None:
                # Expiration never deletes/reassigns ownership, even when apparently idle.
                raise InstanceBusy(
                    "INSTANCE_BUSY: existing writer requires explicit release/reconciliation"
                )
            pending = db.execute(
                """SELECT 1 FROM requests WHERE instance_key=?
                AND state NOT IN ('responded','cancelled') LIMIT 1""",
                (instance.key,),
            ).fetchone()
            if pending:
                raise InstanceBusy("RECOVERY_REQUIRED: unreconciled journal")
            owner = str(uuid4())
            db.execute(
                """INSERT INTO writers
                (instance_key,identity,owner_token,session_id,claimed_at,lease_until)
                VALUES(?,?,?,?,?,?)""",
                (
                    instance.key,
                    canonical_bytes(instance.to_dict()),
                    owner,
                    session_id,
                    now,
                    now + lease_seconds,
                ),
            )
            return owner

    def _owner(self, db, instance: InstanceIdentity, owner_token: str, *, active: bool = True):
        strict_uuid(owner_token)
        if active:
            from ..shared.generated_worker_fence import require_runtime_not_fenced

            require_runtime_not_fenced(db, instance)
        row = db.execute(
            "SELECT * FROM writers WHERE instance_key=? AND owner_token=?",
            (instance.key, owner_token),
        ).fetchone()
        if row is None or bytes(row["identity"]) != canonical_bytes(instance.to_dict()):
            raise StateConflict("Writer identity/token mismatch")
        if active and (row["recovery_required"] or row["lease_until"] <= self.database.clock()):
            raise InstanceBusy("RECOVERY_REQUIRED: writer expired or quarantined")
        return row

    def renew_instance(
        self, instance: InstanceIdentity, owner_token: str, *, lease_seconds: float = 30.0
    ) -> None:
        lease_seconds = positive_seconds(lease_seconds)
        with self.database.transaction() as db:
            self._owner(db, instance, owner_token)
            db.execute(
                "UPDATE writers SET lease_until=? WHERE instance_key=?",
                (self.database.clock() + lease_seconds, instance.key),
            )

    def release_instance(
        self,
        instance: InstanceIdentity,
        owner_token: str,
        *,
        recovery_acknowledgement: str | None = None,
    ) -> None:
        """Release only settled work. Recovery approval is a trusted adapter input.

        Unknown calls/effects cannot be cleared by this API, with or without approval.
        Lease expiration requires an explicit recovery acknowledgement even if idle.
        """
        if recovery_acknowledgement is not None:
            strict_uuid(recovery_acknowledgement)
        with self.database.transaction() as db:
            owner = self._owner(db, instance, owner_token, active=False)
            pending = db.execute(
                """SELECT 1 FROM requests WHERE instance_key=?
                AND state NOT IN ('responded','cancelled') LIMIT 1""",
                (instance.key,),
            ).fetchone()
            if pending:
                raise InstanceBusy("RECOVERY_REQUIRED: inflight or unknown effects remain")
            if (
                owner["recovery_required"] or owner["lease_until"] <= self.database.clock()
            ) and not recovery_acknowledgement:
                raise InstanceBusy(
                    "RECOVERY_REQUIRED: new approval/explicit recovery decision required"
                )
            db.execute(
                "DELETE FROM writers WHERE instance_key=? AND owner_token=?",
                (instance.key, owner_token),
            )

    def register_ready(self, request: dict[str, Any], owner_token: str) -> bool:
        """Bind one journal request to a claimed immutable action. Never republish on False."""
        validate_request(request, now=self.database.clock())
        encoded = require_secret_free(request)
        instance = InstanceIdentity.from_mapping(request["instance"])
        with self.database.transaction() as db:
            owner = self._owner(db, instance, owner_token)
            if owner["session_id"] != request["session_id"]:
                raise StateConflict("Writer session mismatch")
            existing = db.execute(
                "SELECT * FROM requests WHERE id=?", (request["request_id"],)
            ).fetchone()
            if existing is not None:
                if bytes(existing["payload"]) != encoded or existing["owner_token"] != owner_token:
                    raise StateConflict("Immutable request changed")
                return False
            action = db.execute(
                "SELECT * FROM actions WHERE id=?", (request["prepared_action_id"],)
            ).fetchone()
            if (
                action is None
                or action["state"] != "submitting"
                or action["expires_at"] <= self.database.clock()
            ):
                raise StateConflict("A current claimed PreparedAction is required")
            if (
                action["request_id"] != request["request_id"]
                or timestamp(request["deadline_at"]) > action["expires_at"]
            ):
                raise StateConflict("Prepared request ID/deadline mismatch")
            payload = loads(bytes(action["payload"]))
            if any(
                canonical_bytes(payload[key]) != canonical_bytes(request[key])
                for key in (
                    "instance",
                    "document_id",
                    "session_id",
                    "transaction_id",
                    "operation",
                    "plan_sha256",
                    "config_sha256",
                    "contract_sha256",
                )
            ):
                raise StateConflict("Prepared execution scope changed")
            if db.execute(
                """SELECT 1 FROM requests WHERE instance_key=?
                AND state NOT IN ('responded','cancelled') LIMIT 1""",
                (instance.key,),
            ).fetchone():
                raise InstanceBusy("Another request is inflight for this writer")
            db.execute(
                """INSERT INTO requests
                (id,instance_key,owner_token,prepared_action_id,payload,state,updated_at)
                VALUES(?,?,?,?,?,'ready',?)""",
                (
                    request["request_id"],
                    instance.key,
                    owner_token,
                    request["prepared_action_id"],
                    encoded,
                    self.database.clock(),
                ),
            )
            self.database.event(db, request["request_id"], "ready")
            return True

    def get_request(self, request_id: str) -> dict[str, Any]:
        strict_uuid(request_id)
        with self.database.connection() as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if row is None:
            raise LookupError("Request not journaled")
        result = dict(row)
        result["payload"] = loads(bytes(row["payload"]))
        result["receipt"] = loads(bytes(row["receipt"])) if row["receipt"] is not None else None
        return result

    def transition(
        self,
        request_id: str,
        *,
        instance: InstanceIdentity,
        expected: str,
        state: str,
        owner_token: str | None = None,
    ) -> bool:
        """Bounded forward transitions only. The plugin must share this v3 DB."""
        strict_uuid(request_id)
        if (expected, state) not in {
            ("ready", "dispatching"),
            ("dispatching", "claimed"),
            ("claimed", "native_started"),
        }:
            raise ValueError("Invalid journal transition")
        with self.database.transaction() as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            if row is None or row["instance_key"] != instance.key:
                raise StateConflict("Request instance mismatch")
            if row["state"] != expected:
                return False
            if owner_token is not None and row["owner_token"] != owner_token:
                raise StateConflict("Owner token mismatch")
            if state == "dispatching" and owner_token is None:
                raise StateConflict("Dispatch requires owner token")
            self._owner(db, instance, row["owner_token"])
            request = loads(bytes(row["payload"]))
            if timestamp(request["deadline_at"]) <= self.database.clock():
                raise StateConflict("Request deadline expired")
            db.execute(
                "UPDATE requests SET state=?,native_started=?,updated_at=? WHERE id=?",
                (state, int(state == "native_started"), self.database.clock(), request_id),
            )
            self.database.event(db, request_id, state)
            return True

    def mark_unknown(self, request_id: str, *, reason_code: str) -> None:
        strict_uuid(request_id)
        if (
            not isinstance(reason_code, str)
            or not reason_code
            or not all(char in "ABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789" for char in reason_code)
        ):
            raise ValueError("Use a machine reason code, never exception text")
        with self.database.transaction() as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            if row is None:
                raise LookupError("Request not journaled")
            if row["state"] in {"responded", "cancelled"}:
                return
            db.execute(
                "UPDATE requests SET state='unknown',reason_code=?,updated_at=? WHERE id=?",
                (reason_code, self.database.clock(), request_id),
            )
            db.execute(
                "UPDATE writers SET recovery_required=1 WHERE instance_key=?",
                (row["instance_key"],),
            )
            self.database.event(db, request_id, "unknown", reason_code)

    def cancel_ready(self, request_id: str, owner_token: str) -> bool:
        """Only pre-publication cancellation is certain. No queued/inflight unlock."""
        strict_uuid(request_id)
        strict_uuid(owner_token)
        with self.database.transaction() as db:
            changed = (
                db.execute(
                    """UPDATE requests SET state='cancelled',updated_at=?
                WHERE id=? AND owner_token=? AND state='ready'""",
                    (self.database.clock(), request_id, owner_token),
                ).rowcount
                == 1
            )
            if changed:
                self.database.event(db, request_id, "cancelled")
            return changed

    def reconcile_receipt(self, receipt: dict[str, Any], *, secret: bytes) -> dict[str, Any]:
        """Authenticated final receipt updates state only; never clears writer quarantine."""
        strict_uuid(receipt.get("request_id"))
        # Parsing, HMAC, credential screening and encoding can be substantial for
        # a runtime manifest. Do that work without holding the SQLite writer lock.
        observed = self.get_request(receipt["request_id"])
        request = observed["payload"]
        validate_receipt(receipt, request, secret)
        encoded = require_secret_free(receipt)
        request_bytes = canonical_bytes(request)
        with self.database.transaction() as db:
            row = db.execute(
                "SELECT * FROM requests WHERE id=?", (receipt["request_id"],)
            ).fetchone()
            if row is None:
                raise StateConflict("Receipt has no request journal")
            if bytes(row["payload"]) != request_bytes:
                raise StateConflict("Immutable request changed during reconciliation")
            if row["receipt"] is not None:
                if bytes(row["receipt"]) != encoded:
                    raise StateConflict("Conflicting terminal receipt")
                return receipt["operation_result"]
            result = receipt["operation_result"]
            if row["state"] in {"ready", "cancelled"}:
                raise StateConflict("Receipt for an unpublished/cancelled request")
            if row["native_started"] and not result["native_started"]:
                raise StateConflict("Receipt contradicts native-start journal")
            if result["native_started"] and not row["native_started"]:
                raise StateConflict("Receipt has no native-start journal")
            operation = request["operation"]
            returned_qt_read = (
                operation.get("kind") == "workflow"
                and operation.get("workflow")
                in {"qt_snapshot", "qt_animation_state", "qt_action_state", "qt_object_meta"}
                and result["effect_state"] == "none"
                and result["transport_state"] == "responded"
                and result["native_started"] is True
                and result.get("reason_code") == "RESULT_ENCODING_FAILED"
            )
            state = (
                "unknown"
                if result["effect_state"] == "unknown"
                or (result["api_outcome"] == "unknown" and not returned_qt_read)
                else "responded"
            )
            db.execute(
                "UPDATE requests SET state=?,receipt=?,updated_at=? WHERE id=?",
                (state, encoded, self.database.clock(), row["id"]),
            )
            if state == "unknown":
                db.execute(
                    "UPDATE writers SET recovery_required=1 WHERE instance_key=?",
                    (row["instance_key"],),
                )
            self.database.event(db, row["id"], state, result["reason_code"])
            return result

    def settle_without_effect(
        self, request_id: str, *, resolution_id: str, reason_code: str
    ) -> bool:
        """Settle a request that provably never entered native under the fenced protocol.

        Management recovery, not a success claim: the request row keeps its payload and receipt,
        the journal gains one `cancelled` event carrying the resolution id, and a request whose
        journal recorded a native start is refused outright. Marker absence alone is never
        enough - the caller must hold fenced evidence (an unconsumed permit) or an operator
        decision, and that is recorded in `reason_code`/`resolution_id`.
        """
        strict_uuid(request_id)
        strict_uuid(resolution_id)
        if (
            not isinstance(reason_code, str)
            or not reason_code
            or not all(char in "ABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789" for char in reason_code)
        ):
            raise ValueError("Use a machine reason code, never exception text")
        with self.database.transaction() as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            if row is None:
                raise LookupError("Request not journaled")
            if row["native_started"]:
                raise StateConflict("NATIVE_STARTED: settle_without_effect is forbidden")
            if row["state"] == "responded":
                raise StateConflict("Request already responded")
            if row["state"] == "cancelled":
                return False
            db.execute(
                "UPDATE requests SET state='cancelled',reason_code=?,updated_at=? WHERE id=?",
                (reason_code, self.database.clock(), request_id),
            )
            self.database.event(db, request_id, "cancelled", f"{reason_code}:{resolution_id}")
            return True

    def retire_orphan(self, instance_key: str, *, resolution_id: str, reason_code: str) -> dict:
        """Retire an orphaned writer identity without the original owner token.

        Evidence-based management recovery (R2): the caller has already classified the orphan and
        recorded a Resolution. This refuses while any request for the instance is unsettled, then
        appends a retirement record (carrying the resolution id) and releases the writer row so a
        new plugin session can claim the same MD process. Request, journal and receipt rows are
        never deleted; the retired identity itself cannot re-claim.
        """
        strict_uuid(resolution_id)
        if not isinstance(reason_code, str) or not reason_code:
            raise ValueError("reason code required")
        with self.database.transaction() as db:
            owner = db.execute(
                "SELECT * FROM writers WHERE instance_key=?", (instance_key,)
            ).fetchone()
            if owner is None:
                raise LookupError("No writer for that instance")
            pending = db.execute(
                """SELECT id,state FROM requests WHERE instance_key=?
                AND state NOT IN ('responded','cancelled') LIMIT 1""",
                (instance_key,),
            ).fetchone()
            if pending is not None:
                raise InstanceBusy("RECOVERY_REQUIRED: unreconciled journal")
            payload = {
                "resolution_id": resolution_id,
                "reason_code": reason_code,
                "owner_token_sha256": hashlib.sha256(
                    owner["owner_token"].encode("utf-8")
                ).hexdigest(),
                "session_id": owner["session_id"],
            }
            db.execute(
                """INSERT INTO retired_instances(instance_key,payload,recorded_at)
                VALUES(?,?,?) ON CONFLICT(instance_key) DO UPDATE SET payload=excluded.payload,
                recorded_at=excluded.recorded_at""",
                (instance_key, canonical_bytes(payload), self.database.clock()),
            )
            db.execute("DELETE FROM writers WHERE instance_key=?", (instance_key,))
            return {
                "instance_key": instance_key,
                "resolution_id": resolution_id,
                "reason_code": reason_code,
                "requests_preserved": True,
            }

    def inventory(self) -> dict[str, Any]:
        """Observation only: expired owners stay owned; no timestamp-based cleanup."""
        with self.database.connection() as db:
            db.execute("BEGIN")
            owners = [
                dict(row) for row in db.execute("SELECT * FROM writers ORDER BY instance_key")
            ]
            requests = [
                dict(row)
                for row in db.execute(
                    "SELECT id,instance_key,state,native_started,reason_code FROM requests ORDER "
                    "BY id"
                )
            ]
        for owner in owners:
            owner["identity"] = loads(bytes(owner["identity"]))
            owner.pop("owner_token")
            owner["recovery_required"] = bool(
                owner["recovery_required"] or owner["lease_until"] <= self.database.clock()
            )
        return {"writers": owners, "requests": requests, "replay_allowed": False}
