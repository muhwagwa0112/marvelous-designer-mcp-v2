"""Closed-loop staged physical draping and bounded auto-repair engine (WP-6).

Replaces the unconditional ``ADAPTIVE_SOURCE_GAPS`` refusal with deterministic staged
particle-distance refinement, CPU ``[0, 0]`` enforcement, three-valued collision
observation (compatible with ``SignedSettlingCollisionObserver``), bounded automatic
poke-through / inter-panel layer repair, blowup rollback to the last valid stage
checkpoint, and explicit step-budget enforcement.
"""

from __future__ import annotations

import inspect
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..physics_bindings import (
    COLLISION_THICKNESS_RANGE_MM,
    build_wind_controller_options,
    validate_collision_thickness_mm,
    validate_finite_range,
    validate_particle_distance_mm,
    validate_pattern_layer,
    validate_shrinkage_pct,
)

BODY_REPAIR_THICKNESS_STEP_MM = 1.5
CPU_SIMULATION_QUALITY: tuple[int, int] = (0, 0)


@dataclass(frozen=True)
class DrapeStage:
    """One particle-distance / stiffness stage of an adaptive draping schedule."""

    name: str
    pd_mm: float
    strengthen: bool
    steps_per_window: int
    max_windows: int
    target_disp_mm: float
    collision_thickness_mm: float | None = None

    def __post_init__(self) -> None:
        if type(self.name) is not str or not self.name.strip():
            raise ValueError("DRAPE_STAGE_NAME_REQUIRED")
        validate_particle_distance_mm(self.pd_mm)
        if type(self.strengthen) is not bool:
            raise ValueError("DRAPE_STAGE_STRENGTHEN_BOOL_REQUIRED")
        if type(self.steps_per_window) is not int or self.steps_per_window < 1:
            raise ValueError("DRAPE_STAGE_STEPS_PER_WINDOW_INVALID")
        if type(self.max_windows) is not int or self.max_windows < 1:
            raise ValueError("DRAPE_STAGE_MAX_WINDOWS_INVALID")
        if (
            type(self.target_disp_mm) not in (int, float)
            or not math.isfinite(self.target_disp_mm)
            or self.target_disp_mm < 0.0
        ):
            raise ValueError("DRAPE_STAGE_TARGET_DISP_INVALID")
        if self.collision_thickness_mm is not None:
            validate_collision_thickness_mm(self.collision_thickness_mm)


@dataclass(frozen=True)
class DrapeSchedule:
    """Multi-stage draping plan with bounded auto-repair, blowup, and step budgets."""

    stages: tuple[DrapeStage, ...]
    max_repairs_per_stage: int = 2
    max_strain_pct: float = 250.0
    max_bbox_height_multiplier: float = 3.0
    total_step_budget: int = 400

    def __post_init__(self) -> None:
        if not self.stages or any(not isinstance(s, DrapeStage) for s in self.stages):
            raise ValueError("DRAPE_SCHEDULE_STAGES_REQUIRED")
        if type(self.max_repairs_per_stage) is not int or self.max_repairs_per_stage < 0:
            raise ValueError("DRAPE_SCHEDULE_MAX_REPAIRS_INVALID")
        if (
            type(self.max_strain_pct) not in (int, float)
            or not math.isfinite(self.max_strain_pct)
            or self.max_strain_pct <= 0.0
        ):
            raise ValueError("DRAPE_SCHEDULE_MAX_STRAIN_INVALID")
        if (
            type(self.max_bbox_height_multiplier) not in (int, float)
            or not math.isfinite(self.max_bbox_height_multiplier)
            or self.max_bbox_height_multiplier <= 1.0
        ):
            raise ValueError("DRAPE_SCHEDULE_BBOX_MULTIPLIER_INVALID")
        if type(self.total_step_budget) is not int or self.total_step_budget < 1:
            raise ValueError("DRAPE_SCHEDULE_STEP_BUDGET_INVALID")


DEFAULT_DRAPE_SCHEDULE = DrapeSchedule(
    stages=(
        DrapeStage(
            name="coarse_strengthen",
            pd_mm=20.0,
            strengthen=True,
            steps_per_window=10,
            max_windows=6,
            target_disp_mm=0.5,
        ),
        DrapeStage(
            name="release_settle",
            pd_mm=15.0,
            strengthen=False,
            steps_per_window=14,
            max_windows=10,
            target_disp_mm=0.15,
        ),
        DrapeStage(
            name="high_res_finish",
            pd_mm=5.0,
            strengthen=False,
            steps_per_window=10,
            max_windows=8,
            target_disp_mm=0.05,
        ),
    ),
    max_repairs_per_stage=2,
    max_strain_pct=250.0,
    max_bbox_height_multiplier=3.0,
    total_step_budget=400,
)


def _is_finite_number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def normalize_collision_observation(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize either a flat observer dict or a ``SignedSettlingCollisionObserver`` payload."""
    if not isinstance(raw, Mapping):
        raise ValueError("COLLISION_OBSERVATION_MAPPING_REQUIRED")
    surface = raw.get("avatar_surface")
    if isinstance(surface, Mapping):
        body_clear = raw.get("body_clear", (surface.get("observation") or {}).get("clear"))
        inter_panel_clear = raw.get(
            "inter_panel_clear",
            (surface.get("including_inter_panel_surfaces") or {}).get("clear"),
        )
        self_collision_clear = raw.get(
            "self_collision_clear",
            (surface.get("per_panel_self_collision") or {}).get("clear"),
        )
        collisions_clear = raw.get("collisions_clear", raw.get("clear"))
    else:
        body_clear = raw.get("body_clear")
        inter_panel_clear = raw.get("inter_panel_clear")
        self_collision_clear = raw.get("self_collision_clear")
        collisions_clear = raw.get("collisions_clear", raw.get("clear"))

    if "collisions_clear" not in raw and "clear" not in raw:
        sub = (body_clear, inter_panel_clear, self_collision_clear)
        if any(flag is False for flag in sub):
            collisions_clear = False
        elif all(flag is True for flag in sub):
            collisions_clear = True
        else:
            collisions_clear = None

    return {
        "body_clear": body_clear,
        "inter_panel_clear": inter_panel_clear,
        "self_collision_clear": self_collision_clear,
        "collisions_clear": collisions_clear,
        "max_step_disp_mm": raw.get("max_step_disp_mm"),
        "max_strain_pct": raw.get("max_strain_pct"),
        "bbox_height_mm": raw.get("bbox_height_mm"),
        "avatar_height_mm": raw.get("avatar_height_mm"),
        "reason_code": raw.get("reason_code"),
    }


def _detect_blowup(obs: Mapping[str, Any], schedule: DrapeSchedule) -> dict[str, Any] | None:
    """Return a structured blowup diagnostic if cloth metrics are non-finite or exploded."""
    for metric_key in (
        "max_step_disp_mm",
        "max_strain_pct",
        "bbox_height_mm",
        "avatar_height_mm",
    ):
        val = obs.get(metric_key)
        if val is not None and not _is_finite_number(val):
            return {"trigger": "non_finite_metric", "metric": metric_key, "value": str(val)}

    strain = obs.get("max_strain_pct")
    if strain is not None and float(strain) > schedule.max_strain_pct:
        return {
            "trigger": "excessive_strain",
            "max_strain_pct": float(strain),
            "limit_pct": float(schedule.max_strain_pct),
        }

    bbox_h = obs.get("bbox_height_mm")
    avatar_h = obs.get("avatar_height_mm")
    if (
        bbox_h is not None
        and avatar_h is not None
        and float(avatar_h) > 0.0
        and float(bbox_h) > schedule.max_bbox_height_multiplier * float(avatar_h)
    ):
        return {
            "trigger": "exploded_bbox_height",
            "bbox_height_mm": float(bbox_h),
            "avatar_height_mm": float(avatar_h),
            "multiplier_limit": float(schedule.max_bbox_height_multiplier),
        }

    return None


def _extract_native_return(receipt: Any, *, capability_id: str = "adaptive_drape") -> Any:
    from ..shared.v4_unwrap import unwrap_session_result

    return unwrap_session_result(receipt, capability_id=capability_id)


def _request_id_from_receipt(receipt: Any, fallback: str) -> str:
    if isinstance(receipt, Mapping):
        rid = receipt.get("request_id")
        if isinstance(rid, str) and rid:
            return rid
    return fallback


class AdaptiveDrapeRunner:
    """Closed-loop multi-stage physical draping engine with rollback and auto-repair."""

    def __init__(
        self,
        session: Any,
        *,
        collision_observer: Callable[..., Mapping[str, Any]],
        checkpoint_fn: Callable[[str], Any],
        restore_fn: Callable[[Any], Any],
        visual_capture_fn: Callable[[], Any] | None = None,
        timeout: float = 120.0,
    ) -> None:
        if not callable(collision_observer):
            raise ValueError("ADAPTIVE_DRAPE_COLLISION_OBSERVER_REQUIRED")
        if not callable(checkpoint_fn) or not callable(restore_fn):
            raise ValueError("ADAPTIVE_DRAPE_CHECKPOINT_CALLBACKS_REQUIRED")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("ADAPTIVE_DRAPE_TIMEOUT_INVALID")
        self.session = session
        self.collision_observer = collision_observer
        self.checkpoint_fn = checkpoint_fn
        self.restore_fn = restore_fn
        self.visual_capture_fn = visual_capture_fn
        self.timeout = float(timeout)
        self._call_seq = 0

    def _call(
        self,
        module: str,
        function: str,
        args: list[Any],
        *,
        capability_suffix: str | None = None,
    ) -> Any:
        self._call_seq += 1
        cap = f"api.{module}.{function}"
        if capability_suffix:
            cap = f"{cap}.{capability_suffix}"
        operation = {
            "kind": "api",
            "capability_id": cap,
            "module": module,
            "function": function,
            "workflow": None,
            "args": args,
            "kwargs": {},
        }
        receipt = self.session.call(operation, timeout=self.timeout)
        from ..shared.v4_unwrap import check_receipt_status

        check_receipt_status(receipt, capability_id=cap)
        return receipt

    def _observe(self, simulation_request_id: str) -> dict[str, Any]:
        sig = inspect.signature(self.collision_observer)
        positional = [
            p
            for p in sig.parameters.values()
            if p.kind
            in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        has_varargs = any(
            p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values()
        )
        if not positional and not has_varargs:
            raw = self.collision_observer()
        else:
            raw = self.collision_observer(simulation_request_id)
        return normalize_collision_observation(raw)

    def _apply_stage_physics(
        self,
        pattern_indices: Sequence[int],
        *,
        stage: DrapeStage,
        thickness_by_pattern: Mapping[int, float],
        layers: Mapping[int, int],
        multi_layer: bool,
        temp_strengthen: bool,
    ) -> None:
        self._call(
            "utility_api",
            "SetSimulationQuality",
            [CPU_SIMULATION_QUALITY[0], CPU_SIMULATION_QUALITY[1]],
        )
        if multi_layer:
            self._call("utility_api", "SetSimulationLayerBasedCollisionDetection", [True])
            for idx in pattern_indices:
                if idx in layers:
                    self._call("pattern_api", "SetPatternLayer", [idx, layers[idx]])
        effective_strengthen = bool(stage.strengthen or temp_strengthen)
        for idx in pattern_indices:
            self._call("pattern_api", "SetParticleDistanceOfPattern", [idx, float(stage.pd_mm)])
            self._call("pattern_api", "SetPatternStrengthen", [idx, effective_strengthen])
            self._call(
                "pattern_api",
                "SetAddlThicknessCollision",
                [idx, float(thickness_by_pattern[idx])],
            )

    def run(
        self,
        pattern_indices: Sequence[int],
        *,
        schedule: DrapeSchedule = DEFAULT_DRAPE_SCHEDULE,
        pattern_layers: Mapping[int, int] | None = None,
        base_collision_thickness_mm: float = 2.5,
        capture_visuals: bool = False,
    ) -> dict[str, Any]:
        """Execute staged PD draping with collision verification, repair, and rollback."""
        indices = list(pattern_indices)
        if not indices or any(type(i) is not int or i < 0 for i in indices):
            raise ValueError("ADAPTIVE_DRAPE_PATTERN_INDICES_INVALID")
        base_thickness = validate_collision_thickness_mm(base_collision_thickness_mm)
        layers: dict[int, int] = {}
        for idx, layer in (pattern_layers or {}).items():
            if type(idx) is not int or idx < 0:
                raise ValueError("ADAPTIVE_DRAPE_LAYER_PATTERN_INDEX_INVALID")
            layers[idx] = validate_pattern_layer(layer)
        multi_layer = len(set(layers.values())) > 1
        thickness_by_pattern: dict[int, float] = {idx: base_thickness for idx in indices}

        # Run observer calibration preflight (if provided) before creating checkpoints or mutating.
        preflight = getattr(self.collision_observer, "preflight", None)
        if callable(preflight):
            preflight()

        total_steps_used = 0
        stage_reports: list[dict[str, Any]] = []
        repairs_applied: list[dict[str, Any]] = []
        last_valid_checkpoint = self.checkpoint_fn("initial")
        last_observation: dict[str, Any] | None = None

        for stage in schedule.stages:
            stage_checkpoint = self.checkpoint_fn(stage.name)
            if stage.collision_thickness_mm is not None:
                for idx in indices:
                    thickness_by_pattern[idx] = max(
                        thickness_by_pattern[idx], float(stage.collision_thickness_mm)
                    )
            stage_settled = False
            temp_strengthen = False
            stage_windows_run = 0
            stage_steps_used = 0
            stage_repairs = 0

            for attempt in range(schedule.max_repairs_per_stage + 1):
                self._apply_stage_physics(
                    indices,
                    stage=stage,
                    thickness_by_pattern=thickness_by_pattern,
                    layers=layers,
                    multi_layer=multi_layer,
                    temp_strengthen=temp_strengthen,
                )

                needs_body_repair = False
                needs_layer_repair = False
                for window_idx in range(stage.max_windows):
                    remaining_budget = schedule.total_step_budget - total_steps_used
                    if remaining_budget <= 0:
                        return {
                            "status": "failed",
                            "settled": False,
                            "classification": "budget_exhausted",
                            "reason_code": "SIMULATION_BUDGET_EXHAUSTED",
                            "failed_stage": stage.name,
                            "total_steps": total_steps_used,
                            "step_budget": schedule.total_step_budget,
                            "stages": stage_reports,
                            "repairs": repairs_applied,
                            "last_observation": last_observation,
                            "last_valid_checkpoint": last_valid_checkpoint,
                        }
                    window_steps = min(stage.steps_per_window, remaining_budget)
                    sim_receipt = self._call("utility_api", "Simulate", [window_steps])
                    total_steps_used += window_steps
                    stage_steps_used += window_steps
                    stage_windows_run += 1
                    sim_req_id = _request_id_from_receipt(
                        sim_receipt, f"sim-{stage.name}-{attempt}-{window_idx}"
                    )
                    obs = self._observe(sim_req_id)
                    last_observation = obs

                    blowup = _detect_blowup(obs, schedule)
                    if blowup is not None:
                        self.restore_fn(last_valid_checkpoint)
                        return {
                            "status": "failed",
                            "settled": False,
                            "classification": "blowup_rolled_back",
                            "reason_code": "SIMULATION_BLOWUP_ROLLED_BACK",
                            "failed_stage": stage.name,
                            "blowup": blowup,
                            "restored_checkpoint": last_valid_checkpoint,
                            "total_steps": total_steps_used,
                            "stages": stage_reports,
                            "repairs": repairs_applied,
                            "last_observation": obs,
                        }

                    disp = obs.get("max_step_disp_mm")
                    disp_settled = _is_finite_number(disp) and float(disp) <= stage.target_disp_mm
                    if disp_settled and obs.get("collisions_clear") is True:
                        stage_settled = True
                        break

                    if obs.get("body_clear") is False:
                        needs_body_repair = True
                        break
                    if obs.get("inter_panel_clear") is False:
                        needs_layer_repair = True
                        break

                if stage_settled:
                    break

                if (needs_body_repair or needs_layer_repair) and (
                    attempt < schedule.max_repairs_per_stage
                ):
                    self.restore_fn(stage_checkpoint)
                    stage_repairs += 1
                    repair_record: dict[str, Any] = {
                        "stage": stage.name,
                        "attempt": attempt + 1,
                        "actions": [],
                    }
                    if needs_body_repair:
                        for idx in indices:
                            thickness_by_pattern[idx] = min(
                                COLLISION_THICKNESS_RANGE_MM[1],
                                thickness_by_pattern[idx] + BODY_REPAIR_THICKNESS_STEP_MM,
                            )
                        temp_strengthen = True
                        repair_record["actions"].append(
                            {
                                "kind": "body_poke_through_repair",
                                "thickness_delta_mm": BODY_REPAIR_THICKNESS_STEP_MM,
                                "thickness_by_pattern": dict(thickness_by_pattern),
                                "temporary_strengthen": True,
                            }
                        )
                    if needs_layer_repair:
                        if len(set(layers.values())) < min(len(indices), 2):
                            for order, idx in enumerate(indices):
                                layers[idx] = validate_pattern_layer(min(order, 10))
                        multi_layer = True
                        repair_record["actions"].append(
                            {
                                "kind": "inter_panel_layer_repair",
                                "layers": dict(layers),
                                "layer_based_collision": True,
                            }
                        )
                    repairs_applied.append(repair_record)
                    continue

                if needs_body_repair or needs_layer_repair:
                    self.restore_fn(last_valid_checkpoint)
                    return {
                        "status": "failed",
                        "settled": False,
                        "classification": "collision_repair_exhausted",
                        "reason_code": "SIMULATION_COLLISION_REPAIR_EXHAUSTED",
                        "failed_stage": stage.name,
                        "restored_checkpoint": last_valid_checkpoint,
                        "total_steps": total_steps_used,
                        "stages": stage_reports,
                        "repairs": repairs_applied,
                        "last_observation": last_observation,
                    }

                # Max windows exhausted for this stage without converging.
                return {
                    "status": "failed",
                    "settled": False,
                    "classification": "budget_exhausted",
                    "reason_code": "SIMULATION_BUDGET_EXHAUSTED",
                    "failed_stage": stage.name,
                    "total_steps": total_steps_used,
                    "step_budget": schedule.total_step_budget,
                    "stages": stage_reports,
                    "repairs": repairs_applied,
                    "last_observation": last_observation,
                    "last_valid_checkpoint": last_valid_checkpoint,
                }

            last_valid_checkpoint = self.checkpoint_fn(f"{stage.name}_settled")
            stage_reports.append(
                {
                    "stage": stage.name,
                    "pd_mm": float(stage.pd_mm),
                    "strengthen": bool(stage.strengthen or temp_strengthen),
                    "windows_run": stage_windows_run,
                    "steps_used": stage_steps_used,
                    "repairs": stage_repairs,
                    "settled": True,
                    "observation": last_observation,
                    "checkpoint": last_valid_checkpoint,
                }
            )

        visuals = (
            self.visual_capture_fn()
            if capture_visuals and self.visual_capture_fn is not None
            else None
        )
        return {
            "status": "ok",
            "settled": True,
            "collisions_clear": (last_observation or {}).get("collisions_clear"),
            "classification": "settled",
            "reason_code": None,
            "total_steps": total_steps_used,
            "step_budget": schedule.total_step_budget,
            "stages": stage_reports,
            "repairs": repairs_applied,
            "final_observation": last_observation,
            "last_valid_checkpoint": last_valid_checkpoint,
            "visuals": visuals,
        }

    def configure_wind(
        self,
        controller_index: int,
        options: Mapping[str, Any],
        *,
        active: bool | None = None,
        position: tuple[float, float, float] | None = None,
        rotation: tuple[float, float, float] | None = None,
    ) -> dict[str, Any]:
        """Configure a wind controller and read back active state and settings."""
        if type(controller_index) is not int or controller_index < 0:
            raise ValueError("WIND_CONTROLLER_INDEX_INVALID")
        encoded = build_wind_controller_options(options)
        set_receipt = self._call(
            "utility_api", "SetWindControllerSettings", [controller_index, encoded]
        )
        applied = _extract_native_return(set_receipt)
        if active is not None:
            if type(active) is not bool:
                raise ValueError("WIND_ACTIVE_BOOL_REQUIRED")
            self._call("utility_api", "SetWindActive", [active])
        if position is not None:
            if len(position) != 3 or not all(_is_finite_number(v) for v in position):
                raise ValueError("WIND_POSITION_INVALID")
            self._call(
                "utility_api",
                "SetWindPosition",
                [float(position[0]), float(position[1]), float(position[2])],
            )
        if rotation is not None:
            if len(rotation) != 3 or not all(_is_finite_number(v) for v in rotation):
                raise ValueError("WIND_ROTATION_INVALID")
            self._call(
                "utility_api",
                "SetWindRotation",
                [float(rotation[0]), float(rotation[1]), float(rotation[2])],
            )
        readback_settings = _extract_native_return(
            self._call("utility_api", "GetWindControllerSettings", [controller_index])
        )
        readback_active = _extract_native_return(self._call("utility_api", "GetWindActive", []))
        return {
            "status": "ok" if applied is not False else "failed",
            "controller_index": controller_index,
            "applied": applied,
            "options_sent": encoded,
            "readback_settings": readback_settings,
            "wind_active": readback_active,
        }

    def configure_elastic(
        self,
        pattern_index: int,
        line_index: int,
        *,
        enabled: bool = True,
        strength: float | None = None,
        strength_ratio: int | None = None,
        segment_length: float | None = None,
        total_length: float | None = None,
    ) -> dict[str, Any]:
        """Configure elastic constraint parameters on a pattern segment."""
        if type(pattern_index) is not int or pattern_index < 0:
            raise ValueError("ELASTIC_PATTERN_INDEX_INVALID")
        if type(line_index) is not int or line_index < 0:
            raise ValueError("ELASTIC_LINE_INDEX_INVALID")
        if type(enabled) is not bool:
            raise ValueError("ELASTIC_ENABLED_BOOL_REQUIRED")
        applied: dict[str, Any] = {"enabled": enabled}
        self._call("pattern_api", "SetPatternPieceElastic", [pattern_index, line_index, enabled])
        if strength is not None:
            val = validate_finite_range("elastic_strength", strength, 0.0, 100.0)
            self._call(
                "pattern_api",
                "SetPatternPieceElasticStrength",
                [pattern_index, line_index, val],
            )
            applied["strength"] = val
        if strength_ratio is not None:
            if type(strength_ratio) is not int or not 0 <= strength_ratio <= 200:
                raise ValueError("ELASTIC_STRENGTH_RATIO_INVALID")
            self._call(
                "pattern_api",
                "SetPatternPieceElasticStrengthRatio",
                [pattern_index, line_index, strength_ratio],
            )
            applied["strength_ratio"] = strength_ratio
        if segment_length is not None:
            val = validate_finite_range("elastic_segment_length", segment_length, 0.0, 100000.0)
            self._call(
                "pattern_api",
                "SetPatternPieceElasticSegmentLength",
                [pattern_index, line_index, val],
            )
            applied["segment_length"] = val
        if total_length is not None:
            val = validate_finite_range("elastic_total_length", total_length, 0.0, 100000.0)
            self._call(
                "pattern_api",
                "SetPatternPieceElasticTotalLength",
                [pattern_index, line_index, val],
            )
            applied["total_length"] = val
        return {
            "status": "ok",
            "pattern_index": pattern_index,
            "line_index": line_index,
            "applied": applied,
        }

    def configure_pattern_physics(
        self,
        pattern_index: int,
        *,
        particle_distance_mm: float | None = None,
        collision_thickness_mm: float | None = None,
        layer: int | None = None,
        freeze: bool | None = None,
        lock: bool | None = None,
        hide_3d: bool | None = None,
        archive: bool | None = None,
        strengthen: bool | None = None,
        solidify: bool | None = None,
        solidify_strengthen: float | None = None,
        width_shrinkage_pct: float | None = None,
        height_shrinkage_pct: float | None = None,
    ) -> dict[str, Any]:
        """Validate, apply, and read back per-pattern physics properties."""
        if type(pattern_index) is not int or pattern_index < 0:
            raise ValueError("PATTERN_PHYSICS_INDEX_INVALID")
        applied: dict[str, Any] = {}
        readback: dict[str, Any] = {}

        if particle_distance_mm is not None:
            pd = validate_particle_distance_mm(particle_distance_mm)
            self._call("pattern_api", "SetParticleDistanceOfPattern", [pattern_index, pd])
            applied["particle_distance_mm"] = pd
            readback["particle_distance_mm"] = _extract_native_return(
                self._call("pattern_api", "GetParticleDistanceOfPattern", [pattern_index])
            )
        if collision_thickness_mm is not None:
            ct = validate_collision_thickness_mm(collision_thickness_mm)
            self._call("pattern_api", "SetAddlThicknessCollision", [pattern_index, ct])
            applied["collision_thickness_mm"] = ct
            readback["collision_thickness_mm"] = _extract_native_return(
                self._call("pattern_api", "GetAddlThicknessCollisionValue", [pattern_index])
            )
        if layer is not None:
            ly = validate_pattern_layer(layer)
            self._call("pattern_api", "SetPatternLayer", [pattern_index, ly])
            applied["layer"] = ly
            readback["layer"] = _extract_native_return(
                self._call("pattern_api", "GetPatternLayer", [pattern_index])
            )
        if freeze is not None:
            if type(freeze) is not bool:
                raise ValueError("PATTERN_PHYSICS_BOOL_REQUIRED:freeze")
            self._call("pattern_api", "SetPatternFreeze", [pattern_index, freeze])
            applied["freeze"] = freeze
        if lock is not None:
            if type(lock) is not bool:
                raise ValueError("PATTERN_PHYSICS_BOOL_REQUIRED:lock")
            self._call("pattern_api", "SetPatternLock", [pattern_index, lock])
            applied["lock"] = lock
        if hide_3d is not None:
            if type(hide_3d) is not bool:
                raise ValueError("PATTERN_PHYSICS_BOOL_REQUIRED:hide_3d")
            self._call("pattern_api", "SetPatternHide3D", [pattern_index, hide_3d])
            applied["hide_3d"] = hide_3d
        if archive is not None:
            if type(archive) is not bool:
                raise ValueError("PATTERN_PHYSICS_BOOL_REQUIRED:archive")
            self._call("pattern_api", "SetPatternArchiveState", [pattern_index, archive])
            applied["archive"] = archive
            readback["archive"] = _extract_native_return(
                self._call("pattern_api", "GetPatternArchiveState", [pattern_index])
            )
        if strengthen is not None:
            if type(strengthen) is not bool:
                raise ValueError("PATTERN_PHYSICS_BOOL_REQUIRED:strengthen")
            self._call("pattern_api", "SetPatternStrengthen", [pattern_index, strengthen])
            applied["strengthen"] = strengthen
        if solidify is not None:
            if type(solidify) is not bool:
                raise ValueError("PATTERN_PHYSICS_BOOL_REQUIRED:solidify")
            self._call("pattern_api", "SetPatternPieceSolidify", [pattern_index, solidify])
            applied["solidify"] = solidify
            readback["solidify"] = _extract_native_return(
                self._call("pattern_api", "IsPatternPieceSolidify", [pattern_index])
            )
        if solidify_strengthen is not None:
            ss = validate_finite_range("solidify_strengthen", solidify_strengthen, 0.0, 100.0)
            self._call("pattern_api", "SetPatternPieceSolidifyStrengthen", [pattern_index, ss])
            applied["solidify_strengthen"] = ss
            readback["solidify_strengthen"] = _extract_native_return(
                self._call("pattern_api", "GetPatternPieceSolidifyStrengthen", [pattern_index])
            )
        if width_shrinkage_pct is not None:
            ws = validate_shrinkage_pct(width_shrinkage_pct)
            self._call("pattern_api", "SetWidthShrinkagePercentage", [pattern_index, ws])
            applied["width_shrinkage_pct"] = ws
        if height_shrinkage_pct is not None:
            hs = validate_shrinkage_pct(height_shrinkage_pct)
            self._call("pattern_api", "SetHeightShrinkagePercentage", [pattern_index, hs])
            applied["height_shrinkage_pct"] = hs
        if width_shrinkage_pct is not None or height_shrinkage_pct is not None:
            readback["shrinkage"] = _extract_native_return(
                self._call("pattern_api", "GetShrinkagePercentage", [pattern_index])
            )

        return {
            "status": "ok",
            "pattern_index": pattern_index,
            "applied": applied,
            "readback": readback,
        }
