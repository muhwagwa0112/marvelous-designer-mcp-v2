"""Typed tool input conversion and runtime-owned domain adapter selection."""

from __future__ import annotations

from dataclasses import asdict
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
    handler = factory(session, profile_id)
    return handler(payload, cancel=cancel)


def submit_domain_job(*, kind: str, request: dict[str, Any], root=None) -> dict[str, Any]:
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
        job = BrokerClient(root).submit(kind, dict(request))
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
    except (TypeError, ValueError) as error:
        return {"status": "precondition_failed", "reason_code": str(error)}
    return {"status": "submitted", "job": job, "job_id": job.get("job_id")}


MUTATION_DOMAINS = frozenset({"export", "simulation", "animation", "advanced"})


def deployment_anchor(context) -> str | None:
    """The installed deployment the broker must run; never a client-supplied path."""
    bridge = getattr(context, "bridge", None)
    deployment = getattr(bridge, "deployment_path", None)
    return None if deployment is None else str(deployment)
