"""Focused tests for the bounded settling observation (raw) and its calibration (physical claim)."""
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.settling_observation import calibrate_settling, identify_unit, observe_settling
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


def test_raw_trajectory_names_array_differences_not_physical_settling():
    session = Session([XYZ, XYZ, XYZ, _shift(1.0), _shift(2.0), _shift(2.0), _shift(2.0)])
    receipts = []
    observation = observe_settling(session, steps=16, on_receipt=receipts.append)
    assert [call[0] for call in session.calls] == (
        ["GetClothPositions"] * 3 + ["Simulate", "GetClothPositions"] * 4)
    assert [call[1] for call in session.calls if call[0] == "Simulate"] == [[4.0], [4.0], [4.0], [4.0]]
    assert all(call[2] == ("simulation_preconditions_observed",)
               for call in session.calls if call[0] == "Simulate")
    # Differences are same-index, between consecutive samples, and named as such.
    assert [c["difference"]["linf"] for c in observation["chunks"]] == [1.0, 1.0, 0.0, 0.0]
    assert observation["max_chunk_difference"]["linf"] == 1.0
    assert observation["net_difference"]["linf"] == 2.0  # first -> last, not max(chunks)
    assert observation["net_difference"]["max_vertex_l2"] == pytest.approx(2.0 * 3 ** 0.5)
    assert observation["fixed_point_observed"] is True and observation["array_changed"] is True
    assert "settled" not in observation and "total_displacement" not in observation
    assert observation["chunk_steps"] == [4, 4, 4, 4] and observation["equal_chunks"] is True
    assert observation["noop_control"]["reads"] == 3 and observation["noop_control"]["noise_linf"] == 0.0
    assert observation["time_unit"] == "solver_steps"
    assert observation["status"] == "completed" and observation["completed_steps"] == 16
    assert len(receipts) == 3 + 8 and observation["vertex_count"] == 4
    assert len(observation["evidence_id"]) == 64


def test_a_cloth_that_never_moves_is_measured_not_claimed():
    session = Session([XYZ] * 7)
    observation = observe_settling(session, steps=16)
    assert [c["difference"]["linf"] for c in observation["chunks"]] == [0.0, 0.0, 0.0, 0.0]
    assert observation["array_changed"] is False and observation["fixed_point_observed"] is True


def test_noop_reads_that_differ_are_preserved_and_no_solver_call_is_made():
    session = Session([XYZ, _shift(0.5), _shift(0.5)])
    observation = observe_settling(session, steps=16)
    assert observation["status"] == "refused_noop_reads_differ" and observation["completed_steps"] == 0
    assert [d["linf"] for d in observation["noop_control"]["differences"]] == [0.5, 0.0]
    assert [call[0] for call in session.calls] == ["GetClothPositions"] * 3


def test_cancel_between_chunks_keeps_completed_chunks_and_stops():
    session = Session([XYZ, XYZ, XYZ, _shift(1.0), _shift(1.5)])
    answers = iter([False, False, True])
    observation = observe_settling(session, steps=16, cancel=lambda: next(answers))
    assert observation["status"] == "cancelled" and observation["completed_steps"] == 8
    assert len(observation["chunks"]) == 2
    assert [call[0] for call in session.calls].count("Simulate") == 2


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
    session = Session([XYZ, XYZ, XYZ, XYZ],
                      simulate=lambda steps: simulate_receipt(steps, postcondition_state="failed"))
    with pytest.raises(ValueError, match="SETTLING_SIMULATE_UNSETTLED"):
        observe_settling(session, steps=16)


def test_uneven_steps_report_each_chunk_size():
    session = Session([XYZ, XYZ, XYZ, XYZ, XYZ, XYZ, _shift(3.0)])
    observation = observe_settling(session, steps=5)
    assert [call[1] for call in session.calls if call[0] == "Simulate"] == [[2.0], [1.0], [1.0], [1.0]]
    assert observation["completed_steps"] == 5 and observation["chunk_steps"] == [2, 1, 1, 1]
    assert observation["equal_chunks"] is False


# ---- calibration: correspondence, unit and rest tolerance decide the physical claim --------

# A 2x2-quad flat panel, 100 x 150 native units, written by the exporter in metres (6 decimals).
GRID = [(x * 50.0, y * 75.0, 0.0) for y in range(3) for x in range(3)]
FACES = [(0, 1, 4, 3), (1, 2, 5, 4), (3, 4, 7, 6), (4, 5, 8, 7)]


def _obj(tmp_path, name, native, scale=0.001):
    path = tmp_path / name
    path.write_text("".join("v %.6f %.6f %.6f\n" % tuple(c * scale for c in v) for v in native),
                    encoding="utf-8")
    return {"artifact": {"path": str(path)}, "vertices": [[c * scale for c in v] for v in native],
            "faces": [list(f) for f in FACES], "vertex_count": len(native)}


def _pair(tmp_path, name, native, obj_native=None):
    return {"native_positions_xyz": [list(v) for v in native],
            "export_geometry": {"mesh": _obj(tmp_path, name, obj_native or native)}}


def _draped(amount):
    return [(x, y, z - amount * (1 + (x == 50.0))) for x, y, z in GRID]


def _observation(frames, steps=(4, 4, 4, 4)):
    """A raw observation over positions frames[0] (baseline) .. frames[-1]."""
    from marvd_mcp.settling_observation import _seal, array_difference
    chunks = [{"requested_steps": s, "completed_steps": s, "difference": array_difference(a, b),
               "identical_to_previous": a == b} for s, a, b in zip(steps, frames, frames[1:])]
    observation = {"noop_control": {"noise_linf": 0.0}, "status": "completed",
                   "baseline_positions_xyz": [list(v) for v in frames[0]], "chunks": chunks}
    return _seal(observation, frames[-1])


def test_positive_motion_then_rest_with_verified_correspondence_and_units(tmp_path):
    frames = [GRID, _draped(4.0), _draped(6.0), _draped(6.0), _draped(6.0)]
    observation = _observation(frames)
    result = calibrate_settling(observation, _pair(tmp_path, "a.obj", GRID),
                                _pair(tmp_path, "b.obj", frames[-1]), expected_area_mm2=100.0 * 150.0)
    assert result["array_index_is_mesh_vertex"] and result["temporal_vertex_identity"]
    assert result["unit"]["unit"] == "mm"
    assert result["moved_beyond_resolution"] and result["rest_in_last_two_equal_chunks"]
    assert result["settling_verified"] is True and result["limits"] == []


@pytest.mark.parametrize("case,limit", [
    ("static", "SETTLING_NO_MOTION_BEYOND_RESOLUTION"),
    ("permuted", "SETTLING_VERTEX_CORRESPONDENCE_UNVERIFIED"),
    ("centimetres", "SETTLING_NATIVE_UNIT_NOT_IDENTIFIED_AS_MM"),
    ("unequal_last_chunks", "SETTLING_REST_NOT_OBSERVED_IN_LAST_TWO_EQUAL_CHUNKS"),
    ("still_moving", "SETTLING_REST_NOT_OBSERVED_IN_LAST_TWO_EQUAL_CHUNKS"),
    ("pair_not_this_state", "SETTLING_PAIRS_DO_NOT_BRACKET_OBSERVATION"),
])
def test_negative_controls_never_verify_settling(tmp_path, case, limit):
    frames, steps = [GRID, _draped(4.0), _draped(6.0), _draped(6.0), _draped(6.0)], (4, 4, 4, 4)
    area = 100.0 * 150.0
    if case == "static":
        frames = [GRID] * 5
    elif case == "unequal_last_chunks":
        steps = (5, 5, 5, 4)
    elif case == "still_moving":
        frames = [GRID, _draped(4.0), _draped(6.0), _draped(7.0), _draped(7.5)]
    elif case == "centimetres":
        area = 100.0 * 150.0 * 100.0  # the same array read as centimetres: 100x the declared area
    observation = _observation(frames, steps)
    after_native, obj_after = frames[-1], None
    if case == "permuted":
        obj_after = list(reversed(after_native))  # same vertex set, different index order
    if case == "pair_not_this_state":
        after_native = _draped(9.0)
    result = calibrate_settling(observation, _pair(tmp_path, "a.obj", GRID),
                                _pair(tmp_path, "b.obj", after_native, obj_after), expected_area_mm2=area)
    assert result["settling_verified"] is False and limit in result["limits"]


def test_unit_identification_is_decided_by_the_candidate_set():
    assert identify_unit(15000.0, 15000.0)["unit"] == "mm"
    assert identify_unit(15000.0 * 1.03, 15000.0)["unit"] == "mm"  # stretched cloth is still mm
    assert identify_unit(150.0, 15000.0)["unit"] == "cm"
    assert identify_unit(0.015, 15000.0)["unit"] == "m"
    assert identify_unit(15000.0 / 645.16, 15000.0)["unit"] == "inch"
    assert identify_unit(15000.0 * 1e4, 15000.0)["unit"] is None  # outside every candidate unit
