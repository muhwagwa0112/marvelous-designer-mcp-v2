"""Typed tool input conversion and runtime-owned domain adapter selection."""
from __future__ import annotations

from dataclasses import asdict
from typing import Any


def parse_recipe(value: dict[str, Any]):
    from .workflows.recipes import recipe_from_payload
    return recipe_from_payload(value)


def compile_recipe(value: dict[str, Any], *, native_unit: str,
                   approximation_tolerance_mm: float | None = None) -> dict[str, Any]:
    from .adapters.pattern import compile_pattern
    recipe = parse_recipe(value)
    compiled = tuple(compile_pattern(pattern, native_unit=native_unit,
                                     approximation_tolerance_mm=approximation_tolerance_mm)
                     for pattern in recipe.patterns)
    return {"kind": "recipe_intent", "executable": False,
            "patterns": [asdict(pattern) for pattern in compiled],
            "creation_calls": [pattern.creation_operation() for pattern in compiled],
            "native_edge_mapping_required": True, "recipe_id": recipe.id}


def run_domain(context, domain: str, profile_id: str, payload: dict[str, Any], pid: int | None,
               *, cancel=lambda: False):
    """Factories are trusted in-process adapters; tool input cannot install one."""
    if context.bridge is None:
        return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
    factory = context.domain_factories.get(domain)
    if factory is None:
        return {"status": "precondition_failed", "reason_code": "RUNTIME_DOMAIN_PROFILE_UNCONFIGURED",
                "domain": domain, "profile_id": profile_id,
                "requires": "reviewed runtime bindings and native observation adapters"}
    session = context.bridge.session(pid)
    handler = factory(session, profile_id)
    return handler(payload, cancel=cancel)
