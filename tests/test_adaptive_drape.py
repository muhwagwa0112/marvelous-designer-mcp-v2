"""Unit tests for WP-6 physics bindings, AdaptiveDrapeRunner, and GPU parity probe."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import pytest

from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.docs_api import parse_signature
from marvd_mcp.physics_bindings import (
    PATTERN_PHYSICS_SPECS,
    PHYSICS_SPECS,
    SOLVER_WIND_SPECS,
    WIND_CONTROLLER_OPTION_FIELDS,
    build_wind_controller_options,
    physics_bindings,
    validate_collision_thickness_mm,
    validate_particle_distance_mm,
    validate_pattern_layer,
    validate_shrinkage_pct,
    validate_simulation_timestep,
)
from marvd_mcp.sdk_binding_builder import build_verified_bindings
from marvd_mcp.shared.codec import NativeCodec, NativeField, NativeType, digest
from marvd_mcp.workflows.adaptive_drape import (
    DEFAULT_DRAPE_SCHEDULE,
    AdaptiveDrapeRunner,
    DrapeSchedule,
    DrapeStage,
    normalize_collision_observation,
)
from scripts.probe_263_gpu_sim import build_gpu_parity_receipt, compare_cpu_gpu_parity

MANIFEST_CACHE_PATH = Path(
    r"C:\Users\lufth\AppData\Local\MarvD\capture-20261202-8304\01-runtime_manifest.response.json"
)
_OVERLOAD_RE = re.compile(r"^\d+\.\s+")


def _load_263_runtime(cache_path: Path = MANIFEST_CACHE_PATH) -> tuple[dict[str, Any], bool]:
    """Load real MD 2026.1.263 manifest if present; else build a faithful synthetic fallback."""
    if cache_path.is_file():
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        res = payload["structuredContent"]["result"]
        runtime = {
            "md_build": "2026.1.263.59265",
            "python_abi": "cpython-311",
            "plugin_hash": "42ead2fc" * 8,
            "modules": res["modules"],
            "option_types": res["option_types"],
        }
        return runtime, True

    modules: dict[str, dict[str, Any]] = {}
    for spec in PHYSICS_SPECS:
        mod = modules.setdefault(spec.module, {"available": True, "functions": []})
        mod["functions"].append({"name": spec.function, "signatures": [spec.signature]})
    option_types = [
        {"name": name, "fields": sorted(fmap)}
        for name, fmap in WIND_CONTROLLER_OPTION_FIELDS.items()
    ]
    return (
        {
            "md_build": "2026.1.263.59265",
            "python_abi": "cpython-311",
            "plugin_hash": "a" * 64,
            "modules": modules,
            "option_types": option_types,
        },
        False,
    )


def _strip_runtime_overloads(runtime: dict[str, Any]) -> dict[str, Any]:
    modules: dict[str, Any] = {}
    for mod_name, info in runtime["modules"].items():
        funcs = []
        for fn in info["functions"]:
            sigs = list(fn.get("signatures") or [])
            for raw in list(sigs):
                cleaned = _OVERLOAD_RE.sub("", raw)
                if cleaned not in sigs:
                    sigs.append(cleaned)
            funcs.append({**fn, "signatures": sigs})
        modules[mod_name] = {**info, "functions": funcs}
    return {**runtime, "modules": modules}


class FakePhysicsSession:
    """In-memory session recording every V4 API operation and answering physics getters."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.pd_by_pattern: dict[int, float] = {}
        self.thickness_by_pattern: dict[int, float] = {}
        self.layer_by_pattern: dict[int, int] = {}
        self.archive_by_pattern: dict[int, bool] = {}
        self.solidify_by_pattern: dict[int, bool] = {}
        self.solidify_strength_by_pattern: dict[int, float] = {}
        self.shrinkage_by_pattern: dict[int, dict[str, str]] = {}
        self.wind_active = False
        self.wind_settings: dict[int, Any] = {}
        self.sim_calls = 0

    def call(self, operation: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
        self.calls.append(operation)
        fn = operation["function"]
        args = operation["args"]
        req_id = f"req-{len(self.calls)}"

        if fn == "Simulate":
            self.sim_calls += 1
            return {"request_id": req_id, "result": {"native_return": True}}
        if fn == "SetParticleDistanceOfPattern":
            self.pd_by_pattern[args[0]] = float(args[1])
            return {"request_id": req_id, "result": None}
        if fn == "GetParticleDistanceOfPattern":
            return {"request_id": req_id, "result": self.pd_by_pattern.get(args[0], 20.0)}
        if fn == "SetAddlThicknessCollision":
            self.thickness_by_pattern[args[0]] = float(args[1])
            return {"request_id": req_id, "result": None}
        if fn == "GetAddlThicknessCollisionValue":
            return {"request_id": req_id, "result": self.thickness_by_pattern.get(args[0], 2.5)}
        if fn == "SetPatternLayer":
            self.layer_by_pattern[args[0]] = int(args[1])
            return {"request_id": req_id, "result": None}
        if fn == "GetPatternLayer":
            return {"request_id": req_id, "result": self.layer_by_pattern.get(args[0], 0)}
        if fn == "SetPatternArchiveState":
            self.archive_by_pattern[args[0]] = bool(args[1])
            return {"request_id": req_id, "result": None}
        if fn == "GetPatternArchiveState":
            return {"request_id": req_id, "result": self.archive_by_pattern.get(args[0], False)}
        if fn == "SetPatternPieceSolidify":
            self.solidify_by_pattern[args[0]] = bool(args[1])
            return {"request_id": req_id, "result": None}
        if fn == "IsPatternPieceSolidify":
            return {"request_id": req_id, "result": self.solidify_by_pattern.get(args[0], False)}
        if fn == "SetPatternPieceSolidifyStrengthen":
            self.solidify_strength_by_pattern[args[0]] = float(args[1])
            return {"request_id": req_id, "result": None}
        if fn == "GetPatternPieceSolidifyStrengthen":
            return {
                "request_id": req_id,
                "result": self.solidify_strength_by_pattern.get(args[0], 0.0),
            }
        if fn == "SetWidthShrinkagePercentage":
            entry = self.shrinkage_by_pattern.setdefault(args[0], {"width": "100", "height": "100"})
            entry["width"] = str(args[1])
            return {"request_id": req_id, "result": None}
        if fn == "SetHeightShrinkagePercentage":
            entry = self.shrinkage_by_pattern.setdefault(args[0], {"width": "100", "height": "100"})
            entry["height"] = str(args[1])
            return {"request_id": req_id, "result": None}
        if fn == "GetShrinkagePercentage":
            return {
                "request_id": req_id,
                "result": self.shrinkage_by_pattern.get(args[0], {"width": "100", "height": "100"}),
            }
        if fn == "SetWindControllerSettings":
            self.wind_settings[args[0]] = args[1]
            return {"request_id": req_id, "result": True}
        if fn == "GetWindControllerSettings":
            return {"request_id": req_id, "result": self.wind_settings.get(args[0])}
        if fn == "SetWindActive":
            self.wind_active = bool(args[0])
            return {"request_id": req_id, "result": None}
        if fn == "GetWindActive":
            return {"request_id": req_id, "result": self.wind_active}
        return {"request_id": req_id, "result": True}


def test_physics_specs_verified_verbatim_against_263_manifest():
    runtime, from_cache = _load_263_runtime()
    assert len(PATTERN_PHYSICS_SPECS) == 31
    assert len(SOLVER_WIND_SPECS) == 27
    assert len(PHYSICS_SPECS) == 58

    # Every BindingSpec signature must parse cleanly with docs_api.parse_signature.
    for spec in PHYSICS_SPECS:
        parsed = parse_signature(spec.signature)
        assert parsed.status == "parsed", f"Failed to parse {spec.signature}"
        assert parsed.name == spec.function

    # Verify raw manifest (with pybind11 numbered overloads) preserves exact runtime_fingerprint.
    orig_fp = runtime_fingerprint(runtime)
    assert orig_fp is not None
    built = physics_bindings(runtime, profile_id="physics", strict_option_types=True)
    assert len(built) == len(PHYSICS_SPECS)
    for rec in built.values():
        assert rec["runtime_fingerprint"] == orig_fp
        assert rec["contract_sha256"] == digest(
            {k: v for k, v in rec.items() if k != "contract_sha256"}
        )

    # Also verify direct build_verified_bindings on overload-normalized manifest.
    normalized = _strip_runtime_overloads(runtime)
    direct = build_verified_bindings(
        normalized, PHYSICS_SPECS, profile_id="physics", strict_option_types=True
    )
    assert set(direct) == set(built)

    # Confirm cache path was actually exercised when present on disk.
    if MANIFEST_CACHE_PATH.is_file():
        assert from_cache is True


def test_physics_range_validators_and_wind_options_codec():
    assert validate_particle_distance_mm(2.0) == 2.0
    assert validate_particle_distance_mm(100.0) == 100.0
    for bad_pd in (1.99, 100.01, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            validate_particle_distance_mm(bad_pd)

    assert validate_shrinkage_pct(50.0) == 50.0
    assert validate_shrinkage_pct(150.0) == 150.0
    with pytest.raises(ValueError):
        validate_shrinkage_pct(49.5)
    with pytest.raises(ValueError):
        validate_shrinkage_pct(150.5)

    assert validate_collision_thickness_mm(0.5) == 0.5
    assert validate_collision_thickness_mm(20.0) == 20.0
    with pytest.raises(ValueError):
        validate_collision_thickness_mm(0.4)
    with pytest.raises(ValueError):
        validate_collision_thickness_mm(20.5)

    assert validate_pattern_layer(-10) == -10
    assert validate_pattern_layer(10) == 10
    for bad_layer in (-11, 11, 1.5, True):
        with pytest.raises(ValueError):
            validate_pattern_layer(bad_layer)  # type: ignore[arg-type]

    assert validate_simulation_timestep(0.001) == 0.001
    assert validate_simulation_timestep(0.05) == 0.05
    with pytest.raises(ValueError):
        validate_simulation_timestep(0.0005)
    with pytest.raises(ValueError):
        validate_simulation_timestep(0.1)

    encoded = build_wind_controller_options(
        {
            "bWindActive": True,
            "windType": 1,
            "strength": 12.5,
            "decay": 0.2,
            "frequency": 1.5,
            "turbulence": 0.4,
            "x": 0.0,
            "y": 1000.0,
            "z": 500.0,
            "rotationX": 0.0,
            "rotationY": 45.0,
            "rotationZ": 0.0,
        }
    )
    assert encoded["$codec"] == "native"
    assert encoded["type"] == "WindControllerOptions"
    assert encoded["fields"]["strength"] == 12.5

    class FakeWindOpts:
        def __init__(self) -> None:
            for name in WIND_CONTROLLER_OPTION_FIELDS["WindControllerOptions"]:
                setattr(self, name, None)

    wind_reg = NativeType(
        "WindControllerOptions",
        FakeWindOpts,
        tuple(
            NativeField(
                name,
                lambda o, f=name: getattr(o, f),
                lambda v: None,
                lambda o, v, f=name: setattr(o, f, v),
            )
            for name in WIND_CONTROLLER_OPTION_FIELDS["WindControllerOptions"]
        ),
        FakeWindOpts,
    )
    decoded = NativeCodec((wind_reg,)).decode(encoded)
    assert isinstance(decoded, FakeWindOpts)
    assert decoded.bWindActive is True
    assert decoded.strength == 12.5

    with pytest.raises(ValueError, match="WIND_OPTIONS_UNKNOWN_FIELDS"):
        build_wind_controller_options({"notAField": 1.0})
    with pytest.raises(ValueError, match="WIND_OPTION_NON_FINITE"):
        build_wind_controller_options({"strength": math.inf})


def test_adaptive_drape_staged_pd_progression_and_visual_capture():
    session = FakePhysicsSession()
    checkpoints: list[str] = []
    restored: list[str] = []

    # Simulate converging displacement per stage: 2 windows coarse, 2 release, 1 finish.
    obs_sequence = iter(
        [
            {
                "clear": True,
                "avatar_surface": {
                    "observation": {"clear": True},
                    "including_inter_panel_surfaces": {"clear": True},
                    "per_panel_self_collision": {"clear": True},
                },
                "max_step_disp_mm": 0.9,
                "max_strain_pct": 14.0,
                "bbox_height_mm": 900.0,
                "avatar_height_mm": 1700.0,
            },
            {
                "body_clear": True,
                "inter_panel_clear": True,
                "self_collision_clear": True,
                "collisions_clear": True,
                "max_step_disp_mm": 0.4,
                "max_strain_pct": 12.0,
                "bbox_height_mm": 900.0,
                "avatar_height_mm": 1700.0,
            },
            {
                "body_clear": True,
                "inter_panel_clear": True,
                "self_collision_clear": True,
                "collisions_clear": True,
                "max_step_disp_mm": 0.25,
                "max_strain_pct": 11.0,
                "bbox_height_mm": 900.0,
                "avatar_height_mm": 1700.0,
            },
            {
                "body_clear": True,
                "inter_panel_clear": True,
                "self_collision_clear": True,
                "collisions_clear": True,
                "max_step_disp_mm": 0.10,
                "max_strain_pct": 10.0,
                "bbox_height_mm": 900.0,
                "avatar_height_mm": 1700.0,
            },
            {
                "body_clear": True,
                "inter_panel_clear": True,
                "self_collision_clear": True,
                "collisions_clear": True,
                "max_step_disp_mm": 0.03,
                "max_strain_pct": 9.5,
                "bbox_height_mm": 900.0,
                "avatar_height_mm": 1700.0,
            },
        ]
    )

    runner = AdaptiveDrapeRunner(
        session,
        collision_observer=lambda req_id: next(obs_sequence),
        checkpoint_fn=lambda tag: checkpoints.append(f"ckpt:{tag}") or f"ckpt:{tag}",
        restore_fn=lambda ckpt: restored.append(ckpt),
        visual_capture_fn=lambda: {"views": ["front.png", "back.png"]},
    )
    report = runner.run(
        [0, 1],
        schedule=DEFAULT_DRAPE_SCHEDULE,
        pattern_layers={0: 0, 1: 1},
        capture_visuals=True,
    )
    assert report["status"] == "ok"
    assert report["settled"] is True
    assert report["classification"] == "settled"
    assert [s["stage"] for s in report["stages"]] == [
        "coarse_strengthen",
        "release_settle",
        "high_res_finish",
    ]
    assert [s["pd_mm"] for s in report["stages"]] == [20.0, 15.0, 5.0]
    assert [s["strengthen"] for s in report["stages"]] == [True, False, False]
    assert report["total_steps"] == 10 + 10 + 14 + 14 + 10
    assert restored == []
    assert report["visuals"] == {"views": ["front.png", "back.png"]}

    # Verify CPU [0, 0] and layer-based collision detection were enforced on every stage.
    quality_calls = [c["args"] for c in session.calls if c["function"] == "SetSimulationQuality"]
    assert quality_calls == [[0, 0], [0, 0], [0, 0]]
    layer_cd_calls = [
        c["args"]
        for c in session.calls
        if c["function"] == "SetSimulationLayerBasedCollisionDetection"
    ]
    assert layer_cd_calls == [[True], [True], [True]]


def test_adaptive_drape_automatic_poke_through_repair():
    session = FakePhysicsSession()
    restored: list[str] = []
    schedule = DrapeSchedule(
        stages=(DrapeStage("release_settle", 15.0, False, 10, 4, 0.2),),
        max_repairs_per_stage=2,
    )
    # First window hits body poke-through; after repair (+1.5mm + temp strengthen), settles cleanly.
    obs_sequence = iter(
        [
            {
                "body_clear": False,
                "inter_panel_clear": True,
                "self_collision_clear": True,
                "collisions_clear": False,
                "max_step_disp_mm": 0.4,
                "max_strain_pct": 18.0,
                "bbox_height_mm": 900.0,
                "avatar_height_mm": 1700.0,
            },
            {
                "body_clear": True,
                "inter_panel_clear": True,
                "self_collision_clear": True,
                "collisions_clear": True,
                "max_step_disp_mm": 0.12,
                "max_strain_pct": 12.0,
                "bbox_height_mm": 900.0,
                "avatar_height_mm": 1700.0,
            },
        ]
    )
    runner = AdaptiveDrapeRunner(
        session,
        collision_observer=lambda req_id: next(obs_sequence),
        checkpoint_fn=lambda tag: f"ckpt:{tag}",
        restore_fn=lambda ckpt: restored.append(ckpt),
    )
    report = runner.run([0], schedule=schedule, base_collision_thickness_mm=2.5)
    assert report["status"] == "ok"
    assert report["settled"] is True
    assert restored == ["ckpt:release_settle"]
    assert len(report["repairs"]) == 1
    assert report["repairs"][0]["actions"][0]["kind"] == "body_poke_through_repair"
    assert report["repairs"][0]["actions"][0]["thickness_delta_mm"] == 1.5
    assert session.thickness_by_pattern[0] == pytest.approx(4.0)
    strengthen_calls = [c["args"] for c in session.calls if c["function"] == "SetPatternStrengthen"]
    # Attempt 0: False (from stage), Attempt 1 (repair): True!
    assert strengthen_calls == [[0, False], [0, True]]


def test_adaptive_drape_automatic_inter_panel_layer_repair():
    session = FakePhysicsSession()
    restored: list[str] = []
    schedule = DrapeSchedule(
        stages=(DrapeStage("layered_settle", 15.0, False, 10, 4, 0.2),),
        max_repairs_per_stage=2,
    )
    obs_sequence = iter(
        [
            {
                "body_clear": True,
                "inter_panel_clear": False,
                "self_collision_clear": True,
                "collisions_clear": False,
                "max_step_disp_mm": 0.3,
                "max_strain_pct": 15.0,
                "bbox_height_mm": 950.0,
                "avatar_height_mm": 1700.0,
            },
            {
                "body_clear": True,
                "inter_panel_clear": True,
                "self_collision_clear": True,
                "collisions_clear": True,
                "max_step_disp_mm": 0.1,
                "max_strain_pct": 11.0,
                "bbox_height_mm": 950.0,
                "avatar_height_mm": 1700.0,
            },
        ]
    )
    runner = AdaptiveDrapeRunner(
        session,
        collision_observer=lambda req_id: next(obs_sequence),
        checkpoint_fn=lambda tag: f"ckpt:{tag}",
        restore_fn=lambda ckpt: restored.append(ckpt),
    )
    # Start without explicit distinct layers -> repair enforces explicit layer order + layer CD!
    report = runner.run([0, 1], schedule=schedule)
    assert report["status"] == "ok"
    assert report["settled"] is True
    assert restored == ["ckpt:layered_settle"]
    assert report["repairs"][0]["actions"][0]["kind"] == "inter_panel_layer_repair"
    assert session.layer_by_pattern == {0: 0, 1: 1}
    assert any(
        c["function"] == "SetSimulationLayerBasedCollisionDetection" and c["args"] == [True]
        for c in session.calls
    )


@pytest.mark.parametrize(
    ("blowup_obs", "expected_trigger"),
    [
        (
            {
                "body_clear": True,
                "inter_panel_clear": True,
                "self_collision_clear": True,
                "collisions_clear": True,
                "max_step_disp_mm": 0.1,
                "max_strain_pct": 310.0,
                "bbox_height_mm": 900.0,
                "avatar_height_mm": 1700.0,
            },
            "excessive_strain",
        ),
        (
            {
                "body_clear": True,
                "inter_panel_clear": True,
                "self_collision_clear": True,
                "collisions_clear": True,
                "max_step_disp_mm": float("nan"),
                "max_strain_pct": 10.0,
                "bbox_height_mm": 900.0,
                "avatar_height_mm": 1700.0,
            },
            "non_finite_metric",
        ),
        (
            {
                "body_clear": True,
                "inter_panel_clear": True,
                "self_collision_clear": True,
                "collisions_clear": True,
                "max_step_disp_mm": 0.1,
                "max_strain_pct": 10.0,
                "bbox_height_mm": 6000.0,
                "avatar_height_mm": 1700.0,
            },
            "exploded_bbox_height",
        ),
    ],
)
def test_adaptive_drape_blowup_rolls_back_to_last_valid_checkpoint(
    blowup_obs: dict[str, Any], expected_trigger: str
):
    session = FakePhysicsSession()
    restored: list[str] = []
    schedule = DrapeSchedule(
        stages=(
            DrapeStage("stage_a", 20.0, True, 10, 4, 0.5),
            DrapeStage("stage_b", 5.0, False, 10, 4, 0.05),
        )
    )
    obs_sequence = iter(
        [
            {
                "body_clear": True,
                "inter_panel_clear": True,
                "self_collision_clear": True,
                "collisions_clear": True,
                "max_step_disp_mm": 0.2,
                "max_strain_pct": 12.0,
                "bbox_height_mm": 900.0,
                "avatar_height_mm": 1700.0,
            },
            blowup_obs,
        ]
    )
    runner = AdaptiveDrapeRunner(
        session,
        collision_observer=lambda req_id: next(obs_sequence),
        checkpoint_fn=lambda tag: f"ckpt:{tag}",
        restore_fn=lambda ckpt: restored.append(ckpt),
    )
    report = runner.run([0], schedule=schedule)
    assert report["status"] == "failed"
    assert report["settled"] is False
    assert report["reason_code"] == "SIMULATION_BLOWUP_ROLLED_BACK"
    assert report["blowup"]["trigger"] == expected_trigger
    assert report["restored_checkpoint"] == "ckpt:stage_a_settled"
    assert restored == ["ckpt:stage_a_settled"]


def test_adaptive_drape_budget_exhausted():
    session = FakePhysicsSession()
    schedule = DrapeSchedule(
        stages=(DrapeStage("coarse", 20.0, True, 15, 5, 0.05),),
        total_step_budget=35,
    )
    runner = AdaptiveDrapeRunner(
        session,
        collision_observer=lambda: {
            "body_clear": True,
            "inter_panel_clear": True,
            "self_collision_clear": True,
            "collisions_clear": True,
            "max_step_disp_mm": 1.2,
            "max_strain_pct": 15.0,
            "bbox_height_mm": 900.0,
            "avatar_height_mm": 1700.0,
        },
        checkpoint_fn=lambda tag: f"ckpt:{tag}",
        restore_fn=lambda ckpt: None,
    )
    report = runner.run([0], schedule=schedule)
    assert report["status"] == "failed"
    assert report["settled"] is False
    assert report["classification"] == "budget_exhausted"
    assert report["reason_code"] == "SIMULATION_BUDGET_EXHAUSTED"
    assert report["total_steps"] == 35
    # Verify final Simulate window was clamped to remaining 5 steps (15 + 15 + 5 = 35).
    sim_args = [c["args"][0] for c in session.calls if c["function"] == "Simulate"]
    assert sim_args == [15, 15, 5]


def test_adaptive_drape_helpers_wind_elastic_and_pattern_physics():
    session = FakePhysicsSession()
    runner = AdaptiveDrapeRunner(
        session,
        collision_observer=lambda: {},
        checkpoint_fn=lambda tag: tag,
        restore_fn=lambda ckpt: None,
    )
    wind_res = runner.configure_wind(
        0,
        {"bWindActive": True, "strength": 8.0, "turbulence": 0.25},
        active=True,
        position=(0.0, 1200.0, 600.0),
        rotation=(0.0, 180.0, 0.0),
    )
    assert wind_res["status"] == "ok"
    assert wind_res["wind_active"] is True
    assert wind_res["options_sent"]["type"] == "WindControllerOptions"

    elastic_res = runner.configure_elastic(
        0,
        2,
        enabled=True,
        strength=40.0,
        strength_ratio=80,
        segment_length=320.0,
        total_length=640.0,
    )
    assert elastic_res["status"] == "ok"
    assert elastic_res["applied"]["strength_ratio"] == 80

    phys_res = runner.configure_pattern_physics(
        0,
        particle_distance_mm=10.0,
        collision_thickness_mm=3.0,
        layer=2,
        freeze=False,
        lock=False,
        hide_3d=False,
        archive=False,
        strengthen=True,
        solidify=True,
        solidify_strengthen=25.0,
        width_shrinkage_pct=95.0,
        height_shrinkage_pct=98.0,
    )
    assert phys_res["status"] == "ok"
    assert phys_res["readback"]["particle_distance_mm"] == 10.0
    assert phys_res["readback"]["collision_thickness_mm"] == 3.0
    assert phys_res["readback"]["layer"] == 2
    assert phys_res["readback"]["solidify"] is True
    assert phys_res["readback"]["solidify_strengthen"] == 25.0

    # Normalization helper derives 3-valued collisions_clear when omitted.
    obs = normalize_collision_observation(
        {"body_clear": True, "inter_panel_clear": None, "self_collision_clear": True}
    )
    assert obs["collisions_clear"] is None


def test_gpu_parity_probe_offline_helper():
    cpu_obj = "v 0.0 0.0 0.0\nv 10.0 0.0 0.0\nv 0.0 10.0 0.0\nf 1 2 3\n"
    gpu_good = "v 0.0 0.0 0.05\nv 10.0 0.0 0.0\nv 0.0 10.0 0.0\nf 1 2 3\n"
    gpu_drift = "v 0.0 0.0 2.0\nv 10.0 0.0 0.0\nv 0.0 10.0 0.0\nf 1 2 3\n"

    passed = compare_cpu_gpu_parity(cpu_obj, [gpu_good] * 5, tolerance_mm=0.5)
    assert passed["passed"] is True
    assert passed["fault_count"] == 0
    assert passed["runs_completed"] == 5
    assert passed["worst_max_delta_mm"] == pytest.approx(0.05)
    assert passed["gpu_self_max_delta_mm"] == pytest.approx(0.0)
    assert passed["recommendation"] == "gpu_qualified"

    receipt = build_gpu_parity_receipt(
        runtime_fingerprint="f" * 64,
        md_build="2026.1.263.59265",
        fixture_path="C:/fixtures/ref.zprj",
        fixture_sha256="e" * 64,
        steps=10,
        comparison=passed,
    )
    assert receipt["receipt_sha256"] == digest(
        {k: v for k, v in receipt.items() if k != "receipt_sha256"}
    )

    drifted = compare_cpu_gpu_parity(cpu_obj, [gpu_good, gpu_drift], tolerance_mm=0.5)
    assert drifted["passed"] is False
    assert drifted["recommendation"] == "keep_cpu_0_0_default"

    faulted = compare_cpu_gpu_parity(
        cpu_obj,
        [gpu_good, None, gpu_good],
        tolerance_mm=0.5,
        gpu_run_errors=[None, "RuntimeError:GPU_FAULT", None],
    )
    assert faulted["passed"] is False
    assert faulted["fault_count"] == 1
    assert faulted["runs_completed"] == 2
    assert faulted["recommendation"] == "keep_cpu_0_0_default"


def test_adaptive_drape_collision_repair_exhausted_restores_checkpoint():
    session = FakePhysicsSession()
    restored: list[str] = []
    schedule = DrapeSchedule(
        stages=(DrapeStage("stage_fail", 15.0, False, 10, 2, 0.2),),
        max_repairs_per_stage=2,
    )
    runner = AdaptiveDrapeRunner(
        session,
        collision_observer=lambda req_id: {
            "body_clear": False,
            "inter_panel_clear": True,
            "self_collision_clear": True,
            "collisions_clear": False,
            "max_step_disp_mm": 0.3,
            "max_strain_pct": 15.0,
            "bbox_height_mm": 900.0,
            "avatar_height_mm": 1700.0,
        },
        checkpoint_fn=lambda tag: f"ckpt:{tag}",
        restore_fn=lambda ckpt: restored.append(ckpt),
    )
    report = runner.run([0], schedule=schedule)
    assert report["status"] == "failed"
    assert report["settled"] is False
    assert report["classification"] == "collision_repair_exhausted"
    assert report["reason_code"] == "SIMULATION_COLLISION_REPAIR_EXHAUSTED"
    assert len(report["repairs"]) == 2
    assert restored == ["ckpt:stage_fail", "ckpt:stage_fail", "ckpt:initial"]


def test_physics_specs_synthetic_fallback_manifest(tmp_path):
    runtime, from_cache = _load_263_runtime(tmp_path / "missing-manifest.json")
    assert from_cache is False
    built = physics_bindings(runtime, strict_option_types=True)
    assert len(built) == len(PHYSICS_SPECS)
