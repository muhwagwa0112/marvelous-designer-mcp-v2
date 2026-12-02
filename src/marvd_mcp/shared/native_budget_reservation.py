"""Read-only verification of the parent ledger at the signed SDK boundary."""

import sqlite3
from pathlib import Path

from .codec import canonical_bytes, loads
from .protocol import validate_native_budget_request


def validate_parent_budget_reservation(database_path, request):
    scope = validate_native_budget_request(request.get("native_call_budget"))
    path = Path(database_path).resolve(strict=True)
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)
    connection.row_factory = sqlite3.Row
    try:
        row = connection.execute(
            "SELECT * FROM native_parent_budgets WHERE job_id=?", (scope["parent_job_id"],)
        ).fetchone()
        if (
            row is None
            or row["state"] != "pending"
            or row["pending_json"] is None
            or row["parent_limit"] != scope["parent_limit"]
            or row["sequence"] != scope["sequence"]
            or row["used_count"] != scope["parent_limit"] - scope["limit"]
            or row["previous_receipt_sha256"] != scope["previous_receipt_sha256"]
            or canonical_bytes(loads(bytes(row["instance_json"])))
            != canonical_bytes(request.get("instance"))
        ):
            raise ValueError("NATIVE_JOB_BUDGET_RESERVATION_MISMATCH")
        pending = loads(bytes(row["pending_json"]))
        fields = {
            "request_id",
            "session_id",
            "instance",
            "document_id",
            "transaction_id",
            "prepared_action_id",
            "plan_sha256",
            "config_sha256",
            "contract_sha256",
            "deadline_at",
            "operation",
            "native_call_budget",
        }
        if any(
            canonical_bytes(pending.get(key)) != canonical_bytes(request.get(key)) for key in fields
        ):
            raise ValueError("NATIVE_JOB_BUDGET_RESERVED_REQUEST_CHANGED")
    except sqlite3.Error as error:
        raise ValueError("NATIVE_JOB_BUDGET_RESERVATION_UNAVAILABLE") from error
    finally:
        connection.close()
