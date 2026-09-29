"""Instance-bound checkpoint transactions; process restart never resumes a writer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .atomic import atomic_write_json, read_json
from .scene.snapshots import snapshot_hash
from .shared.codec import sign, verify
from .shared.protocol import strict_uuid


class NativeTransactions:
    def __init__(self, bridge):
        self.bridge = bridge
        self.active: dict[str, dict[str, Any]] = {}

    def _path(self, identifier: str) -> Path:
        return self.bridge.root / "transactions-v3" / (strict_uuid(identifier) + ".json")

    def _save(self, record):
        body = {k: v for k, v in record.items() if k != "signature"}
        body["signature"] = sign(body, self.bridge.secret)
        atomic_write_json(self._path(record["id"]), body)

    def get(self, identifier: str):
        record = read_json(self._path(identifier))
        if not record or not verify(record, self.bridge.secret):
            raise ValueError("TRANSACTION_SIGNATURE_INVALID")
        return record

    def owner(self, instance):
        record = self.active.get(instance.key)
        return record["owner_token"] if record else None

    def begin(self, pid: int | None):
        session = self.bridge.session(pid)
        if session.instance.key in self.active:
            raise ValueError("INSTANCE_TRANSACTION_ACTIVE")
        owner = session.coordinator.claim_instance(
            session.instance, self.bridge.session_id, lease_seconds=3600
        )
        record = {
            "id": session.new_id(),
            "status": "preparing",
            "instance": session.instance.to_dict(),
            "session_id": self.bridge.session_id,
            "document_id": session.document_id,
            "owner_token": owner,
            "checkpoint": None,
        }
        self.active[session.instance.key] = record
        self._save(record)
        try:
            before = session.inspect().value
            record["document_id"] = session.document_id
            checkpoint = session.checkpoint(record)
            record.update(checkpoint=checkpoint, snapshot=before, observed_after=before)
            if not checkpoint["valid"]:
                raise ValueError("CHECKPOINT_INVALID")
            record["status"] = "active"
            self._save(record)
            return {
                "status": "ok",
                "result": {key: value for key, value in record.items() if key != "owner_token"},
            }
        except Exception:
            record["status"] = "recovery_required"
            self._save(record)
            self.active.pop(session.instance.key, None)
            # Only coordinator-known settled requests allow this release.
            session.coordinator.release_instance(session.instance, owner)
            raise

    def advance(self, session):
        record = self.active.get(session.instance.key)
        if record:
            record["observed_after"] = session.inspect().value
            self._save(record)

    def _current(self, identifier):
        record = self.get(identifier)
        if record["status"] != "active" or record["session_id"] != self.bridge.session_id:
            raise ValueError("TRANSACTION_REQUIRES_RECOVERY")
        session = self.bridge.session(record["instance"]["pid"])
        if (
            session.instance.to_dict() != record["instance"]
            or session.document_id != record["document_id"]
        ):
            raise ValueError("TRANSACTION_OWNER_MISMATCH")
        if self.owner(session.instance) != record["owner_token"]:
            raise ValueError("TRANSACTION_REQUIRES_RECOVERY")
        observed = session.inspect()
        if snapshot_hash(observed.value) != snapshot_hash(record["observed_after"]):
            raise ValueError("MANUAL_EDIT_CONFLICT")
        return session, record

    def commit(self, identifier):
        session, record = self._current(identifier)
        session.coordinator.release_instance(session.instance, record["owner_token"])
        self.active.pop(session.instance.key)
        record["status"] = "committed"
        self._save(record)
        return {
            "status": "ok",
            "transaction_id": identifier,
            "checkpoint_retained": True,
            "file_saved_by_commit": False,
        }

    def rollback(self, identifier, pid: int | None = None):
        session, record = self._current(identifier)
        if pid is not None and pid != session.instance.pid:
            raise ValueError("TRANSACTION_OWNER_MISMATCH")
        if not self.bridge.allow_local_restore:
            raise ValueError("LOCAL_RESTORE_POLICY_REQUIRED")
        restored = session.restore(record["checkpoint"])
        after = session.inspect().value
        if restored.get('fabric_catalog') is not None:
            from .scene.restoration import compare_restored_snapshot

            record['restore_comparison'] = compare_restored_snapshot(
                record['snapshot'],
                after,
                {int(key): value for key, value in restored['fabric_catalog']['index_map'].items()},
            )
            record['restore_comparison']['pattern_index_map'] = {
                str(key): value
                for key, value in record['restore_comparison']['pattern_index_map'].items()
            }
            matched = record['restore_comparison']['matches']
        else:
            matched = snapshot_hash(after) == snapshot_hash(record['snapshot'])
        record['restore'] = restored
        record['restore_observed_after'] = after
        if not restored["valid"] or not matched:
            record["status"] = "recovery_required"
            self._save(record)
            raise ValueError("RESTORE_TARGET_MISMATCH")
        session.coordinator.release_instance(session.instance, record["owner_token"])
        self.active.pop(session.instance.key)
        record["status"] = "rolled_back"
        record["restore"] = restored
        self._save(record)
        return {
            "status": "ok",
            "transaction_id": identifier,
            "restored": True,
            "external_effects_reverted": False,
        }
