"""Owned recording lifecycle -> synchronous native receipts -> actual cache samples."""

from __future__ import annotations

from collections.abc import Callable
from copy import copy, deepcopy
from threading import Lock
from typing import Any

from ..adapters.animation import (
    AnimationAdapter,
    AnimationCacheInspector,
    CacheObservation,
    MotionSource,
    RecordingState,
    compile_animation_range,
    recording_scope_sha256,
    verify_time_samples,
)
from ..adapters.avatar import AvatarSource, validate_arrangement, validate_source_files
from ..adapters.simulation import settled_result, uncertain_result
from ..animation_bindings import MAX_FRAME
from ..presets.simulation_profiles import SimulationError, SimulationProfile
from ..scene.snapshots import snapshot_hash
from ..shared.codec import digest
from .simulation import SimulationRunner, run_step_chunks


def export_animation_bundle(
    record: dict,
    *,
    exporter: Any,
    profile: dict,
    operation_factory: Callable,
    cache_reader: Callable,
    topology_policy: str,
    allow_partial: bool = False,
) -> dict:
    """Use the injected shared export pipeline, including its atomic completion guard.

    Uses ExportRunner.run_bundle and a composed cache inspector. A partial recording is NEVER a
    complete-range animation bundle, even if the artifact transfer itself succeeds.
    """
    verification = record.get("cache_verification")
    if not verification or record.get("recording_active") is not False:
        raise SimulationError("VERIFIED_STOPPED_CACHE_REQUIRED")
    if not verification["complete"] and not allow_partial:
        raise SimulationError("PARTIAL_CACHE_EXPORT_NOT_APPROVED")
    metadata = {
        "recording_id": record["recording_id"],
        "range": deepcopy(record["range"]),
        "scope": verification["scope"],
        "cache_verification": deepcopy(verification),
        "motion_sha256": record["motion_sha256"],
        "rest_pose_sha256": record["rest_pose_sha256"],
        "execution_status": record.get("status"),
        "completed_solver_steps": record.get("completed_steps", 0),
        "requested_solver_steps": record.get("simulation", {}).get("requested_steps"),
        "resume_supported": False,
        "recording_backend": record.get("recording_backend", "recording_mode"),
        "recording_state_scope": record.get("recording_state_scope", "recording_mode"),
        "solver_scope": record.get("solver_scope", "synchronous_completion_receipts"),
    }
    if record.get('capture_range') is not None:
        metadata.update(
            capture_range=deepcopy(record['capture_range']),
            capture_scope='acquisition_only_not_source_motion_coverage',
            export_range_restoration=deepcopy(record.get('export_range_restoration')),
        )
    if profile.get("required_level") not in {"structure", "dependency_closure", "consumer"}:
        raise SimulationError("ANIMATION_EXPORT_REQUIRES_STRUCTURE_VERIFICATION")
    base = exporter.inspectors.get(profile["format"])
    if base is None and profile['format'] in {'usd', 'usda', 'usdc'}:
        # Linked ExportRunner profiles use verify_bundle's built-in USD parser.
        # Wrap that same parser when adding animation sample verification.
        from ..artifacts.formats import OpenUSDInspector

        base = OpenUSDInspector()
    if base is None:
        raise SimulationError("ANIMATION_FORMAT_INSPECTOR_REQUIRED")
    # Copy only the per-run configuration; do not mutate a shared exporter.
    scoped = copy(exporter)
    scoped.inspectors = dict(exporter.inspectors)
    scoped.inspectors[profile["format"]] = AnimationCacheInspector(
        base,
        cache_reader,
        record=record,
        source=exporter.session,
        topology_policy=topology_policy,
        allow_partial=allow_partial,
    )
    validated_preconditions = getattr(operation_factory, 'validated_preconditions', ())
    if type(validated_preconditions) is not tuple or set(validated_preconditions) - {
        'calibration_options_explicit'
    }:
        raise SimulationError('ANIMATION_EXPORT_VALIDATION_SCOPE_INVALID')
    result = scoped.run_bundle(
        filename=profile["filename"],
        format=profile["format"],
        expected_files=tuple(profile["expected_files"]),
        required_level=profile["required_level"],
        operation_factory=lambda path: operation_factory(path, deepcopy(metadata)),
        metadata={**profile.get("metadata", {}), "animation": metadata},
        timeout=profile.get("timeout", 120),
        require_uv=profile.get("require_uv", False),
        require_materials=profile.get("require_materials", False),
        consumer_id=profile.get("consumer_id"),
        observed_preconditions=validated_preconditions
        + (
            "export_options_validated",
            "fresh_output_approved",
            "recorded_cache_verified",
        ),
    )
    return {
        **result,
        "animation_scope": verification["scope"],
        "animation_complete": result.get("complete") is True
        and verification["complete"]
        and record.get("status") == "completed",
    }


class AnimationRunner:
    def __init__(
        self,
        session: Any,
        simulation: SimulationRunner,
        adapter: AnimationAdapter,
        *,
        recording_observer: Callable[[Any], RecordingState],
        cache_observer: Callable[[str, str], CacheObservation],
        exporter: Any = None,
        export_operation_factory: Callable | None = None,
        export_cache_reader: Callable | None = None,
        recording_context: Any = None,
    ):
        if simulation.session is not session or adapter.bindings is not simulation.bindings:
            raise SimulationError("ANIMATION_SESSION_OR_BINDING_MISMATCH")
        self.session, self.simulation, self.adapter = session, simulation, adapter
        self.recording_observer, self.cache_observer, self.exporter = (
            recording_observer,
            cache_observer,
            exporter,
        )
        self.export_operation_factory, self.export_cache_reader = (
            export_operation_factory,
            export_cache_reader,
        )
        self.recording_context = recording_context
        self._plans, self._lock = {}, Lock()

    def _validate_state(
        self, motion: MotionSource, range_plan: dict, snapshot: Any
    ) -> RecordingState:
        state = self._observe_state(motion, range_plan, snapshot)
        if state.recording is not False:
            raise SimulationError("RECORDING_ALREADY_ACTIVE_APPROVAL_REQUIRED")
        return state

    def _call_lifecycle(self, operation, *, timeout, observed_preconditions):
        if operation.get("capability_id") == "api.utility_api.SetAnimationRecording":
            from ..recording_mode_transition import set_recording_mode, supported

            if supported(self.session):
                return set_recording_mode(
                    self.session,
                    operation,
                    timeout=timeout,
                    observed_preconditions=observed_preconditions,
                )
        return self.session.call(
            operation, timeout=timeout, observed_preconditions=observed_preconditions
        )

    def _observe_state(
        self, motion: MotionSource, range_plan: dict, snapshot: Any
    ) -> RecordingState:
        state = self.recording_observer(snapshot)
        if (
            not isinstance(state, RecordingState)
            or state.source is not self.session
            or not state.evidence_id
            or state.snapshot_sha256 != snapshot_hash(snapshot.value)
        ):
            raise SimulationError("RECORDING_OBSERVATION_STALE")
        if type(state.recording) is not bool:
            raise SimulationError("RECORDING_STATE_UNOBSERVED")
        if (
            state.motion_sha256 != motion.source_sha256
            or state.rest_pose_sha256 != motion.rest_pose_sha256
        ):
            raise SimulationError("MOTION_REST_POSE_MISMATCH")
        if (
            state.fps_numerator != range_plan["fps_numerator"]
            or state.fps_denominator != range_plan["fps_denominator"]
            or state.sample_every_frames != range_plan["sample_every_frames"]
        ):
            raise SimulationError("OBSERVED_RECORDING_TIMEBASE_MISMATCH")
        return state

    def prepare(
        self,
        *,
        avatar: AvatarSource,
        motion: MotionSource,
        simulation_profile: SimulationProfile,
        start_frame: int,
        end_frame: int,
        fps: int | float | str,
        sample_every_frames: int = 1,
    ) -> dict:
        if simulation_profile.mode != "fixed_steps":
            raise SimulationError("ANIMATION_REQUIRES_EXPLICIT_FIXED_SOLVER_BUDGET")
        motion.validate_file()
        if motion.rest_pose_sha256 != avatar.pose_sha256:
            raise SimulationError("MOTION_AVATAR_REST_POSE_MISMATCH")
        range_plan = compile_animation_range(
            start_frame, end_frame, fps=fps, sample_every_frames=sample_every_frames
        )
        synchronous_range = "record_range" in self.adapter.bindings.roles
        capture_range = None
        export_range_operations = []
        if synchronous_range:
            if self.recording_context is None:
                raise SimulationError("NATIVE_RECORDING_RANGE_CONTEXT_REQUIRED")
            if end_frame + 1 > MAX_FRAME:
                raise SimulationError('NATIVE_RECORDING_CAPTURE_RANGE_INVALID')
            capture_range = {
                'start_frame': start_frame,
                'end_frame': end_frame + 1,
                'post_roll_frames': 1,
            }
        # Solver iterations are a separate user/fixture budget, never fps-derived.
        sim = self.simulation.prepare(simulation_profile, avatar)
        continuity = (
            not synchronous_range
            and self.adapter.contract.continuous_chunks_verified
            and self.adapter.contract.continuity_scope_sha256
            == recording_scope_sha256(range_plan, motion, simulation_profile)
        )
        if len(sim["chunks"]) > 1 and not continuity:
            if simulation_profile.total_steps > simulation_profile.max_call_steps:
                raise SimulationError("RECORDING_CONTINUITY_UNVERIFIED_SINGLE_CALL_BUDGET_EXCEEDED")
            sim["chunks"] = [simulation_profile.total_steps]
        if synchronous_range:
            roles = [
                ("set_start_frame", {"frame": float(range_plan["start_frame"])}),
                ("set_end_frame", {"frame": float(capture_range["end_frame"])}),
                ("set_current_frame", {"frame": float(range_plan["start_frame"])}),
                (
                    "record_range",
                    {
                        "start": float(range_plan["start_frame"]),
                        "end": float(capture_range["end_frame"]),
                    },
                ),
            ]
            operations = [
                (role, self.adapter.bindings.operation(role, values)) for role, values in roles
            ]
            self.recording_context.require_range_binding(operations[-1][1])
            export_range_operations = [
                (role, self.adapter.bindings.operation(role, {'frame': float(frame)}))
                for role, frame in (
                    ('set_end_frame', end_frame),
                    ('set_current_frame', start_frame),
                )
            ]
            frame_functions = {
                'set_start_frame': 'SetStartAnimationFrame',
                'set_end_frame': 'SetEndAnimationFrame',
                'set_current_frame': 'MoveAnimationFrame',
            }
            for role, operation in [*operations[:-1], *export_range_operations]:
                self.recording_context.require_frame_binding(
                    operation, expected_function=frame_functions[role]
                )
        else:
            operations = self.adapter.operations(range_plan)
        snapshot = self.session.inspect()
        if snapshot_hash(snapshot.value) != sim["snapshot_sha256"]:
            raise SimulationError("ANIMATION_PLAN_STALE")
        state = self._validate_state(motion, range_plan, snapshot)
        record = {
            "id": self.session.new_id(),
            "status": "ready",
            "range": range_plan,
            "simulation": sim,
            "operations": operations,
            "motion_sha256": motion.source_sha256,
            "rest_pose_sha256": motion.rest_pose_sha256,
            "recording_evidence_id": state.evidence_id,
            "recording_fixture_id": self.adapter.contract.fixture_id,
            "recording_backend": "synchronous_range" if synchronous_range else "recording_mode",
            "resume_supported": False,
        }
        record["recording_continuity_verified"] = continuity
        record["recording_state_scope"] = (
            "synchronous_range" if synchronous_range else "recording_mode"
        )
        if synchronous_range:
            record.update(
                capture_range=capture_range,
                export_range_operations=export_range_operations,
                capture_scope='acquisition_only_not_source_motion_coverage',
            )
        if self.recording_context is not None:
            self.recording_context.bind_plan(
                record["id"],
                range_plan,
                motion,
                requested_solver_steps=simulation_profile.total_steps,
                **({'capture_range': capture_range} if synchronous_range else {}),
            )
            record["source_provenance"] = self.recording_context.source_provenance()
        with self._lock:
            self._plans[record["id"]] = {
                "public": deepcopy(record),
                "avatar": avatar,
                "motion": motion,
                "profile": simulation_profile,
            }
        return deepcopy(record)

    def get(self, plan_id: str) -> dict:
        with self._lock:
            return deepcopy(self._plans[plan_id]["public"])

    def _restore_export_range(self, plan, report, timeout, cancel):
        """One-shot signed setters after stopped observation, before any cache export."""
        context = self.recording_context
        report['export_range_restoration_attempted'] = True
        report['cleanup_required'] = True
        context.require_timeline(plan['capture_range'], stopped=True)
        for role, operation in plan['export_range_operations']:
            if cancel():
                report.update(
                    status='cancelled', reason_code='ANIMATION_CANCELLED_EXPORT_RANGE_PENDING'
                )
                return False
            before = self.session.inspect()
            report['effect_state'] = 'unknown'
            receipt = self.session.call(
                operation,
                timeout=timeout,
                observed_preconditions=(
                    'recording_preconditions_observed',
                    'motion_rest_pose_validated',
                    'owned_fixture_checkpoint',
                ),
            )
            row = {
                'phase': 'restore_export_range',
                'role': role,
                'operation': deepcopy(operation),
                'result': receipt,
            }
            report['lifecycle'].append(row)
            report['effect_state'] = receipt.get('effect_state', 'unknown')
            context.remember_export_frame(
                plan['id'], receipt, operation=operation, before_snapshot=before
            )
            proof = context.range_recording['export_range_restoration']['steps'][-1]
            row.update(
                signed_receipt=deepcopy(proof['signed_receipt']),
                signed_request=deepcopy(proof['signed_request']),
            )
            report['export_range_restoration'] = deepcopy(
                context.range_recording['export_range_restoration']
            )
        report['export_range_restoration'] = context.confirm_export_range(plan['id'])
        report.update(export_range_restored=True, recording_active=False, cleanup_required=False)
        return True

    def record_animation(self, plan_id: str, *, cancel: Callable[[], bool] = lambda: False) -> dict:
        with self._lock:
            stored = self._plans[plan_id]
            if stored["public"]["status"] != "ready":
                raise SimulationError("ANIMATION_PLAN_ALREADY_CLAIMED_NO_RESUME")
            stored["public"]["status"] = "running"
        plan, avatar, motion, profile = (
            stored["public"],
            stored["avatar"],
            stored["motion"],
            stored["profile"],
        )
        synchronous_range = plan.get("recording_backend") == "synchronous_range"
        report = {
            "recording_id": plan_id,
            "status": "blocked",
            "range": deepcopy(plan["range"]),
            "motion_sha256": motion.source_sha256,
            "rest_pose_sha256": motion.rest_pose_sha256,
            "lifecycle": [],
            "recording_active": None,
            "recording_state_scope": (
                "recording_mode"
                if self.recording_context is not None
                else "accepted_start_stop_receipts"
            ),
            "recording_active_scope": "workflow start/stop state; not solver activity",
            "recording_backend": plan.get("recording_backend", "recording_mode"),
            "solver_scope": "synchronous_completion_receipts",
            "recording_start_attempted": False,
            "recording_range_attempted": False,
            "cache_verification": None,
            "completed_steps": 0,
            "effect_state": "none",
            "resume_supported": False,
            "cleanup_required": False,
            "reason_code": None,
        }
        if synchronous_range:
            report.update(
                recording_state_scope="synchronous_range",
                recording_active_scope="observed recording mode before/after synchronous range; no "
                "transient mode assumed",
                solver_scope="bounded_preparation_completion_receipts; range solver continuity "
                "unobserved",
                recording_continuity_verified=False,
                cache_receipt_scope="synchronous_range_request; no separate stop call",
                capture_range=deepcopy(plan['capture_range']),
                capture_scope='acquisition_only_not_source_motion_coverage',
                export_range_restoration_attempted=False,
                export_range_restored=False,
                export_range_restoration=None,
                sample_coverage_state='pending_authored_usd_cache',
            )
        last_result = None
        try:
            with self.session.writer():
                validate_source_files(avatar)
                motion.validate_file()
                if (
                    digest(
                        {
                            "bindings": self.simulation.bindings.bindings,
                            "roles": self.simulation.bindings.roles,
                        }
                    )
                    != plan["simulation"]["bindings_sha256"]
                ):
                    raise SimulationError("ANIMATION_BINDINGS_CHANGED")
                live = self.session.inspect()
                if snapshot_hash(live.value) != plan["simulation"]["snapshot_sha256"]:
                    raise SimulationError("ANIMATION_PLAN_STALE")
                state = self._observe_state(motion, plan["range"], live)
                report["recording_active"] = state.recording
                if self.recording_context is not None:
                    report["source_provenance"] = self.recording_context.source_provenance()
                if state.recording is not False:
                    raise SimulationError("RECORDING_ALREADY_ACTIVE_APPROVAL_REQUIRED")
                validate_arrangement(
                    avatar,
                    self.simulation.arrangement_observer(live),
                    snapshot=live,
                    source=self.session,
                )
                if cancel():
                    report["status"] = "cancelled"
                else:
                    checkpoint = self.session.checkpoint({})
                    report["checkpoint"] = checkpoint
                    if checkpoint.get("valid") is not True:
                        report["effect_state"] = checkpoint.get("effect_state", "unknown")
                        raise SimulationError("CHECKPOINT_INVALID")
                    settings = self.simulation.apply_settings(profile, report)
                    for role, operation in plan["operations"][:-1]:
                        if cancel():
                            report["status"] = "cancelled"
                            break
                        if synchronous_range:
                            state = self._observe_state(
                                motion, plan["range"], self.session.inspect()
                            )
                            report["recording_active"] = state.recording
                            if state.recording is not False:
                                raise SimulationError("RECORDING_ALREADY_ACTIVE_APPROVAL_REQUIRED")
                        # Mark uncertain BEFORE entering the recording start call.
                        if role == "record_start":
                            report["recording_active"] = None
                            report["recording_start_attempted"] = True
                        report["effect_state"] = "unknown"
                        last_result = self._call_lifecycle(
                            operation,
                            timeout=profile.timeout,
                            observed_preconditions=(
                                "recording_preconditions_observed",
                                "motion_rest_pose_validated",
                                "owned_fixture_checkpoint",
                            ),
                        )
                        report["lifecycle"].append({"phase": role, "result": last_result})
                        report["effect_state"] = last_result.get("effect_state", "unknown")
                        if not settled_result(last_result):
                            report["status"] = "recovery_required"
                            break
                        if role == "record_start":
                            if self.recording_context is not None:
                                state = self._observe_state(
                                    motion, plan["range"], self.session.inspect()
                                )
                                report["recording_active"] = state.recording
                                report["recording_start_evidence_id"] = state.evidence_id
                                if state.recording is not True:
                                    raise SimulationError("RECORDING_START_NOT_OBSERVED")
                                self.recording_context.remember_start(plan_id, last_result, state)
                            else:
                                # The original injected observer is a preflight
                                # contract. Its state is not a live post-start
                                # getter; retain the accepted-receipt lifecycle.
                                report["recording_active"] = True
                    else:

                        def preparation_cancel():
                            if cancel():
                                return True
                            # This observation is at each synchronous call boundary;
                            # it makes no claim about mode or solver state inside a call.
                            state = self._observe_state(
                                motion, plan["range"], self.session.inspect()
                            )
                            report["recording_active"] = state.recording
                            if state.recording is not False:
                                raise SimulationError("RECORDING_ALREADY_ACTIVE_APPROVAL_REQUIRED")
                            return False

                        simulation = run_step_chunks(
                            self.session,
                            self.simulation.bindings,
                            profile,
                            plan["simulation"]["chunks"],
                            cancel=preparation_cancel if synchronous_range else cancel,
                            observed_preconditions=(
                                "simulation_preconditions_observed",
                                "recording_preconditions_observed",
                            ),
                        )
                        report["simulation"] = simulation
                        report["completed_steps"] = simulation["completed_steps"]
                        report["status"] = simulation["status"]
                        report["effect_state"] = simulation["effect_state"]
                        report["lifecycle"].append({"phase": "simulation", "report": simulation})
                        if simulation["attempted_chunks"]:
                            last_result = simulation["attempted_chunks"][-1]["result"]
                        if self.recording_context is not None:
                            if synchronous_range and simulation["effect_state"] != "unknown":
                                before_range = self.session.inspect()
                                state = self._observe_state(motion, plan["range"], before_range)
                                report["recording_active"] = state.recording
                                if state.recording is not False:
                                    raise SimulationError(
                                        "RECORDING_ALREADY_ACTIVE_APPROVAL_REQUIRED"
                                    )
                                self.recording_context.remember_simulation(
                                    plan_id, simulation, preparation_state=state
                                )
                                report["preparation_recording_evidence_id"] = state.evidence_id
                            elif not synchronous_range:
                                self.recording_context.remember_simulation(plan_id, simulation)
                        if (
                            simulation['status'] == 'completed'
                            and synchronous_range
                            and not cancel()
                        ):
                            # Recording a source clip is a native frame-range operation,
                            # separate from the explicit preparation solver-step budget.
                            self.recording_context.require_timeline(
                                plan['capture_range'],
                                current_frame=plan['range']['start_frame'],
                                stopped=True,
                            )
                            report.update(
                                effect_state="unknown",
                                recording_active=None,
                                recording_range_attempted=True,
                            )
                            last_result = self.session.call(
                                plan["operations"][-1][1],
                                timeout=profile.timeout,
                                observed_preconditions=('owned_fixture_checkpoint',),
                            )
                            report['native_animation_range'] = last_result
                            report['lifecycle'].append(
                                {'phase': 'record_range', 'result': last_result}
                            )
                            report['effect_state'] = last_result.get('effect_state', 'unknown')
                            if not settled_result(last_result):
                                report.update(
                                    status="recovery_required",
                                    cleanup_required=True,
                                    reason_code=last_result.get("reason_code"),
                                )
                            else:
                                state = self._observe_state(
                                    motion, plan["range"], self.session.inspect()
                                )
                                report["recording_active"] = state.recording
                                report["recording_range_evidence_id"] = state.evidence_id
                                self.recording_context.remember_range(
                                    plan_id,
                                    last_result,
                                    state,
                                    operation=plan["operations"][-1][1],
                                    before_snapshot=before_range,
                                )
                                range_record = self.recording_context.range_recording
                                report["recording_observation"] = deepcopy(
                                    range_record["observation"]
                                )
                                report["signed_recording_receipt"] = deepcopy(
                                    range_record["signed_receipt"]
                                )
                                report["signed_recording_request"] = deepcopy(
                                    range_record["signed_request"]
                                )
                                report["recording_generation_proof_scope"] = range_record[
                                    "generation_proof_scope"
                                ]
                                report["native_recording_verified"] = True
                                report['recording_candidate'] = deepcopy(
                                    range_record['recording_candidate']
                                )
                                publish = getattr(
                                    getattr(self.session, 'bridge', None),
                                    'record_job_progress',
                                    None,
                                )
                                if callable(publish):
                                    publish('recorded_native_range', report)
                                # Keep the authenticated Run request as cache identity;
                                # restoration setter IDs are separate lifecycle evidence.
                                range_request_id = range_record['request_id']
                                if self._restore_export_range(
                                    plan, report, profile.timeout, cancel
                                ):
                                    if cancel():
                                        report['status'] = 'cancelled'
                                    else:
                                        observed = self.cache_observer(plan_id, range_request_id)
                                        report["cache_verification"] = verify_time_samples(
                                            plan["range"],
                                            observed,
                                            source=self.session,
                                            recording_id=plan_id,
                                            stop_request_id=range_request_id,
                                            topology_policy=self.adapter.contract.topology_policy,
                                        )
                                        report['sample_coverage_state'] = (
                                            'verified_authored_usd_cache'
                                        )
                        elif synchronous_range and simulation["status"] == "completed":
                            report["status"] = "cancelled"
                    if report["recording_active"] is True and not synchronous_range:
                        normal = report["status"] == "completed"
                        safe = (
                            last_result is not None
                            and not uncertain_result(last_result)
                            and report["effect_state"] != "unknown"
                            and (normal or self.adapter.contract.safe_stop_on_failure)
                        )
                        if safe:
                            if self.recording_context is not None:
                                state = self._observe_state(
                                    motion, plan["range"], self.session.inspect()
                                )
                                report["recording_active"] = state.recording
                                if state.recording is not True:
                                    raise SimulationError(
                                        "RECORDING_MODE_DISABLED_BEFORE_WORKFLOW_STOP"
                                    )
                                self.recording_context.require_owned_mode(plan_id, state)
                            role, stop = plan["operations"][-1]
                            report.update(recording_active=None, effect_state="unknown")
                            stopped = self._call_lifecycle(
                                stop,
                                timeout=profile.timeout,
                                observed_preconditions=(
                                    "recording_owned_by_workflow",
                                    "safe_recording_stop",
                                    "owned_fixture_checkpoint",
                                ),
                            )
                            report["lifecycle"].append({"phase": role, "result": stopped})
                            if settled_result(stopped):
                                report["effect_state"] = "applied"
                                if self.recording_context is not None:
                                    state = self._observe_state(
                                        motion, plan["range"], self.session.inspect()
                                    )
                                    report["recording_active"] = state.recording
                                    report["recording_stop_evidence_id"] = state.evidence_id
                                    if state.recording is not False:
                                        raise SimulationError("RECORDING_STOP_NOT_OBSERVED")
                                    self.recording_context.remember_stop(plan_id, stopped, state)
                                else:
                                    report["recording_active"] = False
                                observed = self.cache_observer(plan_id, stopped["request_id"])
                                report["cache_verification"] = verify_time_samples(
                                    plan["range"],
                                    observed,
                                    source=self.session,
                                    recording_id=plan_id,
                                    stop_request_id=stopped["request_id"],
                                    topology_policy=self.adapter.contract.topology_policy,
                                    allow_partial=not normal,
                                )
                            else:
                                report.update(
                                    recording_active=None,
                                    status="recovery_required",
                                    effect_state="unknown",
                                )
                        else:
                            report.update(
                                status="recovery_required",
                                cleanup_required=True,
                                reason_code="SAFE_RECORDING_STOP_UNAVAILABLE",
                            )
                    elif report["recording_active"] is None or (
                        synchronous_range and report["recording_active"] is True
                    ):
                        report.update(
                            status="recovery_required",
                            cleanup_required=True,
                            effect_state="unknown",
                        )
                    self.simulation.restore_settings(settings, profile, report)
        except Exception as error:
            report.update(
                status="recovery_required"
                if report["lifecycle"]
                or report["recording_start_attempted"]
                or report["recording_range_attempted"]
                or report["effect_state"] == "unknown"
                else "blocked",
                reason_code=error.reason_code
                if isinstance(error, SimulationError)
                else "ANIMATION_ADAPTER_ERROR",
                cleanup_required=(
                    report["recording_start_attempted"] or report["recording_range_attempted"]
                )
                and (
                    report["recording_active"] is not False
                    or (synchronous_range and not report.get('export_range_restored', False))
                ),
            )
            if getattr(error, "missing_native_surfaces", None):
                report["missing_native_surfaces"] = list(error.missing_native_surfaces)
            if getattr(error, "observation", None) is not None:
                report["recording_observation"] = deepcopy(error.observation)
            if hasattr(error, "cache_export_result"):
                report["cache_export_result"] = error.cache_export_result
                report["cache_export_directory"] = error.cache_export_directory
                report["effect_state"] = error.effect_state
                report["cleanup_required"] = True
        if report["status"] == "completed" and (
            report["recording_active"] is not False
            or not report["cache_verification"]
            or not report["cache_verification"]["complete"]
        ):
            report.update(status="recovery_required", reason_code="RECORDED_CACHE_NOT_VERIFIED")
        report["recording_mode"] = report["recording_active"]
        with self._lock:
            stored["public"].update(status=report["status"], report=deepcopy(report))
        return report

    def export(self, plan_id: str, *, profile: Any, allow_partial: bool = False) -> dict:
        if (
            self.exporter is None
            or self.export_operation_factory is None
            or self.export_cache_reader is None
        ):
            raise SimulationError("SHARED_ANIMATION_EXPORT_ADAPTER_REQUIRED")
        record = self.get(plan_id).get("report")
        if record is None:
            raise SimulationError("ANIMATION_NOT_RECORDED")
        if not record.get("cache_verification"):
            raise SimulationError("VERIFIED_STOPPED_CACHE_REQUIRED")
        with self.session.writer():
            verification = record["cache_verification"]
            fresh = self.cache_observer(plan_id, verification["stop_request_id"])
            verify_time_samples(
                record["range"],
                fresh,
                source=self.session,
                recording_id=plan_id,
                stop_request_id=verification["stop_request_id"],
                topology_policy=self.adapter.contract.topology_policy,
                allow_partial=not verification["complete"],
            )
            if fresh.cache_sha256 != verification["cache_sha256"]:
                raise SimulationError("RECORDING_CACHE_CHANGED")
            return export_animation_bundle(
                record,
                exporter=self.exporter,
                profile=profile,
                operation_factory=self.export_operation_factory,
                cache_reader=self.export_cache_reader,
                topology_policy=self.adapter.contract.topology_policy,
                allow_partial=allow_partial,
            )


def record_animation(
    runner: AnimationRunner, plan_id: str, *, cancel: Callable[[], bool] = lambda: False
) -> dict:
    return runner.record_animation(plan_id, cancel=cancel)
