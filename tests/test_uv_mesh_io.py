"""Unit tests for WP-9: Mesh Topology, UV Packing/UDIM, Texture Baking & Full Format I/O."""

from __future__ import annotations

import json
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Any

import pytest

from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.docs_api import parse_signature
from marvd_mcp.shared.codec import digest
from marvd_mcp.uv_mesh_bindings import (
    EXPORT_USD_OPTION_FIELDS,
    IMPORT_ZPRJ_OPTION_FIELDS,
    UV_IO_IMPORT_EXPORT_OPTION_FIELDS,
    UV_MESH_IO_SPECS,
    uv_mesh_bindings,
)
from marvd_mcp.workflows.uv_mesh_io import (
    UvMeshAndIoRunner,
    tile_to_udim,
    udim_to_tile,
    validate_obj_uv_udim_bounds,
    verify_png_artifact,
)

REAL_MANIFEST_PATH = Path(
    r"C:\Users\lufth\AppData\Local\MarvD\capture-20261202-8304\01-runtime_manifest.response.json"
)


def _load_263_runtime_manifest() -> tuple[dict[str, Any], bool]:
    if REAL_MANIFEST_PATH.is_file():
        raw = json.loads(REAL_MANIFEST_PATH.read_text(encoding="utf-8"))
        result = raw["structuredContent"]["result"]
        return (
            {
                "md_build": "2026.1.263.59265",
                "python_abi": "cpython-311",
                "plugin_hash": "a" * 64,
                "modules": result["modules"],
                "option_types": result["option_types"],
            },
            True,
        )
    modules: dict[str, dict[str, Any]] = {}
    for spec in UV_MESH_IO_SPECS:
        mod = modules.setdefault(spec.module, {"available": True, "functions": []})
        existing = next((f for f in mod["functions"] if f["name"] == spec.function), None)
        if existing is None:
            mod["functions"].append({"name": spec.function, "signatures": [spec.signature]})
        else:
            existing["signatures"].append(spec.signature)
    option_types = [
        {"name": "ImportExportOption", "fields": list(UV_IO_IMPORT_EXPORT_OPTION_FIELDS)},
        {"name": "ExportUSDOption", "fields": list(EXPORT_USD_OPTION_FIELDS)},
        {"name": "ImportZPRJOption", "fields": list(IMPORT_ZPRJ_OPTION_FIELDS)},
    ]
    return (
        {
            "md_build": "2026.1.263.59265",
            "python_abi": "cpython-311",
            "plugin_hash": "c" * 64,
            "modules": modules,
            "option_types": option_types,
        },
        False,
    )


def _write_minimal_png(path: Path, *, width: int = 32, height: int = 32) -> Path:
    def chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            raw.extend(((x * 7) % 256, (y * 11) % 256, 128))
    idat = zlib.compress(bytes(raw))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    path.write_bytes(png)
    return path


def _write_minimal_zprj(path: Path) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("garment.xml", "<Project version='2026.1.263'/>")
    return path


def test_uv_mesh_io_specs_verbatim_against_263_manifest():
    runtime, is_real = _load_263_runtime_manifest()
    orig_fp = runtime_fingerprint(runtime)
    assert orig_fp is not None

    built = uv_mesh_bindings(runtime, profile_id="uv_mesh_io", strict_option_types=True)
    assert len(built) == len(UV_MESH_IO_SPECS)
    assert len(built) == 33

    # Exact MD .263 SDK typo spellings must be preserved verbatim.
    uv_pack = built["api.utility_api.UVPacking"]
    assert "_roationAngleOptions: List[int] = [0]" in uv_pack["signature"]
    bake = built["api.utility_api.BakeUVTextureW"]
    assert "bUseInifinteSeams" in bake["option_fields"]["ImportExportOption"]
    assert "unifiedTextureBakeRelateive" in bake["option_fields"]["ImportExportOption"]
    assert "bExportAnimation" not in bake["option_fields"]["ImportExportOption"]
    alembic = built["api.import_api.ImportAlembic"]
    assert "boolAlignBottonToGround" in alembic["option_fields"]["ImportAlembicOption"]

    for cap_id, record in built.items():
        parsed = parse_signature(record["signature"])
        assert parsed.status == "parsed", (
            f"Unparseable signature for {cap_id}: {record['signature']}"
        )
        assert parsed.name == record["function"]
        assert record["runtime_fingerprint"] == orig_fp
        expected_sha = digest({k: v for k, v in record.items() if k != "contract_sha256"})
        assert record["contract_sha256"] == expected_sha

    if is_real:
        assert len(runtime["option_types"]) == 88


def test_udim_tile_math_and_obj_uv_bounds_validator():
    assert udim_to_tile(1001) == (0, 0)
    assert udim_to_tile(1002) == (1, 0)
    assert udim_to_tile(1011) == (0, 1)
    assert tile_to_udim(1, 0) == 1002
    assert tile_to_udim(0, 1) == 1011

    with pytest.raises(ValueError, match="UDIM_TILE_INVALID"):
        udim_to_tile(1000)

    clean_udim_obj = """
    v 0 0 0
    v 10 0 0
    v 10 10 0
    v 0 10 0
    vt 0.05 0.05
    vt 0.95 0.05
    vt 0.95 0.95
    vt 0.05 0.95
    vt 1.05 0.10
    vt 1.90 0.10
    vt 1.90 0.90
    vt 1.05 0.90
    g bodice
    f 1/1 2/2 3/3 4/4
    g collar
    f 1/5 2/6 3/7 4/8
    """
    res = validate_obj_uv_udim_bounds(
        clean_udim_obj,
        expected_tiles={"bodice": (0, 0), "collar": (1, 0)},
    )
    assert res["passed"] is True
    assert res["observed_udims"] == [1001, 1002]
    assert res["violations"] == []

    # Out-of-tile leakage (vt u=1.04 inside tile (0,0) bodice) must fail!
    leaking_obj = """
    v 0 0 0
    v 10 0 0
    v 10 10 0
    vt 0.10 0.10
    vt 1.04 0.10
    vt 0.50 0.90
    g bodice
    f 1/1 2/2 3/3
    """
    leak_res = validate_obj_uv_udim_bounds(leaking_obj, expected_tiles={"bodice": (0, 0)})
    assert leak_res["passed"] is False
    assert any(v["reason"] == "UV_OUT_OF_EXPECTED_TILE" for v in leak_res["violations"])

    # Cross-tile face under allowed_udims={1001, 1002} must also be caught!
    cross_res = validate_obj_uv_udim_bounds(leaking_obj, allowed_udims={1001, 1002})
    assert cross_res["passed"] is False
    assert any(v["reason"] == "UV_FACE_CROSSES_UDIM_BOUNDARY" for v in cross_res["violations"])


class _MockUvIoSession:
    def __init__(self, *, corrupt_quad_readback: bool = False) -> None:
        self.calls: list[tuple[str, str, list[Any]]] = []
        self.mesh_types: dict[int, str] = {}
        self.corrupt_quad_readback = corrupt_quad_readback
        self.pattern_fabrics = {0: 0, 1: 0, 2: 1}
        self.uv_spaces: dict[int, str] = {}

    def call(self, op: dict[str, Any]) -> dict[str, Any]:
        mod, fn, args = op["module"], op["function"], op["args"]
        self.calls.append((mod, fn, list(args)))

        if (mod, fn) == ("pattern_api", "SetMeshTypeW"):
            self.mesh_types[int(args[0])] = str(args[1])
            return {"api_outcome": "success", "result": None}
        if (mod, fn) == ("pattern_api", "GetMeshCountByType"):
            idx = int(args[0])
            mt = self.mesh_types.get(idx, "Triangle")
            if mt == "Quad" and not self.corrupt_quad_readback:
                return {"api_outcome": "success", "result": {"Quad": "420", "Triangle": "12"}}
            return {"api_outcome": "success", "result": {"Quad": "0", "Triangle": "860"}}
        if (mod, fn) == ("pattern_api", "GetPatternCount"):
            return {"api_outcome": "success", "result": len(self.pattern_fabrics)}
        if (mod, fn) == ("fabric_api", "GetFabricIndexForPattern"):
            return {"api_outcome": "success", "result": self.pattern_fabrics[int(args[0])]}
        if (mod, fn) == ("utility_api", "UVPacking"):
            for idx in self.pattern_fabrics:
                self.uv_spaces[idx] = json.dumps({"udim": 1001, "tile": [0, 0]})
            return {"api_outcome": "success", "result": True}
        if (mod, fn) == ("pattern_api", "MovePatternsToUVSpace"):
            indices, tx, ty = args[0], int(args[1]), int(args[2])
            for idx in indices:
                self.uv_spaces[int(idx)] = json.dumps(
                    {"udim": tile_to_udim(tx, ty), "tile": [tx, ty]}
                )
            return {"api_outcome": "success", "result": json.dumps({"status": "success"})}
        if (mod, fn) == ("pattern_api", "FitPatternUVToUDIM"):
            idx, udim = int(args[0]), int(args[1])
            self.uv_spaces[idx] = json.dumps({"udim": udim})
            return {"api_outcome": "success", "result": True}
        if (mod, fn) == ("pattern_api", "MoveNonFabricObjectsToUVSpace"):
            return {"api_outcome": "success", "result": json.dumps({"status": "success"})}
        if (mod, fn) == ("pattern_api", "GetPatternUVSpace"):
            return {"api_outcome": "success", "result": self.uv_spaces.get(int(args[0]), "{}")}
        if (mod, fn) == ("utility_api", "BakeUVTextureW"):
            base = Path(str(args[0]))
            emitted = [
                _write_minimal_png(base.with_name("garment_diffuse.png"), width=64, height=64),
                _write_minimal_png(base.with_name("garment_normal.png"), width=64, height=64),
            ]
            return {"api_outcome": "success", "result": [str(p) for p in emitted]}
        if (mod, fn) == ("export_api", "ExportZPrjW"):
            target = Path(str(args[0]))
            _write_minimal_zprj(target)
            return {"api_outcome": "success", "result": str(target)}
        if (mod, fn) == ("utility_api", "ValidateCLOFileW"):
            return {
                "api_outcome": "success",
                "result": {"status": "valid", "version": "2026.1.263"},
            }
        if (mod, fn) == ("export_api", "ExportZPacW"):
            target = Path(str(args[0]))
            target.write_bytes(b" ZPAC   mock")
            return {"api_outcome": "success", "result": str(target)}
        if (mod, fn) in {
            ("export_api", "ExportOBJW"),
            ("export_api", "ExportFBXW"),
            ("export_api", "ExportUSDW"),
        }:
            target = Path(str(args[0]))
            target.write_text("# mock exported geometry\n", encoding="utf-8")
            return {"api_outcome": "success", "result": [str(target)]}
        raise AssertionError(f"Unexpected mock call: {mod}.{fn}({args})")


def test_runner_mesh_topology_quad_and_triangle_readback():
    session = _MockUvIoSession()
    runner = UvMeshAndIoRunner(session)

    quad_res = runner.set_mesh_topology([0, 1], mesh_type="Quad")
    assert quad_res["status"] == "ok"
    assert quad_res["patterns"][0]["quad_count"] == 420

    tri_res = runner.set_mesh_topology([0, 1], mesh_type="Triangle")
    assert tri_res["status"] == "ok"
    assert tri_res["patterns"][0]["triangle_count"] == 860
    assert tri_res["patterns"][0]["quad_count"] == 0

    # Fail closed if SetMeshTypeW("Quad") reads back 0 quads.
    bad_session = _MockUvIoSession(corrupt_quad_readback=True)
    with pytest.raises(ValueError, match="MESH_TOPOLOGY_READBACK_MISMATCH"):
        UvMeshAndIoRunner(bad_session).set_mesh_topology([0], mesh_type="Quad")


def test_runner_uv_packing_udim_bake_and_production_bundle(tmp_path):
    session = _MockUvIoSession()
    runner = UvMeshAndIoRunner(
        session,
        usd_normalizer=lambda p: {"status": "ok", "normalized_path": str(p)},
        consumers={"obj": lambda p: {"status": "pass", "file": p.name}},
    )

    # UDIM by fabric: fabric 0 -> 1001, fabric 1 -> 1002
    udim_res = runner.pack_uvs_and_udim(
        mode="udim_by_fabric",
        non_fabric_udim=1003,
        non_fabric_components=("Button", "Zipper"),
    )
    assert udim_res["status"] == "ok"
    assert udim_res["assigned_udims"] == {0: 1001, 1: 1001, 2: 1002}

    # Explicit UDIM mode
    exp_res = runner.pack_uvs_and_udim(
        mode="udim_explicit",
        pattern_indices=[0, 2],
        udim_map={0: 1001, 2: 1002},
    )
    assert exp_res["assigned_udims"] == {0: 1001, 2: 1002}

    # Bake PBR PNGs and verify PNG IHDR/IDAT integrity
    bake_res = runner.bake_pbr_textures(tmp_path / "bakes", size=2048, maps=("diffuse", "normal"))
    assert bake_res["status"] == "ok"
    assert len(bake_res["files"]) == 2
    assert all(f["width"] == 64 and f["height"] == 64 and f["valid"] for f in bake_res["files"])

    # Corrupt PNG must be rejected by verify_png_artifact
    bad_png = tmp_path / "corrupt.png"
    bad_png.write_bytes(b"not a png")
    with pytest.raises(ValueError, match=r"PNG_SIGNATURE_INVALID|IMAGE_ARTIFACT"):
        verify_png_artifact(bad_png)

    # Full production bundle export
    bundle = runner.export_production_bundle(
        tmp_path / "bundle",
        formats=("zprj", "zpac", "obj", "fbx", "usd"),
        stem="shirt",
        run_consumers=True,
    )
    assert bundle["status"] == "ok"
    assert bundle["formats"] == ["zprj", "zpac", "obj", "fbx", "usd"]
    assert bundle["zprj_validation"]["archive_inspection"]["status"] == "passed"
    assert bundle["usd_normalization"]["status"] == "ok"
    assert bundle["consumers"]["obj"]["status"] == "pass"


def test_uv_udim_negative_indices_and_runner_leak_rejection():
    # Negative OBJ vt indices in tile (0, 0) must resolve cleanly.
    neg_obj = """
    v 0 0 0
    v 10 0 0
    v 0 10 0
    vt 0.1 0.1
    vt 0.9 0.1
    vt 0.1 0.9
    o panel_a
    f 1/-3 2/-2 3/-1
    """
    ok = validate_obj_uv_udim_bounds(neg_obj, expected_tiles={"panel_a": (0, 0)})
    assert ok["passed"] is True
    assert ok["observed_udims"] == [1001]

    # Missing expected group must fail closed.
    missing = validate_obj_uv_udim_bounds(
        neg_obj, expected_tiles={"panel_a": (0, 0), "panel_missing": (1, 0)}
    )
    assert missing["passed"] is False
    assert any(v["reason"] == "EXPECTED_UV_GROUP_MISSING" for v in missing["violations"])

    # Runner must raise UV_UDIM_BOUNDS_VIOLATION if exported OBJ leaks out of tile 1001.
    session = _MockUvIoSession()
    runner = UvMeshAndIoRunner(session)
    leaking_single = """
    v 0 0 0
    v 10 0 0
    v 0 10 0
    vt -0.05 0.1
    vt 0.9 0.1
    vt 0.1 0.9
    g panel_a
    f 1/1 2/2 3/3
    """
    with pytest.raises(ValueError, match="UV_UDIM_BOUNDS_VIOLATION"):
        runner.pack_uvs_and_udim(mode="single_tile", obj_text=leaking_single)

    # Clean single-tile OBJ passes validation inside pack_uvs_and_udim.
    packed = runner.pack_uvs_and_udim(mode="single_tile", obj_text=neg_obj)
    assert packed["status"] == "ok"
    assert packed["obj_uv_validation"]["passed"] is True

    # Invalid bake size/maps must fail closed.
    with pytest.raises(ValueError, match="BAKE_TEXTURE_SIZE_INVALID"):
        runner.bake_pbr_textures(Path("."), size=777)
    with pytest.raises(ValueError, match="BAKE_MAPS_INVALID"):
        runner.bake_pbr_textures(Path("."), size=1024, maps=("specular_unknown",))
