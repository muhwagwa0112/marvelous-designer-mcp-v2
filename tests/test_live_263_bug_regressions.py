"""Regression tests for every live bug discovered on MD 2026.1.263.59265."""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
import types
import zlib
from pathlib import Path
from typing import Any

import pytest

from marvd_mcp.modal_hazards import modal_hazard
from marvd_mcp.shared.codec import canonical_bytes, digest
from marvd_mcp.shared.native_pattern_binding import decode_binding, matches_previous_binding
from marvd_mcp.workflows.hardware_graphics import HardwareAndGraphicsRunner
from marvd_mcp.workflows.material_ops import MaterialAuthoringRunner, MaterialOpsError
from marvd_mcp.workflows.sewing_ops import SewingAndTopstitchRunner, SewingOpsError
from marvd_mcp.workflows.uv_mesh_io import UvMeshAndIoRunner
from marvd_mcp.workflows.visual import VisualCaptureRunner


def _load_dispatcher_module():
    spec = importlib.util.spec_from_file_location(
        "marvd_mcp._test_marvd_mcp_dispatcher_live_reg",
        Path(__file__).resolve().parents[1] / "plugin" / "marvd_mcp_dispatcher.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_png(path: Path, *, width: int = 64, height: int = 64, seed: int = 1) -> Path:
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + ctype
            + data
            + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)
        )

    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            rows.extend(((x * 5 + seed * 19) & 0xFF, (y * 7 + seed * 11) & 0xFF, (x + y) & 0xFF))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    blob = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(rows)))
        + _chunk(b"IEND", b"")
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    return path


def test_dispatcher_and_modal_hazards_reject_unnested_type_option_fields(monkeypatch):
    """Flat keys on $type dicts were silently dropped before; both layers must reject them."""
    dispatcher = _load_dispatcher_module()

    class _FakeWind:
        strength: float = 0.0
        bWindActive: bool = False

    fake_api_types = types.SimpleNamespace(WindControllerOptions=_FakeWind)
    monkeypatch.setitem(sys.modules, "ApiTypes", fake_api_types)

    # Valid nested form still works.
    decoded = dispatcher._decode(
        {"$type": "WindControllerOptions", "fields": {"strength": 1500.0, "bWindActive": True}}
    )
    assert decoded.strength == 1500.0
    assert decoded.bWindActive is True

    # Valid empty default form still works.
    default_decoded = dispatcher._decode({"$type": "WindControllerOptions"})
    assert default_decoded.strength == 0.0

    # Flat keys without "fields" must raise instead of silently dropping fields.
    with pytest.raises(ValueError, match="must be nested under 'fields'"):
        dispatcher._decode({"$type": "WindControllerOptions", "strength": 1500.0})

    # Mixed flat keys alongside "fields" must also raise.
    with pytest.raises(ValueError, match="Ambiguous WindControllerOptions payload"):
        dispatcher._decode(
            {"$type": "WindControllerOptions", "fields": {"bWindActive": True}, "strength": 1500.0}
        )

    # modal_hazard must block unnested option payloads before MD dispatch.
    hazard = modal_hazard(
        "export_api",
        "ExportOBJW",
        ["C:/out/mesh.obj", {"$type": "ImportExportOption", "bExportAvatar": False}],
        {},
    )
    assert hazard is not None
    assert "MODAL_HAZARD_UNNESTED_OPTION_FIELDS" in hazard

    # Properly nested form passes modal_hazard cleanly.
    ok_hazard = modal_hazard(
        "export_api",
        "ExportOBJW",
        ["C:/out/mesh.obj", {"$type": "ImportExportOption", "fields": {"bExportAvatar": False}}],
        {},
    )
    assert ok_hazard is None

    # Non-option wire tags ($type: bytes, $repr) are untouched by modal_hazard.
    assert (
        modal_hazard("utility_api", "GetPatternCount", [{"$type": "bytes", "hex": "00"}], {})
        is None
    )


def test_matches_previous_binding_handles_js_float64_filetime_rounding():
    """18-digit Windows FILETIME process_start_time (> 2^53) rounded by JS JSON must verify."""
    exact_pst = 134407652130819258
    rounded_pst = int(float(exact_pst))
    assert rounded_pst != exact_pst  # Confirm float64 actually loses precision here.

    live_source = {
        "instance": {
            "pid": 32416,
            "plugin_session_nonce": "bb0dc64e-b61e-401f-9a90-74bf78604403",
            "process_start_time": exact_pst,
        },
        "document_id": "cb394f87-ec7e-445d-9e11-fd1ef63dfd98",
        "document_epoch": 1,
        "plugin_generation": "gen-1",
    }
    binding_body = {
        **live_source,
        "pattern_index": 0,
        "panel_id": "front",
        "name": "Front",
        "paths": {"outline": {"edges": {}}},
    }
    signed = {**binding_body, "observation_sha256": digest(binding_body)}

    # 1. Exact integer matches.
    assert matches_previous_binding(signed, live_source) is True

    # 2. JS float64 rounded integer matches via exact nonce + pid + SHA-256 over live int.
    js_echoed = {
        **signed,
        "instance": {**live_source["instance"], "process_start_time": rounded_pst},
    }
    assert matches_previous_binding(js_echoed, live_source) is True

    # 3. Exact decimal string matches.
    str_echoed = {
        **signed,
        "instance": {**live_source["instance"], "process_start_time": str(exact_pst)},
    }
    assert matches_previous_binding(str_echoed, live_source) is True

    # 4. Tampering any field fails closed.
    tampered = {**js_echoed, "name": "Tampered"}
    assert matches_previous_binding(tampered, live_source) is False

    # 5. Wrong plugin_session_nonce fails closed.
    wrong_nonce = {
        **js_echoed,
        "instance": {**js_echoed["instance"], "plugin_session_nonce": "other-nonce"},
    }
    assert matches_previous_binding(wrong_nonce, live_source) is False

    # 6. process_start_time shifted beyond float64 rounding fails closed.
    shifted_pst = {
        **signed,
        "instance": {**live_source["instance"], "process_start_time": exact_pst + 10_000},
    }
    assert matches_previous_binding(shifted_pst, live_source) is False

    # 7. Opaque canonical JSON binding_token survives float/bigint transport losslessly.
    token = canonical_bytes(signed).decode("utf-8")
    decoded_tok = decode_binding(token)
    assert decoded_tok is not None
    assert matches_previous_binding(decoded_tok, live_source) is True
    assert decode_binding("not-json") is None
    assert decode_binding("[]") is None


def test_uv_pack_recovers_from_no_uv_dummies_and_fails_on_other_errors():
    """MovePatternsToUVSpace 'No UV dummies' should bootstrap via UVPacking and retry once."""

    class _UvSession:
        def __init__(self, *, persistent_error: bool = False) -> None:
            self.calls: list[str] = []
            self.packed = False
            self.persistent_error = persistent_error

        def call(self, operation: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
            fn = operation["function"]
            self.calls.append(fn)
            if fn == "GetFabricIndexForPattern":
                val: Any = 0
            elif fn == "MovePatternsToUVSpace":
                if self.persistent_error:
                    val = json.dumps({"status": "error", "message": "Invalid UV tile"})
                elif not self.packed:
                    val = json.dumps({"status": "error", "message": "No UV dummies for pattern 2"})
                else:
                    val = json.dumps({"status": "success"})
            elif fn == "UVPacking":
                self.packed = True
                val = True
            elif fn == "GetPatternUVSpace":
                val = {"tile_x": 0, "tile_y": 0}
            else:
                val = True
            return {
                "transport_state": "responded",
                "api_outcome": "success",
                "postcondition_state": "passed",
                "effect_state": "applied",
                "result": {"native_return": val},
            }

    s1 = _UvSession()
    runner1 = UvMeshAndIoRunner(s1)
    out = runner1.pack_uvs_and_udim(mode="udim_by_fabric", pattern_indices=[0, 1])
    assert out["status"] == "ok"
    assert s1.calls.count("UVPacking") == 1
    assert s1.calls.count("MovePatternsToUVSpace") == 2

    s2 = _UvSession(persistent_error=True)
    runner2 = UvMeshAndIoRunner(s2)
    with pytest.raises(ValueError, match="MOVE_PATTERNS_TO_UV_SPACE_FAILED:Invalid UV tile"):
        runner2.pack_uvs_and_udim(mode="udim_by_fabric", pattern_indices=[0, 1])


def test_visual_turntable_std_view_fallback_and_custom_view_not_found(tmp_path):
    """MD Personal .263 turntable empty-return fallback and empty custom-view diagnostic."""

    class _MdPersonalVisualSession:
        def call(self, operation: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
            fn = operation["function"]
            args = operation["args"]
            if fn == "ExportTurntableImagesW":
                val: Any = []
            elif fn == "ExportStdViewImage":
                view_idx, out_path, _scale, w, h = args[0], Path(args[1]), args[2], args[3], args[4]
                _write_png(out_path, width=w, height=h, seed=view_idx + 3)
                val = json.dumps({"images": [{"imagePath": str(out_path)}]})
            elif fn == "ExportRenderingImageForCustomView":
                val = ""
            elif fn == "GetCustomViewInformationW":
                val = "{}"
            else:
                val = None
            return {
                "transport_state": "responded",
                "api_outcome": "success",
                "postcondition_state": "passed",
                "effect_state": "applied",
                "result": {"native_return": val},
            }

    runner = VisualCaptureRunner(_MdPersonalVisualSession(), output_root=tmp_path)

    # Default remains fail-closed.
    with pytest.raises(ValueError, match="TURNTABLE_FRAME_COUNT_MISMATCH"):
        runner.capture_turntable(tmp_path / "tt_strict" / "frame.png", count=4, width=64, height=64)

    # Opt-in fallback captures distinct standard views cleanly.
    res = runner.capture_turntable(
        tmp_path / "tt_fb" / "frame.png",
        count=4,
        width=64,
        height=64,
        fallback_to_std_views=True,
    )
    assert res["turntable_source"] == "std_view_fallback"
    assert res["distinct_frame_hashes"] == 4
    assert len(res["files"]) == 4

    # Empty custom views raises clear VISUAL_CUSTOM_VIEW_NOT_FOUND.
    with pytest.raises(ValueError, match="VISUAL_CUSTOM_VIEW_NOT_FOUND"):
        runner.render_raytraced(tmp_path / "render.png", camera_index=0)


def test_sewing_hardware_material_live_263_diagnostics():
    """Verify clear live .263 diagnostics for topstitch -1, NOT_SEAM_PAIRED, and PBR 0..100."""

    class _Session:
        def __init__(self, responses: dict[str, Any]) -> None:
            self.responses = responses

        def call(self, operation: dict[str, Any], *, timeout: float = 60.0) -> dict[str, Any]:
            val = self.responses.get(operation["function"], True)
            return {
                "transport_state": "responded",
                "api_outcome": "success",
                "postcondition_state": "passed",
                "effect_state": "applied",
                "result": {"native_return": val},
            }

    # 1. Topstitch number_of_lines == -1 gives OBJ-mode hint.
    sew_runner = SewingAndTopstitchRunner(
        _Session(
            {
                "SetTopStitchNumberOfLines": None,
                "AddSegmentTopstitch": True,
                "GetTopStitchNumberOfLines": -1,
                "GetPatternAssignedTopstitch": "[]",
            }
        )
    )
    with pytest.raises(SewingOpsError, match="model_type=1"):
        sew_runner.configure_and_apply_topstitch(
            0, target="segment", pattern_index=0, line_index=0, number_of_lines=2
        )

    # 2. Hardware NOT_SEAM_PAIRED surfaces BUTTON_PAIR_EDGES_NOT_SEAM_PAIRED.
    hw_runner = HardwareAndGraphicsRunner(
        _Session(
            {
                "DistributeButtonPairsOnEdge": json.dumps(
                    {"status": "failed", "reason": "NOT_SEAM_PAIRED", "createdCount": 0}
                )
            }
        )
    )
    hw_res = hw_runner.place_button_placket(2, 5, 4, 5, count=5)
    assert hw_res["status"] == "failed"
    assert hw_res["reason_code"] == "BUTTON_PAIR_EDGES_NOT_SEAM_PAIRED"

    # 3. Material PBR reflection_roughness / opacity accept 0..100 and reject >100 or <0.
    mat_runner = MaterialAuthoringRunner(
        _Session(
            {
                "SetFabricNameW": None,
                "SetReflectionRoughness": None,
                "SetOpacityIntensity": None,
                "GetFabricNameW": "Poplin",
                "GetReflectionRoughness": 65.0,
                "GetOpacityIntensity": 100.0,
            }
        )
    )
    mat_ok = mat_runner.create_or_update_fabric(
        "Poplin", fabric_index=0, reflection_roughness=65.0, opacity=100.0
    )
    assert mat_ok["status"] == "ok"

    with pytest.raises(MaterialOpsError, match="INVALID_PBR_RANGE"):
        mat_runner.create_or_update_fabric("Poplin", fabric_index=0, opacity=105.0)
    with pytest.raises(MaterialOpsError, match="INVALID_PBR_RANGE"):
        mat_runner.create_or_update_fabric("Poplin", fabric_index=0, reflection_roughness=-1.0)
