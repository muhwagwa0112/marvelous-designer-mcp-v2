"""Prepared REST submissions; no MD, MCP, or Windows imports at module import.

A prepared action fixes callback identity across approval retries. SQLite claims
prevent a second submission of that action. This is not remote exactly-once
execution: a crash after claiming is unknown and must not be replayed.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

REST_WORKFLOWS = frozenset({"rest_callback_request", "rest_callback_multi_request"})


def _json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _token_hash(token: str | None) -> str | None:
    return hashlib.sha256(token.encode("utf-8")).hexdigest() if token else None


def _positive_timeout(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Timeout must be a positive finite number")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise ValueError("Timeout must be a positive finite number")
    return result


class CallbackSubmissionStore:
    """Single-host durable claims. Never holds a DB transaction during MD calls."""

    def __init__(self, path: Path, ttl: float = 300.0) -> None:
        self.path = Path(path)
        self.ttl = _positive_timeout(ttl)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS callback_actions (
                id TEXT PRIMARY KEY, callback_id TEXT NOT NULL,
                payload TEXT NOT NULL, state TEXT NOT NULL,
                expires REAL NOT NULL, confirmation_hash TEXT UNIQUE,
                result TEXT
            )""")
        if os.name != "nt":
            self.path.chmod(0o600)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=5.0)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def prepare(
        self,
        payload: dict[str, Any],
        *,
        action_id: str | None = None,
        confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        serialized = _json(payload)
        with self._db() as db:
            row = None
            if action_id:
                row = db.execute(
                    "SELECT * FROM callback_actions WHERE id=?", (action_id,)
                ).fetchone()
            elif confirmation_token:
                row = db.execute(
                    "SELECT * FROM callback_actions WHERE confirmation_hash=?",
                    (_token_hash(confirmation_token),),
                ).fetchone()
            if action_id or confirmation_token:
                if row is None:
                    raise ValueError(
                        "Prepared action not found; prepare a new request without a token"
                    )
                if row["payload"] != serialized:
                    raise ValueError("Prepared action arguments, PID, or timeout changed")
                if confirmation_token and row["confirmation_hash"] != _token_hash(
                    confirmation_token
                ):
                    raise ValueError("Confirmation token does not belong to this prepared action")
                if row["state"] == "prepared" and row["expires"] < time.time():
                    raise ValueError("Prepared action expired; prepare again without a token")
                return dict(row)
            action_id, callback_id = str(uuid.uuid4()), str(uuid.uuid4())
            db.execute(
                "INSERT INTO callback_actions VALUES (?, ?, ?, 'prepared', ?, NULL, NULL)",
                (action_id, callback_id, serialized, time.time() + self.ttl),
            )
            return dict(
                db.execute("SELECT * FROM callback_actions WHERE id=?", (action_id,)).fetchone()
            )

    def claim(self, action_id: str) -> bool:
        with self._db() as db:
            return (
                db.execute(
                    "UPDATE callback_actions SET state='submitting' "
                    "WHERE id=? AND state='prepared' AND expires>=?",
                    (action_id, time.time()),
                ).rowcount
                == 1
            )

    def finish(self, action_id: str, state: str, result: dict[str, Any]) -> None:
        if state not in {"prepared", "submitted", "rejected", "unknown"}:
            raise ValueError("Invalid submission state")
        with self._db() as db:
            changed = db.execute(
                "UPDATE callback_actions SET state=?, result=?, "
                "confirmation_hash=COALESCE(?, confirmation_hash) "
                "WHERE id=? AND state='submitting'",
                (
                    state,
                    _json({k: v for k, v in result.items() if k != "confirmation_token"}),
                    _token_hash(result.get("confirmation_token")),
                    action_id,
                ),
            ).rowcount
            if changed != 1:
                raise RuntimeError("Submission state changed; reconciliation required")

    def monitor_failed(self, action_id: str, result: dict[str, Any]) -> None:
        with self._db() as db:
            db.execute(
                "UPDATE callback_actions SET state='unknown', result=? "
                "WHERE id=? AND state='submitted'",
                (_json(result), action_id),
            )

    def replay_result(self, action_id: str) -> dict[str, Any]:
        with self._db() as db:
            row = db.execute("SELECT * FROM callback_actions WHERE id=?", (action_id,)).fetchone()
        if row is None:
            raise LookupError("Prepared action disappeared")
        if row["state"] in {"submitted", "rejected", "unknown"} and row["result"]:
            return {**json.loads(row["result"]), "reused_submission": True}
        return {
            "status": "unknown_outcome",
            "prepared_action_id": action_id,
            "error": "Submission is claimed or expired; inspect state, do not resubmit",
            "effect_state": "unknown",
        }


def submit_callback(
    *,
    engine: Any,
    store: CallbackSubmissionStore,
    workflow: str,
    arguments: dict[str, Any],
    pid: int | None,
    timeout: float,
    confirmation_token: str | None,
    prepared_action_id: str | None,
    executor: Any,
    monitor: Any,
    external_risk: Any,
) -> dict[str, Any]:
    """Used by the MCP tool; engine's existing approval guard remains authoritative."""
    try:
        if workflow not in REST_WORKFLOWS:
            raise ValueError("Not a REST callback workflow")
        timeout = _positive_timeout(timeout)
        callback_timeout = _positive_timeout(arguments.get("callback_timeout", 300.0))
        if "callback_id" in arguments:
            raise ValueError("callback_id is reserved; use prepared_action_id for retries")
        payload = {"workflow": workflow, "arguments": arguments, "pid": pid, "timeout": timeout}
        action = store.prepare(
            payload, action_id=prepared_action_id, confirmation_token=confirmation_token
        )
    except (TypeError, ValueError) as error:
        return {"status": "precondition_failed", "error": str(error)}
    action_id = action["id"]
    if not store.claim(action_id):
        prior = store.replay_result(action_id)
        prior_job = prior.get("job")
        if isinstance(prior_job, dict) and prior_job.get("id"):
            job = engine.jobs.get(prior_job["id"])
            prior["job"] = job.model_dump(mode="json")
            prior["status"] = {
                "completed": "ok",
                "failed": "error",
                "unknown_outcome": "unknown_outcome",
            }.get(job.status, prior["status"])
        return prior
    try:
        accepted = engine.workflow(
            workflow,
            {**arguments, "callback_id": action["callback_id"]},
            pid=pid,
            confirmation_token=confirmation_token,
            timeout=timeout,
            risk=external_risk,
        )
        accepted = {**accepted, "prepared_action_id": action_id}
        if accepted.get("status") != "ok":
            if accepted.get("status") == "input_required":
                state = "prepared"
            elif accepted.get("status") in {"precondition_failed", "unavailable_dependency"}:
                state = "rejected"
            else:
                state = "unknown"
                accepted.update(status="unknown_outcome", effect_state="unknown")
            store.finish(action_id, state, accepted)
            return accepted
        job = engine.jobs.create(f"workflow.{workflow}")
        job.status = "waiting_external"
        job.result = accepted
        engine.jobs.put(job)
        result = {
            "status": "working",
            "job": job.model_dump(mode="json"),
            "prepared_action_id": action_id,
            "callback_id": action["callback_id"],
        }
        store.finish(action_id, "submitted", result)
        try:
            executor.submit(monitor, job.id, action["callback_id"], callback_timeout)
        except Exception as error:
            unknown = {
                "status": "unknown_outcome",
                "effect_state": "unknown",
                "error": f"Request accepted but callback monitor failed: {type(error).__name__}",
            }
            engine.jobs.complete(job.id, unknown)
            result = {**result, **unknown}
            store.monitor_failed(action_id, result)
            return result
        return result
    except Exception as error:
        result = {
            "status": "unknown_outcome",
            "prepared_action_id": action_id,
            "effect_state": "unknown",
            "error": f"Submission interrupted: {type(error).__name__}",
        }
        # If receipt writing fails, the durable 'submitting' claim still prevents replay.
        with suppress(RuntimeError, sqlite3.Error):
            store.finish(action_id, "unknown", result)
        return result
