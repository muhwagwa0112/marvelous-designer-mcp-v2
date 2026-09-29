"""Durable job observation without choosing an MD process or submitting work."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from .shared.codec import loads
from .shared.protocol import strict_uuid
from .state.db import StateDatabase
from .state.prepared import PreparedActionStore


class PreparedJobObserver:
    def __init__(self, database_path: Path):
        self.path = Path(database_path).resolve()

    def get(self, job_id: str) -> dict:
        strict_uuid(job_id)
        if not self.path.is_file():
            raise LookupError("PREPARED_JOB_NOT_FOUND")
        connection = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            # v4 adds execution tables; the v3 state tables this observer reads are unchanged.
            if connection.execute("PRAGMA user_version").fetchone()[0] not in (3, 4):
                raise ValueError("PREPARED_JOB_DATABASE_VERSION_MISMATCH")
            row = connection.execute(
                "SELECT id,callback_id,job_id,monitor_id,state,observation_cancelled,result "
                "FROM actions WHERE job_id=?",
                (job_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise LookupError("PREPARED_JOB_NOT_FOUND")
        status = {
            "prepared": "input_required",
            "authorized": "queued",
            "submitting": "running",
            "submitted": "waiting_external",
            "unknown": "unknown_outcome",
            "rejected": "failed",
            "observed": "observed",
        }.get(row["state"], row["state"])
        return {
            "id": row["job_id"],
            "status": status,
            "kind": "prepared_action_observation",
            "prepared_action_id": row["id"],
            "job_id": row["job_id"],
            "callback_id": row["callback_id"],
            "monitor_id": row["monitor_id"],
            "submission_state": row["state"],
            "replay_allowed": False,
            "external_request_cancelled": False,
            "observation_cancelled": bool(row["observation_cancelled"]),
            "observation_allowed": row["state"] in {"submitting", "submitted", "unknown"}
            and not row["observation_cancelled"],
            "result": loads(bytes(row["result"])) if row["result"] is not None else None,
        }

    def cancel_observation(self, job_id: str) -> dict:
        observed = self.get(job_id)
        store = PreparedActionStore(StateDatabase(self.path, clock=time.time))
        store.cancel_observation(observed["prepared_action_id"])
        return self.get(job_id)
