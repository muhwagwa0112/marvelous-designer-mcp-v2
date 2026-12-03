"""Verified MD 2026.1.263.59265 physics, solver, constraint, and wind SDK bindings (WP-6).

All 58 native signatures and option schemas in this module are pinned verbatim from the
observed MD 2026.1.263.59265 runtime manifest. Safe finite-range validators are enforced
both in binding descriptors and in pure Python helper validators.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

from .contracts import runtime_fingerprint
from .sdk_binding_builder import BindingSpec, build_verified_bindings
from .shared.codec import digest

_OVERLOAD_PREFIX_RE = re.compile(r"^\d+\.\s+")

PARTICLE_DISTANCE_RANGE_MM: tuple[float, float] = (2.0, 100.0)
SHRINKAGE_PCT_RANGE: tuple[float, float] = (50.0, 150.0)
COLLISION_THICKNESS_RANGE_MM: tuple[float, float] = (0.5, 20.0)
PATTERN_LAYER_RANGE: tuple[int, int] = (-10, 10)
TIMESTEP_RANGE_S: tuple[float, float] = (0.001, 0.05)
SIMULATION_QUALITY_RANGE: tuple[int, int] = (0, 2)
SIMULATION_MODE_RANGE: tuple[int, int] = (0, 1)

HI_RES_TOLERANCE_TYPE_MEMBERS: tuple[str, ...] = (
    "HI_RES_TOLERANCE_COLLISION_THICKNESS",
    "HI_RES_TOLERANCE_PARTICLE_DISTANCE",
    "HI_RES_TOLERANCE_SKIN_OFFSET",
)

WIND_CONTROLLER_OPTION_FIELDS: dict[str, dict[str, str]] = {
    "WindControllerOptions": {
        "bWindActive": "bool",
        "decay": "float",
        "frequency": "float",
        "rotationX": "float",
        "rotationY": "float",
        "rotationZ": "float",
        "strength": "float",
        "turbulence": "float",
        "windType": "int",
        "x": "float",
        "y": "float",
        "z": "float",
    }
}


def validate_finite_range(name: str, value: int | float, low: float, high: float) -> float:
    """Validate that a numeric parameter is finite (not bool) and within [low, high]."""
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"PHYSICS_VALUE_NON_FINITE:{name}")
    val = float(value)
    if val < low or val > high:
        raise ValueError(f"PHYSICS_VALUE_OUT_OF_RANGE:{name}:{val}:[{low},{high}]")
    return val


def validate_particle_distance_mm(value: int | float) -> float:
    return validate_finite_range(
        "particle_distance_mm",
        value,
        PARTICLE_DISTANCE_RANGE_MM[0],
        PARTICLE_DISTANCE_RANGE_MM[1],
    )


def validate_shrinkage_pct(value: int | float) -> float:
    return validate_finite_range(
        "shrinkage_pct", value, SHRINKAGE_PCT_RANGE[0], SHRINKAGE_PCT_RANGE[1]
    )


def validate_collision_thickness_mm(value: int | float) -> float:
    return validate_finite_range(
        "collision_thickness_mm",
        value,
        COLLISION_THICKNESS_RANGE_MM[0],
        COLLISION_THICKNESS_RANGE_MM[1],
    )


def validate_pattern_layer(value: int) -> int:
    if type(value) is not int:
        raise ValueError("PHYSICS_VALUE_TYPE_INVALID:layer")
    if value < PATTERN_LAYER_RANGE[0] or value > PATTERN_LAYER_RANGE[1]:
        raise ValueError(
            f"PHYSICS_VALUE_OUT_OF_RANGE:layer:{value}:"
            f"[{PATTERN_LAYER_RANGE[0]},{PATTERN_LAYER_RANGE[1]}]"
        )
    return value


def validate_simulation_timestep(value: int | float) -> float:
    return validate_finite_range("timestep", value, TIMESTEP_RANGE_S[0], TIMESTEP_RANGE_S[1])


def build_wind_controller_options(options: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and encode a ``WindControllerOptions`` native V4 wire envelope."""
    if not isinstance(options, Mapping):
        raise ValueError("WIND_OPTIONS_MAPPING_REQUIRED")
    allowed = WIND_CONTROLLER_OPTION_FIELDS["WindControllerOptions"]
    unknown = set(options) - set(allowed)
    if unknown:
        raise ValueError(f"WIND_OPTIONS_UNKNOWN_FIELDS:{sorted(unknown)}")
    fields: dict[str, Any] = {}
    for key, raw in options.items():
        expected = allowed[key]
        if expected == "bool":
            if type(raw) is not bool:
                raise ValueError(f"WIND_OPTION_TYPE_INVALID:{key}:bool")
            fields[key] = raw
        elif expected == "int":
            if type(raw) is not int:
                raise ValueError(f"WIND_OPTION_TYPE_INVALID:{key}:int")
            fields[key] = raw
        elif expected == "float":
            if type(raw) not in (int, float) or not math.isfinite(raw):
                raise ValueError(f"WIND_OPTION_NON_FINITE:{key}")
            fields[key] = float(raw)
    return {"$codec": "native", "type": "WindControllerOptions", "fields": fields}


_PAT_IDX = ({"argument": "arg0", "minimum": 0},)
_PAT_LINE_IDX = ({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "minimum": 0})
_PHYS_POST = ("physics_property_matches",)


PATTERN_PHYSICS_SPECS: tuple[BindingSpec, ...] = (
    BindingSpec(
        module="pattern_api",
        function="ActivateAllPatterns",
        signature="ActivateAllPatterns(arg0: bool, arg1: bool) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        scope="activate or deactivate all pattern pieces for simulation",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternFreeze",
        signature="SetPatternFreeze(arg0: int, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=_PAT_IDX,
        scope="freeze or unfreeze a pattern piece in 3D simulation",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternLock",
        signature="SetPatternLock(arg0: int, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=_PAT_IDX,
        scope="lock or unlock a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternHide3D",
        signature="SetPatternHide3D(arg0: int, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=_PAT_IDX,
        scope="hide or show a pattern piece in the 3D window",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternArchiveState",
        signature="SetPatternArchiveState(arg0: int, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=_PAT_IDX,
        scope="set archive state of a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternArchiveState",
        signature="GetPatternArchiveState(arg0: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_PAT_IDX,
        scope="read archive state of a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternStrengthen",
        signature="SetPatternStrengthen(arg0: int, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=_PAT_IDX,
        scope="toggle strengthen stiffening on a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceSolidify",
        signature="SetPatternPieceSolidify(arg0: int, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=_PAT_IDX,
        scope="toggle solidify mode on a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="IsPatternPieceSolidify",
        signature="IsPatternPieceSolidify(arg0: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_PAT_IDX,
        scope="read solidify state of a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceSolidifyStrengthen",
        signature="SetPatternPieceSolidifyStrengthen(arg0: int, arg1: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0.0, "maximum": 100.0},
        ),
        scope="set solidify strengthen intensity on a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternPieceSolidifyStrengthen",
        signature="GetPatternPieceSolidifyStrengthen(arg0: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_PAT_IDX,
        scope="read solidify strengthen intensity of a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternLayer",
        signature="GetPatternLayer(arg0: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_PAT_IDX,
        scope="read collision layer index of a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternLayer",
        signature="SetPatternLayer(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {
                "argument": "arg1",
                "minimum": PATTERN_LAYER_RANGE[0],
                "maximum": PATTERN_LAYER_RANGE[1],
            },
        ),
        scope="set bounded collision layer index [-10, 10] of a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetParticleDistanceOfPattern",
        signature="GetParticleDistanceOfPattern(arg0: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_PAT_IDX,
        scope="read mesh particle distance of a pattern piece by index",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetParticleDistanceOfPattern",
        signature="SetParticleDistanceOfPattern(arg0: int, arg1: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {
                "argument": "arg1",
                "minimum": PARTICLE_DISTANCE_RANGE_MM[0],
                "maximum": PARTICLE_DISTANCE_RANGE_MM[1],
            },
        ),
        scope="set bounded particle distance [2.0, 100.0] mm on a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetParticleDistanceOfPatterns",
        signature="SetParticleDistanceOfPatterns(arg0: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=(
            {
                "argument": "arg0",
                "minimum": PARTICLE_DISTANCE_RANGE_MM[0],
                "maximum": PARTICLE_DISTANCE_RANGE_MM[1],
            },
        ),
        scope="set bounded particle distance [2.0, 100.0] mm across all patterns",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetAddlThicknessCollisionValue",
        signature="GetAddlThicknessCollisionValue(arg0: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_PAT_IDX,
        scope="read additional collision thickness (mm) of a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetAddlThicknessCollision",
        signature="SetAddlThicknessCollision(arg0: int, arg1: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {
                "argument": "arg1",
                "minimum": COLLISION_THICKNESS_RANGE_MM[0],
                "maximum": COLLISION_THICKNESS_RANGE_MM[1],
            },
        ),
        scope="set bounded additional collision thickness [0.5, 20.0] mm on a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetShrinkagePercentage",
        signature="GetShrinkagePercentage(arg0: int) -> Dict[str, str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_PAT_IDX,
        scope="read width/height shrinkage percentage map of a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetWidthShrinkagePercentage",
        signature="SetWidthShrinkagePercentage(arg0: int, arg1: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {
                "argument": "arg1",
                "minimum": SHRINKAGE_PCT_RANGE[0],
                "maximum": SHRINKAGE_PCT_RANGE[1],
            },
        ),
        scope="set bounded weft/width shrinkage percentage [50.0, 150.0]",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetHeightShrinkagePercentage",
        signature="SetHeightShrinkagePercentage(arg0: int, arg1: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {
                "argument": "arg1",
                "minimum": SHRINKAGE_PCT_RANGE[0],
                "maximum": SHRINKAGE_PCT_RANGE[1],
            },
        ),
        scope="set bounded warp/height shrinkage percentage [50.0, 150.0]",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceElastic",
        signature="SetPatternPieceElastic(arg0: int, arg1: int, arg2: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=_PAT_LINE_IDX,
        scope="enable or disable elastic band on a pattern segment",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceElasticStrength",
        signature="SetPatternPieceElasticStrength(arg0: int, arg1: int, arg2: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=(
            *_PAT_LINE_IDX,
            {"argument": "arg2", "minimum": 0.0, "maximum": 100.0},
        ),
        scope="set elastic strength on a pattern segment",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceElasticStrengthRatio",
        signature="SetPatternPieceElasticStrengthRatio(arg0: int, arg1: int, arg2: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=(
            *_PAT_LINE_IDX,
            {"argument": "arg2", "minimum": 0, "maximum": 200},
        ),
        scope="set elastic ratio percentage on a pattern segment",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceElasticSegmentLength",
        signature="SetPatternPieceElasticSegmentLength(arg0: int, arg1: int, arg2: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=(*_PAT_LINE_IDX, {"argument": "arg2", "minimum": 0.0}),
        scope="set elastic segment target length on a pattern segment",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceElasticTotalLength",
        signature="SetPatternPieceElasticTotalLength(arg0: int, arg1: int, arg2: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=(*_PAT_LINE_IDX, {"argument": "arg2", "minimum": 0.0}),
        scope="set elastic total target length on a pattern segment",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetHiResTolerance",
        signature="GetHiResTolerance(arg0: int) -> List[float]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 2},),
        scope="read hi-res garment tolerance bounds by HI_RES_TOLERANCE_TYPE",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetHiResTolerance",
        signature="SetHiResTolerance(arg0: int, arg1: float, arg2: float) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=(
            {"argument": "arg0", "minimum": 0, "maximum": 2},
            {"argument": "arg1", "minimum": 0.0},
            {"argument": "arg2", "minimum": 0.0},
        ),
        scope="set hi-res garment tolerance bounds by HI_RES_TOLERANCE_TYPE",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPinListSize",
        signature="GetPinListSize() -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read active pin count",
    ),
    BindingSpec(
        module="pattern_api",
        function="RemovePin",
        signature="RemovePin() -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        scope="remove selected pin from cloth",
    ),
    BindingSpec(
        module="pattern_api",
        function="RemoveAllPins",
        signature="RemoveAllPins() -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        scope="remove all pins from cloth",
    ),
)

SOLVER_WIND_SPECS: tuple[BindingSpec, ...] = (
    BindingSpec(
        module="utility_api",
        function="SetSimulationQuality",
        signature="SetSimulationQuality(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("cpu_simulation_quality_matches",),
        postcondition_adapter="cpu_simulation_quality_matches",
        validators=(
            {
                "argument": "arg0",
                "minimum": SIMULATION_QUALITY_RANGE[0],
                "maximum": SIMULATION_QUALITY_RANGE[1],
            },
            {
                "argument": "arg1",
                "minimum": SIMULATION_MODE_RANGE[0],
                "maximum": SIMULATION_MODE_RANGE[1],
            },
        ),
        scope="set simulation quality and CPU/GPU solver mode (default verified CPU [0, 0])",
    ),
    BindingSpec(
        module="utility_api",
        function="GetSimulationQuality",
        signature="GetSimulationQuality() -> Tuple[int, int]",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read active simulation quality and CPU/GPU solver mode tuple",
    ),
    BindingSpec(
        module="utility_api",
        function="Simulate",
        signature="Simulate(arg0: int) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        required_postconditions=("fixed_steps_completed",),
        postcondition_adapter="fixed_steps_completed",
        validators=({"argument": "arg0", "minimum": 1, "maximum": 200},),
        extra_fields={"max_call_steps": 200},
        scope="advance cloth simulation by bounded positive step count",
    ),
    BindingSpec(
        module="utility_api",
        function="ResetClothArrangement",
        signature="ResetClothArrangement() -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        scope="reset 3D cloth mesh back to arrangement positions",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationGravity",
        signature="SetSimulationGravity(arg0: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=({"argument": "arg0", "minimum": -100000.0, "maximum": 100000.0},),
        scope="set solver vertical gravity value",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationAirDamping",
        signature="SetSimulationAirDamping(arg0: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=({"argument": "arg0", "minimum": 0.0, "maximum": 100.0},),
        scope="set solver air damping coefficient",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationTimeStep",
        signature="SetSimulationTimeStep(arg0: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=(
            {
                "argument": "arg0",
                "minimum": TIMESTEP_RANGE_S[0],
                "maximum": TIMESTEP_RANGE_S[1],
            },
        ),
        scope="set bounded solver time step in [0.001, 0.05] seconds",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationCGFinishCondition",
        signature="SetSimulationCGFinishCondition(arg0: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 2},),
        scope="set conjugate-gradient finish condition mode",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationCGIterationCount",
        signature="SetSimulationCGIterationCount(arg0: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=({"argument": "arg0", "minimum": 1, "maximum": 1000},),
        scope="set conjugate-gradient maximum iteration count",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationCGResidual",
        signature="SetSimulationCGResidual(arg0: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=({"argument": "arg0", "minimum": 0.0, "maximum": 1.0},),
        scope="set conjugate-gradient convergence residual threshold",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationGroundCollision",
        signature="SetSimulationGroundCollision(arg0: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        scope="enable or disable ground plane collision",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationGroundHeight",
        signature="SetSimulationGroundHeight(arg0: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=({"argument": "arg0", "minimum": -10000.0, "maximum": 10000.0},),
        scope="set ground collision plane height",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationLayerBasedCollisionDetection",
        signature="SetSimulationLayerBasedCollisionDetection(arg0: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        scope="toggle layer-based collision detection for multi-layer garments",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationNonlinearSimulation",
        signature="SetSimulationNonlinearSimulation(arg0: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        scope="toggle nonlinear cloth solver",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationNumberOfCPUInUse",
        signature="SetSimulationNumberOfCPUInUse(arg0: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=({"argument": "arg0", "minimum": 1, "maximum": 256},),
        scope="set solver CPU worker thread count",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationNumberOfSimulation",
        signature="SetSimulationNumberOfSimulation(arg0: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=({"argument": "arg0", "minimum": 1, "maximum": 100},),
        scope="set sub-step simulation count per frame",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationSelfCollisionAvoidanceStiffness",
        signature="SetSimulationSelfCollisionAvoidanceStiffness(arg0: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=({"argument": "arg0", "minimum": 0.0, "maximum": 1000.0},),
        scope="set self-collision avoidance stiffness",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSimulationSelfCollisionIterationCount",
        signature="SetSimulationSelfCollisionIterationCount(arg0: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 100},),
        scope="set self-collision avoidance iteration count",
    ),
    BindingSpec(
        module="utility_api",
        function="SetWindActive",
        signature="SetWindActive(arg0: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        scope="enable or disable wind simulation globally",
    ),
    BindingSpec(
        module="utility_api",
        function="GetWindActive",
        signature="GetWindActive() -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read global wind active flag",
    ),
    BindingSpec(
        module="utility_api",
        function="SetWindControllerSettings",
        signature=(
            "SetWindControllerSettings(arg0: int, arg1: Marvelous::WindControllerOptions) -> bool"
        ),
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=({"argument": "arg0", "minimum": 0},),
        option_fields=WIND_CONTROLLER_OPTION_FIELDS,
        scope="configure wind controller options struct",
    ),
    BindingSpec(
        module="utility_api",
        function="GetWindControllerSettings",
        signature="GetWindControllerSettings(arg0: int) -> Marvelous::WindControllerOptions",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        option_fields=WIND_CONTROLLER_OPTION_FIELDS,
        scope="read wind controller options struct",
    ),
    BindingSpec(
        module="utility_api",
        function="SetWindPosition",
        signature="SetWindPosition(arg0: float, arg1: float, arg2: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        scope="set wind controller 3D position",
    ),
    BindingSpec(
        module="utility_api",
        function="GetWindPosition",
        signature="GetWindPosition() -> List[float]",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read wind controller 3D position",
    ),
    BindingSpec(
        module="utility_api",
        function="SetWindRotation",
        signature="SetWindRotation(arg0: float, arg1: float, arg2: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_PHYS_POST,
        postcondition_adapter="physics_property_matches",
        scope="set wind controller 3D rotation",
    ),
    BindingSpec(
        module="utility_api",
        function="GetWindRotation",
        signature="GetWindRotation() -> List[float]",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read wind controller 3D rotation",
    ),
    BindingSpec(
        module="utility_api",
        function="AddPinsForFabricValidation",
        signature=(
            "AddPinsForFabricValidation(arg0: float, arg1: float, arg2: float, arg3: float) -> bool"
        ),
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        scope="add fabric validation pins at bounded 2D/3D coordinates",
    ),
)

PHYSICS_SPECS: tuple[BindingSpec, ...] = PATTERN_PHYSICS_SPECS + SOLVER_WIND_SPECS


def _strip_overload_numbers(runtime: Mapping[str, Any]) -> dict[str, Any]:
    """Strip pybind11 '1. '/'2. ' overload list numbering on a shallow runtime copy."""
    modules = runtime.get("modules")
    if not isinstance(modules, Mapping):
        return dict(runtime)
    normalized_modules: dict[str, Any] = {}
    for mod_name, mod_info in modules.items():
        if not isinstance(mod_info, Mapping):
            normalized_modules[mod_name] = mod_info
            continue
        new_funcs = []
        for fn in mod_info.get("functions") or []:
            if not isinstance(fn, Mapping):
                new_funcs.append(fn)
                continue
            raw_sigs = [str(s) for s in (fn.get("signatures") or [])]
            expanded = list(raw_sigs)
            for sig in raw_sigs:
                stripped = _OVERLOAD_PREFIX_RE.sub("", sig)
                if stripped != sig and stripped not in expanded:
                    expanded.append(stripped)
            new_funcs.append({**fn, "signatures": expanded})
        normalized_modules[mod_name] = {**mod_info, "functions": new_funcs}
    return {**runtime, "modules": normalized_modules}


def physics_bindings(
    runtime: Mapping[str, Any],
    *,
    profile_id: str = "physics",
    strict_option_types: bool = False,
) -> dict[str, dict[str, Any]]:
    """Build and verify all WP-6 physics/solver/wind bindings against ``runtime``."""
    orig_fp = runtime_fingerprint(dict(runtime))
    if orig_fp is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    normalized = _strip_overload_numbers(runtime)
    built = build_verified_bindings(
        normalized,
        PHYSICS_SPECS,
        profile_id=profile_id,
        strict_option_types=strict_option_types,
    )
    if runtime_fingerprint(normalized) == orig_fp:
        return built
    rebound: dict[str, dict[str, Any]] = {}
    for cap_id, record in built.items():
        updated = {k: v for k, v in record.items() if k != "contract_sha256"}
        updated["runtime_fingerprint"] = orig_fp
        updated["contract_sha256"] = digest(updated)
        rebound[cap_id] = updated
    return rebound
