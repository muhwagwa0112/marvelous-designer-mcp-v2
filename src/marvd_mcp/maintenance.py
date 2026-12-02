"""Bounded retention for the authoring runtime's state root.

Every dispatched call leaves a response file and a signed request-history file, every crash
of MD can leave a claimed request in processing/, and every MD start leaves a pump file.
Nothing removed them, so a few days of authoring produced tens of thousands of files that
each queue scan, antivirus pass and backup had to walk. prune_state() runs once when an
authoring server starts (background thread) and only touches records that can no longer
matter:

* responses/ and transport_requests/ older than `max_age_days` whose request is not in an
  active queue (requests/, processing/, transport_pending/);
* queue files (requests/, processing/) whose target MD process is gone (dead PID, or a PID
  reused by another process) and whose deadline has passed: moved to failed/stale/ so the
  evidence stays inspectable while the queue scan stops reading them on every call;
* pump files of MD processes that no longer exist.

Automatic checkpoints have their own retention (Engine._prune_automatic_checkpoints).
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_MAX_AGE_DAYS = 3.0


@dataclass(frozen=True)
class RecoveryProtections:
    request_ids: frozenset[str] = frozenset()
    checkpoint_paths: frozenset[Path] = frozenset()


def broker_recovery_protections(runtime_root: Path) -> RecoveryProtections | None:
    """Read the canonical journal without creating/migrating a database.

    None means recovery references could not be established: callers must skip
    deletion. Unknown is protected even when the public job state is terminal.
    """
    from .broker.store import AUTHORING_SCHEMA_VERSION, broker_root

    maximum = 10_000
    requests, checkpoints = set(), set()
    nodes = 0
    try:
        runtime_root = Path(runtime_root).resolve()
        runtime_key = os.path.normcase(str(runtime_root))
        database = broker_root().resolve() / "jobs.sqlite3"
        try:
            database.stat()
        except FileNotFoundError:
            return RecoveryProtections()

        def references(value, depth=0):
            nonlocal nodes
            nodes += 1
            if nodes > 250_000 or depth > 40:
                raise ValueError("RECOVERY_REFERENCE_LIMIT")
            if isinstance(value, dict):
                for key, child in value.items():
                    if key in {"request_id", "native_request_id"} and isinstance(child, str):
                        requests.add(child)
                    references(child, depth + 1)
            elif isinstance(value, list):
                for child in value:
                    references(child, depth + 1)
            elif isinstance(value, str) and value.lower().endswith(".zprj"):
                path = Path(value)
                checkpoints.add((path if path.is_absolute() else runtime_root / path).resolve())

        with contextlib.closing(
            sqlite3.connect(
                database.as_uri() + "?mode=ro", uri=True, timeout=1.0, isolation_level=None
            )
        ) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            version = connection.execute(
                "SELECT value FROM meta WHERE key='authoring_schema_version'"
            ).fetchone()
            if version is None or version[0] > AUTHORING_SCHEMA_VERSION:
                raise ValueError("RECOVERY_SCHEMA_UNSUPPORTED")
            jobs = connection.execute(
                """
                SELECT j.id,j.request_json,j.result_json FROM jobs j
                WHERE j.kind LIKE 'authoring.%' AND (
                    j.state NOT IN ('completed','failed','cancelled') OR EXISTS (
                        SELECT 1 FROM authoring_attempts a
                        LEFT JOIN authoring_dispatches d ON d.attempt_id=a.id
                        WHERE (a.parent_job_id=j.id OR a.job_id=j.id) AND (
                            a.state NOT IN ('confirmed','failed','cancelled') OR d.state!='settled'
                        )
                    )
                ) LIMIT ?
            """,
                (maximum + 1,),
            ).fetchall()
            if len(jobs) > maximum:
                raise ValueError("RECOVERY_JOB_LIMIT")
            total = 0
            for row in jobs:
                request = json.loads(row["request_json"])
                if not isinstance(request, dict) or not isinstance(
                    request.get("runtime_root"), str
                ):
                    raise ValueError("RECOVERY_RUNTIME_IDENTITY_MISSING")
                if os.path.normcase(str(Path(request["runtime_root"]).resolve())) != runtime_key:
                    continue
                references(request)
                references(json.loads(row["result_json"]) if row["result_json"] else None)
                attempts = connection.execute(
                    'SELECT id,context_json FROM authoring_attempts WHERE parent_job_id=? OR'
                    ' job_id=? LIMIT ?',
                    (row["id"], row["id"], maximum + 1),
                ).fetchall()
                total += len(attempts)
                if total > maximum:
                    raise ValueError("RECOVERY_ATTEMPT_LIMIT")
                for attempt in attempts:
                    references(json.loads(attempt["context_json"]))
                    dispatches = connection.execute(
                        'SELECT request_id,envelope_json FROM authoring_dispatches WHERE '
                        'attempt_id=? LIMIT ?',
                        (attempt["id"], maximum + 1),
                    ).fetchall()
                    total += len(dispatches)
                    if total > maximum:
                        raise ValueError("RECOVERY_DISPATCH_LIMIT")
                    for dispatch in dispatches:
                        requests.add(dispatch["request_id"])
                        references(json.loads(dispatch["envelope_json"]))
        return RecoveryProtections(frozenset(requests), frozenset(checkpoints))
    except (OSError, sqlite3.Error, ValueError, TypeError, RecursionError):
        return None


def _process_alive(pid: Any, start_time: Any = None) -> bool:
    if type(pid) is not int or pid < 1:
        return False
    try:
        from .shared.pump_protocol import process_start_time

        current = process_start_time(pid)
    except (OSError, ValueError, RuntimeError, LookupError):
        return False
    if current is None:
        return False
    return start_time is None or current == start_time


def _deadline_passed(record: dict[str, Any], now: float) -> bool:
    raw = record.get("deadline_at")
    if not isinstance(raw, str):
        return True
    try:
        deadline = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return True
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=UTC)
    return deadline.timestamp() < now


def _read(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("rb") as stream:
            raw = stream.read(4 * 1024 * 1024 + 1)
        value = json.loads(raw)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def prune_state(
    root: Path,
    *,
    max_age_days: float | None = None,
    now: float | None = None,
) -> dict[str, int]:
    """Remove or quarantine records that no request can still need. Never raises."""
    root = Path(root)
    now = time.time() if now is None else now
    if max_age_days is None:
        with contextlib.suppress(ValueError):
            max_age_days = float(os.environ.get("MARVD_MCP_RETENTION_DAYS", DEFAULT_MAX_AGE_DAYS))
    if max_age_days is None or max_age_days <= 0:
        max_age_days = DEFAULT_MAX_AGE_DAYS
    cutoff = now - max_age_days * 86400
    counts = {"responses": 0, "history": 0, "stale_queue": 0, "pumps": 0}

    recovery = broker_recovery_protections(root)
    if recovery is None:
        return counts

    active: set[str] = set(recovery.request_ids)
    for name in ("requests", "processing", "transport_pending"):
        with contextlib.suppress(OSError):
            active.update(path.stem for path in (root / name).glob("*.json"))

    stale_dir = root / "failed" / "stale"
    for name in ("requests", "processing"):
        with contextlib.suppress(OSError):
            for path in list((root / name).glob("*.json")):
                if path.stem in recovery.request_ids:
                    continue
                record = _read(path)
                if record is None:
                    continue
                instance = record.get("target_instance") or {}
                if _process_alive(record.get("target_pid"), instance.get("process_start_time")):
                    continue
                if not _deadline_passed(record, now):
                    continue
                with contextlib.suppress(OSError):
                    stale_dir.mkdir(parents=True, exist_ok=True)
                    os.replace(path, stale_dir / f"{name}-{path.name}")
                    active.discard(path.stem)
                    counts["stale_queue"] += 1

    # Cheap steps first: a short-lived server may exit before the long sweep ends.
    with contextlib.suppress(OSError):
        for path in list((root / "pumps").glob("*.json")):
            stem = path.name.split(".", 1)[0]
            if not stem.isdigit():
                continue
            record = _read(path) or {}
            instance = record.get("instance") or {}
            if _process_alive(int(stem), instance.get("process_start_time")):
                continue
            with contextlib.suppress(OSError):
                path.unlink()
                counts["pumps"] += 1

    for name, key in (("responses", "responses"), ("transport_requests", "history")):
        with contextlib.suppress(OSError):
            for path in (root / name).glob("*.json"):
                if path.stem in active:
                    continue
                with contextlib.suppress(OSError):
                    if path.stat().st_mtime < cutoff:
                        path.unlink()
                        counts[key] += 1

    return counts
