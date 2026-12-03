"""Unit tests for concrete MD 2026.1.263 garment routes and observable checkpoint preservation."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from marvd_mcp.concrete_garment_routes import (
    DEFAULT_CAPABILITY_IDS_263,
    OBSERVABLE_CHECKPOINT_CONTRACT,
    ConcreteOrdinaryExportQualitySource,
    ConcreteOrdinaryProjectSource,
    ObservableCheckpointPreservation,
    build_concrete_garment_route_263,
    default_ordinary_routes_263,
)
from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.garment_specs import GarmentSpecV1
from marvd_mcp.native_garment import InstalledNativeGarmentRoute
from marvd_mcp.native_job_budget import NativeJobBudget
from marvd_mcp.ordinary_garment_phases import (
    InstalledOrdinaryExportRoute,
    InstalledOrdinaryProjectRoute,
    OrdinaryGarmentPhaseFactory,
)
from marvd_mcp.output_quality import CORE_METRICS
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.shared.codec import digest
from marvd_mcp.workflows.garment import compile_garment_spec, run_garment_plan
from marvd_mcp.workflows.recipes import StageExecutionContext


def _synthetic_263_runtime() -> dict[str, Any]:
    return {
        "md_build": "2026.1.263.59265",
        "python_abi": "cpython-311",
        "plugin_hash": "d" * 64,
        "modules": {
            "export_api": {
                "available": True,
                "functions": [
                    {
                        "name": "ExportOBJW",
                        "signatures": [
                            "ExportOBJW(arg0: str, "
                            "arg1: Marvelous::ImportExportOption) -> List[str]"
                        ],
                    },
                    {
                        "name": "ExportZPrjW",
                        "signatures": ["ExportZPrjW(arg0: str, arg1: bool) -> str"],
                    },
                ],
            }
        },
        "option_types": [],
    }


def _write_minimal_zprj(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("garment.xml", "<Project version='2026.1.263'/>")
    return path


def _sample_garment_spec() -> GarmentSpecV1:
    def rect_segments(
        prefix: str, x0: float, y0: float, w: float, h: float
    ) -> list[dict[str, Any]]:
        pts = [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)]
        return [
            {
                "id": f"{prefix}_e{i}",
                "kind": "line",
                "start": {"x": pts[i][0], "y": pts[i][1]},
                "end": {"x": pts[(i + 1) % 4][0], "y": pts[(i + 1) % 4][1]},
            }
            for i in range(4)
        ]

    return GarmentSpecV1.model_validate(
        {
            "spec_version": 1,
            "garment_id": "shirt_v1",
            "avatar_ref": "FV2.1_Mia",
            "coordinate_system": "mm_x_right_y_up",
            "measurement_bindings": [],
            "panels": [
                {
                    "id": "front",
                    "name": "Front_Bodice",
                    "outline": {
                        "segments": rect_segments("f", 0.0, 0.0, 220.0, 400.0),
                        "closed": True,
                    },
                    "grainline": {"x": 0.0, "y": 1.0},
                },
                {
                    "id": "back",
                    "name": "Back_Bodice",
                    "outline": {
                        "segments": rect_segments("b", 300.0, 0.0, 220.0, 400.0),
                        "closed": True,
                    },
                    "grainline": {"x": 0.0, "y": 1.0},
                },
            ],
            "seams": [
                {
                    "id": "side_l",
                    "first": {
                        "panel_id": "front",
                        "shape_id": "outline",
                        "edge_id": "f_e1",
                        "arc_start": 0.0,
                        "arc_end": 1.0,
                        "reverse": False,
                    },
                    "second": {
                        "panel_id": "back",
                        "shape_id": "outline",
                        "edge_id": "b_e3",
                        "arc_start": 0.0,
                        "arc_end": 1.0,
                        "reverse": True,
                    },
                    "intent": "match",
                    "max_mismatch_ratio": 0.05,
                    "duplicate_policy": "reject",
                }
            ],
            "intended_openings": [],
            "materials": [],
            "arrangement": [
                {
                    "panel_id": "front",
                    "avatar_landmark": "Front_Center",
                    "offset_mm": [0.0, 0.0, 18.0],
                    "rotation_degrees": [0.0, 0.0, 0.0],
                    "layer": 0,
                    "strengthen": False,
                    "release_strengthen_before_final": True,
                },
                {
                    "panel_id": "back",
                    "avatar_landmark": "Back_Center",
                    "offset_mm": [0.0, 0.0, -18.0],
                    "rotation_degrees": [0.0, 0.0, 180.0],
                    "layer": 0,
                    "strengthen": False,
                    "release_strengthen_before_final": True,
                },
            ],
            "folds": [],
            "quality_profile": {
                "id": "shirt_sim_q1",
                "metrics": {
                    "body_clearance_mm": {
                        "min": 0.0,
                        "unit": "mm",
                        "required": True,
                        "minimum_coverage": 1.0,
                    },
                },
            },
            "output_profile": {
                "id": "shirt_out_v1",
                "formats": ["obj"],
                "editable_project": True,
                "consumer_id": None,
                "require_consumer": False,
                "retopology": False,
                "skinned": False,
                "mesh_quality": {
                    "id": "shirt_mesh_q1",
                    "metrics": {
                        name: {
                            "min": 0.0,
                            "max": 100000.0,
                            "unit": (
                                "count"
                                if name
                                in {
                                    "face_count",
                                    "degenerate_faces",
                                    "nonmanifold_faces",
                                    "uv_overlap_pairs",
                                    "material_texture_errors",
                                }
                                else "ratio"
                                if name == "max_aspect_ratio"
                                else "deg"
                                if name in {"max_skew_degrees", "normal_deviation_degrees"}
                                else "mm"
                                if name in {"surface_deviation_mm", "silhouette_deviation_mm"}
                                else "uv/mm"
                                if name in {"uv_density_min", "uv_density_max"}
                                else "uv"
                            ),
                            "required": True,
                        }
                        for name in sorted(CORE_METRICS)
                    },
                },
            },
            "repair_parameters": [],
            "budget": {"seconds": 120.0, "native_calls": 200, "repairs": 2},
            "template_assumptions": [],
        }
    )


class _StatefulPreservationSession:
    """In-memory mocked MD 2026.1.263 session supporting checkpoint save/restore and route calls."""

    def __init__(self, tmp_path: Path, *, break_restore: bool = False) -> None:
        self.tmp_path = tmp_path
        self.break_restore = break_restore
        self.patterns: list[dict[str, Any]] = [
            {"name": "Existing_Front", "layer": 0, "grain": 90.0},
            {"name": "Existing_Back", "layer": 0, "grain": 90.0},
        ]
        self.fabrics: list[str] = ["Cotton_Poplin"]
        self.seam_count = 1
        self.graphic_count = 1
        self.button_pairs = [{"id": 1}, {"id": 2}]
        self.saved_states: dict[str, dict[str, Any]] = {}
        self.arrangements: dict[int, dict[str, str]] = {}
        self.calls: list[tuple[str, str]] = []

        self.instance = SimpleNamespace(
            to_dict=lambda: {
                "pid": 4321,
                "process_start_time": 99999,
                "plugin_session_nonce": "nonce-263",
            }
        )
        self._runtime_snapshot = _synthetic_263_runtime()
        self.bridge = SimpleNamespace(
            config_sha256="e" * 64,
            bindings={cid: {} for cid in DEFAULT_CAPABILITY_IDS_263},
            output_roots=(tmp_path / "out",),
        )
        self.current_native_budget: NativeJobBudget | None = None

    def call(self, op: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
        del timeout
        mod, fn, args = op["module"], op["function"], op["args"]
        self.calls.append((mod, fn))

        if (mod, fn) == ("utility_api", "CheckZPRJForUnsavedChanges"):
            return {"api_outcome": "success", "result": True}
        if (mod, fn) == ("export_api", "ExportZPrjW"):
            path = Path(str(args[0]))
            _write_minimal_zprj(path)
            self.saved_states[str(path)] = {
                "patterns": [dict(p) for p in self.patterns],
                "fabrics": list(self.fabrics),
                "seam_count": self.seam_count,
                "graphic_count": self.graphic_count,
                "button_pairs": list(self.button_pairs),
            }
            return {"api_outcome": "success", "result": str(path)}
        if (mod, fn) == ("utility_api", "ValidateCLOFileW"):
            return {"api_outcome": "success", "result": {"status": "valid", "valid": "true"}}
        if (mod, fn) == ("import_api", "ImportZprjW"):
            path_str = str(args[0])
            if not self.break_restore and path_str in self.saved_states:
                saved = self.saved_states[path_str]
                self.patterns = [dict(p) for p in saved["patterns"]]
                self.fabrics = list(saved["fabrics"])
                self.seam_count = saved["seam_count"]
                self.graphic_count = saved["graphic_count"]
                self.button_pairs = list(saved["button_pairs"])
            return {"api_outcome": "success", "result": True}
        if (mod, fn) == ("pattern_api", "GetPatternCount"):
            return {"api_outcome": "success", "result": len(self.patterns)}
        if (mod, fn) == ("pattern_api", "GetPatternPieceName"):
            return {"api_outcome": "success", "result": self.patterns[int(args[0])]["name"]}
        if (mod, fn) == ("pattern_api", "GetPatternLayer"):
            return {"api_outcome": "success", "result": self.patterns[int(args[0])]["layer"]}
        if (mod, fn) == ("pattern_api", "SetPatternLayer"):
            self.patterns[int(args[0])]["layer"] = int(args[1])
            return {"api_outcome": "success", "result": None}
        if (mod, fn) == ("pattern_api", "SetPatternPieceGrainDirection"):
            self.patterns[int(args[0])]["grain"] = float(args[1])
            return {"api_outcome": "success", "result": None}
        if (mod, fn) == ("pattern_api", "GetPatternPieceGrainDirection"):
            return {"api_outcome": "success", "result": self.patterns[int(args[0])]["grain"]}
        if (mod, fn) == ("fabric_api", "GetFabricCount"):
            return {"api_outcome": "success", "result": len(self.fabrics)}
        if (mod, fn) == ("fabric_api", "GetFabricNameW"):
            return {"api_outcome": "success", "result": self.fabrics[int(args[0])]}
        if (mod, fn) == ("pattern_api", "GetSeamlinePairGroupCount"):
            return {"api_outcome": "success", "result": self.seam_count}
        if (mod, fn) == ("utility_api", "GetTotalGraphicItemQuantity"):
            return {"api_outcome": "success", "result": self.graphic_count}
        if (mod, fn) == ("utility_api", "GetButtonPairInfoAsJson"):
            return {"api_outcome": "success", "result": json.dumps({"pairs": self.button_pairs})}
        if (mod, fn) == ("export_api", "GetAvatarNameListW"):
            return {"api_outcome": "success", "result": ["FV2.1_Mia"]}
        if (mod, fn) == ("utility_api", "GetAvatarProperties"):
            return {"api_outcome": "success", "result": {"Gender": "Female"}}
        if (mod, fn) == ("utility_api", "GetAvatarMeasurements"):
            return {
                "api_outcome": "success",
                "result": [{"measurementName": "Bust", "value": 880.0, "unit": "mm"}],
            }
        if (mod, fn) == ("pattern_api", "GetArrangementList"):
            return {
                "api_outcome": "success",
                "result": [
                    {
                        "ArrangementIndex": "0",
                        "ArrangementName": "Front_Center",
                        "ArrangementOffsetX": "0",
                        "ArrangementOffsetY": "1200",
                        "ArrangementOffsetZ": "140",
                        "ArrangementOrientation": "0",
                        "ArrangementType": "Curved",
                    },
                    {
                        "ArrangementIndex": "1",
                        "ArrangementName": "Back_Center",
                        "ArrangementOffsetX": "0",
                        "ArrangementOffsetY": "1200",
                        "ArrangementOffsetZ": "-140",
                        "ArrangementOrientation": "180",
                        "ArrangementType": "Curved",
                    },
                ],
            }
        if (mod, fn) == ("pattern_api", "SetArrangement"):
            self.arrangements[int(args[0])] = {
                "ArrangementIndex": str(args[1]),
                "ArrangementType": "Curved",
            }
            return {"api_outcome": "success", "result": None}
        if (mod, fn) == ("pattern_api", "GetArrangementOfPattern"):
            return {
                "api_outcome": "success",
                "result": self.arrangements.get(
                    int(args[0]), {"ArrangementIndex": "0", "ArrangementType": "Curved"}
                ),
            }
        if (mod, fn) in {
            ("utility_api", "SetSimulationQuality"),
            ("utility_api", "SetSimulationLayerBasedCollisionDetection"),
            ("pattern_api", "SetParticleDistanceOfPattern"),
            ("pattern_api", "SetPatternStrengthen"),
            ("pattern_api", "SetAddlThicknessCollision"),
        }:
            return {"api_outcome": "success", "result": None}
        if (mod, fn) == ("utility_api", "Simulate"):
            return {"api_outcome": "success", "result": True}
        if (mod, fn) == ("utility_api", "UVPacking"):
            return {"api_outcome": "success", "result": True}
        if (mod, fn) == ("pattern_api", "GetPatternUVSpace"):
            return {"api_outcome": "success", "result": json.dumps({"udim": 1001})}
        if (mod, fn) == ("export_api", "ExportOBJW"):
            p = Path(str(args[0]))
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(
                "v 0 0 0\nv 10 0 0\nv 0 10 0\nvt 0.1 0.1\nvt 0.9 0.1\nvt 0.1 0.9\nf 1/1 2/2 3/3\n",
                encoding="utf-8",
            )
            return {"api_outcome": "success", "result": [str(p)]}
        raise AssertionError(f"Unexpected call in stateful session: {mod}.{fn}({args})")


def test_observable_checkpoint_preservation_snapshot_diff_and_rollback(tmp_path):
    session = _StatefulPreservationSession(tmp_path)
    pres = ObservableCheckpointPreservation(session)

    receipt = pres.checkpoint(tmp_path / "ckpt" / "before.zprj")
    assert receipt["contract"] == OBSERVABLE_CHECKPOINT_CONTRACT
    assert receipt["valid"] is True
    assert receipt["catalog"]["pattern_count"] == 2
    assert receipt["catalog"]["pattern_names"] == ["Existing_Front", "Existing_Back"]
    assert receipt["catalog"]["fabric_names"] == ["Cotton_Poplin"]
    assert receipt["catalog"]["seam_count"] == 1
    assert receipt["catalog"]["graphic_count"] == 1
    assert receipt["catalog"]["button_count"] == 2

    # Mutate scene state after checkpoint.
    session.patterns.append({"name": "Bad_Edit_Pocket", "layer": 2, "grain": 0.0})
    session.patterns[0]["layer"] = 1
    session.seam_count = 3

    diff = pres.verify_diff(receipt)
    assert diff["identical"] is False
    assert diff["added_patterns"] == ["Bad_Edit_Pocket"]
    assert "Existing_Front" in diff["layer_changes"]
    assert diff["seam_count_delta"] == 2

    # Rollback must restore exact counts/names/layers/seams via ImportZprjW.
    restored = pres.rollback(receipt)
    assert restored["status"] == "restored"
    assert restored["exact_catalog_match"] is True
    assert restored["after_catalog_sha256"] == receipt["catalog_sha256"]
    assert pres.verify_diff(receipt)["identical"] is True

    # Fail-closed when ImportZprjW does not actually restore catalog state.
    broken_session = _StatefulPreservationSession(tmp_path, break_restore=True)
    broken_pres = ObservableCheckpointPreservation(broken_session)
    broken_ckpt = broken_pres.checkpoint(tmp_path / "ckpt" / "broken.zprj")
    broken_session.patterns.append({"name": "Stray_Panel", "layer": 0, "grain": 0.0})
    with pytest.raises(ValueError, match="OBSERVABLE_CHECKPOINT_ROLLBACK_MISMATCH"):
        broken_pres.rollback(broken_ckpt)


def test_default_ordinary_routes_263_pass_ordinary_garment_phase_factory(tmp_path):
    runtime = _synthetic_263_runtime()
    fp = runtime_fingerprint(runtime)
    assert fp is not None

    routes = default_ordinary_routes_263(runtime, output_root=tmp_path / "out")
    assert set(routes) == {"obj", "zprj"}
    assert isinstance(routes["obj"], InstalledOrdinaryExportRoute)
    assert isinstance(routes["zprj"], InstalledOrdinaryProjectRoute)
    assert isinstance(routes["obj"].quality_source, ConcreteOrdinaryExportQualitySource)
    assert isinstance(routes["zprj"].source, ConcreteOrdinaryProjectSource)

    # Non-.263 runtime must fail closed with empty dict.
    assert (
        default_ordinary_routes_263(
            {**runtime, "md_build": "2026.1.149.58486"}, output_root=tmp_path
        )
        == {}
    )

    # Wire directly into OrdinaryGarmentPhaseFactory and observe without blockers!
    factory = OrdinaryGarmentPhaseFactory()
    factory.routes = routes
    scope = {"runtime_key": fp, "document_id": "doc-1"}
    spec = _sample_garment_spec()

    observed = factory.observe(scope, spec, existing_patterns=[])
    assert observed["blockers"] == []
    assert set(observed["routes"]) == {"obj", "zprj"}

    # Verify offline observe() & observe_project() on concrete artifacts (no MD session).
    zprj_file = _write_minimal_zprj(tmp_path / "artifact" / "garment.zprj")
    proj_obs = routes["zprj"].source.observe_project(
        zprj_file, {"scope": scope, "panel_ids": ["front", "back"]}
    )
    assert proj_obs["contract"] == "ordinary_editable_content_v1"
    assert proj_obs["state"] == "passed"
    assert proj_obs["evidence_id"] == routes["zprj"].source.editable_content_evidence_id

    mesh_sha = "f" * 64
    obj_file = tmp_path / "artifact" / "garment.obj"
    obj_file.write_text("v -100 0 0\nv 100 0 0\nv 0 200 0\nf 1 2 3\n", encoding="utf-8")
    qual_obs = routes["obj"].quality_source.observe(
        {"artifact": {"sha256": mesh_sha, "path": str(obj_file)}}, {"scope": scope}
    )
    assert qual_obs["artifact_sha256"] == mesh_sha
    assert qual_obs["scope"] == scope
    assert qual_obs["metrics"]["silhouette_deviation_mm"]["coverage"] == 3
    assert qual_obs["mesh_bounds_mm"]["extents_mm"] == [200.0, 200.0, 0.0]

    with pytest.raises(ValueError, match="ORDINARY_EXPORT_MESH_GEOMETRY_UNREADABLE"):
        routes["obj"].quality_source.observe({"artifact": {"sha256": mesh_sha}}, {"scope": scope})


def test_concrete_garment_route_263_executes_end_to_end_with_mock_session(tmp_path, monkeypatch):
    session = _StatefulPreservationSession(tmp_path)
    route = build_concrete_garment_route_263(
        output_root=tmp_path / "out",
        collision_observer=lambda **_: {
            "body_clear": True,
            "inter_panel_clear": True,
            "self_collision_clear": True,
            "collisions_clear": True,
            "max_step_disp_mm": 0.01,
            "max_strain_pct": 4.0,
            "bbox_height_mm": 500.0,
            "avatar_height_mm": 1700.0,
        },
    )
    assert isinstance(route, InstalledNativeGarmentRoute)

    spec = _sample_garment_spec()
    snapshot = ObservedSnapshot(
        {
            "instance": session.instance.to_dict(),
            "document_id": "doc-concrete-263",
            "document_observation": {"document_generation": 1},
            "patterns": [],
            "fabrics": [],
        },
        session,
    )

    env_snapshot = route.environment_observer(session, spec, snapshot)
    assert isinstance(env_snapshot, ObservedSnapshot)
    assert env_snapshot.source is session
    assert env_snapshot.value["contract"] == "native_garment_environment_v1"
    assert env_snapshot.value["diagnostics"] == []

    # Compile GarmentSpec against the concrete route's environment -> zero blockers!
    plan = compile_garment_spec(
        spec,
        env_snapshot.value["capabilities"],
        env_snapshot.value["avatar_observation"],
    )
    assert plan.ready is True, f"Unexpected blockers: {plan.unsupported_features}"
    assert plan.unsupported_features == ()

    # Execute full run_garment_plan end-to-end with concrete phase_factory.
    fake_budget = SimpleNamespace(deadline_monotonic=None)
    monkeypatch.setattr(
        NativeJobBudget, "require_active", staticmethod(lambda *a, **kw: fake_budget)
    )

    class _MockRecipeRunner:
        def __init__(self, sess: Any) -> None:
            self.session = sess

        def blockers(self, _recipe: Any) -> list[str]:
            return []

        def compile(self, recipe: Any) -> tuple[str, ...]:
            return tuple(p.id for p in recipe.patterns)

        def create_patterns(self, ctx: StageExecutionContext) -> None:
            for p_id in ctx.compiled_recipe:
                ctx.indices[p_id] = len(self.session.patterns)
                self.session.patterns.append({"name": p_id, "layer": 0, "grain": 0.0})
            ctx.record["effect_state"] = "applied"
            ctx.record["mutations"] += len(ctx.compiled_recipe)

        def bind_patterns(self, ctx: StageExecutionContext) -> None:
            for p_id in ctx.compiled_recipe:
                ctx.bindings[p_id] = SimpleNamespace(observation_id=f"obs-{p_id}")

        def apply_seams(self, ctx: StageExecutionContext, recipe: Any) -> None:
            for seam in recipe.seams:
                self.session.seam_count += 1
                ctx.record["seams"].append(seam.id)
            ctx.record["mutations"] += len(recipe.seams)

    recipe_runner = _MockRecipeRunner(session)
    record = {"effect_state": "none", "mutations": 0, "seams": []}
    stage_ctx = StageExecutionContext(
        session=session,
        stages=SimpleNamespace(
            execution_id="exec-263",
            call=lambda _key, op, **_kw: session.call(op),
        ),
        writer_lease=object(),
        checkpoint={"valid": True, "path": str(tmp_path / "ckpt" / "parent.zprj")},
        compiled_recipe=recipe_runner.compile(plan.recipe),
        record=record,
        identity=(digest(session.instance.to_dict()), "doc-concrete-263"),
    )
    recorded_phases: list[str] = []
    parent = SimpleNamespace(
        backend="broker",
        parent_job_id="11111111-1111-4111-8111-111111111111",
        recipe_runner=recipe_runner,
        capabilities=env_snapshot.value["capabilities"],
        avatar_observation=env_snapshot.value["avatar_observation"],
        stage_context=stage_ctx,
        record_phase=lambda phase, _receipt, _plan: recorded_phases.append(phase),
    )
    parent.phase_handlers = route.phase_factory(parent, plan, stage_ctx)

    result = run_garment_plan(parent, plan)
    assert result["status"] == "completed", f"Unexpected result: {result}"
    assert result["quality_state"] == "pass"
    assert result["delivery_state"] == "verified"
    assert result["effect_state"] == "applied"
    assert "preserve" in recorded_phases
    assert "grainline" in recorded_phases
    assert "arrange" in recorded_phases
    assert "simulation" in recorded_phases
    assert "final_quality" in recorded_phases
    assert "export" in recorded_phases
    assert "observable_checkpoint" in record
    assert "export_bundle" in record


def test_concrete_garment_route_263_with_avatar_landmarks_and_clearance_gate(tmp_path, monkeypatch):
    import math

    # Build a compact synthetic posed avatar OBJ so route exercises live landmark derivation.
    obj_lines = []
    for frac, rx, rz in (
        (0.0, 100.0, 80.0),
        (0.52, 180.0, 125.0),
        (0.62, 140.0, 100.0),
        (0.72, 165.0, 120.0),
        (0.85, 65.0, 60.0),
        (1.0, 80.0, 80.0),
    ):
        y = frac * 1700.0
        for k in range(24):
            theta = 2.0 * math.pi * k / 24
            obj_lines.append(f"v {rx * math.cos(theta):.2f} {y:.2f} {rz * math.sin(theta):.2f}")
    avatar_obj = "\n".join(obj_lines) + "\n"

    session = _StatefulPreservationSession(tmp_path)

    # Extend mock session to handle SetArrangementPosition/Orientation/ShapeStyleW from WP-8 runner.
    orig_call = session.call

    def extended_call(op: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
        fn = op["function"]
        if fn in {
            "SetArrangementPosition",
            "SetArrangementOrientation",
            "SetArrangementShapeStyleW",
        }:
            return {"api_outcome": "success", "result": None}
        return orig_call(op, timeout=timeout)

    session.call = extended_call  # type: ignore[method-assign]

    route = build_concrete_garment_route_263(
        output_root=tmp_path / "out_lm",
        avatar_obj_text=avatar_obj,
        clearance_observer=lambda _s, _p: {"clear": False, "reason_code": "AVATAR_POKE_THROUGH"},
        collision_observer=lambda **_: {
            "body_clear": True,
            "inter_panel_clear": True,
            "self_collision_clear": True,
            "collisions_clear": True,
            "max_step_disp_mm": 0.01,
            "max_strain_pct": 4.0,
            "bbox_height_mm": 500.0,
            "avatar_height_mm": 1700.0,
        },
    )
    spec = _sample_garment_spec()
    snapshot = ObservedSnapshot(
        {
            "instance": session.instance.to_dict(),
            "document_id": "doc-lm-263",
            "document_observation": {"document_generation": 1},
            "patterns": [],
            "fabrics": [],
        },
        session,
    )
    env_snap = route.environment_observer(session, spec, snapshot)
    assert "bust" in env_snap.value["avatar_observation"]["landmarks_mm"]
    plan = compile_garment_spec(
        spec, env_snap.value["capabilities"], env_snap.value["avatar_observation"]
    )
    assert plan.ready is True

    fake_budget = SimpleNamespace(deadline_monotonic=None)
    monkeypatch.setattr(
        NativeJobBudget, "require_active", staticmethod(lambda *a, **kw: fake_budget)
    )

    class _SimpleRecipe:
        def __init__(self, sess: Any) -> None:
            self.session = sess

        def blockers(self, _r: Any) -> list[str]:
            return []

        def compile(self, r: Any) -> tuple[str, ...]:
            return tuple(p.id for p in r.patterns)

        def create_patterns(self, ctx: StageExecutionContext) -> None:
            for p_id in ctx.compiled_recipe:
                ctx.indices[p_id] = len(self.session.patterns)
                self.session.patterns.append({"name": p_id, "layer": 0, "grain": 0.0})
            ctx.record["effect_state"] = "applied"

        def bind_patterns(self, ctx: StageExecutionContext) -> None:
            for p_id in ctx.compiled_recipe:
                ctx.bindings[p_id] = SimpleNamespace(observation_id=f"obs-{p_id}")

        def apply_seams(self, ctx: StageExecutionContext, r: Any) -> None:
            pass

    rr = _SimpleRecipe(session)
    record = {"effect_state": "none", "mutations": 0, "seams": []}
    ctx = StageExecutionContext(
        session=session,
        stages=SimpleNamespace(execution_id="exec-lm", call=lambda _k, op, **_kw: session.call(op)),
        writer_lease=object(),
        checkpoint={"valid": True, "path": str(tmp_path / "ckpt" / "lm.zprj")},
        compiled_recipe=rr.compile(plan.recipe),
        record=record,
        identity=(digest(session.instance.to_dict()), "doc-lm-263"),
    )
    parent = SimpleNamespace(
        backend="broker",
        parent_job_id="22222222-2222-4222-8222-222222222222",
        recipe_runner=rr,
        capabilities=env_snap.value["capabilities"],
        avatar_observation=env_snap.value["avatar_observation"],
        stage_context=ctx,
        record_phase=lambda *_a: None,
    )
    parent.phase_handlers = route.phase_factory(parent, plan, ctx)

    # Clearance failure must halt execution cleanly before simulation!
    res = run_garment_plan(parent, plan)
    assert res["status"] == "failed"
    assert res["reason_code"] == "AVATAR_POKE_THROUGH"
