"""Full MD 2026.1.263.59265 deployment policy wiring, new practical APIs & readback regressions.

Offline only — never touches Marvelous Designer or pluginSettings.json.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import test_candidate_profile_v4
from test_final_policy import isolated_missing_assets, missing_consumers

from marvd_mcp.avatar_arrange_bindings import AVATAR_ARRANGE_SPECS
from marvd_mcp.domain_runtime import build_domain_factories
from marvd_mcp.full_sdk_bindings import (
    BASELINE_GOVERNED_CAPABILITIES,
    MD263_OPERATIONAL_DOMAINS,
    build_full_md263_bindings,
    summarize_binding_coverage,
)
from marvd_mcp.hardware_bindings import HARDWARE_SPECS
from marvd_mcp.material_ops_bindings import MATERIAL_OPS_SPECS
from marvd_mcp.pattern_ops_bindings import PATTERN_OPS_SPECS
from marvd_mcp.physics_bindings import PHYSICS_SPECS
from marvd_mcp.policy.paths import is_within
from marvd_mcp.sewing_ops_bindings import SEWING_OPS_SPECS
from marvd_mcp.shared.build_qualification import source_contract
from marvd_mcp.shared.codec import digest
from marvd_mcp.shared.domain_readbacks import prepare_domain_readback
from marvd_mcp.uv_mesh_bindings import UV_MESH_IO_SPECS
from marvd_mcp.visual_bindings import VISUAL_SPECS
from marvd_mcp.workflows.hardware_graphics import HardwareAndGraphicsRunner
from marvd_mcp.workflows.uv_mesh_io import UvMeshAndIoRunner
from scripts import install_background_bridge as installer
from scripts import prepare_final_policy as policy

plugin = test_candidate_profile_v4.plugin

REAL_263_MANIFEST = Path(
    r"C:\Users\lufth\AppData\Local\MarvD\capture-20261202-8304\01-runtime_manifest.response.json"
)


def _load_full_263_runtime() -> tuple[dict[str, Any], bool]:
    """Load the observed MD 2026.1.263.59265 runtime manifest or build an exact CI fallback."""
    if REAL_263_MANIFEST.is_file():
        raw = json.loads(REAL_263_MANIFEST.read_text(encoding="utf-8"))
        base = dict(raw["structuredContent"]["result"])
        modules: dict[str, Any] = {}
        for mod_name, mod_data in (base.get("modules") or {}).items():
            modules[mod_name] = {"available": True, **dict(mod_data)}
        return {
            "md_build": "2026.1.263.59265",
            "python_abi": "cpython-311",
            "plugin_hash": "f" * 64,
            "build_source_contract": source_contract(),
            "modules": modules,
            "option_types": list(base.get("option_types") or []),
        }, True

    # Deterministic CI fallback built directly from all 8 domain spec tables.
    all_specs = (
        *VISUAL_SPECS,
        *PATTERN_OPS_SPECS,
        *SEWING_OPS_SPECS,
        *MATERIAL_OPS_SPECS,
        *PHYSICS_SPECS,
        *HARDWARE_SPECS,
        *AVATAR_ARRANGE_SPECS,
        *UV_MESH_IO_SPECS,
    )
    by_mod: dict[str, dict[str, list[str]]] = {}
    opt_fields: dict[str, set[str]] = {}
    for spec in all_specs:
        sigs = by_mod.setdefault(spec.module, {}).setdefault(spec.function, [])
        if spec.signature not in sigs:
            sigs.append(spec.signature)
        for type_name, fmap in (spec.option_fields or {}).items():
            opt_fields.setdefault(type_name, set()).update(fmap.keys())
        for enum_name, members in (spec.enum_types or {}).items():
            opt_fields.setdefault(enum_name, set()).update(members)

    modules = {
        mod: {
            "available": True,
            "functions": [{"name": fn, "signatures": sigs} for fn, sigs in sorted(fns.items())],
        }
        for mod, fns in sorted(by_mod.items())
    }
    option_types = [
        {"name": name, "fields": sorted(fields)} for name, fields in sorted(opt_fields.items())
    ]
    return {
        "md_build": "2026.1.263.59265",
        "python_abi": "cpython-311",
        "plugin_hash": "f" * 64,
        "build_source_contract": source_contract(),
        "modules": modules,
        "option_types": option_types,
    }, False


def _admission_request(cap_id: str, binding: dict[str, Any]) -> dict[str, Any]:
    return {
        "operation": {
            "capability_id": cap_id,
            **{key: binding[key] for key in ("kind", "module", "function", "workflow")},
            "args": [],
            "kwargs": {},
        },
        "contract_sha256": binding["contract_sha256"],
    }


def test_full_md263_bindings_union_strict_and_expanded_coverage():
    rt, is_real = _load_full_263_runtime()
    merged = build_full_md263_bindings(rt, profile_id="md263_full", strict_option_types=True)
    summary = summarize_binding_coverage(merged)
    assert summary["unique_sdk_functions"] >= 477
    assert summary["total_binding_entries"] >= 491
    for required_cap in (
        "api.import_api.ImportAlembic",
        "api.utility_api.AutoGenerateGraphicNormalMap",
        "api.utility_api.AutoGenerateGraphicRoughnessMap",
        "api.utility_api.AutoGenerateGraphicOpacityMap",
        "api.utility_api.AutoGenerateGraphicDisplacementMap",
        "api.utility_api.DeleteGraphicNormalMap",
        "api.utility_api.DeleteGraphicRoughnessMap",
        "api.utility_api.DeleteGraphicOpacityMap",
        "api.utility_api.DeleteGraphicDisplacementMap",
        "api.utility_api.SetGraphicStyleWidth",
        "api.utility_api.SetGraphicStyleHeight",
        "api.utility_api.SetGraphicStyleBaseColorMapTextureDesaturation",
        "api.pattern_api.SelectPatternViaName",
        "api.pattern_api.GetPatternInformationW",
        "api.pattern_api.GetPatternLineInfo",
        "api.pattern_api.GetPatternSize",
        "api.pattern_api.GetAllStitchProperty",
        "api.pattern_api.GetPatternAssignedTopstitchCount",
        "api.pattern_api.GetPatternAssignedTopstitchStyleIndex",
        "api.pattern_api.ImportPatternCPX",
        "api.pattern_api.ConvertPatternJSONToCPX",
        "api.utility_api.GetTopStitchCount",
        "api.utility_api.GetTopStitchIndex",
        "api.utility_api.GetTopStitchName",
        "api.utility_api.GetMaterialPropertiesAsJson",
        "api.utility_api.GetObjectBrowserContext",
        "api.utility_api.GetObjectBrowserItems",
        "api.utility_api.SetObjectBrowserContext",
        "api.utility_api.SetBaseTextureMapImageDesaturation",
        "api.utility_api.GetNormalBlendingMethod",
        "api.utility_api.SetNormalBlendingMethod",
        "api.pattern_api.ExportObjectBrowserMaterialsList",
        "api.fabric_api.GetFirstFabricTextureNameW",
        "api.fabric_api.GetAPIMetaDataFromFileW",
        "api.utility_api.GetMetaDataForCurrentGarmentW",
        "api.utility_api.SetMetaDataForCurrentGarment",
        "api.utility_api.ChangeMetaDataValueForCurrentGarment",
        "api.pattern_api.GetPatternEdgeToAvatarMeasureAttachment",
        "api.pattern_api.GetPatternToAvatarMeasureByAvatar",
        "api.pattern_api.GetPatternToAvatarMeasureByMeasures",
        "api.pattern_api.GetPatternToAvatarMeasureByPatterns",
        "api.export_api.ExportTurntableImages.by_count",
    ):
        assert required_cap in merged, f"missing {required_cap}"

    # Scene-replacing CPX APIs MUST carry destructive effect.
    assert "destructive" in merged["api.pattern_api.ImportPatternCPX"]["effects"]
    assert "destructive" in merged["api.pattern_api.ConvertPatternJSONToCPX"]["effects"]
    assert "destructive" in merged["api.utility_api.NewProject"]["effects"]
    if is_real:
        assert summary["unique_sdk_functions"] == 478


def test_prepare_final_policy_installs_all_15_domains_and_passes_plugin_admission(tmp_path, plugin):
    rt, is_real = _load_full_263_runtime()
    built = policy.build_policy(rt, tmp_path / "policy-root", missing_consumers())
    bindings = built["bindings"]
    profiles = built["domain_profiles"]
    inventory = built["inventory"]

    assert set(profiles) == set(policy.DOMAINS)
    assert len(policy.DOMAINS) == 15
    assert set(MD263_OPERATIONAL_DOMAINS) <= set(profiles)
    for domain in MD263_OPERATIONAL_DOMAINS:
        assert "default" in profiles[domain], f"default profile missing for {domain}"
        assert "default" in inventory["domain_profiles"][domain]

    artifact_root = Path(inventory["artifact_roots"][0]).resolve(strict=False)
    for domain, path_key in (
        ("visual", "output_root"),
        ("material_ops", "staging_root"),
        ("physics", "checkpoint_dir"),
        ("uv_mesh_io", "output_root"),
    ):
        configured = Path(profiles[domain]["default"][path_key]).resolve(strict=False)
        assert is_within(configured, artifact_root), f"{domain}.{path_key} escapes artifact_root"

    pack_meta = inventory["md263_operational_domains"]
    assert pack_meta["eligible"] is True
    assert pack_meta["strict_option_types"] is True
    assert pack_meta["installed_domains"] == list(MD263_OPERATIONAL_DOMAINS)
    assert pack_meta["skipped_domains"] == {}
    # Baseline-governed capabilities that were not calibrated in this manifest stay fail-closed.
    assert pack_meta["coverage"]["unique_sdk_functions"] >= 464
    for reserved_cap in pack_meta["skipped_baseline_reserved"]:
        assert reserved_cap in BASELINE_GOVERNED_CAPABILITIES
        assert reserved_cap not in bindings
    for uncalibrated_import in (
        "api.import_api.ImportFBXW",
        "api.import_api.ImportAlembic",
        "api.import_api.ImportOBJW",
        "api.pattern_api.GetLineLength.outline",
    ):
        assert uncalibrated_import in pack_meta["skipped_baseline_reserved"]
        assert uncalibrated_import not in bindings

    # Every single compiled binding MUST pass actual V4 plugin._binding admission.
    for cap_id, record in bindings.items():
        assert record["profile_id"] == policy.FINAL_BINDING_PROFILE
        assert record["contract_sha256"] == digest(
            {k: v for k, v in record.items() if k != "contract_sha256"}
        )
        admitted = plugin._binding(
            _admission_request(cap_id, record), bindings, policy.FINAL_BINDING_PROFILE
        )
        assert admitted is record

    # Baseline reviewed contracts are preserved when present on real manifest.
    if is_real:
        assert "api.utility_api.NewProject" in bindings
        assert "api.utility_api.RunAnimationRecording" in bindings
        assert "api.utility_api.GetCurrentAnimationFrame" in bindings
        assert bindings["api.utility_api.GetCurrentAnimationFrame"]["preconditions"] == [
            "scene_observed"
        ]
        assert "api.utility_api.AutoGenerateGraphicNormalMap" in bindings
        assert "api.pattern_api.ImportPatternCPX" in bindings


def test_prepare_final_policy_accepts_lightweight_v4_263_manifest(tmp_path, plugin):
    """V4 runtime_manifest only probes 2 option types (ImportZPRJOption, ImportExportOption)."""
    rt, _ = _load_full_263_runtime()
    lightweight = deepcopy(rt)
    lightweight["option_types"] = [
        entry
        for entry in lightweight["option_types"]
        if entry.get("name") in {"ImportZPRJOption", "ImportExportOption"}
    ]
    built = policy.build_policy(lightweight, tmp_path / "v4-rt", missing_consumers())
    pack_meta = built["inventory"]["md263_operational_domains"]
    assert pack_meta["eligible"] is True
    assert pack_meta["strict_option_types"] is False
    assert pack_meta["installed_domains"] == list(MD263_OPERATIONAL_DOMAINS)
    assert pack_meta["skipped_domains"] == {}
    assert pack_meta["coverage"]["unique_sdk_functions"] >= 464
    for cap_id, record in built["bindings"].items():
        assert (
            plugin._binding(
                _admission_request(cap_id, record), built["bindings"], policy.FINAL_BINDING_PROFILE
            )
            is record
        )


def test_prepare_and_load_sealed_policy_roundtrip_on_full_263_runtime(tmp_path, monkeypatch):
    rt, _ = _load_full_263_runtime()
    monkeypatch.setattr(policy, "_consumers", missing_consumers)
    monkeypatch.setattr(
        policy, "discover_fixture_assets", lambda: isolated_missing_assets(tmp_path)
    )
    rt_file = tmp_path / "runtime-263.json"
    rt_file.write_text(json.dumps(rt), encoding="utf-8")
    prepared = policy.prepare_policy(rt_file, tmp_path / "sealed-263")
    root = Path(prepared["output_root"])
    build = {
        "bindings_sha256": policy._hash(root / "bindings.json"),
        "domain_profiles_sha256": policy._hash(root / "domain-profiles.json"),
    }
    admitted = policy.load_sealed_policy(
        root,
        build,
        rt,
        tmp_path / "private",
        required_binding_ids=[
            "api.utility_api.NewProject",
            "api.export_api.ExportSnapshot3DW",
            "api.utility_api.AutoGenerateGraphicNormalMap",
            "api.pattern_api.ImportPatternCPX",
        ],
    )
    assert set(admitted["domain_profiles"]) == set(policy.DOMAINS)
    for domain in MD263_OPERATIONAL_DOMAINS:
        assert "default" in admitted["domain_profiles"][domain]


def test_install_background_bridge_installs_all_15_domains_on_263_runtime(tmp_path, monkeypatch):
    rt, _ = _load_full_263_runtime()
    exe = tmp_path / "md.exe"
    exe.write_bytes(b"not executed")
    reg = tmp_path / "plugins.json"
    reg.write_text('{"plugins": []}', encoding="utf-8")
    dest = tmp_path / "install-263"
    dest.mkdir()
    captured: dict[str, Any] = {}

    monkeypatch.setattr(installer, "_protect_state", lambda path: True)
    monkeypatch.setattr(installer, "load_or_create_secret", lambda path: None)
    monkeypatch.setattr(installer, "build_native_bootstrap", lambda **kw: dest / "starter.json")

    def fake_bundle(destination, **kw):
        captured.update(kw)
        return {
            "plugin_title": "MarvD MCP Dispatcher v3",
            "wrapper_path": str(destination / "candidate" / "dispatch_v3.py"),
            "sidecar_path": str(kw["sidecar_path"]),
        }

    monkeypatch.setattr(installer, "install_plugin_bundle", fake_bundle)
    installer.install(
        destination=dest,
        qt_dependencies=tmp_path,
        executable=exe,
        registration=reg,
        runtime=rt,
        consumers=missing_consumers(),
    )
    assert set(captured["domain_profiles"]) == set(policy.DOMAINS)
    for domain in MD263_OPERATIONAL_DOMAINS:
        assert "default" in captured["domain_profiles"][domain]
    assert "api.utility_api.NewProject" in captured["native_bindings"]
    assert "api.utility_api.AutoGenerateGraphicNormalMap" in captured["native_bindings"]
    assert "api.import_api.ImportOBJW" not in captured["native_bindings"]


def test_domain_runtime_factories_guard_empty_roots_and_output_zfab(tmp_path):
    rt, _ = _load_full_263_runtime()
    built = policy.build_policy(rt, tmp_path / "policy-rt", missing_consumers())
    artifact_root = Path(built["inventory"]["artifact_roots"][0])

    # Empty output_roots MUST raise structured ValueError, never IndexError.
    empty_bridge = SimpleNamespace(
        domain_profiles=built["domain_profiles"],
        output_roots=[],
        observation_adapters={},
        format_inspectors={},
        sewing_contracts={},
        bindings=built["bindings"],
        root=tmp_path,
    )
    empty_factories = build_domain_factories(empty_bridge)
    for domain in ("visual", "material_ops", "physics", "uv_mesh_io"):
        with pytest.raises(ValueError, match="OUTPUT_PATH_OUTSIDE_ALLOWED_ROOTS"):
            empty_factories[domain](SimpleNamespace(), "default")

    # Valid output_roots builds ALL 8 operational domain handlers cleanly.
    ok_bridge = SimpleNamespace(
        domain_profiles=built["domain_profiles"],
        output_roots=[artifact_root],
        observation_adapters={},
        format_inspectors={},
        sewing_contracts={},
        bindings=built["bindings"],
        root=tmp_path,
    )
    factories = build_domain_factories(ok_bridge)
    dummy_session = SimpleNamespace(call=lambda op, **_kw: {"status": "ok", "result": None})
    for domain in MD263_OPERATIONAL_DOMAINS:
        handler = factories[domain](dummy_session, "default")
        assert callable(handler)

    # material_ops_factory MUST reject out-of-root output_zfab before reaching runner.
    mat_handler = factories["material_ops"](dummy_session, "default")
    outside_zfab = tmp_path / "outside" / "escape.zfab"
    with pytest.raises(ValueError, match="OUTPUT_PATH_OUTSIDE_ALLOWED_ROOTS:output_zfab"):
        mat_handler({"action": "create_zfab_package", "output_zfab": str(outside_zfab)})

    # physics_factory MUST refuse action='run' when no calibrated collision observer is installed,
    # before making any SDK calls or creating checkpoints.
    physics_calls: list[Any] = []
    spy_session = SimpleNamespace(
        call=lambda op, **_kw: physics_calls.append(op) or {"status": "ok", "result": None}
    )
    phys_handler = factories["physics"](spy_session, "default")
    with pytest.raises(ValueError, match="ADAPTIVE_DRAPE_COLLISION_OBSERVER_REQUIRED"):
        phys_handler({"action": "run", "pattern_indices": [0]})
    assert physics_calls == []

    # When an observer with preflight() IS registered, preflight() runs before any mutation.
    preflight_ran: list[bool] = []

    class FailingPreflightObserver:
        def preflight(self) -> None:
            preflight_ran.append(True)
            raise ValueError("AVATAR_SURFACE_CALIBRATION_RUNTIME_MISMATCH")

        def __call__(self, _req_id: str) -> dict[str, Any]:
            raise AssertionError("must not observe after preflight failure")

    preflight_bridge = SimpleNamespace(
        domain_profiles=built["domain_profiles"],
        output_roots=[artifact_root],
        observation_adapters={
            "signed_avatar_surface_and_self_collision": FailingPreflightObserver()
        },
        format_inspectors={},
        sewing_contracts={},
        bindings=built["bindings"],
        root=tmp_path,
    )
    preflight_handler = build_domain_factories(preflight_bridge)["physics"](spy_session, "default")
    with pytest.raises(ValueError, match="AVATAR_SURFACE_CALIBRATION_RUNTIME_MISMATCH"):
        preflight_handler({"action": "run", "pattern_indices": [0]})
    assert preflight_ran == [True]
    assert physics_calls == []


def test_uv_mesh_runner_import_alembic_validation_and_readback(tmp_path):
    abc_file = tmp_path / "avatar_anim.abc"
    abc_file.write_bytes(b"alembic-mock")
    calls: list[tuple[str, str, list[Any]]] = []
    state = {"patterns": 2, "avatars": 0, "import_ok": True}

    class FakeSession:
        def call(self, op: dict[str, Any], **_kw: Any) -> dict[str, Any]:
            mod, fn, args = op["module"], op["function"], op["args"]
            calls.append((mod, fn, args))
            if (mod, fn) == ("pattern_api", "GetPatternCount"):
                return {"status": "ok", "result": state["patterns"]}
            if (mod, fn) == ("export_api", "GetAvatarCount"):
                return {"status": "ok", "result": state["avatars"]}
            if (mod, fn) == ("import_api", "ImportAlembic"):
                if state["import_ok"]:
                    state["avatars"] += 1
                    return {"status": "ok", "result": True}
                return {"status": "ok", "result": False}
            raise AssertionError(f"unexpected call {mod}.{fn}")

    runner = UvMeshAndIoRunner(FakeSession())

    # 1. Default native-defaults envelope (fields={})
    res_default = runner.import_alembic(abc_file)
    assert res_default["status"] == "ok"
    assert res_default["imported"] is True
    assert res_default["option_envelope"] == {
        "$codec": "native",
        "type": "ImportAlembicOption",
        "fields": {},
    }
    assert res_default["scene_delta"] == {
        "patterns_before": 2,
        "patterns_after": 2,
        "avatars_before": 0,
        "avatars_after": 1,
    }

    # 2. Explicit verbatim field including SDK typo boolAlignBottonToGround
    res_custom = runner.import_alembic(
        abc_file,
        option_fields={
            "aLoadType": 1,
            "aScale": 1.0,
            "boolAlignBottonToGround": True,
            "morphingFrameCount": 10,
        },
    )
    assert res_custom["status"] == "ok"
    assert res_custom["option_envelope"]["fields"]["boolAlignBottonToGround"] is True

    # 3. Fail-closed validations
    with pytest.raises(ValueError, match="ALEMBIC_OPTION_FIELDS_MAPPING_REQUIRED"):
        runner.import_alembic(abc_file, option_fields=["not", "a", "mapping"])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="ALEMBIC_OPTION_FIELD_UNKNOWN:boolAlignBottomToGround"):
        runner.import_alembic(abc_file, option_fields={"boolAlignBottomToGround": True})
    with pytest.raises(ValueError, match="ALEMBIC_OPTION_FIELD_TYPE_INVALID:aLoadType:int"):
        runner.import_alembic(abc_file, option_fields={"aLoadType": True})
    with pytest.raises(ValueError, match="ALEMBIC_EXTENSION_INVALID"):
        runner.import_alembic(tmp_path / "wrong.obj", require_exists=False)
    with pytest.raises(ValueError, match="ALEMBIC_FILE_MISSING"):
        runner.import_alembic(tmp_path / "missing.abc")

    # 4. Native False return yields failed status
    state["import_ok"] = False
    res_fail = runner.import_alembic(abc_file)
    assert res_fail["status"] == "failed"
    assert res_fail["reason_code"] == "ALEMBIC_IMPORT_RETURNED_FALSE"


def test_hardware_runner_graphic_pbr_autogen_and_delete():
    slots = {"normal": "", "roughness": "", "opacity": "", "displacement": ""}

    class FakeSession:
        def call(self, op: dict[str, Any], **_kw: Any) -> dict[str, Any]:
            fn = op["function"]
            mapping = {
                "Normal": "normal",
                "Roughness": "roughness",
                "Opacity": "opacity",
                "Displacement": "displacement",
            }
            for token, key in mapping.items():
                if fn == f"AutoGenerateGraphic{token}Map":
                    slots[key] = f"C:/tex/auto_{key}.png"
                    return {"status": "ok", "result": None}
                if fn == f"DeleteGraphic{token}Map":
                    slots[key] = ""
                    return {"status": "ok", "result": None}
                if fn == f"GetGraphic{token}MapTexture":
                    return {"status": "ok", "result": slots[key]}
            raise AssertionError(f"unexpected call {fn}")

    runner = HardwareAndGraphicsRunner(FakeSession())
    gen = runner.auto_generate_graphic_pbr_maps(0, colorway_index=0)
    assert gen["status"] == "ok"
    assert all(gen["readbacks"][k].endswith(f"auto_{k}.png") for k in slots)

    deleted = runner.delete_graphic_pbr_maps(0, colorway_index=0)
    assert deleted["status"] == "ok"
    assert all(deleted["readbacks"][k] == "" for k in slots)

    with pytest.raises(ValueError, match="GRAPHIC_PBR_MAP_KIND_UNKNOWN"):
        runner.auto_generate_graphic_pbr_maps(0, maps=("metalness",))
    with pytest.raises(ValueError, match="GRAPHIC_PBR_MAP_KIND_UNKNOWN"):
        runner.auto_generate_graphic_pbr_maps(0, maps=123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="GRAPHIC_PBR_MAP_KIND_UNKNOWN"):
        runner.delete_graphic_pbr_maps(0, maps="normal")  # type: ignore[arg-type]


def test_all_17_new_domain_readbacks_match_and_fail_closed():
    state: dict[str, Any] = {
        "pat_indices": {"Front_Bodice": 1},
        "selected": {1: False},
        "normal_blend": 0,
        "ob_ctx": {"type": "OB_TYPE_FABRIC"},
        "fabric_info": '{"name": "Cotton"}',
        "metadata": '{"season": "SS26"}',
        "graphic_dims": {"width": 100.0, "height": 120.0},
        "graphic_name": "Chest_Logo",
        "graphic_maps": {
            "Normal": "",
            "Roughness": "",
            "Opacity": "",
            "Displacement": "",
        },
    }

    pattern_mod = SimpleNamespace(
        GetPatternIndexW=lambda name: state["pat_indices"].get(name, -1),
        GetSelectedPatternViaIndex=lambda idx: state["selected"].get(idx, False),
    )
    fabric_mod = SimpleNamespace(
        GetFabricInfoW=lambda idx: state["fabric_info"],
    )
    utility_mod = SimpleNamespace(
        GetNormalBlendingMethod=lambda: state["normal_blend"],
        GetObjectBrowserContext=lambda: state["ob_ctx"],
        GetMetaDataForCurrentGarmentW=lambda: state["metadata"],
        GetGraphicStyleDimensions=lambda idx: state["graphic_dims"],
        GetGraphicStyleName=lambda idx: state["graphic_name"],
        GetGraphicNormalMapTexture=lambda idx: state["graphic_maps"]["Normal"],
        GetGraphicRoughnessMapTexture=lambda idx: state["graphic_maps"]["Roughness"],
        GetGraphicOpacityMapTexture=lambda idx: state["graphic_maps"]["Opacity"],
        GetGraphicDisplacementMapTexture=lambda idx: state["graphic_maps"]["Displacement"],
    )
    modules = {
        "pattern_api": pattern_mod,
        "fabric_api": fabric_mod,
        "utility_api": utility_mod,
    }

    def native_import(name: str) -> Any:
        return modules[name]

    def op(mod: str, fn: str, args: list[Any]) -> dict[str, Any]:
        return {"kind": "api", "module": mod, "function": fn, "args": args, "kwargs": {}}

    # 1. SelectPatternViaName (match, mismatch, unknown name)
    rb = prepare_domain_readback(
        op("pattern_api", "SelectPatternViaName", ["Front_Bodice", False]),
        "pattern_property_matches",
        native_import,
        {},
    )
    assert rb(None)["matched"] is False
    state["selected"][1] = True
    assert rb(None)["matched"] is True
    with pytest.raises(ValueError, match="READBACK_TARGET_UNRESOLVED"):
        prepare_domain_readback(
            op("pattern_api", "SelectPatternViaName", ["NonExistent", False]),
            "pattern_property_matches",
            native_import,
            {},
        )

    # 2. SetNormalBlendingMethod (exact match & mismatch)
    rb = prepare_domain_readback(
        op("utility_api", "SetNormalBlendingMethod", [2]),
        "fabric_pbr_matches",
        native_import,
        {},
    )
    assert rb(None)["matched"] is False
    state["normal_blend"] = 2
    assert rb(None)["matched"] is True

    # 3. SetObjectBrowserContext (strict field-level matching + enum support + None rejection)
    rb = prepare_domain_readback(
        op(
            "utility_api",
            "SetObjectBrowserContext",
            [
                {
                    "$codec": "native",
                    "type": "ObjectBrowserContextOptions",
                    "fields": {
                        "type": {
                            "$codec": "enum",
                            "type": "ObjectBrowserType",
                            "name": "OB_TYPE_TRIM",
                        },
                        "colorwayIndex": 1,
                    },
                }
            ],
        ),
        "fabric_pbr_matches",
        native_import,
        {},
    )
    # Silent no-op where context stayed OB_TYPE_FABRIC MUST fail closed!
    assert rb(None)["matched"] is False
    state["ob_ctx"] = {"type": "OB_TYPE_TRIM", "colorwayIndex": 0}
    assert rb(None)["matched"] is False
    state["ob_ctx"] = {"type": "OB_TYPE_TRIM", "colorwayIndex": 1}
    assert rb(None)["matched"] is True
    state["ob_ctx"] = None
    res_none = rb(None)
    assert res_none["matched"] is False
    assert res_none["changed"] is False

    # Value-only enum envelope (omitting 'name') MUST match integer value and fail closed otherwise
    state["ob_ctx"] = {"type": {"value": 1}}
    rb_val_enum = prepare_domain_readback(
        op(
            "utility_api",
            "SetObjectBrowserContext",
            [
                {
                    "$codec": "native",
                    "type": "ObjectBrowserContextOptions",
                    "fields": {
                        "type": {
                            "$codec": "enum",
                            "type": "ObjectBrowserType",
                            "value": 3,
                        }
                    },
                }
            ],
        ),
        "fabric_pbr_matches",
        native_import,
        {},
    )
    assert rb_val_enum(None)["matched"] is False
    state["ob_ctx"] = {"type": {"name": "OB_TYPE_FABRIC"}}
    assert rb_val_enum(None)["matched"] is False
    state["ob_ctx"] = {"type": {"value": 3}}
    assert rb_val_enum(None)["matched"] is True

    # 4. SetBaseTextureMapImageDesaturation (fails closed on empty string "" or None)
    rb = prepare_domain_readback(
        op("utility_api", "SetBaseTextureMapImageDesaturation", [0, 0, True]),
        "fabric_pbr_matches",
        native_import,
        {},
    )
    assert rb(None)["matched"] is True
    state["fabric_info"] = ""
    assert rb(None)["matched"] is False
    state["fabric_info"] = None
    assert rb(None)["matched"] is False
    state["fabric_info"] = '{"name": "Cotton"}'

    # 5. SetMetaDataForCurrentGarment (semantic JSON match + mismatch)
    rb = prepare_domain_readback(
        op("utility_api", "SetMetaDataForCurrentGarment", ['{"b": 2, "a": 1}']),
        "fabric_pbr_matches",
        native_import,
        {},
    )
    assert rb(None)["matched"] is False
    state["metadata"] = '{"a":1,"b":2}'
    assert rb(None)["matched"] is True

    # 6. ChangeMetaDataValueForCurrentGarment (JSON key match/mismatch + non-JSON empty-val guard)
    rb = prepare_domain_readback(
        op("utility_api", "ChangeMetaDataValueForCurrentGarment", ["season", "FW26"]),
        "fabric_pbr_matches",
        native_import,
        {},
    )
    assert rb(None)["matched"] is False
    state["metadata"] = '{"season": "FW26"}'
    assert rb(None)["matched"] is True

    state["metadata"] = "season=SS26"
    rb_empty_meta = prepare_domain_readback(
        op("utility_api", "ChangeMetaDataValueForCurrentGarment", ["season", ""]),
        "fabric_pbr_matches",
        native_import,
        {},
    )
    assert rb_empty_meta(None)["matched"] is False
    state["metadata"] = "season="
    assert rb_empty_meta(None)["matched"] is True

    # 7 & 8. SetGraphicStyleWidth & SetGraphicStyleHeight (descriptor field_get + numeric changed)
    class FakeDimsObj:
        def __init__(self, width: float, height: float) -> None:
            self._w = width
            self._h = height

        @property
        def width(self) -> float:
            return self._w

        @property
        def height(self) -> float:
            return self._h

    state["graphic_dims"] = FakeDimsObj(100.0, 120.0)
    rb_w = prepare_domain_readback(
        op("utility_api", "SetGraphicStyleWidth", [0, 150.0, False]),
        "graphic_placement_readback",
        native_import,
        {},
    )
    # Distinct C++ wrapper instance with identical numeric width => changed=False, matched=False!
    state["graphic_dims"] = FakeDimsObj(100.0, 120.0)
    res_unchanged = rb_w(None)
    assert res_unchanged["matched"] is False
    assert res_unchanged["changed"] is False
    state["graphic_dims"] = FakeDimsObj(150.0, 120.0)
    res_changed = rb_w(None)
    assert res_changed["matched"] is True
    assert res_changed["changed"] is True

    rb_h = prepare_domain_readback(
        op("utility_api", "SetGraphicStyleHeight", [0, 180.0, True]),
        "graphic_placement_readback",
        native_import,
        {},
    )
    assert rb_h(None)["matched"] is False
    state["graphic_dims"] = FakeDimsObj(150.0, 180.0)
    assert rb_h(None)["matched"] is True

    # 9. SetGraphicStyleBaseColorMapTextureDesaturation
    rb_d = prepare_domain_readback(
        op("utility_api", "SetGraphicStyleBaseColorMapTextureDesaturation", [0, 0, True]),
        "graphic_placement_readback",
        native_import,
        {},
    )
    assert rb_d(None)["matched"] is True
    state["graphic_name"] = ""
    res_d_empty = rb_d(None)
    assert res_d_empty["matched"] is False
    assert res_d_empty["changed"] is False
    state["graphic_name"] = "Chest_Logo"

    # 10..17. AutoGenerateGraphic*Map & DeleteGraphic*Map (4 PBR channels + false-positive guards)
    for token in ("Normal", "Roughness", "Opacity", "Displacement"):
        # Even if before was non-empty and autogen cleared it to "", MUST fail closed!
        state["graphic_maps"][token] = f"C:/tex/old_{token.lower()}.png"
        rb_gen_cleared = prepare_domain_readback(
            op("utility_api", f"AutoGenerateGraphic{token}Map", [0, 0]),
            "graphic_placement_readback",
            native_import,
            {},
        )
        state["graphic_maps"][token] = ""
        assert rb_gen_cleared(None)["matched"] is False

        rb_gen = prepare_domain_readback(
            op("utility_api", f"AutoGenerateGraphic{token}Map", [0, 0]),
            "graphic_placement_readback",
            native_import,
            {},
        )
        assert rb_gen(None)["matched"] is False
        state["graphic_maps"][token] = f"C:/tex/{token.lower()}.png"
        assert rb_gen(None)["matched"] is True

        rb_del = prepare_domain_readback(
            op("utility_api", f"DeleteGraphic{token}Map", [0, 0]),
            "graphic_placement_readback",
            native_import,
            {},
        )
        assert rb_del(None)["matched"] is False
        # Leaving a different non-empty path after delete MUST still fail closed!
        state["graphic_maps"][token] = f"C:/tex/other_{token.lower()}.png"
        assert rb_del(None)["matched"] is False
        state["graphic_maps"][token] = ""
        assert rb_del(None)["matched"] is True


def test_b1_missing_or_tampered_build_source_contract_refuses_md263_domain_packs(tmp_path):
    rt, _ = _load_full_263_runtime()
    no_contract = {k: v for k, v in rt.items() if k != "build_source_contract"}
    built_missing = policy.build_policy(no_contract, tmp_path / "no-src", missing_consumers())
    meta_missing = built_missing["inventory"]["md263_operational_domains"]
    assert meta_missing["eligible"] is False
    assert meta_missing["reason"] == "BUILD_SOURCE_IMPLEMENTATION_UNQUALIFIED"
    assert meta_missing["installed_domains"] == []
    assert "api.utility_api.Simulate" not in built_missing["bindings"]
    assert "api.utility_api.SetSimulationQuality" not in built_missing["bindings"]

    tampered = deepcopy(rt)
    tampered["build_source_contract"] = {"contract": "forged"}
    built_tampered = policy.build_policy(tampered, tmp_path / "tampered-src", missing_consumers())
    assert built_tampered["inventory"]["md263_operational_domains"]["eligible"] is False
    assert (
        built_tampered["inventory"]["md263_operational_domains"]["reason"]
        == "BUILD_SOURCE_IMPLEMENTATION_UNQUALIFIED"
    )


def test_b3_install_background_bridge_refuses_unknown_build_and_custom_263_dialog(
    tmp_path, monkeypatch
):
    rt, _ = _load_full_263_runtime()
    exe = tmp_path / "md.exe"
    exe.write_bytes(b"not executed")
    reg = tmp_path / "plugins.json"
    reg.write_text('{"plugins": []}', encoding="utf-8")

    monkeypatch.setattr(installer, "_protect_state", lambda path: True)
    monkeypatch.setattr(installer, "load_or_create_secret", lambda path: None)
    monkeypatch.setattr(installer, "build_native_bootstrap", lambda **kw: tmp_path / "starter.json")

    unknown = deepcopy(rt)
    unknown["md_build"] = "2026.1.999.00000"
    with pytest.raises(ValueError, match="QT_NATIVE_RUNTIME_UNQUALIFIED"):
        installer.install(
            destination=tmp_path / "inst-unknown",
            qt_dependencies=tmp_path,
            executable=exe,
            registration=reg,
            runtime=unknown,
            consumers=missing_consumers(),
        )

    with pytest.raises(ValueError, match="QT_RETOPOLOGY_UNQUALIFIED_CUSTOM_DIALOG_ON_263"):
        installer.install(
            destination=tmp_path / "inst-263-dlg",
            qt_dependencies=tmp_path,
            executable=exe,
            registration=reg,
            runtime=rt,
            retopology_dialog={"dialog": {"object_name": "a", "class_name": "b"}},
            consumers=missing_consumers(),
        )


def test_b1_residual_refused_baseline_builders_are_never_backfilled(tmp_path):
    """When baseline builders fail on .263, domain packs must NEVER backfill downgraded copies."""
    rt, is_real = _load_full_263_runtime()
    if not is_real:
        return
    mutated = deepcopy(rt)
    # Break fixture_bindings (AddFabric), internal_shape_bindings (extra overload),
    # pattern_dimension_bindings (extra overload), and advanced_primitive_bindings.trim (ImportTrim)
    for fn in mutated["modules"]["fabric_api"]["functions"]:
        if fn["name"] == "AddFabric":
            fn["signatures"] = ["AddFabric(arg0: int) -> str"]
    for fn in mutated["modules"]["pattern_api"]["functions"]:
        if fn["name"] == "CreateInternalShapeWithPoints":
            fn["signatures"].append("CreateInternalShapeWithPoints(arg0: int) -> int")
        if fn["name"] == "MovePatternPoint":
            fn["signatures"].append("MovePatternPoint(arg0: int) -> None")
    for fn in mutated["modules"]["import_api"]["functions"]:
        if fn["name"] == "ImportTrim":
            fn["signatures"].append("ImportTrim(arg0: str) -> None")

    built = policy.build_policy(mutated, tmp_path / "broken-baseline", missing_consumers())
    bindings = built["bindings"]
    reserved_skipped = set(
        built["inventory"]["md263_operational_domains"]["skipped_baseline_reserved"]
    )

    for refused_cap in (
        "api.fabric_api.ExportZFabW",
        "api.fabric_api.ReplaceFabric",
        "api.pattern_api.CreatePatternWithPoints",
        "api.pattern_api.CreateInternalShapeWithPoints",
        "api.pattern_api.MovePatternPoint",
        "api.import_api.ImportTrim",
    ):
        assert refused_cap not in bindings, f"{refused_cap} was silently backfilled!"
        assert refused_cap in reserved_skipped
