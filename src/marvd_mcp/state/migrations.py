"""Sequential schema migrations: v3 state stays, v4 execution tables are added (N02 / 04.B).

The work order forbids dropping or converting the existing tables. Migration 3 -> 4 only creates
the execution tables the v4 wire needs, records itself in ``schema_migrations`` and bumps
``PRAGMA user_version``. A backup copy of the database file is taken before the first migration of
an existing file so the previous revision can be inspected later.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

TARGET_VERSION = 4

V4_TABLES: dict[str, str] = {
    "commands_v4": """CREATE TABLE IF NOT EXISTS commands_v4 (
        request_id TEXT PRIMARY KEY, command_sha256 TEXT NOT NULL UNIQUE, raw_bytes BLOB NOT NULL,
        instance_process_key TEXT NOT NULL, plugin_nonce TEXT NOT NULL, job_id TEXT NOT NULL,
        step_id TEXT NOT NULL, broker_id TEXT NOT NULL, epoch INTEGER NOT NULL,
        permit_id TEXT NOT NULL UNIQUE, policy_hash TEXT NOT NULL, document_id TEXT NOT NULL,
        document_generation INTEGER NOT NULL, state TEXT NOT NULL, version_counter INTEGER NOT NULL
        DEFAULT 0, native_return_kind TEXT, receipt_hash TEXT, created_at REAL NOT NULL,
        updated_at REAL NOT NULL)""",
    "permits_v4": """CREATE TABLE IF NOT EXISTS permits_v4 (
        permit_id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, command_sha256 TEXT NOT NULL,
        physical_instance_key TEXT NOT NULL, broker_id TEXT NOT NULL, epoch INTEGER NOT NULL,
        job_id TEXT NOT NULL, step_id TEXT NOT NULL, document_generation INTEGER NOT NULL,
        grant_hash TEXT NOT NULL, expires_at REAL NOT NULL, state TEXT NOT NULL,
        entered_at REAL)""",
    "execution_events_v4": """CREATE TABLE IF NOT EXISTS execution_events_v4 (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL, at REAL NOT NULL,
        kind TEXT NOT NULL, detail_json TEXT)""",
    "receipts_v4": """CREATE TABLE IF NOT EXISTS receipts_v4 (
        request_id TEXT PRIMARY KEY, command_sha256 TEXT NOT NULL, receipt_hash TEXT NOT NULL,
        receipt_json TEXT NOT NULL, native_entry_state TEXT NOT NULL, transport_state TEXT NOT NULL,
        api_outcome TEXT NOT NULL, effect_state TEXT NOT NULL, conflicting INTEGER NOT NULL
        DEFAULT 0, written_at REAL NOT NULL)""",
    "document_sessions_v4": """CREATE TABLE IF NOT EXISTS document_sessions_v4 (
        session_key TEXT PRIMARY KEY, document_id TEXT NOT NULL, generation INTEGER NOT NULL,
        physical_instance_key TEXT NOT NULL, plugin_nonce TEXT NOT NULL, canonical_path TEXT,
        artifact_id TEXT, opened_at REAL NOT NULL, last_seen_at REAL NOT NULL)""",
    "automatic_decisions_v1": """CREATE TABLE IF NOT EXISTS automatic_decisions_v1 (
        decision_id TEXT PRIMARY KEY, kind TEXT NOT NULL, request_id TEXT, at REAL NOT NULL,
        detail_json TEXT NOT NULL)""",
}
V4_INDEXES = (
    "CREATE INDEX IF NOT EXISTS commands_v4_state ON commands_v4(state)",
    "CREATE INDEX IF NOT EXISTS execution_events_v4_request "
    "ON execution_events_v4(request_id, seq)",
)
MIGRATIONS_TABLE = """CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY, applied_at REAL NOT NULL, note TEXT NOT NULL)"""


def backup_database(path: Path, *, from_version: int) -> Path | None:
    """Copy the database (and its WAL) before the first migration of an existing file."""
    if not path.is_file() or from_version == 0:
        return None
    target = path.with_suffix(path.suffix + f".v{from_version}-backup-{int(time.time())}")
    shutil.copy2(path, target)
    wal = Path(str(path) + "-wal")
    if wal.is_file():
        shutil.copy2(wal, Path(str(target) + "-wal"))
    return target


def migration_4(
    db,
    *,
    now: float,
    note: str = "v4 execution tables (commands/permits/receipts)",
    record: bool = True,
) -> None:
    """Create the v4 tables and record the migration inside the caller's transaction."""
    for statement in V4_TABLES.values():
        db.execute(statement)
    for statement in V4_INDEXES:
        db.execute(statement)
    db.execute(MIGRATIONS_TABLE)
    if record:
        db.execute(
            "INSERT OR IGNORE INTO schema_migrations(version, applied_at, note) VALUES(?,?,?)",
            (TARGET_VERSION, now, note),
        )


def applied_migrations(db) -> dict[int, str]:
    db.execute(MIGRATIONS_TABLE)
    return {
        int(row[0]): str(row[1])
        for row in db.execute("SELECT version, note FROM schema_migrations")
    }
