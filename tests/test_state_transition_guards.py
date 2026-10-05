"""Offline guards for retopology scope, solver-state reads and settling resolution."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from marvd_mcp.native_settling import _TrajectoryObserver
from marvd_mcp.presets.simulation_profiles import SimulationError
from marvd_mcp.retopology_scope import (
    CONTEXT_TARGET_REQUIRED,
    PER_PATTERN_ACTION,
    WHOLE_DOCUMENT_ACTION,
    require_conversion_scope,
)
from marvd_mcp.settling_observation import (
    ExportSettlingObservation,
    _sample_record,
    calibrate_settling,
    obj_quantum,
)
from marvd_mcp.shared.codec import NativeCodec
from marvd_mcp.simulation_state_observation import _GETTERS, NativeSimulationStateObserver

# --- retopology conversion scope -------------------------------------------------------------

BINDING = {
    "finalize_action": PER_PATTERN_ACTION,
    "whole_document_finalize_action": WHOLE_DOCUMENT_ACTION,
    "single_pattern_document_finalize_action": WHOLE_DOCUMENT_ACTION,
}


def test_routes_without_a_convert_step_are_not_scoped():
    assert require_conversion_scope({}, [0], 3) is None


@pytest.mark.parametrize(
    ("indices", "count"),
    [([0, 1, 2], 3), ([2, 0, 1], 3), ([0], 1)],
)
def test_explicit_whole_document_conversion_is_allowed(indices, count):
    assert require_conversion_scope(dict(BINDING), indices, count) is None


@pytest.mark.parametrize(
    ("indices", "count"),
    [([0], 3), ([0, 1], 3), ([0, 0, 1], 3), ([0, 1, 3], 3)],
)
def test_pattern_subsets_require_an_unavailable_context_target(indices, count):
    with pytest.raises(ValueError, match=CONTEXT_TARGET_REQUIRED):
        require_conversion_scope(dict(BINDING), indices, count)


@pytest.mark.parametrize(
    ("missing", "count"),
    [("whole_document_finalize_action", 2), ("single_pattern_document_finalize_action", 1)],
)
def test_whole_document_requires_the_matching_installed_action(missing, count):
    binding = {key: value for key, value in BINDING.items() if key != missing}
    with pytest.raises(ValueError, match=CONTEXT_TARGET_REQUIRED):
        require_conversion_scope(binding, list(range(count)), count)


def test_unexpected_finalize_binding_is_refused():
    with pytest.raises(ValueError, match="QT_RETOPOLOGY_FINALIZE_BINDING_INVALID"):
        require_conversion_scope({**BINDING, "finalize_action": WHOLE_DOCUMENT_ACTION}, [0], 1)


# --- native solver state observer ------------------------------------------------------------

FINGERPRINT = "fp-1"


def _bindings(**changes):
    rows = {}
    for _key, function, signature in _GETTERS:
        rows["api.utility_api." + function] = {
            "kind": "api",
            "module": "utility_api",
            "function": function,
            "workflow": None,
            "signature": signature,
            "runtime_fingerprint": FINGERPRINT,
            "effects": ["scene_read"],
            "preconditions": ["scene_observed"],
            **changes,
        }
    return rows


class StateSession:
    def __init__(self, values, bindings=None):
        self.bridge = SimpleNamespace(bindings=_bindings() if bindings is None else bindings)
        self.instance = SimpleNamespace(to_dict=lambda: {"pid": 1})
        self.document_id, self.document_generation = "doc", 1
        self.values = values  # function -> list of returns, consumed in order
        self.calls = []
        self.receipt_overrides = {}
        self.raise_on = None

    def inspect(self):
        return SimpleNamespace(source=self)

    def call(self, operation, *, timeout, observed_preconditions):
        function = operation["function"]
        self.calls.append((function, observed_preconditions))
        if function == self.raise_on:
            raise TimeoutError("lost")
        queue = self.values[function]
        value = queue.pop(0) if len(queue) > 1 else queue[0]
        return {
            "transport_state": "responded",
            "api_outcome": "success",
            "postcondition_state": "not_applicable",
            "effect_state": "none",
            "evidence_origin": "md_native",
            "native_started": True,
            "result": NativeCodec().encode(value),
            **self.receipt_overrides,
        }


def _values(current=(0.0,), quality=((1, 2),)):
    return {
        "GetSimulationQuality": [list(value) for value in quality],
        "GetStartAnimationFrame": [0.0],
        "GetEndAnimationFrame": [100.0],
        "GetCurrentAnimationFrame": list(current),
    }


def _observer(session):
    return NativeSimulationStateObserver(session, runtime_fingerprint=FINGERPRINT, timeout=5)


def test_unbound_reads_are_recorded_unavailable_without_native_calls():
    session = StateSession(_values(), bindings={})
    observer = _observer(session)

    record = observer.observe("before_noop_exports")

    assert session.calls == [] and observer.bindings == {}
    assert set(record["unavailable"]) == {key for key, _, _ in _GETTERS}
    assert record["solver_state_continuity_verified"] is None


@pytest.mark.parametrize(
    "change",
    [
        {"runtime_fingerprint": "other"},
        {"effects": ["scene_write"]},
        {"preconditions": ["target_resolved"]},
        {"workflow": "x"},
        {"signature": "bad"},
    ],
)
def test_mismatched_bindings_are_not_called(change):
    session = StateSession(_values(), bindings=_bindings(**change))
    observer = _observer(session)
    observer.observe("before_noop_exports")
    assert session.calls == [] and len(observer.unavailable) == len(_GETTERS)


def test_unchanged_configuration_and_timeline_are_observed_at_each_boundary():
    session = StateSession(_values())
    observer = _observer(session)

    observer.observe("before_noop_exports")
    observer.observe("after_noop_exports")
    record = observer.observe("after_chunk_export", simulation_request_id="r1")

    assert observer.configuration == {"quality": [1, 2], "start_frame": 0.0, "end_frame": 100.0}
    assert record["observed"]["current_frame"] == 0.0
    assert record["timeline_unchanged"] is True and record["observed_frame_delta"] == 0.0
    assert observer.pending is False and len(observer.records) == 3
    assert all(pre == ("scene_observed",) for _, pre in session.calls)


def test_configuration_change_between_boundaries_is_refused():
    session = StateSession(_values(quality=((1, 2), (3, 4))))
    observer = _observer(session)
    observer.observe("before_noop_exports")
    with pytest.raises(SimulationError, match="SETTLING_SOLVER_CONFIGURATION_CHANGED"):
        observer.observe("after_noop_exports")


@pytest.mark.parametrize(
    ("request_id", "reason"),
    [
        (None, "SETTLING_TIMELINE_CHANGED_WITHOUT_SOLVER"),
        ("r1", "SETTLING_TIMELINE_ADVANCED_DURING_CHUNK"),
    ],
)
def test_a_moving_timeline_is_refused(request_id, reason):
    session = StateSession(_values(current=(0.0, 3.0)))
    observer = _observer(session)
    observer.observe("before")
    with pytest.raises(SimulationError, match=reason):
        observer.observe("after", simulation_request_id=request_id)


def test_document_change_is_refused():
    session = StateSession(_values())
    observer = _observer(session)
    observer.observe("before")
    session.document_generation = 2
    with pytest.raises(SimulationError, match="SETTLING_STATE_DOCUMENT_CHANGED"):
        observer.observe("after")


def test_unconfirmed_receipt_is_refused():
    session = StateSession(_values())
    session.receipt_overrides = {"evidence_origin": "host"}
    with pytest.raises(SimulationError, match="SETTLING_STATE_READ_UNCONFIRMED"):
        _observer(session).observe("before")


def test_a_lost_read_leaves_the_observer_pending_for_recovery():
    session = StateSession(_values())
    session.raise_on = "GetStartAnimationFrame"
    observer = _observer(session)
    with pytest.raises(TimeoutError):
        observer.observe("before")
    assert observer.pending is True


def test_invalid_native_values_are_unavailable_not_observed():
    values = _values()
    values["GetSimulationQuality"] = [[1.5, 2]]
    values["GetCurrentAnimationFrame"] = [-1.0]
    observer = _observer(StateSession(values))
    record = observer.observe("before")
    assert {"quality", "current_frame"} <= set(record["unavailable"])
    assert set(record["observed"]) == {"start_frame", "end_frame"}


# --- OBJ resolution and settling calibration -------------------------------------------------


def _obj(tmp_path, body, name="sample.obj"):
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("body", "quantum"),
    [
        ("v 0.000100 1.250000 -2.000000\nv 1.000000 0.000000 0.000000\n", 0.5e-6),
        ("v 1.000e-3 2.500e-3 0.000e-3 # comment\nvt 0.5 0.5\n", 0.5e-6),
        ("v 0.10 0.20 0.30\nv 0.123 0.20 0.30\n", None),
        ("v 1 2 3\n", None),
        ("vt 0.1 0.2\n", None),
    ],
)
def test_obj_quantum_requires_uniform_printed_precision(tmp_path, body, quantum):
    result = obj_quantum(_obj(tmp_path, body))
    assert result == (pytest.approx(quantum) if quantum else None)


@pytest.mark.parametrize("body", ["v 0.1 0.2\n", "v 0.1 0.2 nan\n", "v 0.1 abc 0.3\n"])
def test_obj_quantum_refuses_malformed_vertices(tmp_path, body):
    with pytest.raises(ValueError, match="SETTLING_VERTEX_COORDINATES_INVALID"):
        obj_quantum(_obj(tmp_path, body))


def test_obj_quantum_is_bound_to_the_verified_artifact(tmp_path):
    from marvd_mcp.artifacts.paths import InspectionLimits, file_record

    path = _obj(tmp_path, "v 0.1 0.2 0.3\n")
    record = file_record(path, InspectionLimits())
    assert obj_quantum(path, expected_artifact=record) == pytest.approx(0.05)
    path.write_text("v 0.12 0.2 0.3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SETTLING_RESOLUTION_ARTIFACT_CHANGED"):
        obj_quantum(path, expected_artifact=record)


FACES = [[0, 1, 2]]
TRIANGLE = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]


def _sample(positions=TRIANGLE, quantum=0.5e-6, index=0):
    return {
        "positions": [list(row) for row in positions],
        "faces": FACES,
        "topology_sha256": "t",
        "vertex_count": 3,
        "quantum": quantum,
        "evidence_id": f"e{index}",
        "request_id": f"q{index}",
        "simulation_request_id": None if index < 2 else f"s{index}",
    }


@pytest.mark.parametrize("row", [[0.0, True, 0.0], [0.0, float("inf"), 0.0], [0.0, 0.0]])
def test_sample_coordinates_must_be_finite_numbers(row):
    with pytest.raises(ValueError, match="SETTLING_SAMPLE_COORDINATES_INVALID"):
        _sample_record({"positions": [row]})


def test_a_precision_change_drops_the_quantum_instead_of_enlarging_it():
    observation = ExportSettlingObservation(
        _sample(index=0), _sample(index=1), requested_steps=4, max_call_steps=4
    )
    assert observation.observation["sample_quantum"] == 0.5e-6

    sealed = observation.append(_sample(quantum=0.5e-3, index=2), steps=4, result={})
    assert sealed["sample_quantum"] is None

    calibrated = calibrate_settling(sealed, expected_area_mm2=0.5)
    assert {"SETTLING_SAMPLE_RESOLUTION_CHANGED", "SETTLING_SAMPLE_RESOLUTION_UNOBSERVED"} <= set(
        calibrated["limits"]
    )
    assert calibrated["rest_tolerance"]["sample_quantum"] is None


def test_a_missing_baseline_quantum_is_unobserved():
    observation = ExportSettlingObservation(
        _sample(quantum=None, index=0),
        _sample(quantum=None, index=1),
        requested_steps=4,
        max_call_steps=4,
    )
    sealed = observation.append(_sample(index=2), steps=4, result={})
    assert sealed["sample_quantum"] is None
    calibrated = calibrate_settling(sealed, expected_area_mm2=0.5)
    assert "SETTLING_SAMPLE_RESOLUTION_UNOBSERVED" in calibrated["limits"]


# --- settling trajectory acquisition guard ---------------------------------------------------


class RecordingStateObserver:
    def __init__(self):
        self.phases = []

    def observe(self, phase, *, simulation_request_id=None):
        self.phases.append((phase, simulation_request_id))


def _trajectory(sample, state_observer=None):
    taken = SimpleNamespace(request_id="s2")
    observer = _TrajectoryObserver(
        lambda request_id: taken, object(), steps=4, maximum=4, state_observer=state_observer
    )
    observer.trajectory = object()
    observer.baseline_sample = _sample(index=1)
    observer._accept = lambda _taken: sample
    return observer, taken


def test_a_chunk_sample_with_the_baseline_indexing_and_precision_is_accepted():
    states = RecordingStateObserver()
    observer, taken = _trajectory(_sample(index=2), states)
    assert observer("s2") is taken
    assert "s2" in observer.after
    assert states.phases == [("after_chunk_export", "s2")]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"topology_sha256": "other"}, "SETTLING_VERTEX_CORRESPONDENCE_UNVERIFIED"),
        ({"faces": [[0, 2, 1]]}, "SETTLING_VERTEX_CORRESPONDENCE_UNVERIFIED"),
        ({"quantum": 0.5e-3}, "SETTLING_SAMPLE_RESOLUTION_CHANGED"),
        ({"quantum": None}, "SETTLING_SAMPLE_RESOLUTION_CHANGED"),
    ],
)
def test_an_unusable_chunk_sample_is_refused_before_another_chunk(change, reason):
    states = RecordingStateObserver()
    observer, _ = _trajectory({**_sample(index=2), **change}, states)
    with pytest.raises(Exception, match=reason):
        observer("s2")
    assert observer.after == {} and states.phases == []
