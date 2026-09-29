"""Plan and execute bounded solver work through the injected NativeSession."""

from __future__ import annotations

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
    from ..simulation_geometry import ExportGeometrySample, NativeObjGeometryObserver

    report["geometry_samples"] = []
    observe_geometry = geometry_observer is not None and (
        profile.mode == "observed_settling"
        or isinstance(geometry_observer, NativeObjGeometryObserver)
    )
    if cancel():
        report.update(status="cancelled", observation_cancel_requested=True)
        return report

    def sample(request_id):
        observed = geometry_observer(request_id)
        if isinstance(observed, ExportGeometrySample):
            if observed.source is not session or observed.request_id != request_id:
                raise SimulationError("SIMULATION_GEOMETRY_SAMPLE_SCOPE_MISMATCH")
            report["geometry_samples"].append(deepcopy(observed.evidence))
            calibration = getattr(geometry_observer, "calibration", None)
            if calibration is not None:
                report["export_coordinate_calibration"] = deepcopy(calibration)
        return observed

    def observation_failure(error):
        exports = deepcopy(getattr(geometry_observer, "records", []))
        last = exports[-1].get("export", {}) if exports else {}
        unknown = last.get("effect_state") == "unknown"
        report.update(
            status="recovery_required" if unknown else "failed",
            reason_code=getattr(error, "reason_code", "GEOMETRY_OBSERVATION_FAILED"),
            effect_state="unknown" if unknown else report["effect_state"],
            native_inflight_possible=unknown,
            geometry_exports=exports,
        )

    before = None
    if observe_geometry:
        try:
            before = sample(None)
        except Exception as error:
            observation_failure(error)
            return report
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
            try:
                after = sample(result["request_id"])
            except Exception as error:
                observation_failure(error)
                break
        if profile.mode == "observed_settling":
            if isinstance(before, ExportGeometrySample) or isinstance(after, ExportGeometrySample):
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
    report["geometry_exports"] = deepcopy(getattr(geometry_observer, "records", []))
    report["observation_cancel_requested"] = bool(cancel())
    return report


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
