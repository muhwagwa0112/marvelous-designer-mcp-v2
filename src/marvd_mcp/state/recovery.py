"""Read-only recovery/migration inventories. No native, replay, cleanup or migration."""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from ..shared.codec import loads
from ..shared.protocol import validate_marker, validate_receipt
from .coordinator import InstanceCoordinator


def _fingerprint(path: Path, max_bytes: int) -> dict[str, Any]:
    before = path.stat()
    if before.st_size > max_bytes:
        raise ValueError("Inventory input exceeds size limit")
    digest = hashlib.sha256()
    count = 0
    with path.open("rb") as stream:
        while block := stream.read(min(65536, max_bytes + 1 - count)):
            count += len(block)
            if count > max_bytes:
                raise ValueError("Inventory input grew past size limit")
            digest.update(block)
    after = path.stat()
    return {"path": str(path), "sha256": digest.hexdigest(), "bytes": count,
            "stable_during_read": (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)}


def legacy_inventory(*, json_paths: Iterable[Path] = (), callback_db: Path | None = None,
                     max_bytes: int = 64 * 1024 * 1024,
                     max_records: int = 10000) -> dict[str, Any]:
    """Hash legacy sources and expose IDs/states only; never copy secret payloads.

    These are source hashes, NOT backup receipts. Before a future migration, stop
    writers, make a consistent backup (including WAL), and hash that actual backup.
    No legacy state is converted to v3 executable/authorized/completed state.
    """
    if max_bytes < 1 or max_records < 1:
        raise ValueError("Positive inventory limits required")
    files, records = [], []

    def remember(source: Path, identifier: Any, state: Any) -> None:
        if len(records) >= max_records:
            raise ValueError("Inventory record limit exceeded")
        # Original strings can be sensitive/untrusted; expose only UUID IDs and known states.
        from ..shared.protocol import strict_uuid
        try:
            identifier = strict_uuid(identifier)
        except ValueError:
            identifier = None
        safe_states = {"prepared", "submitting", "submitted", "unknown", "unknown_outcome",
                       "running", "queued", "active", "waiting_external", "cancel_requested",
                       "completed", "failed", "cancelled", "rejected", "committed", "rolled_back"}
        original = state if isinstance(state, str) and state in safe_states else "unrecognized"
        records.append({"source": str(source), "legacy_id": identifier, "legacy_state": original,
                        "recovery_state": "legacy_recovery_required",
                        "replay_allowed": False})

    for candidate in json_paths:
        path = Path(candidate).resolve(strict=True)
        fingerprint = _fingerprint(path, max_bytes)
        with path.open("rb") as stream:
            data = stream.read(min(max_bytes, 4 * 1024 * 1024) + 1)
        value = loads(data)
        if isinstance(value, dict) and ("status" in value or "state" in value):
            remember(path, value.get("id"), value.get("state", value.get("status")))
        elif isinstance(value, dict):
            for identifier, record in value.items():
                if isinstance(record, dict):
                    remember(path, record.get("id", identifier), record.get("state", record.get("status")))
        elif isinstance(value, list):
            for record in value:
                if isinstance(record, dict):
                    remember(path, record.get("id"), record.get("state", record.get("status")))
        else:
            raise ValueError("Unsupported legacy JSON inventory")
        after = _fingerprint(path, max_bytes)
        fingerprint["stable_during_read"] &= fingerprint["sha256"] == after["sha256"]
        files.append(fingerprint)

    if callback_db is not None:
        path = Path(callback_db).resolve(strict=True)
        before = [_fingerprint(item, max_bytes) for item in (path, Path(str(path) + "-wal")) if item.exists()]
        # mode=ro forbids SQL writes. SQLite may coordinate its existing WAL/SHM locks;
        # it is deliberately not immutable=1, which silently ignores live WAL records.
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)
        try:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            for identifier, state in db.execute(
                "SELECT id,state FROM callback_actions ORDER BY id LIMIT ?", (max_records + 1,)
            ):
                remember(path, identifier, state)
        finally:
            db.close()
        for fingerprint in before:
            candidate = Path(fingerprint["path"])
            fingerprint["stable_during_read"] &= candidate.exists() and (
                _fingerprint(candidate, max_bytes)["sha256"] == fingerprint["sha256"]
            )
        files.extend(before)
        wal = Path(str(path) + "-wal")
        if wal.exists() and not any(item["path"] == str(wal) for item in before):
            files.append({**_fingerprint(wal, max_bytes), "stable_during_read": False})
    return {"schema_version": 1, "mode": "inventory_only", "files": files, "records": records,
            "backup_verified": False, "migration_applied": False, "replay_allowed": False}


def recovery_inventory(coordinator: InstanceCoordinator, paths, *, secret: bytes) -> dict[str, Any]:
    """Inspect evidence without creating directories or changing DB/files/ownership."""
    from ..ipc_v3 import _read

    inventory = coordinator.inventory()
    observations = []
    for entry in inventory["requests"]:
        if entry["instance_key"] != paths.instance.key:
            continue
        row = coordinator.get_request(entry["id"])
        request = row["payload"]
        observation = {"request_id": entry["id"], "journal_state": entry["state"],
                       "replay_allowed": False, "evidence": []}
        for area, suffix in (("inbox", ".json"), ("processing", ".json"),
                             ("markers", ".claimed.json"), ("markers", ".native_started.json"),
                             ("responses", ".json")):
            path = paths.file(area, entry["id"], suffix)
            if not path.exists():
                continue
            valid = None
            if area in {"markers", "responses"}:
                try:
                    value = _read(path)
                    if area == "markers":
                        marker = validate_marker(value, request, secret)
                        valid = suffix == "." + marker["stage"] + ".json"
                    else:
                        validate_receipt(value, request, secret)
                        valid = True
                except (ValueError, TypeError, OSError):
                    valid = False
            observation["evidence"].append({"area": area, "file": path.name,
                                               "authenticated_correlated": valid})
        observations.append(observation)
    return {"mode": "observation_only", "writers": inventory["writers"],
            "requests": observations, "replay_allowed": False}
