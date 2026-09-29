"""One consistent read batch instead of scattered reads (R5).

Observing a document used to mean many independent reads from different call sites, each with its
own cost and its own idea of "now", and mutable rows could be cached for the lifetime of a client.
A batch fixes the cost up front (a call budget), counts what it actually spent, reports per-workflow
failures instead of hiding them, and hands out deep copies - never a live mutable row. A refresh
re-reads only the workflows the caller asks for and marks the rest ``stale`` on purpose.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from ..shared.codec import digest
from ..shared.protocol import iso_time

DEFAULT_READ_PLAN = ("scene_info", "runtime_manifest", "list_patterns", "list_fabrics")
MAX_READ_CALLS = 12


@dataclass(frozen=True)
class ReadBatch:
    values: Mapping[str, Any]
    calls: int
    digest: str
    observed_at: str
    field_errors: Mapping[str, str] = field(default_factory=dict)
    stale: tuple[str, ...] = ()
    # A fresh batch is a new sequence position and carries the document state it observed, so a
    # later comparison never reuses an older expectation (N07 step 5).
    sequence: int = 0
    expected_state: Mapping[str, Any] = field(default_factory=dict)

    def get(self, workflow: str) -> Any:
        if workflow in self.stale:
            raise ValueError("READ_BATCH_STALE")
        return deepcopy(self.values.get(workflow))

    def as_dict(self) -> dict[str, Any]:
        return {
            "values": {key: deepcopy(value) for key, value in self.values.items()},
            "calls": self.calls,
            "digest": self.digest,
            "observed_at": self.observed_at,
            "field_errors": dict(self.field_errors),
            "stale": list(self.stale),
            "sequence": self.sequence,
            "expected_state": dict(self.expected_state),
        }


def read_one(session, workflow: str) -> Any:
    """Single reviewed read; the one place that knows the per-workflow read arguments."""
    kwargs = {"details": True} if workflow == "list_patterns" else None
    return session.read(workflow, kwargs) if kwargs else session.read(workflow)


_read_one = read_one


def _next_batch(
    session, *, values, calls, payload, errors, clock, stale: tuple[str, ...] = ()
) -> ReadBatch:
    """Build the next batch, advancing the session sequence and carrying its expected state."""
    sequence = int(getattr(session, "read_sequence", 0)) + 1
    try:
        session.read_sequence = sequence
    except AttributeError:  # a frozen/foreign session still gets a usable batch
        sequence = 1
    expected = dict(getattr(session, "expected_state", {}) or {})
    return ReadBatch(
        values=values,
        calls=calls,
        digest=digest(payload),
        observed_at=iso_time(clock()),
        field_errors=errors,
        stale=stale,
        sequence=sequence,
        expected_state=expected,
    )


def collect_read_batch(
    session,
    *,
    workflows: Sequence[str] = DEFAULT_READ_PLAN,
    max_calls: int = MAX_READ_CALLS,
    clock: Callable[[], float] = time.time,
) -> ReadBatch:
    """Read the reviewed field set once, bounded by ``max_calls`` native reads."""
    if max_calls < 1:
        raise ValueError("READ_BUDGET_INVALID")
    planned = tuple(dict.fromkeys(workflows))
    if len(planned) > max_calls:
        raise ValueError("READ_BUDGET_EXCEEDED")
    values: dict[str, Any] = {}
    errors: dict[str, str] = {}
    calls = 0
    for workflow in planned:
        calls += 1
        try:
            values[workflow] = deepcopy(_read_one(session, workflow))
        except Exception as error:  # noqa: BLE001 - a partial batch is reported, not hidden
            errors[workflow] = type(error).__name__
    payload = {key: values[key] for key in sorted(values)}
    return _next_batch(
        session, values=values, calls=calls, payload=payload, errors=errors, clock=clock
    )


def refresh_read_batch(
    batch: ReadBatch,
    session,
    *,
    workflows: Sequence[str],
    max_calls: int = MAX_READ_CALLS,
    clock: Callable[[], float] = time.time,
) -> ReadBatch:
    """Re-read only ``workflows``; everything else is marked stale rather than reused blindly."""
    requested = tuple(dict.fromkeys(workflows))
    if len(requested) > max_calls:
        raise ValueError("READ_BUDGET_EXCEEDED")
    values = {key: deepcopy(value) for key, value in batch.values.items()}
    errors = dict(batch.field_errors)
    calls = 0
    for workflow in requested:
        calls += 1
        try:
            values[workflow] = deepcopy(_read_one(session, workflow))
            errors.pop(workflow, None)
        except Exception as error:  # noqa: BLE001
            errors[workflow] = type(error).__name__
    stale = tuple(sorted(set(values) - set(requested)))
    payload = {key: values[key] for key in sorted(values)}
    return _next_batch(
        session,
        values=values,
        calls=calls,
        payload=payload,
        errors=errors,
        clock=clock,
        stale=stale,
    )
