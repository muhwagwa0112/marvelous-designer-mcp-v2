"""Typed tool input conversion and runtime-owned domain adapter selection."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any


def parse_recipe(value: dict[str, Any]):
    from .workflows.recipes import recipe_from_payload

    return recipe_from_payload(value)


def compile_recipe(
    value: dict[str, Any], *, native_unit: str, approximation_tolerance_mm: float | None = None
) -> dict[str, Any]:
    from .adapters.pattern import compile_pattern

    recipe = parse_recipe(value)
    compiled = tuple(
        compile_pattern(
            pattern, native_unit=native_unit, approximation_tolerance_mm=approximation_tolerance_mm
        )
        for pattern in recipe.patterns
    )
    return {
        "kind": "recipe_intent",
        "executable": False,
        "patterns": [asdict(pattern) for pattern in compiled],
        "creation_calls": [pattern.creation_operation() for pattern in compiled],
        "native_edge_mapping_required": True,
        "recipe_id": recipe.id,
    }


def run_domain(
    context,
    domain: str,
    profile_id: str,
    payload: dict[str, Any],
    pid: int | None,
    *,
    cancel=lambda: False,
    restore_checkpoint=None,
):
    """Factories are trusted in-process adapters; tool input cannot install one."""
    if context.bridge is None:
        return {"status": "precondition_failed", "reason_code": "V3_BRIDGE_REQUIRED"}
    from .workflows.final_scenarios import FINAL_SCENARIOS, FinalScenarioRunner

    if domain == "recipe" and profile_id in FINAL_SCENARIOS:
        runner = FinalScenarioRunner(context, context.bridge.session(pid), restore_checkpoint)
        try:
            return runner.run(profile_id, payload, cancel)
        except Exception as error:
            # Preserve partial raw observations. Never auto-restore after unknown entry.
            started = bool(runner.report.get("checkpoint") or runner.report["native_results"])
            # A native read that never answered carries its wake diagnostic on the error; keep it
            # with the job like a plain read job does, so the reason is not lost (r39).
            from .read_failure_diagnostics import failure_fields

            return {
                **runner.report,
                "status": "failed" if started else "precondition_failed",
                "effect_state": "unknown" if started else "none",
                "reason_code": str(error),
                "error_type": type(error).__name__,
                **failure_fields(error),
            }
    factory = context.domain_factories.get(domain)
    if factory is None:
        return {
            "status": "precondition_failed",
            "reason_code": "RUNTIME_DOMAIN_PROFILE_UNCONFIGURED",
            "domain": domain,
            "profile_id": profile_id,
            "requires": "reviewed runtime bindings and native observation adapters",
        }
    session = context.bridge.session(pid)
    try:
        handler = factory(session, profile_id)
    except ValueError as error:
        if str(error) != 'EXPORT_UNSAVED_PROJECT_REQUIRES_CHECKPOINT':
            raise
        # Export adapters refuse this observed no-file state while constructing
        # the handler, before any export, source import or domain mutation.
        return {
            'status': 'precondition_failed',
            'reason_code': str(error),
            'effect_state': 'none',
            'native_mutation_started': False,
            'required_preparation': 'save_project_or_owned_checkpoint',
        }
    return handler(payload, cancel=cancel)


def submit_domain_job(
    *, kind: str, request: dict[str, Any], root=None, wait_ms: int = 0
) -> dict[str, Any]:
    """Start one public domain call as a durable broker job (N08 step 1).

    This is the single submission path for public mutation tools: the broker owns the runtime, the
    policy grant and the ticket-free wakeup, so a tool call never becomes a second, direct native
    caller. The client cannot create authority here - the grant fields are validated by the
    broker-owned installation policy, and a missing broker is an explicit refusal.
    """
    from .broker.client import BrokerClient
    from .broker.named_pipe import BrokerUnavailable
    from .broker.store import DuplicateJob

    try:
        job = BrokerClient(root).submit(kind, dict(request), wait_ms=wait_ms)
    except DuplicateJob as error:
        return {
            "status": "rejected",
            "reason_code": "request_identity_reused",
            "detail": str(error),
        }
    except BrokerUnavailable as error:
        return {
            "status": "precondition_failed",
            "reason_code": "broker_unavailable",
            "detail": str(error),
        }
    except ValueError as error:
        # Invalid requests only; a TypeError is a programming error and must surface.
        return {"status": "precondition_failed", "reason_code": str(error)}
    state = job.get("state")
    return {
        "status": state
        if state in {"completed", "failed", "cancelled", "unknown"}
        else "submitted",
        "job": job,
        "job_id": job.get("job_id"),
        "job_backend": "broker",
        "survives_disconnect": True,
        "poll_tool": "md_broker_status",
    }


MUTATION_DOMAINS = frozenset(
    {
        "recipe",
        "export",
        "simulation",
        "animation",
        "advanced",
        "avatar",
        "visual",
        "pattern_ops",
        "sewing_ops",
        "material_ops",
        "physics",
        "hardware_graphics",
        "avatar_arrange",
        "uv_mesh_io",
    }
)


def plan_store_root(context, plan_id: str | None = None) -> Path:
    """New plans use the broker store; existing legacy plans stay in place.

    Prefer the canonical record even if invalid: never fall back to an older
    record with the same id after a signature or state failure.
    """
    bridge = context.bridge
    if bridge is None:
        raise ValueError("V3_BRIDGE_REQUIRED")
    canonical = Path(bridge.root) / "plans"
    if plan_id is not None:
        from .shared.protocol import strict_uuid

        filename = strict_uuid(plan_id) + ".json"
        if (canonical / filename).exists():
            return canonical
        legacy = Path(context.state_root) / "sealed-plans"
        if (legacy / filename).is_file():
            return legacy
    return canonical


def scene_inspection_result(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Expose the same observed document identity the fixture guard compares."""
    from .workorder.policy import document_session_ref

    result = {"status": "ok", "snapshot": snapshot}
    observation = snapshot.get("document_observation") or {}
    if snapshot.get("document_id") is not None and "document_generation" in observation:
        result["document_session_ref"] = document_session_ref(
            snapshot["document_id"], observation["document_generation"]
        )
    return result


def deployment_anchor(context) -> str | None:
    """The installed deployment the broker must run; never a client-supplied path."""
    bridge = getattr(context, "bridge", None)
    deployment = getattr(bridge, "deployment_path", None)
    return None if deployment is None else str(deployment)
