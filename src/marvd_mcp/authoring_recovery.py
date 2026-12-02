"""Client-local durable intent locator. A missing response never authorizes replay."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from .atomic import atomic_write_bytes
from .shared.codec import canonical_bytes, loads


class SubmissionRecovery:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()

    def path(self, intent_id):
        if str(uuid.UUID(intent_id)) != intent_id:
            raise ValueError("RECOVERY_INTENT_UUID_REQUIRED")
        return self.directory / (intent_id + ".json")

    def prepare(self, *, intent_id, payload_sha256, tool, arguments, backend):
        path = self.path(intent_id)
        if (
            backend.get("backend") != "broker"
            or not backend.get("state_root_id")
            or not Path(backend.get("state_root", "")).is_absolute()
        ):
            raise ValueError("CANONICAL_AUTHORING_BACKEND_REQUIRED")
        record = {
            "version": 1,
            "intent_id": intent_id,
            "payload_sha256": payload_sha256,
            "tool": tool,
            "arguments": arguments,
            "backend": "broker",
            "state_root": str(Path(backend["state_root"]).resolve()),
            "state_root_id": backend["state_root_id"],
            "submission_state": "prepared",
        }
        content = canonical_bytes(record)
        self.directory.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
        except FileExistsError:
            existing = self.load(intent_id)
            if any(
                existing.get(key) != record[key]
                for key in ("payload_sha256", "tool", "state_root", "state_root_id")
            ):
                raise ValueError("RECOVERY_INTENT_PAYLOAD_CONFLICT") from None
            return existing, False
        return record, True

    def load(self, intent_id):
        record = loads(self.path(intent_id).read_bytes())
        if (
            type(record) is not dict
            or record.get("intent_id") != intent_id
            or record.get("version") != 1
        ):
            raise ValueError("RECOVERY_RECORD_INVALID")
        return record

    def save(self, record, **changes):
        updated = {**record, **changes}
        for field in (
            "intent_id",
            "payload_sha256",
            "tool",
            "arguments",
            "state_root",
            "state_root_id",
        ):
            if updated.get(field) != record.get(field):
                raise ValueError("RECOVERY_IDENTITY_IMMUTABLE")
        atomic_write_bytes(self.path(record["intent_id"]), canonical_bytes(updated))
        return updated
