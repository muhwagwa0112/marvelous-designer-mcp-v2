"""Plan and execute bounded solver work through the injected NativeSession."""

from __future__ import annotations

import math
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict
from threading import Lock
from typing import Any

from ..adapters.avatar import AvatarSource, validate_arrangement, validate_source_files
from ..adapters.simulation import (
    NativeBindingMap,
    completed_step_count,
    observe_settling,
    settled_result,
    uncertain_result,
)
from ..presets.simulation_profiles import (
    ContinuityEvidence,
    RuntimeSimulationMapping,
    SimulationError,
    SimulationProfile,
    plan_chunks,
)
from ..scene.snapshots import snapshot_hash
from ..shared.codec import digest


def prepare_simulation(
    profile: SimulationProfile,
    avatar: AvatarSource,
    *,
    runtime: RuntimeSimulationMapping,
    bindings: NativeBindingMap,
    continuity: ContinuityEvidence | None = None,
) -> dict:
    """Pure work plan; the runner binds it to a fresh source-owned scene observation."""
    if runtime.runtime_fingerprint != bindings.runtime_fingerprint:
        raise SimulationError("SIMULATION_MAPPING_STALE")
    if profile.backend != "current" and (
        runtime.backend != profile.backend or not runtime.hardware_observed
    ):
        raise SimulationError("SIMULATION_HARDWARE_UNOBSERVED")
    continuous = continuity is not None and continuity.permits(
        profile, bindings.runtime_fingerprint, avatar.source_sha256, avatar.pose_sha256
    )
    chunks = plan_chunks(profile, continuity_verified=continuous)
    operations = [bindings.operation("simulate", {"steps": steps}) for steps in chunks]
    native_binding = bindings.bindings[bindings.roles["simulate"]["capability_id"]]
    if (
        native_binding.get("postcondition_adapter") != "fixed_steps_completed"
        or type(native_binding.get("max_call_steps")) is not int
        or max(chunks) > native_binding["max_call_steps"]
    ):
        raise SimulationError("SIMULATION_COMPLETION_CONTRACT_REQUIRED")
    settings = [bindings.operation(item["role"], item["values"]) for item in runtime.settings]
    return {
        "profile": asdict(profile),
        "profile_sha256": profile.sha256,
        "chunks": list(chunks),
        "operations": operations,
        "settings": settings,
        "continuity_verified": continuous,
        "backend": runtime.backend,
        "hardware_observed": runtime.hardware_observed,
        "settings_evidence_id": runtime.evidence_id,
        "requested_steps": profile.total_steps,
        "avatar_sha256": avatar.source_sha256,
        "pose_sha256": avatar.pose_sha256,
        "bindings_sha256": digest({"bindings": bindings.bindings, "roles": bindings.roles}),
        "settling_scope": "displacement_per_chunk_and_observed_collisions",
    }


def run_step_chunks(
    session: Any,
    bindings: NativeBindingMap,
    profile: SimulationProfile,
    chunks: tuple[int, ...] | list[int],
    *,
    cancel: Callable[[], bool] = lambda: False,
    geometry_observer: Callable[[str | None], Any] | None = None,
    observed_preconditions: tuple[str, ...] = ("simulation_preconditions_observed",),
) -> dict:
    """One native call per planned chunk; cooperative cancellation only at boundaries.

    Caller owns writer/checkpoint/arrangement. This never retries a chunk or kills MD.
    A successful bounded native Simulate contract accounts for steps, not convergence.
    Export settling uses two no-op controls and calibrated completed-chunk geometry.
    """
    if (
        not chunks
        or sum(chunks) != profile.total_steps
        or any(
            type(count) is not int or not 0 < count <= profile.max_call_steps for count in chunks
        )
    ):
        raise SimulationError("CHUNK_PLAN_INVALID")
    report = {
        "status": "running",
        "requested_steps": profile.total_steps,
        "completed_steps": 0,
        "completed_chunks": [],
        "attempted_chunks": [],
        "settled": None,
        "settling_state": "not_observed",
        "effect_state": "none",
        "native_inflight": False,
        "native_inflight_possible": False,
        "cancel_boundary": "between_native_calls",
        "observations": [],
        "reason_code": None,
    }
    from ..settling_observation import (
        ExportSettlingObservation,
        calibrate_settling,
        export_sample_data,
    )
    from ..simulation_geometry import ExportGeometrySample, NativeObjGeometryObserver

    report["geometry_samples"] = []
    export_observation = None
    export_scope = None
    area_reference = None
    requested_metric_samples = []
    observe_geometry = geometry_observer is not None and (
        profile.mode == "observed_settling"
        or isinstance(geometry_observer, NativeObjGeometryObserver)
    )
    can_calibrate_rest = profile.mode == "observed_settling" and len(chunks) >= max(
        3, profile.consecutive_samples + 1
    )
    if cancel():
        report.update(status="cancelled", observation_cancel_requested=True)
        return report

    def sample(request_id):
        nonlocal export_scope
        observed = geometry_observer(request_id)
        if isinstance(observed, ExportGeometrySample):
            if observed.source is not session or observed.request_id != request_id:
                raise SimulationError("SIMULATION_GEOMETRY_SAMPLE_SCOPE_MISMATCH")
            if can_calibrate_rest:
                evidence = observed.evidence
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
                if (
                    evidence.get("target_kind") != "garment"
                    or any(value is None for value in identity.values())
                    or (evidence.get("simulation_request") or {}).get("request_id") != request_id
                    or (export_scope is not None and identity != export_scope)
                ):
                    raise SimulationError("SIMULATION_GEOMETRY_SAMPLE_SCOPE_MISMATCH")
                export_scope = identity
            report["geometry_samples"].append(deepcopy(observed.evidence))
            calibration = getattr(geometry_observer, "calibration", None)
            if calibration is not None:
                report["export_coordinate_calibration"] = deepcopy(calibration)
        return observed

    def observation_failure(error):
        exports = deepcopy(getattr(geometry_observer, "records", []))
        last = exports[-1].get("export", {}) if exports else {}
        read_axes = (getattr(error, "host_failure_diagnostic", None) or {}).get(
            "reported_result_axes", {}
        )
        unknown = (
            last.get("effect_state") == "unknown"
            or last.get("native_inflight_possible") is True
            or uncertain_result(last.get("native_result") or {})
            or uncertain_result(read_axes)
        )
        reason = getattr(error, "reason_code", None)
        if reason is None:
            reason = (
                str(error) if str(error).startswith("SETTLING_") else "GEOMETRY_OBSERVATION_FAILED"
            )
        report.update(
            status="recovery_required" if unknown else "failed",
            reason_code=reason,
            effect_state="unknown" if unknown else report["effect_state"],
            native_inflight_possible=unknown,
            native_inflight=None if unknown else report["native_inflight"],
            geometry_exports=exports,
            settled=None,
            settling_state="geometry_unusable",
        )

    def calibrated_observation(status="completed"):
        trajectory = export_observation.finish(status)
        calibration = calibrate_settling(
            trajectory, expected_area_mm2=area_reference["expected_area_mm2"]
        )
        report["settling_observation"] = trajectory
        report["settling_calibration"] = calibration
        limits = calibration["limits"]
        qualified = not area_reference["limits"] and not any(
            limit
            not in {
                "SETTLING_NO_MOTION_BEYOND_RESOLUTION",
                "SETTLING_REST_NOT_OBSERVED_IN_LAST_TWO_EQUAL_CHUNKS",
            }
            for limit in limits
        )
        calibrated_rest = calibration["settling_verified"] if qualified else None
        requested_count = max(2, profile.consecutive_samples)
        trailing = trajectory["chunks"][-requested_count:]
        scale_mm = None
        if calibration["unit"].get("unit") is not None:
            from ..settling_observation import UNIT_MM

            scale_mm = UNIT_MM[calibration["unit"]["unit"]]
        profile_rest = (
            scale_mm is not None
            and len(trailing) == requested_count
            and len({chunk["requested_steps"] for chunk in trailing}) == 1
            and len(requested_metric_samples) >= requested_count
            and all(
                value * scale_mm / 1000.0 <= profile.settling_threshold_m
                for value in requested_metric_samples[-requested_count:]
            )
        )
        physical_rest = calibrated_rest is True and profile_rest
        report["physical_rest_observed"] = physical_rest
        # The SimulationProfile settling contract also requires a measured
        # collision-clear state. An OBJ export cannot establish that state.
        settled = None
        differences = calibration["chunk_differences_mm"]
        value_mm = differences[-1]["linf"] if differences else None
        tolerance_mm = calibration["rest_tolerance"]["value_mm"]
        return {
            "settled": settled,
            "state": "calibrated_rest_collision_unobserved"
            if physical_rest
            else "calibrated_not_settled"
            if qualified
            else "calibration_unverified",
            "metric": "linf_coordinate_displacement_m",
            "value_m": None if value_mm is None else value_mm / 1000.0,
            "threshold_m": None if tolerance_mm is None else tolerance_mm / 1000.0,
            "evidence_id": calibration["evidence_id"],
            "quality_scope": calibration["scope"],
            "requested_metric": profile.settling_metric,
            "requested_threshold_m": profile.settling_threshold_m,
            "requested_consecutive_samples": profile.consecutive_samples,
            "collisions_clear": None,
            "remaining": [*area_reference["limits"], *limits, "COLLISION_OBSERVER_UNAVAILABLE"],
        }

    def finish_report():
        if export_observation is not None:
            status = report["status"]
            observation = calibrated_observation(
                "completed" if status in {"completed", "budget_exhausted"} else status
            )
            report["settled"] = observation["settled"]
            report["settling_state"] = observation["state"]
        report["geometry_exports"] = deepcopy(getattr(geometry_observer, "records", []))
        report["observation_cancel_requested"] = bool(cancel())
        report["execution_state"] = report["status"]
        report["convergence_state"] = (
            "observed"
            if report["settled"] is True
            else "not_converged"
            if report["settled"] is False
            else "unknown"
        )
        report["quality_state"] = "unknown"  # Settling alone does not measure garment fit.
        return report

    before = None
    if observe_geometry:
        try:
            before = sample(None)
            if can_calibrate_rest and isinstance(before, ExportGeometrySample):
                if cancel():
                    report["status"] = "cancelled"
                    return finish_report()
                control = sample(None)
                if (
                    not isinstance(control, ExportGeometrySample)
                    or before.evidence["scope"] != control.evidence["scope"]
                ):
                    raise SimulationError("SIMULATION_GEOMETRY_NOOP_SCOPE_CHANGED")
                if cancel():
                    report["status"] = "cancelled"
                    return finish_report()
                area_reference = _settling_area_reference(session, control)
                report["settling_area_reference"] = area_reference
                export_observation = ExportSettlingObservation(
                    export_sample_data(before),
                    export_sample_data(control),
                    requested_steps=profile.total_steps,
                    max_call_steps=profile.max_call_steps,
                )
                before = control
        except Exception as error:
            observation_failure(error)
            return finish_report()
    consecutive = 0
    for count in chunks:
        if cancel():
            report["status"] = "cancelled"
            break
        operation = bindings.operation("simulate", {"steps": count})
        report["native_inflight"] = True
        try:
            result = session.call(
                operation, timeout=profile.timeout, observed_preconditions=observed_preconditions
            )
        except Exception:
            report.update(
                status="recovery_required",
                effect_state="unknown",
                reason_code="SIMULATION_CALL_UNCERTAIN",
                native_inflight=None,
                native_inflight_possible=True,
            )
            break
        report["attempted_chunks"].append({"requested_steps": count, "result": result})
        report["native_inflight_possible"] = result.get("transport_state") == "uncertain"
        report["native_inflight"] = None if report["native_inflight_possible"] else False
        if not settled_result(result):
            report.update(
                status="recovery_required" if uncertain_result(result) else "failed",
                reason_code=result.get("reason_code") or "SIMULATION_CHUNK_FAILED",
                effect_state="unknown"
                if uncertain_result(result)
                else "partial"
                if report["completed_steps"]
                else result.get("effect_state", "unknown"),
            )
            break
        confirmed = completed_step_count(result, count)
        if confirmed is None:
            report.update(
                status="recovery_required",
                effect_state="unknown",
                reason_code="COMPLETED_STEPS_UNOBSERVED",
            )
            break
        report["completed_steps"] += confirmed
        report["completed_chunks"].append(count)
        report["effect_state"] = "applied"
        after = None
        if observe_geometry:
            if export_observation is not None and cancel():
                report["status"] = "cancelled"
                break
            try:
                after = sample(result["request_id"])
                if export_observation is not None:
                    if not isinstance(after, ExportGeometrySample):
                        raise SimulationError("SIMULATION_GEOMETRY_SAMPLE_SCOPE_MISMATCH")
                    old_positions = export_sample_data(before)["positions"]
                    new_sample = export_sample_data(after)
                    deltas_squared = [
                        sum((left - right) ** 2 for left, right in zip(a, b, strict=True))
                        for a, b in zip(old_positions, new_sample["positions"], strict=True)
                    ]
                    requested_metric_samples.append(
                        math.sqrt(max(deltas_squared))
                        if profile.settling_metric == "max_vertex_displacement_m"
                        else math.sqrt(sum(deltas_squared) / len(deltas_squared))
                    )
                    export_observation.append(new_sample, steps=count, result=result)
            except Exception as error:
                observation_failure(error)
                break
        if profile.mode == "observed_settling":
            if export_observation is not None:
                observation = calibrated_observation()
            elif isinstance(before, ExportGeometrySample) or isinstance(
                after, ExportGeometrySample
            ):
                from ..simulation_geometry import REMAINING

                observation = {
                    "settled": None,
                    "state": "export_geometry_only",
                    "value_m": None,
                    "remaining": list(REMAINING),
                }
            else:
                try:
                    observation = observe_settling(
                        before,
                        after,
                        source=session,
                        request_id=result["request_id"],
                        metric=profile.settling_metric,
                        threshold_m=profile.settling_threshold_m,
                    )
                except SimulationError:
                    observation = {"settled": None, "state": "geometry_unusable", "value_m": None}
            report["observations"].append(observation)
            report["settling_state"] = observation["state"]
            if export_observation is not None:
                report["settled"] = observation["settled"]
            else:
                consecutive = consecutive + 1 if observation["settled"] is True else 0
                report["settled"] = (
                    consecutive >= profile.consecutive_samples
                    if observation["settled"] is not None
                    else None
                )
            before = after
            if report["settled"] is True:
                report["status"] = "completed"
                break
    else:
        report["status"] = (
            "completed"
            if profile.mode == "fixed_steps" or report["settled"] is True
            else "budget_exhausted"
        )
    return finish_report()


def _settling_straight_outline_area(paths):
    """Measure one outer boundary, admitting only disjoint interior open guides.

    An open guide contributes no enclosed area. Closed children, boundary cuts,
    intersecting guides and paths that could jointly enclose material are refused.
    The caller supplies the complete straight-path native observation in mm.
    """
    from ..geometry.model import Contour, GeometryTolerance, Segment
    from ..geometry.outline import segment_gap, validate_outline, validate_path

    outer = [path for path in paths if path.child_index is None]
    inner = [path for path in paths if path.child_index is not None]
    if (
        len(outer) != 1
        or outer[0].closed is not True
        or any(path.closed is not False or path.winding is not None for path in inner)
        or len({path.child_index for path in inner}) != len(inner)
    ):
        raise SimulationError('SETTLING_SIMPLE_OUTLINE_AREA_REQUIRED')
    tolerance = GeometryTolerance()

    def contour(path):
        if any(len(edge.points_mm) != 2 or edge.sample_error_mm != 0 for edge in path.edges):
            raise SimulationError('SETTLING_STRAIGHT_OUTLINE_AREA_REQUIRED')
        return Contour(
            tuple(
                Segment(str(edge.segment_index), edge.points_mm[0], edge.points_mm[1])
                for edge in path.edges
            ),
            'mm',
            path.closed,
        )

    boundary = contour(outer[0])
    validated = validate_outline(boundary, tolerance=tolerance)

    def inside(point):
        # Boundary proximity/intersection is rejected separately below, so ray
        # parity only decides strictly interior versus exterior points.
        result = False
        for edge in boundary.segments:
            a, b = edge.start, edge.end
            if (a.y > point.y) != (b.y > point.y):
                x = a.x + (point.y - a.y) * (b.x - a.x) / (b.y - a.y)
                if point.x < x:
                    result = not result
        return result

    prior_guides = []
    for path in inner:
        guide = contour(path)
        validate_path(guide, tolerance=tolerance)
        for edge in guide.segments:
            if (
                not inside(edge.start)
                or not inside(edge.end)
                or any(
                    segment_gap(edge.start, edge.end, border.start, border.end)
                    <= tolerance.length_mm
                    for border in boundary.segments
                )
            ):
                raise SimulationError('SETTLING_INTERNAL_PATH_BOUNDARY_AMBIGUOUS')
            if any(
                segment_gap(edge.start, edge.end, other.start, other.end) <= tolerance.length_mm
                for other in prior_guides
            ):
                raise SimulationError('SETTLING_INTERNAL_PATH_INTERSECTION_UNSUPPORTED')
        prior_guides.extend(guide.segments)
    return abs(validated.area_mm2), [path.child_index for path in inner]


def _settling_area_reference(session, sample):
    """Derive outline areas using the installed, measured linear pattern-unit binding."""
    from ..contracts import runtime_fingerprint
    from ..geometry_probe import observed_pattern_unit

    snapshot = session.inspect()
    value, scope = snapshot.value, sample.evidence["scope"]
    if (
        snapshot.source is not session
        or snapshot_hash(value) != scope.get("snapshot_sha256")
        or value.get("runtime_fingerprint") != scope.get("runtime_fingerprint")
    ):
        raise SimulationError("SIMULATION_GEOMETRY_AREA_SNAPSHOT_SCOPE_MISMATCH")
    reference = {
        "snapshot_sha256": snapshot_hash(value),
        "pattern_areas": [],
        "unit_binding": None,
        "expected_area_mm2": None,
        "limits": [],
    }
    patterns = value.get("patterns")
    if (
        not isinstance(patterns, list)
        or not patterns
        or value.get('patterns_count', value.get('pattern_count')) != len(patterns)
        or ('pattern_count' in value and value['pattern_count'] != len(patterns))
    ):
        reference["limits"].append("SETTLING_PATTERN_AREA_UNOBSERVED")
        return reference
    runtime = getattr(session, "_runtime_snapshot", None)
    try:
        if (
            not isinstance(runtime, dict)
            or runtime_fingerprint(runtime) != value["runtime_fingerprint"]
        ):
            raise SimulationError("SETTLING_PATTERN_UNIT_UNOBSERVED")
        unit = observed_pattern_unit(runtime, session.instance)
        if unit.get("unit") != "mm" or unit.get("meters_per_native_unit") != 0.001:
            raise SimulationError("SETTLING_PATTERN_UNIT_UNOBSERVED")
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        reference["limits"].append(getattr(error, "reason_code", str(error)))
        return reference
    # The installed unit experiment qualifies linear native coordinates, not
    # GetPatternPieceArea's undocumented unit. Derive mm² from fully observed
    # closed straight outlines. Only non-enclosing interior open guides may be
    # excluded from the area; holes/curves require their own qualified reader.
    try:
        from ..geometry.outline_observer import OutlinePatternObserver

        observer = session.bridge.observation_adapters.get('straight_paths_v1')
        if not isinstance(observer, OutlinePatternObserver):
            raise SimulationError('SETTLING_OUTLINE_AREA_OBSERVER_UNAVAILABLE')
        for pattern in patterns:
            observed = observer.observe_pattern(session, snapshot, pattern['index'])
            if observed.source is not session or observed.complete is not True:
                raise SimulationError('SETTLING_SIMPLE_OUTLINE_AREA_REQUIRED')
            area_mm2, open_guides = _settling_straight_outline_area(observed.paths)
            if not math.isfinite(area_mm2) or area_mm2 <= 0:
                raise SimulationError('SETTLING_PATTERN_AREA_UNOBSERVED')
            reference['pattern_areas'].append(
                {
                    'ref': pattern.get('ref'),
                    'index': pattern['index'],
                    'area': area_mm2,
                    'observation_id': observed.observation_id,
                    'non_area_open_internal_paths': open_guides,
                    'scope': 'closed straight native outline in measured millimetres',
                }
            )
        area = math.fsum(row['area'] for row in reference['pattern_areas'])
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as error:
        reference['limits'].append(getattr(error, 'reason_code', str(error)))
        return reference
    if not math.isfinite(area):
        reference["limits"].append("SETTLING_PATTERN_AREA_UNOBSERVED")
        return reference
    reference.update(unit_binding=unit, expected_area_mm2=area)
    return reference


class SimulationRunner:
    """Plans are one-shot local handles; persistent native recovery belongs to session."""

    def __init__(
        self,
        session: Any,
        bindings: NativeBindingMap,
        runtime: RuntimeSimulationMapping,
        *,
        arrangement_observer: Callable,
        continuity: ContinuityEvidence | None = None,
        geometry_observer: Callable | None = None,
        settings_observer: Callable | None = None,
    ):
        self.session, self.bindings, self.runtime = session, bindings, runtime
        self.arrangement_observer, self.continuity = arrangement_observer, continuity
        self.geometry_observer, self.settings_observer = geometry_observer, settings_observer
        self._plans, self._lock = {}, Lock()

    def prepare(self, profile: SimulationProfile, avatar: AvatarSource) -> dict:
        validate_source_files(avatar)
        plan = prepare_simulation(
            profile,
            avatar,
            runtime=self.runtime,
            bindings=self.bindings,
            continuity=self.continuity,
        )
        if self.runtime.settings and self.settings_observer is None:
            raise SimulationError("SETTINGS_BEFORE_STATE_OBSERVER_REQUIRED")
        snapshot = self.session.inspect()
        arrangement = validate_arrangement(
            avatar, self.arrangement_observer(snapshot), snapshot=snapshot, source=self.session
        )
        plan.update(
            id=self.session.new_id(),
            status="ready",
            snapshot_sha256=snapshot_hash(snapshot.value),
            arrangement=arrangement,
        )
        with self._lock:
            self._plans[plan["id"]] = {
                "public": deepcopy(plan),
                "profile": profile,
                "avatar": avatar,
            }
        return deepcopy(plan)

    def get(self, plan_id: str) -> dict:
        with self._lock:
            return deepcopy(self._plans[plan_id]["public"])

    def apply_settings(self, profile: SimulationProfile, report: dict) -> dict:
        """Caller holds writer and has a valid checkpoint. Save real before-values."""
        transaction = {"before": {}, "applied": []}
        if not self.runtime.settings:
            return transaction
        if self.settings_observer is None:
            raise SimulationError("SETTINGS_BEFORE_STATE_OBSERVER_REQUIRED")
        before = deepcopy(self.settings_observer())
        for item in self.runtime.settings:
            if item["role"] not in before:
                raise SimulationError("SETTINGS_BEFORE_STATE_INCOMPLETE")
            self.bindings.operation(item["role"], before[item["role"]])
        transaction["before"] = before
        for item in self.runtime.settings:
            report["settings_restore"] = "not_attempted_unknown_native_state"
            report["effect_state"] = "unknown"
            result = self.bindings.call(
                self.session, item["role"], item["values"], timeout=profile.timeout
            )
            if not settled_result(result):
                report.update(
                    effect_state="unknown",
                    settings_restore="not_attempted_unknown_native_state",
                    setting_result=result,
                )
                raise SimulationError("SETTING_APPLY_FAILED")
            transaction["applied"].append(item)
            report["effect_state"] = "applied"
            report["settings_restore"] = "pending"
        return transaction

    def restore_settings(self, transaction: dict, profile: SimulationProfile, report: dict) -> None:
        """Restore only unchanged observed settings, while still holding the writer."""
        applied, before = transaction["applied"], transaction["before"]
        if not applied:
            return
        if (
            report.get("effect_state") == "unknown"
            or report.get("native_inflight")
            or ("recording_active" in report and report["recording_active"] is not False)
        ):
            report["settings_restore"] = "not_attempted_unknown_native_state"
            return
        current = self.settings_observer()
        if any(current.get(item["role"]) != item["values"] for item in applied):
            report.update(
                settings_restore="conflict",
                status="recovery_required",
                reason_code="SETTINGS_RESTORE_CONFLICT",
            )
            return
        prior_effect = report.get("effect_state", "unknown")
        for item in reversed(applied):
            report["effect_state"] = "unknown"
            restored = self.bindings.call(
                self.session, item["role"], before[item["role"]], timeout=profile.timeout
            )
            if not settled_result(restored):
                report.update(
                    settings_restore="failed",
                    status="recovery_required",
                    effect_state="unknown",
                    restore_result=restored,
                )
                return
            report["effect_state"] = prior_effect
        final = self.settings_observer()
        report["settings_restore"] = (
            "restored"
            if all(final.get(item["role"]) == before[item["role"]] for item in applied)
            else "conflict"
        )
        if report["settings_restore"] != "restored":
            report["status"] = "recovery_required"

    def run(self, plan_id: str, *, cancel: Callable[[], bool] = lambda: False) -> dict:
        with self._lock:
            record = self._plans[plan_id]
            if record["public"]["status"] != "ready":
                raise SimulationError("SIMULATION_PLAN_ALREADY_CLAIMED")
            record["public"]["status"] = "running"
        profile, avatar, plan = record["profile"], record["avatar"], record["public"]
        report = {
            "status": "blocked",
            "completed_steps": 0,
            "effect_state": "none",
            "settings_restore": "not_needed",
            "checkpoint": None,
        }
        applied = []
        try:
            with self.session.writer():
                validate_source_files(avatar)
                if (
                    digest({"bindings": self.bindings.bindings, "roles": self.bindings.roles})
                    != plan["bindings_sha256"]
                ):
                    raise SimulationError("SIMULATION_BINDINGS_CHANGED")
                live = self.session.inspect()
                if snapshot_hash(live.value) != plan["snapshot_sha256"]:
                    raise SimulationError("SIMULATION_PLAN_STALE")
                validate_arrangement(
                    avatar, self.arrangement_observer(live), snapshot=live, source=self.session
                )
                if cancel():
                    report["status"] = "cancelled"
                else:
                    checkpoint = self.session.checkpoint({})
                    report["checkpoint"] = checkpoint
                    if checkpoint.get("valid") is not True:
                        report["effect_state"] = checkpoint.get("effect_state", "unknown")
                        raise SimulationError("CHECKPOINT_INVALID")
                    transaction = self.apply_settings(profile, report)
                    applied = transaction["applied"]
                    chunks = run_step_chunks(
                        self.session,
                        self.bindings,
                        profile,
                        plan["chunks"],
                        cancel=cancel,
                        geometry_observer=self.geometry_observer,
                    )
                    report.update(chunks)
                    self.restore_settings(transaction, profile, report)
        except Exception as error:
            report.update(
                status="recovery_required"
                if applied or report.get("effect_state") == "unknown"
                else "blocked",
                reason_code=error.reason_code
                if isinstance(error, SimulationError)
                else "SIMULATION_ADAPTER_ERROR",
            )
            if applied:
                report["settings_restore"] = "not_attempted_after_failure"
        report.update(
            plan_id=plan_id,
            profile_sha256=profile.sha256,
            backend=plan["backend"],
            continuity_verified=plan["continuity_verified"],
            hardware_observed=plan["hardware_observed"],
        )
        with self._lock:
            record["public"].update(status=report["status"], report=deepcopy(report))
        return report


def adaptive_simulation_phase(
    runtime_factory=None, *, convergence, slice_steps, max_steps, minimum_improvement=0
):
    """Garment runner phase handler using its existing writer, journal and checkpoint.

    The code-owned factory must use context.stages.call for native work and enforce
    each callback's native_call_budget before invoking a native action. No nested
    writer/checkpoint transaction is acquired by this handler.
    """
    from ..garment_repair import AdaptiveRuntime, run_adaptive

    def handler(job_context, plan, context):
        context.require(context.session)
        if runtime_factory is None:
            # The concrete native controls do not manufacture physical units,
            # vertex identity, strain/contact or a best-checkpoint restore route.
            # Refuse before configuration, simulation, or checkpoint mutation.
            from ..garment_simulation import ADAPTIVE_SOURCE_GAPS, OwnedSimulationSource

            reasons = list(ADAPTIVE_SOURCE_GAPS)
            runtime_manifest = getattr(context.session, "_runtime_snapshot", None)
            if not isinstance(runtime_manifest, dict):
                reasons.insert(0, "GARMENT_SIMULATION_RUNTIME_UNOBSERVED")
            else:
                try:
                    # Use the session's authenticated acquisition, never plan
                    # kwargs. A qualified source is retained on the parent for
                    # source-owned observers; it acquires no additional owner.
                    context.references["owned_simulation_source"] = OwnedSimulationSource(
                        context, runtime_manifest
                    )
                except ValueError as error:
                    reasons.insert(0, str(error))
            return {
                "status": "precondition_failed",
                "effect_state": "none",
                "postcondition_state": "not_checked",
                "quality_state": "unknown",
                "completed_steps": 0,
                "converged": None,
                "reason_code": reasons[0],
                "reason_codes": reasons,
                "native_calls": [],
            }
        runtime = runtime_factory(job_context, plan, context)
        if not isinstance(runtime, AdaptiveRuntime) or runtime.source is not context.session:
            raise SimulationError("TRUSTED_ADAPTIVE_RUNTIME_REQUIRED")
        return run_adaptive(
            runtime,
            plan.spec,
            convergence=convergence,
            slice_steps=slice_steps,
            max_steps=max_steps,
            minimum_improvement=minimum_improvement,
            cancel=context.cancel,
        )

    return handler
