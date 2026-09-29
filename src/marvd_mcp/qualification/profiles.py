"""Capability groups and the promotion ladder (R4).

The 92 legacy cases are mapped to capability groups so a change can be judged per group instead of
against one global deployment hash. Qualification (first native evidence from a reviewed fixture)
and production promotion are separate steps: producing the evidence never depends on already being
promoted, and promotion never reuses a qualification-only observation as product proof.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

CAPABILITY_GROUPS = (
    "core_readonly",
    "first_edit",
    "static_export",
    "pattern_sewing",
    "simulation",
    "animation",
    "advanced_external",
    "package",
)

LEVEL_TO_GROUP = {
    "package": "package",
    "offline_unit": "core_readonly",
    "offline_integration": "core_readonly",
    "windows_host": "core_readonly",
}

LADDER = (
    "read_only",
    "first_edit",
    "static_export",
    "pattern_sewing",
    "simulation",
    "animation",
    "advanced_external",
)


def capability_group_for_level(
    level: str, *, case_id: str | None = None, overrides: Mapping[str, str] | None = None
) -> str:
    if case_id is not None and overrides and case_id in overrides:
        group = overrides[case_id]
    else:
        group = LEVEL_TO_GROUP.get(str(level), "core_readonly")
    if group not in CAPABILITY_GROUPS:
        raise ValueError(f"CAPABILITY_GROUP_INVALID:{group}")
    return group


def aggregate_gate(decisions: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, int]]:
    """Count reuse/retest/blocked per group; ``required_retest`` also counts as not-ready."""
    summary: dict[str, dict[str, int]] = {}
    for decision in decisions:
        group = str(decision.get("capability", "unknown"))
        bucket = summary.setdefault(
            group,
            {
                "reuse": 0,
                "required_retest": 0,
                "retest_group": 0,
                "blocked": 0,
                "not_run": 0,
                "ready": 0,
            },
        )
        kind = str(decision.get("decision", "blocked"))
        if kind not in bucket:
            kind = "blocked"
        bucket[kind] += 1
        bucket["ready"] = bucket["reuse"]
    return summary
