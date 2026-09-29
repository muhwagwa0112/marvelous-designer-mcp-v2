"""Four independent outcome axes, with no ask/wait state and no collapsed ``completed`` flag.

``02_EXECUTION_AUTHORITY.md`` D requires implementation, verification, delivery and production to be
reported separately: a host test that could not run does not make the code incomplete, and code
existing does not promote a native result. ``record_task_outcome`` is the single writer for that
record, so no task can quietly report a single boolean.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .exceptions import validate_control_state

IMPLEMENTATION_STATES = ("implemented", "incomplete")
VERIFICATION_STATES = (
    "passed",
    "failed",
    "not_run_environment",
    "not_run_auth",
    "not_run_protected_state",
    "inconclusive",
)
DELIVERY_STATES = ("packaged", "packaging_failed")
PRODUCTION_STATES = ("not_touched",)


@dataclass(frozen=True)
class TaskOutcome:
    task_id: str
    implementation: str
    verification: str
    delivery: str
    production: str = "not_touched"
    record_codes: tuple[str, ...] = ()
    tests: tuple[Mapping[str, Any], ...] = ()
    artifacts: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)
    control_state: str = "running"

    def __post_init__(self) -> None:
        if not isinstance(self.task_id, str) or not self.task_id:
            raise ValueError("TASK_ID_REQUIRED")
        for name, value, allowed in (
            ("implementation", self.implementation, IMPLEMENTATION_STATES),
            ("verification", self.verification, VERIFICATION_STATES),
            ("delivery", self.delivery, DELIVERY_STATES),
            ("production", self.production, PRODUCTION_STATES),
        ):
            if value not in allowed:
                raise ValueError(f"{name.upper()}_STATE_INVALID:{value}")
        validate_control_state(self.control_state)
        if self.verification == "passed" and not self.tests:
            raise ValueError("PASSED_WITHOUT_TEST_RECORD")

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "implementation": self.implementation,
            "verification": self.verification,
            "delivery": self.delivery,
            "production": self.production,
            "record_codes": list(self.record_codes),
            "tests": [dict(row) for row in self.tests],
            "artifacts": list(self.artifacts),
            "notes": list(self.notes),
            "control_state": self.control_state,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> TaskOutcome:
        return cls(
            task_id=str(value["task_id"]),
            implementation=str(value["implementation"]),
            verification=str(value["verification"]),
            delivery=str(value["delivery"]),
            production=str(value.get("production", "not_touched")),
            record_codes=tuple(value.get("record_codes") or ()),
            tests=tuple(value.get("tests") or ()),
            artifacts=tuple(value.get("artifacts") or ()),
            notes=tuple(value.get("notes") or ()),
            control_state=str(value.get("control_state", "running")),
        )


def record_task_outcome(outcome: TaskOutcome | Mapping[str, Any], *, store: Path) -> dict[str, Any]:
    """Append one task outcome to the run's JSONL store and return the stored record."""
    record = outcome if isinstance(outcome, TaskOutcome) else TaskOutcome.from_mapping(outcome)
    payload = record.as_dict()
    path = Path(store)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, sort_keys=True, ensure_ascii=False) + "\n")
    return payload


def read_task_outcomes(*, store: Path) -> list[dict[str, Any]]:
    path = Path(store)
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows
