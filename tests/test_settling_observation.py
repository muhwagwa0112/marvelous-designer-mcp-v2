"""Focused tests for the bounded settling observation (raw) and its calibration (physical claim)."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.settling_observation import (
    calibrate_settling,
    identify_unit,
    obj_quantum,
    observe_settling,
)
from marvd_mcp.shared.codec import NativeCodec

SIMULATE = "api.utility_api.Simulate"
# A 2x2-quad flat panel, 100 x 150 mm, sampled in metres like the installed OBJ export (0.001).
GRID_MM = [(x * 50.0, y * 75.0, 0.0) for y in range(3) for x in range(3)]
FACES = [[0, 1, 4, 3], [1, 2, 5, 4], [3, 4, 7, 6], [4, 5, 8, 7]]


def metres(rows):
    return [[c * 0.001 for c in row] for row in rows]


def draped(amount_mm):
    return metres([(x, y, z - amount_mm * (1 + (x == 50.0))) for x, y, z in GRID_MM])


FLAT = metres(GRID_MM)


def simulate_receipt(steps, *, postcondition_state="passed"):
    postcondition = {
        "adapter": "fixed_steps_completed",
        "observation_level": "native_completion_contract",
        "completed_steps": steps,
    }
    return {
        "transport_state": "responded",
        "api_outcome": "success",
        "postcondition_state": postcondition_state,
        "effect_state": "applied",
        "native_started": True,
        "request_id": str(uuid4()),
        "result": NativeCodec().encode({"native_return": True, "postcondition": postcondition}),
    }


class Session:
    def __init__(self, *, simulate=None, bindings=True):
        self._simulate = simulate or (lambda steps: simulate_receipt(steps))
        self.calls = []
        entries = {
            SIMULATE: {"max_call_steps": 16, "postcondition_adapter": "fixed_steps_completed"}
        }
        self.bridge = SimpleNamespace(bindings=entries if bindings else {})

    def call(self, operation, **kwargs):
        self.calls.append(
            (operation["function"], list(operation["args"]), kwargs.get("observed_preconditions"))
        )
        return self._simulate(operation["args"][0])


class Sampler:
    """Returns the queued states in order; records which Simulate receipt each sample follows."""

    def __init__(self, states, *, faces=FACES, topology=None, quantum=0.5e-6):
        self.states, self.bound = list(states), []
        self.faces, self.topology, self.quantum = faces, topology, quantum

    def __call__(self, simulation_request_id):
        self.bound.append(simulation_request_id)
        index = len(self.bound) - 1
        topology = (self.topology or {}).get(index, "topology-a")
        return {
            "positions": self.states.pop(0),
            "faces": self.faces,
            "topology_sha256": topology,
            "vertex_count": len(GRID_MM),
            "quantum": self.quantum,
            "evidence_id": f"e{index}",
            "request_id": str(uuid4()),
            "simulation_request_id": simulation_request_id,
        }


def run(states, steps=16, **kwargs):
    session, sampler = Session(), Sampler(states, **kwargs)
    return session, sampler, observe_settling(session, steps=steps, sample=sampler)


def test_raw_trajectory_names_array_differences_and_binds_each_sample_to_its_solver_call():
    session, sampler, observation = run([FLAT, FLAT, draped(4), draped(6), draped(6), draped(6)])
    assert [call[0] for call in session.calls] == ["Simulate"] * 4
    assert [call[1] for call in session.calls] == [[4.0], [4.0], [4.0], [4.0]]
    assert all(call[2] == ("simulation_preconditions_observed",) for call in session.calls)
    # The two no-op samples follow no solver call; every later sample names its Simulate receipt.
    assert sampler.bound[:2] == [None, None] and all(sampler.bound[2:])
    assert [c["difference"]["linf"] for c in observation["chunks"]] == pytest.approx(
        [0.008, 0.004, 0.0, 0.0]
    )
    assert observation["net_difference"]["linf"] == pytest.approx(0.012)  # first -> last
    assert observation["fixed_point_observed"] is True and observation["array_changed"] is True
    assert "settled" not in observation and "total_displacement" not in observation
    assert observation["chunk_steps"] == [4, 4, 4, 4] and observation["equal_chunks"] is True
    assert (
        observation["noop_control"]["noise_linf"] == 0.0
        and observation["time_unit"] == "solver_steps"
    )
    assert observation["status"] == "completed" and observation["completed_steps"] == 16


def test_noop_samples_that_differ_are_preserved_and_no_solver_call_is_made():
    session, _, observation = run([FLAT, draped(1)])
    assert (
        observation["status"] == "refused_noop_samples_differ"
        and observation["completed_steps"] == 0
    )
    assert session.calls == []


def test_cancel_between_chunks_keeps_completed_chunks_and_stops():
    session, sampler = Session(), Sampler([FLAT, FLAT, draped(4), draped(6)])
    answers = iter([False, False, True])
    observation = observe_settling(session, steps=16, sample=sampler, cancel=lambda: next(answers))
    assert observation["status"] == "cancelled" and observation["completed_steps"] == 8
    assert len(observation["chunks"]) == 2 and len(session.calls) == 2


@pytest.mark.parametrize("steps", [0, 17, "4", True])
def test_step_bounds_are_the_binding_budget(steps):
    session, sampler = Session(), Sampler([FLAT])
    with pytest.raises(ValueError, match="SETTLING_STEPS_OUT_OF_BOUNDS"):
        observe_settling(session, steps=steps, sample=sampler)
    assert session.calls == [] and sampler.bound == []


def test_an_unsettled_solver_receipt_is_refused_not_measured():
    session = Session(simulate=lambda steps: simulate_receipt(steps, postcondition_state="failed"))
    with pytest.raises(ValueError, match="SETTLING_SIMULATE_UNSETTLED"):
        observe_settling(session, steps=16, sample=Sampler([FLAT, FLAT]))


def test_an_empty_sample_is_refused_not_measured():
    """r40: GetClothPositions returned nothing; an empty geometry is never a trajectory."""
    with pytest.raises(ValueError, match="SETTLING_SAMPLE_EMPTY"):
        observe_settling(Session(), steps=16, sample=Sampler([[]]))


def test_uneven_steps_report_each_chunk_size():
    _, _, observation = run([FLAT] * 6, steps=5)
    assert observation["chunk_steps"] == [2, 1, 1, 1] and observation["equal_chunks"] is False


def expected_area():
    return 100.0 * 150.0


def test_positive_motion_then_rest_with_verified_indexing_and_units():
    _, _, observation = run([FLAT, FLAT, draped(4), draped(6), draped(6), draped(6)])
    result = calibrate_settling(observation, expected_area_mm2=expected_area())
    assert result["same_mesh_indexing_all_samples"] and result["temporal_vertex_identity"]
    assert result["unit"]["unit"] == "m"
    assert result["net_difference_mm"]["linf"] == pytest.approx(12.0)
    assert result["rest_tolerance"]["value_mm"] == pytest.approx(0.0005)
    assert result["moved_beyond_resolution"] and result["rest_in_last_two_equal_chunks"]
    assert result["settling_verified"] is True and result["limits"] == []


@pytest.mark.parametrize(
    "case,limit",
    [
        ("static", "SETTLING_NO_MOTION_BEYOND_RESOLUTION"),
        ("reindexed", "SETTLING_VERTEX_CORRESPONDENCE_UNVERIFIED"),
        ("wrong_area", "SETTLING_SAMPLE_UNIT_NOT_IDENTIFIED"),
        ("unequal_last_chunks", "SETTLING_REST_NOT_OBSERVED_IN_LAST_TWO_EQUAL_CHUNKS"),
        ("still_moving", "SETTLING_REST_NOT_OBSERVED_IN_LAST_TWO_EQUAL_CHUNKS"),
        ("no_resolution", "SETTLING_SAMPLE_RESOLUTION_UNOBSERVED"),
    ],
)
def test_negative_controls_never_verify_settling(case, limit):
    states, steps, kwargs, area = (
        [FLAT, FLAT, draped(4), draped(6), draped(6), draped(6)],
        16,
        {},
        expected_area(),
    )
    if case == "static":
        states = [FLAT] * 6
    elif case == "reindexed":
        kwargs["topology"] = {4: "topology-b"}  # one sample's faces were written in another order
    elif case == "wrong_area":
        area = expected_area() * 1e8  # outside every candidate unit
    elif case == "unequal_last_chunks":
        steps = 15  # chunks 4/4/4/3
    elif case == "still_moving":
        states = [FLAT, FLAT, draped(4), draped(6), draped(7), draped(7.5)]
    elif case == "no_resolution":
        kwargs["quantum"] = None
    _, _, observation = run(states, steps=steps, **kwargs)
    result = calibrate_settling(observation, expected_area_mm2=area)
    assert result["settling_verified"] is False and limit in result["limits"]


def test_obj_resolution_is_read_from_the_printed_decimals(tmp_path):
    path = tmp_path / "garment.obj"
    path.write_text("mtllib garment.mtl\nv 0.000000 0.016667 0.200000\nf 1 1 1\n", encoding="utf-8")
    assert obj_quantum(path) == pytest.approx(0.5e-6)


def test_unit_identification_is_decided_by_the_candidate_set():
    assert identify_unit(15000.0, 15000.0)["unit"] == "mm"
    assert identify_unit(15000.0 * 1.03, 15000.0)["unit"] == "mm"  # stretched cloth is still mm
    assert identify_unit(150.0, 15000.0)["unit"] == "cm"
    assert identify_unit(0.015, 15000.0)["unit"] == "m"
    assert identify_unit(15000.0 / 645.16, 15000.0)["unit"] == "inch"
    assert identify_unit(15000.0 * 1e4, 15000.0)["unit"] is None  # outside every candidate unit


def test_a_declared_chunk_recipe_runs_equal_chunks_beyond_one_call_bound():
    states = [FLAT, FLAT] + [draped(min(i, 5)) for i in range(1, 9)]
    session, sampler = Session(), Sampler(states)
    observation = observe_settling(session, steps=128, chunk_steps=16, sample=sampler)
    assert [call[1] for call in session.calls] == [[16.0]] * 8
    assert observation["chunk_steps"] == [16] * 8 and observation["completed_steps"] == 128
    assert observation["declared_chunk_steps"] == 16


@pytest.mark.parametrize(
    "steps,chunk", [(20, 16), (240, 16), (32, 17), (32, 0), (0, 16), (16, True)]
)
def test_a_chunk_recipe_must_be_finite_equal_and_within_the_call_bound(steps, chunk):
    session, sampler = Session(), Sampler([FLAT])
    with pytest.raises(ValueError, match="SETTLING_STEPS_OUT_OF_BOUNDS"):
        observe_settling(session, steps=steps, chunk_steps=chunk, sample=sampler)
    assert session.calls == [] and sampler.bound == []
