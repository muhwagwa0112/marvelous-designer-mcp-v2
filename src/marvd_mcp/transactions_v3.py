"""Instance-bound checkpoint transactions; process restart never resumes a writer."""

from __future__ import annotations

import os
import time
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .atomic import atomic_write_json, read_json
from .lock import InterProcessLock
from .scene.snapshots import snapshot_hash
from .shared.bootstrap import bootstrap_probe, observe_process_identity
from .shared.codec import digest, loads, sign, verify
from .shared.protocol import InstanceIdentity, sha256, strict_uuid, timestamp
from .state.coordinator import InstanceCoordinator
from .state.db import StateConflict, StateDatabase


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
        if not isinstance(record, dict) or not verify(record, self.bridge.secret):
            raise ValueError("TRANSACTION_SIGNATURE_INVALID")
        if record.get("id") != identifier:
            raise ValueError("TRANSACTION_ID_MISMATCH")
        return record

    def owner(self, instance):
        record = self.active.get(instance.key)
        return record["owner_token"] if record else None

    def close(self) -> None:
        """Release only settled ownership on normal client shutdown; never commit or restore."""
        coordinator = InstanceCoordinator(self.bridge.database) if self.active else None
        for key, record in list(self.active.items()):
            record["status"] = "interrupted"
            self._save(record)
            try:
                coordinator.release_instance(
                    InstanceIdentity.from_mapping(record["instance"]),
                    record["owner_token"],
                )
            except (StateConflict, LookupError):
                record["status"] = "recovery_required"
                self._save(record)
            self.active.pop(key, None)

    def begin(self, pid: int | None):
        owner_process = observe_process_identity(os.getpid())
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
            "owner_process": owner_process,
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
            # Checkpoint save-as can advance the managed path. Recovery must be
            # bound to the resulting observed document, not the pre-save path.
            record["observed_after"] = session.inspect().value
            self._remember_session(record, session)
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
            self._remember_session(record, session)
            self._save(record)

    @staticmethod
    def _remember_session(record, session):
        record["document_id"] = session.document_id
        record["recovery_context"] = {
            "document_id": session.document_id,
            "document_generation": session.document_generation,
            "document_bound": session.document_bound,
            "topology_epoch": session.topology_epoch,
            "original_path": session.original_path,
            "active_path": record["observed_after"]["document_observation"]["active_path"],
            "path_observed": session._path_observed,
            "fabric_epochs": {str(key): value for key, value in session._fabric_epochs.items()},
            "fabric_catalog": {str(key): value for key, value in session._fabric_catalog.items()},
            "legacy_save_aliases": {
                key: list(value) for key, value in session._legacy_save_aliases.items()
            },
        }

    @staticmethod
    def _creator_exit(record):
        """Prove death from a kernel handle; access errors are never death proof."""
        owner = record.get("owner_process")
        if not isinstance(owner, dict):
            raise ValueError(
                "TRANSACTION_CREATOR_IDENTITY_MISSING: legacy transaction cannot be recovered"
            )
        pid = owner.get("pid")
        if type(pid) is not int or not 0 < pid < 2**32:
            raise ValueError("TRANSACTION_CREATOR_IDENTITY_INVALID")
        timestamp(owner.get("process_created_at"))
        sha256(owner.get("executable_identity"))
        if os.name != "nt":
            raise ValueError("TRANSACTION_CREATOR_STATE_UNKNOWN: Windows kernel identity required")
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
            ctypes.POINTER(wintypes.FILETIME)
        ] * 4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        handle = kernel.OpenProcess(0x1000 | 0x00100000, False, pid)
        if not handle:
            error = ctypes.get_last_error()
            if error in {87, 1168}:
                return {"exited": True, "reason": "process_absent", "pid": pid}
            raise ValueError(f"TRANSACTION_CREATOR_STATE_UNKNOWN: winerror={error}")
        try:
            creation, exited, kernel_time, user_time = [wintypes.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(exited),
                ctypes.byref(kernel_time),
                ctypes.byref(user_time),
            ):
                raise ValueError("TRANSACTION_CREATOR_STATE_UNKNOWN")
            ticks = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
            created = datetime(1601, 1, 1, tzinfo=UTC) + timedelta(microseconds=ticks // 10)
            if timestamp(created.isoformat()) != timestamp(owner["process_created_at"]):
                return {"exited": True, "reason": "pid_reused", "pid": pid}
            state = kernel.WaitForSingleObject(handle, 0)
            if state == 0:
                return {"exited": True, "reason": "process_exited", "pid": pid}
            if state == 0x102:
                raise ValueError("TRANSACTION_CREATOR_STILL_RUNNING")
            raise ValueError("TRANSACTION_CREATOR_STATE_UNKNOWN")
        finally:
            kernel.CloseHandle(handle)

    def _recovery_state(self, record):
        death = self._creator_exit(record)
        if record.get("status") not in {
            "active",
            "preparing",
            "interrupted",
            "recovery_required",
            "recovering",
        }:
            raise ValueError("TRANSACTION_RECOVERY_NOT_REQUIRED")
        instance = InstanceIdentity.from_mapping(record["instance"])
        if instance.key in self.active:
            raise ValueError("INSTANCE_TRANSACTION_ACTIVE")
        deployment = self.bridge.deployment
        receipt = bootstrap_probe(
            deployment["sidecar_path"],
            pid=instance.pid,
            wrapper_path=deployment["wrapper_path"],
            bundle_id=deployment["bundle_id"],
            expected_instance=instance.to_dict(),
            expected_wrapper_sha256=deployment["wrapper_sha256"],
        )
        # Do not touch bridge.database: constructing a writable accessor may
        # initialize/migrate it. Inspection must not provision or release state.
        database = StateDatabase(
            self.bridge.root / "state-v3.sqlite3", clock=time.time, read_only=True
        )
        with database.connection() as db:
            db.execute("BEGIN")
            writer = db.execute(
                "SELECT * FROM writers WHERE instance_key=?", (instance.key,)
            ).fetchone()
            unsettled = db.execute(
                "SELECT id,state FROM requests WHERE instance_key=? AND state NOT IN "
                "('responded','cancelled')",
                (instance.key,),
            ).fetchall()
        if unsettled:
            raise StateConflict("RECOVERY_REQUIRED: inflight or unknown effects remain")
        if writer is not None and (
            writer["owner_token"] != record["owner_token"]
            or writer["session_id"] != record["session_id"]
            or loads(bytes(writer["identity"])) != record["instance"]
        ):
            raise StateConflict("TRANSACTION_RECOVERY_WRITER_MISMATCH")
        return instance, receipt, death, writer is not None

    def inspect_recovery(self, identifier: str) -> dict:
        """Read signed state/receipts only; never obtain a session or bootstrap MD."""
        record = self.get(identifier)
        try:
            _, _, death, writer_present = self._recovery_state(record)
        except (ValueError, RuntimeError, OSError, LookupError) as error:
            return {
                "status": "refused",
                "transaction_id": identifier,
                "reason_code": str(error),
                "replay_allowed": False,
            }
        return {
            "status": "ok",
            "transaction_id": identifier,
            "transaction_status": record["status"],
            "owner_process": record["owner_process"],
            "creator_exit": death,
            "instance": record["instance"],
            "writer_present": writer_present,
            "checkpoint": deepcopy(record.get("checkpoint")),
            "observed_after": deepcopy(record.get("observed_after")),
            "replay_allowed": False,
            "approval_required": True,
        }

    def prepare_recovery(self, identifier: str, action: str) -> dict:
        """Seal a read-only proposal. This is not approval to release a writer."""
        if action not in {"commit", "rollback"}:
            raise ValueError("TRANSACTION_RECOVERY_ACTION_INVALID")
        record = self.get(identifier)
        self._recovery_state(record)
        if not record.get("observed_after") or not record.get("recovery_context"):
            raise ValueError("TRANSACTION_RECOVERY_OBSERVATION_MISSING")
        if action == "rollback":
            if record.get("restore_attempted") or record.get("restore") is not None:
                raise ValueError("TRANSACTION_RESTORE_ALREADY_ATTEMPTED: mutation replay refused")
            if (
                not (record.get("checkpoint") or {}).get("valid")
                or not record.get("observed_after")
                or not record.get("recovery_context")
            ):
                raise ValueError("TRANSACTION_RECOVERY_OBSERVATION_MISSING")
        proposal = {
            "transaction_id": identifier,
            "action": action,
            "record_sha256": digest(record),
            "recovery_session_id": self.bridge.session_id,
            "expires_at": time.time() + 300,
        }
        return {**proposal, "signature": sign(proposal, self.bridge.secret)}

    def _recovery_session(self, record, instance, receipt):
        from .native_runtime import NativeSession

        # Use the authenticated existing receipt, never session()'s bootstrap fallback.
        session = NativeSession(self.bridge, instance, receipt)
        context = record.get("recovery_context")
        if not context or not record.get("observed_after"):
            raise ValueError("TRANSACTION_RECOVERY_OBSERVATION_MISSING")
        scene = session.read("scene_info")
        if "project_path" not in scene or scene["project_path"] != context["active_path"]:
            raise ValueError("DOCUMENT_TARGET_STALE")
        # Rehydrate only signed managed identity, never scene contents. Native
        # observation still has to match every comparable field before restore.
        for name in (
            "document_id",
            "document_generation",
            "document_bound",
            "topology_epoch",
            "original_path",
        ):
            setattr(session, name, context[name])
        session._active_path, session._path_observed = (
            context["active_path"],
            context["path_observed"],
        )
        session._fabric_epochs = {
            int(key): value for key, value in context["fabric_epochs"].items()
        }
        session._fabric_catalog = {
            int(key): value for key, value in context["fabric_catalog"].items()
        }
        session._legacy_save_aliases = {
            key: tuple(value) for key, value in context["legacy_save_aliases"].items()
        }
        observed = session.inspect().value
        if (
            session.document_id != record["document_id"]
            or session.document_generation != context["document_generation"]
            or observed["document_observation"]["active_path"] != context["active_path"]
            or snapshot_hash(observed) != snapshot_hash(record["observed_after"])
        ):
            raise ValueError("MANUAL_EDIT_CONFLICT")
        self.bridge._sessions[instance.pid] = session
        return session

    def apply_recovery(
        self, identifier: str, preparation: dict, *, recovery_acknowledgement: str
    ) -> dict:
        """Trusted Engine adapter only: acknowledgement must come from its approval guard.

        Caller wire arguments must never be forwarded as recovery_acknowledgement.
        This method creates neither approval files nor restore grants.
        """
        strict_uuid(recovery_acknowledgement)
        if not isinstance(preparation, dict) or not verify(preparation, self.bridge.secret):
            raise ValueError("TRANSACTION_RECOVERY_PREPARATION_INVALID")
        if (
            preparation.get("transaction_id") != identifier
            or preparation.get("recovery_session_id") != self.bridge.session_id
            or preparation.get("action") not in {"commit", "rollback"}
            or not time.time() < preparation.get("expires_at", 0)
        ):
            raise ValueError("TRANSACTION_RECOVERY_PREPARATION_STALE")
        with InterProcessLock(
            "recovery-" + strict_uuid(identifier), directory=self._path(identifier).parent
        ):
            record = self.get(identifier)
            if digest(record) != preparation["record_sha256"]:
                raise ValueError("TRANSACTION_RECOVERY_PREPARATION_STALE")
            instance, receipt, death, writer_present = self._recovery_state(record)
            action = preparation["action"]
            if action == "rollback" and not self.bridge.allow_local_restore:
                raise ValueError("LOCAL_RESTORE_POLICY_REQUIRED")
            if action == "rollback" and (
                record.get("restore_attempted") or record.get("restore") is not None
            ):
                raise ValueError("TRANSACTION_RESTORE_ALREADY_ATTEMPTED: mutation replay refused")
            owner_process = observe_process_identity(os.getpid())
            coordinator = InstanceCoordinator(self.bridge.database)
            if writer_present:
                coordinator.release_instance(
                    instance,
                    record["owner_token"],
                    recovery_acknowledgement=recovery_acknowledgement,
                )
            owner = coordinator.claim_instance(instance, self.bridge.session_id, lease_seconds=3600)
            # Keep the original signed result/checkpoint in full; no native
            # request is cancelled, reconciled, or replayed by recovery.
            record.setdefault("recovery_origin", deepcopy(record))
            record.update(
                owner_token=owner,
                owner_process=owner_process,
                session_id=self.bridge.session_id,
                status="recovering",
            )
            record.setdefault("recovery_attempts", []).append(
                {
                    "action": action,
                    "approval_id": recovery_acknowledgement,
                    "creator_exit": death,
                    "owner_process": owner_process,
                    "session_id": self.bridge.session_id,
                }
            )
            self.active[instance.key] = record
            try:
                self._save(record)
                session = self._recovery_session(record, instance, receipt)
                if action == "commit":
                    coordinator.release_instance(instance, owner)
                    self.active.pop(instance.key)
                    record["status"] = "committed"
                    self._save(record)
                    return {
                        "status": "ok",
                        "transaction_id": identifier,
                        "recovered": True,
                        "checkpoint_retained": True,
                        "file_saved_by_commit": False,
                    }
                result = self._rollback_owned(session, record)
                return {**result, "recovered": True}
            except Exception:
                # Retain ownership on failure. Only the coordinator may release
                # it on a subsequent explicit recovery after this client exits.
                self.active.pop(instance.key, None)
                if record["status"] not in {"committed", "rolled_back"}:
                    record["status"] = "recovery_required"
                self._save(record)
                raise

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
        self.active[session.instance.key] = record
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
        return self._rollback_owned(session, record)

    def _rollback_owned(self, session, record):
        identifier = record["id"]
        if record.get("restore_attempted") or record.get("restore") is not None:
            raise ValueError("TRANSACTION_RESTORE_ALREADY_ATTEMPTED: mutation replay refused")
        record["restore_attempted"] = True
        self._save(record)
        restored = session.restore(record["checkpoint"])
        record["restore"] = restored
        self._save(record)
        after = session.inspect().value
        record["restore_observed_after"] = after
        self._save(record)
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
