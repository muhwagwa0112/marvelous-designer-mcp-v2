"""Current-document bounded solver work with existing OBJ settling calibration.

``settled`` has calibrate_settling's geometric-rest scope: solver-step time,
measured units/indexing/resolution and two trailing equal-size chunks. It never
asserts hidden solver-state continuity, collision clearance or garment fit.
"""

from __future__ import annotations

import math
from copy import deepcopy

from .adapters.simulation import NativeBindingMap, completed_step_count, uncertain_result
from .atomic import read_json
from .config import OFFICIAL_MANIFEST_PATH
from .geometry.surface_clearance import measure_self_collision
from .presets.simulation_profiles import SimulationProfile
from .settling_observation import (
    ExportSettlingObservation,
    _chunk_sizes,
    calibrate_settling,
    chunk_plan_valid,
    export_sample_data,
)
from .simulation_geometry import ExportGeometrySample, NativeObjGeometryObserver
from .simulation_state_observation import NativeSimulationStateObserver
from .workflows.simulation import _settling_area_reference, run_step_chunks

SIMULATE = "api.utility_api.Simulate"


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _native_carrier(report, chunks, *, backend_unacknowledged):
    """Project actual checkpoint/solver/export receipts, not convergence metadata."""
    receipts = {}
    conflicting = False
    skip = {
        "snapshot",
        "geometry",
        "mesh",
        "vertices",
        "faces",
        "geometry_samples",
        "settling_observation",
        "settling_calibration",
        "baseline_positions_xyz",
        "final_positions_xyz",
    }

    def collect(value):
        nonlocal conflicting
        if type(value) is dict:
            request_id = value.get("request_id")
            if type(request_id) is str and "transport_state" in value:
                previous = receipts.get(request_id)
                if previous is not None and previous != value:
                    conflicting = True
                receipts[request_id] = value
                return
            for key, child in value.items():
                if key not in skip:
                    collect(child)
        elif type(value) in (list, tuple):
            for child in value:
                collect(child)

    collect(report.get("checkpoint"))
    collect(report.get("native_results", []))
    collect(report.get("attempted_chunks", []))
    collect(report.get("geometry_exports", []))
    collect(report.get("avatar_surface_exports", []))
    collect(report.get("solver_state_observations", []))
    values = list(receipts.values())
    started = [value.get("native_started") for value in values]
    missing = (
        conflicting
        or backend_unacknowledged
        or report.get("native_inflight_possible") is True
        or report.get("effect_state") == "unknown"
    )
    checkpoint = report.get("checkpoint")
    if type(checkpoint) is dict and not any(
        type(checkpoint.get(key)) is dict for key in ("result", "native_result")
    ):
        missing = True
    for exported in report.get("geometry_exports", []):
        if (
            type(exported) is not dict
            or type(exported.get("export")) is not dict
            or type(exported["export"].get("native_result")) is not dict
        ):
            missing = True
    report["native_started"] = (
        True
        if any(value is True for value in started)
        else False
        if not missing and all(value is False for value in started)
        else None
    )
    report["postcondition_scope"] = (
        "recorded native receipt postconditions and bounded step accounting; convergence separate"
    )
    report["native_receipt_ids"] = list(receipts)
    if missing or any(uncertain_result(value) for value in values):
        report["postcondition_state"] = "unavailable"
        return
    if any(value.get("postcondition_state") == "failed" for value in values):
        report["postcondition_state"] = "failed"
        return
    confirmed = bool(values) and all(
        value.get("native_started") is True
        and value.get("transport_state") == "responded"
        and value.get("api_outcome") == "success"
        and value.get("postcondition_state") in {"passed", "not_applicable"}
        and value.get("effect_state") in {"none", "applied"}
        for value in values
    )
    attempts = report.get("attempted_chunks", [])
    if type(attempts) is not list:
        report["postcondition_state"] = "unavailable"
        return
    counted = all(
        type(row) is dict
        and type(row.get("requested_steps")) is int
        and type(row.get("result")) is dict
        and completed_step_count(row["result"], row["requested_steps"]) == row["requested_steps"]
        for row in attempts
    )
    if report.get("status") == "completed":
        counted = (
            counted
            and [row["requested_steps"] for row in attempts] == list(chunks)
            and report.get("completed_steps") == report.get("requested_steps")
            and sum(row["requested_steps"] for row in attempts) == report.get("requested_steps")
        )
    report["postcondition_state"] = (
        "passed"
        if confirmed and counted
        else "not_applicable"
        if not values and report["native_started"] is False
        else "unavailable"
    )


class _TrajectoryObserver(NativeObjGeometryObserver):
    """Instrument the existing native observer; no substitute files or samples."""

    def __init__(self, native, session, *, steps, maximum, state_observer=None):
        self.native, self.session = native, session
        self.steps, self.maximum = steps, maximum
        self.initial_scope = None
        self.area_reference = None
        self.trajectory = None
        self.after = {}
        self.state_observer = state_observer
        self.baseline_sample = None

    def __getattr__(self, name):
        return getattr(self.native, name)

    def _accept(self, taken):
        _require(
            isinstance(taken, ExportGeometrySample) and taken.source is self.session,
            "SETTLING_NATIVE_GEOMETRY_REQUIRED",
        )
        evidence = taken.evidence
        scope = evidence.get("scope") or {}
        identity = {
            key: scope.get(key)
            for key in (
                "session_id",
                "document_id",
                "document_generation",
                "instance",
                "runtime_fingerprint",
            )
        }
        identity.update(
            target_kind=evidence.get("target_kind"),
            export_profile_sha256=evidence.get("export_profile_sha256"),
        )
        _require(
            identity["target_kind"] == "garment"
            and all(value is not None for value in identity.values()),
            "SETTLING_GEOMETRY_SCOPE_UNOBSERVED",
        )
        if self.initial_scope is None:
            self.initial_scope = deepcopy(identity)
        _require(identity == self.initial_scope, "SETTLING_GEOMETRY_SCOPE_CHANGED")
        return export_sample_data(taken)

    def __call__(self, request_id):
        if request_id is None:
            _require(self.trajectory is None, "SETTLING_BASELINE_ALREADY_ACQUIRED")
            if self.state_observer is not None:
                self.state_observer.observe('before_noop_exports')
            first = self.native(None)
            first_data = self._accept(first)
            second = self.native(None)
            second_data = self._accept(second)
            _require(
                first.evidence["scope"] == second.evidence["scope"], "SETTLING_NOOP_SCOPE_CHANGED"
            )
            self.area_reference = _settling_area_reference(self.session, second)
            self.trajectory = ExportSettlingObservation(
                first_data, second_data, requested_steps=self.steps, max_call_steps=self.maximum
            )
            _require(
                self.trajectory.observation['sample_quantum'] is not None,
                'SETTLING_SAMPLE_RESOLUTION_UNOBSERVED',
            )
            self.baseline_sample = second_data
            if self.state_observer is not None:
                self.state_observer.observe('after_noop_exports')
            _require(
                self.trajectory.observation["noop_control"]["noise_linf"] == 0.0,
                "SETTLING_NOOP_SAMPLES_DIFFER",
            )
            return second
        _require(self.trajectory is not None, "SETTLING_BASELINE_REQUIRED")
        _require(request_id not in self.after, "SETTLING_SAMPLE_ALREADY_ACQUIRED")
        taken = self.native(request_id)
        data = self._accept(taken)
        _require(
            taken.request_id == request_id and data.get("simulation_request_id") == request_id,
            "SETTLING_SIMULATION_RECEIPT_SCOPE_MISMATCH",
        )
        # Refuse an unusable acquisition before another solver chunk, rather
        # than discovering its changed indexing/precision after the whole budget.
        _require(
            all(
                data.get(key) == self.baseline_sample.get(key)
                for key in ('topology_sha256', 'vertex_count', 'faces')
            ),
            'SETTLING_VERTEX_CORRESPONDENCE_UNVERIFIED',
        )
        _require(
            data.get('quantum') is not None and data['quantum'] == self.baseline_sample['quantum'],
            'SETTLING_SAMPLE_RESOLUTION_CHANGED',
        )
        self.after[request_id] = data
        if self.state_observer is not None:
            self.state_observer.observe('after_chunk_export', simulation_request_id=request_id)
        return taken


class NativeSettlingRunner:
    """Internal factory: (session, config, *, export_factory, bounded_runner=None).

    Config is installation-owned {kind: native_settling, export_profile_id,
    optional timeout}. The handler accepts only {steps, optional chunk_steps}.
    bounded_runner has run_step_chunks' existing signature; it is trusted code,
    never request data. The parent can supply its run_bounded_simulation adapter.
    """

    def __init__(self, session, config, *, export_factory, bounded_runner=None):
        _require(
            type(config) is dict
            and {"kind", "export_profile_id"} <= config.keys()
            and not config.keys() - {"kind", "export_profile_id", "timeout"}
            and config["kind"] == "native_settling"
            and type(config["export_profile_id"]) is str
            and bool(config["export_profile_id"])
            and callable(export_factory),
            "NATIVE_SETTLING_CONFIG_INVALID",
        )
        timeout = config.get("timeout", 120)
        _require(
            type(timeout) in (int, float) and math.isfinite(timeout) and timeout > 0,
            "NATIVE_SETTLING_TIMEOUT_INVALID",
        )
        _require(
            bounded_runner is None or callable(bounded_runner), "NATIVE_SETTLING_BACKEND_INVALID"
        )
        self.session, self.config = session, deepcopy(config)
        self.export_factory, self.timeout = export_factory, timeout
        self.bounded_runner = bounded_runner or run_step_chunks

    def handler(self):
        return self.run

    def run(self, payload, *, cancel=lambda: False):
        _require(
            type(payload) is dict
            and "steps" in payload
            and not payload.keys() - {"steps", "chunk_steps", "observe_avatar_surface"}
            and type(payload.get("observe_avatar_surface", False)) is bool,
            "NATIVE_SETTLING_PAYLOAD_INVALID",
        )
        session = self.session
        binding = session.bridge.bindings.get(SIMULATE) or {}
        maximum = binding.get("max_call_steps")
        _require(
            binding.get("postcondition_adapter") == "fixed_steps_completed"
            and type(maximum) is int
            and maximum > 0
            and type(binding.get("contract_sha256")) is str
            and bool(binding["contract_sha256"]),
            "NATIVE_SETTLING_COMPLETION_BINDING_REQUIRED",
        )
        steps, chunk_steps = payload["steps"], payload.get("chunk_steps")
        if not chunk_plan_valid(steps, chunk_steps, maximum):
            return {
                'status': 'precondition_failed',
                'reason_code': 'SETTLING_STEPS_OUT_OF_BOUNDS',
                'effect_state': 'none',
                'native_started': False,
                'requested_operation_state': 'not_submitted',
                'completed_steps': 0,
            }
        chunks = tuple(_chunk_sizes(steps, chunk_steps))
        report = {
            "status": "blocked",
            "reason_code": None,
            "effect_state": "none",
            "requested_steps": steps,
            "completed_steps": 0,
            "native_results": [],
            "geometry_exports": [],
            "settled": None,
            "settling_state": "unavailable",
            "solver_state_continuity_verified": None,
            "continuous_chunks_verified": None,
            "collisions_clear": None,
            "fitting_verified": False,
            "full_lifecycle_complete": False,
            "remaining": ["CONTINUITY_NOT_ESTABLISHED_BY_EXPORT", "COLLISION_OBSERVER_UNAVAILABLE"],
            "scope": "current-document calibrated geometric rest in solver-step time",
        }
        native = observer = state_observer = None
        backend_unacknowledged = False
        try:
            with session.writer():
                if cancel():
                    report["status"] = "cancelled"
                    return report
                snapshot = session.inspect()
                _require(
                    snapshot.source is session
                    and snapshot.value.get("runtime_fingerprint")
                    == binding.get("runtime_fingerprint"),
                    "NATIVE_SETTLING_BINDING_STALE",
                )
                if payload.get('observe_avatar_surface'):
                    from .settling_avatar_surface import require_avatar_surface_calibration

                    require_avatar_surface_calibration(session, binding['runtime_fingerprint'])
                roles = {
                    "simulate": {
                        "capability_id": SIMULATE,
                        "parameters": {"steps": "arg0"},
                        "constants": {},
                    }
                }
                mappings = NativeBindingMap(
                    read_json(OFFICIAL_MANIFEST_PATH),
                    session.read("runtime_manifest"),
                    session.bridge.bindings,
                    roles,
                )
                export_id = self.config["export_profile_id"]
                export_config = session.bridge.domain_profiles.get("export", {}).get(export_id)
                _require(type(export_config) is dict, "NATIVE_SETTLING_OBJ_PROFILE_REQUIRED")
                native = NativeObjGeometryObserver(
                    session, self.export_factory(session, export_id), profile_config=export_config
                )
                state_observer = NativeSimulationStateObserver(
                    session,
                    runtime_fingerprint=binding['runtime_fingerprint'],
                    timeout=self.timeout,
                )
                observer = _TrajectoryObserver(
                    native, session, steps=steps, maximum=maximum, state_observer=state_observer
                )
                profile = SimulationProfile(
                    id="native_settling",
                    purpose="preview",
                    mode="fixed_steps",
                    total_steps=steps,
                    chunk_steps=max(chunks),
                    max_call_steps=maximum,
                    timeout=self.timeout,
                )
                checkpoint = session.checkpoint({"purpose": "native_settling"})
                report["checkpoint"] = checkpoint
                _require(checkpoint.get("valid") is True, "CHECKPOINT_INVALID")
                # Current solver/settings are retained. A series of completed
                # calls is measured, never promoted to hidden-state continuity.
                backend_unacknowledged = True
                bounded = self.bounded_runner(
                    session, mappings, profile, chunks, cancel=cancel, geometry_observer=observer
                )
                _require(type(bounded) is dict, "NATIVE_SETTLING_BACKEND_RESULT_REQUIRED")
                backend_unacknowledged = False
                report.update(bounded)
                attempts = bounded.get("attempted_chunks", [])
                report["native_results"] = [row["result"] for row in attempts]
                if observer.trajectory is None and bounded.get("status") != "completed":
                    return report
                _require(observer.trajectory is not None, "SETTLING_BASELINE_UNOBSERVED")
                for row in attempts:
                    result, count = row["result"], row["requested_steps"]
                    if completed_step_count(result, count) != count:
                        break
                    data = observer.after.get(result.get("request_id"))
                    if data is None:
                        break
                    observer.trajectory.append(data, steps=count, result=result)
                last = None
                if bounded.get("status") == "completed" and attempts:
                    last = observer.after.get(attempts[-1]["result"].get("request_id"))
                    if last is not None:
                        report["final_garment_self_intersection"] = {
                            "simulation_request_id": last["simulation_request_id"],
                            "export_request_id": last["request_id"],
                            "evidence_id": last["evidence_id"],
                            "artifact": last["artifact"],
                            "observation": measure_self_collision(
                                {"vertices": last["positions"], "faces": last["faces"]}
                            ),
                        }
                trajectory_status = bounded.get("status", "failed")
                if observer.trajectory.observation["completed_steps"] != bounded.get(
                    "completed_steps"
                ):
                    trajectory_status = "failed"
                observed = observer.trajectory.finish(trajectory_status)
                reference = observer.area_reference
                calibration = calibrate_settling(
                    observed, expected_area_mm2=reference["expected_area_mm2"]
                )
                report.update(
                    settling_observation=observed,
                    settling_calibration=calibration,
                    settling_area_reference=deepcopy(reference),
                    initial_geometry_scope=deepcopy(observer.initial_scope),
                )
                report["initial_solver_state"] = {
                    "scope": "same document and current solver; no reset/settings mutation by this "
                    "runner",
                    "observed_configuration": deepcopy(state_observer.configuration),
                    "state_identity_observed": None,
                    "continuity_verified": None,
                }
                admissible = not reference["limits"] and not any(
                    limit
                    not in {
                        "SETTLING_NO_MOTION_BEYOND_RESOLUTION",
                        "SETTLING_REST_NOT_OBSERVED_IN_LAST_TWO_EQUAL_CHUNKS",
                    }
                    for limit in calibration["limits"]
                )
                report["settled"] = bool(calibration["settling_verified"]) if admissible else None
                report["settling_state"] = (
                    "calibrated_geometry_rest"
                    if report["settled"] is True
                    else "calibrated_not_settled"
                    if admissible
                    else "unavailable"
                )
                report["settling_scope"] = calibration["scope"]
                if payload.get('observe_avatar_surface') and last is not None:
                    from .settling_avatar_surface import observe_final_avatar_surface

                    report['avatar_surface_exports'] = []
                    try:
                        report['final_garment_avatar_surface'] = observe_final_avatar_surface(
                            session,
                            simulation_request_id=last['simulation_request_id'],
                            output_root=export_config['output_root'],
                            cancel=cancel,
                            records=report['avatar_surface_exports'],
                        )
                    except Exception as error:
                        reason = str(error) or type(error).__name__
                        report['final_garment_avatar_surface'] = {
                            'simulation_request_id': last['simulation_request_id'],
                            'observation': {'clear': None, 'reason_code': reason},
                        }
                        exports = [row['export'] for row in report['avatar_surface_exports']]
                        if any(
                            row.get('native_inflight_possible')
                            or uncertain_result(row)
                            or uncertain_result(row.get('native_result') or {})
                            for row in exports
                        ):
                            backend_unacknowledged = True
                            raise
                        report.update(
                            status='cancelled' if cancel() else 'partial',
                            reason_code=reason,
                        )
                report["remaining"] = list(
                    dict.fromkeys(
                        [*report["remaining"], *reference["limits"], *calibration["limits"]]
                    )
                )
        except Exception as error:
            report["reason_code"] = (
                getattr(error, "reason_code", None) or str(error) or type(error).__name__
            )
            checkpoint = report.get("checkpoint") or {}
            failure_axes = (getattr(error, "host_failure_diagnostic", None) or {}).get(
                "reported_result_axes", {}
            )
            unknown = (
                backend_unacknowledged
                or report.get("effect_state") == "unknown"
                or report.get("native_inflight_possible") is True
                or checkpoint.get("effect_state") == "unknown"
                or checkpoint.get("native_inflight_possible") is True
                or uncertain_result(checkpoint.get("native_result") or {})
                or uncertain_result(failure_axes)
                or any(uncertain_result(row) for row in report["native_results"])
            )
            if native is not None:
                unknown = unknown or any(
                    row.get("export", {}).get("effect_state") == "unknown"
                    or row.get("export", {}).get("native_inflight_possible") is True
                    or uncertain_result(row.get("export", {}).get("native_result") or {})
                    for row in native.records
                )
            report.update(
                status="recovery_required" if unknown else "failed",
                settled=None,
                settling_state="unavailable",
            )
            if unknown:
                report.update(
                    effect_state="unknown", native_inflight=None, native_inflight_possible=True
                )
        finally:
            if native is not None:
                report["geometry_exports"] = deepcopy(native.records)
            if state_observer is not None:
                report['solver_state_observations'] = deepcopy(state_observer.records)
                report['state_observation_unavailable'] = dict(state_observer.unavailable)
                if state_observer.pending:
                    backend_unacknowledged = True
                    report.update(
                        status='recovery_required',
                        effect_state='unknown',
                        settled=None,
                        settling_state='unavailable',
                        native_inflight=None,
                        native_inflight_possible=True,
                    )
            # The geometric rest result never supplies these unavailable axes.
            report.update(
                solver_state_continuity_verified=None,
                continuous_chunks_verified=None,
                collisions_clear=None,
                full_lifecycle_complete=False,
            )
            _native_carrier(report, chunks, backend_unacknowledged=backend_unacknowledged)
        return report
