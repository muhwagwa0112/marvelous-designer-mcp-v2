"""Bounded public job views, independent of storage and native execution."""

from __future__ import annotations

import hashlib
import json
from typing import Any

TERMINAL_STATUSES = frozenset(
    {
        "completed",
        "failed",
        "cancelled",
        "unknown_outcome",
        "input_required",
        "interrupted",
        "observed",
        "rejected",
    }
)
JOB_FIELDS = frozenset(
    {
        "id",
        "job_id",
        "capability_id",
        "status",
        "created_at",
        "updated_at",
        "request_id",
        "cancel_requested",
        "kind",
        "prepared_action_id",
        "callback_id",
        "monitor_id",
        "submission_state",
        "replay_allowed",
        "external_request_cancelled",
        "observation_cancelled",
        "observation_allowed",
        "observation_error",
    }
)
RESULT_FIELDS = frozenset(
    {
        "status",
        "changed",
        "effect_state",
        "mutation_state",
        "native_started",
        "native_mutation_started",
        "reason_code",
        "error",
        "message",
        "warnings",
        "artifacts",
        "path",
        "output_path",
        "format",
        "count",
        "changed_count",
        "applied_count",
        "failed_count",
        "skipped_count",
        "completed_steps",
        "requested_steps",
        "remaining_steps",
        "pending_chunk_steps",
        "duration_ms",
        "phase",
        "request_id",
        "capability_id",
        "confirmation_token",
        "confirmation_summary",
        "prepared_action_id",
        "late_response_observed",
        "transport_state",
        "validation",
        "reopen_verified",
        "exception_type",
        "exception_detail",
        "requested_operation_state",
        "requested_capability_id",
    }
)
OBJECT_FIELDS = frozenset(
    {
        "path",
        "output_path",
        "name",
        "format",
        "type",
        "mime_type",
        "uri",
        "size",
        "size_bytes",
        "exists",
        "status",
        "code",
        "reason_code",
        "message",
        "error",
        "level",
        "verified",
        "scope",
    }
)
SAFE_SELECTED_FIELDS = (
    JOB_FIELDS
    | RESULT_FIELDS
    | frozenset(
        f"{prefix}.{field}"
        for prefix in ("result", "result.result", "result.native_result")
        for field in RESULT_FIELDS
    )
)
STRUCTURED_FIELDS = frozenset(
    {
        "patterns",
        "fabrics",
        "scene",
        "geometry",
        "simulation",
        "counts",
        "dimensions",
        "mesh_counts",
        "value",
    }
)
SAFE_SELECTED_FIELDS |= STRUCTURED_FIELDS | frozenset(
    f"{prefix}.{field}"
    for prefix in ("result", "result.result", "result.native_result")
    for field in STRUCTURED_FIELDS
)


def validate_projection(detail: str, fields: list[str] | None) -> None:
    if detail not in {"summary", "selected"}:
        raise ValueError("detail must be 'summary' or 'selected'")
    if fields is not None and (
        not isinstance(fields, list)
        or len(fields) > 32
        or any(not isinstance(field, str) for field in fields)
    ):
        raise ValueError("fields must be a list of safe field names")
    if fields and detail != "selected":
        raise ValueError("fields requires detail='selected'")
    if fields and any(field not in SAFE_SELECTED_FIELDS for field in fields):
        raise ValueError(
            "Unsupported selected field; raw requests, results and receipts are not public fields"
        )


def job_version(value: dict[str, Any]) -> str:
    """Content token shared across processes and views; reading never advances it."""
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _bounded(value: Any, depth: int = 0) -> Any:
    if isinstance(value, str):
        return value if len(value) <= 320 else value[:317] + "..."
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= 3:
        return {"omitted": True}
    if isinstance(value, list):
        if len(value) <= 8:
            return [_bounded(item, depth + 1) for item in value]
        return {
            "count": len(value),
            "items": [_bounded(item, depth + 1) for item in value[:8]],
            "truncated": True,
        }
    if isinstance(value, dict):
        return {
            key: _bounded(item, depth + 1) for key, item in value.items() if key in OBJECT_FIELDS
        }
    return {"omitted": True}


def _result_summary(result: Any) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {"value": _bounded(result)} if result is not None else {}
    summary = {key: _bounded(value) for key, value in result.items() if key in RESULT_FIELDS}
    # CommonResult and workflow wrappers retain their own outcome and the native
    # outcome separately. Do not replace partial/unknown with an inner success.
    for key in ("result", "native_result"):
        nested = result.get(key)
        if isinstance(nested, dict):
            selected = {
                name: _bounded(value) for name, value in nested.items() if name in RESULT_FIELDS
            }
            if selected:
                summary[key] = selected
        elif key == "result" and isinstance(nested, (bool, int, float, str)):
            summary["value"] = _bounded(nested)
        elif key == "result" and isinstance(nested, list):
            summary["item_count"] = len(nested)
    return summary


def _selected_value(value: Any, depth: int = 0) -> Any:
    if isinstance(value, str):
        return value if len(value) <= 2048 else {"text": value[:2048], "truncated": True}
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= 5:
        return {"omitted": True}
    if isinstance(value, list):
        items = [_selected_value(item, depth + 1) for item in value[:16]]
        return (
            items if len(value) <= 16 else {"items": items, "count": len(value), "truncated": True}
        )
    if isinstance(value, dict):
        pairs = [
            (key, item)
            for key, item in value.items()
            if key not in {"request", "receipts", "settled_receipts", "signature"}
        ]
        result = {key: _selected_value(item, depth + 1) for key, item in pairs[:24]}
        if len(pairs) > 24:
            result["truncated"] = True
        return result
    return {"omitted": True}


def public_job_status(
    value: dict[str, Any],
    *,
    after_version: str | None = None,
    detail: str = "summary",
    fields: list[str] | None = None,
    job_backend: str = "server_owned",
    survives_disconnect: bool = False,
    poll_tool: str = "md_job_get",
) -> dict[str, Any]:
    """Project JSON job records, including PreparedJobObserver.get() results.

    No waiting, reconciliation, writes or native work happens here. Selected
    fields use safe dotted paths (for example result.effect_state); bare result
    field names fall back to the outer result. Selection remains size bounded.
    """
    validate_projection(detail, fields)
    version = job_version(value)
    status = value.get("status")
    terminal = status in TERMINAL_STATUSES
    response = {
        "id": value.get("id") or value.get("job_id"),
        "job_id": value.get("job_id") or value.get("id"),
        "status": status,
        "version": version,
        "job_backend": job_backend,
        "survives_disconnect": survives_disconnect,
        "poll_tool": poll_tool,
        "terminal": terminal,
    }
    # A submitted external request may still be observable after an unknown
    # outcome; that is distinct from permission to repeat its execution.
    pollable = not terminal or value.get("observation_allowed") is True
    response["next_poll"] = {"after_version": version, "wait_ms": 1000} if pollable else None
    if after_version == version:
        return {**response, "unchanged": True}
    response["unchanged"] = False
    for key in sorted(JOB_FIELDS - {"id", "job_id", "status"}):
        if key in value:
            response[key] = _bounded(value[key])
    if value.get("result") is not None:
        response["result_ref"] = {
            "job_id": response["job_id"],
            "field": "result",
            "retained": True,
            "uri": f"md://jobs/{response['job_id']}/result",
            "retrieval": "resource",
        }
    if detail == "summary":
        summary = _result_summary(value.get("result"))
        # Some storage backends place a compact outcome directly on the record.
        for key in sorted(RESULT_FIELDS - JOB_FIELDS):
            if key in value:
                summary[key] = _bounded(value[key])
        if summary:
            response["result_summary"] = summary
    else:
        selected = {}
        missing = []
        for field in dict.fromkeys(fields or []):
            source = value
            parts = field.split(".")
            if len(parts) == 1 and field not in source and isinstance(value.get("result"), dict):
                source = value["result"]
            for part in parts:
                if not isinstance(source, dict) or part not in source:
                    missing.append(field)
                    break
                source = source[part]
            else:
                selected[field] = _selected_value(source)
        response["selected"] = selected
        if missing:
            response["missing_fields"] = missing
    budget = 8192 if detail == "summary" else 24576
    content = response.get("result_summary", response.get("selected", {}))
    while content and len(json.dumps(response, ensure_ascii=False).encode("utf-8")) > budget:
        content.pop(next(reversed(content)))
        response["truncated"] = True
    return response
