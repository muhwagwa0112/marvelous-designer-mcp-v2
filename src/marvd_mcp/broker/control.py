"""Pure control plane: status/events/cancel answer from the durable store only.

These functions must never create an MD session, bootstrap trigger or writer claim (LR10): the
store is the only dependency, so control keeps working while MD is unavailable.
"""

from __future__ import annotations

from pathlib import Path

from .store import (
    DEFAULT_EVENT_LIMIT,
    MAX_FRAME_BYTES,
    MAX_SUBMIT_WAIT_MS,
    READ_FIELDS,
    RESULT_CHUNK_BYTES,
    JobStore,
    _bounded_int,
    public_job_status,
)


def _store(root: Path | None) -> JobStore:
    return JobStore(root)


def submit(
    kind: str,
    request: dict,
    *,
    job_id: str | None = None,
    root: Path | None = None,
    max_bytes: int = MAX_FRAME_BYTES,
    wait_ms: int = 0,
) -> dict:
    _bounded_int(wait_ms, 0, MAX_SUBMIT_WAIT_MS, "JOB_WAIT_INVALID")
    store = _store(root)
    value = store.submit(kind, request, job_id=job_id)
    if wait_ms:
        return store.wait_for_terminal(
            value["job_id"],
            wait_ms=wait_ms,
            max_bytes=max_bytes,
            fields=list(READ_FIELDS) if kind == "domain.read" else None,
        )
    return public_job_status(value, max_bytes=max_bytes)


def status(
    job_id: str,
    *,
    root: Path | None = None,
    max_bytes: int = MAX_FRAME_BYTES,
    wait_ms: int = 0,
    after_version: int | None = None,
    detail: str = "summary",
    fields: list[str] | None = None,
    steps: list[int] | None = None,
) -> dict:
    return _store(root).public_status(
        job_id,
        max_bytes=max_bytes,
        wait_ms=wait_ms,
        after_version=after_version,
        detail=detail,
        fields=fields,
        steps=steps,
    )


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


def events(
    job_id: str,
    *,
    after: int = 0,
    limit: int = DEFAULT_EVENT_LIMIT,
    cursor: int | None = None,
    root: Path | None = None,
    max_bytes: int = MAX_FRAME_BYTES,
) -> dict:
    return _store(root).events_page(
        job_id,
        after=after,
        limit=limit,
        cursor=cursor,
        max_bytes=max_bytes,
    )


def cancel(job_id: str, *, root: Path | None = None, max_bytes: int = MAX_FRAME_BYTES) -> dict:
    return public_job_status(_store(root).cancel(job_id), max_bytes=max_bytes)


def find_intent(intent_id: str, payload_sha256: str | None = None, *, root=None) -> dict:
    """MD-free recovery of a public immutable intent; never submit or schedule work."""
    store = _store(root)
    value = store.find_intent(intent_id)
    native = False
    if value is None:
        value = store.find_native_garment(intent_id)
        native = value is not None
    if value is None:
        return {"status": "not_found", "intent_id": intent_id, "backend": "broker"}
    actual = (
        value["payload_sha256"]
        if native
        else value["request"]["plan"].get("public_payload_sha256", value["payload_sha256"])
    )
    if payload_sha256 is not None and payload_sha256 != actual:
        raise ValueError("AUTHORING_INTENT_PAYLOAD_CONFLICT")
    return {
        "status": "ok",
        "backend": "broker",
        "job_id": value["job_id"],
        "job": {"id": value["job_id"]},
        "intent_id": intent_id,
        "payload_sha256": actual,
        "state_root": str(_store(root).root.resolve()),
        "survives_disconnect": True,
        "job_state": value["state"],
    }
