"""v3 -> v4 migration: tables added, v3 data preserved, backup taken once (N02 / 04.B)."""

import sqlite3
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.state.db import StateDatabase  # noqa: E402
from marvd_mcp.state.migrations import TARGET_VERSION, V4_TABLES, applied_migrations  # noqa: E402

V3_ONLY = (
    "CREATE TABLE writers (instance_key TEXT PRIMARY KEY, identity BLOB NOT NULL, "
    "owner_token TEXT UNIQUE NOT NULL, session_id TEXT NOT NULL, claimed_at REAL NOT NULL, "
    "lease_until REAL NOT NULL, recovery_required INTEGER NOT NULL DEFAULT 0)",
)


def tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as connection:
        return {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }


def user_version(path: Path) -> int:
    with sqlite3.connect(path) as connection:
        return int(connection.execute("PRAGMA user_version").fetchone()[0])


def test_fresh_database_lands_on_v4_with_the_execution_tables(tmp_path):
    path = tmp_path / "state-v3.sqlite3"
    database = StateDatabase(path, clock=time.time)
    assert user_version(path) == TARGET_VERSION
    present = tables(path)
    assert {"writers", "requests", "journal"} <= present
    assert set(V4_TABLES) <= present
    assert database.migration_backup is None
    with database.connection() as connection:
        assert applied_migrations(connection)[TARGET_VERSION].startswith("v4 execution tables")


def test_existing_v3_database_is_backed_up_and_preserved(tmp_path):
    path = tmp_path / "state-v3.sqlite3"
    with sqlite3.connect(path) as connection:
        for statement in V3_ONLY:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO writers VALUES('instance-a', ?, 'owner', 'session', 1.0, 2.0, 1)",
            (b"identity",),
        )
        connection.execute("PRAGMA user_version=3")
    database = StateDatabase(path, clock=time.time)
    assert database.migration_backup is not None and database.migration_backup.is_file()
    with sqlite3.connect(database.migration_backup) as backup:
        assert int(backup.execute("PRAGMA user_version").fetchone()[0]) == 3
        assert backup.execute("SELECT COUNT(*) FROM writers").fetchone()[0] == 1
    present = tables(path)
    assert {"writers", "requests"} <= present and set(V4_TABLES) <= present
    with sqlite3.connect(path) as connection:
        row = connection.execute("SELECT instance_key, recovery_required FROM writers").fetchone()
    assert row == ("instance-a", 1)  # the v3 row survives the migration unchanged


def test_reopening_a_v4_database_does_not_migrate_again(tmp_path):
    path = tmp_path / "state-v3.sqlite3"
    first = StateDatabase(path, clock=time.time)
    second = StateDatabase(path, clock=time.time)
    assert second.migration_backup is None and first.migration_backup is None
    with second.connection() as connection:
        rows = connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
    assert rows == 1
    assert path.with_suffix(path.suffix + ".v0-backup-0").exists() is False


def test_unknown_schema_version_is_refused(tmp_path):
    path = tmp_path / "state-v3.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE writers (instance_key TEXT PRIMARY KEY)")
        connection.execute("PRAGMA user_version=9")
    try:
        StateDatabase(path, clock=time.time)
    except Exception as error:  # noqa: BLE001
        assert "v3 state database" in str(error)
    else:  # pragma: no cover - the constructor must fail
        raise AssertionError("unsupported schema version was accepted")
