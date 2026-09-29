"""Pure control plane: status/events/cancel answer from the durable store only.

These functions must never create an MD session, bootstrap trigger or writer claim (LR10): the
store is the only dependency, so control keeps working while MD is unavailable.
"""

from __future__ import annotations

from pathlib import Path

from .store import JobStore


def _store(root: Path | None) -> JobStore:
    return JobStore(root)


def submit(
    kind: str, request: dict, *, job_id: str | None = None, root: Path | None = None
) -> dict:
    return _store(root).submit(kind, request, job_id=job_id)


def status(job_id: str, *, root: Path | None = None) -> dict:
    return _store(root).status(job_id)


def events(job_id: str, *, after: int = 0, root: Path | None = None) -> list[dict]:
    return _store(root).events(job_id, after=after)


def cancel(job_id: str, *, root: Path | None = None) -> dict:
    return _store(root).cancel(job_id)
