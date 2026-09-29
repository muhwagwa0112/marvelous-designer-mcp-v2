"""Single bootstrap authority with finite retries and separate reason codes (R3 / LR11).

One authority owns "should the dispatcher be triggered again", so a watcher, an operator and a
script cannot each invent their own retry policy. States are separate because they mean different
things to a human:

``pending``             nothing delivered yet, retry allowed inside the budget
``delivery_uncertain``  a trigger left this process but no verified receipt came back
``user_input``          MD is waiting for a person (modal). Never auto-retried. WAITING_USER
``signature_invalid``   the receipt/intent could not be authenticated. Terminal.
``ready``               signed full identity + nonce + ABI verified. Terminal.
``retry_exhausted``     the same fingerprint made no progress for the allowed attempts. Terminal.

The fingerprint deliberately excludes job ids, profile display names and deployment directory
names: renaming those is not a condition change and must not reset the retry budget.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from .store import JobStore

STATES = (
    "pending",
    "delivery_uncertain",
    "user_input",
    "signature_invalid",
    "ready",
    "retry_exhausted",
)
TERMINAL_STATES = {"user_input", "signature_invalid", "ready", "retry_exhausted"}
DEFAULT_MAX_ATTEMPTS = 2
DEFAULT_MAX_ATTEMPTS_PER_INSTANCE = 4
USER_INPUT_CODES = {
    "USER_INPUT_REQUIRED",
    "AUTHENTICATION_REQUIRED",
    "LICENSE_REQUIRED",
    "MODAL_PRESENT",
}
SIGNATURE_CODES = {"SIGNATURE_INVALID", "BOOTSTRAP_SIGNATURE_INVALID", "RECEIPT_UNAUTHENTIC"}


def fingerprint(
    *,
    md_build: str,
    phase: str,
    error_code: str | None,
    broker_digest: str,
    kernel_digest: str,
    contract_digest: str,
    fixture: str | None = None,
) -> str:
    """Stable failure fingerprint (the retry budget is per fingerprint, not per attempt)."""
    payload = {
        "md_build": str(md_build),
        "phase": str(phase),
        "error_code": str(error_code or ""),
        "broker": str(broker_digest),
        "kernel": str(kernel_digest),
        "contract": str(contract_digest),
        "fixture": str(fixture or ""),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def classify(outcome: dict[str, Any]) -> str:
    """Map one observed outcome to a state; never collapses the reasons into one code."""
    reason = str(outcome.get("reason_code") or "").upper()
    if outcome.get("receipt_verified"):
        return "ready"
    if reason in SIGNATURE_CODES:
        return "signature_invalid"
    if reason in USER_INPUT_CODES:
        return "user_input"
    if outcome.get("delivered") and not reason:
        return "delivery_uncertain"
    if reason in {"UI_WORKER_TIMEOUT", "UI_FOCUS_MISMATCH", "DELIVERY_UNCERTAIN"}:
        return "delivery_uncertain"
    return "pending"


class BootstrapAuthority:
    def __init__(
        self,
        store: JobStore,
        *,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        max_attempts_per_instance: int = DEFAULT_MAX_ATTEMPTS_PER_INSTANCE,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        if max_attempts_per_instance < 1:
            raise ValueError("max_attempts_per_instance must be positive")
        self.store = store
        self.max_attempts = int(max_attempts)
        self.max_attempts_per_instance = int(max_attempts_per_instance)

    def _row(self, db, instance_key: str, fp: str):
        return db.execute(
            "SELECT * FROM bootstrap_attempts WHERE instance_key=? AND fingerprint=?",
            (instance_key, fp),
        ).fetchone()

    def plan(self, instance_key: str, fp: str) -> dict[str, Any]:
        """What the caller may do now: trigger, wait for a person, or stop."""
        with self.store.connect() as db:
            row = self._row(db, instance_key, fp)
            total = int(
                db.execute(
                    "SELECT COALESCE(SUM(attempts), 0) FROM bootstrap_attempts "
                    "WHERE instance_key=?",
                    (instance_key,),
                ).fetchone()[0]
            )
        attempts = int(row["attempts"]) if row is not None else 0
        state = row["state"] if row is not None else "pending"
        if state in {"ready", "signature_invalid", "user_input"}:
            action = {"ready": "none", "signature_invalid": "stop", "user_input": "wait_user"}[
                state
            ]
        elif total >= self.max_attempts_per_instance:
            # Alternating reason codes must not buy unlimited attempts for one MD instance.
            state, action = "retry_exhausted", "stop"
        elif state == "retry_exhausted" or attempts >= self.max_attempts:
            state, action = "retry_exhausted", "stop"
        else:
            action = "trigger"
        return {
            "instance_key": instance_key,
            "fingerprint": fp,
            "attempts": attempts,
            "total_attempts": total,
            "max_attempts": self.max_attempts,
            "max_attempts_per_instance": self.max_attempts_per_instance,
            "state": state,
            "action": action,
            "reason_code": row["reason_code"] if row is not None else None,
        }

    def record(self, instance_key: str, fp: str, outcome: dict[str, Any]) -> dict[str, Any]:
        """Record one observed outcome and return the resulting plan."""
        state = str(outcome.get("state") or classify(outcome))
        if state not in STATES:
            raise ValueError("BOOTSTRAP_STATE_INVALID")
        reason = outcome.get("reason_code")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(db, instance_key, fp)
                now = self.store.clock()
                if row is None:
                    attempts = 1
                    db.execute(
                        "INSERT INTO bootstrap_attempts(instance_key, fingerprint, attempts, "
                        "state, reason_code, first_at, last_at) VALUES(?,?,?,?,?,?,?)",
                        (instance_key, fp, attempts, state, reason, now, now),
                    )
                else:
                    attempts = int(row["attempts"]) + (0 if state == "ready" else 1)
                    db.execute(
                        "UPDATE bootstrap_attempts SET attempts=?, state=?, reason_code=?, "
                        "last_at=? WHERE instance_key=? AND fingerprint=?",
                        (attempts, state, reason, now, instance_key, fp),
                    )
                if state in {"pending", "delivery_uncertain"} and attempts >= self.max_attempts:
                    db.execute(
                        "UPDATE bootstrap_attempts SET state='retry_exhausted', "
                        "reason_code=? WHERE instance_key=? AND fingerprint=?",
                        (reason or "NO_PROGRESS", instance_key, fp),
                    )
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return self.plan(instance_key, fp)

    def state(self, instance_key: str) -> list[dict[str, Any]]:
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT * FROM bootstrap_attempts WHERE instance_key=? "
                "ORDER BY last_at DESC, fingerprint",
                (instance_key,),
            ).fetchall()
        return [dict(row) for row in rows]

    def summary(self) -> dict[str, int]:
        with self.store.connect() as db:
            rows = db.execute("SELECT state, COUNT(*) AS n FROM bootstrap_attempts GROUP BY state")
            return {row["state"]: row["n"] for row in rows}


def ensure_candidate_ready(
    authority: BootstrapAuthority,
    *,
    instance_key: str,
    fingerprint: str,
    outcome: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The single bootstrap gate: at most one bootstrap-only trigger, then one exact wakeup.

    The caller must not publish an ordinary command before this returns wakeup_allowed, and a
    bootstrap-only delivery must never consume an ordinary command (the plugin returns before the
    queue for a ticket). A modal or authentication state ends this scope as NOT_RUN_AUTH instead of
    asking a person, and an exhausted budget stops without another trigger (CD-046/050/051).
    """
    plan = (
        authority.record(instance_key, fingerprint, dict(outcome))
        if outcome is not None
        else authority.plan(instance_key, fingerprint)
    )
    state = str(plan["state"])
    base = {
        **plan,
        "bootstrap_required": False,
        "wakeup_allowed": False,
        "native_calls": 0,
        "scoped_outcome": None,
    }
    if state == "ready":
        return {**base, "action": "wakeup_allowed", "wakeup_allowed": True}
    if state == "user_input":
        return {
            **base,
            "action": "wait_user",
            "scoped_outcome": "NOT_RUN_AUTH",
            "required": "user_interaction_out_of_scope",
        }
    if state == "signature_invalid":
        return {**base, "action": "stop", "scoped_outcome": "NOT_RUN_PROTECTED_STATE"}
    if state == "retry_exhausted":
        return {**base, "action": "stop", "scoped_outcome": "INCONCLUSIVE"}
    return {**base, "action": "trigger_bootstrap", "bootstrap_required": True}


def bootstrap_only_consumed_commands(before: Mapping[str, Any], after: Mapping[str, Any]) -> bool:
    """True when a bootstrap-only invocation consumed queued work (must stay false)."""
    for key in ("queued", "processed", "claimed"):
        if int(after.get(key) or 0) > int(before.get(key) or 0):
            return True
    return False
