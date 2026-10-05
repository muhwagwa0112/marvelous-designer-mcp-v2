"""Broker-owned document identity: path artifacts vs live document sessions (N07 / R5).

The historic path-derived UUID is preserved as the *artifact* identity: the same file observed
from any process keeps one artifact id and every previously recorded reference stays resolvable.
The *live document* identity of an editing session is broker-issued instead: one physical MD
process + plugin session + observed generation own one document_id, so the same path opened in two
MD processes is two different documents (CD-052). A confirmed restart of the same physical process
reuses the recorded id (CD-053), a confirmed import/reopen bumps the generation and invalidates
earlier references (CD-054), Save-As keeps the document and adds a path alias (CD-055), and a
manual same-path reopen has no native getter, so it is reported as undetected with an explicit
guard scope instead of being claimed (CD-056).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

from .store import JobStore

DOCUMENT_NAMESPACE = UUID("6b3f0b4a-2f7c-4c9e-9a1d-1f0b6f7a2d31")
ARTIFACT_PREFIX = "marvd-document:"
DOCUMENT_TABLES = (
    """CREATE TABLE IF NOT EXISTS document_artifacts (
        artifact_id TEXT PRIMARY KEY, path TEXT NOT NULL, first_seen REAL NOT NULL,
        last_seen REAL NOT NULL, legacy_document_id TEXT)""",
    """CREATE TABLE IF NOT EXISTS document_sessions (
        instance_process_key TEXT NOT NULL, plugin_nonce TEXT NOT NULL, artifact_id TEXT NOT NULL,
        document_id TEXT NOT NULL, generation INTEGER NOT NULL DEFAULT 0,
        confirmed INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL, created_at REAL NOT NULL,
        updated_at REAL NOT NULL, PRIMARY KEY(instance_process_key, artifact_id))""",
    """CREATE TABLE IF NOT EXISTS document_aliases (
        document_id TEXT NOT NULL, path TEXT NOT NULL, first_seen REAL NOT NULL,
        last_seen REAL NOT NULL, PRIMARY KEY(document_id, path))""",
    "CREATE INDEX IF NOT EXISTS document_sessions_document ON document_sessions(document_id)",
    """CREATE TABLE IF NOT EXISTS active_unsaved_documents (
        instance_process_key TEXT NOT NULL, plugin_nonce TEXT NOT NULL,
        artifact_id TEXT NOT NULL, transition_request_id TEXT, updated_at REAL NOT NULL,
        PRIMARY KEY(instance_process_key, plugin_nonce))""",
)
WINDOWS_PATH = re.compile(r"^[A-Za-z]:[\\/]")


def windows_syntax_path(path: str) -> str:
    """Normalize a Windows path without touching the filesystem (syntax only)."""
    text = path.strip().replace("/", "\\")
    drive, _, rest = text.partition(":")
    parts: list[str] = []
    for part in rest.split("\\"):
        if part in ("", "."):
            continue
        if part == ".." and parts and parts[-1] != "..":
            parts.pop()
            continue
        parts.append(part)
    return (drive.upper() + ":\\" + "\\".join(parts)).lower()


def is_unsaved_path(path: str | os.PathLike | None) -> bool:
    """Native no-file values are document state, never cwd-relative filenames."""
    return path is None or str(path).strip().upper() in {"", "NULL"}


def normalize_path(path: str | os.PathLike) -> str:
    """Case/separator-normalized path; a foreign Windows path is never resolved as a host file."""
    if is_unsaved_path(path):
        raise ValueError("UNSAVED_DOCUMENT_HAS_NO_PATH")
    text = str(path)
    if WINDOWS_PATH.match(text):
        if os.name != "nt":
            return windows_syntax_path(text)
        return os.path.normcase(str(Path(text)))
    return os.path.normcase(str(Path(path).resolve()))


def artifact_id(path: str | os.PathLike) -> str:
    """The historic path UUID, preserved: one artifact per file, stable in every process."""
    if is_unsaved_path(path):
        raise ValueError("DOCUMENT_PATH_REQUIRED")
    return str(uuid5(DOCUMENT_NAMESPACE, ARTIFACT_PREFIX + normalize_path(path)))


def _aliased_session(db, *, instance_process_key: str, path: str | os.PathLike | None):
    """The recorded session of this instance that already owns one path, or None.

    Only sessions of the same physical instance are consulted: the same path open in another MD
    process is a different document (CD-052), so that session never answers for a path alias here.
    """
    if is_unsaved_path(path):
        return None
    return db.execute(
        "SELECT s.* FROM document_aliases a JOIN document_sessions s "
        "ON s.document_id = a.document_id "
        "WHERE s.instance_process_key=? AND a.path=? ORDER BY a.last_seen DESC LIMIT 1",
        (instance_process_key, normalize_path(path)),
    ).fetchone()


# Historic name kept for existing callers: the value is now explicitly an artifact identity.
document_identity = artifact_id


def ensure_document_tables(db) -> None:
    """Create the session tables and backfill the historic path UUIDs as artifacts."""
    for statement in DOCUMENT_TABLES:
        db.execute(statement)
    legacy = db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='documents'"
    ).fetchone()
    if legacy is None:
        return
    rows = db.execute("SELECT path, document_id, first_seen, last_seen FROM documents").fetchall()
    for row in rows:
        db.execute(
            "INSERT OR IGNORE INTO document_artifacts(artifact_id, path, first_seen, last_seen, "
            "legacy_document_id) VALUES(?,?,?,?,?)",
            (
                row["document_id"],
                row["path"],
                row["first_seen"],
                row["last_seen"],
                row["document_id"],
            ),
        )


class DocumentRegistry:
    """Durable path -> artifact records. Observation only: nothing here touches MD."""

    def __init__(self, store: JobStore) -> None:
        self.store = store

    def identify(self, path: str | os.PathLike) -> dict:
        normalized = normalize_path(path)
        identity = artifact_id(path)
        now = self.store.clock()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            committed = False
            try:
                row = db.execute("SELECT * FROM documents WHERE path=?", (normalized,)).fetchone()
                if row is None:
                    db.execute(
                        "INSERT INTO documents(path, document_id, first_seen, last_seen) "
                        "VALUES(?,?,?,?)",
                        (normalized, identity, now, now),
                    )
                elif row["document_id"] != identity:
                    # An existing record with a different identity means someone tried to rewrite
                    # history; keep the recorded identity and report the conflict.
                    db.execute("COMMIT")
                    committed = True
                    raise ValueError("DOCUMENT_IDENTITY_CONFLICT")
                else:
                    db.execute("UPDATE documents SET last_seen=? WHERE path=?", (now, normalized))
                ensure_document_tables(db)
                db.execute(
                    "INSERT OR IGNORE INTO document_artifacts(artifact_id, path, first_seen, "
                    "last_seen, legacy_document_id) VALUES(?,?,?,?,?)",
                    (identity, normalized, now, now, identity),
                )
                db.execute(
                    "UPDATE document_artifacts SET last_seen=? WHERE artifact_id=?", (now, identity)
                )
                db.execute("COMMIT")
            except BaseException:
                if not committed:
                    db.execute("ROLLBACK")
                raise
        return self.get(normalized)

    def get(self, path: str | os.PathLike) -> dict | None:
        normalized = normalize_path(path)
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM documents WHERE path=?", (normalized,)).fetchone()
        if row is None:
            return None
        return {
            "path": row["path"],
            "document_id": row["document_id"],
            "first_seen": row["first_seen"],
            "last_seen": row["last_seen"],
        }

    def paths_for(self, document_id: str) -> list[str]:
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT path FROM documents WHERE document_id=? ORDER BY path", (document_id,)
            ).fetchall()
        return [row["path"] for row in rows]

    def all(self) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute("SELECT * FROM documents ORDER BY last_seen DESC").fetchall()
        return [dict(row) for row in rows]


class DocumentSessionRegistry:
    """Broker-issued live document identity per physical MD process and artifact (N07)."""

    def __init__(self, store: JobStore) -> None:
        self.store = store

    def identify_unsaved(self, *, instance_process_key: str, plugin_nonce: str) -> dict:
        """Reuse only this physical/plugin session's active no-file document.

        No historical path or cwd-derived NULL record is used to infer lineage.
        """
        if not instance_process_key or not plugin_nonce:
            raise ValueError("DOCUMENT_SESSION_INSTANCE_REQUIRED")
        now = self.store.clock()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                ensure_document_tables(db)
                row = db.execute(
                    "SELECT s.* FROM active_unsaved_documents a JOIN document_sessions s "
                    "ON s.instance_process_key=a.instance_process_key AND "
                    "s.artifact_id=a.artifact_id "
                    "AND s.plugin_nonce=a.plugin_nonce WHERE a.instance_process_key=? AND "
                    "a.plugin_nonce=?",
                    (instance_process_key, plugin_nonce),
                ).fetchone()
                if row is None:
                    artifact, document_id = str(uuid4()), str(uuid4())
                    db.execute(
                        "INSERT INTO document_sessions VALUES(?,?,?,?,?,1,?,?,?)",
                        (
                            instance_process_key,
                            plugin_nonce,
                            artifact,
                            document_id,
                            0,
                            "observed_unsaved",
                            now,
                            now,
                        ),
                    )
                    db.execute(
                        "INSERT INTO active_unsaved_documents VALUES(?,?,?,NULL,?) "
                        "ON CONFLICT(instance_process_key,plugin_nonce) DO UPDATE SET "
                        "artifact_id=excluded.artifact_id, transition_request_id=NULL, "
                        "updated_at=excluded.updated_at",
                        (instance_process_key, plugin_nonce, artifact, now),
                    )
                else:
                    document_id = row["document_id"]
                    artifact = row["artifact_id"]
                    if not row["confirmed"]:
                        raise ValueError("UNSAVED_DOCUMENT_SESSION_UNCONFIRMED")
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return {
            **self.session(document_id),
            "artifact_id": artifact,
            "plugin_nonce": plugin_nonce,
            "instance_process_key": instance_process_key,
        }

    def transition_unsaved(
        self,
        *,
        instance_process_key: str,
        plugin_nonce: str,
        document_id: str,
        generation: int,
        request_id: str,
        new_document: bool,
    ) -> dict:
        """CAS a freshly confirmed native event; never create fixture authority.

        Garment import keeps the authorized logical document and its path aliases.
        Confirmed NewProject instead creates a fresh document with no inherited aliases.
        """
        UUID(request_id)
        now = self.store.clock()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                ensure_document_tables(db)
                cursor = db.execute(
                    "SELECT s.*, a.transition_request_id FROM active_unsaved_documents a "
                    "JOIN document_sessions s ON s.instance_process_key=a.instance_process_key "
                    "AND s.artifact_id=a.artifact_id AND s.plugin_nonce=a.plugin_nonce "
                    "WHERE a.instance_process_key=? AND a.plugin_nonce=?",
                    (instance_process_key, plugin_nonce),
                ).fetchone()
                if cursor is not None and cursor["transition_request_id"] == request_id:
                    result_id = cursor["document_id"]
                    artifact = cursor["artifact_id"]
                    expected_kind = (
                        "new_project_confirmed" if new_document else "garment_import_confirmed"
                    )
                    if (
                        int(cursor["generation"]) != generation + 1
                        or cursor['state'] != expected_kind
                        or (not new_document and result_id != document_id)
                    ):
                        raise ValueError("UNSAVED_DOCUMENT_TRANSITION_CONFLICT")
                else:
                    row = db.execute(
                        "SELECT * FROM document_sessions WHERE document_id=? AND "
                        "instance_process_key=? "
                        "AND plugin_nonce=? AND generation=? AND confirmed=1 LIMIT 1",
                        (document_id, instance_process_key, plugin_nonce, generation),
                    ).fetchone()
                    if row is None:
                        raise ValueError("DOCUMENT_SESSION_TRANSITION_STALE")
                    kind = "new_project_confirmed" if new_document else "garment_import_confirmed"
                    db.execute(
                        "UPDATE document_sessions SET generation=?, state=?, plugin_nonce=?, "
                        "updated_at=? "
                        "WHERE document_id=? AND instance_process_key=?",
                        (
                            generation + 1,
                            kind,
                            plugin_nonce,
                            now,
                            document_id,
                            instance_process_key,
                        ),
                    )
                    result_id = str(uuid4()) if new_document else document_id
                    artifact = str(uuid4())
                    db.execute(
                        "INSERT INTO document_sessions VALUES(?,?,?,?,?,1,?,?,?)",
                        (
                            instance_process_key,
                            plugin_nonce,
                            artifact,
                            result_id,
                            generation + 1,
                            kind,
                            now,
                            now,
                        ),
                    )
                    db.execute(
                        "INSERT INTO active_unsaved_documents VALUES(?,?,?,?,?) "
                        "ON CONFLICT(instance_process_key,plugin_nonce) DO UPDATE SET "
                        "artifact_id=excluded.artifact_id, "
                        "transition_request_id=excluded.transition_request_id, "
                        "updated_at=excluded.updated_at",
                        (instance_process_key, plugin_nonce, artifact, request_id, now),
                    )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return {
            **self.session(result_id),
            "artifact_id": artifact,
            "plugin_nonce": plugin_nonce,
            "instance_process_key": instance_process_key,
        }

    def identify(
        self,
        *,
        instance_process_key: str,
        artifact: str,
        path: str | os.PathLike | None = None,
        plugin_nonce: str = "",
        session_confirmed: bool = False,
        observed_generation: int | None = None,
    ) -> dict[str, Any]:
        """Issue or reuse the document id for one physical instance and artifact.

        A confirmed restart of the same physical process reuses the recorded id; a session that was
        never confirmed is renewed with a new id instead of trusting the old one (CD-052/053).

        A path this instance already recorded as an alias of one of its own documents is that
        document, not a second one: a Save-As (CD-055) and a broker checkpoint save both write the
        same live document to another file while it stays open in the same process. Without this the
        identity moved with the path and every reference sealed before the save stopped resolving
        (measured 2026-09-24: the plan checkpoint invalidated its own sealed plan).
        """
        if not isinstance(instance_process_key, str) or not instance_process_key:
            raise ValueError("DOCUMENT_SESSION_INSTANCE_REQUIRED")
        if not isinstance(artifact, str) or not artifact:
            raise ValueError("DOCUMENT_SESSION_ARTIFACT_REQUIRED")
        if path is not None and is_unsaved_path(path):
            raise ValueError("UNSAVED_DOCUMENT_CURSOR_REQUIRED")
        now = self.store.clock()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                ensure_document_tables(db)
                row = db.execute(
                    "SELECT * FROM document_sessions WHERE instance_process_key=? AND "
                    "artifact_id=?",
                    (instance_process_key, artifact),
                ).fetchone()
                if row is None:
                    aliased = _aliased_session(
                        db, instance_process_key=instance_process_key, path=path
                    )
                    if aliased is not None:
                        # One document, another of its own paths: keep the identity and the
                        # generation, and let this artifact be addressed as the same document.
                        document_id = str(aliased["document_id"])
                        generation = int(aliased["generation"])
                        state = "aliased_save_as"
                    else:
                        document_id, generation, state = str(uuid4()), 0, "issued"
                    db.execute(
                        "INSERT INTO document_sessions(instance_process_key, plugin_nonce, "
                        "artifact_id, document_id, generation, confirmed, state, created_at, "
                        "updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                        (
                            instance_process_key,
                            str(plugin_nonce or ""),
                            artifact,
                            document_id,
                            generation,
                            1 if session_confirmed else 0,
                            state,
                            now,
                            now,
                        ),
                    )
                else:
                    reuse = not (session_confirmed and not int(row["confirmed"]))
                    document_id = str(row["document_id"]) if reuse else str(uuid4())
                    generation = int(row["generation"])
                    state = str(row["state"]) if reuse else "renewed"
                    if (
                        reuse
                        and observed_generation is not None
                        and int(observed_generation) > generation
                    ):
                        generation, state = int(observed_generation), "reopened"
                    confirmed = 1 if (session_confirmed or int(row["confirmed"])) else 0
                    db.execute(
                        "UPDATE document_sessions SET plugin_nonce=?, document_id=?, generation=?, "
                        "confirmed=?, state=?, updated_at=? WHERE instance_process_key=? AND "
                        "artifact_id=?",
                        (
                            str(plugin_nonce or row["plugin_nonce"]),
                            document_id,
                            generation,
                            confirmed,
                            state,
                            now,
                            instance_process_key,
                            artifact,
                        ),
                    )
                if path is not None:
                    # An actual file observation ends the active unsaved interval.
                    # A later manual no-file observation must not inherit its lineage.
                    db.execute(
                        "DELETE FROM active_unsaved_documents WHERE instance_process_key=? AND "
                        "plugin_nonce=?",
                        (instance_process_key, plugin_nonce),
                    )
                    normalized = normalize_path(path)
                    db.execute(
                        "INSERT INTO document_aliases(document_id, path, first_seen, last_seen) "
                        "VALUES(?,?,?,?) ON CONFLICT(document_id, path) DO UPDATE SET "
                        "last_seen=excluded.last_seen",
                        (document_id, normalized, now, now),
                    )
                    db.execute(
                        "INSERT OR IGNORE INTO document_artifacts(artifact_id, path, first_seen, "
                        "last_seen, legacy_document_id) VALUES(?,?,?,?,NULL)",
                        (artifact, normalized, now, now),
                    )
                    db.execute(
                        "UPDATE document_artifacts SET last_seen=? WHERE artifact_id=?",
                        (now, artifact),
                    )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        session = self.session(document_id)
        assert session is not None
        return session

    def session(self, document_id: str) -> dict[str, Any] | None:
        with self.store.connect() as db:
            ensure_document_tables(db)
            row = db.execute(
                "SELECT * FROM document_sessions WHERE document_id=? ORDER BY "
                "updated_at DESC LIMIT 1",
                (document_id,),
            ).fetchone()
            if row is None:
                return None
            aliases = [
                item["path"]
                for item in db.execute(
                    "SELECT path FROM document_aliases WHERE document_id=? ORDER BY path",
                    (document_id,),
                ).fetchall()
            ]
        return {**dict(row), "confirmed": bool(row["confirmed"]), "aliases": aliases}

    def sessions(self, *, instance_process_key: str | None = None) -> list[dict[str, Any]]:
        with self.store.connect() as db:
            ensure_document_tables(db)
            if instance_process_key is None:
                rows = db.execute(
                    "SELECT * FROM document_sessions ORDER BY updated_at DESC"
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM document_sessions WHERE instance_process_key=? "
                    "ORDER BY updated_at DESC",
                    (instance_process_key,),
                ).fetchall()
        return [dict(row) for row in rows]

    def artifacts(self) -> list[dict[str, Any]]:
        with self.store.connect() as db:
            ensure_document_tables(db)
            rows = db.execute("SELECT * FROM document_artifacts ORDER BY last_seen DESC").fetchall()
        return [dict(row) for row in rows]

    def add_alias(self, document_id: str, path: str | os.PathLike) -> dict[str, Any]:
        """Record one more path for the same live document (Save-As keeps the identity, CD-055)."""
        now = self.store.clock()
        normalized = normalize_path(path)
        with self.store.connect() as db:
            ensure_document_tables(db)
            db.execute("BEGIN IMMEDIATE")
            try:
                if (
                    db.execute(
                        "SELECT 1 FROM document_sessions WHERE document_id=? LIMIT 1",
                        (document_id,),
                    ).fetchone()
                    is None
                ):
                    raise ValueError("DOCUMENT_SESSION_UNKNOWN")
                db.execute(
                    "INSERT INTO document_aliases(document_id, path, first_seen, last_seen) "
                    "VALUES(?,?,?,?) ON CONFLICT(document_id, path) DO UPDATE SET "
                    "last_seen=excluded.last_seen",
                    (document_id, normalized, now, now),
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        session = self.session(document_id)
        if session is None:
            raise ValueError("DOCUMENT_SESSION_UNKNOWN")
        return session

    def aliases_for(self, document_id: str) -> list[str]:
        with self.store.connect() as db:
            ensure_document_tables(db)
            rows = db.execute(
                "SELECT path FROM document_aliases WHERE document_id=? ORDER BY path",
                (document_id,),
            ).fetchall()
        return [row["path"] for row in rows]

    def mark_transition(
        self, document_id: str, *, kind: str, generation: int, state: str | None = None
    ) -> dict[str, Any]:
        """Persist an observed session transition (generation bump or Save-As alias)."""
        now = self.store.clock()
        with self.store.connect() as db:
            ensure_document_tables(db)
            db.execute("BEGIN IMMEDIATE")
            try:
                if (
                    db.execute(
                        "SELECT 1 FROM document_sessions WHERE document_id=? LIMIT 1",
                        (document_id,),
                    ).fetchone()
                    is None
                ):
                    raise ValueError("DOCUMENT_SESSION_UNKNOWN")
                db.execute(
                    "UPDATE document_sessions SET generation=?, state=?, updated_at=? "
                    "WHERE document_id=?",
                    (int(generation), str(state or kind), now, document_id),
                )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        session = self.session(document_id)
        if session is None:
            raise ValueError("DOCUMENT_SESSION_UNKNOWN")
        return session


def observe_document_transition(
    *,
    document_id: str,
    generation: int,
    kind: str,
    previous_path: str | os.PathLike | None = None,
    observed_path: str | os.PathLike | None = None,
) -> dict[str, Any]:
    """Decide what one observed document transition means for identity and references (N07).

    confirmed import/reopen  the same live document re-read from disk: generation+1 and every
                             earlier reference is invalidated.
    save_as                  an edit session that only changed its path: same document_id, new
                             alias, generation unchanged.
    manual_reopen_unknown    a same-path reopen performed by hand: no native getter can observe it,
                             so nothing is claimed and the guard scope is stated.
    """
    if not isinstance(document_id, str) or not document_id:
        raise ValueError("DOCUMENT_SESSION_ID_REQUIRED")
    generation = int(generation)
    aliases = [
        normalize_path(path) for path in (previous_path, observed_path) if not is_unsaved_path(path)
    ]
    if kind in {"import_confirmed", "reopen_confirmed"}:
        return {
            "kind": kind,
            "document_id": document_id,
            "generation": generation + 1,
            "invalidates_refs": True,
            "detected": True,
            "aliases": aliases,
            "guard_scope": "document_generation",
        }
    if kind == "save_as":
        return {
            "kind": kind,
            "document_id": document_id,
            "generation": generation,
            "invalidates_refs": False,
            "detected": True,
            "aliases": aliases,
            "guard_scope": "document_generation",
        }
    if kind == "manual_reopen_unknown":
        return {
            "kind": kind,
            "document_id": document_id,
            "generation": generation,
            "invalidates_refs": False,
            "detected": False,
            "aliases": aliases,
            "guard_scope": "path_only",
            "observation_limit": "no native getter exposes a same-path reopen generation",
        }
    raise ValueError("DOCUMENT_TRANSITION_KIND_UNKNOWN")
