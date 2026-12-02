"""Time ranges, source identities and actual cache inspection for recording adapters."""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from ..presets.simulation_profiles import SimulationError
from ..shared.bootstrap import file_digest
from ..shared.codec import digest
from ..shared.protocol import sha256
from .simulation import NativeBindingMap


def compile_animation_range(
    start_frame: int,
    end_frame: int,
    *,
    fps: int | float | str,
    sample_every_frames: int = 1,
    max_samples: int = 100_000,
) -> dict:
    if (
        type(start_frame) is not int
        or type(end_frame) is not int
        or start_frame < 0
        or end_frame < start_frame
        or end_frame > 10_000_000
    ):
        raise SimulationError("ANIMATION_RANGE_INVALID")
    if type(fps) not in (int, float, str):
        raise SimulationError("ANIMATION_FPS_INVALID")
    try:
        rate = Fraction(str(fps))
    except (ValueError, ZeroDivisionError):
        raise SimulationError("ANIMATION_FPS_INVALID") from None
    if rate <= 0 or rate > 1000:
        raise SimulationError("ANIMATION_FPS_INVALID")
    if type(sample_every_frames) is not int or sample_every_frames <= 0:
        raise SimulationError("ANIMATION_SAMPLING_INVALID")
    if (end_frame - start_frame) % sample_every_frames:
        raise SimulationError("ANIMATION_END_NOT_ON_SAMPLE_GRID")
    count = (end_frame - start_frame) // sample_every_frames + 1
    if type(max_samples) is not int or not 1 <= count <= max_samples <= 100_000:
        raise SimulationError("ANIMATION_SAMPLE_BUDGET_EXCEEDED")
    frames = list(range(start_frame, end_frame + 1, sample_every_frames))
    return {
        "start_frame": start_frame,
        "end_frame": end_frame,
        "fps_numerator": rate.numerator,
        "fps_denominator": rate.denominator,
        "sample_every_frames": sample_every_frames,
        "expected_sample_count": count,
        "frames": frames,
        "time_samples_seconds": [float(Fraction(frame) / rate) for frame in frames],
        "timecode_origin": "frame_zero",
        "solver_steps_inferred": False,
    }


@dataclass(frozen=True)
class MotionSource:
    path: str
    source_sha256: str
    rest_pose_sha256: str
    authorized_local_source: bool

    def __post_init__(self):
        sha256(self.source_sha256)
        sha256(self.rest_pose_sha256)
        if not Path(self.path).is_absolute() or self.authorized_local_source is not True:
            raise SimulationError("AUTHORIZED_LOCAL_MOTION_REQUIRED")

    def validate_file(self):
        path = Path(self.path)
        if (
            not path.is_file()
            or path.stat().st_size == 0
            or file_digest(path) != self.source_sha256
        ):
            raise SimulationError("MOTION_SOURCE_CHANGED")


@dataclass(frozen=True)
class RecordingState:
    """Trusted host observer; no guessed native recording-status property names."""

    source: object
    snapshot_sha256: str
    motion_sha256: str
    rest_pose_sha256: str
    recording: bool | None
    fps_numerator: int
    fps_denominator: int
    sample_every_frames: int
    evidence_id: str


@dataclass(frozen=True)
class RecordingContract:
    runtime_fingerprint: str
    fixture_id: str
    safe_stop_on_failure: bool
    continuous_chunks_verified: bool = False
    topology_policy: str = "fixed"
    continuity_scope_sha256: str | None = None

    def __post_init__(self):
        if (
            not self.runtime_fingerprint
            or not self.fixture_id
            or self.topology_policy not in {"fixed", "varying"}
        ):
            raise SimulationError("RECORDING_CONTRACT_REQUIRED")
        if (
            type(self.safe_stop_on_failure) is not bool
            or type(self.continuous_chunks_verified) is not bool
        ):
            raise SimulationError("RECORDING_CONTRACT_INVALID")
        if self.continuity_scope_sha256 is not None:
            sha256(self.continuity_scope_sha256)


def recording_scope_sha256(range_plan: dict, motion: MotionSource, simulation_profile) -> str:
    return digest(
        {
            "range": range_plan,
            "motion_sha256": motion.source_sha256,
            "rest_pose_sha256": motion.rest_pose_sha256,
            "simulation_profile_sha256": simulation_profile.sha256,
        }
    )


@dataclass(frozen=True)
class CacheObservation:
    """Produced by a version-specific cache reader, never inferred from file presence."""

    source: object
    recording_id: str
    stop_request_id: str
    evidence_id: str
    time_samples_seconds: tuple[float, ...]
    topology_hashes: tuple[str, ...]
    cache_sha256: str
    recorded_frame_count: int


def verify_time_samples(
    range_plan: dict,
    observation: CacheObservation,
    *,
    source: object,
    recording_id: str,
    stop_request_id: str,
    topology_policy: str,
    tolerance_seconds: float = 1e-6,
    allow_partial: bool = False,
) -> dict:
    if (
        not isinstance(observation, CacheObservation)
        or observation.source is not source
        or observation.recording_id != recording_id
        or observation.stop_request_id != stop_request_id
        or not observation.evidence_id
    ):
        raise SimulationError("CACHE_OBSERVATION_STALE")
    sha256(observation.cache_sha256)
    actual = observation.time_samples_seconds
    if (
        type(observation.recorded_frame_count) is not int
        or observation.recorded_frame_count != len(actual)
        or len(observation.topology_hashes) != len(actual)
    ):
        raise SimulationError("CACHE_METADATA_COUNT_MISMATCH")
    for value in observation.topology_hashes:
        sha256(value)
    if topology_policy == "fixed":
        if len(set(observation.topology_hashes)) != 1:
            raise SimulationError("CACHE_TOPOLOGY_CHANGED")
    elif topology_policy != "varying":
        raise SimulationError("CACHE_TOPOLOGY_POLICY_REQUIRED")
    coverage = inspect_sample_schedule(
        range_plan, actual, tolerance_seconds=tolerance_seconds, allow_partial=allow_partial
    )
    return {
        **coverage,
        "topology_policy": topology_policy,
        "cache_sha256": observation.cache_sha256,
        "evidence_id": observation.evidence_id,
        "recording_id": recording_id,
        "stop_request_id": stop_request_id,
        "consumer_verified": False,
    }


def inspect_sample_schedule(range_plan, actual, *, tolerance_seconds=1e-6, allow_partial=False):
    """Compare authored times with every requested sample and recognize a contiguous prefix."""
    if (
        type(tolerance_seconds) not in (int, float)
        or not math.isfinite(tolerance_seconds)
        or tolerance_seconds < 0
    ):
        raise SimulationError("CACHE_TOLERANCE_INVALID")
    expected = range_plan["time_samples_seconds"]
    if len(expected) > 1 and tolerance_seconds >= (expected[1] - expected[0]) / 2:
        raise SimulationError("CACHE_TOLERANCE_HIDES_GAPS")
    if not actual or len(actual) > len(expected):
        raise SimulationError("CACHE_SAMPLE_COUNT_INVALID")
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in actual):
        raise SimulationError("CACHE_TIME_NONFINITE")
    if any(right <= left for left, right in zip(actual, actual[1:], strict=False)):
        raise SimulationError("CACHE_TIME_ORDER_INVALID")
    mismatches = [
        index
        for index, value in enumerate(actual)
        if abs(value - expected[index]) > tolerance_seconds
    ]
    if mismatches:
        raise SimulationError("CACHE_GAP_OR_RANGE_MISMATCH")
    complete = len(actual) == len(expected)
    if not complete and not allow_partial:
        raise SimulationError("CACHE_PARTIAL")
    return {
        "complete": complete,
        "scope": "complete" if complete else "partial_prefix",
        "recorded_sample_count": len(actual),
        "expected_sample_count": len(expected),
        "first_sample_seconds": actual[0],
        "last_sample_seconds": actual[-1],
        "gaps": [],
    }


class AnimationAdapter:
    """Role names are internal; native names and constants come only from the map."""

    def __init__(self, bindings: NativeBindingMap, contract: RecordingContract):
        self.bindings, self.contract = bindings, contract
        if contract.runtime_fingerprint != bindings.runtime_fingerprint:
            raise SimulationError("RECORDING_CONTRACT_STALE")

    def operations(self, range_plan: dict) -> list[tuple[str, dict]]:
        roles = [
            ("set_start_frame", {"frame": float(range_plan["start_frame"])}),
            ("set_end_frame", {"frame": float(range_plan["end_frame"])}),
            ("set_current_frame", {"frame": float(range_plan["start_frame"])}),
            ("record_start", {}),
            ("record_stop", {}),
        ]
        return [(role, self.bindings.operation(role, values)) for role, values in roles]


class AnimationCacheInspector:
    """Compose real format structure and measured time samples BEFORE publication."""

    def __init__(
        self,
        base_inspector,
        cache_reader,
        *,
        record: dict,
        source: object,
        topology_policy: str,
        allow_partial: bool,
    ):
        self.base_inspector, self.cache_reader = base_inspector, cache_reader
        self.record, self.source = record, source
        self.topology_policy, self.allow_partial = topology_policy, allow_partial

    def __call__(self, path, limits):
        from ..artifacts.formats import FormatInspection

        structure = self.base_inspector(path, limits)
        if not isinstance(structure, FormatInspection) or structure.structure != "passed":
            return structure
        recorded = self.record["cache_verification"]
        observed = self.cache_reader(path, self.record["recording_id"], recorded["stop_request_id"])
        if observed.cache_sha256 != file_digest(path):
            raise SimulationError("EXPORTED_CACHE_HASH_MISMATCH")
        verification = verify_time_samples(
            self.record["range"],
            observed,
            source=self.source,
            recording_id=self.record["recording_id"],
            stop_request_id=recorded["stop_request_id"],
            topology_policy=self.topology_policy,
            allow_partial=self.allow_partial,
        )
        if (
            verification["recorded_sample_count"] != recorded["recorded_sample_count"]
            or verification["scope"] != recorded["scope"]
        ):
            raise SimulationError("EXPORTED_CACHE_SCOPE_MISMATCH")
        return FormatInspection(
            structure.structure,
            structure.references,
            structure.reference_state,
            {**structure.details, "animation": verification},
            structure.reason_code,
        )
