"""API return semantics, independent of transport and evidence of side effects."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ReturnEvaluation:
    api_outcome: str
    reason_code: str | None = None


def evaluate_api_return(value: Any, rule: str) -> ReturnEvaluation:
    """False, zero, empty collections and void mean different things per binding."""
    if rule == "GetterValue":
        return ReturnEvaluation("success")
    if rule == "JSONStatusSuccess":
        from ..shared.graphic_catalog import graphic_json_status

        status = graphic_json_status(value)
        if status is None:
            return ReturnEvaluation("unknown", "RETURN_STATUS_UNRESOLVED")
        if status.lower() == "success":
            return ReturnEvaluation("success")
        if status.lower() in {"error", "failed", "failure"}:
            return ReturnEvaluation("failed", "API_REPORTED_FAILURE")
        return ReturnEvaluation("unknown", "RETURN_STATUS_UNRESOLVED")
    if rule == "BooleanSuccess":
        if type(value) is not bool:
            return ReturnEvaluation("unknown", "RETURN_TYPE_MISMATCH")
        return ReturnEvaluation(
            "success" if value else "failed", None if value else "API_REPORTED_FAILURE"
        )
    if rule == "NonNegativeIndex":
        if type(value) is not int:  # bool is deliberately excluded
            return ReturnEvaluation("unknown", "RETURN_TYPE_MISMATCH")
        return ReturnEvaluation(
            "success" if value >= 0 else "failed", None if value >= 0 else "INVALID_RETURN_INDEX"
        )
    if rule == "NonEmptyPath":
        if type(value) is not str:
            return ReturnEvaluation("unknown", "RETURN_TYPE_MISMATCH")
        valid = bool(value.strip()) and "\x00" not in value
        return ReturnEvaluation(
            "success" if valid else "failed", None if valid else "EMPTY_RETURN_PATH"
        )
    if rule == "ArtifactSet":
        if type(value) not in (list, tuple):
            return ReturnEvaluation("unknown", "RETURN_TYPE_MISMATCH")
        # Nested path arrays are documented (e.g. snapshot3D). Limit inspection even
        # before the codec's independent wire limits; never touch the filesystem.
        pending = [(value, 0)]
        paths = []
        nodes = 0
        while pending:
            child, depth = pending.pop()
            nodes += 1
            if depth > 32 or nodes > 100_000:
                return ReturnEvaluation("unknown", "RETURN_LIMIT_EXCEEDED")
            if type(child) in (tuple, list):
                if not child:
                    return ReturnEvaluation("failed", "EMPTY_ARTIFACT_SET")
                pending.extend((item, depth + 1) for item in child)
            elif type(child) is str and child.strip() and "\x00" not in child:
                paths.append(child)
            else:
                return ReturnEvaluation("failed", "INVALID_ARTIFACT_PATH")
        return ReturnEvaluation(
            "success" if paths else "failed", None if paths else "EMPTY_ARTIFACT_SET"
        )
    if rule == "VoidReadback":
        if value is not None:
            return ReturnEvaluation("unknown", "RETURN_TYPE_MISMATCH")
        return ReturnEvaluation("unknown", "READBACK_REQUIRED")
    return ReturnEvaluation("unknown", "CONTRACT_UNRESOLVED")
