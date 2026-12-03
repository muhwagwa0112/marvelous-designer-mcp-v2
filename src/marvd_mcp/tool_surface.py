"""Runtime-specific discovery; compatibility registration never grants authority."""

from __future__ import annotations

COMMON_TOOLS = frozenset(
    {
        "md_status",
        "md_capability_search",
        "md_capability_describe",
        "md_coverage_report",
        "md_edit_plan",
        "md_plan_intent",
        "md_recipe_compile",
        "md_pattern_from_image",
        "md_usd_normalize_normals",
        "md_project_state",
        "md_garment_prepare",
    }
)
LIVE_TOOLS = frozenset(
    {
        "md_app",
        "md_api_invoke",
        "md_read",
        "md_workflow_execute",
        "md_ui_invoke",
        "md_job_get",
        "md_job_cancel",
        "md_job_find",
        "md_garment_run",
        "md_garment_status",
        "md_visual_capture",
    }
)
AUTHORING_TOOLS = frozenset(
    {
        "md_animation_cache_inspect",
        "md_api_batch",
        "md_fabric_physics",
        "md_batch_edit",
        "md_batch_get",
        "md_simulation_run",
        "md_request_status",
        "md_transaction_begin",
        "md_transaction_commit",
        "md_transaction_rollback",
        "md_transaction_recover",
    }
)
QUALIFIED_AUTHORING_TOOLS = frozenset(
    {
        "md_animation_cache_inspect",
        "md_fabric_physics",
        "md_simulation_run",
        "md_transaction_begin",
        "md_transaction_commit",
        "md_transaction_rollback",
        "md_transaction_recover",
    }
)
QUALIFIED_TOOLS = frozenset(
    {
        "md_scene_inspect",
        "md_geometry_inspect",
        "md_mesh_counts_inspect",
        "md_simulation_inspect",
        "md_internal_records",
        "md_plan_seal",
        "md_plan_apply",
        "md_plan_status",
        "md_plan_cancel",
        "md_plan_restore",
        "md_recovery_inspect",
        "md_domain_run",
        "md_broker_status",
        "md_broker_result",
        "md_broker_events",
        "md_broker_cancel",
    }
)
DIAGNOSTIC_TOOLS = frozenset({"md_dependency_status", "md_contract_describe"})


def tool_visible(name: str, *, mode: str, runtime: str, qualified: bool) -> bool:
    if mode == "compat":
        return True
    if name in COMMON_TOOLS:
        return True
    if mode == "advanced" and name in DIAGNOSTIC_TOOLS:
        return True
    if runtime == "offline" and not qualified:
        # A context that carries a qualified bridge is never an offline planner.
        return False
    if name in LIVE_TOOLS:
        return True
    if mode == "advanced" and name == "md_ui_catalog":
        return True
    if qualified:
        return (
            name in QUALIFIED_TOOLS
            or name in QUALIFIED_AUTHORING_TOOLS
            or (mode == "advanced" and name in {"md_broker_submit", "md_profile_status"})
        )
    return name in AUTHORING_TOOLS
