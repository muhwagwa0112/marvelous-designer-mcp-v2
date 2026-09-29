"""WP11/WP13 synthetic tests; no real native API, UI, installation or hardware use."""

from __future__ import annotations

import hashlib
from contextlib import nullcontext
from dataclasses import replace
from uuid import uuid4

import pytest

from marvd_mcp.adapters.animation import (
    AnimationAdapter,
    CacheObservation,
    MotionSource,
    RecordingContract,
    RecordingState,
    compile_animation_range,
    recording_scope_sha256,
    verify_time_samples,
)
from marvd_mcp.adapters.avatar import ArrangementObservation, AvatarSource
from marvd_mcp.adapters.simulation import NativeBindingMap
from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.presets.simulation_profiles import (
    ContinuityEvidence,
    RuntimeSimulationMapping,
    SimulationError,
    SimulationProfile,
)
from marvd_mcp.scene.snapshots import ObservedSnapshot, snapshot_hash
from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.workflows.animation import AnimationRunner, export_animation_bundle
from marvd_mcp.workflows.simulation import SimulationRunner, prepare_simulation


def binding_map():
    functions = {
        "Simulate": "Simulate (_steps: int) -> bool",
        "SetStartAnimationFrame": "SetStartAnimationFrame (_frame: double) -> None",
        "SetEndAnimationFrame": "SetEndAnimationFrame (_frame: double) -> None",
        "SetCurrentAnimationFrame": "SetCurrentAnimationFrame (_frame: double) -> None",
        "SetAnimationRecording": "SetAnimationRecording (_bStart: bool) -> None",
    }
    manifest = {
        "modules": {
            "utility_api": {
                "functions": [
                    {"name": name, "signatures": [signature]}
                    for name, signature in functions.items()
                ]
            }
        }
    }
    runtime = {
        **manifest,
        "md_build": "synthetic",
        "python_abi": "synthetic",
        "plugin_hash": "a" * 64,
        "option_types": [],
    }
    fingerprint = runtime_fingerprint(runtime)
    bindings = {}
    for name, signature in functions.items():
        bindings["api.utility_api." + name] = {
            "kind": "api",
            "module": "utility_api",
            "function": name,
            "workflow": None,
            "signature": signature,
            "runtime_fingerprint": fingerprint,
            "effects": ["scene_write"],
            "return_rule": "BooleanSuccess" if name == "Simulate" else "VoidReadback",
            "contract_sha256": digest(signature),
        }
    bindings["api.utility_api.Simulate"].update(
        postcondition_adapter="fixed_steps_completed", max_call_steps=100
    )
    roles = {
        "simulate": {
            "capability_id": "api.utility_api.Simulate",
            "parameters": {"steps": "_steps"},
            "constants": {},
        },
    }
    for role, function in (
        ("set_start_frame", "SetStartAnimationFrame"),
        ("set_end_frame", "SetEndAnimationFrame"),
        ("set_current_frame", "SetCurrentAnimationFrame"),
    ):
        roles[role] = {
            "capability_id": "api.utility_api." + function,
            "parameters": {"frame": "_frame"},
            "constants": {},
        }
    for role, start in (("record_start", True), ("record_stop", False)):
        roles[role] = {
            "capability_id": "api.utility_api.SetAnimationRecording",
            "parameters": {},
            "constants": {"_bStart": start},
        }
    return NativeBindingMap(manifest, runtime, bindings, roles)


class ScriptedSession:
    evidence_origin = "synthetic"

    def __init__(self):
        self.calls = []
        self.simulation_calls = []
        self.fail_chunk = None
        self.timeout_chunk = None
        self.scene = {
            "document_id": str(uuid4()),
            "topology_epoch": 0,
            "patterns": [
                {
                    "ref": "pattern-a",
                    "index": 0,
                    "name": "a",
                    "topology_epoch": 0,
                    "resolution": "resolved",
                }
            ],
        }
        self.checkpoints = 0

    def new_id(self):
        return str(uuid4())

    def inspect(self):
        return ObservedSnapshot(self.scene.copy(), self)

    def writer(self):
        return nullcontext()

    def checkpoint(self, record):
        self.checkpoints += 1
        return {"valid": True, "effect_state": "applied", "evidence_origin": "synthetic"}

    def call(self, operation, *, timeout, observed_preconditions):
        self.calls.append(operation)
        request_id = self.new_id()
        value = None
        failed = uncertain = False
        if operation["function"] == "Simulate":
            steps = operation["kwargs"]["_steps"]
            self.simulation_calls.append(steps)
            failed = len(self.simulation_calls) == self.fail_chunk
            uncertain = len(self.simulation_calls) == self.timeout_chunk
            value = {
                "native_return": not failed,
                "postcondition": {
                    "adapter": "fixed_steps_completed",
                    "completed_steps": 0 if failed else steps,
                    "observation_level": "native_completion_contract",
                    "convergence": None,
                    "quality_observed": False,
                },
            }
        return {
            "request_id": request_id,
            "transport_state": "uncertain" if uncertain else "responded",
            "api_outcome": "unknown" if uncertain else "failed" if failed else "success",
            "postcondition_state": "failed" if failed else "passed",
            "effect_state": "unknown" if uncertain else "none" if failed else "applied",
            "native_started": True,
            "reason_code": "SCRIPTED_FAILURE" if failed else None,
            "result": NativeCodec().encode(value),
            "artifacts": [],
            "evidence_origin": "synthetic",
        }


@pytest.fixture
def environment(tmp_path):
    path = tmp_path / "avatar.avt"
    path.write_bytes(b"synthetic avatar source")
    pose_hash = "b" * 64
    avatar = AvatarSource(
        str(path), hashlib.sha256(path.read_bytes()).hexdigest(), "cm", 1.0, pose_hash
    )
    session = ScriptedSession()
    bindings = binding_map()
    runtime = RuntimeSimulationMapping(
        bindings.runtime_fingerprint, "current", "synthetic-settings-observation"
    )

    def arrangement(snapshot):
        return ArrangementObservation(
            session,
            snapshot_hash(snapshot.value),
            avatar.source_sha256,
            pose_hash,
            "cm",
            1.0,
            ("pattern-a",),
            True,
            True,
            False,
            "synthetic-placement",
        )

    return session, bindings, runtime, avatar, arrangement


def make_runner(environment, profile, *, verified=True):
    session, bindings, runtime, avatar, arrangement = environment
    continuity = ContinuityEvidence(
        bindings.runtime_fingerprint,
        profile.sha256,
        avatar.source_sha256,
        avatar.pose_sha256,
        "synthetic-continuity-fixture",
        verified,
        verified,
    )
    return SimulationRunner(
        session, bindings, runtime, arrangement_observer=arrangement, continuity=continuity
    )


def profile(**changes):
    return replace(
        SimulationProfile("preview-fixture", "preview", "fixed_steps", 6, 2, 6, 2), **changes
    )


def test_unverified_continuity_uses_one_bounded_call_or_blocks(environment):
    session, bindings, runtime, avatar, _ = environment
    intent = prepare_simulation(profile(), avatar, runtime=runtime, bindings=bindings)
    assert intent["chunks"] == [6]
    with pytest.raises(SimulationError, match="SINGLE_CALL_BUDGET"):
        prepare_simulation(profile(total_steps=7), avatar, runtime=runtime, bindings=bindings)
    assert session.calls == []


def test_ac071_only_completed_chunks_are_counted(environment):
    session, _, _, avatar, _ = environment
    runner = make_runner(environment, profile())
    plan = runner.prepare(profile(), avatar)
    session.fail_chunk = 2
    result = runner.run(plan["id"])
    assert session.simulation_calls == [2, 2]
    assert result["completed_steps"] == 2 and result["completed_chunks"] == [2]
    assert result["status"] == "failed" and result["effect_state"] == "partial"
    with pytest.raises(SimulationError, match="ALREADY_CLAIMED"):
        runner.run(plan["id"])


def test_ac072_cancel_at_boundary_prevents_next_native_call(environment):
    session, _, _, avatar, _ = environment
    runner = make_runner(environment, profile())
    plan = runner.prepare(profile(), avatar)
    result = runner.run(plan["id"], cancel=lambda: len(session.simulation_calls) == 1)
    assert result["status"] == "cancelled" and result["completed_steps"] == 2
    assert session.simulation_calls == [2]


def test_unknown_native_does_not_become_completed_steps(environment):
    session, _, _, avatar, _ = environment
    session.timeout_chunk = 1
    runner = make_runner(environment, profile())
    result = runner.run(runner.prepare(profile(), avatar)["id"])
    assert result["completed_steps"] == 0 and result["native_inflight"] is None
    assert result["native_inflight_possible"] is True
    assert result["effect_state"] == "unknown" and len(session.simulation_calls) == 1


def test_ac070_unplaced_or_wrong_scale_never_reaches_simulation(environment):
    session, bindings, runtime, avatar, observe = environment
    for delta in ({"all_at_origin": True}, {"overlaps_clear": None}, {"scale": 100}):
        runner = SimulationRunner(
            session,
            bindings,
            runtime,
            arrangement_observer=lambda snapshot, change=delta: replace(
                observe(snapshot), **change
            ),
        )
        with pytest.raises(SimulationError):
            runner.prepare(profile(), avatar)
    assert session.calls == [] and session.checkpoints == 0


def test_ac074_no_geometry_means_no_convergence_claim(environment):
    _, _, _, avatar, _ = environment
    selected = profile(
        mode="observed_settling",
        settling_metric="max_vertex_displacement_m",
        settling_threshold_m=0.001,
    )
    runner = make_runner(environment, selected)
    result = runner.run(runner.prepare(selected, avatar)["id"])
    assert result["settled"] is None and result["settling_state"] == "not_observed"
    assert result["status"] == "budget_exhausted" and result["completed_steps"] == 6


def test_requested_gpu_needs_runtime_observation(environment):
    _, bindings, runtime, avatar, _ = environment
    with pytest.raises(SimulationError, match="HARDWARE_UNOBSERVED"):
        prepare_simulation(profile(backend="gpu"), avatar, runtime=runtime, bindings=bindings)


@pytest.mark.parametrize(
    "start,end,fps,stride",
    [(-1, 2, 24, 1), (4, 2, 24, 1), (0, 2, 0, 1), (0, 3, 24, 2), (0, 2, True, 1)],
)
def test_ac080_invalid_range_or_sampling_rejected(start, end, fps, stride):
    with pytest.raises(SimulationError):
        compile_animation_range(start, end, fps=fps, sample_every_frames=stride)


def test_fractional_fps_does_not_infer_solver_time_step():
    plan = compile_animation_range(30, 32, fps="30000/1001")
    assert plan["time_samples_seconds"][0] == pytest.approx(1.001)
    assert plan["solver_steps_inferred"] is False


def test_ac083_time_gaps_and_unapproved_partial_cache(environment):
    session = environment[0]
    plan = compile_animation_range(0, 2, fps=24)
    observed = CacheObservation(
        session, "record", "stop", "synthetic-cache", (0, 2 / 24), ("c" * 64,) * 2, "d" * 64, 2
    )
    kwargs = dict(
        source=session, recording_id="record", stop_request_id="stop", topology_policy="fixed"
    )
    with pytest.raises(SimulationError, match="GAP"):
        verify_time_samples(plan, observed, allow_partial=True, **kwargs)
    prefix = replace(observed, time_samples_seconds=(0, 1 / 24))
    with pytest.raises(SimulationError, match="PARTIAL"):
        verify_time_samples(plan, prefix, **kwargs)
    result = verify_time_samples(plan, prefix, allow_partial=True, **kwargs)
    assert result["scope"] == "partial_prefix" and result["complete"] is False


def animation_runner(environment, tmp_path, *, partial=False):
    session, bindings, _, avatar, _ = environment
    simulation = make_runner(environment, profile())
    motion_path = tmp_path / "motion.bin"
    motion_path.write_bytes(b"synthetic authorized motion")
    motion = MotionSource(
        str(motion_path),
        hashlib.sha256(motion_path.read_bytes()).hexdigest(),
        avatar.pose_sha256,
        True,
    )
    contract = RecordingContract(
        bindings.runtime_fingerprint,
        "synthetic-recording-fixture",
        True,
        True,
        continuity_scope_sha256=recording_scope_sha256(
            compile_animation_range(0, 2, fps=24), motion, profile()
        ),
    )

    def recording(snapshot):
        return RecordingState(
            session,
            snapshot_hash(snapshot.value),
            motion.source_sha256,
            motion.rest_pose_sha256,
            False,
            24,
            1,
            1,
            "synthetic-recording-observation",
        )

    def cache(record_id, stop_id):
        times = (0, 1 / 24) if partial else (0, 1 / 24, 2 / 24)
        return CacheObservation(
            session,
            record_id,
            stop_id,
            "synthetic-cache",
            times,
            ("c" * 64,) * len(times),
            "d" * 64,
            len(times),
        )

    runner = AnimationRunner(
        session,
        simulation,
        AnimationAdapter(bindings, contract),
        recording_observer=recording,
        cache_observer=cache,
    )
    plan = runner.prepare(
        avatar=avatar,
        motion=motion,
        simulation_profile=profile(),
        start_frame=0,
        end_frame=2,
        fps=24,
    )
    return runner, plan


def test_ac081_recording_lifecycle_and_actual_samples(environment, tmp_path):
    session = environment[0]
    runner, plan = animation_runner(environment, tmp_path)
    result = runner.record_animation(plan["id"])
    assert result["status"] == "completed"
    assert [item["phase"] for item in result["lifecycle"]] == [
        "set_start_frame",
        "set_end_frame",
        "set_current_frame",
        "record_start",
        "simulation",
        "record_stop",
    ]
    assert result["cache_verification"]["recorded_sample_count"] == 3
    assert session.calls[-1]["kwargs"] == {"_bStart": False}
    with pytest.raises(SimulationError, match="NO_RESUME"):
        runner.record_animation(plan["id"])


def test_ac082_cancel_keeps_partial_cache_scope(environment, tmp_path):
    session = environment[0]
    runner, plan = animation_runner(environment, tmp_path, partial=True)
    result = runner.record_animation(plan["id"], cancel=lambda: len(session.simulation_calls) >= 1)
    assert result["status"] == "cancelled" and result["recording_active"] is False
    assert (
        result["completed_steps"] == 2 and result["cache_verification"]["scope"] == "partial_prefix"
    )
    assert len(session.simulation_calls) == 1


def test_unknown_simulation_does_not_attempt_record_stop(environment, tmp_path):
    session = environment[0]
    runner, plan = animation_runner(environment, tmp_path)
    session.timeout_chunk = 1
    result = runner.record_animation(plan["id"])
    assert result["status"] == "recovery_required" and result["cleanup_required"] is True
    assert not any(
        call["function"] == "SetAnimationRecording" and call["kwargs"] == {"_bStart": False}
        for call in session.calls
    )


def test_injected_export_uses_shared_bundle_pipeline_and_preserves_partial_scope():
    calls = []

    class SharedExporter:
        session = object()
        inspectors = {"abc": lambda path, limits: None}

        def run_bundle(self, **kwargs):
            calls.append(kwargs)
            return {"complete": True, "status": "completed"}

    record = {
        "recording_id": "record",
        "recording_active": False,
        "range": {},
        "motion_sha256": "a" * 64,
        "rest_pose_sha256": "b" * 64,
        "cache_verification": {"complete": False, "scope": "partial_prefix"},
    }
    profile_value = {
        "filename": "cloth.abc",
        "format": "abc",
        "expected_files": ["cloth.abc"],
        "required_level": "structure",
    }
    result = export_animation_bundle(
        record,
        exporter=SharedExporter(),
        profile=profile_value,
        operation_factory=lambda path, metadata: {},
        cache_reader=lambda *args: None,
        topology_policy="fixed",
        allow_partial=True,
    )
    assert len(calls) == 1 and calls[0]["metadata"]["animation"]["scope"] == "partial_prefix"
    assert result["animation_complete"] is False
