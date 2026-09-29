"""Bounded multi-step batches with explicit limits and boundary-only cancellation (R5).

A batch states up front how many steps and how much compute it may spend, and what it produced is
returned even when it stops early (partial effect retention). Cancellation is honoured between
steps only: a native call under way is never reported as cancelled, and a failed step stops the
batch instead of continuing into work whose preconditions just changed.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

DEFAULT_MAX_STEPS = 8
DEFAULT_COMPUTE_BUDGET_SECONDS = 120.0


@dataclass(frozen=True)
class BatchPlan:
    name: str
    steps: Sequence[Mapping[str, Any]]
    max_steps: int = DEFAULT_MAX_STEPS
    compute_budget_seconds: float = DEFAULT_COMPUTE_BUDGET_SECONDS

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("BATCH_NAME_REQUIRED")
        if self.max_steps < 1:
            raise ValueError("BATCH_STEP_LIMIT_INVALID")
        if not (self.compute_budget_seconds > 0):
            raise ValueError("BATCH_BUDGET_INVALID")
        if len(self.steps) > self.max_steps:
            raise ValueError("BATCH_STEP_LIMIT_EXCEEDED")

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "steps": [dict(step) for step in self.steps],
            "max_steps": self.max_steps,
            "compute_budget_seconds": self.compute_budget_seconds,
        }


class BatchRunner:
    def __init__(
        self,
        execute: Callable[[Mapping[str, Any], Mapping[str, Any]], Mapping[str, Any]],
        *,
        clock: Callable[[], float] = time.monotonic,
        cancel: Callable[[], bool] = lambda: False,
    ) -> None:
        self.execute = execute
        self.clock = clock
        self.cancel = cancel

    def run(self, plan: BatchPlan, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        context = dict(context or {})
        started = self.clock()
        results: list[dict[str, Any]] = []
        status, cancelled, budget = "completed", False, False
        for index, step in enumerate(plan.steps):
            if self.cancel():
                cancelled, status = True, "cancelled"
                break
            if (self.clock() - started) > plan.compute_budget_seconds:
                budget, status = True, "budget_exceeded"
                break
            step_started = self.clock()
            try:
                outcome = dict(self.execute(step, context) or {})
            except Exception as error:  # noqa: BLE001 - the batch records and stops, never swallows
                results.append(
                    {
                        "index": index,
                        "id": step.get("id"),
                        "status": "failed",
                        "reason_code": type(error).__name__,
                        "duration_ms": int((self.clock() - step_started) * 1000),
                    }
                )
                status = "failed"
                break
            results.append(
                {
                    "index": index,
                    "id": step.get("id"),
                    "status": outcome.get("status", "ok"),
                    "reason_code": outcome.get("reason_code"),
                    "effect_state": outcome.get("effect_state"),
                    "detail": outcome.get("detail"),
                    "duration_ms": int((self.clock() - step_started) * 1000),
                }
            )
            if outcome.get("status") in {"failed", "blocked", "precondition_failed", "unknown"}:
                status = str(outcome.get("status"))
                break
        return {
            "status": status,
            "plan": plan.name,
            "steps": results,
            "completed_steps": sum(1 for row in results if row["status"] == "ok"),
            "cancelled_at_boundary": cancelled,
            "budget_exceeded": budget,
            "duration_ms": int((self.clock() - started) * 1000),
        }
