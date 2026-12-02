"""Small purpose profiles with design-derived limits, not inferred material limits."""

from copy import deepcopy

from pydantic import Field

from .garment_specs import (
    GarmentBudget,
    GarmentOutputProfile,
    GarmentQualityProfile,
    Number,
    SpecModel,
)
from .shared.codec import digest


class FitGoal(SpecModel):
    id: str
    target_mm: Number = Field(gt=0)
    tolerance_mm: Number = Field(gt=0)
    measurement: dict


class PrepareGoals(SpecModel):
    collision_free: bool = False
    fit: list[FitGoal] = Field(default_factory=list)
    required_metrics: list[str] = Field(default_factory=list)


PROFILE_ID = "editable_static_v1"
# A policy resource ceiling, never an empirical quality or execution guarantee.
DEFAULT_BUDGET = {"seconds": 600.0, "native_calls": 5000, "repairs": 0}


def resolve_profile(profile_id, goals, budget=None):
    goals = PrepareGoals.model_validate(goals)
    if profile_id != PROFILE_ID:
        return None, [
            {
                "feature": "quality.profile",
                "target": profile_id or "profile",
                "reason_code": "GARMENT_PROFILE_UNKNOWN"
                if profile_id
                else "GARMENT_PROFILE_REQUIRED",
            }
        ]
    metrics, grounds = {}, {}
    if goals.collision_free:
        for name in ("thin_surface_collision", "self_collision"):
            metrics[name] = {
                "unit": "boolean",
                "max": 0.0,
                "required": True,
                "minimum_coverage": 1.0,
            }
            grounds[name] = {
                "kind": "design_goal",
                "goal": "collision_free",
                "meaning": "no intersecting surfaces",
            }
    for fit in goals.fit:
        name = "fit." + fit.id
        if name in metrics:
            raise ValueError("GARMENT_FIT_GOAL_DUPLICATE")
        metrics[name] = {
            "unit": "mm",
            "min": fit.target_mm - fit.tolerance_mm,
            "max": fit.target_mm + fit.tolerance_mm,
            "required": True,
            "minimum_coverage": 1.0,
            "measurement": deepcopy(fit.measurement),
        }
        grounds[name] = {
            "kind": "specified_dimension",
            "target_mm": fit.target_mm,
            "tolerance_mm": fit.tolerance_mm,
        }
    missing = sorted(set(goals.required_metrics) - metrics.keys())
    if missing or not metrics:
        return None, [
            {
                "feature": "quality.profile",
                "target": metric,
                "reason_code": "GARMENT_METRIC_PROFILE_UNGROUNDED",
            }
            for metric in missing or ["production_goal"]
        ]
    quality = GarmentQualityProfile.model_validate({"id": PROFILE_ID, "metrics": metrics})
    output = GarmentOutputProfile.model_validate(
        {
            "id": "editable_project_v1",
            "editable_project": True,
            "formats": [],
            "consumer_id": None,
            "require_consumer": False,
            "retopology": False,
            "skinned": False,
        }
    )
    resolved_budget = GarmentBudget.model_validate(budget if budget is not None else DEFAULT_BUDGET)
    values = {
        "quality_profile": quality.model_dump(mode="json"),
        "output_profile": output.model_dump(mode="json"),
        "budget": resolved_budget.model_dump(mode="json"),
    }
    provenance = {
        "source": "marvd_mcp.garment_prepare_profiles",
        "version": 1,
        "profile_id": PROFILE_ID,
        "metric_grounds": grounds,
        "budget_ground": "explicit_resource_limit"
        if budget is not None
        else "source_policy_ceiling_not_completion_estimate",
        "resolved_sha256": digest(values),
    }
    return (values, provenance), []
