"""Unit tests for WP-2 Visual Feedback, Media Validators, and Capture Workflows."""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path
from typing import Any

import pytest

from marvd_mcp.adapters.visual import (
    build_pattern_snapshot_options,
    build_render_options,
    build_video_options,
    verify_image_artifact,
    verify_video_artifact,
)
from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.docs_api import parse_signature
from marvd_mcp.policy.paths import PathArgumentSpec
from marvd_mcp.shared.codec import digest
from marvd_mcp.visual_bindings import (
    PATTERN_SNAPSHOT_IMAGE_OPTION_FIELDS,
    PATTERN_SNAPSHOT_INFORMATION_OPTION_FIELDS,
    PATTERN_SNAPSHOT_LINE_OPTION_FIELDS,
    PATTERN_SNAPSHOT_SIZE_OPTION_FIELDS,
    RENDER_IMAGE_VIDEO_OPTIONS_FIELDS,
    RENDER_PROPERTY_OPTIONS_FIELDS,
    VIDEO_EXPORT_OPTION_FIELDS,
    VISUAL_SPECS,
    visual_bindings,
)
from marvd_mcp.workflows.visual import VisualCaptureRunner

LIVE_263_MANIFEST_PATH = Path(
    r"C:\Users\lufth\AppData\Local\MarvD\capture-20261202-8304\01-runtime_manifest.response.json"
)


def _load_live_263_runtime() -> dict[str, Any] | None:
    if not LIVE_263_MANIFEST_PATH.is_file():
        return None
    payload = json.loads(LIVE_263_MANIFEST_PATH.read_text(encoding="utf-8"))
    result = payload["structuredContent"]["result"]
    return {
        "md_build": "2026.1.263.59265",
        "python_abi": "cpython-311",
        "plugin_hash": "0" * 64,
        "modules": result["modules"],
        "option_types": result["option_types"],
    }


def _synthetic_visual_runtime() -> dict[str, Any]:
    modules: dict[str, dict[str, list[dict[str, Any]]]] = {
        "export_api": {"functions": []},
        "utility_api": {"functions": []},
    }
    by_func: dict[tuple[str, str], list[str]] = {}
    for spec in VISUAL_SPECS:
        by_func.setdefault((spec.module, spec.function), []).append(spec.signature)
    for (mod, func), sigs in by_func.items():
        if len(sigs) > 1:
            formatted = [f"{func}(*args, **kwargs)"] + [
                f"{idx}. {sig}" for idx, sig in enumerate(sigs, 1)
            ]
        else:
            formatted = sigs
        modules[mod]["functions"].append({"name": func, "signatures": formatted})

    option_types = [
        {"name": name, "fields": list(field_map.keys())}
        for name, field_map in (
            ("VideoExportOption", VIDEO_EXPORT_OPTION_FIELDS),
            ("RenderPropertyOptions", RENDER_PROPERTY_OPTIONS_FIELDS),
            ("RenderImageVideoOptions", RENDER_IMAGE_VIDEO_OPTIONS_FIELDS),
            ("PatternSnapShotImageOption", PATTERN_SNAPSHOT_IMAGE_OPTION_FIELDS),
            ("PatternSnapShotInformationOption", PATTERN_SNAPSHOT_INFORMATION_OPTION_FIELDS),
            ("PatternSnapShotLineOption", PATTERN_SNAPSHOT_LINE_OPTION_FIELDS),
            ("PatternSnapShotSizeOption", PATTERN_SNAPSHOT_SIZE_OPTION_FIELDS),
        )
    ]
    return {
        "md_build": "2026.1.263.59265",
        "python_abi": "cpython-311",
        "plugin_hash": "a" * 64,
        "modules": modules,
        "option_types": option_types,
    }


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _make_png(
    path: Path,
    *,
    width: int = 128,
    height: int = 128,
    blank: bool = False,
    seed: int = 0,
    color_type: int = 2,
    filter_type: int = 0,
) -> Path:
    channels = {0: 1, 2: 3, 6: 4}[color_type]
    rows = bytearray()
    for y in range(height):
        raw_row = bytearray(width * channels)
        for x in range(width):
            base = x * channels
            if blank:
                for c in range(channels):
                    raw_row[base + c] = (120 + seed) & 0xFF
            else:
                raw_row[base] = (x * 3 + y + seed * 17) & 0xFF
                if channels >= 3:
                    raw_row[base + 1] = (y * 5 + seed * 29) & 0xFF
                    raw_row[base + 2] = ((x ^ y) + seed * 43) & 0xFF
                if channels == 4:
                    raw_row[base + 3] = 255
        if filter_type == 0:
            encoded = bytes(raw_row)
        elif filter_type == 1:
            bpp = channels
            encoded = bytes(
                (raw_row[i] - (raw_row[i - bpp] if i >= bpp else 0)) & 0xFF
                for i in range(len(raw_row))
            )
        else:
            raise ValueError(f"Unsupported test filter_type={filter_type}")
        rows.append(filter_type)
        rows.extend(encoded)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    idat = zlib.compress(bytes(rows))
    blob = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    return path


def _make_jpeg(path: Path, *, width: int = 128, height: int = 96, sof_marker: int = 0xC0) -> Path:
    sof_payload = (
        struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    )
    sof_seg = bytes([0xFF, sof_marker]) + struct.pack(">H", len(sof_payload) + 2) + sof_payload
    sos_payload = b"\x03\x01\x00\x02\x11\x03\x11\x00\x3f\x00"
    sos_seg = b"\xff\xda" + struct.pack(">H", len(sos_payload) + 2) + sos_payload
    entropy = b"\x12\x34\x56\x78\x9a\xbc\xde\xf0"
    blob = b"\xff\xd8" + sof_seg + sos_seg + entropy + b"\xff\xd9"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    return path


def _make_mp4(path: Path) -> Path:
    ftyp = struct.pack(">I", 20) + b"ftypisom" + struct.pack(">I", 512) + b"mp41"
    mdat = struct.pack(">I", 16) + b"mdat" + b"\x00\x01\x02\x03\x04\x05\x06\x07"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(ftyp + mdat)
    return path


def _make_avi(path: Path) -> Path:
    body = b"AVI " + b"LIST" + struct.pack("<I", 4) + b"hdrl"
    blob = b"RIFF" + struct.pack("<I", len(body)) + body
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    return path


class _FakeVisualSession:
    def __init__(self, *, duplicate_turntable: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.duplicate_turntable = duplicate_turntable
        self.state: dict[str, Any] = {
            "rendering_style": 0,
            "quality_render": False,
            "schematic_render": False,
            "start_frame": 0.0,
            "end_frame": 120.0,
        }
        self._seed = 1

    def _ok(self, value: Any) -> dict[str, Any]:
        return {
            "transport_state": "responded",
            "api_outcome": "success",
            "postcondition_state": "passed",
            "effect_state": "applied",
            "result": {"native_return": value},
        }

    def call(self, operation: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
        self.calls.append({"operation": operation, "timeout": timeout})
        fn = operation["function"]
        args = operation["args"]
        if fn == "ExportStdViewImage":
            view_idx, out_path, scale_arg, width, height = (
                args[0],
                Path(args[1]),
                args[2],
                args[3],
                args[4],
            )
            assert scale_arg == 100
            _make_png(out_path, width=width, height=height, seed=view_idx + 1)
            return self._ok(
                json.dumps(
                    {
                        "imageExtension": "png",
                        "images": [{"imagePath": str(out_path)}],
                    }
                )
            )
        if fn == "ExportSnapshot3DW":
            out_path = Path(args[0])
            _make_png(out_path, width=256, height=256, seed=11)
            return self._ok([[str(out_path)]])
        if fn == "ExportSnapshot2D":
            out_path = Path(args[0])
            _make_png(out_path, width=512, height=512, seed=19)
            return self._ok([str(out_path)])
        if fn == "ExportTurntableImagesW":
            prefix = Path(args[0])
            count, width, height, start_idx = args[1], args[2], args[3], args[4]
            emitted = []
            for i in range(count):
                frame = prefix.parent / f"{prefix.name}_{start_idx + i:02d}.png"
                frame_seed = 7 if self.duplicate_turntable else (10 + i)
                _make_png(frame, width=width, height=height, seed=frame_seed)
                emitted.append(str(frame))
            return self._ok(emitted)
        if fn in {"ExportRenderingImageForCustomView", "ExportRenderingImageForZcmrFile"}:
            out_path = Path(args[0])
            _make_png(out_path, width=256, height=256, seed=31)
            return self._ok(str(out_path))
        if fn == "ExportAnimationVideoW":
            out_path = Path(args[0])
            _make_mp4(out_path)
            return self._ok(str(out_path))
        if fn == "GetStartAnimationFrame":
            return self._ok(self.state["start_frame"])
        if fn == "GetEndAnimationFrame":
            return self._ok(self.state["end_frame"])
        if fn == "Set3DGarmentRenderingStyle":
            self.state["rendering_style"] = args[0]
            return self._ok(None)
        if fn == "Get3DGarmentRenderingStyle":
            return self._ok(self.state["rendering_style"])
        if fn == "SetQualityRender":
            self.state["quality_render"] = args[0]
            return self._ok(None)
        if fn == "GetQualityRenderStatus":
            return self._ok(self.state["quality_render"])
        if fn == "SetSchematicRender":
            self.state["schematic_render"] = args[0]
            return self._ok(None)
        if fn == "GetSchematicRender":
            return self._ok(self.state["schematic_render"])
        return self._ok(None)


def test_visual_bindings_synthetic_strict_option_types():
    runtime = _synthetic_visual_runtime()
    built = visual_bindings(runtime, profile_id="visual", strict_option_types=True)
    assert len(built) == len(VISUAL_SPECS)
    assert len(built) >= 28

    expected_fp = runtime_fingerprint(runtime)
    for cap_id, rec in built.items():
        assert rec["runtime_fingerprint"] == expected_fp
        assert rec["contract_sha256"] == digest(
            {k: v for k, v in rec.items() if k != "contract_sha256"}
        )
        parsed = parse_signature(rec["signature"])
        assert parsed.status == "parsed", f"Unparseable signature for {cap_id}: {rec['signature']}"
        assert parsed.name == rec["function"]
        for path_dict in rec["paths"]:
            spec = PathArgumentSpec(**path_dict)
            assert spec.direction in {"input", "output"}

    assert built["api.export_api.ExportSnapshot3DW"]["return_rule"] == "NestedPathList"
    assert built["api.export_api.ExportTurntableImagesW"]["return_rule"] == "ArtifactSet"
    assert built["api.export_api.ExportStdViewImage"]["return_rule"] == "NonEmptyPath"
    assert built["api.export_api.ExportStdViewImage"]["paths"][0]["position"] == 1
    assert "VideoExportOption" in built["api.export_api.ExportAnimationVideoW"]["option_fields"]
    assert "api.export_api.ExportRenderingImageForCustomView.by_name" in built


def test_visual_bindings_verbatim_against_live_263_runtime_manifest():
    runtime = _load_live_263_runtime()
    if runtime is None:
        pytest.skip("Local MD 2026.1.263 runtime manifest cache absent in CI")
    built = visual_bindings(runtime, profile_id="visual", strict_option_types=True)
    assert len(built) == len(VISUAL_SPECS)
    expected_fp = runtime_fingerprint(runtime)
    for cap_id, rec in built.items():
        assert rec["runtime_fingerprint"] == expected_fp
        assert parse_signature(rec["signature"]).status == "parsed", cap_id


def test_verify_image_artifact_png_and_jpeg_variants(tmp_path):
    valid_rgb = _make_png(tmp_path / "valid_rgb.png", width=128, height=96, color_type=2)
    meta = verify_image_artifact(valid_rgb)
    assert meta["format"] == "png"
    assert meta["width"] == 128
    assert meta["height"] == 96
    assert meta["non_blank"] is True
    assert meta["pixel_variance"] > 0.0
    assert len(meta["sha256"]) == 64

    # Sub-filtered RGBA PNG must also reconstruct accurately.
    valid_rgba = _make_png(
        tmp_path / "valid_rgba_sub.png", width=64, height=64, color_type=6, filter_type=1
    )
    meta_rgba = verify_image_artifact(valid_rgba)
    assert meta_rgba["color_type"] == 6
    assert meta_rgba["non_blank"] is True

    # Blank solid PNG must be rejected.
    blank_png = _make_png(tmp_path / "blank.png", width=128, height=128, blank=True)
    with pytest.raises(ValueError, match="IMAGE_ARTIFACT_BLANK"):
        verify_image_artifact(blank_png)

    # Undersized PNG must be rejected.
    tiny_png = _make_png(tmp_path / "tiny.png", width=32, height=32)
    with pytest.raises(ValueError, match="IMAGE_ARTIFACT_UNDERSIZED"):
        verify_image_artifact(tiny_png, min_width=64, min_height=64)

    # Corrupt CRC must be rejected.
    corrupt_bytes = bytearray(valid_rgb.read_bytes())
    corrupt_bytes[-18] ^= 0xFF
    corrupt_path = tmp_path / "corrupt.png"
    corrupt_path.write_bytes(bytes(corrupt_bytes))
    with pytest.raises(ValueError, match="IMAGE_ARTIFACT_CORRUPT"):
        verify_image_artifact(corrupt_path)

    # Empty & missing files must be rejected.
    empty_path = tmp_path / "empty.png"
    empty_path.write_bytes(b"")
    with pytest.raises(ValueError, match="IMAGE_ARTIFACT_EMPTY"):
        verify_image_artifact(empty_path)
    with pytest.raises(ValueError, match="IMAGE_ARTIFACT_MISSING"):
        verify_image_artifact(tmp_path / "does_not_exist.png")

    # Valid JPEG SOF0 & SOF2
    jpg_baseline = _make_jpeg(tmp_path / "baseline.jpg", width=160, height=120, sof_marker=0xC0)
    jpg_meta = verify_image_artifact(jpg_baseline)
    assert jpg_meta["format"] == "jpeg"
    assert (jpg_meta["width"], jpg_meta["height"]) == (160, 120)

    jpg_prog = _make_jpeg(tmp_path / "prog.jpg", width=80, height=80, sof_marker=0xC2)
    assert verify_image_artifact(jpg_prog)["format"] == "jpeg"

    jpg_tiny = _make_jpeg(tmp_path / "tiny.jpg", width=32, height=32)
    with pytest.raises(ValueError, match="IMAGE_ARTIFACT_UNDERSIZED"):
        verify_image_artifact(jpg_tiny)


def test_verify_video_artifact_mp4_avi_and_rejections(tmp_path):
    mp4 = _make_mp4(tmp_path / "anim.mp4")
    mp4_meta = verify_video_artifact(mp4)
    assert mp4_meta["format"] == "mp4"
    assert mp4_meta["major_brand"] == "isom"
    assert len(mp4_meta["sha256"]) == 64

    avi = _make_avi(tmp_path / "anim.avi")
    avi_meta = verify_video_artifact(avi)
    assert avi_meta["format"] == "avi"

    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"NOT_A_VIDEO_FILE_AT_ALL")
    with pytest.raises(ValueError, match="VIDEO_ARTIFACT_INVALID_HEADER"):
        verify_video_artifact(bad)


def test_visual_option_builders_and_render_time_ceiling():
    opts = build_render_options({"m_MaxRenderTime": 45.0, "m_NoiseThreshold": 0.03})
    assert opts["$codec"] == "native"
    assert opts["type"] == "RenderPropertyOptions"
    assert opts["fields"]["m_MaxRenderTime"] == 45.0

    with pytest.raises(ValueError, match="RENDER_MAX_TIME_EXCEEDS_CEILING"):
        build_render_options({"m_MaxRenderTime": 600.0}, max_render_time_ceiling=120.0)

    clamped = build_render_options(
        {"m_MaxRenderTime": 600.0}, max_render_time_ceiling=90.0, clamp_max_render_time=True
    )
    assert clamped["fields"]["m_MaxRenderTime"] == 90.0

    with pytest.raises(ValueError, match="UNKNOWN_OPTION_FIELD"):
        build_render_options({"m_BogusField": 1})

    vid = build_video_options(0, 90, fps=30, width=1280, height=720)
    assert vid == {
        "$codec": "native",
        "type": "VideoExportOption",
        "fields": {"startFrame": 0, "endFrame": 90, "fps": 30, "width": 1280, "height": 720},
    }
    with pytest.raises(ValueError, match="VIDEO_FRAME_RANGE_INVALID"):
        build_video_options(90, 30)

    snap_opts = build_pattern_snapshot_options(width=2048, height=1024, show_grainline=False)
    assert set(snap_opts) == {"image", "information", "line", "size"}
    assert snap_opts["information"]["fields"]["ShowGrainLine"] is False
    assert snap_opts["size"]["fields"]["m_width"] == 2048.0


def test_visual_capture_runner_end_to_end_and_guards(tmp_path):
    out_root = tmp_path / "captures"
    out_root.mkdir()
    session = _FakeVisualSession()
    runner = VisualCaptureRunner(session, out_root, max_render_time_ceiling=60.0)

    # Multi-view
    mv = runner.capture_multi_view(views=("front", "back", "left", "right"), width=128, height=128)
    assert mv["views"] == ["front", "back", "left", "right"]
    assert len(mv["files"]) == 4
    assert len(set(mv["sha256"].values())) == 4

    # 3D snapshot (List[List[str]])
    s3d = runner.capture_snapshot_3d(out_root / "snap3d.png", view_point=0)
    assert len(s3d["files"]) == 1
    assert s3d["dimensions"][s3d["files"][0]] == {"width": 256, "height": 256}

    # 2D pattern snapshot
    s2d = runner.capture_pattern_2d(out_root / "pattern2d.png", width=512, height=512)
    assert len(s2d["files"]) == 1
    called_fns = [c["operation"]["function"] for c in session.calls]
    assert "SetPatternSnapShotSizeOption" in called_fns
    assert "ExportSnapshot2D" in called_fns

    # Turntable distinct frames pass
    tt = runner.capture_turntable(out_root / "tt" / "turn", count=4, width=128, height=128)
    assert tt["distinct_frame_hashes"] == 4

    # Turntable duplicate frames rejected!
    dup_runner = VisualCaptureRunner(_FakeVisualSession(duplicate_turntable=True), out_root)
    with pytest.raises(ValueError, match="TURNTABLE_DUPLICATE_FRAMES"):
        dup_runner.capture_turntable(out_root / "dup" / "turn", count=4, width=128, height=128)

    # Raytraced render (index + by_name + ceiling refusal)
    rr = runner.render_raytraced(out_root / "ray.png", camera_index=0, max_render_time=25.0)
    assert rr["dimensions"] == {"width": 256, "height": 256}
    rr_name = runner.render_raytraced(
        out_root / "ray_named.png", custom_view_name="HeroFront", max_render_time=20.0
    )
    assert rr_name["file"].endswith("ray_named.png")
    with pytest.raises(ValueError, match="RENDER_MAX_TIME_EXCEEDS_CEILING"):
        runner.render_raytraced(out_root / "too_slow.png", max_render_time=300.0)

    # Animation video + timeline validation
    vid = runner.export_animation_video(
        out_root / "walk.mp4", start_frame=0, end_frame=60, validate_timeline=True
    )
    assert vid["format"] == "mp4"
    with pytest.raises(ValueError, match="VIDEO_FRAME_RANGE_OUTSIDE_TIMELINE"):
        runner.export_animation_video(
            out_root / "bad_range.mp4", start_frame=0, end_frame=999, validate_timeline=True
        )

    # Display style with verified readback
    style = runner.set_display_style(
        rendering_style=2,
        quality_render=True,
        schematic_render=True,
        background_rgb=(0.95, 0.95, 0.95),
        crop_background=True,
    )
    assert style["readback"]["rendering_style"] == 2
    assert style["readback"]["quality_render"] is True
    assert style["readback"]["schematic_render"] is True

    # Output root containment enforcement
    outside = tmp_path / "escape.png"
    with pytest.raises(ValueError, match="VISUAL_OUTPUT_OUTSIDE_ROOT"):
        runner.capture_snapshot_3d(outside)
    with pytest.raises(ValueError, match="VISUAL_PATH_TRAVERSAL_REFUSED"):
        runner.capture_snapshot_3d(Path("..") / "escape.png")
    with pytest.raises(ValueError, match="VISUAL_PATH_EMPTY"):
        runner.capture_snapshot_3d("   ")


def test_verify_image_artifact_png_paeth_and_up_and_avg_filters(tmp_path):
    """Ensure PNG unfiltering handles Up (2), Average (3), and Paeth (4) scanlines."""
    width, height = 64, 64
    raw_rows = [
        bytes((x * 3 + y * 5 + c * 11) & 0xFF for x in range(width) for c in range(3))
        for y in range(height)
    ]
    bpp = 3
    for filter_type in (2, 3, 4):
        payload = bytearray()
        prev = bytes(width * bpp)
        for cur in raw_rows:
            payload.append(filter_type)
            for i in range(len(cur)):
                left = cur[i - bpp] if i >= bpp else 0
                up = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                if filter_type == 2:
                    pred = up
                elif filter_type == 3:
                    pred = (left + up) >> 1
                else:
                    p = left + up - up_left
                    pa, pb, pc = abs(p - left), abs(p - up), abs(p - up_left)
                    pred = left if (pa <= pb and pa <= pc) else (up if pb <= pc else up_left)
                payload.append((cur[i] - pred) & 0xFF)
            prev = cur
        ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        blob = (
            b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", zlib.compress(bytes(payload)))
            + _png_chunk(b"IEND", b"")
        )
        out = tmp_path / f"filter_{filter_type}.png"
        out.write_bytes(blob)
        meta = verify_image_artifact(out)
        assert meta["width"] == 64
        assert meta["height"] == 64
        assert meta["non_blank"] is True
        assert meta["pixel_variance"] > 0.0


def test_live_263_visual_and_mesh_regressions(tmp_path):
    """Regressions observed live on MD 2026.1.263.59265."""
    from marvd_mcp.shared.api_returns import evaluate_api_return
    from marvd_mcp.workflows.uv_mesh_io import _parse_mesh_counts

    # 1. NonEmptyPath must reject MD's "Failed to Save Image - ..." error string.
    res = evaluate_api_return(
        "Failed to Save Image - Image Path C:\\tmp\\front.png", "NonEmptyPath"
    )
    assert res == {"api_outcome": "failed", "reason_code": "API_REPORTED_FAILURE"}

    # 2. capture_multi_view rejects "Failed to Save Image" returned by ExportStdViewImage.
    class _FailStdViewSession(_FakeVisualSession):
        def call(self, operation: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
            if operation["function"] == "ExportStdViewImage":
                return self._ok(f"Failed to Save Image - Image Path {operation['args'][1]}")
            return super().call(operation, timeout=timeout)

    runner = VisualCaptureRunner(_FailStdViewSession(), output_root=tmp_path)
    with pytest.raises(ValueError, match="VISUAL_STD_VIEW_EXPORT_FAILED"):
        runner.capture_multi_view(["front"], width=256, height=256)

    # 3. capture_pattern_2d accepts target on disk when ExportSnapshot2D returns [].
    class _EmptyReturnSnap2DSession(_FakeVisualSession):
        def call(self, operation: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
            if operation["function"] == "ExportSnapshot2D":
                _make_png(Path(operation["args"][0]), width=256, height=256, seed=7)
                return self._ok([])
            return super().call(operation, timeout=timeout)

    runner2 = VisualCaptureRunner(_EmptyReturnSnap2DSession(), output_root=tmp_path)
    snap = runner2.capture_pattern_2d(tmp_path / "pattern_2d.png")
    assert snap["files"] == [str((tmp_path / "pattern_2d.png").resolve())]

    # 4. GetMeshCountByType live MD .263 string-keyed dict format.
    tri_count, quad_count = _parse_mesh_counts(
        {"Mesh Type": "Quad", "Face Count": "494", "Vertex Count": "543"}
    )
    assert tri_count == 0
    assert quad_count == 494

