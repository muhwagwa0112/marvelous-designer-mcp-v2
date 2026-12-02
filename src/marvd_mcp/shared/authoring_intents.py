"""Stable public submission identity, independent of private grant/receipt issuance."""

from .codec import digest
from .protocol import positive_seconds


def public_payload_sha256(tool, arguments):
    if type(arguments) is not dict:
        raise ValueError("AUTHORING_PUBLIC_ARGUMENTS_REQUIRED")
    defaults = {
        "md_api_batch": {
            "pid": None,
            "timeout": 600.0,
            "checkpoint": None,
            "stop_on_error": True,
            "return_values": "all",
        },
        "md_simulation_run": {
            "chunk_steps": 10,
            "pid": None,
            "timeout_per_chunk": 120.0,
            "checkpoint": False,
        },
    }
    if tool not in defaults:
        raise ValueError("AUTHORING_PUBLIC_TOOL_UNSUPPORTED")
    normalized = {
        **defaults[tool],
        **{
            key: value
            for key, value in arguments.items()
            if key not in {"as_job", "intent_id", "confirmation_token"}
        },
    }
    required = "calls" if tool == "md_api_batch" else "steps"
    if set(normalized) != set(defaults[tool]) | {required}:
        raise ValueError("AUTHORING_PUBLIC_ARGUMENT_FIELDS_INVALID")
    timeout = "timeout" if tool == "md_api_batch" else "timeout_per_chunk"
    positive_seconds(normalized[timeout])
    normalized[timeout] = float(normalized[timeout])
    pid = normalized["pid"]
    if pid is not None and (type(pid) is not int or pid <= 0):
        raise ValueError("AUTHORING_PUBLIC_PID_INVALID")
    if normalized["checkpoint"] is not None and type(normalized["checkpoint"]) is not bool:
        raise ValueError("AUTHORING_PUBLIC_CHECKPOINT_INVALID")
    if tool == "md_api_batch":
        if (
            type(normalized["calls"]) is not list
            or type(normalized["stop_on_error"]) is not bool
            or normalized["return_values"] not in {"all", "refs", "errors"}
        ):
            raise ValueError("AUTHORING_PUBLIC_BATCH_INVALID")
    elif (
        type(normalized["steps"]) is not int
        or normalized["steps"] <= 0
        or type(normalized["chunk_steps"]) is not int
        or not 1 <= normalized["chunk_steps"] <= 10
    ):
        raise ValueError("AUTHORING_PUBLIC_SIMULATION_INVALID")
    return digest({"tool": tool, "arguments": normalized})
