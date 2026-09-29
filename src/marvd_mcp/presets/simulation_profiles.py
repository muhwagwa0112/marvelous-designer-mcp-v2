"""Simulation intent and measured runtime mappings. No native enum defaults."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from ..shared.codec import canonical_bytes, digest, loads


class SimulationError(ValueError):
    def __init__(self, reason_code: str):
        self.reason_code = reason_code
        super().__init__(reason_code)


def positive_integer(value, reason="STEP_COUNT_INVALID") -> int:
    if type(value) is not int or value <= 0:
        raise SimulationError(reason)
    return value


@dataclass(frozen=True)
class SimulationProfile:
    id: str
    purpose: str
    mode: str
    total_steps: int
    chunk_steps: int
    max_call_steps: int
    timeout: float
    backend: str = "current"
    settling_metric: str | None = None
    settling_threshold_m: float | None = None
    consecutive_samples: int = 2

    def __post_init__(self):
        if not self.id or self.purpose not in {"preview", "refine"}:
            raise SimulationError("SIMULATION_PROFILE_INVALID")
        if self.mode not in {"fixed_steps", "observed_settling"}:
            raise SimulationError("SIMULATION_MODE_INVALID")
        for value in (
            self.total_steps,
            self.chunk_steps,
            self.max_call_steps,
            self.consecutive_samples,
        ):
            positive_integer(value)
        if self.total_steps > 1_000_000 or self.chunk_steps > self.max_call_steps:
            raise SimulationError("SIMULATION_BUDGET_INVALID")
        if (
            type(self.timeout) not in (float, int)
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise SimulationError("SIMULATION_TIMEOUT_INVALID")
        if self.backend not in {"current", "cpu", "gpu"}:
            raise SimulationError("SIMULATION_BACKEND_INVALID")
        if self.mode == "observed_settling":
            if self.settling_metric not in {
                "max_vertex_displacement_m",
                "rms_vertex_displacement_m",
            }:
                raise SimulationError("SETTLING_METRIC_REQUIRED")
            threshold = self.settling_threshold_m
            if type(threshold) not in (int, float) or not math.isfinite(threshold) or threshold < 0:
                raise SimulationError("SETTLING_THRESHOLD_INVALID")
        elif self.settling_metric is not None or self.settling_threshold_m is not None:
            raise SimulationError("FIXED_STEPS_HAS_NO_SETTLING_TARGET")

    @property
    def sha256(self) -> str:
        return digest(asdict(self))


@dataclass(frozen=True)
class RuntimeSimulationMapping:
    """Trusted host configuration, not a tool argument's claim of hardware support.

    settings = ({role: 'set_quality', values: {quality: measured_enum, ...}}, ...).
    NativeBindingMap supplies documented parameter names and reviewed signatures.
    An empty mapping retains the observed current solver configuration.
    """

    runtime_fingerprint: str
    backend: str
    evidence_id: str
    settings: tuple[dict, ...] = ()
    hardware_observed: bool = False

    def __post_init__(self):
        if (
            not self.runtime_fingerprint
            or not self.evidence_id
            or self.backend not in {"current", "cpu", "gpu"}
        ):
            raise SimulationError("RUNTIME_MAPPING_REQUIRED")
        if type(self.hardware_observed) is not bool:
            raise SimulationError("HARDWARE_OBSERVATION_INVALID")
        settings = loads(canonical_bytes(list(self.settings)))
        if any(
            set(item) != {"role", "values"}
            or type(item["role"]) is not str
            or type(item["values"]) is not dict
            for item in settings
        ):
            raise SimulationError("SETTING_MAPPING_INVALID")
        if len({item["role"] for item in settings}) != len(settings):
            raise SimulationError("DUPLICATE_SETTING_ROLE")
        object.__setattr__(self, "settings", tuple(settings))


@dataclass(frozen=True)
class ContinuityEvidence:
    runtime_fingerprint: str
    profile_sha256: str
    avatar_sha256: str
    pose_sha256: str
    fixture_id: str
    solver_state_preserved: bool
    verified: bool

    def permits(self, profile: SimulationProfile, runtime: str, avatar: str, pose: str) -> bool:
        return (
            self.verified is True
            and self.solver_state_preserved is True
            and bool(self.fixture_id)
            and self.runtime_fingerprint == runtime
            and self.profile_sha256 == profile.sha256
            and self.avatar_sha256 == avatar
            and self.pose_sha256 == pose
        )


def plan_chunks(profile: SimulationProfile, *, continuity_verified: bool) -> tuple[int, ...]:
    if not continuity_verified:
        if profile.total_steps > profile.max_call_steps:
            raise SimulationError("CONTINUITY_UNVERIFIED_SINGLE_CALL_BUDGET_EXCEEDED")
        return (profile.total_steps,)
    full, remainder = divmod(profile.total_steps, profile.chunk_steps)
    if full + bool(remainder) > 10_000:
        raise SimulationError("CHUNK_COUNT_EXCEEDED")
    return (profile.chunk_steps,) * full + ((remainder,) if remainder else ())
