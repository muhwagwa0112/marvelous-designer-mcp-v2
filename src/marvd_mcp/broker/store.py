"""Durable broker job store: append-only job rows and events, shared across processes.

The broker owns job lifetime here, not the caller: a submitted job row and its events survive the
client process. Nothing in this module knows how to talk to MD.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path

from .named_pipe import MAX_FRAME_BYTES

TERMINAL_STATES = {"completed", "failed", "cancelled", "unknown"}
RESULT_CHUNK_BYTES = 32 * 1024
PUBLIC_CONTENT_FIELDS = ("result", "request", "settled_receipts", "kind")
CONTENT_SERIALIZATION = "json-sort-keys-compact-v1"


def _json_bytes(value) -> bytes:
    # Matches the pipe's JSON encoding. Chunk offsets address these bytes, not
    # characters or the SQLite text's incidental whitespace.
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _response_budget(max_bytes: int) -> int:
    if type(max_bytes) is not int or max_bytes <= 0:
        raise ValueError("PUBLIC_RESPONSE_LIMIT_INVALID")
    return min(max_bytes, MAX_FRAME_BYTES)


def _content_reference(job_id: str, field: str, content: bytes) -> dict:
    return {
        "job_id": job_id,
        "field": field,
        "sha256": hashlib.sha256(content).hexdigest(),
        "byte_length": len(content),
        "serialization": CONTENT_SERIALIZATION,
        "retrieval": "md_broker_result",
        "chunk_max_bytes": RESULT_CHUNK_BYTES,
    }


def _result_summary(result) -> dict:
    if type(result) is not dict:
        return {}
    return {
        key: result[key]
        for key in (
            "status",
            "reason_code",
            "reason",
            "error",
            "effect_state",
            "api_outcome",
            "postcondition_state",
            "native_started",
            "execution_state",
        )
        if key in result
        and type(result[key]) in (str, bool, int, float, type(None))
        and len(_json_bytes(result[key])) <= 512
    }


def public_job_status(value: dict, *, max_bytes: int = MAX_FRAME_BYTES) -> dict:
    """Bound the public envelope without changing the store's full status/result."""
    budget = _response_budget(max_bytes)
    if len(_json_bytes(value)) <= budget:
        return value  # Preserve the existing small-response contract exactly.
    projected = dict(value)
    contents = {
        field: _json_bytes(value[field])
        for field in PUBLIC_CONTENT_FIELDS
        if field in value and value[field] is not None
    }
    for field in sorted(contents, key=lambda name: len(contents[name]), reverse=True):
        projected[field + "_ref"] = _content_reference(value["job_id"], field, contents[field])
        projected[field] = _result_summary(value[field]) if field == "result" else None
        if field == "result" and "reason_code" in projected[field]:
            projected.setdefault("reason_code", projected[field]["reason_code"])
        if len(_json_bytes(projected)) <= budget:
            return projected
    # Only summary scalars may be omitted for a smaller configured frame budget;
    # every omitted payload still has its complete durable content reference.
    summary = projected.get("result")
    if "result_ref" in projected and type(summary) is dict:
        for key in (
            "execution_state",
            "native_started",
            "postcondition_state",
            "api_outcome",
            "effect_state",
            "error",
        ):
            summary.pop(key, None)
            if len(_json_bytes(projected)) <= budget:
                return projected
    raise ValueError("PUBLIC_RESPONSE_LIMIT_TOO_SMALL")


class DuplicateJob(ValueError):
    """The caller reused a job identity that is already durable (LR19)."""


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    request_json TEXT NOT NULL,
    state TEXT NOT NULL,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    result_json TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    at REAL NOT NULL,
    kind TEXT NOT NULL,
    detail_json TEXT
);
CREATE INDEX IF NOT EXISTS events_job ON events(job_id, seq);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ownership (
    instance_key TEXT PRIMARY KEY,
    leadership_epoch INTEGER NOT NULL,
    broker_instance_id TEXT NOT NULL,
    native_state TEXT NOT NULL,
    native_job_id TEXT,
    native_step_id TEXT,
    document_trust TEXT NOT NULL,
    document_reason TEXT,
    workflow_job_id TEXT,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS permits (
    permit_id TEXT PRIMARY KEY,
    instance_key TEXT NOT NULL,
    leadership_epoch INTEGER NOT NULL,
    broker_instance_id TEXT NOT NULL,
    job_id TEXT,
    step_id TEXT,
    issued_at REAL NOT NULL,
    consumed_at REAL,
    refused_at REAL,
    refuse_reason TEXT
);
CREATE TABLE IF NOT EXISTS ownership_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    instance_key TEXT NOT NULL,
    at REAL NOT NULL,
    kind TEXT NOT NULL,
    detail_json TEXT
);
CREATE TABLE IF NOT EXISTS resolutions (
    resolution_id TEXT PRIMARY KEY,
    instance_key TEXT NOT NULL,
    request_id TEXT,
    kind TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    recorded_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS bootstrap_attempts (
    instance_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    state TEXT NOT NULL,
    reason_code TEXT,
    first_at REAL NOT NULL,
    last_at REAL NOT NULL,
    PRIMARY KEY (instance_key, fingerprint)
);
CREATE TABLE IF NOT EXISTS documents (
    path TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS documents_identity ON documents(document_id);
"""


def broker_root() -> Path:
    override = os.environ.get("MARVD_BROKER_ROOT")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "MarvD" / "broker"


class JobStore:
    def __init__(self, root: Path | None = None, *, clock=time.time):
        self.root = Path(root) if root is not None else broker_root()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "jobs.sqlite3"
        self.clock = clock
        with self.connect() as connection:
            connection.executescript(SCHEMA)

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=10.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    @staticmethod
    def _validate(job_id: str) -> str:
        if type(job_id) is not str or str(uuid.UUID(job_id)) != job_id:
            raise ValueError("JOB_ID_INVALID")
        return job_id

    def _event(self, connection, job_id: str, kind: str, detail: dict | None = None) -> None:
        connection.execute(
            "INSERT INTO events(job_id, at, kind, detail_json) VALUES(?,?,?,?)",
            (
                job_id,
                self.clock(),
                kind,
                json.dumps(detail, sort_keys=True) if detail is not None else None,
            ),
        )

    def submit(self, kind: str, request: dict, *, job_id: str | None = None) -> dict:
        if type(kind) is not str or not kind.strip():
            raise ValueError("JOB_KIND_INVALID")
        if type(request) is not dict:
            raise ValueError("JOB_REQUEST_INVALID")
        identifier = job_id or str(uuid.uuid4())
        self._validate(identifier)
        now = self.clock()
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "INSERT INTO jobs(id, kind, request_json, state, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (identifier, kind, json.dumps(request, sort_keys=True), "queued", now, now),
                )
                self._event(connection, identifier, "submitted", {"kind": kind})
                connection.execute("COMMIT")
            except sqlite3.IntegrityError:
                connection.execute("ROLLBACK")
                raise DuplicateJob("JOB_ID_ALREADY_EXISTS") from None
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return self.status(identifier)

    def _row(self, connection, job_id: str):
        row = connection.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise LookupError("JOB_NOT_FOUND")
        return row

    def status(self, job_id: str) -> dict:
        self._validate(job_id)
        with self.connect() as connection:
            row = self._row(connection, job_id)
            pending = connection.execute(
                "SELECT COUNT(*) FROM events WHERE job_id=?", (job_id,)
            ).fetchone()[0]
            return {
                "job_id": row["id"],
                "kind": row["kind"],
                "state": row["state"],
                "cancel_requested": bool(row["cancel_requested"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "events": pending,
                "request": json.loads(row["request_json"]),
                "result": json.loads(row["result_json"]) if row["result_json"] else None,
                "settled_receipts": self.settled_receipts(job_id, connection=connection),
            }

    def public_status(self, job_id: str, *, max_bytes: int = MAX_FRAME_BYTES) -> dict:
        return public_job_status(self.status(job_id), max_bytes=max_bytes)

    def record_progress(self, job_id: str, phase: str, payload: dict) -> dict:
        """Persist a code-owned phase prefix without settling or replaying the job."""
        self._validate(job_id)
        if type(phase) is not str or not phase.strip():
            raise ValueError("JOB_PROGRESS_PHASE_INVALID")
        if type(payload) is not dict:
            raise ValueError("JOB_PROGRESS_PAYLOAD_INVALID")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(connection, job_id)
                if row["state"] != "running":
                    raise ValueError("JOB_PROGRESS_NOT_RUNNING")
                result = json.loads(row["result_json"]) if row["result_json"] else {}
                if type(result) is not dict or type(result.get("progress", {})) is not dict:
                    raise ValueError("JOB_PROGRESS_RESULT_INVALID")
                progress = dict(result.get("progress", {}))
                progress[phase] = payload
                result.update(status="running", progress=progress)
                connection.execute(
                    "UPDATE jobs SET result_json=?, updated_at=? WHERE id=? AND state='running'",
                    (json.dumps(result, sort_keys=True), self.clock(), job_id),
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return {"recorded": True, "job_id": job_id, "phase": phase, "state": "running"}

    def result_chunk(
        self,
        job_id: str,
        *,
        offset: int = 0,
        limit: int = RESULT_CHUNK_BYTES,
        field: str = "result",
        sha256: str | None = None,
        max_bytes: int = MAX_FRAME_BYTES,
    ) -> dict:
        """Read one bounded JSON byte chunk from this store, never a caller path."""
        self._validate(job_id)
        if (
            type(field) is not str
            or field not in PUBLIC_CONTENT_FIELDS
            or type(offset) is not int
            or offset < 0
            or type(limit) is not int
            or not 1 <= limit <= RESULT_CHUNK_BYTES
            or (
                sha256 is not None
                and (
                    type(sha256) is not str
                    or len(sha256) != 64
                    or any(char not in "0123456789abcdef" for char in sha256)
                )
            )
        ):
            raise ValueError("JOB_RESULT_ARGUMENT_INVALID")
        budget = _response_budget(max_bytes)
        with self.connect() as connection:
            connection.execute("BEGIN")
            row = self._row(connection, job_id)
            if field in {"result", "request"}:
                text = row[field + "_json"]
                available = text is not None
                value = json.loads(text) if available else None
            elif field == "settled_receipts":
                available = True
                value = self.settled_receipts(job_id, connection=connection)
            else:
                available, value = True, row["kind"]
            state = row["state"]
        if not available:
            if offset or sha256 is not None:
                raise ValueError("JOB_RESULT_NOT_AVAILABLE")
            return {
                "job_id": job_id,
                "state": state,
                "field": field,
                "status": "unavailable" if state in TERMINAL_STATES else "pending",
                "available": False,
                "sha256": None,
                "byte_length": 0,
            }
        content = _json_bytes(value)
        content_hash = hashlib.sha256(content).hexdigest()
        if sha256 is not None and sha256 != content_hash:
            raise ValueError("JOB_CONTENT_CHANGED")
        if offset > len(content):
            raise ValueError("JOB_RESULT_OFFSET_OUT_OF_RANGE")
        answer = {
            "job_id": job_id,
            "state": state,
            "status": "ok",
            "available": True,
            "field": field,
            "encoding": "base64",
            "content_encoding": "utf-8",
            "content_type": "application/json",
            "serialization": CONTENT_SERIALIZATION,
            "sha256": content_hash,
            "byte_length": len(content),
            "offset": offset,
            "length": 0,
            "next_offset": offset,
            "eof": offset == len(content),
            "data": "",
        }
        # Base64 expands three bytes to four. Reserve metadata digit growth too,
        # respecting a smaller configured frame without increasing the global cap.
        frame_chunk_limit = max(0, (budget - len(_json_bytes(answer)) - 64) // 4 * 3)
        size = min(limit, frame_chunk_limit, len(content) - offset)
        if size == 0 and offset != len(content):
            raise ValueError("PUBLIC_RESPONSE_LIMIT_TOO_SMALL")
        chunk = content[offset : offset + size]
        answer.update(
            length=len(chunk),
            next_offset=offset + len(chunk),
            eof=offset + len(chunk) == len(content),
            data=base64.b64encode(chunk).decode("ascii"),
        )
        if len(_json_bytes(answer)) > budget:
            raise ValueError("PUBLIC_RESPONSE_LIMIT_TOO_SMALL")
        return answer

    def events(self, job_id: str, *, after: int = 0) -> list[dict]:
        self._validate(job_id)
        with self.connect() as connection:
            self._row(connection, job_id)
            rows = connection.execute(
                "SELECT seq, at, kind, detail_json FROM events WHERE job_id=? AND seq>? ORDER BY "
                "seq",
                (job_id, int(after)),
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

    def cancel(self, job_id: str) -> dict:
        self._validate(job_id)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(connection, job_id)
                if row["state"] in TERMINAL_STATES:
                    self._event(connection, job_id, "cancel_ignored", {"state": row["state"]})
                elif row["cancel_requested"]:
                    self._event(connection, job_id, "cancel_duplicate", None)
                else:
                    connection.execute(
                        "UPDATE jobs SET cancel_requested=1, updated_at=? WHERE id=?",
                        (self.clock(), job_id),
                    )
                    self._event(connection, job_id, "cancel_requested", None)
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return self.status(job_id)

    # -- adopted late receipts ----------------------------------------------------
    @staticmethod
    def _settled_rows(connection, job_id: str) -> list[dict]:
        """The raw receipt-settlement events of one job, in the order they were recorded."""
        rows = connection.execute(
            "SELECT detail_json FROM events WHERE job_id=? AND kind='receipt_settled' ORDER BY seq",
            (job_id,),
        ).fetchall()
        observed = []
        for row in rows:
            if not row["detail_json"]:
                continue
            try:
                detail = json.loads(row["detail_json"])
            except ValueError:
                continue
            if isinstance(detail, dict):
                observed.append(detail)
        return observed

    def settled_receipts(self, job_id: str, *, connection=None) -> list[dict]:
        """The late receipts this store adopted for one job, as the broker reports them (CD-033).

        Read-only aggregation of the append-only events: a receipt a restart settled is reported
        by the job it belongs to. A row whose own broker never projected its result therefore
        still answers with the settled outcome, without that verdict being rewritten.
        """
        self._validate(job_id)
        if connection is not None:
            self._row(connection, job_id)
            return self._settled_rows(connection, job_id)
        with self.connect() as opened:
            self._row(opened, job_id)
            return self._settled_rows(opened, job_id)

    def record_receipt_outcome(
        self,
        job_id: str,
        *,
        request_id: str,
        projection: dict,
        origin: str,
        observed_by: str | None = None,
    ) -> dict:
        """Record one adopted late receipt in the job record it belongs to (CD-033).

        ``origin`` says whose record this is. For ``own_job_row`` - the command was issued by the
        broker instance recording it - the projection is also kept in the row's result next to
        everything the row already said. For ``observation_of_another_broker_instance`` the row
        belongs to another broker, so the projection is recorded as this broker own observation of
        it and the verdict that broker wrote is left exactly as it is. Either way one event carries
        the projection, and the same receipt hash of the same request is recorded only once.
        """
        self._validate(job_id)
        if origin not in {"own_job_row", "observation_of_another_broker_instance"}:
            raise ValueError("ORIGIN_INVALID")
        if not isinstance(projection, dict) or projection.get("request_id") != request_id:
            raise ValueError("PROJECTION_INVALID")
        detail = {
            "request_id": request_id,
            "origin": origin,
            "observed_by": observed_by,
            "projection": dict(projection),
        }
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(connection, job_id)
                for recorded in self._settled_rows(connection, job_id):
                    same = recorded.get("request_id") == request_id and (
                        recorded.get("projection") or {}
                    ).get("receipt_hash") == projection.get("receipt_hash")
                    if same:
                        connection.execute("COMMIT")
                        return {"recorded": True, "duplicate": True, "state": row["state"]}
                if origin == "own_job_row":
                    result = json.loads(row["result_json"]) if row["result_json"] else {}
                    settled = [
                        entry
                        for entry in (result.get("settled_requests") or [])
                        if isinstance(entry, dict)
                    ]
                else:
                    settled = None
                if settled is not None:
                    settled.append(dict(projection))
                    result["settled_requests"] = settled
                    connection.execute(
                        "UPDATE jobs SET result_json=?, updated_at=? WHERE id=?",
                        (json.dumps(result, sort_keys=True), self.clock(), job_id),
                    )
                self._event(connection, job_id, "receipt_settled", detail)
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return {"recorded": True, "duplicate": False, "state": row["state"]}

    def claim_epoch(self) -> int:
        """Increment and return the broker leadership epoch (the R2 fence is built on this)."""
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT value FROM meta WHERE key='leader_epoch'"
                ).fetchone()
                epoch = int(row["value"]) + 1 if row is not None else 1
                connection.execute(
                    "INSERT INTO meta(key, value) VALUES('leader_epoch', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (epoch,),
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return epoch

    def reconcile_running(self, *, reason_code: str = "LEADER_LOST") -> list[str]:
        """A new leader settles jobs left ``running`` by a dead one: unknown, never replayed.

        The work is not deleted and not retried automatically. Its effect state is genuinely unknown
        once the process that owned it disappeared, so a human (or a reviewed recovery plan) decides
        what happens next.
        """
        reconciled: list[str] = []
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                rows = connection.execute(
                    "SELECT id, result_json FROM jobs WHERE state='running' ORDER BY created_at"
                ).fetchall()
                for row in rows:
                    result = json.loads(row["result_json"]) if row["result_json"] else {}
                    # Phase receipts describe completed native work. Losing the leader
                    # makes the overall job unknown; it does not erase that prefix.
                    if type(result) is not dict:
                        raise ValueError("JOB_PROGRESS_RESULT_INVALID")
                    result.update(status="unknown", error=reason_code)
                    connection.execute(
                        "UPDATE jobs SET state='unknown', result_json=?, updated_at=? WHERE id=?",
                        (
                            json.dumps(result, sort_keys=True),
                            self.clock(),
                            row["id"],
                        ),
                    )
                    self._event(connection, row["id"], "leader_lost", {"reason_code": reason_code})
                    reconciled.append(row["id"])
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return reconciled

    def leader_epoch(self) -> int:
        with self.connect() as connection:
            row = connection.execute("SELECT value FROM meta WHERE key='leader_epoch'").fetchone()
        return int(row["value"]) if row is not None else 0

    def latest_ownership_event_at(self, instance_key: str, kinds: tuple[str, ...]) -> float | None:
        """Newest recorded ownership event of the given kinds; None when none was recorded."""
        if not kinds:
            return None
        placeholders = ",".join("?" for _ in kinds)
        with self.connect() as connection:
            row = connection.execute(
                "SELECT MAX(at) AS latest FROM ownership_events WHERE instance_key=? "
                "AND kind IN (" + placeholders + ")",
                (instance_key, *kinds),
            ).fetchone()
        return None if row is None or row["latest"] is None else float(row["latest"])

    def claim_next(self) -> dict | None:
        """Atomically move the oldest queued job to running; None when nothing is queued."""
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT id FROM jobs WHERE state='queued' ORDER BY created_at, id LIMIT 1"
                ).fetchone()
                if row is None:
                    connection.execute("COMMIT")
                    return None
                updated = connection.execute(
                    "UPDATE jobs SET state='running', updated_at=? WHERE id=? AND state='queued'",
                    (self.clock(), row["id"]),
                )
                if updated.rowcount != 1:
                    connection.execute("ROLLBACK")
                    return None
                self._event(connection, row["id"], "started", None)
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return self.status(row["id"])

    def transition(
        self, job_id: str, state: str, *, result: dict | None = None, detail: dict | None = None
    ) -> dict:
        self._validate(job_id)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._row(connection, job_id)
                connection.execute(
                    "UPDATE jobs SET state=?, result_json=?, updated_at=? WHERE id=?",
                    (
                        state,
                        json.dumps(result, sort_keys=True) if result is not None else None,
                        self.clock(),
                        job_id,
                    ),
                )
                self._event(connection, job_id, "state", {"state": state, "detail": detail})
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return self.status(job_id)
