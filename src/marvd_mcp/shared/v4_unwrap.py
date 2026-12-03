"""Unified V4/V2 session receipt verification and recursive NativeCodec unwrapping.

Handles every wire envelope produced by ``plugin/marvd_mcp_v3.py`` and
``NativeCodec.encode``:
- Fails closed on any non-success receipt status, uncertain transport, failed
  ``api_outcome``, failed/unavailable ``postcondition_state``, or V2 ``ok=False``.
- Recursively decodes ``$codec: "map"``, ``$codec: "tuple"``, ``$codec: "native"``,
  and ``$codec: "enum"`` containers inside nested lists and dicts.
- Extracts ``native_return`` from postcondition-wrapped V4 result maps without
  losing nested structure.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_FAILED_STATUSES = frozenset(
    {
        "error",
        "failed",
        "refused",
        "precondition_failed",
        "unknown_outcome",
        "rejected",
        "cancelled",
    }
)
_FAILED_TRANSPORT_STATES = frozenset({"uncertain", "failed", "timeout", "error"})
_FAILED_API_OUTCOMES = frozenset({"failed", "error", "unknown", "not_called", "refused"})
_FAILED_POSTCONDITION_STATES = frozenset({"failed", "unavailable"})


class V4ReceiptError(RuntimeError):
    """Raised when a native V4/V2 execution receipt reports failure or uncertainty."""

    def __init__(
        self,
        message: str,
        *,
        capability_id: str = "",
        reason_code: str = "NATIVE_RECEIPT_FAILED",
        receipt: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.capability_id = capability_id
        self.reason_code = reason_code
        self.receipt = dict(receipt) if isinstance(receipt, Mapping) else {}


def decode_wire_value(value: Any, *, unwrap_native_fields: bool = False) -> Any:
    """Recursively decode ``$codec`` wire envelopes (map/tuple/enum/native) to Python objects."""
    if isinstance(value, list):
        return [
            decode_wire_value(item, unwrap_native_fields=unwrap_native_fields) for item in value
        ]
    if isinstance(value, tuple):
        return tuple(
            decode_wire_value(item, unwrap_native_fields=unwrap_native_fields) for item in value
        )
    if not isinstance(value, Mapping):
        return value
    tag = value.get("$codec")
    if tag == "map" and isinstance(value.get("items"), list):
        decoded: dict[Any, Any] = {}
        for pair in value["items"]:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                k = decode_wire_value(pair[0], unwrap_native_fields=unwrap_native_fields)
                v = decode_wire_value(pair[1], unwrap_native_fields=unwrap_native_fields)
                decoded[k] = v
        return decoded
    if tag == "tuple" and isinstance(value.get("items"), list):
        return tuple(
            decode_wire_value(item, unwrap_native_fields=unwrap_native_fields)
            for item in value["items"]
        )
    if tag == "native" and isinstance(value.get("fields"), Mapping):
        decoded_fields = {
            k: decode_wire_value(v, unwrap_native_fields=unwrap_native_fields)
            for k, v in value["fields"].items()
        }
        if unwrap_native_fields:
            return decoded_fields
        return {"$codec": "native", "type": value.get("type"), "fields": decoded_fields}
    if tag == "enum":
        return dict(value)
    return {
        k: decode_wire_value(v, unwrap_native_fields=unwrap_native_fields) for k, v in value.items()
    }


def check_receipt_status(response: Any, *, capability_id: str) -> None:
    """Fail closed if ``response`` is a receipt indicating error, refusal, or uncertainty."""
    if not isinstance(response, Mapping):
        return
    status = str(response.get("status", "")).lower() if response.get("status") is not None else ""
    transport_state = (
        str(response.get("transport_state", "")).lower()
        if response.get("transport_state") is not None
        else ""
    )
    api_outcome = (
        str(response.get("api_outcome", "")).lower()
        if response.get("api_outcome") is not None
        else ""
    )
    postcondition_state = (
        str(response.get("postcondition_state", "")).lower()
        if response.get("postcondition_state") is not None
        else ""
    )
    ok_flag = response.get("ok")

    failed = (
        status in _FAILED_STATUSES
        or transport_state in _FAILED_TRANSPORT_STATES
        or api_outcome in _FAILED_API_OUTCOMES
        or postcondition_state in _FAILED_POSTCONDITION_STATES
        or ok_flag is False
    )
    if not failed:
        return
    reason = (
        response.get("reason_code")
        or response.get("error_code")
        or response.get("error")
        or response.get("message")
        or status
        or api_outcome
        or postcondition_state
        or transport_state
        or "NATIVE_RECEIPT_FAILED"
    )
    reason_str = str(reason)
    raise V4ReceiptError(
        f"{capability_id}: {reason_str}",
        capability_id=capability_id,
        reason_code=reason_str,
        receipt=response,
    )


def unwrap_session_result(
    response: Any,
    *,
    capability_id: str,
    unwrap_native_fields: bool = False,
) -> Any:
    """Validate receipt status, unwrap ``result``/``native_return``, and decode nested codecs."""
    check_receipt_status(response, capability_id=capability_id)
    if not isinstance(response, Mapping):
        return decode_wire_value(response, unwrap_native_fields=unwrap_native_fields)

    # Extract payload from receipt envelope ("result" / "data" / "value") if present.
    _receipt_keys = {
        "request_id",
        "status",
        "api_outcome",
        "postcondition_state",
        "transport_state",
        "ok",
    }
    if "result" in response and (
        any(k in response for k in _receipt_keys)
        or set(response.keys()) <= {"result", "artifacts", "postcondition", "native_call_budget"}
    ):
        payload = response["result"]
    elif "data" in response and "ok" in response:
        payload = response["data"]
    elif "native_return" in response:
        payload = response["native_return"]
    elif any(k in response for k in _receipt_keys):
        return None
    else:
        payload = response

    decoded = decode_wire_value(payload, unwrap_native_fields=unwrap_native_fields)
    if (
        isinstance(decoded, Mapping)
        and "native_return" in decoded
        and ("postcondition" in decoded or set(decoded.keys()) == {"native_return"})
    ):
        return decoded["native_return"]
    return decoded
