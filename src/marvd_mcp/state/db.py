"""Short FULL-synchronous SQLite transactions; never enclose native or trigger calls."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path


class StateConflict(RuntimeError):
    pass


class InstanceBusy(StateConflict):
    pass


class StateDatabase:
    def __init__(
        self,
        path: Path,
        *,
        clock: Callable[[], float],
        busy_timeout: float = 0.0,
        read_only: bool = False,
    ):
        self.path = Path(path).resolve()
        self.clock = clock
        self.read_only = read_only
        if (
            isinstance(busy_timeout, bool)
            or not isinstance(busy_timeout, (int, float))
            or not math.isfinite(busy_timeout)
            or busy_timeout < 0
        ):
            raise ValueError("Database timeout must be finite and nonnegative")
        self.busy_timeout = busy_timeout
        if read_only:
            if not self.path.is_file():
                raise FileNotFoundError(self.path)
            self.migration_backup = None
            with self.connection() as db:
                if db.execute('PRAGMA user_version').fetchone()[0] != 4:
                    raise StateConflict('Read-only inspection requires an existing v4 database')
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.migration_backup: Path | None = None
        if self.path.is_file():
            # A resident dispatcher opens this store for successive requests.
            # An already committed v4/WAL schema needs no writer transaction
            # merely to construct another accessor. Keep the fail-fast/bounded
            # timeout selected by its caller; migrations still use the path below.
            existing = sqlite3.connect(
                self.path.as_uri() + '?mode=ro', uri=True, timeout=self.busy_timeout
            )
            try:
                ready = (
                    existing.execute('PRAGMA user_version').fetchone()[0] == 4
                    and existing.execute('PRAGMA journal_mode').fetchone()[0].lower() == 'wal'
                )
            finally:
                existing.close()
            if ready:
                return
        # Two processes share this file: the broker reads it while a v4 command is in flight and
        # the kernel writes its entry. In rollback-journal mode every reader blocks that write,
        # which is how a transient lock silently skipped commands (measured 2026-09-23). WAL is
        # the mode the broker's own job store already uses; the setting is persistent in the file,
        # so the kernel inherits it without a change of its own.
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
        with self.transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 3, 4):
                raise StateConflict("Not a v3 state database; inventory legacy state separately")
            existing = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            if version == 0 and existing:
                raise StateConflict("Refusing to initialize v3 in an existing database")
            for statement in (
                """CREATE TABLE IF NOT EXISTS writers (
                    instance_key TEXT PRIMARY KEY, identity BLOB NOT NULL,
                    owner_token TEXT UNIQUE NOT NULL, session_id TEXT NOT NULL,
                    claimed_at REAL NOT NULL, lease_until REAL NOT NULL,
                    recovery_required INTEGER NOT NULL DEFAULT 0)""",
                """CREATE TABLE IF NOT EXISTS actions (
                    id TEXT PRIMARY KEY, action_hash TEXT NOT NULL, payload BLOB NOT NULL,
                    request_id TEXT UNIQUE NOT NULL, callback_id TEXT UNIQUE NOT NULL,
                    job_id TEXT UNIQUE NOT NULL, monitor_id TEXT UNIQUE NOT NULL,
                    expires_at REAL NOT NULL, state TEXT NOT NULL,
                    approval_id TEXT UNIQUE, approval_basis TEXT, result BLOB,
                    observation_cancelled INTEGER NOT NULL DEFAULT 0)""",
                """CREATE TABLE IF NOT EXISTS requests (
                    id TEXT PRIMARY KEY, instance_key TEXT NOT NULL, owner_token TEXT NOT NULL,
                    prepared_action_id TEXT UNIQUE NOT NULL, payload BLOB NOT NULL,
                    state TEXT NOT NULL, native_started INTEGER NOT NULL DEFAULT 0,
                    receipt BLOB, reason_code TEXT, updated_at REAL NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS journal (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL,
                    state TEXT NOT NULL, recorded_at REAL NOT NULL, reason_code TEXT)""",
                "CREATE INDEX IF NOT EXISTS request_instance ON requests(instance_key)",
                """CREATE TABLE IF NOT EXISTS recovery_decisions (
                    request_id TEXT PRIMARY KEY, decision_id TEXT UNIQUE NOT NULL,
                    payload BLOB NOT NULL, recorded_at REAL NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS retired_instances (
                    instance_key TEXT PRIMARY KEY, payload BLOB NOT NULL,
                    recorded_at REAL NOT NULL)""",
            ):
                db.execute(statement)
            if version in (0, 3):
                # Sequential migration: v3 state is preserved, v4 tables are added, and the
                # previous revision is backed up first so it stays inspectable (N02 / 04.B).
                from .migrations import TARGET_VERSION, backup_database, migration_4

                self.migration_backup = backup_database(self.path, from_version=version)
                migration_4(db, now=self.clock())
                db.execute(f"PRAGMA user_version={TARGET_VERSION}")

    @contextmanager
    def connection(self):
        target = self.path.as_uri() + '?mode=ro' if self.read_only else self.path
        db = sqlite3.connect(
            target, uri=self.read_only, timeout=self.busy_timeout, isolation_level=None
        )
        db.row_factory = sqlite3.Row
        try:
            if not self.read_only:
                db.execute("PRAGMA synchronous=FULL")
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        if self.read_only:
            raise PermissionError('READ_ONLY_INSPECTION_CANNOT_WRITE')
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def event(self, db, request_id: str, state: str, reason: str | None = None) -> None:
        db.execute(
            "INSERT INTO journal(request_id,state,recorded_at,reason_code) VALUES(?,?,?,?)",
            (request_id, state, self.clock(), reason),
        )
