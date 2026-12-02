"""Durable v4 execution records: commands, permits, events, receipts (N02 / 04.B-E).

The broker owns business records; the kernel is allowed exactly one narrow transaction over these
execution tables to guarantee the native-entry CAS. Nothing here calls MD, and no v3 row is touched:
``commands_v4``/``permits_v4`` are additive tables created by the 3 -> 4 migration.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any

from ..shared.protocol import strict_uuid
from .db import StateConflict, StateDatabase

PERMIT_STATES = ("issued", "entered", "revoked")
COMMAND_STATES = ("issued", "entering", "receipted", "unknown", "revoked")


class ExecutionStore:
    def __init__(self, database: StateDatabase, *, clock=time.time) -> None:
        self.database = database
        self.clock = clock

    # -- helpers ----------------------------------------------------------------
    def _event(
        self, db, request_id: str, kind: str, detail: Mapping[str, Any] | None = None
    ) -> None:
        db.execute(
            "INSERT INTO execution_events_v4(request_id, at, kind, detail_json) VALUES(?,?,?,?)",
            (
                request_id,
                self.clock(),
                kind,
                json.dumps(dict(detail), sort_keys=True) if detail else None,
            ),
        )

    @staticmethod
    def _command(row) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    # -- broker side ------------------------------------------------------------
    def record_command(
        self,
        *,
        request_id: str,
        command_sha256: str,
        raw_bytes: bytes,
        instance_process_key: str,
        plugin_nonce: str,
        job_id: str,
        step_id: str,
        broker_id: str,
        epoch: int,
        permit_id: str,
        policy_hash: str,
        document_id: str,
        document_generation: int,
        expires_at: float,
    ) -> dict[str, Any]:
        """Record the immutable command and its issued permit in one short transaction."""
        strict_uuid(request_id)
        strict_uuid(permit_id)
        now = self.clock()
        with self.database.transaction() as db:
            existing = db.execute(
                "SELECT * FROM commands_v4 WHERE request_id=?", (request_id,)
            ).fetchone()
            if existing is not None:
                if (
                    existing["command_sha256"] != command_sha256
                    or bytes(existing["raw_bytes"]) != raw_bytes
                ):
                    raise StateConflict("COMMAND_ID_REUSED_WITH_DIFFERENT_BYTES")
                return dict(existing)
            db.execute(
                "INSERT INTO commands_v4(request_id, command_sha256, raw_bytes, "
                "instance_process_key, plugin_nonce, job_id, step_id, broker_id, epoch, "
                "permit_id, policy_hash, document_id, document_generation, state, "
                "version_counter, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'issued',0,?,?)",
                (
                    request_id,
                    command_sha256,
                    raw_bytes,
                    instance_process_key,
                    plugin_nonce,
                    job_id,
                    step_id,
                    broker_id,
                    epoch,
                    permit_id,
                    policy_hash,
                    document_id,
                    document_generation,
                    now,
                    now,
                ),
            )
            db.execute(
                "INSERT INTO permits_v4(permit_id, request_id, command_sha256, "
                "physical_instance_key, broker_id, epoch, job_id, step_id, "
                "document_generation, grant_hash, expires_at, "
                "state) VALUES(?,?,?,?,?,?,?,?,?,?,?,'issued')",
                (
                    permit_id,
                    request_id,
                    command_sha256,
                    instance_process_key,
                    broker_id,
                    epoch,
                    job_id,
                    step_id,
                    document_generation,
                    policy_hash,
                    expires_at,
                ),
            )
            self._event(
                db,
                request_id,
                "issued",
                {"permit_id": permit_id, "job_id": job_id, "step_id": step_id, "epoch": epoch},
            )
        return self.command(request_id)

    def command(self, request_id: str) -> dict[str, Any] | None:
        strict_uuid(request_id)
        with self.database.connection() as db:
            row = db.execute(
                "SELECT * FROM commands_v4 WHERE request_id=?", (request_id,)
            ).fetchone()
        return self._command(row)

    def permit(self, request_id: str) -> dict[str, Any] | None:
        strict_uuid(request_id)
        with self.database.connection() as db:
            row = db.execute(
                "SELECT * FROM permits_v4 WHERE request_id=?", (request_id,)
            ).fetchone()
        return dict(row) if row is not None else None

    def receipt(self, request_id: str) -> dict[str, Any] | None:
        strict_uuid(request_id)
        with self.database.connection() as db:
            row = db.execute(
                "SELECT * FROM receipts_v4 WHERE request_id=?", (request_id,)
            ).fetchone()
        if row is None:
            return None
        payload = dict(row)
        payload["receipt"] = json.loads(row["receipt_json"])
        return payload

    def issued_commands(
        self, *, instance_process_key: str, limit: int = 128
    ) -> list[dict[str, Any]]:
        """Eligible issued commands in issue order (M02 D-M02.5, RW-018).

        The kernel used to take the first 128 file names it saw and sort them, so a directory full
        of completed commands could starve a newly issued one behind the scan bound. Issued rows
        are ordered by the database that issued them, and a terminal command is not issued at all,
        so it can neither be replayed nor crowd out a pending request.
        """
        if int(limit) < 1:
            raise ValueError("QUEUE_LIMIT_INVALID")
        with self.database.connection() as db:
            rows = db.execute(
                "SELECT c.request_id, c.permit_id, c.created_at, c.updated_at, p.expires_at "
                "FROM commands_v4 c JOIN permits_v4 p ON p.permit_id=c.permit_id "
                "WHERE c.instance_process_key=? AND c.state='issued' "
                "ORDER BY c.created_at ASC, c.rowid ASC LIMIT ?",
                (str(instance_process_key), int(limit)),
            ).fetchall()
        return [dict(row) for row in rows]

    def events(self, request_id: str) -> list[dict[str, Any]]:
        strict_uuid(request_id)
        with self.database.connection() as db:
            rows = db.execute(
                "SELECT seq, at, kind, detail_json FROM execution_events_v4 "
                "WHERE request_id=? ORDER BY seq",
                (request_id,),
            ).fetchall()
        return [
            {
                "seq": row["seq"],
                "at": row["at"],
                "kind": row["kind"],
                "detail": json.loads(row["detail_json"]) if row["detail_json"] else None,
            }
            for row in rows
        ]

    # -- kernel side ------------------------------------------------------------
    def enter_native(
        self,
        *,
        request_id: str,
        command_sha256: str,
        permit_id: str,
        instance_process_key: str,
        plugin_nonce: str,
        broker_id: str,
        epoch: int,
        job_id: str,
        step_id: str,
        document_generation: int,
        grant_hash: str,
    ) -> dict[str, Any]:
        """Exact-binding CAS from issued to entered; a refusal never calls native (D026/D027)."""
        strict_uuid(request_id)
        strict_uuid(permit_id)
        now = self.clock()
        with self.database.transaction() as db:
            command = db.execute(
                "SELECT * FROM commands_v4 WHERE request_id=?", (request_id,)
            ).fetchone()
            if command is None:
                return {"entered": False, "reason_code": "COMMAND_NOT_FOUND"}
            if command["command_sha256"] != command_sha256:
                return {"entered": False, "reason_code": "COMMAND_HASH_MISMATCH"}
            if command["state"] in {"receipted", "revoked"}:
                return {"entered": False, "reason_code": "COMMAND_TERMINAL"}
            if command["state"] == "entering":
                return {"entered": False, "reason_code": "COMMAND_ALREADY_ENTERED"}
            permit = db.execute(
                "SELECT * FROM permits_v4 WHERE request_id=?", (request_id,)
            ).fetchone()
            if permit is None or permit["permit_id"] != permit_id:
                return {"entered": False, "reason_code": "PERMIT_NOT_FOUND"}
            expected = {
                "command_sha256": command_sha256,
                "physical_instance_key": instance_process_key,
                "broker_id": broker_id,
                "epoch": epoch,
                "job_id": job_id,
                "step_id": step_id,
                "document_generation": document_generation,
                "grant_hash": grant_hash,
            }
            if any(permit[field] != value for field, value in expected.items()):
                return {"entered": False, "reason_code": "PERMIT_SCOPE_MISMATCH"}
            if permit["state"] == "revoked":
                return {"entered": False, "reason_code": "PERMIT_REVOKED"}
            if permit["state"] == "entered":
                return {"entered": False, "reason_code": "PERMIT_ALREADY_ENTERED"}
            if float(permit["expires_at"]) <= now:
                db.execute("UPDATE permits_v4 SET state='revoked' WHERE permit_id=?", (permit_id,))
                self._event(db, request_id, "permit_expired", {"permit_id": permit_id})
                return {"entered": False, "reason_code": "PERMIT_EXPIRED"}
            db.execute(
                "UPDATE permits_v4 SET state='entered', entered_at=? WHERE permit_id=? "
                "AND state='issued'",
                (now, permit_id),
            )
            updated = db.execute(
                "UPDATE commands_v4 SET state='entering', version_counter="
                "version_counter+1, updated_at=? WHERE request_id=? "
                "AND state='issued'",
                (now, request_id),
            )
            if updated.rowcount != 1:
                raise StateConflict("ENTRY_CAS_LOST")
            self._event(
                db,
                request_id,
                "entered",
                {"permit_id": permit_id, "epoch": epoch, "plugin_nonce": plugin_nonce},
            )
        return {"entered": True, "reason_code": None, "entered_at": now}

    def revoke_issued(self, request_id: str, *, reason_code: str) -> dict[str, Any]:
        """Queued-not-started cancellation: revoke only a permit that was never entered."""
        strict_uuid(request_id)
        with self.database.transaction() as db:
            permit = db.execute(
                "SELECT * FROM permits_v4 WHERE request_id=?", (request_id,)
            ).fetchone()
            if permit is None:
                return {"revoked": False, "reason_code": "PERMIT_NOT_FOUND"}
            if permit["state"] == "entered":
                return {"revoked": False, "reason_code": "PERMIT_ALREADY_ENTERED"}
            if permit["state"] == "revoked":
                return {"revoked": True, "reason_code": "PERMIT_ALREADY_REVOKED"}
            db.execute(
                "UPDATE permits_v4 SET state='revoked' WHERE permit_id=? AND state='issued'",
                (permit["permit_id"],),
            )
            db.execute(
                "UPDATE commands_v4 SET state='revoked', updated_at=? WHERE request_id=? "
                "AND state='issued'",
                (self.clock(), request_id),
            )
            self._event(db, request_id, "permit_revoked", {"reason_code": reason_code})
        return {"revoked": True, "reason_code": None}

    def mark_unknown(self, request_id: str, *, reason_code: str) -> dict[str, Any]:
        """Record delivery uncertainty without spending the entry right (04.C.6).

        A client timeout is not a native failure and not an entry: the permit stays claimable and
        the command stays 'issued' until the kernel enters or the permit is revoked. Only a command
        that already committed entry can become 'unknown'.
        """
        strict_uuid(request_id)
        with self.database.transaction() as db:
            db.execute(
                "UPDATE commands_v4 SET state='unknown', updated_at=? WHERE request_id=? "
                "AND state='entering'",
                (self.clock(), request_id),
            )
            self._event(db, request_id, "unknown", {"reason_code": reason_code})
        return self.command(request_id)

    def finalize_receipt(self, receipt: Mapping[str, Any], *, receipt_hash: str) -> dict[str, Any]:
        """First terminal receipt wins; conflicting bytes are recorded, never overwritten."""
        request_id = strict_uuid(str(receipt["request_id"]))
        encoded = json.dumps(dict(receipt), sort_keys=True, ensure_ascii=False)
        now = self.clock()
        with self.database.transaction() as db:
            existing = db.execute(
                "SELECT * FROM receipts_v4 WHERE request_id=?", (request_id,)
            ).fetchone()
            if existing is not None:
                if existing["receipt_hash"] == receipt_hash and existing["receipt_json"] == encoded:
                    return {"state": "existing", "receipt": json.loads(existing["receipt_json"])}
                # The audit record is the point of this branch, so it is committed before the
                # caller is told about the conflict (M02 D-M02.4, RW-017). Raising inside the same
                # transaction used to roll the conflicting flag and its event back.
                db.execute("UPDATE receipts_v4 SET conflicting=1 WHERE request_id=?", (request_id,))
                self._event(
                    db,
                    request_id,
                    "conflicting_terminal",
                    {"existing": existing["receipt_hash"], "incoming": receipt_hash},
                )
                conflict = StateConflict("CONFLICTING_TERMINAL")
            else:
                conflict = None
                db.execute(
                    "INSERT INTO receipts_v4(request_id, command_sha256, receipt_hash, "
                    "receipt_json, native_entry_state, transport_state, api_outcome, "
                    "effect_state, written_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        request_id,
                        receipt["command_sha256"],
                        receipt_hash,
                        encoded,
                        receipt["native_entry_state"],
                        receipt["transport_state"],
                        receipt["api_outcome"],
                        receipt["effect_state"],
                        now,
                    ),
                )
                db.execute(
                    "UPDATE commands_v4 SET state='receipted', receipt_hash=?, "
                    "native_return_kind=?, updated_at=? WHERE request_id=?",
                    (receipt_hash, receipt.get("return_kind"), now, request_id),
                )
                self._event(
                    db,
                    request_id,
                    "receipt",
                    {
                        "receipt_hash": receipt_hash,
                        "api_outcome": receipt["api_outcome"],
                        "effect_state": receipt["effect_state"],
                    },
                )
        if conflict is not None:
            # The committed flag survives; the caller still gets the structured error.
            raise conflict
        return {"state": "recorded", "receipt": dict(receipt)}
