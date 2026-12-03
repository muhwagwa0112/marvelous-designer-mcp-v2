"""Pure-stdlib visual artifact validators and native option builders (WP-2).

Validates PNG (IHDR + CRC + zlib IDAT pixel reconstruction & non-blank variance),
JPEG (SOF0/SOF2 dimensions + entropy scan presence), and MP4/AVI container headers
without external dependencies. Builds V4 ``$codec: "native"`` envelopes for
RenderPropertyOptions, VideoExportOption, and PatternSnapShot*Option structs.
"""

from __future__ import annotations

import hashlib
import math
import struct
import zlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..visual_bindings import (
    PATTERN_SNAPSHOT_IMAGE_OPTION_FIELDS,
    PATTERN_SNAPSHOT_INFORMATION_OPTION_FIELDS,
    PATTERN_SNAPSHOT_LINE_OPTION_FIELDS,
    PATTERN_SNAPSHOT_SIZE_OPTION_FIELDS,
    RENDER_PROPERTY_OPTIONS_FIELDS,
)

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SOI = b"\xff\xd8"
_JPEG_SOF_MARKERS = frozenset(
    {
        0xC0,
        0xC1,
        0xC2,
        0xC3,
        0xC5,
        0xC6,
        0xC7,
        0xC9,
        0xCA,
        0xCB,
        0xCD,
        0xCE,
        0xCF,
    }
)
# Hard cap on decompressed PNG scanline buffer to guard against zip bombs (~256 MiB).
_MAX_DECOMPRESSED_PNG_BYTES = 256 * 1024 * 1024
_PNG_CHANNELS_BY_COLOR_TYPE: dict[int, int] = {
    0: 1,  # Grayscale
    2: 3,  # Truecolor RGB
    3: 1,  # Indexed palette
    4: 2,  # Grayscale + Alpha
    6: 4,  # Truecolor RGBA
}
_PNG_VALID_BIT_DEPTHS: dict[int, frozenset[int]] = {
    0: frozenset({1, 2, 4, 8, 16}),
    2: frozenset({8, 16}),
    3: frozenset({1, 2, 4, 8}),
    4: frozenset({8, 16}),
    6: frozenset({8, 16}),
}


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter_scanlines(
    raw_scanlines: bytes,
    *,
    width: int,
    height: int,
    bit_depth: int,
    color_type: int,
) -> list[bytes]:
    channels = _PNG_CHANNELS_BY_COLOR_TYPE[color_type]
    bits_per_pixel = channels * bit_depth
    row_bytes = (width * bits_per_pixel + 7) // 8
    stride = row_bytes + 1
    expected_len = stride * height
    if len(raw_scanlines) < expected_len:
        raise ValueError(
            f"IMAGE_ARTIFACT_CORRUPT: truncated PNG pixel stream "
            f"(expected {expected_len} bytes, got {len(raw_scanlines)})"
        )
    bpp = max(1, (bits_per_pixel + 7) // 8)
    prev_row = bytearray(row_bytes)
    rows: list[bytes] = []
    for y in range(height):
        offset = y * stride
        filter_type = raw_scanlines[offset]
        src = raw_scanlines[offset + 1 : offset + stride]
        cur = bytearray(row_bytes)
        if filter_type == 0:
            cur[:] = src
        elif filter_type == 1:
            for i in range(row_bytes):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (src[i] + left) & 0xFF
        elif filter_type == 2:
            for i in range(row_bytes):
                cur[i] = (src[i] + prev_row[i]) & 0xFF
        elif filter_type == 3:
            for i in range(row_bytes):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (src[i] + ((left + prev_row[i]) >> 1)) & 0xFF
        elif filter_type == 4:
            for i in range(row_bytes):
                left = cur[i - bpp] if i >= bpp else 0
                up = prev_row[i]
                up_left = prev_row[i - bpp] if i >= bpp else 0
                cur[i] = (src[i] + _paeth_predictor(left, up, up_left)) & 0xFF
        else:
            raise ValueError(f"IMAGE_ARTIFACT_CORRUPT: unknown PNG filter type {filter_type}")
        rows.append(bytes(cur))
        prev_row = cur
    return rows


def _analyze_png_pixels(
    rows: list[bytes],
    *,
    width: int,
    height: int,
    bit_depth: int,
    color_type: int,
) -> tuple[int, float]:
    """Return (unique_sample_count, channel_variance) across reconstructed PNG pixels."""
    channels = _PNG_CHANNELS_BY_COLOR_TYPE[color_type]
    bytes_per_sample = max(1, bit_depth // 8)
    bytes_per_pixel = max(1, (channels * bit_depth + 7) // 8)

    def _sample_grid(step_y: int, step_x: int) -> tuple[int, float]:
        unique_pixels: set[bytes] = set()
        count = 0
        mean = 0.0
        m2 = 0.0
        for y in range(0, height, step_y):
            row = rows[y]
            if bit_depth < 8:
                for b in row[::step_x]:
                    unique_pixels.add(bytes((b,)))
                    count += 1
                    delta = float(b) - mean
                    mean += delta / count
                    m2 += delta * (float(b) - mean)
            else:
                for x in range(0, width, step_x):
                    start = x * bytes_per_pixel
                    px = row[start : start + bytes_per_pixel]
                    if len(unique_pixels) < 256:
                        unique_pixels.add(px)
                    for c in range(channels):
                        if bytes_per_sample == 1:
                            val = float(px[c])
                        else:
                            val = float(int.from_bytes(px[c * 2 : c * 2 + 2], "big"))
                        count += 1
                        delta = val - mean
                        mean += delta / count
                        m2 += delta * (val - mean)
        variance = (m2 / count) if count > 1 else 0.0
        return len(unique_pixels), variance

    # Fast strided pass for large renders; fall back to full scan if strided appears flat
    # so fine thin-line 2D pattern snapshots are never falsely rejected as blank.
    step_y = max(1, height // 128)
    step_x = max(1, width // 128)
    unique_count, variance = _sample_grid(step_y, step_x)
    if (unique_count < 2 or variance == 0.0) and (step_x > 1 or step_y > 1):
        unique_count, variance = _sample_grid(1, 1)
    return unique_count, variance


def _verify_png(raw: bytes, *, min_width: int, min_height: int) -> dict[str, Any]:
    pos = len(_PNG_SIGNATURE)
    ihdr_parsed = False
    iend_seen = False
    width = height = bit_depth = color_type = interlace = 0
    idat_parts: list[bytes] = []

    while pos + 12 <= len(raw):
        length = struct.unpack(">I", raw[pos : pos + 4])[0]
        chunk_type = raw[pos + 4 : pos + 8]
        data_start = pos + 8
        data_end = data_start + length
        crc_end = data_end + 4
        if crc_end > len(raw):
            raise ValueError(f"IMAGE_ARTIFACT_CORRUPT: truncated PNG chunk {chunk_type!r}")
        chunk_data = raw[data_start:data_end]
        stored_crc = struct.unpack(">I", raw[data_end:crc_end])[0]
        computed_crc = zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF
        if stored_crc != computed_crc:
            raise ValueError(f"IMAGE_ARTIFACT_CORRUPT: CRC mismatch in PNG chunk {chunk_type!r}")
        if chunk_type == b"IHDR":
            if ihdr_parsed or length != 13:
                raise ValueError("IMAGE_ARTIFACT_CORRUPT: invalid PNG IHDR chunk")
            (
                width,
                height,
                bit_depth,
                color_type,
                compression,
                filter_method,
                interlace,
            ) = struct.unpack(">IIBBBBB", chunk_data)
            if compression != 0 or filter_method != 0 or interlace not in (0, 1):
                raise ValueError("IMAGE_ARTIFACT_CORRUPT: invalid PNG IHDR flags")
            if color_type not in _PNG_VALID_BIT_DEPTHS:
                raise ValueError(f"IMAGE_ARTIFACT_CORRUPT: unsupported PNG color_type {color_type}")
            if bit_depth not in _PNG_VALID_BIT_DEPTHS[color_type]:
                raise ValueError(
                    f"IMAGE_ARTIFACT_CORRUPT: invalid PNG bit_depth {bit_depth} "
                    f"for color_type {color_type}"
                )
            ihdr_parsed = True
        elif chunk_type == b"IDAT":
            if not ihdr_parsed:
                raise ValueError("IMAGE_ARTIFACT_CORRUPT: IDAT before IHDR")
            idat_parts.append(chunk_data)
        elif chunk_type == b"IEND":
            iend_seen = True
            break
        pos = crc_end

    if not ihdr_parsed or not iend_seen or not idat_parts:
        raise ValueError("IMAGE_ARTIFACT_CORRUPT: PNG missing IHDR, IDAT, or IEND chunk")
    if width < min_width or height < min_height:
        raise ValueError(
            f"IMAGE_ARTIFACT_UNDERSIZED: PNG {width}x{height} below minimum "
            f"{min_width}x{min_height}"
        )

    decompressor = zlib.decompressobj()
    try:
        pixel_stream = decompressor.decompress(b"".join(idat_parts), _MAX_DECOMPRESSED_PNG_BYTES)
        pixel_stream += decompressor.flush()
    except zlib.error as exc:
        raise ValueError(
            f"IMAGE_ARTIFACT_CORRUPT: PNG IDAT zlib decompression failed: {exc}"
        ) from exc
    if decompressor.unconsumed_tail:
        raise ValueError("IMAGE_ARTIFACT_CORRUPT: PNG decompressed payload exceeds safety cap")

    if interlace == 0:
        rows = _unfilter_scanlines(
            pixel_stream,
            width=width,
            height=height,
            bit_depth=bit_depth,
            color_type=color_type,
        )
        unique_count, variance = _analyze_png_pixels(
            rows,
            width=width,
            height=height,
            bit_depth=bit_depth,
            color_type=color_type,
        )
    else:
        if not pixel_stream:
            raise ValueError("IMAGE_ARTIFACT_CORRUPT: empty interlaced PNG stream")
        unique_bytes = set(pixel_stream)
        unique_count = len(unique_bytes)
        mean = sum(pixel_stream) / len(pixel_stream)
        variance = sum((b - mean) ** 2 for b in pixel_stream) / len(pixel_stream)

    if unique_count < 2 or variance <= 0.0:
        raise ValueError(
            "IMAGE_ARTIFACT_BLANK: PNG contains uniform/blank pixel data "
            f"(unique_samples={unique_count}, variance={variance:.6f})"
        )

    return {
        "format": "png",
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
        "unique_pixel_samples": unique_count,
        "pixel_variance": round(variance, 6),
        "non_blank": True,
    }


def _verify_jpeg(raw: bytes, *, min_width: int, min_height: int) -> dict[str, Any]:
    pos = 2
    width = height = precision = components = 0
    sof_found = False
    sos_found = False
    entropy_bytes = 0

    while pos < len(raw):
        if raw[pos] != 0xFF:
            raise ValueError("IMAGE_ARTIFACT_CORRUPT: invalid JPEG marker alignment")
        while pos < len(raw) and raw[pos] == 0xFF:
            pos += 1
        if pos >= len(raw):
            break
        marker = raw[pos]
        pos += 1
        if marker == 0xD9:  # EOI
            break
        if marker in (0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8):
            continue
        if pos + 2 > len(raw):
            raise ValueError("IMAGE_ARTIFACT_CORRUPT: truncated JPEG segment length")
        seg_len = struct.unpack(">H", raw[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > len(raw):
            raise ValueError("IMAGE_ARTIFACT_CORRUPT: invalid JPEG segment length")
        seg_data = raw[pos + 2 : pos + seg_len]
        pos += seg_len
        if marker in _JPEG_SOF_MARKERS:
            if len(seg_data) < 6:
                raise ValueError("IMAGE_ARTIFACT_CORRUPT: truncated JPEG SOF header")
            precision, height, width, components = struct.unpack(">BHHB", seg_data[:6])
            sof_found = True
        elif marker == 0xDA:  # SOS
            sos_found = True
            # Remaining bytes up to EOI are entropy-coded scan data.
            eoi = raw.rfind(b"\xff\xd9")
            if eoi == -1 or eoi <= pos:
                raise ValueError("IMAGE_ARTIFACT_CORRUPT: JPEG missing scan data or EOI marker")
            entropy_bytes = eoi - pos
            break

    if not sof_found:
        raise ValueError("IMAGE_ARTIFACT_CORRUPT: JPEG missing SOF0/SOF2 frame header")
    if not sos_found or entropy_bytes <= 0:
        raise ValueError("IMAGE_ARTIFACT_CORRUPT: JPEG missing entropy-coded image data")
    if width < min_width or height < min_height:
        raise ValueError(
            f"IMAGE_ARTIFACT_UNDERSIZED: JPEG {width}x{height} below minimum "
            f"{min_width}x{min_height}"
        )
    return {
        "format": "jpeg",
        "width": width,
        "height": height,
        "bit_depth": precision,
        "components": components,
        "non_blank": True,
    }


def verify_image_artifact(
    path: Path | str,
    *,
    min_width: int = 64,
    min_height: int = 64,
) -> dict[str, Any]:
    """Verify a PNG or JPEG image artifact on disk using pure stdlib parsing."""
    if type(min_width) is not int or min_width < 1 or type(min_height) is not int or min_height < 1:
        raise ValueError("IMAGE_MIN_DIMENSIONS_INVALID")
    target = Path(path)
    if not target.exists() or not target.is_file():
        raise ValueError(f"IMAGE_ARTIFACT_MISSING: {target}")
    raw = target.read_bytes()
    if not raw:
        raise ValueError(f"IMAGE_ARTIFACT_EMPTY: {target}")
    sha256 = hashlib.sha256(raw).hexdigest()
    if raw.startswith(_PNG_SIGNATURE):
        meta = _verify_png(raw, min_width=min_width, min_height=min_height)
    elif raw.startswith(_JPEG_SOI):
        meta = _verify_jpeg(raw, min_width=min_width, min_height=min_height)
    else:
        raise ValueError(f"IMAGE_ARTIFACT_UNSUPPORTED_FORMAT: {target}")
    return {
        "path": str(target.resolve()),
        "size_bytes": len(raw),
        "sha256": sha256,
        **meta,
    }


def verify_video_artifact(path: Path | str) -> dict[str, Any]:
    """Verify a non-empty MP4 (ISO BMFF ``ftyp``) or AVI (``RIFF``/``AVI ``) video file."""
    target = Path(path)
    if not target.exists() or not target.is_file():
        raise ValueError(f"VIDEO_ARTIFACT_MISSING: {target}")
    raw = target.read_bytes()
    if len(raw) < 12:
        raise ValueError(f"VIDEO_ARTIFACT_EMPTY_OR_TRUNCATED: {target}")
    sha256 = hashlib.sha256(raw).hexdigest()

    if raw[4:8] == b"ftyp":
        box_size = struct.unpack(">I", raw[0:4])[0]
        if box_size < 12 or box_size > len(raw):
            raise ValueError(f"VIDEO_ARTIFACT_CORRUPT_MP4_BOX: {target}")
        brand = raw[8:12].decode("ascii", errors="replace").strip()
        return {
            "path": str(target.resolve()),
            "format": "mp4",
            "major_brand": brand,
            "size_bytes": len(raw),
            "sha256": sha256,
        }
    if raw[0:4] == b"RIFF" and raw[8:12] == b"AVI ":
        riff_size = struct.unpack("<I", raw[4:8])[0]
        if riff_size < 4:
            raise ValueError(f"VIDEO_ARTIFACT_CORRUPT_AVI_HEADER: {target}")
        return {
            "path": str(target.resolve()),
            "format": "avi",
            "riff_size": riff_size,
            "size_bytes": len(raw),
            "sha256": sha256,
        }
    raise ValueError(f"VIDEO_ARTIFACT_INVALID_HEADER: {target}")


def _check_field_types(
    fields: Mapping[str, Any], schema: Mapping[str, str], *, struct_name: str
) -> dict[str, Any]:
    checked: dict[str, Any] = {}
    for key, val in fields.items():
        if key not in schema:
            raise ValueError(f"UNKNOWN_OPTION_FIELD:{struct_name}.{key}")
        expected = schema[key]
        if expected == "bool":
            if type(val) is not bool:
                raise ValueError(f"OPTION_FIELD_TYPE_MISMATCH:{struct_name}.{key}:expected_bool")
            checked[key] = val
        elif expected == "int":
            if type(val) is not int:
                raise ValueError(f"OPTION_FIELD_TYPE_MISMATCH:{struct_name}.{key}:expected_int")
            checked[key] = val
        elif expected == "float":
            if type(val) not in (int, float) or not math.isfinite(float(val)):
                raise ValueError(f"OPTION_FIELD_TYPE_MISMATCH:{struct_name}.{key}:expected_float")
            checked[key] = float(val)
        elif expected == "str":
            if type(val) is not str:
                raise ValueError(f"OPTION_FIELD_TYPE_MISMATCH:{struct_name}.{key}:expected_str")
            checked[key] = val
        else:
            raise ValueError(f"UNSUPPORTED_OPTION_FIELD_TYPE:{struct_name}.{key}:{expected}")
    return checked


def build_render_options(
    overrides: Mapping[str, Any] | None = None,
    *,
    max_render_time_ceiling: float = 120.0,
    clamp_max_render_time: bool = False,
) -> dict[str, Any]:
    """Build a V4 ``$codec: "native"`` RenderPropertyOptions envelope.

    Enforces ``0 < m_MaxRenderTime <= max_render_time_ceiling`` to prevent
    unbounded raytrace hangs.
    """
    if (
        type(max_render_time_ceiling) not in (int, float)
        or not math.isfinite(float(max_render_time_ceiling))
        or float(max_render_time_ceiling) <= 0.0
    ):
        raise ValueError("RENDER_MAX_TIME_CEILING_INVALID")
    ceiling = float(max_render_time_ceiling)

    fields: dict[str, Any] = {
        "m_LightQuality": 1,
        "m_MaterialQuality": 1,
        "m_NoiseThreshold": 0.05,
        "m_MaxRenderTime": min(30.0, ceiling),
        "m_bCPUSupporting": True,
        "m_bLinearWorkFlow": True,
    }
    if overrides:
        validated = _check_field_types(
            overrides, RENDER_PROPERTY_OPTIONS_FIELDS, struct_name="RenderPropertyOptions"
        )
        fields.update(validated)

    max_time = float(fields["m_MaxRenderTime"])
    if max_time <= 0.0 or not math.isfinite(max_time):
        raise ValueError("RENDER_MAX_TIME_INVALID: m_MaxRenderTime must be positive and finite")
    if max_time > ceiling:
        if clamp_max_render_time:
            fields["m_MaxRenderTime"] = ceiling
        else:
            raise ValueError(
                f"RENDER_MAX_TIME_EXCEEDS_CEILING: {max_time}s exceeds ceiling {ceiling}s"
            )
    return {
        "$codec": "native",
        "type": "RenderPropertyOptions",
        "fields": fields,
    }


def build_video_options(
    start_frame: int,
    end_frame: int,
    *,
    fps: int = 30,
    width: int = 1280,
    height: int = 720,
) -> dict[str, Any]:
    """Build a validated V4 ``$codec: "native"`` VideoExportOption envelope."""
    for name, val in (
        ("start_frame", start_frame),
        ("end_frame", end_frame),
        ("fps", fps),
        ("width", width),
        ("height", height),
    ):
        if type(val) is not int:
            raise ValueError(f"VIDEO_OPTION_TYPE_INVALID:{name}")
    if start_frame < 0 or end_frame <= start_frame:
        raise ValueError("VIDEO_FRAME_RANGE_INVALID: require 0 <= start_frame < end_frame")
    if not (1 <= fps <= 240):
        raise ValueError("VIDEO_FPS_OUT_OF_RANGE: fps must be in [1, 240]")
    if not (64 <= width <= 7680) or not (64 <= height <= 4320):
        raise ValueError("VIDEO_RESOLUTION_OUT_OF_RANGE")
    return {
        "$codec": "native",
        "type": "VideoExportOption",
        "fields": {
            "startFrame": start_frame,
            "endFrame": end_frame,
            "fps": fps,
            "width": width,
            "height": height,
        },
    }


def build_pattern_snapshot_image_options(
    *,
    show_fabric_texture: bool = True,
    show_graphic_texture: bool = True,
    show_pattern_texture: bool = True,
    fabric_texture_opacity: int = 100,
) -> dict[str, Any]:
    """Build a V4 ``PatternSnapShotImageOption`` envelope."""
    if type(fabric_texture_opacity) is not int or not (0 <= fabric_texture_opacity <= 100):
        raise ValueError("PATTERN_SNAPSHOT_OPACITY_OUT_OF_RANGE")
    fields = _check_field_types(
        {
            "ShowFabricTexture": show_fabric_texture,
            "ShowGraphicTexture": show_graphic_texture,
            "ShowPatternTexture": show_pattern_texture,
            "FabricTextureOpacity": fabric_texture_opacity,
        },
        PATTERN_SNAPSHOT_IMAGE_OPTION_FIELDS,
        struct_name="PatternSnapShotImageOption",
    )
    return {"$codec": "native", "type": "PatternSnapShotImageOption", "fields": fields}


def build_pattern_snapshot_info_options(
    *,
    show_pattern_name: bool = True,
    show_annotations: bool = True,
    show_grainline: bool = True,
    show_line_length: bool = True,
    show_button_hole: bool = True,
    show_seam_taping: bool = False,
    show_measurement_2d: bool = False,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a V4 ``PatternSnapShotInformationOption`` envelope."""
    raw: dict[str, Any] = {
        "ShowPatternName": show_pattern_name,
        "ShowPatternAnnotation": show_annotations,
        "ShowGrainLine": show_grainline,
        "ShowLineLength": show_line_length,
        "ShowButtonHole": show_button_hole,
        "ShowSeamTaping": show_seam_taping,
        "ShowMeasurement2D": show_measurement_2d,
    }
    if overrides:
        raw.update(overrides)
    fields = _check_field_types(
        raw,
        PATTERN_SNAPSHOT_INFORMATION_OPTION_FIELDS,
        struct_name="PatternSnapShotInformationOption",
    )
    return {"$codec": "native", "type": "PatternSnapShotInformationOption", "fields": fields}


def build_pattern_snapshot_line_options(
    *,
    show_pattern_outline: bool = True,
    show_internal_line: bool = True,
    show_baseline: bool = True,
    show_notch: bool = True,
    show_seam_allowance: bool = False,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a V4 ``PatternSnapShotLineOption`` envelope."""
    raw: dict[str, Any] = {
        "ShowPatternOutline": show_pattern_outline,
        "ShowInternalLine": show_internal_line,
        "ShowBaseline": show_baseline,
        "ShowNotch": show_notch,
        "ShowSeamAllowance": show_seam_allowance,
    }
    if overrides:
        raw.update(overrides)
    fields = _check_field_types(
        raw,
        PATTERN_SNAPSHOT_LINE_OPTION_FIELDS,
        struct_name="PatternSnapShotLineOption",
    )
    return {"$codec": "native", "type": "PatternSnapShotLineOption", "fields": fields}


def build_pattern_snapshot_size_options(
    *,
    width: float = 2048.0,
    height: float = 2048.0,
    resolution: int = 150,
    unit: int = 3,
    orientation: int = 0,
    paper_preset: int = 0,
) -> dict[str, Any]:
    """Build a V4 ``PatternSnapShotSizeOption`` envelope (default unit=3 Pixel)."""
    if (
        type(width) not in (int, float)
        or not math.isfinite(float(width))
        or float(width) < 64.0
        or type(height) not in (int, float)
        or not math.isfinite(float(height))
        or float(height) < 64.0
    ):
        raise ValueError("PATTERN_SNAPSHOT_SIZE_INVALID")
    if type(resolution) is not int or not (72 <= resolution <= 1200):
        raise ValueError("PATTERN_SNAPSHOT_RESOLUTION_INVALID")
    fields = _check_field_types(
        {
            "m_width": float(width),
            "m_height": float(height),
            "m_resolution": resolution,
            "m_unit": unit,
            "m_orientation": orientation,
            "m_paperPreset": paper_preset,
        },
        PATTERN_SNAPSHOT_SIZE_OPTION_FIELDS,
        struct_name="PatternSnapShotSizeOption",
    )
    return {"$codec": "native", "type": "PatternSnapShotSizeOption", "fields": fields}


def build_pattern_snapshot_options(
    *,
    width: int = 2048,
    height: int = 2048,
    show_annotations: bool = True,
    show_grainline: bool = True,
    show_line_length: bool = True,
    show_pattern_name: bool = True,
    show_fabric_texture: bool = True,
    show_internal_line: bool = True,
    resolution: int = 150,
) -> dict[str, dict[str, Any]]:
    """Build all four V4 PatternSnapShot*Option envelopes together."""
    return {
        "image": build_pattern_snapshot_image_options(
            show_fabric_texture=show_fabric_texture,
        ),
        "information": build_pattern_snapshot_info_options(
            show_pattern_name=show_pattern_name,
            show_annotations=show_annotations,
            show_grainline=show_grainline,
            show_line_length=show_line_length,
        ),
        "line": build_pattern_snapshot_line_options(
            show_internal_line=show_internal_line,
        ),
        "size": build_pattern_snapshot_size_options(
            width=float(width),
            height=float(height),
            resolution=resolution,
        ),
    }
