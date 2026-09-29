"""Closed exception routing: an observation resolves to a prescribed action (N00 / 02.E).

Every condition the work order anticipated has a fixed route: what to do, which record code to
write, and whether independent work continues. Nothing here returns an ask, a wait state or a
prerequisite request - ``ask_user`` is false on every route and unknown codes fall through to the
bounded ``UNCLASSIFIED_FAILURE`` path.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_MATRIX_PATH = (
    Path(__file__).resolve().parents[1] / "data" / "cdwo" / "RESOLUTION_MATRIX.json"
)
UNKNOWN_CODE = "UNCLASSIFIED_FAILURE"
# Orchestration states that would turn the work order back into a question loop.
CONTROL_STATES_FORBIDDEN = (
    "waiting_user",
    "needs_prerequisite",
    "operator_ask",
    "requires_user_decision",
    "prerequisites_needed",
    "wait_for_user",
)


@dataclass(frozen=True)
class Route:
    code: str
    action: str
    record_code: str
    task_behavior: str
    instruction: str
    max_additional_attempts: int = 0
    ask_user: bool = False
    requires_user_decision: bool = False
    may_bypass_safety: bool = False

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any], *, code: str | None = None) -> Route:
        return cls(
            code=str(value.get("code") or code),
            action=str(value["action"]),
            record_code=str(value["record_code"]),
            task_behavior=str(value["task_behavior"]),
            instruction=str(value.get("instruction", "")),
            max_additional_attempts=int(value.get("max_additional_attempts") or 0),
            ask_user=bool(value.get("ask_user")),
            requires_user_decision=bool(value.get("requires_user_decision")),
            may_bypass_safety=bool(value.get("may_bypass_safety")),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "action": self.action,
            "record_code": self.record_code,
            "task_behavior": self.task_behavior,
            "instruction": self.instruction,
            "max_additional_attempts": self.max_additional_attempts,
            "ask_user": self.ask_user,
            "requires_user_decision": self.requires_user_decision,
            "may_bypass_safety": self.may_bypass_safety,
        }


def matrix_path() -> Path:
    return DEFAULT_MATRIX_PATH


def _load(path: Path | None = None) -> dict[str, Route]:
    payload = json.loads(Path(path or DEFAULT_MATRIX_PATH).read_text(encoding="utf-8"))
    table = {}
    for row in payload.get("routes") or []:
        route = Route.from_mapping(row)
        table[route.code] = route
    if UNKNOWN_CODE not in table:
        raise ValueError("RESOLUTION_MATRIX_INCOMPLETE")
    return table


_CACHE: dict[str, dict[str, Route]] = {}


def routes(path: Path | None = None) -> dict[str, Route]:
    key = str(Path(path or DEFAULT_MATRIX_PATH).resolve())
    if key not in _CACHE:
        _CACHE[key] = _load(path)
    return dict(_CACHE[key])


def route_work_order_exception(code: str | None, *, path: Path | None = None) -> Route:
    """Resolve an observation to its prescribed route; unknown codes take the bounded catch-all."""
    table = routes(path)
    if code and code in table:
        return table[code]
    fallback = table[UNKNOWN_CODE]
    if not code or code == UNKNOWN_CODE:
        return fallback
    return Route.from_mapping(
        {
            **fallback.as_dict(),
            "code": code,
            "instruction": f"unregistered code {code}: {fallback.instruction}",
        }
    )


def validate_control_state(state: str) -> str:
    """Refuse an orchestration state that would reintroduce an ask/wait loop."""
    if not isinstance(state, str) or not state:
        raise ValueError("CONTROL_STATE_REQUIRED")
    if state in CONTROL_STATES_FORBIDDEN:
        raise ValueError(f"CONTROL_STATE_FORBIDDEN:{state}")
    return state
