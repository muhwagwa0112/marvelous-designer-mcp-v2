"""Pure control plane: status/events/cancel answer from the durable store only.

These functions must never create an MD session, bootstrap trigger or writer claim (LR10): the
store is the only dependency, so control keeps working while MD is unavailable.
"""

from __future__ import annotations

from pathlib import Path

from .store import MAX_FRAME_BYTES, RESULT_CHUNK_BYTES, JobStore, public_job_status


def _store(root: Path | None) -> JobStore:
    return JobStore(root)


def submit(
    kind: str,
    request: dict,
    *,
    job_id: str | None = None,
    root: Path | None = None,
    max_bytes: int = MAX_FRAME_BYTES,
) -> dict:
    return public_job_status(_store(root).submit(kind, request, job_id=job_id), max_bytes=max_bytes)


def status(job_id: str, *, root: Path | None = None, max_bytes: int = MAX_FRAME_BYTES) -> dict:
    return _store(root).public_status(job_id, max_bytes=max_bytes)


def result(
    job_id: str,
    *,
    offset: int = 0,
    limit: int = RESULT_CHUNK_BYTES,
    field: str = "result",
    sha256: str | None = None,
    root: Path | None = None,
    max_bytes: int = MAX_FRAME_BYTES,
) -> dict:
    return _store(root).result_chunk(
        job_id, offset=offset, limit=limit, field=field, sha256=sha256, max_bytes=max_bytes
    )


def events(job_id: str, *, after: int = 0, root: Path | None = None) -> list[dict]:
    return _store(root).events(job_id, after=after)


def cancel(job_id: str, *, root: Path | None = None, max_bytes: int = MAX_FRAME_BYTES) -> dict:
    return public_job_status(_store(root).cancel(job_id), max_bytes=max_bytes)
