from copy import deepcopy

from marvd_mcp.garment_repair import (
    AdaptiveObservation,
    AdaptiveRuntime,
    accept_candidate,
    run_adaptive,
)
from marvd_mcp.shared.codec import NativeCodec

PROFILE = {
    "id": "locked",
    "metrics": {"warp_strain_p95": {"unit": "ratio", "max": 1, "required": True}},
}
POLICY = {
    "minimum_interval_seconds": 1,
    "displacement_mm": 0.01,
    "metric_deltas": {"warp_strain_p95": 0.001},
    "consecutive": 2,
}
SPEC = {
    "quality_profile": PROFILE,
    "budget": {"seconds": 100, "native_calls": 100, "repairs": 10},
    "repair_parameters": [{"panel_id": "front", "parameter": "ease", "min": 0, "max": 10}],
}


def quality(value, profile=PROFILE):
    return {
        "quality_profile": deepcopy(profile),
        "quality_state": "pass" if value <= 1 else "fail",
        "errors": [],
        "metrics": [
            {
                "name": "warp_strain_p95",
                "value": value,
                "unit": "ratio",
                "availability": "observed",
                "verdict": "pass" if value <= 1 else "fail",
                "coverage": 1,
                "source_receipts": ["native-observation"],
                "threshold": deepcopy(profile["metrics"]["warp_strain_p95"]),
            }
        ],
    }


def receipt(steps=None):
    result = {
        "transport_state": "responded",
        "api_outcome": "success",
        "postcondition_state": "passed",
        "effect_state": "applied",
    }
    if steps is not None:
        result["result"] = NativeCodec().encode(
            {
                "native_return": True,
                "postcondition": {
                    "adapter": "fixed_steps_completed",
                    "observation_level": "native_completion_contract",
                    "completed_steps": steps,
                },
            }
        )
    return result


class Runtime:
    def __init__(self, value=0.5, defects=False):
        self.value, self.defects = value, defects
        self.steps = self.calls = self.samples = self.applies = self.restores = 0
        self.owned, self.unknown, self.regress, self.missing = True, False, False, False

    def observe(self, **options):
        self.samples += 1
        convergence = {
            "positions_mm": [[0, 0, 0]],
            "topology_sha256": "topology",
            "sample_id": str(self.samples),
            "document_id": "owned",
            "document_epoch": 1,
            "completed_steps": self.steps,
            "observed_monotonic": self.steps / 5,
            "source_receipts": ["export"],
        }
        value = {"quality": quality(self.value), "convergence": {} if self.missing else convergence}
        if self.defects:
            value["defects"] = [
                {
                    "cause": "local_tension",
                    "region": "front",
                    "expected_metric": "warp_strain_p95",
                    "source_receipts": ["diagnosis"],
                    "constraints": ["seam_arclength"],
                    "candidates": [
                        {
                            "panel_id": "front",
                            "parameter": "ease",
                            "family": "ease",
                            "current": 2,
                            "target": 3,
                        }
                    ],
                }
            ]
        return AdaptiveObservation(self, value)

    def simulate(self, steps, **options):
        self.calls += 1
        self.steps += steps
        if self.regress:
            self.value = 1.5
        return receipt(steps)

    def checkpoint(self, **options):
        self.calls += 1
        return {"valid": True, "value": self.value}

    def apply(self, plan, **options):
        self.calls += 1
        self.applies += 1
        if self.unknown:
            return {"transport_state": "uncertain", "effect_state": "unknown"}
        return receipt()

    def restore(self, point, **options):
        self.calls += 1
        self.restores += 1
        self.value = point["value"]
        return receipt()

    def installed(self):
        return AdaptiveRuntime(
            self,
            self.observe,
            self.simulate,
            self.apply,
            lambda *_: True,
            self.checkpoint,
            self.restore,
            lambda: self.owned,
            lambda: self.calls,
        )


def run(runtime):
    return run_adaptive(
        runtime.installed(), SPEC, convergence=POLICY, slice_steps=10, max_steps=100
    )


def test_actual_temporal_stability_and_fit_both_required():
    runtime = Runtime()
    result = run(runtime)
    assert result["status"] == "completed"
    assert result["converged"] is True
    assert result["completed_steps"] == 20
    runtime = Runtime(2)
    result = run(runtime)
    assert result["status"] != "completed"
    assert result["quality_state"] == "fail"
    assert result["completed_steps"] == 100


def test_missing_geometry_blocks_before_native_and_three_no_improvements_stop():
    runtime = Runtime()
    runtime.missing = True
    assert run(runtime)["converged"] is None
    assert runtime.calls == 0
    runtime = Runtime(2, defects=True)
    result = run(runtime)
    assert result["reason_code"] == "REPAIR_THREE_CONSECUTIVE_NO_IMPROVEMENTS"
    assert runtime.applies == runtime.restores == 3
    assert result["completed_steps"] == 30


def test_unknown_native_never_restores_and_regression_restores_owned_best():
    runtime = Runtime(2, defects=True)
    runtime.unknown = True
    result = run(runtime)
    assert result["status"] == "unknown_outcome"
    assert runtime.restores == 0
    runtime = Runtime()
    runtime.regress = True
    result = run(runtime)
    assert result["reason_code"] == "REQUIRED_METRIC_REGRESSION_RESTORED"
    assert runtime.restores == 1 and runtime.value == 0.5


def test_profile_change_cannot_improve_a_candidate():
    changed = deepcopy(PROFILE)
    changed["metrics"]["warp_strain_p95"]["max"] = 3
    result = accept_candidate(quality(2), quality(2, changed), PROFILE)
    assert result["accepted"] is False and result["known"] is False


def test_adaptive_consumes_final_partial_slice_and_rejects_ambiguous_metric_evidence():
    runtime = Runtime()
    policy = {**POLICY, "consecutive": 3}
    result = run_adaptive(
        runtime.installed(), SPEC, convergence=policy, slice_steps=10, max_steps=25
    )
    assert result["status"] == "completed" and result["completed_steps"] == 25
    from marvd_mcp.adapters.simulation import completed_step_count

    assert [
        completed_step_count(row["receipt"], expected)
        for row, expected in zip(result["slices"], [10, 10, 5], strict=True)
    ] == [10, 10, 5]
    assert runtime.calls == 4  # One initial checkpoint plus exactly three slices.
    for fields in (
        {"unit": "mm"},
        {"region": "unobserved-sleeve"},
        {"coverage": True},
        {"value": float("nan")},
        {"value": False},
    ):
        candidate = quality(0.5)
        candidate["metrics"][0].update(fields)
        assert accept_candidate(quality(2), candidate, PROFILE)["known"] is False
    candidate = quality(0.5)
    candidate["metrics"] *= 2
    assert accept_candidate(quality(2), candidate, PROFILE)["known"] is False
    bad = Runtime().installed()
    from dataclasses import replace

    import pytest

    with pytest.raises(ValueError, match="ADAPTIVE_CALL_ACCOUNTING_INVALID"):
        run_adaptive(
            replace(bad, native_call_count=lambda: True),
            SPEC,
            convergence=POLICY,
            slice_steps=10,
            max_steps=25,
        )
    spent = Runtime()
    spent.calls = SPEC["budget"]["native_calls"] - 1
    exhausted = run(spent)
    assert exhausted["reason_code"] == "ADAPTIVE_BUDGET_EXHAUSTED"
    assert spent.calls == SPEC["budget"]["native_calls"] and spent.steps == 0

    class WrongUnitAfterSettling(Runtime):
        def observe(self, **options):
            sample = super().observe(**options)
            if self.steps >= 20:
                sample.value["quality"]["metrics"][0]["unit"] = "mm"
            return sample

    wrong_unit = run(WrongUnitAfterSettling())
    assert wrong_unit["converged"] is True
    assert wrong_unit["status"] == "interrupted" and wrong_unit["quality_state"] == "unknown"
    assert wrong_unit["reason_code"] == "ADAPTIVE_QUALITY_UNOBSERVED"

    class UnknownObservation(ValueError):
        native_outcome_unknown = True

    def uncertain_observe(**options):
        raise UnknownObservation("NATIVE_JOB_BUDGET_OUTCOME_UNCERTAIN")

    uncertain = run_adaptive(
        replace(Runtime().installed(), observe=uncertain_observe),
        SPEC,
        convergence=POLICY,
        slice_steps=10,
        max_steps=25,
    )
    assert uncertain["status"] == "unknown_outcome" and uncertain["effect_state"] == "unknown"
    assert uncertain["completed_steps"] == 0 and uncertain["best_checkpoint"] is None
