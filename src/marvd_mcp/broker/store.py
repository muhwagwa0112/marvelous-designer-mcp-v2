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
from contextlib import closing
from itertools import islice
from pathlib import Path

from .named_pipe import MAX_FRAME_BYTES

TERMINAL_STATES = {"completed", "failed", "cancelled", "unknown"}
RESULT_CHUNK_BYTES = 32 * 1024
PUBLIC_CONTENT_FIELDS = ("result", "request", "settled_receipts", "kind")
CONTENT_SERIALIZATION = "json-sort-keys-compact-v1"
MAX_STATUS_WAIT_MS = 10_000
MAX_SUBMIT_WAIT_MS = 2_000
DEFAULT_EVENT_LIMIT = 50
MAX_EVENT_LIMIT = 200
SUMMARY_BYTES = 8 * 1024
SELECTED_BYTES = 24 * 1024
RESULT_FIELDS = (
    "status",
    "reason_code",
    "reason",
    "error",
    "effect_state",
    "api_outcome",
    "postcondition_state",
    "native_started",
    "execution_state",
    "applied",
    "changed",
    "quality_state",
    "delivery_state",
    "production_ready",
    "artifact_complete",
    "success_scope",
    "completed_steps",
    "failed_steps",
    "total_steps",
    "calls",
    "counts",
    "path",
    "output_path",
    "artifact_path",
    "format",
    "artifacts",
    "cancelled",
    "budget_exceeded",
    "duration_ms",
    "request_id",
    "document_id",
    "error_message",
    "plan_status",
    "phase",
    "mutations",
    "inspection_status",
    "native_call_budget",
)
STEP_FIELDS = ("index", "id", "step_id", *RESULT_FIELDS)
READ_FIELDS = (
    "value",
    "values",
    "scene",
    "snapshot",
    "patterns",
    "fabrics",
    "geometry",
    "simulation",
    "result",
    "observation",
    "field_errors",
    "pattern_ref",
    "pattern",
    "internal",
    "mesh_counts",
    "metrics",
    "inputs",
    "plan_id",
    "plan_path",
    "unit_binding",
    "internal_records",
    "correlation",
    "pattern_index",
    "raw_mesh_count_by_type",
    "avatar_count",
    "avatar_names",
    "avatar_properties",
    "arrangement_points",
    "pattern_arrangements",
    "simulation_quality_raw",
    "animation_frames_raw",
    "scope",
    "sewing_verified",
    "placement_verified",
    "collision_verified",
    "recorded_cache_verified",
    "target_correlation_verified",
    "mesh_semantics_verified",
    "native_persistent_ids_verified",
    "retopology_applied_verified",
)
SELECTED_FIELDS = (*RESULT_FIELDS, *READ_FIELDS)


def _bounded_int(value, minimum: int, maximum: int, reason: str) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(reason)
    return value


def _selection(detail: str, fields, steps) -> tuple[list[str], list[int]]:
    if detail not in ("summary", "selected"):
        raise ValueError("JOB_DETAIL_INVALID")
    if fields is not None and (
        type(fields) is not list
        or len(fields) > len(SELECTED_FIELDS)
        or any(type(field) is not str or field not in SELECTED_FIELDS for field in fields)
    ):
        raise ValueError("JOB_FIELDS_INVALID")
    if steps is not None and (
        type(steps) is not list
        or len(steps) > 20
        or any(type(step) is not int or step < 0 for step in steps)
    ):
        raise ValueError("JOB_STEPS_INVALID")
    if detail == "summary" and (fields or steps):
        raise ValueError("JOB_SELECTION_REQUIRES_SELECTED_DETAIL")
    return list(dict.fromkeys(fields or [])), list(dict.fromkeys(steps or []))


def _lifetime() -> dict:
    return {
        "job_backend": "broker",
        "survives_disconnect": True,
        "poll_tool": "md_broker_status",
    }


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
    answer = _project_fields(result, RESULT_FIELDS)
    for wrapper in ("artifact", "output", "result", "value"):
        nested = _project_fields(result.get(wrapper), RESULT_FIELDS)
        if nested:
            answer[wrapper + "_summary"] = nested
    for key in ("completed_steps", "failed_steps", "steps", "results"):
        if type(result.get(key)) is list:
            answer[key + "_count"] = len(result[key])
    return answer


def _project_fields(value, fields) -> dict:
    if type(value) is not dict:
        return {}
    answer = {}
    for key in fields:
        item = value.get(key)
        if key not in value:
            continue
        if type(item) in (str, bool, int, float, type(None)):
            # Long error messages and paths stay retrievable in the durable original.
            answer[key] = item[:512] if type(item) is str else item
            if type(item) is str and len(item) > 512:
                answer.setdefault("truncated_fields", []).append(key)
        elif key == "counts" and type(item) is dict:
            answer[key] = {
                name[:80]: count
                for name, count in islice(item.items(), 20)
                if type(name) is str and type(count) in (int, float)
            }
        elif key == "native_call_budget" and type(item) is dict:
            answer[key] = _project_fields(
                item,
                (
                    "contract",
                    "enforced",
                    "scope",
                    "limit",
                    "used",
                    "remaining",
                    "prepare_discovery_included",
                ),
            )
        elif key == "artifacts" and type(item) is list:
            answer[key] = [
                _project_fields(artifact, ("path", "output_path", "format", "status"))
                for artifact in item[:8]
                if type(artifact) is dict
            ]
    return answer


def _selected_value(value, budget: list[int], depth: int = 0):
    """Bound a caller-selected result subtree, excluding request/receipt carriers."""
    if budget[0] < 16:
        return None, True
    if type(value) in (str, bool, int, float, type(None)):
        original = value
        if type(value) is str:
            value = value[: min(1024, max(0, (budget[0] - 2) // 6))]
        size = len(_json_bytes(value))
        if size > budget[0]:
            return None, True
        budget[0] -= size
        return value, value != original
    if depth >= 6:
        return None, True
    budget[0] -= 2
    if type(value) is list:
        answer = []
        truncated = len(value) > 20
        for item in value[:20]:
            if budget[0] < 16:
                truncated = True
                break
            projected, clipped = _selected_value(item, budget, depth + 1)
            answer.append(projected)
            budget[0] -= 1
            truncated |= clipped
        return answer, truncated
    if type(value) is dict:
        answer = {}
        truncated = len(value) > 40
        for key, item in islice(value.items(), 40):
            if len(answer) >= 40 or budget[0] < 32:
                truncated = True
                break
            if (
                type(key) is not str
                or len(key) > 128
                or "receipt" in key.lower()
                or key.lower()
                in {
                    "request",
                    "requests",
                    "request_json",
                    "raw_request",
                    "settled_requests",
                    "signature",
                    "auth",
                    "native_readbacks",
                    "raw_responses",
                    "signed_request_refs",
                }
            ):
                truncated = True
                continue
            size = len(_json_bytes(key)) + 2
            if size + 16 > budget[0]:
                truncated = True
                break
            budget[0] -= size
            projected, clipped = _selected_value(item, budget, depth + 1)
            answer[key] = projected
            truncated |= clipped
        return answer, truncated
    return None, True


def public_job_status(
    value: dict,
    *,
    max_bytes: int = MAX_FRAME_BYTES,
    detail: str = "summary",
    fields: list[str] | None = None,
    steps: list[int] | None = None,
) -> dict:
    """Agent-sized projection; raw requests and receipts never enter this envelope."""
    fields, steps = _selection(detail, fields, steps)
    budget = min(
        _response_budget(max_bytes), SELECTED_BYTES if detail == "selected" else SUMMARY_BYTES
    )
    projected = {
        key: value[key]
        for key in (
            "job_id",
            "state",
            "cancel_requested",
            "created_at",
            "updated_at",
            "events",
            "version",
        )
        if key in value
    }
    projected.update(_lifetime(), detail=detail, unchanged=False)
    projected["kind"] = str(value.get("kind", ""))[:128]
    projected["result_summary"] = _result_summary(value.get("result"))
    for field in PUBLIC_CONTENT_FIELDS:
        if field in value and value[field] is not None:
            projected[field + "_ref"] = _content_reference(
                value["job_id"], field, _json_bytes(value[field])
            )
    summary = projected["result_summary"]
    if "reason_code" in summary:
        projected["reason_code"] = summary["reason_code"]
    if detail == "selected":
        raw = value.get("result")
        raw = raw if type(raw) is dict else {}
        selected = {"fields": {}, "steps": [], "truncated_fields": []}
        remaining = [max(0, budget - len(_json_bytes(projected)) - 4096)]
        for field in fields:
            if field not in raw:
                continue
            # Reserve bounded space for other requested fields and step summaries.
            field_budget = [min(8192, remaining[0])]
            before = field_budget[0]
            projected_value, clipped = _selected_value(raw[field], field_budget)
            selected["fields"][field] = projected_value
            remaining[0] -= before - field_budget[0] + len(_json_bytes(field)) + 2
            if clipped:
                selected["truncated_fields"].append(field)
        source = raw.get("steps", raw.get("results", []))
        source = source if type(source) is list else []
        for index in steps:
            if index >= len(source):
                selected["steps"].append({"index": index, "available": False})
                continue
            step = _project_fields(source[index], STEP_FIELDS)
            if type(source[index]) is dict:
                for field in ("detail", "result", "value"):
                    if field in source[index]:
                        step_budget = [min(2048, max(0, remaining[0] - len(_json_bytes(step))))]
                        step[field], clipped = _selected_value(source[index][field], step_budget)
                        if clipped:
                            step["truncated"] = True
            step.update(index=index, available=True)
            remaining[0] -= len(_json_bytes(step))
            selected["steps"].append(step)
        projected["selected"] = selected
    # Keep all original references. Omit optional summaries before exceeding either
    # the agent budget or the caller's smaller IPC frame budget.
    while len(_json_bytes(projected)) > budget and summary:
        summary.pop(next(reversed(summary)))
        projected["summary_truncated"] = True
    if len(_json_bytes(projected)) > budget and "selected" in projected:
        raise ValueError("JOB_SELECTION_TOO_LARGE")
    if len(_json_bytes(projected)) > budget:
        raise ValueError("PUBLIC_RESPONSE_LIMIT_TOO_SMALL")
    return projected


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
CREATE TABLE IF NOT EXISTS job_content (
    job_id TEXT NOT NULL,
    field TEXT NOT NULL,
    version TEXT NOT NULL,
    content BLOB NOT NULL,
    sha256 TEXT NOT NULL,
    byte_length INTEGER NOT NULL,
    PRIMARY KEY(job_id, field, version)
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS native_garment_intents (
    intent_id TEXT PRIMARY KEY, payload_sha256 TEXT NOT NULL,
    job_id TEXT NOT NULL UNIQUE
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

AUTHORING_SCHEMA_VERSION = 3
AUTHORING_SCHEMA = """
CREATE TABLE IF NOT EXISTS calibration_hosts (
    host_id TEXT PRIMARY KEY, policy_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS calibration_leases (
    lease_id TEXT PRIMARY KEY, state TEXT NOT NULL, payload_json TEXT NOT NULL,
    intent_id TEXT NOT NULL UNIQUE, plan_sha256 TEXT, grant_id TEXT,
    request_id TEXT UNIQUE, result_json TEXT,
    predecessor_request_id TEXT, probe_id TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS calibration_export_predecessor
    ON calibration_leases(predecessor_request_id,probe_id)
    WHERE predecessor_request_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS authoring_sessions (
    grant_id TEXT PRIMARY KEY, intent_id TEXT NOT NULL UNIQUE, policy_id TEXT NOT NULL,
    approval_json TEXT NOT NULL, grant_json TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS authoring_owners (
    instance_key TEXT PRIMARY KEY, grant_id TEXT NOT NULL, generation INTEGER NOT NULL,
    state TEXT NOT NULL, active_request TEXT
);
CREATE TABLE IF NOT EXISTS authoring_intents (
    intent_id TEXT PRIMARY KEY, payload_sha256 TEXT NOT NULL,
    payload_json TEXT NOT NULL, job_id TEXT NOT NULL UNIQUE, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS authoring_parents (
    job_id TEXT PRIMARY KEY, intent_id TEXT NOT NULL UNIQUE,
    current_attempt_id TEXT, version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS authoring_attempts (
    id TEXT PRIMARY KEY, parent_job_id TEXT NOT NULL, job_id TEXT NOT NULL,
    previous_attempt_id TEXT, stage_id TEXT NOT NULL, context_json TEXT NOT NULL,
    state TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL, settled_at REAL
);
CREATE INDEX IF NOT EXISTS authoring_attempt_parent ON authoring_attempts(parent_job_id);
CREATE TABLE IF NOT EXISTS authoring_dispatches (
    id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL, request_id TEXT NOT NULL UNIQUE,
    request_sha256 TEXT NOT NULL, envelope_json TEXT NOT NULL,
    state TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0,
    prepared_at REAL NOT NULL, publishing_at REAL, sent_at REAL, entered_at REAL,
    receipt_json TEXT, settlement_json TEXT
);
CREATE INDEX IF NOT EXISTS authoring_dispatch_pending ON authoring_dispatches(state, prepared_at);
"""


def _immutable_json(value) -> tuple[str, str]:
    """Canonical finite JSON for stored plans and signed transport envelopes."""
    from ..shared.codec import canonical_bytes

    encoded = canonical_bytes(value)
    if len(encoded) > MAX_FRAME_BYTES:
        raise ValueError("AUTHORING_PAYLOAD_TOO_LARGE")
    return encoded.decode("utf-8"), hashlib.sha256(encoded).hexdigest()


def _authoring_context(context: dict) -> dict:
    required = {
        "compiled_plan_sha256",
        "capability_key",
        "document_identity",
        "document_epoch",
        "owner_generation",
        "checkpoint_id",
        "slice_start",
        "slice_end",
        "carry",
        "confirmed_prefix",
        "grant_id",
    }
    if type(context) is not dict or not required <= set(context):
        raise ValueError("AUTHORING_CONTEXT_INCOMPLETE")
    for key in ("document_epoch", "owner_generation", "slice_start", "slice_end"):
        if type(context[key]) is not int or context[key] < 0:
            raise ValueError("AUTHORING_CONTEXT_INTEGER_INVALID")
    if context["slice_end"] <= context["slice_start"]:
        raise ValueError("AUTHORING_SLICE_INVALID")
    for key in ("compiled_plan_sha256", "capability_key", "grant_id"):
        if type(context[key]) is not str or not context[key]:
            raise ValueError("AUTHORING_CONTEXT_IDENTITY_INVALID")
    if type(context["document_identity"]) is not dict or not context["document_identity"]:
        raise ValueError("AUTHORING_DOCUMENT_IDENTITY_MISSING")
    if type(context["carry"]) is not dict or type(context["confirmed_prefix"]) is not list:
        raise ValueError("AUTHORING_PREFIX_INVALID")
    encoded, _ = _immutable_json(context)
    return json.loads(encoded)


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
        self.read_only = False
        self._wal_enabled = False
        if self.path.is_file() and self._schema_current():
            self._wal_enabled = True
            return
        with closing(self.connect()) as connection, connection:
            # Lock before version admission: a competing new writer cannot be downgraded
            # between the version read and this writer's additive migration.
            connection.execute("BEGIN IMMEDIATE")
            try:
                has_meta = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
                ).fetchone()
                version = (
                    connection.execute(
                        "SELECT value FROM meta WHERE key='authoring_schema_version'"
                    ).fetchone()
                    if has_meta
                    else None
                )
                if version and version[0] > AUTHORING_SCHEMA_VERSION:
                    connection.execute("COMMIT")
                    self.read_only = True
                    return
                # execute(), rather than executescript(), keeps DDL and version admission
                # in the same transaction (executescript commits any existing transaction).
                for statement in (SCHEMA + AUTHORING_SCHEMA).split(";"):
                    if statement.strip():
                        connection.execute(statement)
                connection.execute(
                    "INSERT INTO meta(key,value) VALUES('authoring_schema_version',?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (AUTHORING_SCHEMA_VERSION,),
                )
                connection.execute(
                    "INSERT INTO meta(key,value) VALUES('schema_ddl_fingerprint',?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (self._schema_ddl_fingerprint(),),
                )
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    @staticmethod
    def _schema_ddl_fingerprint() -> int:
        raw = (SCHEMA + "\n" + AUTHORING_SCHEMA).encode("utf-8")
        return int.from_bytes(hashlib.sha256(raw).digest()[:7], "big")

    def _schema_current(self) -> bool:
        """Read-only fast path so opening an initialized store avoids DDL write locks."""
        required_tables = (
            "jobs",
            "events",
            "ownership",
            "permits",
            "documents",
            "authoring_sessions",
            "authoring_dispatches",
            "meta",
        )
        try:
            connection = sqlite3.connect(
                self.path.resolve().as_uri() + "?mode=ro",
                timeout=10.0,
                isolation_level=None,
                uri=True,
            )
        except sqlite3.Error:
            return False
        try:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("PRAGMA busy_timeout=10000")
            mode = connection.execute("PRAGMA journal_mode").fetchone()
            if not mode or str(mode[0]).lower() != "wal":
                return False
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if not set(required_tables) <= tables:
                return False
            version = connection.execute(
                "SELECT value FROM meta WHERE key='authoring_schema_version'"
            ).fetchone()
            ddl_fp = connection.execute(
                "SELECT value FROM meta WHERE key='schema_ddl_fingerprint'"
            ).fetchone()
            return bool(
                version
                and version[0] == AUTHORING_SCHEMA_VERSION
                and ddl_fp
                and ddl_fp[0] == self._schema_ddl_fingerprint()
            )
        except sqlite3.Error:
            return False
        finally:
            connection.close()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.path.resolve().as_uri() + "?mode=ro" if self.read_only else str(self.path),
            timeout=10.0,
            isolation_level=None,
            uri=self.read_only,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=10000")
        if not self.read_only and not self._wal_enabled:
            mode = connection.execute("PRAGMA journal_mode").fetchone()
            if not mode or str(mode[0]).lower() != "wal":
                connection.execute("PRAGMA journal_mode=WAL")
            self._wal_enabled = True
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

    def _require_unfenced_target(self, connection, kind, request):
        """Serialize fresh queue admission with disposable-worker revocation."""
        instance = None
        if kind.startswith("authoring.") and request.get("grant_id"):
            row = connection.execute(
                "SELECT grant_json FROM authoring_sessions WHERE grant_id=?", (request["grant_id"],)
            ).fetchone()
            if row is not None:
                instance = json.loads(row["grant_json"]).get("instance")
        elif kind == "domain.garment":
            instance = request.get("approval_receipt", {}).get("scope", {}).get("instance")
        if type(instance) is dict:
            from ..generated_worker_lifecycle import require_worker_not_fenced

            require_worker_not_fenced(self.root, instance=instance, db=connection)

    def submit(self, kind: str, request: dict, *, job_id: str | None = None) -> dict:
        if type(kind) is not str or not kind.strip():
            raise ValueError("JOB_KIND_INVALID")
        if type(request) is not dict:
            raise ValueError("JOB_REQUEST_INVALID")
        identifier = job_id or str(uuid.uuid4())
        self._validate(identifier)
        now = self.clock()
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._require_unfenced_target(connection, kind, request)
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

    def submit_intent(
        self, kind: str, request: dict, *, intent_id: str, payload_sha256: str | None = None
    ) -> dict:
        """Insert the immutable intent and queued job in one transaction, or find it."""
        if type(kind) is not str or not kind.startswith("authoring."):
            raise ValueError("AUTHORING_JOB_KIND_INVALID")
        if type(intent_id) is not str or not intent_id or len(intent_id) > 256:
            raise ValueError("AUTHORING_INTENT_ID_INVALID")
        if type(request) is not dict:
            raise ValueError("AUTHORING_REQUEST_INVALID")
        payload, computed = _immutable_json({"kind": kind, "request": request})
        if payload_sha256 is not None and payload_sha256 != computed:
            raise ValueError("AUTHORING_PAYLOAD_HASH_MISMATCH")
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute(
                    "SELECT job_id,payload_sha256 FROM authoring_intents WHERE intent_id=?",
                    (intent_id,),
                ).fetchone()
                if existing:
                    if existing["payload_sha256"] != computed:
                        raise ValueError("AUTHORING_INTENT_PAYLOAD_CONFLICT")
                    identifier, duplicate = existing["job_id"], True
                else:
                    self._require_unfenced_target(connection, kind, request)
                    identifier, duplicate = str(uuid.uuid4()), False
                    now = self.clock()
                    connection.execute(
                        "INSERT INTO jobs(id,kind,request_json,state,created_at,updated_at) "
                        "VALUES(?,?,?,?,?,?)",
                        (identifier, kind, _immutable_json(request)[0], "queued", now, now),
                    )
                    connection.execute(
                        "INSERT INTO authoring_intents VALUES(?,?,?,?,?)",
                        (intent_id, computed, payload, identifier, now),
                    )
                    connection.execute(
                        "INSERT INTO authoring_parents(job_id,intent_id) VALUES(?,?)",
                        (identifier, intent_id),
                    )
                    self._event(
                        connection,
                        identifier,
                        "submitted",
                        {
                            "kind": kind,
                            "intent_id": intent_id,
                            "payload_sha256": computed,
                        },
                    )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return dict(
            self.status(identifier),
            duplicate=duplicate,
            intent_id=intent_id,
            payload_sha256=computed,
        )

    def submit_native_garment(self, request):
        """Atomic immutable ordinary-native intent; no native work or fixture grant."""
        intent_id = request.get("intent_id")
        if type(intent_id) is not str or not intent_id or len(intent_id) > 256:
            raise ValueError("NATIVE_GARMENT_INTENT_INVALID")
        payload, computed = _immutable_json(request)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM native_garment_intents WHERE intent_id=?", (intent_id,)
                ).fetchone()
                if row:
                    if row["payload_sha256"] != computed:
                        raise ValueError("NATIVE_GARMENT_INTENT_SCOPE_CONFLICT")
                    identifier = row["job_id"]
                else:
                    self._require_unfenced_target(connection, "domain.garment", request)
                    identifier, now = str(uuid.uuid4()), self.clock()
                    connection.execute(
                        'INSERT INTO jobs(id,kind,request_json,state,created_at,updated_at) '
                        "VALUES(?,?,?,'queued',?,?)",
                        (identifier, "domain.garment", payload, now, now),
                    )
                    connection.execute(
                        "INSERT INTO native_garment_intents VALUES(?,?,?)",
                        (intent_id, computed, identifier),
                    )
                    self._event(
                        connection,
                        identifier,
                        "submitted",
                        {
                            "kind": "domain.garment",
                            "intent_id": intent_id,
                            "payload_sha256": computed,
                        },
                    )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return dict(self.status(identifier), intent_id=intent_id, payload_sha256=computed)

    def find_native_garment(self, intent_id):
        with closing(self.connect()) as connection, connection:
            row = connection.execute(
                "SELECT * FROM native_garment_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
        return (
            dict(
                self.status(row["job_id"]),
                intent_id=intent_id,
                payload_sha256=row["payload_sha256"],
            )
            if row
            else None
        )

    def find_intent(self, intent_id: str, payload_sha256: str | None = None) -> dict | None:
        with closing(self.connect()) as connection, connection:
            row = connection.execute(
                "SELECT job_id,payload_sha256 FROM authoring_intents WHERE intent_id=?",
                (intent_id,),
            ).fetchone()
        if row is None:
            return None
        if payload_sha256 is not None and row["payload_sha256"] != payload_sha256:
            raise ValueError("AUTHORING_INTENT_PAYLOAD_CONFLICT")
        return dict(
            self.status(row["job_id"]), intent_id=intent_id, payload_sha256=row["payload_sha256"]
        )

    @staticmethod
    def _attempt_row(connection, attempt_id):
        row = connection.execute(
            "SELECT * FROM authoring_attempts WHERE id=?", (attempt_id,)
        ).fetchone()
        if row is None:
            raise LookupError("AUTHORING_ATTEMPT_NOT_FOUND")
        return row

    def inspect_attempt(self, attempt_id: str) -> dict:
        with closing(self.connect()) as connection, connection:
            row = dict(self._attempt_row(connection, attempt_id))
            rows = connection.execute(
                "SELECT * FROM authoring_dispatches WHERE attempt_id=? ORDER BY prepared_at,id",
                (attempt_id,),
            ).fetchall()
        row["context"] = json.loads(row.pop("context_json"))
        row["dispatches"] = [self._dispatch_dict(item) for item in rows]
        return row

    @staticmethod
    def _dispatch_dict(row) -> dict:
        result = dict(row)
        for source, target in (
            ("envelope_json", "envelope"),
            ("receipt_json", "receipt"),
            ("settlement_json", "settlement"),
        ):
            raw = result.pop(source)
            result[target] = json.loads(raw) if raw else None
        return result

    def begin_attempt(
        self, job_id: str, stage_id: str, *, context: dict, attempt_id: str | None = None
    ) -> dict:
        self._validate(job_id)
        if type(stage_id) is not str or not stage_id:
            raise ValueError("AUTHORING_STAGE_ID_INVALID")
        context = _authoring_context(context)
        identifier = attempt_id or str(uuid.uuid4())
        self._validate(identifier)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                parent = connection.execute(
                    "SELECT * FROM authoring_parents WHERE job_id=?", (job_id,)
                ).fetchone()
                job = self._row(connection, job_id)
                if parent is None or parent["current_attempt_id"] is not None:
                    raise ValueError("AUTHORING_ATTEMPT_ALREADY_EXISTS")
                if job["cancel_requested"] or job["state"] not in {"queued", "running"}:
                    raise ValueError("AUTHORING_PARENT_NOT_RUNNABLE")
                connection.execute(
                    "INSERT INTO authoring_attempts(id,parent_job_id,job_id,stage_id,context_json,"
                    "state,created_at) VALUES(?,?,?,?,?,?,?)",
                    (
                        identifier,
                        job_id,
                        job_id,
                        stage_id,
                        _immutable_json(context)[0],
                        "prepared",
                        self.clock(),
                    ),
                )
                connection.execute(
                    "UPDATE authoring_parents SET current_attempt_id=?,version=version+1 "
                    "WHERE job_id=? AND current_attempt_id IS NULL",
                    (identifier, job_id),
                )
                self._event(connection, job_id, "attempt_prepared", {"attempt_id": identifier})
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return self.inspect_attempt(identifier)

    def record_prepared(
        self,
        attempt_id: str,
        envelope: dict,
        *,
        dispatch_id: str | None = None,
        expected_version: int | None = None,
    ) -> dict:
        encoded, hashed = _immutable_json(envelope)
        request_id = envelope.get("request_id") if type(envelope) is dict else None
        self._validate(request_id)
        identifier = dispatch_id or str(uuid.uuid4())
        self._validate(identifier)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                attempt = self._attempt_row(connection, attempt_id)
                if expected_version is not None and attempt["version"] != expected_version:
                    raise ValueError("AUTHORING_ATTEMPT_VERSION_CONFLICT")
                parent = self._row(connection, attempt["parent_job_id"])
                active = connection.execute(
                    "SELECT current_attempt_id FROM authoring_parents WHERE job_id=?",
                    (attempt["parent_job_id"],),
                ).fetchone()
                if (
                    parent["cancel_requested"]
                    or parent["state"] in TERMINAL_STATES
                    or active is None
                    or active[0] != attempt_id
                    or attempt["state"] not in {"prepared", "running"}
                ):
                    raise ValueError("AUTHORING_ATTEMPT_NOT_RUNNABLE")
                pending = connection.execute(
                    "SELECT 1 FROM authoring_dispatches WHERE attempt_id=? AND state!='settled'",
                    (attempt_id,),
                ).fetchone()
                if pending:
                    raise ValueError("AUTHORING_DISPATCH_UNSETTLED")
                connection.execute(
                    "INSERT INTO authoring_dispatches(id,attempt_id,request_id,request_sha256,"
                    "envelope_json,state,prepared_at) VALUES(?,?,?,?,?,?,?)",
                    (identifier, attempt_id, request_id, hashed, encoded, "prepared", self.clock()),
                )
                connection.execute(
                    "UPDATE authoring_attempts SET state='running',version=version+1 WHERE id=?",
                    (attempt_id,),
                )
                self._event(
                    connection,
                    attempt["parent_job_id"],
                    "dispatch_prepared",
                    {
                        "dispatch_id": identifier,
                        "attempt_id": attempt_id,
                        "request_id": request_id,
                        "request_sha256": hashed,
                    },
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
            row = connection.execute(
                "SELECT * FROM authoring_dispatches WHERE id=?", (identifier,)
            ).fetchone()
        return self._dispatch_dict(row)

    def mark_dispatch(self, dispatch_id: str, state: str, *, expected_version: int) -> dict:
        transitions = {
            "publishing": {"prepared"},
            "published": {"publishing"},
            "entered": {"publishing", "published"},
        }
        timestamp = {"publishing": "publishing_at", "published": "sent_at", "entered": "entered_at"}
        if state not in transitions:
            raise ValueError("AUTHORING_DISPATCH_STATE_INVALID")
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM authoring_dispatches WHERE id=?", (dispatch_id,)
                ).fetchone()
                if (
                    row is None
                    or row["version"] != expected_version
                    or row["state"] not in transitions[state]
                ):
                    raise ValueError("AUTHORING_DISPATCH_VERSION_CONFLICT")
                if state == "publishing":
                    attempt = self._attempt_row(connection, row["attempt_id"])
                    parent = self._row(connection, attempt["parent_job_id"])
                    if parent["cancel_requested"] or parent["state"] in TERMINAL_STATES:
                        raise ValueError("AUTHORING_PARENT_NOT_RUNNABLE")
                connection.execute(
                    "UPDATE authoring_dispatches SET state=?,version=version+1,"
                    + timestamp[state]
                    + "=? WHERE id=? AND version=?",
                    (state, self.clock(), dispatch_id, expected_version),
                )
                connection.execute("COMMIT")
                row = connection.execute(
                    "SELECT * FROM authoring_dispatches WHERE id=?", (dispatch_id,)
                ).fetchone()
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return self._dispatch_dict(row)

    def pending_dispatches(self, *, limit: int = 20) -> list[dict]:
        _bounded_int(limit, 1, 200, "AUTHORING_PENDING_LIMIT_INVALID")
        with closing(self.connect()) as connection, connection:
            rows = connection.execute(
                "SELECT * FROM authoring_dispatches WHERE state!='settled' ORDER BY "
                'prepared_at,id LIMIT ?',
                (limit,),
            ).fetchall()
        return [self._dispatch_dict(row) for row in rows]

    def settle_attempt(
        self,
        attempt_id: str,
        *,
        request_id: str,
        receipt: dict,
        expected_version: int,
        validate_receipt,
    ) -> dict:
        """Adopt a correlated receipt once; this method never schedules native work.

        The trusted transport validator returns an authenticated projection, not a caller's
        approval boolean. The signed receipt itself remains immutable beside that projection.
        """
        if not callable(validate_receipt):
            raise ValueError("AUTHORING_RECEIPT_VALIDATOR_REQUIRED")
        encoded, _ = _immutable_json(receipt)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                attempt = self._attempt_row(connection, attempt_id)
                if attempt["version"] != expected_version:
                    raise ValueError("AUTHORING_ATTEMPT_VERSION_CONFLICT")
                dispatch = connection.execute(
                    "SELECT * FROM authoring_dispatches WHERE attempt_id=? AND request_id=?",
                    (attempt_id, request_id),
                ).fetchone()
                if dispatch is None:
                    raise ValueError("AUTHORING_RECEIPT_REQUEST_MISMATCH")
                if dispatch["state"] == "settled":
                    raise ValueError("AUTHORING_ATTEMPT_ALREADY_SETTLED")
                envelope = json.loads(dispatch["envelope_json"])
                context = json.loads(attempt["context_json"])
                projection = validate_receipt(envelope, receipt, context)
                if (
                    type(projection) is not dict
                    or projection.get("authenticated") is not True
                    or projection.get("request_id") != request_id
                    or type(projection.get("native_started")) is not bool
                    or projection.get("effect_state")
                    not in {"none", "partial", "applied", "unknown"}
                    or projection.get("postcondition_state")
                    not in {
                        "passed",
                        "failed",
                        "not_checked",
                        "not_applicable",
                        "unavailable",
                    }
                ):
                    raise ValueError("AUTHORING_RECEIPT_UNVERIFIED")
                status = projection.get("status")
                if status not in {
                    "ok",
                    "error",
                    "precondition_failed",
                    "unknown_outcome",
                    "cancelled",
                }:
                    raise ValueError("AUTHORING_SETTLEMENT_STATUS_INVALID")
                unknown = (
                    status == "unknown_outcome"
                    or projection["effect_state"] == "unknown"
                    or (
                        status == "ok"
                        and projection["postcondition_state"] not in {"passed", "not_applicable"}
                    )
                )
                state = "unknown" if unknown else "confirmed" if status == "ok" else "failed"
                parent = self._row(connection, attempt["parent_job_id"])
                # Cancellation changes the parent projection, never the actual native receipt.
                if parent["cancel_requested"] and not unknown:
                    state = "cancelled"
                connection.execute(
                    "UPDATE authoring_dispatches SET state=?,version=version+1,"
                    "receipt_json=?,settlement_json=? WHERE id=?",
                    (
                        "observing" if unknown else "settled",
                        encoded,
                        _immutable_json(projection)[0],
                        dispatch["id"],
                    ),
                )
                connection.execute(
                    "UPDATE authoring_attempts SET state=?,version=version+1,settled_at=? "
                    "WHERE id=? AND version=?",
                    (state, self.clock(), attempt_id, expected_version),
                )
                from ..shared.calibration_scope import settle_calibration_lease

                settle_calibration_lease(connection, request_id=request_id, projection=projection)
                if state == "cancelled":
                    result = {
                        "status": "cancelled",
                        "job_state": "cancelled",
                        "effect_state": projection["effect_state"],
                        "native_receipt": receipt,
                        "settlement": projection,
                    }
                    connection.execute(
                        "UPDATE jobs SET state='cancelled',result_json=?,updated_at=? WHERE id=?",
                        (_immutable_json(result)[0], self.clock(), attempt["parent_job_id"]),
                    )
                self._event(
                    connection,
                    attempt["parent_job_id"],
                    "attempt_settled",
                    {
                        "attempt_id": attempt_id,
                        "request_id": request_id,
                        "state": state,
                        "receipt_sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
                    },
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return self.inspect_attempt(attempt_id)

    def create_continuation(
        self,
        attempt_id: str,
        *,
        expected_version: int,
        context: dict,
        validate_context,
    ) -> dict:
        """CAS a verified prefix into one new queued attempt; never replay its dispatch."""
        from ..shared.codec import canonical_bytes

        if not callable(validate_context):
            raise ValueError("AUTHORING_CONTEXT_VALIDATOR_REQUIRED")
        context = _authoring_context(context)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                previous = self._attempt_row(connection, attempt_id)
                if previous["version"] != expected_version or previous["state"] != "confirmed":
                    raise ValueError("AUTHORING_CONTINUATION_UNCONFIRMED")
                parent = self._row(connection, previous["parent_job_id"])
                active = connection.execute(
                    "SELECT * FROM authoring_parents WHERE job_id=?", (parent["id"],)
                ).fetchone()
                if (
                    parent["cancel_requested"]
                    or parent["state"] in {"cancelled", "completed", "failed"}
                    or active["current_attempt_id"] != attempt_id
                ):
                    raise ValueError("AUTHORING_CONTINUATION_PARENT_STOPPED")
                rows = connection.execute(
                    "SELECT * FROM authoring_dispatches WHERE attempt_id=?", (attempt_id,)
                ).fetchall()
                if not rows or any(row["state"] != "settled" for row in rows):
                    raise ValueError("AUTHORING_CONTINUATION_DISPATCH_UNSETTLED")
                settlement = json.loads(rows[-1]["settlement_json"])
                old = json.loads(previous["context_json"])
                fixed = (
                    "compiled_plan_sha256",
                    "capability_key",
                    "document_identity",
                    "document_epoch",
                    "owner_generation",
                    "grant_id",
                )
                if canonical_bytes({key: context[key] for key in fixed}) != canonical_bytes(
                    {key: old[key] for key in fixed}
                ):
                    raise ValueError("AUTHORING_CONTINUATION_CONTEXT_CHANGED")
                prefix = settlement.get("confirmed_prefix")
                next_index = settlement.get("next_index")
                if (
                    type(prefix) is not list
                    or canonical_bytes(prefix[: len(old["confirmed_prefix"])])
                    != canonical_bytes(old["confirmed_prefix"])
                    or len(prefix) <= len(old["confirmed_prefix"])
                    or type(next_index) is not int
                    or not old["slice_start"] < next_index <= old["slice_end"]
                    or context["slice_start"] != next_index
                    or canonical_bytes(context["confirmed_prefix"]) != canonical_bytes(prefix)
                    or canonical_bytes(context["carry"]) != canonical_bytes(settlement.get("carry"))
                ):
                    raise ValueError("AUTHORING_CONTINUATION_PREFIX_INVALID")
                observed = validate_context(old, context, settlement)
                if (
                    type(observed) is not dict
                    or canonical_bytes(
                        {key: observed.get(key) for key in (*fixed, "confirmed_prefix", "carry")}
                    )
                    != canonical_bytes(
                        {key: context[key] for key in (*fixed, "confirmed_prefix", "carry")}
                    )
                    or any(
                        observed.get(key) is not True
                        for key in ("grant_valid", "ownership_valid", "prefix_valid")
                    )
                ):
                    raise ValueError("AUTHORING_CONTINUATION_CONTEXT_UNVERIFIED")
                child_id, identifier = str(uuid.uuid4()), str(uuid.uuid4())
                request = json.loads(parent["request_json"])
                request["authoring_continuation"] = {
                    "parent_job_id": parent["id"],
                    "attempt_id": identifier,
                    "previous_attempt_id": attempt_id,
                    "context": context,
                }
                now = self.clock()
                connection.execute(
                    'INSERT INTO jobs(id,kind,request_json,state,created_at,updated_at) '
                    'VALUES(?,?,?,?,?,?)',
                    (child_id, parent["kind"], _immutable_json(request)[0], "queued", now, now),
                )
                connection.execute(
                    'INSERT INTO '
                    'authoring_attempts(id,parent_job_id,job_id,previous_attempt_id,stage_id,'
                    "context_json,state,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (
                        identifier,
                        parent["id"],
                        child_id,
                        attempt_id,
                        previous["stage_id"],
                        _immutable_json(context)[0],
                        "prepared",
                        now,
                    ),
                )
                connection.execute(
                    "UPDATE authoring_parents SET current_attempt_id=?,version=version+1 "
                    "WHERE job_id=? AND current_attempt_id=?",
                    (identifier, parent["id"], attempt_id),
                )
                # The parent observes its newly queued child. Its old attempt stays immutable;
                # the unknown legacy job is never put back into the native queue.
                connection.execute(
                    "UPDATE jobs SET state='running',updated_at=? WHERE id=?",
                    (now, parent["id"]),
                )
                self._event(connection, child_id, "submitted", {"parent_job_id": parent["id"]})
                self._event(
                    connection,
                    parent["id"],
                    "continuation_created",
                    {
                        "attempt_id": identifier,
                        "job_id": child_id,
                        "previous_attempt_id": attempt_id,
                    },
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return self.inspect_attempt(identifier)

    def status(self, job_id: str) -> dict:
        self._validate(job_id)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN")
            row = self._row(connection, job_id)
            pending, version = connection.execute(
                "SELECT COUNT(*), COALESCE(MAX(seq), 0) FROM events WHERE job_id=?", (job_id,)
            ).fetchone()
            return {
                "job_id": row["id"],
                "kind": row["kind"],
                "state": row["state"],
                "cancel_requested": bool(row["cancel_requested"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "events": pending,
                "version": version,
                "request": json.loads(row["request_json"]),
                "result": json.loads(row["result_json"]) if row["result_json"] else None,
                "settled_receipts": self.settled_receipts(job_id, connection=connection),
            }

    def public_status(
        self,
        job_id: str,
        *,
        max_bytes: int = MAX_FRAME_BYTES,
        wait_ms: int = 0,
        after_version: int | None = None,
        detail: str = "summary",
        fields: list[str] | None = None,
        steps: list[int] | None = None,
    ) -> dict:
        """Wait for a change from after_version, or from the first observed version.

        With no cursor, zero-wait and already-terminal reads return immediately.
        An unchanged nonterminal snapshot waits up to wait_ms and then returns
        the same compact unchanged envelope as an explicit cursor read.
        """
        self._validate(job_id)
        _bounded_int(wait_ms, 0, MAX_STATUS_WAIT_MS, "JOB_WAIT_INVALID")
        if after_version is not None:
            _bounded_int(after_version, 0, 2**63 - 1, "JOB_VERSION_INVALID")
        _selection(detail, fields, steps)
        budget = _response_budget(max_bytes)
        deadline = time.monotonic() + wait_ms / 1000
        baseline = after_version
        while True:
            with closing(self.connect()) as connection, connection:
                row = connection.execute(
                    "SELECT state, (SELECT COALESCE(MAX(seq), 0) FROM events WHERE job_id=jobs.id) "
                    "AS version FROM jobs WHERE id=?",
                    (job_id,),
                ).fetchone()
            if row is None:
                raise LookupError("JOB_NOT_FOUND")
            if baseline is not None and baseline > row["version"]:
                raise ValueError("JOB_VERSION_AHEAD")
            if baseline is None and wait_ms and row["state"] not in TERMINAL_STATES:
                baseline = row["version"]
            if baseline is None or row["version"] != baseline:
                return public_job_status(
                    self.status(job_id),
                    max_bytes=budget,
                    detail=detail,
                    fields=fields,
                    steps=steps,
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0 or row["state"] in TERMINAL_STATES:
                answer = {
                    "job_id": job_id,
                    "state": row["state"],
                    "version": row["version"],
                    "unchanged": True,
                    **_lifetime(),
                    "next_poll": None
                    if row["state"] in TERMINAL_STATES
                    else {
                        "after_version": row["version"],
                        "wait_ms": MAX_STATUS_WAIT_MS,
                    },
                }
                if len(_json_bytes(answer)) > budget:
                    raise ValueError("PUBLIC_RESPONSE_LIMIT_TOO_SMALL")
                return answer
            time.sleep(min(0.05, remaining))

    def wait_for_terminal(
        self,
        job_id: str,
        *,
        wait_ms: int,
        max_bytes: int = MAX_FRAME_BYTES,
        fields: list[str] | None = None,
    ) -> dict:
        """Local client wait only: never claim, dispatch or replay the durable job."""
        _bounded_int(wait_ms, 0, MAX_SUBMIT_WAIT_MS, "JOB_WAIT_INVALID")
        deadline = time.monotonic() + wait_ms / 1000
        while True:
            with closing(self.connect()) as connection, connection:
                row = connection.execute(
                    "SELECT state FROM jobs WHERE id=?", (self._validate(job_id),)
                ).fetchone()
            if row is None:
                raise LookupError("JOB_NOT_FOUND")
            remaining = deadline - time.monotonic()
            if row["state"] in TERMINAL_STATES or remaining <= 0:
                selected = fields if row["state"] in TERMINAL_STATES else None
                return self.public_status(
                    job_id,
                    max_bytes=max_bytes,
                    detail="selected" if selected else "summary",
                    fields=selected,
                )
            time.sleep(min(0.05, remaining))

    def record_progress(self, job_id: str, phase: str, payload: dict) -> dict:
        """Persist a code-owned phase prefix without settling or replaying the job."""
        self._validate(job_id)
        if type(phase) is not str or not phase.strip():
            raise ValueError("JOB_PROGRESS_PHASE_INVALID")
        if type(payload) is not dict:
            raise ValueError("JOB_PROGRESS_PAYLOAD_INVALID")
        with closing(self.connect()) as connection, connection:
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
                self._event(connection, job_id, "progress", {"phase": phase})
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
        return {"recorded": True, "job_id": job_id, "phase": phase, "state": "running"}

    def _content_snapshot(self, job_id: str, field: str) -> dict:
        """Cache canonical bytes once per durable revision; entries are immutable.

        A cache miss reads a consistent SQLite snapshot, then writes its canonical
        content after releasing the read transaction. Concurrent worker changes
        therefore cannot upgrade a stale read transaction or change cached bytes.
        """
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT state, updated_at, result_json IS NOT NULL AS result_available, "
                "(SELECT COALESCE(MAX(seq), 0) FROM events WHERE job_id=jobs.id) AS version "
                "FROM jobs WHERE id=?",
                (job_id,),
            ).fetchone()
            if row is None:
                raise LookupError("JOB_NOT_FOUND")
            # Include updated_at for a legacy resident writer that saved progress
            # without appending the progress event used by current writers.
            version = (
                "0" if field in {"request", "kind"} else f"{row['version']}:{row['updated_at']!r}"
            )
            if field == "settled_receipts":
                version = connection.execute(
                    'SELECT COALESCE(MAX(seq), 0) FROM events WHERE job_id=? AND '
                    "kind='receipt_settled'",
                    (job_id,),
                ).fetchone()[0]
            metadata = {"job_id": job_id, "field": field, "version": version, "state": row["state"]}
            if field == "result" and not row["result_available"]:
                return dict(metadata, available=False)
            cached = connection.execute(
                'SELECT sha256, byte_length FROM job_content WHERE job_id=? AND field=? AND '
                'version=?',
                (job_id, field, version),
            ).fetchone()
            if cached is not None:
                return dict(
                    metadata,
                    available=True,
                    sha256=cached["sha256"],
                    byte_length=cached["byte_length"],
                )
            if field == "settled_receipts":
                value = self._settled_rows(connection, job_id)
            else:
                column = {"request": "request_json", "result": "result_json", "kind": "kind"}[field]
                raw = connection.execute(
                    f"SELECT {column} FROM jobs WHERE id=?", (job_id,)
                ).fetchone()[0]
                value = raw if field == "kind" else json.loads(raw)
        content = _json_bytes(value)
        digest = hashlib.sha256(content).hexdigest()
        with closing(self.connect()) as connection, connection:
            connection.execute(
                'INSERT OR IGNORE INTO job_content(job_id, field, version, content, sha256, '
                'byte_length) '
                "VALUES(?,?,?,?,?,?)",
                (job_id, field, version, content, digest, len(content)),
            )
        return dict(metadata, available=True, sha256=digest, byte_length=len(content))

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
        metadata = self._content_snapshot(job_id, field)
        state = metadata["state"]
        if not metadata["available"]:
            if offset or sha256 is not None:
                raise ValueError("JOB_RESULT_NOT_AVAILABLE")
            answer = {
                "job_id": job_id,
                "state": state,
                "field": field,
                "status": "unavailable" if state in TERMINAL_STATES else "pending",
                "available": False,
                "sha256": None,
                "byte_length": 0,
            }
            if len(_json_bytes(answer)) > budget:
                raise ValueError("PUBLIC_RESPONSE_LIMIT_TOO_SMALL")
            return answer
        content_hash = metadata["sha256"]
        byte_length = metadata["byte_length"]
        if sha256 is not None and sha256 != content_hash:
            raise ValueError("JOB_CONTENT_CHANGED")
        if offset > byte_length:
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
            "byte_length": byte_length,
            "offset": offset,
            "length": 0,
            "next_offset": offset,
            "eof": offset == byte_length,
            "data": "",
        }
        # Base64 expands three bytes to four. Reserve metadata digit growth too,
        # respecting a smaller configured frame without increasing the global cap.
        frame_chunk_limit = max(0, (budget - len(_json_bytes(answer)) - 64) // 4 * 3)
        size = min(limit, frame_chunk_limit, byte_length - offset)
        if size == 0 and offset != byte_length:
            raise ValueError("PUBLIC_RESPONSE_LIMIT_TOO_SMALL")
        with closing(self.connect()) as connection, connection:
            chunk = connection.execute(
                'SELECT substr(content, ?, ?) FROM job_content WHERE job_id=? AND field=? '
                'AND version=?',
                (offset + 1, size, job_id, field, metadata["version"]),
            ).fetchone()[0]
        answer.update(
            length=len(chunk),
            next_offset=offset + len(chunk),
            eof=offset + len(chunk) == byte_length,
            data=base64.b64encode(chunk).decode("ascii"),
        )
        if len(_json_bytes(answer)) > budget:
            raise ValueError("PUBLIC_RESPONSE_LIMIT_TOO_SMALL")
        return answer

    def events(self, job_id: str, *, after: int = 0) -> list[dict]:
        self._validate(job_id)
        with closing(self.connect()) as connection, connection:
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

    def events_page(
        self,
        job_id: str,
        *,
        after: int = 0,
        limit: int = DEFAULT_EVENT_LIMIT,
        cursor: int | None = None,
        max_bytes: int = MAX_FRAME_BYTES,
    ) -> dict:
        """Bounded public event summaries; internal events() keeps full receipts."""
        self._validate(job_id)
        _bounded_int(after, 0, 2**63 - 1, "JOB_EVENT_CURSOR_INVALID")
        _bounded_int(limit, 1, MAX_EVENT_LIMIT, "JOB_EVENT_LIMIT_INVALID")
        if cursor is not None:
            _bounded_int(cursor, 0, 2**63 - 1, "JOB_EVENT_CURSOR_INVALID")
            if after not in (0, cursor):
                raise ValueError("JOB_EVENT_CURSOR_CONFLICT")
            after = cursor
        budget = min(_response_budget(max_bytes), SELECTED_BYTES)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN")
            if connection.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone() is None:
                raise LookupError("JOB_NOT_FOUND")
            rows = connection.execute(
                "SELECT seq, at, kind, detail_json FROM events WHERE job_id=? AND seq>? "
                "ORDER BY seq LIMIT ?",
                (job_id, after, limit + 1),
            ).fetchall()
        answer = {
            "job_id": job_id,
            "events": [],
            "next_cursor": after,
            "has_more": len(rows) > limit,
        }
        if len(_json_bytes(answer)) > budget:
            raise ValueError("PUBLIC_RESPONSE_LIMIT_TOO_SMALL")
        for row in rows[:limit]:
            raw = json.loads(row["detail_json"]) if row["detail_json"] else None
            detail = _project_fields(
                raw, (*RESULT_FIELDS, "state", "phase", "kind", "origin", "observed_by")
            )
            if type(raw) is dict:
                for carrier in ("detail", "projection"):
                    nested = _project_fields(raw.get(carrier), RESULT_FIELDS)
                    if nested:
                        detail[carrier + "_summary"] = nested
            event = {
                "seq": row["seq"],
                "at": row["at"],
                "kind": row["kind"][:128],
                "detail": detail or None,
            }
            previous = answer["next_cursor"]
            answer["events"].append(event)
            answer["next_cursor"] = row["seq"]
            if len(_json_bytes(answer)) > budget:
                answer["events"].pop()
                answer["next_cursor"] = previous
                answer["has_more"] = True
                if not answer["events"]:
                    raise ValueError("PUBLIC_RESPONSE_LIMIT_TOO_SMALL")
                break
        return answer

    def cancel(self, job_id: str) -> dict:
        self._validate(job_id)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(connection, job_id)
                authoring = connection.execute(
                    "SELECT 1 FROM authoring_parents WHERE job_id=?", (job_id,)
                ).fetchone()
                if row["state"] in TERMINAL_STATES and not (
                    authoring and row["state"] == "unknown"
                ):
                    self._event(connection, job_id, "cancel_ignored", {"state": row["state"]})
                elif row["cancel_requested"]:
                    self._event(connection, job_id, "cancel_duplicate", None)
                else:
                    connection.execute(
                        "UPDATE jobs SET cancel_requested=1, updated_at=? WHERE id=?",
                        (self.clock(), job_id),
                    )
                    self._event(connection, job_id, "cancel_requested", None)
                    if authoring:
                        # A queued, never-dispatched parent can settle cancellation immediately.
                        dispatched = connection.execute(
                            "SELECT 1 FROM authoring_dispatches d JOIN authoring_attempts a "
                            "ON a.id=d.attempt_id WHERE a.parent_job_id=? LIMIT 1",
                            (job_id,),
                        ).fetchone()
                        if row["state"] == "queued" and not dispatched:
                            connection.execute(
                                "UPDATE jobs SET state='cancelled' WHERE id=?", (job_id,)
                            )
                        children = connection.execute(
                            "SELECT DISTINCT job_id FROM authoring_attempts WHERE parent_job_id=? "
                            "AND job_id!=?",
                            (job_id, job_id),
                        ).fetchall()
                        for child in children:
                            connection.execute(
                                "UPDATE jobs SET cancel_requested=1,state=CASE WHEN state='queued' "
                                "THEN 'cancelled' ELSE state END,updated_at=? WHERE id=? "
                                "AND state NOT IN ('completed','failed','cancelled')",
                                (self.clock(), child["job_id"]),
                            )
                        # A cancelled queued parent or a parent between confirmed
                        # slices has no worker left to release its idle owner.
                        # Never infer this from queue absence: every dispatch must
                        # already have an authenticated settlement (or none exist).
                        request = json.loads(row["request_json"])
                        unsettled = connection.execute(
                            "SELECT 1 FROM authoring_dispatches d JOIN authoring_attempts a "
                            'ON a.id=d.attempt_id WHERE a.parent_job_id=? AND '
                            "d.state!='settled' LIMIT 1",
                            (job_id,),
                        ).fetchone()
                        owner = connection.execute(
                            "SELECT * FROM authoring_owners WHERE grant_id=?",
                            (request.get("grant_id"),),
                        ).fetchone()
                        if (
                            not unsettled
                            and owner
                            and owner["state"] == "idle"
                            and owner["active_request"] is None
                        ):
                            last = connection.execute(
                                'SELECT d.receipt_json,d.settlement_json FROM '
                                'authoring_dispatches d '
                                "JOIN authoring_attempts a ON a.id=d.attempt_id "
                                'WHERE a.parent_job_id=? ORDER BY d.prepared_at DESC,d.id '
                                'DESC LIMIT 1',
                                (job_id,),
                            ).fetchone()
                            settlement = (
                                json.loads(last["settlement_json"])
                                if last and last["settlement_json"]
                                else {}
                            )
                            prefix = settlement.get("confirmed_prefix", [])
                            projections = [
                                json.loads(item[0])
                                for item in connection.execute(
                                    'SELECT d.settlement_json FROM authoring_dispatches d '
                                    'JOIN authoring_attempts a '
                                    'ON a.id=d.attempt_id WHERE a.parent_job_id=? AND '
                                    'd.settlement_json IS NOT NULL',
                                    (job_id,),
                                )
                            ]
                            result = {
                                "status": "ok",
                                "job_state": "cancelled",
                                "native_started": any(
                                    p.get("native_started") is True for p in projections
                                ),
                                "effect_state": "partial"
                                if any(
                                    p.get("effect_state") in {"applied", "partial"}
                                    for p in projections
                                )
                                else "none",
                                "confirmed_prefix": prefix,
                                "automatic_retry_allowed": False,
                            }
                            if last and last["receipt_json"]:
                                receipt = json.loads(last["receipt_json"])
                                result[
                                    "transport_receipt"
                                    if settlement.get("receipt_kind") == "transport_publication"
                                    else "native_receipt"
                                ] = receipt
                            connection.execute(
                                "UPDATE authoring_owners SET state='released' WHERE grant_id=? "
                                "AND state='idle' AND active_request IS NULL",
                                (owner["grant_id"],),
                            )
                            connection.execute(
                                "UPDATE jobs SET state='cancelled',result_json=? WHERE id=?",
                                (_immutable_json(result)[0], job_id),
                            )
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
        with closing(self.connect()) as connection, connection:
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
        with closing(self.connect()) as connection, connection:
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
        with closing(self.connect()) as connection, connection:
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
        with closing(self.connect()) as connection, connection:
            row = connection.execute("SELECT value FROM meta WHERE key='leader_epoch'").fetchone()
        return int(row["value"]) if row is not None else 0

    def latest_ownership_event_at(self, instance_key: str, kinds: tuple[str, ...]) -> float | None:
        """Newest recorded ownership event of the given kinds; None when none was recorded."""
        if not kinds:
            return None
        placeholders = ",".join("?" for _ in kinds)
        with closing(self.connect()) as connection, connection:
            row = connection.execute(
                "SELECT MAX(at) AS latest FROM ownership_events WHERE instance_key=? "
                "AND kind IN (" + placeholders + ")",
                (instance_key, *kinds),
            ).fetchone()
        return None if row is None or row["latest"] is None else float(row["latest"])

    def claim_next(self) -> dict | None:
        """Atomically move the oldest queued job to running; None when nothing is queued."""
        with closing(self.connect()) as connection, connection:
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

    def reconcile_generated_finalizer(self, job_id, expected_result, result) -> bool:
        """CAS a stopped finalizer's pure, original-record completion projection.

        This never queues a request or resumes a running worker. The caller
        authenticates the settled native/consumer records before this commit.
        """
        from ..shared.codec import canonical_bytes

        self._validate(job_id)
        state = "completed" if result.get("status") == "completed" else "failed"
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(connection, job_id)
                previous = json.loads(row["result_json"]) if row["result_json"] else None
                if (
                    row["kind"] != "domain.garment.generated_finalize"
                    or row["state"] != "unknown"
                    or row["cancel_requested"]
                    or canonical_bytes(previous) != canonical_bytes(expected_result)
                ):
                    connection.execute("ROLLBACK")
                    return False
                connection.execute(
                    'UPDATE jobs SET state=?,result_json=?,updated_at=? WHERE id=? AND '
                    "state='unknown'",
                    (state, json.dumps(result, sort_keys=True), self.clock(), job_id),
                )
                self._event(
                    connection,
                    job_id,
                    "generated_finalizer_projection_reconciled",
                    {"state": state, "native_replayed": False, "consumer_replayed": False},
                )
                connection.execute("COMMIT")
                return True
            except Exception:
                connection.execute("ROLLBACK")
                raise

    def transition(
        self, job_id: str, state: str, *, result: dict | None = None, detail: dict | None = None
    ) -> dict:
        self._validate(job_id)
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(connection, job_id)
                authoring = row["kind"].startswith("authoring.")
                if authoring and row["state"] == "cancelled":
                    state = "cancelled"
                    if result is not None:
                        previous = json.loads(row["result_json"]) if row["result_json"] else {}
                        result = {**previous, "late_result": result}
                elif authoring and row["cancel_requested"] and state in {"completed", "failed"}:
                    # The worker settled its real result; cancellation prevents the next stage.
                    state = "cancelled"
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
