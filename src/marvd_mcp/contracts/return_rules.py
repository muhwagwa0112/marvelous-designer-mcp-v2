"""API return semantics, independent of transport and evidence of side effects."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ReturnEvaluation:
    api_outcome: str
    reason_code: str | None = None


def evaluate_api_return(value: Any, rule: str) -> ReturnEvaluation:
    from ..shared.api_returns import evaluate_api_return as evaluate

    return ReturnEvaluation(**evaluate(value, rule))
