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
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_MAX_AGE_DAYS = 3.0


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

    active: set[str] = set()
    for name in ("requests", "processing", "transport_pending"):
        with contextlib.suppress(OSError):
            active.update(path.stem for path in (root / name).glob("*.json"))

    stale_dir = root / "failed" / "stale"
    for name in ("requests", "processing"):
        with contextlib.suppress(OSError):
            for path in list((root / name).glob("*.json")):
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
