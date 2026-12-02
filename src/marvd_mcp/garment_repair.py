"""Bounded causal repairs over source-owned, journaled native adapters.

No native capability is guessed here. A server-installed runtime supplies observed
defects, parameter readbacks, deterministic constraints and owned checkpoints.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass

from .adapters.simulation import completed_step_count, settled_result
from .garment_quality import validate_profile
from .shared.codec import digest

CAUSE_PARAMETERS = {
    "missing_seam": {"seam_partner", "seam_range", "seam_direction"},
    "wrong_seam": {"seam_partner", "seam_range", "seam_direction"},
    "local_tension": {"ease", "curve", "dart_distribution"},
    "sleeve_twist": {"seam_direction", "notch", "arrangement"},
    "layer_penetration": {"layer_order", "initial_offset", "collision"},
    "collar_collapse": {"fold", "strengthen", "grain", "material"},
    "unintended_wrinkle": {"ease", "compression", "particle_distance"},
}


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("REPAIR_FINITE_NUMBER_REQUIRED")
    return float(value)


def diagnose(spec, observation, history=()):
    """Only adapter-observed causes; a bad aggregate metric does not identify a cause."""
    failures = {}
    for attempt in history:
        cause = attempt.get("cause")
        failures[cause] = 0 if attempt.get("accepted") else failures.get(cause, 0) + 1
    defects = []
    for defect in observation.get("defects", []):
        if (
            not isinstance(defect, dict)
            or defect.get("cause") not in CAUSE_PARAMETERS
            or not defect.get("source_receipts")
            or not defect.get("region")
            or not defect.get("expected_metric")
            or failures.get(defect["cause"], 0) >= 3
        ):
            continue
        defects.append(deepcopy(defect))
    return defects


def plan_repair(defect, allowed_parameters, budget):
    """Small finite candidates must fit both the spec bound and causal parameter family."""
    if budget.get("repairs", 0) < 1 or budget.get("native_calls", 0) < 1:
        return {"status": "no_repair", "reason_code": "REPAIR_BUDGET_EXHAUSTED"}
    allowed = {(item["panel_id"], item["parameter"]): item for item in allowed_parameters}
    if len(allowed) != len(allowed_parameters):
        return {"status": "no_repair", "reason_code": "REPAIR_PARAMETER_DUPLICATE"}
    for candidate in defect.get("candidates", []):
        key = (candidate.get("panel_id"), candidate.get("parameter"))
        bounds = allowed.get(key)
        if not bounds or candidate.get("family") not in CAUSE_PARAMETERS[defect["cause"]]:
            continue
        try:
            low, high = _number(bounds["min"]), _number(bounds["max"])
            current, target = _number(candidate["current"]), _number(candidate["target"])
        except (KeyError, ValueError, TypeError):
            continue
        if not low <= current <= high or high <= low:
            continue
        step = min(abs(target - current), (high - low) / 4)
        target = max(low, min(high, current + math.copysign(step, target - current)))
        if target == current:
            continue
        return {
            "status": "planned",
            "cause": defect["cause"],
            "region": defect["region"],
            "expected_metric": defect["expected_metric"],
            "source_receipts": defect["source_receipts"],
            "change": {
                "panel_id": key[0],
                "parameter": key[1],
                "before": current,
                "after": target,
                "family": candidate["family"],
            },
            "constraints": deepcopy(defect.get("constraints", [])),
        }
    return {"status": "no_repair", "reason_code": "NO_CAUSAL_PARAMETER_WITHIN_BOUNDS"}


def _quality_values(quality, profile):
    if quality.get("quality_profile") != profile or quality.get("errors"):
        return None
    rows = quality.get("metrics")
    if type(rows) is not list or any(
        type(item) is not dict or type(item.get("name")) is not str for item in rows
    ):
        return None
    values = {item["name"]: item for item in rows}
    if len(values) != len(rows):
        return None
    required = {
        name: rule for name, rule in validate_profile(profile).items() if rule.get("required", True)
    }
    if not required:
        return None
    output = {}
    for name, rule in required.items():
        metric = values.get(name, {})
        if (
            metric.get("availability") != "observed"
            or metric.get("verdict") not in {"pass", "fail"}
            or not metric.get("source_receipts")
            or metric.get("threshold") != rule
            or metric.get("unit") != rule["unit"]
            or metric.get("region") != rule.get("region")
            or type(metric.get("coverage")) not in (int, float)
            or not math.isfinite(metric["coverage"])
            or not 0 <= metric["coverage"] <= 1
            or metric["coverage"] < rule.get("minimum_coverage", 1)
            or type(metric.get("value")) not in (int, float)
            or not math.isfinite(metric["value"])
        ):
            return None
        value = _number(metric.get("value"))
        output[name] = max(rule.get("min", -math.inf) - value, 0, value - rule.get("max", math.inf))
    return output


def accept_candidate(before_quality, after_quality, locked_profile, *, minimum_improvement=0):
    """Compare every required metric with the identical immutable profile."""
    before = _quality_values(before_quality, locked_profile)
    after = _quality_values(after_quality, locked_profile)
    if before is None or after is None:
        return {"accepted": False, "known": False, "reason_code": "REPAIR_QUALITY_UNOBSERVED"}
    if any(after[name] > before[name] for name in before):
        return {
            "accepted": False,
            "known": True,
            "regression": True,
            "reason_code": "REQUIRED_METRIC_REGRESSION",
        }
    if isinstance(minimum_improvement, dict):
        limits = {name: _number(minimum_improvement.get(name, 0)) for name in before}
        if set(minimum_improvement) - set(before) or any(v < 0 for v in limits.values()):
            raise ValueError("REPAIR_IMPROVEMENT_LIMIT_INVALID")
    elif _number(minimum_improvement) == 0:
        limits = {name: 0 for name in before}
    else:
        raise ValueError("REPAIR_IMPROVEMENT_REQUIRES_PER_METRIC_UNITS")
    improvement = {name: before[name] - after[name] for name in before}
    accepted = any(improvement[name] > limits[name] for name in before)
    return {
        "accepted": accepted,
        "known": True,
        "regression": False,
        "improvement": improvement,
        "reason_code": None if accepted else "REPAIR_NO_IMPROVEMENT",
    }


@dataclass(frozen=True)
class AdaptiveObservation:
    source: object
    value: dict


@dataclass(frozen=True)
class AdaptiveRuntime:
    """Install in host code; callbacks must reserve their passed native-call budget.

    All native effects (including checkpoint restore) use the parent's stages.call.
    observe returns AdaptiveObservation bound to source; each mutator returns its
    real native receipt. Ownership includes writer, document and external-edit fence.
    native_call_count is the cumulative accepted parent-job count, including
    preparation stages within that job; it must not restart at phase entry.
    """

    source: object
    observe: Callable
    simulate_slice: Callable
    apply_repair: Callable
    validate_repair: Callable
    capture_checkpoint: Callable
    restore_checkpoint: Callable
    ownership_valid: Callable
    native_call_count: Callable


def run_adaptive(
    runtime,
    spec,
    *,
    convergence,
    slice_steps,
    max_steps,
    minimum_improvement=0,
    cancel=lambda: False,
    clock=time.monotonic,
):
    """Observe after each completed slice, then repair only qualified causal defects."""
    from .settling_observation import ConvergenceTracker

    if not isinstance(runtime, AdaptiveRuntime):
        raise ValueError("TRUSTED_ADAPTIVE_RUNTIME_REQUIRED")
    spec = (
        spec.model_dump(mode="json", exclude_none=True)
        if hasattr(spec, "model_dump")
        else deepcopy(spec)
    )
    profile = deepcopy(spec["quality_profile"])
    validate_profile(profile)
    profile_hash = digest(profile)
    budget = spec["budget"]
    if (
        type(slice_steps) is not int
        or type(max_steps) is not int
        or not 0 < slice_steps <= max_steps
        or type(budget["native_calls"]) is not int
        or type(budget["repairs"]) is not int
        or budget["native_calls"] < 1
        or budget["repairs"] < 0
    ):
        raise ValueError("ADAPTIVE_BUDGET_INVALID")
    deadline = clock() + _number(budget["seconds"])
    start_calls = runtime.native_call_count()
    if type(start_calls) is not int or start_calls < 0:
        raise ValueError("ADAPTIVE_CALL_ACCOUNTING_INVALID")
    last_calls = start_calls
    tracker = ConvergenceTracker(convergence)
    report = {
        "status": "running",
        "effect_state": "none",
        "postcondition_state": "not_checked",
        "quality_state": "unknown",
        "converged": None,
        "completed_steps": 0,
        "repairs": [],
        "slices": [],
        "quality_profile_sha256": profile_hash,
        "best_checkpoint": None,
        "reason_code": None,
    }

    def remaining():
        nonlocal last_calls
        if digest(profile) != profile_hash or digest(spec["quality_profile"]) != profile_hash:
            raise ValueError("LOCKED_QUALITY_PROFILE_CHANGED")
        if cancel():
            raise ValueError("ADAPTIVE_CANCELLED_AT_BOUNDARY")
        if runtime.ownership_valid() is not True:
            raise ValueError("ADAPTIVE_OWNERSHIP_LOST")
        current_calls = runtime.native_call_count()
        if type(current_calls) is not int or current_calls < last_calls:
            raise ValueError("ADAPTIVE_CALL_ACCOUNTING_INVALID")
        last_calls = current_calls
        # GarmentSpec's cap covers the complete accepted parent, including
        # creation/admission/checkpoints before adaptation. Phase entry cannot
        # reset the caller's remaining allowance by subtracting start_calls.
        calls = current_calls
        if clock() >= deadline or calls >= budget["native_calls"]:
            raise ValueError("ADAPTIVE_BUDGET_EXHAUSTED")
        return budget["native_calls"] - calls

    def observe():
        taken = runtime.observe(native_call_budget=remaining(), locked_profile=deepcopy(profile))
        if not isinstance(taken, AdaptiveObservation) or taken.source is not runtime.source:
            raise ValueError("ADAPTIVE_OBSERVATION_SOURCE_MISMATCH")
        value = deepcopy(taken.value)
        if value.get("quality", {}).get("quality_profile") != profile:
            raise ValueError("LOCKED_QUALITY_PROFILE_CHANGED")
        remaining()
        return value

    def checkpoint():
        point = runtime.capture_checkpoint(native_call_budget=remaining())
        if not isinstance(point, dict) or point.get("valid") is not True:
            raise ValueError("ADAPTIVE_CHECKPOINT_UNCONFIRMED")
        return point

    def receipt(result):
        if not isinstance(result, dict) or not settled_result(result):
            report["effect_state"] = "unknown"
            raise ValueError("ADAPTIVE_NATIVE_OUTCOME_UNCONFIRMED")
        report["effect_state"] = "applied"

    def mutate(callback, *args):
        call_budget = remaining()
        report["effect_state"] = "unknown"  # Lost acknowledgement must not look effect-free.
        result = callback(*args, native_call_budget=call_budget)
        receipt(result)
        return result

    try:
        before = observe()
        best = deepcopy(before["quality"])
        initial = tracker.append(before)
        if initial["converged"] is None:
            raise ValueError(initial["reason_code"])
        if _quality_values(best, profile) is None:
            raise ValueError("ADAPTIVE_QUALITY_UNOBSERVED")
        report["best_checkpoint"] = checkpoint()
        repair_count = 0
        while True:
            remaining()
            requested = min(slice_steps, max_steps - report["completed_steps"])
            if requested <= 0:
                raise ValueError("ADAPTIVE_STEP_BUDGET_EXHAUSTED")
            result = mutate(runtime.simulate_slice, requested)
            if completed_step_count(result, requested) != requested:
                report["effect_state"] = "unknown"
                raise ValueError("ADAPTIVE_COMPLETED_STEPS_UNOBSERVED")
            report["completed_steps"] += requested
            after = observe()
            convergence_result = tracker.append(after)
            if convergence_result["converged"] is None:
                raise ValueError(convergence_result["reason_code"])
            report["slices"].append(
                {
                    "receipt": result,
                    "convergence": convergence_result,
                    "quality_state": after["quality"].get("quality_state"),
                }
            )
            report["converged"] = convergence_result["converged"]
            report["quality_state"] = after["quality"].get("quality_state", "unknown")
            comparison = accept_candidate(
                best, after["quality"], profile, minimum_improvement=minimum_improvement
            )
            if not comparison["known"]:
                report["quality_state"] = "unknown"
                raise ValueError("ADAPTIVE_QUALITY_UNOBSERVED")
            if comparison["known"] and comparison.get("regression"):
                restored = mutate(runtime.restore_checkpoint, report["best_checkpoint"])
                report["restore_receipt"] = restored
                raise ValueError("REQUIRED_METRIC_REGRESSION_RESTORED")
            if comparison["accepted"]:
                best, report["best_checkpoint"] = deepcopy(after["quality"]), checkpoint()
            if report["converged"] is True and report["quality_state"] == "pass":
                report.update(status="completed", postcondition_state="passed")
                return report
            defects = diagnose(spec, after, report["repairs"])
            if not defects:
                if after.get("defects"):
                    raise ValueError("REPAIR_CAUSE_NO_PROGRESS_OR_UNQUALIFIED")
                before = after
                continue
            if repair_count >= budget["repairs"]:
                raise ValueError("REPAIR_BUDGET_EXHAUSTED")
            plan = plan_repair(
                defects[0],
                spec["repair_parameters"],
                {"repairs": budget["repairs"] - repair_count, "native_calls": remaining()},
            )
            if plan["status"] != "planned":
                raise ValueError(plan["reason_code"])
            plan["rollback_checkpoint"] = deepcopy(report["best_checkpoint"])
            if runtime.validate_repair(deepcopy(plan), after) is not True:
                raise ValueError("REPAIR_DETERMINISTIC_CONSTRAINT_FAILED")
            changed = mutate(runtime.apply_repair, plan)
            repair_count += 1
            candidate = observe()
            decision = accept_candidate(
                after["quality"],
                candidate["quality"],
                profile,
                minimum_improvement=minimum_improvement,
            )
            report["repairs"].append({**plan, **decision, "receipt": changed})
            if not decision["known"]:
                raise ValueError("REPAIR_QUALITY_UNOBSERVED")
            if not decision["accepted"]:
                restored = mutate(runtime.restore_checkpoint, report["best_checkpoint"])
                report["repairs"][-1]["restore_receipt"] = restored
            else:
                best, report["best_checkpoint"] = deepcopy(candidate["quality"]), checkpoint()
            failed = 0
            for attempt in reversed(report["repairs"]):
                if attempt["cause"] == plan["cause"]:
                    if attempt["accepted"]:
                        break
                    failed += 1
            if failed >= 3:
                report["stopped_cause"] = plan["cause"]
                raise ValueError("REPAIR_THREE_CONSECUTIVE_NO_IMPROVEMENTS")
            tracker.reset()  # Changes invalidate convergence history; acquire a fresh baseline.
            before = observe()
            baseline = tracker.append(before)
            if baseline["converged"] is None:
                raise ValueError(baseline["reason_code"])
    except Exception as error:
        if getattr(error, "native_outcome_unknown", False):
            report["effect_state"] = "unknown"
        report.update(
            status="unknown_outcome" if report["effect_state"] == "unknown" else "interrupted",
            reason_code=str(error),
            postcondition_state="not_checked",
        )
        # No catch-all restore: unknown native results and lost ownership forbid it.
        return report
