"""Focused tests for the bounded settling observation: trajectory, controls and refusals."""
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.settling_observation import observe_settling
from marvd_mcp.shared.cloth_coordinates import full_cloth_observation
from marvd_mcp.shared.codec import NativeCodec

XYZ = [0.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0, 150.0, 0.0, 0.0, 0.0, 2.0]
CLOTH = "api.utility_api.GetClothPositions"
SIMULATE = "api.utility_api.Simulate"


def _shift(amount):
    return [value + amount for value in XYZ]


def cloth_receipt(positions):
    observation = full_cloth_observation(positions, positions)
    return {"transport_state": "responded", "api_outcome": "success",
            "postcondition_state": "passed", "effect_state": "none", "native_started": True,
            "request_id": str(uuid4()),
            "result": NativeCodec().encode({"native_return": None, "postcondition": observation})}


def simulate_receipt(steps, *, postcondition_state="passed"):
    postcondition = {"adapter": "fixed_steps_completed",
                     "observation_level": "native_completion_contract",
                     "completed_steps": steps}
    return {"transport_state": "responded", "api_outcome": "success",
            "postcondition_state": postcondition_state, "effect_state": "applied",
            "native_started": True, "request_id": str(uuid4()),
            "result": NativeCodec().encode({"native_return": True, "postcondition": postcondition})}


class Session:
    def __init__(self, reads, *, simulate=None, bindings=True):
        self._reads = list(reads)
        self._simulate = simulate or (lambda steps: simulate_receipt(steps))
        self.calls = []
        entries = {}
        if bindings:
            entries = {CLOTH: {"effects": ["scene_read"],
                               "required_postconditions": ["cloth_positions_sampled"]},
                       SIMULATE: {"max_call_steps": 16,
                                  "postcondition_adapter": "fixed_steps_completed"}}
        self.bridge = SimpleNamespace(bindings=entries)

    def call(self, operation, **kwargs):
        self.calls.append((operation["function"], list(operation["args"]),
                           kwargs.get("observed_preconditions")))
        if operation["function"] == "GetClothPositions":
            return cloth_receipt(self._reads.pop(0))
        return self._simulate(operation["args"][0])


def test_measured_motion_then_rest_is_the_only_settled_claim():
    session = Session([XYZ, XYZ, _shift(1.0), _shift(2.0), _shift(2.0), _shift(2.0)])
    receipts = []
    observation = observe_settling(session, steps=16, on_receipt=receipts.append)
    assert [call[0] for call in session.calls] == (
        ["GetClothPositions"] * 2 + ["Simulate", "GetClothPositions"] * 4)
    assert [call[1] for call in session.calls if call[0] == "Simulate"] == [[4.0], [4.0], [4.0], [4.0]]
    assert all(call[2] == ("simulation_preconditions_observed",)
               for call in session.calls if call[0] == "Simulate")
    # Displacements are measured between consecutive samples, so the second chunk moves the
    # cloth by the same 1.0 it moved the first chunk.
    assert observation["displacement_per_chunk"] == [1.0, 1.0, 0.0, 0.0]
    assert observation["moved"] is True and observation["fixed_point_reached"] is True
    assert observation["settled"] is True and observation["completed_steps"] == 16
    assert observation["negative_control"] == {"reads": 2, "displacement": 0.0,
                                               "scope": "two cloth reads with no solver call in between"}
    assert observation["chunks"][0]["requested_steps"] == 4
    assert len(receipts) == 2 + 8 and observation["vertex_count"] == 4
    assert len(observation["evidence_id"]) == 64


def test_a_cloth_that_never_moves_is_measured_not_claimed():
    session = Session([XYZ, XYZ, XYZ, XYZ, XYZ, XYZ])
    observation = observe_settling(session, steps=16)
    assert observation["displacement_per_chunk"] == [0.0, 0.0, 0.0, 0.0]
    assert observation["moved"] is False and observation["fixed_point_reached"] is True
    assert observation["settled"] is False


def test_cloth_moving_without_our_steps_refuses_before_any_solver_call():
    session = Session([XYZ, _shift(0.5)])
    with pytest.raises(ValueError, match="MOVING_BEFORE_SIMULATION"):
        observe_settling(session, steps=16)
    assert [call[0] for call in session.calls] == ["GetClothPositions"] * 2


def test_missing_reviewed_cloth_read_refuses_before_any_call():
    session = Session([XYZ], bindings=False)
    with pytest.raises(ValueError, match="SETTLING_CLOTH_BINDING_REQUIRED"):
        observe_settling(session, steps=16)
    assert session.calls == []


@pytest.mark.parametrize("steps,reason", [(0, "OUT_OF_BOUNDS"), (17, "OUT_OF_BOUNDS"),
                                          ("4", "OUT_OF_BOUNDS"), (True, "OUT_OF_BOUNDS")])
def test_step_bounds_are_the_binding_budget(steps, reason):
    session = Session([XYZ])
    with pytest.raises(ValueError, match=reason):
        observe_settling(session, steps=steps)
    assert session.calls == []


def test_an_unsettled_solver_receipt_is_refused_not_measured():
    session = Session([XYZ, XYZ, XYZ],
                      simulate=lambda steps: simulate_receipt(steps, postcondition_state="failed"))
    with pytest.raises(ValueError, match="SETTLING_SIMULATE_UNSETTLED"):
        observe_settling(session, steps=16)


def test_uneven_steps_stay_within_the_requested_budget():
    session = Session([XYZ, XYZ, XYZ, XYZ, XYZ, _shift(3.0)])
    observation = observe_settling(session, steps=5)
    assert [call[1] for call in session.calls if call[0] == "Simulate"] == [[2.0], [1.0], [1.0], [1.0]]
    assert observation["completed_steps"] == 5 and observation["chunk_count"] == 4
