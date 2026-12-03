"""Regression tests for every remaining MD 2026.1.263 boundary resolved in the completion pass."""

from __future__ import annotations

import asyncio
import json
import struct
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp import (
    avatar_arrange_bindings,
    hardware_bindings,
    material_ops_bindings,
    pattern_ops_bindings,
    physics_bindings,
    sewing_ops_bindings,
    uv_mesh_bindings,
    visual_bindings,
)
from marvd_mcp.sdk_binding_builder import BindingSpec
from marvd_mcp.shared import api_returns as ar
from marvd_mcp.shared import desktop as desktop_mod
from marvd_mcp.shared import domain_readbacks as dr
from marvd_mcp.shared import native_grainline as grain
from marvd_mcp.shared import native_pattern_binding as binding
from marvd_mcp.shared import native_semantic_arrangement as arr
from marvd_mcp.shared.codec import canonical_bytes, digest
from marvd_mcp.workflows.visual import VisualCaptureRunner


def _write_distinct_png(path: Path, seed: int, size: int = 80) -> Path:
    """Create a valid non-blank PNG image whose bytes depend on ``seed``."""
    raw_rows = bytearray()
    for y in range(size):
        raw_rows.append(0)  # filter byte
        for x in range(size):
            r = (x * 3 + seed * 37) % 256
            g = (y * 5 + seed * 73) % 256
            b = ((x ^ y) + seed * 19) % 256
            raw_rows.extend((r, g, b))

    def chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows))
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_all_wp2_to_wp9_binding_specs_have_authoring_return_contracts():
    """Every compiled WP-2..WP-9 BindingSpec MUST be callable in authoring mode."""
    mods = (
        visual_bindings,
        pattern_ops_bindings,
        sewing_ops_bindings,
        material_ops_bindings,
        physics_bindings,
        hardware_bindings,
        avatar_arrange_bindings,
        uv_mesh_bindings,
    )
    total = 0
    missing = []
    for mod in mods:
        for val in vars(mod).values():
            if isinstance(val, tuple) and val and isinstance(val[0], BindingSpec):
                for spec in val:
                    total += 1
                    rule = ar.resolve_return_contract(spec.module, spec.function, spec.signature)
                    if not ar.return_contract_available(spec.module, spec.function, rule):
                        missing.append((spec.module, spec.function, spec.return_rule, rule))
    assert total >= 648
    assert missing == []


def test_grainline_negative_angle_mod360_readback():
    """SetPatternPieceGrainDirection(-45) -> GetPatternPieceGrainDirection() == 315.0 passes."""

    def _get_grain(idx: int) -> float:
        return 315.0

    _get_grain.__doc__ = "GetPatternPieceGrainDirection(arg0: int) -> float"
    fake_mod = SimpleNamespace(GetPatternPieceGrainDirection=_get_grain)
    post = ar.verify_void_return(
        {
            "module": "pattern_api",
            "function": "SetPatternPieceGrainDirection",
            "args": [0, -45.0],
            "kwargs": {},
        },
        None,
        "VoidReadback",
        lambda _m: fake_mod,
        lambda _op: 315.0,
    )
    assert post["state"] == "passed"


def test_set_view_point_accepts_md_personal_unset_minus_one():
    """MD Personal .263 returns -1 from GetViewPoint() when no render viewpoint is active."""
    fake_util = SimpleNamespace(GetViewPoint=lambda: -1)
    readback = dr.prepare_domain_readback(
        {
            "kind": "api",
            "module": "utility_api",
            "function": "SetViewPoint",
            "args": [2],
            "kwargs": {},
        },
        "pattern_property_matches",
        lambda _m: fake_util,
        {},
    )
    res = readback(None)
    assert res["matched"] is True


def test_capture_turntable_uses_native_1arg_and_resizes(tmp_path):
    """When 5-arg ExportTurntableImagesW returns [], 1-arg ExportTurntableImages(N) succeeds."""
    md_temp = tmp_path / "md_temp"
    out_root = tmp_path / "out"
    emitted_src = [
        _write_distinct_png(md_temp / f"output_{i}.png", i + 1, size=128) for i in range(4)
    ]

    calls = []

    class FakeSession:
        def call(self, op, timeout=120.0):
            calls.append((op["function"], op["args"]))
            if op["function"] == "ExportTurntableImagesW":
                return {"status": "error", "reason_code": "EMPTY_ARTIFACT_SET", "result": []}
            if op["function"] == "ExportTurntableImages":
                return {"status": "ok", "result": [str(p) for p in emitted_src]}
            raise AssertionError(f"Unexpected call: {op}")

    runner = VisualCaptureRunner(FakeSession(), output_root=out_root)
    result = runner.capture_turntable(
        out_root / "spin.png", count=4, width=96, height=96, start_index=0
    )
    assert result["turntable_source"] == "native_turntable_1arg"
    assert result["distinct_frame_hashes"] == 4
    assert len(result["files"]) == 4
    for fpath in result["files"]:
        assert Path(fpath).is_file()
        assert result["dimensions"][fpath] == {"width": 96, "height": 96}


def test_render_raytraced_auto_zcmr_edition_diagnostic_and_snapshot_fallback(tmp_path):
    """Auto-ZCMR detects MD Personal missing V-Ray cleanly and supports snapshot fallback."""
    out_root = tmp_path / "render"
    out_root.mkdir()

    class FakeSession:
        def call(self, op, timeout=120.0):
            fn = op["function"]
            if fn in {"SetRenderingProperties", "SetViewPoint", "SetZoomView", "Refresh3DWindow"}:
                return {"status": "ok", "result": None}
            if fn == "ExportRenderingImageForCustomView":
                return {"status": "error", "reason_code": "EMPTY_RETURN_PATH", "result": ""}
            if fn == "GenerateZcmrFrom3DWindow":
                zcmr = Path(op["args"][0])
                zcmr.write_bytes(b"ZCMR_FAKE_HEADER")
                return {"status": "ok", "result": [str(zcmr)]}
            if fn == "ExportRenderingImageForZcmrFile":
                return {"status": "error", "reason_code": "EMPTY_RETURN_PATH", "result": ""}
            if fn == "ExportSnapshot3DW":
                dst = Path(op["args"][0])
                _write_distinct_png(dst, seed=9, size=100)
                return {"status": "ok", "result": [[str(dst)]]}
            raise AssertionError(f"Unexpected call: {op}")

    runner = VisualCaptureRunner(FakeSession(), output_root=out_root)
    with pytest.raises(ValueError, match="VISUAL_RAYTRACE_UNAVAILABLE_IN_EDITION"):
        runner.render_raytraced(
            out_root / "r1.png",
            auto_zcmr_from_3d_window=True,
            view_point="front",
            fallback_to_snapshot_3d=False,
        )

    fb = runner.render_raytraced(
        out_root / "r2.png",
        auto_zcmr_from_3d_window=True,
        view_point="front",
        fallback_to_snapshot_3d=True,
    )
    assert fb["render_source"] == "viewport_snapshot_fallback"
    assert Path(fb["file"]).is_file()


def test_installed_md263_grainline_and_arrangement_calibrations():
    """Verify .263 installed physical calibrations for grainline and Mia/Luka landmarks."""
    bases = [b for b in grain.installed_angle_bases() if b.md_build == "2026.1.263.59265"]
    assert len(bases) == 1
    assert bases[0].zero_axis == (0.0, 1.0)
    assert bases[0].positive_rotation == "counterclockwise"
    assert bases[0].period_degrees == 360

    frames = [f for f in arr.installed_landmark_frames() if f.md_build == "2026.1.263.59265"]
    assert {f.avatar_ref for f in frames} == {"Mara_09_eye_Joint", "MV2_Thomas_1_eye_Joint"}
    for frame in frames:
        assert frame.scope_sha256 == ""
        landmarks = arr._landmarks(frame)
        assert "front_chest" in landmarks and "back_chest" in landmarks
        assert len(landmarks) == 10
        assert landmarks["front_chest"]["native_base_position"] == [50, 75, 50]
        # Zero offset at front_chest must map to native_base_position [50, 75, 50] and ori=180
        lm, pos, ori, _target = arr.placement_values(
            {
                "avatar_ref": frame.avatar_ref,
                "avatar_landmark": "front_chest",
                "offset_mm": [0, 0, 0],
                "rotation_degrees": [0, 0, 0],
                "layer": 0,
            },
            frame,
        )
        assert lm["arrangement_name"] == "Body_Front_Center_2"
        assert pos == [50, 75, 50]
        assert ori == 180
        # +20 mm radial outward maps to +10 native Z -> [50, 75, 60]
        _, pos2, _, _ = arr.placement_values(
            {
                "avatar_ref": frame.avatar_ref,
                "avatar_landmark": "front_chest",
                "offset_mm": [0, 0, 20],
                "rotation_degrees": [0, 0, 0],
                "layer": 0,
            },
            frame,
        )
        assert pos2 == [50, 75, 60]


def test_desktop_isolation_diagnostics(monkeypatch):
    """Verify isolated-desktop helper and smoke_native_bootstrap_263 precondition check."""
    assert desktop_mod.is_isolated_desktop("Default") == (False, "Default")
    assert desktop_mod.is_isolated_desktop("exebox-ABC") == (True, "exebox-ABC")

    from scripts import smoke_native_bootstrap_263 as smoke

    monkeypatch.setattr(smoke, "is_isolated_desktop", lambda: (True, "exebox-TEST"))
    pre = smoke.check_preconditions(
        runtime_manifest=Path("missing.json"),
        qt_bundle=Path("missing"),
        dry_run=True,
    )
    assert pre["status"] == "blocked_isolated_desktop"
    assert pre["reason_code"] == "NATIVE_BOOTSTRAP_DESKTOP_ISOLATED:exebox-TEST"


def test_server_visual_capture_adapts_nested_native_dto(tmp_path, monkeypatch):
    """server.py md_visual_capture must serialize $codec=native into nested {$type, fields}."""
    from marvd_mcp.runtime_context import RuntimeContext
    from marvd_mcp.server import create_server

    captured_calls = []
    out_dir = tmp_path / "vis"
    out_dir.mkdir()

    class StubEngine:
        def __init__(self, context):
            self.context = context

        def api_invoke(self, module, function, args, kwargs, **extra):
            captured_calls.append((module, function, args))
            if function == "SetRenderingProperties":
                # Must be nested {"$type": ..., "fields": {...}}, never flat!
                dto = args[0]
                assert set(dto) == {"$type", "fields"}
                assert isinstance(dto["fields"], dict) and "m_MaxRenderTime" in dto["fields"]
                return {"status": "ok", "result": None}
            if function == "ExportRenderingImageForCustomView":
                dst = Path(args[0])
                _write_distinct_png(dst, seed=3, size=80)
                return {"status": "ok", "result": str(dst)}
            return {"status": "ok", "result": None}

    ctx = RuntimeContext(state_root=tmp_path, output_roots=(tmp_path,), mode="windows_legacy")
    import marvd_mcp.server as srv_mod

    monkeypatch.setattr(srv_mod, "Engine", StubEngine)
    mcp = create_server(ctx)
    tool = mcp._tool_manager._tools["md_visual_capture"].fn
    res = asyncio.run(tool(mode="render", output_dir=str(out_dir), max_render_time=12.0))
    assert res["status"] == "ok", res
    assert any(fn == "SetRenderingProperties" for _, fn, _ in captured_calls)
    _ = (binding, canonical_bytes, digest, json)


def test_pattern_arrangement_6field_live_md263_schema():
    """Live MD .263 GetArrangementOfPattern omits ArrangementIndex (6 fields)."""
    from marvd_mcp.shared.arrangement import (
        match_pattern_arrangement,
        validate_pattern_arrangement,
    )

    unarranged_live = {
        "ArrangementName": "Arrangement Point",
        "ArrangementOffsetX": "50",
        "ArrangementOffsetY": "50",
        "ArrangementOffsetZ": "50",
        "ArrangementOrientation": "180",
        "ArrangementType": "Curved",
    }
    assert validate_pattern_arrangement(unarranged_live) == unarranged_live

    arranged_live = {
        "ArrangementName": "Body_Front_Center_2",
        "ArrangementOffsetX": "50",
        "ArrangementOffsetY": "75",
        "ArrangementOffsetZ": "60",
        "ArrangementOrientation": "180",
        "ArrangementType": "Flat",
    }
    matched = match_pattern_arrangement(
        arranged_live, index=62, name="Body_Front_Center_2"
    )
    assert matched == arranged_live

    with pytest.raises(ValueError, match="ARRANGEMENT_POINT_STALE"):
        match_pattern_arrangement(arranged_live, index=62, name="Body_Back_Center_2")

    arranged_7field = {"ArrangementIndex": "62", **arranged_live}
    assert match_pattern_arrangement(arranged_7field, index=62, name="Body_Front_Center_2")
    with pytest.raises(ValueError, match="ARRANGEMENT_POINT_STALE"):
        match_pattern_arrangement(arranged_7field, index=63, name="Body_Front_Center_2")

    with pytest.raises(ValueError, match="ARRANGEMENT_CATALOG_SCHEMA_CHANGED"):
        validate_pattern_arrangement({"ArrangementName": "OnlyOneKey"})


def test_dispatcher_new_project_readback_accepts_md263_null_sentinel(monkeypatch):
    """MD 2026.1.263 GetProjectFilePath returns 'NULL' on a fresh unsaved project."""
    import importlib.util

    disp_path = Path(__file__).resolve().parents[1] / "plugin" / "marvd_mcp_dispatcher.py"
    spec = importlib.util.spec_from_file_location("_test_disp_null", disp_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    monkeypatch.setattr(
        mod,
        "_scene_snapshot",
        lambda: {
            "pattern_count": 0,
            "fabric_count": 1,
            "project_name": "NULL",
            "project_path": "NULL",
            "version": "2026.1.263",
        },
    )
    monkeypatch.setattr(mod, "_safe_call", lambda _m, _names: 0)
    res = mod._project_change_readback("new_project")
    assert res["status"] == "ok"
    assert res["effect_state"] == "applied"
    assert res["postcondition_state"] == "passed"
    assert res["reason_code"] is None

    # open_project must NEVER treat 'NULL' as a valid opened file path.
    res_open = mod._project_change_readback("open_project", str(Path.cwd() / "NULL"))
    assert res_open["status"] == "unknown_outcome"
    assert res_open["reason_code"] == "PROJECT_CHANGE_READBACK_UNAVAILABLE"
