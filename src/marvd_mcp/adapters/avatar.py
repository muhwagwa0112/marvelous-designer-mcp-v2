"""Avatar identity and initial placement, separate from pattern creation/solver calls."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..presets.simulation_profiles import SimulationError
from ..scene.snapshots import ObservedSnapshot, resolve_ref, snapshot_hash
from ..shared.bootstrap import file_digest
from ..shared.protocol import sha256
from .simulation import NativeBindingMap, settled_result

METERS_PER_UNIT = {"m": 1.0, "cm": 0.01, "mm": 0.001, "in": 0.0254}


@dataclass(frozen=True)
class AvatarSource:
    path: str
    source_sha256: str
    unit: str
    scale: float
    pose_sha256: str
    pose_path: str | None = None

    def __post_init__(self):
        sha256(self.source_sha256)
        sha256(self.pose_sha256)
        if not Path(self.path).is_absolute() or (
            self.pose_path is not None and not Path(self.pose_path).is_absolute()
        ):
            raise SimulationError("AVATAR_SOURCE_ABSOLUTE_PATH_REQUIRED")
        if self.unit not in METERS_PER_UNIT:
            raise SimulationError("AVATAR_UNIT_UNRESOLVED")
        if type(self.scale) not in (int, float) or not math.isfinite(self.scale) or self.scale <= 0:
            raise SimulationError("AVATAR_SCALE_INVALID")


def validate_source_files(avatar: AvatarSource) -> None:
    for filename, expected in (
        (avatar.path, avatar.source_sha256),
        (avatar.pose_path, avatar.pose_sha256),
    ):
        if filename is not None:
            path = Path(filename)
            if not path.is_file() or path.stat().st_size == 0 or file_digest(path) != expected:
                raise SimulationError("AVATAR_SOURCE_OR_POSE_CHANGED")


@dataclass(frozen=True)
class ArrangementObservation:
    source: object
    snapshot_sha256: str
    avatar_sha256: str
    pose_sha256: str
    unit: str
    scale: float
    pattern_refs: tuple[str, ...]
    placed_3d: bool
    overlaps_clear: bool | None
    all_at_origin: bool | None
    evidence_id: str
    arrangement_points: tuple[int, ...] = ()


def validate_arrangement(
    avatar: AvatarSource,
    observed: ArrangementObservation,
    *,
    snapshot: ObservedSnapshot,
    source: object,
) -> dict:
    if (
        not isinstance(snapshot, ObservedSnapshot)
        or snapshot.source is not source
        or not isinstance(observed, ArrangementObservation)
        or observed.source is not source
    ):
        raise SimulationError("LIVE_ARRANGEMENT_OBSERVATION_REQUIRED")
    if not observed.evidence_id or observed.snapshot_sha256 != snapshot_hash(snapshot.value):
        raise SimulationError("ARRANGEMENT_OBSERVATION_STALE")
    if (
        observed.avatar_sha256 != avatar.source_sha256
        or observed.pose_sha256 != avatar.pose_sha256
        or observed.unit != avatar.unit
        or observed.scale != avatar.scale
    ):
        raise SimulationError("AVATAR_UNIT_SCALE_POSE_MISMATCH")
    refs = tuple(row["ref"] for row in snapshot.value.get("patterns", []))
    if (
        not refs
        or len(set(observed.pattern_refs)) != len(observed.pattern_refs)
        or set(refs) != set(observed.pattern_refs)
    ):
        raise SimulationError("ARRANGEMENT_PATTERN_COVERAGE_MISMATCH")
    for ref in refs:
        resolve_ref(snapshot.value, ref)
    if (
        observed.placed_3d is not True
        or observed.all_at_origin is not False
        or observed.overlaps_clear is not True
    ):
        raise SimulationError("INITIAL_PLACEMENT_UNVERIFIED")
    return {
        "ready": True,
        "avatar_sha256": avatar.source_sha256,
        "pose_sha256": avatar.pose_sha256,
        "unit": avatar.unit,
        "scale": avatar.scale,
        "evidence_id": observed.evidence_id,
        "pattern_count": len(refs),
        "fitting_verified": False,
    }


class AvatarAdapter:
    def __init__(
        self,
        session: Any,
        bindings: NativeBindingMap,
        observe: Callable[[ObservedSnapshot], ArrangementObservation],
    ):
        self.session, self.bindings, self.observe = session, bindings, observe

    def import_avatar(self, avatar: AvatarSource, *, options: dict, timeout: float) -> dict:
        """Import using an explicitly mapped source/options role. Does not infer fitting."""
        validate_source_files(avatar)
        operation = self.bindings.operation(
            "import_avatar", {"source": avatar.path, "options": options}
        )
        with self.session.writer():
            checkpoint = self.session.checkpoint({})
            if checkpoint.get("valid") is not True:
                return {
                    "status": "blocked",
                    "reason_code": "CHECKPOINT_INVALID",
                    "checkpoint": checkpoint,
                }
            result = self.session.call(
                operation,
                timeout=timeout,
                observed_preconditions=("avatar_source_validated", "avatar_units_scale_explicit"),
            )
            if not settled_result(result):
                return {"status": "recovery_required", "result": result, "checkpoint": checkpoint}
            snapshot = self.session.inspect()
            observed = self.observe(snapshot)
            matched = (
                observed.source is self.session
                and observed.avatar_sha256 == avatar.source_sha256
                and observed.unit == avatar.unit
                and observed.scale == avatar.scale
            )
            return {
                "status": "imported" if matched else "recovery_required",
                "result": result,
                "checkpoint": checkpoint,
                "identity_observed": matched,
                "arrangement_ready": False,
                "pose_imported": False,
            }

    def apply_placements(
        self, avatar: AvatarSource, placements: list[dict], *, timeout: float
    ) -> dict:
        """Place resolved patterns at host-observed arrangement points; no origin fallback."""
        validate_source_files(avatar)
        self.bindings.require("arrange")
        completed = []
        with self.session.writer():
            snapshot = self.session.inspect()
            observation = self.observe(snapshot)
            if (
                observation.source is not self.session
                or observation.avatar_sha256 != avatar.source_sha256
                or observation.pose_sha256 != avatar.pose_sha256
                or not observation.evidence_id
                or observation.snapshot_sha256 != snapshot_hash(snapshot.value)
            ):
                raise SimulationError("ARRANGEMENT_OBSERVATION_STALE")
            operations = []
            seen = set()
            for placement in placements:
                if (
                    set(placement) != {"pattern_ref", "arrangement_point"}
                    or placement["pattern_ref"] in seen
                ):
                    raise SimulationError("PLACEMENT_SPEC_INVALID")
                seen.add(placement["pattern_ref"])
                point = placement["arrangement_point"]
                if type(point) is not int or point not in observation.arrangement_points:
                    raise SimulationError("ARRANGEMENT_POINT_UNOBSERVED")
                pattern = resolve_ref(snapshot.value, placement["pattern_ref"])
                operations.append(
                    self.bindings.operation(
                        "arrange", {"pattern_index": pattern["index"], "point_index": point}
                    )
                )
            if not operations:
                raise SimulationError("PLACEMENT_SPEC_EMPTY")
            checkpoint = self.session.checkpoint({})
            if checkpoint.get("valid") is not True:
                return {
                    "status": "blocked",
                    "reason_code": "CHECKPOINT_INVALID",
                    "checkpoint": checkpoint,
                }
            for operation in operations:
                result = self.session.call(
                    operation,
                    timeout=timeout,
                    observed_preconditions=("target_resolved", "arrangement_point_observed"),
                )
                if not settled_result(result):
                    return {
                        "status": "recovery_required",
                        "completed": completed,
                        "result": result,
                        "checkpoint": checkpoint,
                    }
                completed.append(result)
            after = self.session.inspect()
            try:
                report = validate_arrangement(
                    avatar, self.observe(after), snapshot=after, source=self.session
                )
            except SimulationError as error:
                return {
                    "status": "recovery_required",
                    "reason_code": error.reason_code,
                    "completed": completed,
                    "checkpoint": checkpoint,
                }
            return {
                "status": "completed",
                "completed": completed,
                "arrangement": report,
                "checkpoint": checkpoint,
            }
