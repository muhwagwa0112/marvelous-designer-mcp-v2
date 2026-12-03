"""Unit tests for WP-5: Fabric Catalog, .zfab Physics, PBR Materials, Textures & Substance."""

from __future__ import annotations

import enum
import io
import json
import struct
import zipfile
from pathlib import Path
from typing import Any

import pytest

from marvd_mcp import fabric_physics
from marvd_mcp.adapters.material_ops import (
    MaterialOpsError,
    build_material_property_options,
    build_object_browser_context,
    build_property_editor_context,
    build_transform_options,
    diff_fabric_readback,
    validate_hex_color,
    validate_rgba,
    verify_zfab_archive,
)
from marvd_mcp.contracts import runtime_fingerprint, validate_type
from marvd_mcp.docs_api import parse_signature, parse_type
from marvd_mcp.material_ops_bindings import (
    MATERIAL_OPS_SPECS,
    MATERIAL_PROPERTY_ENUM_TYPES,
    MATERIAL_PROPERTY_OPTION_FIELDS,
    PROPERTY_EDITOR_CONTEXT_FIELDS,
    TEXTURE_MAP_TARGET_ENUM,
    TRANSFORM_OPTIONS_FIELDS,
    material_ops_bindings,
)
from marvd_mcp.sdk_binding_builder import BindingSpec, build_verified_bindings
from marvd_mcp.shared.codec import NativeCodec, NativeEnum, NativeField, NativeType, digest
from marvd_mcp.workflows.material_ops import MaterialAuthoringRunner

MANIFEST_CACHE_PATH = Path(
    r"C:\Users\lufth\AppData\Local\MarvD\capture-20261202-8304\01-runtime_manifest.response.json"
)


def _write_valid_clo_zfab(
    path: Path,
    *,
    bending_weft: float = 40.0,
    bending_warp: float = 45.0,
    stretch_weft: float = 500000.0,
    stretch_warp: float = 550000.0,
    shear: float = 120000.0,
    thickness_mm: float = 0.55,
    density_gsm: float = 180.0,
    friction: float = 0.03,
) -> Path:
    """Create a real CLO v11 `.zfab` archive accepted by ``fabric_physics.write_physics``."""
    prefix = b" FAB        CLO " + struct.pack("<I", 11)
    density_native = density_gsm / fabric_physics.DENSITY_SCALE
    records = [
        ("fBuK", bending_weft),
        ("fBuK_v2", bending_weft),
        ("fBvK", bending_warp),
        ("fBvK_v2", bending_warp),
        ("fBhK", bending_weft),
        ("fSuK", stretch_weft),
        ("fSvK", stretch_warp),
        ("fHK", shear),
        ("fThickness", thickness_mm),
        ("fDensity", density_native),
        ("fFriction", friction),
        ("fIDS", 0.01),
    ]
    fab_payload = bytearray()
    for key, val in records:
        fab_payload.extend(key.encode("ascii"))
        fab_payload.extend(struct.pack("<f", val))

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("fabric.fab", bytes(fab_payload))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(prefix + buf.getvalue())
    return path


def _synthetic_263_runtime_from_specs(specs: tuple[BindingSpec, ...]) -> dict[str, Any]:
    grouped: dict[str, dict[str, list[str]]] = {}
    for spec in specs:
        grouped.setdefault(spec.module, {}).setdefault(spec.function, []).append(spec.signature)
    modules: dict[str, Any] = {}
    for mod_name, fn_map in grouped.items():
        funcs = []
        for fn_name, sigs in fn_map.items():
            if len(sigs) > 1:
                formatted = [f"{fn_name}(*args, **kwargs)"] + [
                    f"{i + 1}. {sig}" for i, sig in enumerate(sigs)
                ]
            else:
                formatted = list(sigs)
            funcs.append({"name": fn_name, "signatures": formatted})
        modules[mod_name] = {"available": True, "functions": funcs}
    option_types = [
        {"name": tname, "fields": sorted(fmap)}
        for tname, fmap in {
            **MATERIAL_PROPERTY_OPTION_FIELDS,
            "PropertyEditorContextOptions": PROPERTY_EDITOR_CONTEXT_FIELDS,
            "TransformOptions": TRANSFORM_OPTIONS_FIELDS,
        }.items()
    ]
    for ename, members in {
        **MATERIAL_PROPERTY_ENUM_TYPES,
        "TextureMapTarget": TEXTURE_MAP_TARGET_ENUM,
    }.items():
        option_types.append({"name": ename, "fields": [*members, "name", "value"]})
    return {
        "md_build": "2026.1.263.59265",
        "python_abi": "cpython-311",
        "plugin_hash": "b" * 64,
        "modules": modules,
        "option_types": option_types,
    }


def _load_263_runtime() -> tuple[dict[str, Any], bool]:
    if MANIFEST_CACHE_PATH.is_file():
        raw = json.loads(MANIFEST_CACHE_PATH.read_text(encoding="utf-8"))
        rt = dict(raw["structuredContent"]["result"])
        rt.setdefault("md_build", "2026.1.263.59265")
        rt.setdefault("python_abi", "cpython-311")
        rt.setdefault("plugin_hash", "b" * 64)
        return rt, True
    return _synthetic_263_runtime_from_specs(MATERIAL_OPS_SPECS), False


class _FakeMaterialSession:
    """Deterministic fake session simulating MD fabric catalog, .zfab I/O & PBR readbacks."""

    def __init__(self, initial_zfab: Path) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fabrics: dict[int, dict[str, Any]] = {
            0: {
                "name": "Default Cotton",
                "zfab": initial_zfab,
                "rgba": (1.0, 1.0, 1.0, 1.0),
                "material_type": 0,
                "maps": {},
                "normal_intensity": 10.0,
                "roughness_type": 0,
                "roughness_intensity": 60,
                "roughness_map_intensity": 50,
                "roughness_map_invert": False,
                "reflection_intensity": 0.2,
                "reflection_roughness": 0.6,
                "metalness": 0.0,
                "opacity": 1.0,
                "length": 1.25,
                "mapping_type": 0,
                "info": "Cotton Poplin",
                "information": {"Name": "Default Cotton"},
            }
        }
        self.current_fabric = 0
        self.pattern_fabric: dict[int, int] = {0: 0, 1: 0}
        self.drift_metalness: float | None = None

    def call(self, operation: dict[str, Any], *, timeout: float = 60.0) -> dict[str, Any]:
        self.calls.append(operation)
        fn = operation["function"]
        args = operation["args"]

        if fn == "AddFabricW":
            new_idx = max(self.fabrics) + 1
            self.fabrics[new_idx] = {
                **self.fabrics[0],
                "name": f"Fabric_{new_idx}",
                "zfab": Path(args[0]),
                "maps": {},
            }
            return {"status": "ok", "value": new_idx}
        if fn == "ReplaceFabric":
            self.fabrics[args[0]]["zfab"] = Path(args[1])
            return {"status": "ok", "value": True}
        if fn == "ExportZFabW":
            out_path = Path(args[0])
            src = self.fabrics[args[1]]["zfab"]
            out_path.write_bytes(src.read_bytes())
            return {"status": "ok", "value": str(out_path)}
        if fn == "SetFabricNameW":
            self.fabrics[args[0]]["name"] = args[1]
            return {"status": "ok", "value": None}
        if fn == "GetFabricNameW":
            return {"status": "ok", "value": self.fabrics[args[0]]["name"]}
        if fn == "GetFabricIndexW":
            for idx, item in self.fabrics.items():
                if item["name"] == args[0]:
                    return {"status": "ok", "value": idx}
            return {"status": "ok", "value": -1}
        if fn == "GetFabricInfoW":
            return {"status": "ok", "value": self.fabrics[args[0]]["info"]}
        if fn == "GetFabricInformationW":
            return {"status": "ok", "value": dict(self.fabrics[args[0]]["information"])}
        if fn == "GetFabricLength":
            return {"status": "ok", "value": self.fabrics[args[0]]["length"]}
        if fn == "GetFabricTextureMappingType":
            return {"status": "ok", "value": self.fabrics[args[0]]["mapping_type"]}
        if fn == "GetFabricCount":
            return {"status": "ok", "value": len(self.fabrics)}
        if fn == "GetCurrentFabricIndex":
            return {"status": "ok", "value": self.current_fabric}
        if fn == "GetPrimaryFabric":
            return {"status": "ok", "value": 0}
        if fn == "GetFabricStyleNameList":
            return {
                "status": "ok",
                "value": [self.fabrics[i]["name"] for i in sorted(self.fabrics)],
            }
        if fn == "AssignFabricToPattern":
            self.pattern_fabric[args[1]] = args[0]
            return {"status": "ok", "value": True}
        if fn == "GetFabricIndexForPattern":
            return {"status": "ok", "value": self.pattern_fabric[args[0]]}
        if fn == "SetFabricPBRMaterialBaseColor":
            if len(args) == 6:
                self.fabrics[args[0]]["rgba"] = (args[2], args[3], args[4], args[5])
            return {"status": "ok", "value": True}
        if fn == "GetFabricPBRMaterialBaseColor":
            return {"status": "ok", "value": self.fabrics[args[0]]["rgba"]}
        if fn == "SetMaterialType":
            self.fabrics[args[0]]["material_type"] = args[2]
            return {"status": "ok", "value": None}
        if fn == "GetMaterialType":
            return {"status": "ok", "value": self.fabrics[args[0]]["material_type"]}
        map_setters = {
            "SetBaseTextureMapImageGivenFilePathW": "base",
            "SetNormalMapImageGivenFilePathW": "normal",
            "SetRoughnessMapImageGivenFilePathW": "roughness",
            "SetMetalnessMapImageGivenFilePathW": "metalness",
            "SetOpacityMapImageGivenFilePathW": "opacity",
            "SetDisplacementMapImageGivenFilePathW": "displacement",
        }
        if fn in map_setters:
            self.fabrics[args[1]]["maps"][map_setters[fn]] = args[0]
            return {"status": "ok", "value": None}
        map_getters = {
            "GetBaseTextureMapImageFilePathW": "base",
            "GetNormalMapImageFilePathW": "normal",
            "GetRoughnessMapImageFilePathW": "roughness",
            "GetMetalnessMapImageFilePathW": "metalness",
            "GetOpacityMapImageFilePathW": "opacity",
            "GetDisplacementMapImageFilePathW": "displacement",
        }
        if fn in map_getters:
            return {"status": "ok", "value": self.fabrics[args[0]]["maps"].get(map_getters[fn], "")}
        if fn == "SetNormalMapIntensity":
            self.fabrics[args[0]]["normal_intensity"] = args[2]
            return {"status": "ok", "value": None}
        if fn == "GetNormalMapIntensity":
            return {"status": "ok", "value": self.fabrics[args[0]]["normal_intensity"]}
        if fn == "SetRoughnessValueIntensity":
            self.fabrics[args[0]]["roughness_intensity"] = args[2]
            return {"status": "ok", "value": None}
        if fn == "GetRoughnessValueIntensity":
            return {"status": "ok", "value": self.fabrics[args[0]]["roughness_intensity"]}
        if fn == "SetMetalness":
            self.fabrics[args[0]]["metalness"] = args[2]
            return {"status": "ok", "value": None}
        if fn == "GetMetalness":
            val = (
                self.drift_metalness
                if self.drift_metalness is not None
                else self.fabrics[args[0]]["metalness"]
            )
            return {"status": "ok", "value": val}
        if fn == "SetOpacityIntensity":
            self.fabrics[args[0]]["opacity"] = args[2]
            return {"status": "ok", "value": None}
        if fn == "GetOpacityIntensity":
            return {"status": "ok", "value": self.fabrics[args[0]]["opacity"]}
        if fn == "SetMaterialTextureTransformations":
            return {"status": "ok", "value": None}
        if fn in ("ImportSubstanceFileW", "ImportSubstanceFileAsFaceTypeW"):
            return {"status": "ok", "value": True}
        if fn in ("SetSubstancePreset", "SetSubstanceResolution"):
            return {"status": "ok", "value": None}
        if fn == "CreateZfabFromTextures":
            _write_valid_clo_zfab(Path(args[0]))
            return {"status": "ok", "value": True}
        if fn == "TransformAOPOnFabric":
            return {"status": "ok", "value": json.dumps({"status": "success", "applied": True})}
        return {"status": "ok", "value": None}


def test_material_ops_bindings_match_263_runtime_manifest_strict():
    runtime, from_cache = _load_263_runtime()
    built = material_ops_bindings(runtime, profile_id="material_ops", strict_option_types=True)
    expected_fp = runtime_fingerprint(runtime)
    assert expected_fp is not None
    assert len(built) == len(MATERIAL_OPS_SPECS)

    unique_fns = {(rec["module"], rec["function"]) for rec in built.values()}
    assert len(unique_fns) == 97

    for cap_id, rec in built.items():
        parsed = parse_signature(rec["signature"])
        assert parsed.status == "parsed", f"Unparsed signature for {cap_id}: {rec['signature']}"
        assert parsed.name == rec["function"]
        assert rec["runtime_fingerprint"] == expected_fp
        expected_sha = digest({k: v for k, v in rec.items() if k != "contract_sha256"})
        assert rec["contract_sha256"] == expected_sha

    # ExportFabric / ExportFabricW are modal hazards and must never be bound
    assert "api.fabric_api.ExportFabric" not in built
    assert "api.fabric_api.ExportFabricW" not in built

    # Both overloads of SetFabricPBRMaterialBaseColor bound
    assert "api.fabric_api.SetFabricPBRMaterialBaseColor.rgba" in built
    assert "api.fabric_api.SetFabricPBRMaterialBaseColor.hex" in built

    # Nested MaterialPropertyOptions schema verified verbatim
    set_mat = built["api.utility_api.SetMaterialProperties"]
    assert set_mat["return_rule"] == "JsonSuccessPayload"
    for nested_type in (
        "ObjectBrowserContextOptions",
        "MaterialPropertyOptions",
        "MaterialFaceOptions",
        "MaterialBaseColorOptions",
        "MaterialBaseColorMapOptions",
        "MaterialMapTransformationOptions",
        "MaterialNormalMapOptions",
        "MaterialRoughnessOptions",
        "MaterialReflectionOptions",
        "MaterialMetalnessMapOptions",
        "MaterialOpacityOptions",
        "MaterialOpacityMapOptions",
        "MaterialDisplacementMapOptions",
        "MaterialContextOptions",
    ):
        assert nested_type in set_mat["option_fields"]

    # Fail-closed check: unknown nested option field rejected when strict_option_types=True
    bad_spec = (
        BindingSpec(
            module="utility_api",
            function="SetMaterialTextureTransformations",
            signature=built["api.utility_api.SetMaterialTextureTransformations"]["signature"],
            effects=("scene_read", "scene_write"),
            return_rule="VoidReadback",
            option_fields={"TransformOptions": {"angle": "float", "notARealField": "float"}},
        ),
    )
    with pytest.raises(ValueError, match="RUNTIME_OPTION_FIELDS_UNKNOWN"):
        build_verified_bindings(
            runtime, bad_spec, profile_id="material_ops", strict_option_types=True
        )

    if MANIFEST_CACHE_PATH.is_file():
        assert from_cache is True


def test_color_validation_and_nested_material_property_options_codec():
    assert validate_rgba((0.1, 0.2, 0.3, 1.0)) == (0.1, 0.2, 0.3, 1.0)
    for bad_rgba in (
        (1.2, 0.0, 0.0, 1.0),
        (-0.1, 0.0, 0.0, 1.0),
        (True, 0.0, 0.0, 1.0),
        (0.5, 0.5),
    ):
        with pytest.raises(MaterialOpsError):
            validate_rgba(bad_rgba)  # type: ignore[arg-type]

    assert validate_hex_color("#0af") == "#00AAFF"
    assert validate_hex_color("#1b2c3d") == "#1B2C3D"
    assert validate_hex_color("#1b2c3dff") == "#1B2C3DFF"
    for bad_hex in ("123456", "#12345", "#GGGGGG", ""):
        with pytest.raises(MaterialOpsError):
            validate_hex_color(bad_hex)

    # 4-level nested MaterialPropertyOptions encoding
    mat_opts = build_material_property_options(
        material_type=0,
        physical_preset="Cotton_Poplin",
        physical_thickness_mm=0.45,
        target_component="COMPONENT_FRONT",
        front={
            "type": 0,
            "base_color": {
                "color_hex_or_name": "#1a2b3c",
                "map": {
                    "has_map": True,
                    "image_path": "C:/tex/navy.png",
                    "transformation": {"width_mm": 120.0, "height_mm": 120.0, "angle": 15.0},
                },
            },
            "reflection": {
                "metalness": 0.05,
                "reflection_intensity": 0.25,
                "roughness": {"has_map": True, "image_path": "C:/tex/rough.png", "invert": False},
            },
        },
    )
    validate_type(
        mat_opts,
        parse_type("Marvelous::MaterialPropertyOptions"),
        tuple(MATERIAL_PROPERTY_OPTION_FIELDS),
    )

    # Roundtrip 4-level nested MaterialPropertyOptions through NativeCodec!
    class TargetComp(enum.IntEnum):
        COMPONENT_FRONT = 0

    def _make_stub_type(name: str, field_names: tuple[str, ...]):
        cls = type(name, (), {"__init__": lambda self: None})
        native_fields = tuple(
            NativeField(
                fname,
                lambda o, k=fname: getattr(o, k),
                lambda v: None,
                lambda o, v, k=fname: setattr(o, k, v),
            )
            for fname in field_names
        )
        return cls, NativeType(name, cls, native_fields, cls)

    registrations = []
    for tname, fmap in MATERIAL_PROPERTY_OPTION_FIELDS.items():
        if tname == "ObjectBrowserContextOptions":
            continue
        _, reg = _make_stub_type(tname, tuple(fmap))
        registrations.append(reg)
    codec = NativeCodec(
        tuple(registrations),
        (NativeEnum("MaterialTargetComponent", TargetComp, dict(TargetComp.__members__)),),
    )
    decoded = codec.decode(mat_opts)
    assert decoded.physical_preset == "Cotton_Poplin"
    assert decoded.contextOptions.targetComponent is TargetComp.COMPONENT_FRONT
    assert decoded.front.base_color.color_hex_or_name == "#1A2B3C"
    assert decoded.front.base_color.map.transformation.width_mm == 120.0
    assert decoded.front.reflection.roughness.invert is False

    # Context & Transform builders
    ob_ctx = build_object_browser_context(object_type="OB_TYPE_FABRIC", colorway_index=0)
    pe_ctx = build_property_editor_context(map_type="TEXTURE_MAP_NORMAL", material_side=0)
    tx_opts = build_transform_options(
        width_mm=80.0, height_mm=80.0, angle=45.0, aspect_ratio_fixed=True
    )
    validate_type(
        ob_ctx,
        parse_type("Marvelous::ObjectBrowserContextOptions"),
        ("ObjectBrowserContextOptions",),
    )
    validate_type(
        pe_ctx,
        parse_type("Marvelous::PropertyEditorContextOptions"),
        ("PropertyEditorContextOptions",),
    )
    validate_type(tx_opts, parse_type("Marvelous::TransformOptions"), ("TransformOptions",))


def test_verify_zfab_archive_and_diff_fabric_readback(tmp_path):
    valid_zfab = _write_valid_clo_zfab(tmp_path / "poplin.zfab", density_gsm=210.0)
    verified = verify_zfab_archive(valid_zfab)
    assert verified["has_clo_header"] is True
    assert verified["has_fab_entry"] is True
    assert verified["physics_fields"]["density_gsm"] == pytest.approx(210.0, rel=1e-4)

    bad_zfab = tmp_path / "corrupt.zfab"
    bad_zfab.write_bytes(b"NOT_A_ZIP_ARCHIVE")
    with pytest.raises(MaterialOpsError) as exc_info:
        verify_zfab_archive(bad_zfab)
    assert exc_info.value.reason_code == "ZFAB_ARCHIVE_INVALID"

    with pytest.raises(MaterialOpsError) as exc_info:
        verify_zfab_archive(tmp_path / "missing.zfab")
    assert exc_info.value.reason_code == "ZFAB_ARCHIVE_MISSING"

    # Readback diff detects float drift, bool/int mismatch, path mismatch & missing field
    diff_ok = diff_fabric_readback(
        {
            "name": "Navy Poplin",
            "base_color_rgba": (0.1, 0.2, 0.4, 1.0),
            "metalness": 0.05,
            "maps": {"base": r"C:\tex\navy.png"},
        },
        {
            "name": "Navy Poplin",
            "base_color_rgba": (0.10005, 0.2, 0.4, 1.0),
            "metalness": 0.05,
            "maps": {"base": "c:/tex/navy.png"},
        },
        tol=1e-4,
    )
    assert diff_ok["matched"] is True

    diff_bad = diff_fabric_readback(
        {"metalness": 0.05, "roughness_map_invert": False, "opacity": 0.9},
        {"metalness": 0.25, "roughness_map_invert": 0},
        tol=1e-4,
    )
    assert diff_bad["matched"] is False
    bad_fields = {m["field"] for m in diff_bad["mismatches"]}
    assert bad_fields == {"metalness", "roughness_map_invert", "opacity"}


def test_material_authoring_runner_live_physics_pbr_substance_and_readback_mismatch(tmp_path):
    base_zfab = _write_valid_clo_zfab(
        tmp_path / "base_cotton.zfab", bending_weft=40.0, density_gsm=180.0
    )
    session = _FakeMaterialSession(base_zfab)
    runner = MaterialAuthoringRunner(session, staging_root=tmp_path / "staging")

    # 1. Create fabric with .zfab physics overrides, PBR maps, scalars, transform & assignment
    diffuse_png = tmp_path / "navy_diffuse.png"
    normal_png = tmp_path / "navy_normal.png"
    diffuse_png.write_bytes(b"\x89PNG\r\n\x1a\n")
    normal_png.write_bytes(b"\x89PNG\r\n\x1a\n")

    created = runner.create_or_update_fabric(
        "Navy Ribbed Knit",
        base_zfab=base_zfab,
        physics_overrides={"bending_weft": 25.0, "density_gsm": 260.0},
        base_color_rgba=(0.08, 0.14, 0.28, 1.0),
        material_type=0,
        maps={"base": diffuse_png, "normal": normal_png},
        normal_intensity=18.0,
        roughness_intensity=72,
        metalness=0.02,
        opacity=1.0,
        texture_transform={"width_mm": 100.0, "height_mm": 100.0, "angle": 0.0},
        assign_to_patterns=(0, 1),
    )
    assert created["status"] == "ok"
    assert created["fabric_index"] == 1
    assert created["readback_diff"]["matched"] is True
    assert created["physics"]["after"]["bending_weft"] == pytest.approx(25.0, rel=1e-4)
    assert created["physics"]["after"]["density_gsm"] == pytest.approx(260.0, rel=1e-4)
    assert created["observed"]["pattern_assignments"] == {"0": 1, "1": 1}

    # 2. PBR readback mismatch detection fails closed
    session.drift_metalness = 0.88
    with pytest.raises(MaterialOpsError) as exc_info:
        runner.create_or_update_fabric(
            "Navy Ribbed Knit",
            fabric_index=1,
            metalness=0.05,
        )
    assert exc_info.value.reason_code == "FABRIC_READBACK_MISMATCH"
    assert exc_info.value.details["mismatches"][0]["field"] == "metalness"
    session.drift_metalness = None

    # 3. Live .zfab physics apply (ExportZFabW -> write_physics -> ReplaceFabric -> re-export)
    live_phys = runner.apply_fabric_physics_live(
        0,
        set_values={"thickness_mm": 0.9, "density_gsm": 310.0},
        scale={"bending": 1.5},
        verify_reexport=True,
    )
    assert live_phys["status"] == "ok"
    assert live_phys["after"]["thickness_mm"] == pytest.approx(0.9, rel=1e-4)
    assert live_phys["after"]["density_gsm"] == pytest.approx(310.0, rel=1e-4)
    assert live_phys["after"]["bending_weft"] == pytest.approx(60.0, rel=1e-4)
    assert live_phys["source_sha256"] != live_phys["target_sha256"]
    # Ensure ExportFabricW (modal hazard) was NEVER called
    assert not any(c["function"] in {"ExportFabric", "ExportFabricW"} for c in session.calls)

    # 4. Substance import with preset & resolution
    sbsar = tmp_path / "denim.sbsar"
    sbsar.write_bytes(b"SBSAR")
    sub = runner.import_substance_material(1, sbsar, preset=2, resolution=1024)
    assert sub["status"] == "ok"
    assert sub["preset"] == 2
    with pytest.raises(MaterialOpsError) as exc_info:
        runner.import_substance_material(1, tmp_path / "wrong.png")
    assert exc_info.value.reason_code == "INVALID_SUBSTANCE_PATH"

    # 5. Create .zfab package — verifies exact MD .263 7-arg texture channel order!
    out_zfab = tmp_path / "packaged.zfab"
    pkg = runner.create_zfab_package(
        out_zfab,
        diffuse="C:/tex/diff.png",
        normal="C:/tex/norm.png",
        displacement="C:/tex/disp.png",
        opacity="C:/tex/opac.png",
        roughness="C:/tex/rough.png",
        metalness="C:/tex/metal.png",
    )
    assert pkg["status"] == "ok"
    create_call = next(c for c in session.calls if c["function"] == "CreateZfabFromTextures")
    assert create_call["args"] == [
        str(out_zfab),
        "C:/tex/diff.png",
        "C:/tex/norm.png",
        "C:/tex/disp.png",
        "C:/tex/opac.png",
        "C:/tex/rough.png",
        "C:/tex/metal.png",
    ]

    # 6. AOP texture transform
    aop = runner.transform_aop_texture(1, width_percent=125.0, height_percent=125.0, angle=30.0)
    assert aop["status"] == "ok"
    assert aop["response"]["applied"] is True

    # 7. Material inventory
    inv = runner.get_material_inventory(pattern_indices=(0, 1))
    assert inv["fabric_count"] == 2
    assert inv["pattern_assignments"] == {0: 1, 1: 1}


def test_material_ops_synthetic_fallback_and_additional_edge_cases(tmp_path):
    # Synthetic CI fallback runtime compiles all WP-5 specs with strict_option_types=True
    synth_rt = _synthetic_263_runtime_from_specs(MATERIAL_OPS_SPECS)
    built = material_ops_bindings(synth_rt, strict_option_types=True)
    assert len(built) == len(MATERIAL_OPS_SPECS)

    # Validation edge cases for transform & property editor builders
    with pytest.raises(MaterialOpsError) as exc_info:
        build_transform_options()
    assert exc_info.value.reason_code == "EMPTY_TRANSFORM_OPTIONS"

    with pytest.raises(MaterialOpsError) as exc_info:
        build_transform_options(width_mm=-5.0)
    assert exc_info.value.reason_code == "INVALID_TRANSFORM_DIMENSION"

    with pytest.raises(MaterialOpsError) as exc_info:
        build_property_editor_context(map_type="INVALID_MAP")
    assert exc_info.value.reason_code == "INVALID_TEXTURE_MAP_TARGET"

    with pytest.raises(MaterialOpsError) as exc_info:
        build_property_editor_context(material_side=9)
    assert exc_info.value.reason_code == "INVALID_MATERIAL_SIDE"

    # Update existing fabric via base_color_hex + live physics_overrides (no base_zfab) + face_type
    base_zfab = _write_valid_clo_zfab(tmp_path / "base.zfab", density_gsm=160.0)
    session = _FakeMaterialSession(base_zfab)
    runner = MaterialAuthoringRunner(session, staging_root=tmp_path / "stage")

    updated = runner.create_or_update_fabric(
        "Updated Twill",
        fabric_index=0,
        physics_overrides={"density_gsm": 240.0},
        base_color_hex="#224466",
    )
    assert updated["status"] == "ok"
    assert updated["physics"]["after"]["density_gsm"] == pytest.approx(240.0, rel=1e-4)
    assert any(
        c["capability_id"] == "api.fabric_api.SetFabricPBRMaterialBaseColor.hex"
        for c in session.calls
    )

    sbsar = tmp_path / "wool.sbsar"
    sbsar.write_bytes(b"SBSAR")
    sub_face = runner.import_substance_material(0, sbsar, face_type="Front")
    assert sub_face["face_type"] == "Front"
    assert any(c["function"] == "ImportSubstanceFileAsFaceTypeW" for c in session.calls)
