"""Broker-owned document identity: one MD document, one identity, for every client (R5).

The old sessions minted a random ``document_id`` per client process, so an approval, checkpoint or
reference issued through one client never lined up with the same document seen by another. The
identity here is derived from the normalized document path through a fixed namespace, so it is
stable across processes and restarts, and the registry records when each path was first and last
seen. Callers cannot choose an identity: they may only ask for the one the path already has.
"""
from __future__ import annotations

import os
from pathlib import Path
from uuid import UUID, uuid5

from .store import JobStore

DOCUMENT_NAMESPACE = UUID("6b3f0b4a-2f7c-4c9e-9a1d-1f0b6f7a2d31")


def normalize_path(path: str | os.PathLike) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def document_identity(path: str | os.PathLike) -> str:
    """Deterministic identity for one document path (same value in any process)."""
    if path is None or str(path).strip() == "":
        raise ValueError("DOCUMENT_PATH_REQUIRED")
    return str(uuid5(DOCUMENT_NAMESPACE, "marvd-document:" + normalize_path(path)))


class DocumentRegistry:
    """Durable path -> identity records. Observation only: nothing here touches MD."""

    def __init__(self, store: JobStore) -> None:
        self.store = store

    def identify(self, path: str | os.PathLike) -> dict:
        normalized = normalize_path(path)
        identity = document_identity(path)
        now = self.store.clock()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute("SELECT * FROM documents WHERE path=?", (normalized,)).fetchone()
                if row is None:
                    db.execute("INSERT INTO documents(path, document_id, first_seen, last_seen) "
                               "VALUES(?,?,?,?)", (normalized, identity, now, now))
                elif row["document_id"] != identity:
                    # An existing record with a different identity means someone tried to rewrite
                    # history; keep the recorded identity and report the conflict.
                    db.execute("COMMIT")
                    raise ValueError("DOCUMENT_IDENTITY_CONFLICT")
                else:
                    db.execute("UPDATE documents SET last_seen=? WHERE path=?", (now, normalized))
                db.execute("COMMIT")
            except BaseException:
                try:
                    db.execute("ROLLBACK")
                except Exception:  # noqa: BLE001 - already committed above
                    pass
                raise
        return self.get(normalized)

    def get(self, path: str | os.PathLike) -> dict | None:
        normalized = normalize_path(path)
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM documents WHERE path=?", (normalized,)).fetchone()
        if row is None:
            return None
        return {"path": row["path"], "document_id": row["document_id"],
                "first_seen": row["first_seen"], "last_seen": row["last_seen"]}

    def paths_for(self, document_id: str) -> list[str]:
        with self.store.connect() as db:
            rows = db.execute("SELECT path FROM documents WHERE document_id=? ORDER BY path",
                              (document_id,)).fetchall()
        return [row["path"] for row in rows]

    def all(self) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute("SELECT * FROM documents ORDER BY last_seen DESC").fetchall()
        return [dict(row) for row in rows]
