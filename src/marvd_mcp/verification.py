from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .atomic import atomic_write_json, read_json
from .config import CAPABILITY_VERIFICATION_PATH


class CapabilityVerificationStore:
    def __init__(self, path: Path = CAPABILITY_VERIFICATION_PATH) -> None:
        self.path = path

    def load(self) -> dict[str, dict[str, Any]]:
        return read_json(self.path, {}) or {}

    def mark(
        self,
        capability_id: str,
        *,
        status: str,
        request_id: str | None = None,
        evidence: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        records = self.load()
        records[capability_id] = {
            "status": status,
            "verified_at": datetime.now(UTC).isoformat(),
            "request_id": request_id,
            "evidence": evidence,
            "details": details or {},
        }
        atomic_write_json(self.path, records)

    def mark_result(
        self,
        capability_id: str,
        result: dict[str, Any],
        *,
        evidence: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.mark(
            capability_id,
            status="live_verified" if result.get("status") == "ok" else "live_failed",
            request_id=result.get("request_id"),
            evidence=evidence,
            details={"result_status": result.get("status"), **(details or {})},
        )

    def mark_many(self, values: dict[str, dict[str, Any]]) -> None:
        records = self.load()
        now = datetime.now(UTC).isoformat()
        for capability_id, value in values.items():
            records[capability_id] = {
                "status": value["status"],
                "verified_at": now,
                "request_id": value.get("request_id"),
                "evidence": value.get("evidence"),
                "details": value.get("details", {}),
            }
        atomic_write_json(self.path, records)


def empty_call_signature(signature: str, function_name: str) -> bool:
    prefix = f"{function_name}("
    start = signature.find(prefix)
    if start < 0:
        return False
    index = start + len(prefix)
    depth = 1
    content = []
    while index < len(signature) and depth:
        char = signature[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                break
        content.append(char)
        index += 1
    return not "".join(content).strip()


def signature_parameters(signature: str, function_name: str) -> list[tuple[str, str]] | None:
    prefix = f"{function_name}("
    start = signature.find(prefix)
    if start < 0 or "*args" in signature or "**kwargs" in signature:
        return None
    index = start + len(prefix)
    depth = 1
    content = []
    while index < len(signature) and depth:
        char = signature[index]
        if char in "([<":
            depth += 1
        elif char in ")]>":
            depth -= 1
            if depth == 0:
                break
        content.append(char)
        index += 1
    raw = "".join(content).strip()
    if not raw:
        return []
    parts = []
    current = []
    nested = 0
    for char in raw:
        if char in "[<(":
            nested += 1
        elif char in "]>)":
            nested -= 1
        if char == "," and nested == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    if current:
        parts.append("".join(current).strip())
    parameters = []
    for part in parts:
        if ":" not in part:
            return None
        name, type_name = part.split(":", 1)
        parameters.append((name.strip(), type_name.split(" = ", 1)[0].strip()))
    return parameters
