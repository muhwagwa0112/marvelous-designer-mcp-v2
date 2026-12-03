"""Validation, nested ApiTypes DTO builders, .zfab archive checks & PBR readback diffs for WP-5."""

from __future__ import annotations

import hashlib
import io
import math
import os
import re
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .. import fabric_physics
from ..material_ops_bindings import (
    MATERIAL_TARGET_COMPONENT_ENUM,
    OBJECT_BROWSER_TYPE_ENUM,
    TEXTURE_MAP_TARGET_ENUM,
)

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_VALID_OB_TYPES = frozenset(OBJECT_BROWSER_TYPE_ENUM)
_VALID_MAP_TARGETS = frozenset(TEXTURE_MAP_TARGET_ENUM)
_VALID_TARGET_COMPONENTS = frozenset(MATERIAL_TARGET_COMPONENT_ENUM)
_CLO_ZFAB_HEADER = b" FAB        CLO "


class MaterialOpsError(ValueError):
    """Structured error raised on invalid WP-5 fabric/PBR/material payloads or readback drift."""

    def __init__(
        self,
        reason_code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{reason_code}: {message}")
        self.reason_code = reason_code
        self.message = message
        self.details = dict(details or {})


def _require_nonneg_int(value: Any, label: str) -> int:
    if type(value) is not int or value < 0:
        raise MaterialOpsError(
            "INVALID_INDEX",
            f"{label} must be a non-negative integer, got {value!r}",
        )
    return value


def _require_bool(value: Any, label: str) -> bool:
    if type(value) is not bool:
        raise MaterialOpsError(
            "INVALID_BOOLEAN",
            f"{label} must be a bool, got {value!r}",
        )
    return value


def _require_finite_float(value: Any, label: str) -> float:
    if type(value) not in (int, float):
        raise MaterialOpsError(
            "INVALID_NUMBER",
            f"{label} must be a finite number, got {value!r}",
        )
    numeric = float(value)
    if not math.isfinite(numeric):
        raise MaterialOpsError(
            "INVALID_NUMBER",
            f"{label} must be finite, got {value!r}",
        )
    return numeric


def validate_rgba(rgba: Sequence[float]) -> tuple[float, float, float, float]:
    """Validate normalized RGBA floats in ``[0.0, 1.0]`` for ``SetFabricPBRMaterialBaseColor``."""
    if not isinstance(rgba, (tuple, list)) or len(rgba) != 4:
        raise MaterialOpsError(
            "INVALID_RGBA",
            f"rgba must be a 4-element sequence in [0.0, 1.0], got {rgba!r}",
        )
    out: list[float] = []
    for idx, item in enumerate(rgba):
        val = _require_finite_float(item, f"rgba[{idx}]")
        if val < 0.0 or val > 1.0:
            raise MaterialOpsError(
                "INVALID_RGBA",
                f"rgba[{idx}] must be in [0.0, 1.0], got {val}",
                details={"channel": idx, "value": val},
            )
        out.append(val)
    return (out[0], out[1], out[2], out[3])


def validate_hex_color(value: str) -> str:
    """Validate and normalize a ``#RGB``, ``#RRGGBB``, or ``#RRGGBBAA`` hex color string."""
    if type(value) is not str:
        raise MaterialOpsError("INVALID_HEX_COLOR", f"hex color must be str, got {value!r}")
    stripped = value.strip()
    if not _HEX_COLOR_RE.fullmatch(stripped):
        raise MaterialOpsError(
            "INVALID_HEX_COLOR",
            f"hex color must match #RGB, #RRGGBB, or #RRGGBBAA, got {value!r}",
        )
    body = stripped[1:].upper()
    if len(body) == 3:
        body = "".join(ch * 2 for ch in body)
    return "#" + body


def build_transform_options(
    *,
    angle: float | None = None,
    aspect_ratio_fixed: bool | None = None,
    height_mm: float | None = None,
    height_percent: float | None = None,
    pos_x: float | None = None,
    pos_y: float | None = None,
    width_mm: float | None = None,
    width_percent: float | None = None,
) -> dict[str, Any]:
    """Build a V4 ``$codec: native`` ``TransformOptions`` payload with explicit fields only."""
    fields: dict[str, Any] = {}
    if angle is not None:
        fields["angle"] = _require_finite_float(angle, "angle")
    if aspect_ratio_fixed is not None:
        fields["aspectRatioFixed"] = _require_bool(aspect_ratio_fixed, "aspect_ratio_fixed")
    for key, val, positive in (
        ("heightMm", height_mm, True),
        ("heightPercent", height_percent, True),
        ("posX", pos_x, False),
        ("posY", pos_y, False),
        ("widthMm", width_mm, True),
        ("widthPercent", width_percent, True),
    ):
        if val is None:
            continue
        num = _require_finite_float(val, key)
        if positive and num <= 0.0:
            raise MaterialOpsError(
                "INVALID_TRANSFORM_DIMENSION",
                f"{key} must be strictly positive, got {num}",
            )
        fields[key] = num
    if not fields:
        raise MaterialOpsError(
            "EMPTY_TRANSFORM_OPTIONS",
            "At least one TransformOptions field must be specified",
        )
    return {"$codec": "native", "type": "TransformOptions", "fields": fields}


def build_object_browser_context(
    *,
    object_type: str = "OB_TYPE_FABRIC",
    colorway_index: int = 0,
    style_chip_index: int | None = None,
    sub_item_index: int | None = None,
    folder_name: str | None = None,
    target_print: str | None = None,
    include_prints: bool | None = None,
    include_unused: bool | None = None,
    show_all_colorways: bool | None = None,
    b_show_all_colorways: bool | None = None,
) -> dict[str, Any]:
    """Build a V4 ``$codec: native`` ``ObjectBrowserContextOptions`` payload."""
    if not isinstance(object_type, str) or object_type not in _VALID_OB_TYPES:
        raise MaterialOpsError(
            "INVALID_OBJECT_BROWSER_TYPE",
            f"object_type must be one of {sorted(_VALID_OB_TYPES)}, got {object_type!r}",
        )
    fields: dict[str, Any] = {
        "type": {"$codec": "enum", "type": "ObjectBrowserType", "name": object_type},
        "colorwayIndex": _require_nonneg_int(colorway_index, "colorway_index"),
    }
    if style_chip_index is not None:
        fields["styleChipIndex"] = _require_nonneg_int(style_chip_index, "style_chip_index")
    if sub_item_index is not None:
        fields["subItemIndex"] = _require_nonneg_int(sub_item_index, "sub_item_index")
    if folder_name is not None:
        if type(folder_name) is not str:
            raise MaterialOpsError("INVALID_STRING", "folder_name must be str")
        fields["folderName"] = folder_name
    if target_print is not None:
        if type(target_print) is not str:
            raise MaterialOpsError("INVALID_STRING", "target_print must be str")
        fields["targetPrint"] = target_print
    if include_prints is not None:
        fields["bIncludePrints"] = _require_bool(include_prints, "include_prints")
    if include_unused is not None:
        fields["bIncludeUnusedObjects"] = _require_bool(include_unused, "include_unused")
    if show_all_colorways is not None:
        fields["showAllColorways"] = _require_bool(show_all_colorways, "show_all_colorways")
    if b_show_all_colorways is not None:
        fields["bShowAllColorways"] = _require_bool(b_show_all_colorways, "b_show_all_colorways")
    return {"$codec": "native", "type": "ObjectBrowserContextOptions", "fields": fields}


def build_property_editor_context(
    *,
    map_type: str = "TEXTURE_MAP_BASE_COLOR",
    material_side: int = 0,
) -> dict[str, Any]:
    """Build a V4 ``$codec: native`` ``PropertyEditorContextOptions`` payload."""
    if not isinstance(map_type, str) or map_type not in _VALID_MAP_TARGETS:
        raise MaterialOpsError(
            "INVALID_TEXTURE_MAP_TARGET",
            f"map_type must be one of {sorted(_VALID_MAP_TARGETS)}, got {map_type!r}",
        )
    side = _require_nonneg_int(material_side, "material_side")
    if side not in (0, 1, 2):
        raise MaterialOpsError(
            "INVALID_MATERIAL_SIDE",
            f"material_side must be 0 (front), 1 (back), or 2 (side), got {side}",
        )
    return {
        "$codec": "native",
        "type": "PropertyEditorContextOptions",
        "fields": {
            "mapType": {"$codec": "enum", "type": "TextureMapTarget", "name": map_type},
            "materialSide": side,
        },
    }


def _build_map_transformation(spec: Mapping[str, Any]) -> dict[str, Any]:
    allowed_floats = {
        "angle",
        "height_mm",
        "height_percent",
        "position_x_mm",
        "position_y_mm",
        "width_mm",
        "width_percent",
    }
    fields: dict[str, Any] = {}
    for key, val in spec.items():
        if key == "aspect_ratio_on":
            fields[key] = _require_bool(val, key)
        elif key in allowed_floats:
            fields[key] = _require_finite_float(val, key)
        else:
            raise MaterialOpsError(
                "UNKNOWN_MAP_TRANSFORMATION_FIELD",
                f"Unknown MaterialMapTransformationOptions field {key!r}",
            )
    return {"$codec": "native", "type": "MaterialMapTransformationOptions", "fields": fields}


def _build_face_options(spec: Mapping[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if "type" in spec:
        fields["type"] = _require_nonneg_int(spec["type"], "face.type")
    if "texture_mapping" in spec:
        fields["texture_mapping"] = _require_nonneg_int(
            spec["texture_mapping"], "face.texture_mapping"
        )
    if "base_color" in spec:
        bc = spec["base_color"]
        if not isinstance(bc, Mapping):
            raise MaterialOpsError("INVALID_FACE_OPTIONS", "base_color must be a mapping")
        bc_fields: dict[str, Any] = {}
        if "color_hex_or_name" in bc:
            color = bc["color_hex_or_name"]
            if type(color) is not str or not color.strip():
                raise MaterialOpsError("INVALID_COLOR", "color_hex_or_name must be nonempty str")
            bc_fields["color_hex_or_name"] = (
                validate_hex_color(color) if color.strip().startswith("#") else color.strip()
            )
        if "map" in bc:
            bm = bc["map"]
            if not isinstance(bm, Mapping):
                raise MaterialOpsError("INVALID_FACE_OPTIONS", "base_color.map must be a mapping")
            bm_fields: dict[str, Any] = {}
            for bkey in ("desaturate_enabled", "has_map", "recolor_enabled", "switch_enabled"):
                if bkey in bm:
                    bm_fields[bkey] = _require_bool(bm[bkey], f"base_color.map.{bkey}")
            for fkey in ("shadow_brightness", "shadow_intensity"):
                if fkey in bm:
                    bm_fields[fkey] = _require_finite_float(bm[fkey], f"base_color.map.{fkey}")
            if "image_path" in bm:
                if type(bm["image_path"]) is not str:
                    raise MaterialOpsError("INVALID_PATH", "base_color.map.image_path must be str")
                bm_fields["image_path"] = bm["image_path"]
            if "transformation" in bm:
                bm_fields["transformation"] = _build_map_transformation(bm["transformation"])
            bc_fields["map"] = {
                "$codec": "native",
                "type": "MaterialBaseColorMapOptions",
                "fields": bm_fields,
            }
        fields["base_color"] = {
            "$codec": "native",
            "type": "MaterialBaseColorOptions",
            "fields": bc_fields,
        }
    if "normal_map" in spec:
        nm = spec["normal_map"]
        if not isinstance(nm, Mapping):
            raise MaterialOpsError("INVALID_FACE_OPTIONS", "normal_map must be a mapping")
        nm_fields: dict[str, Any] = {}
        if "has_normal_map" in nm:
            nm_fields["has_normal_map"] = _require_bool(nm["has_normal_map"], "has_normal_map")
        if "image_path" in nm:
            if type(nm["image_path"]) is not str:
                raise MaterialOpsError("INVALID_PATH", "normal_map.image_path must be str")
            nm_fields["image_path"] = nm["image_path"]
        if "intensity" in nm:
            nm_fields["intensity"] = _require_finite_float(nm["intensity"], "normal_map.intensity")
        if "transformation" in nm:
            nm_fields["transformation"] = _build_map_transformation(nm["transformation"])
        fields["normal_map"] = {
            "$codec": "native",
            "type": "MaterialNormalMapOptions",
            "fields": nm_fields,
        }
    if "reflection" in spec:
        rf = spec["reflection"]
        if not isinstance(rf, Mapping):
            raise MaterialOpsError("INVALID_FACE_OPTIONS", "reflection must be a mapping")
        rf_fields: dict[str, Any] = {}
        if "metalness" in rf:
            rf_fields["metalness"] = _require_finite_float(rf["metalness"], "reflection.metalness")
        if "reflection_intensity" in rf:
            rf_fields["reflection_intensity"] = _require_finite_float(
                rf["reflection_intensity"], "reflection.reflection_intensity"
            )
        if "roughness" in rf:
            rg = rf["roughness"]
            if not isinstance(rg, Mapping):
                raise MaterialOpsError("INVALID_FACE_OPTIONS", "roughness must be a mapping")
            rg_fields: dict[str, Any] = {}
            for bkey in ("has_map", "invert"):
                if bkey in rg:
                    rg_fields[bkey] = _require_bool(rg[bkey], f"roughness.{bkey}")
            for ikey in ("map_intensity", "type"):
                if ikey in rg:
                    rg_fields[ikey] = _require_nonneg_int(rg[ikey], f"roughness.{ikey}")
            if "image_path" in rg:
                if type(rg["image_path"]) is not str:
                    raise MaterialOpsError("INVALID_PATH", "roughness.image_path must be str")
                rg_fields["image_path"] = rg["image_path"]
            rf_fields["roughness"] = {
                "$codec": "native",
                "type": "MaterialRoughnessOptions",
                "fields": rg_fields,
            }
        if "metalness_map" in rf:
            mm = rf["metalness_map"]
            if not isinstance(mm, Mapping):
                raise MaterialOpsError("INVALID_FACE_OPTIONS", "metalness_map must be a mapping")
            mm_fields: dict[str, Any] = {}
            if "has_map" in mm:
                mm_fields["has_map"] = _require_bool(mm["has_map"], "metalness_map.has_map")
            if "image_path" in mm:
                if type(mm["image_path"]) is not str:
                    raise MaterialOpsError("INVALID_PATH", "metalness_map.image_path must be str")
                mm_fields["image_path"] = mm["image_path"]
            if "transformation" in mm:
                mm_fields["transformation"] = _build_map_transformation(mm["transformation"])
            rf_fields["metalness_map"] = {
                "$codec": "native",
                "type": "MaterialMetalnessMapOptions",
                "fields": mm_fields,
            }
        fields["reflection"] = {
            "$codec": "native",
            "type": "MaterialReflectionOptions",
            "fields": rf_fields,
        }
    if "opacity" in spec:
        op = spec["opacity"]
        if not isinstance(op, Mapping):
            raise MaterialOpsError("INVALID_FACE_OPTIONS", "opacity must be a mapping")
        op_fields: dict[str, Any] = {}
        if "opacity_value" in op:
            op_fields["opacity_value"] = _require_finite_float(
                op["opacity_value"], "opacity.opacity_value"
            )
        if "map" in op:
            om = op["map"]
            if not isinstance(om, Mapping):
                raise MaterialOpsError("INVALID_FACE_OPTIONS", "opacity.map must be a mapping")
            om_fields: dict[str, Any] = {}
            if "has_map" in om:
                om_fields["has_map"] = _require_bool(om["has_map"], "opacity.map.has_map")
            if "image_path" in om:
                if type(om["image_path"]) is not str:
                    raise MaterialOpsError("INVALID_PATH", "opacity.map.image_path must be str")
                om_fields["image_path"] = om["image_path"]
            if "mode" in om:
                om_fields["mode"] = _require_nonneg_int(om["mode"], "opacity.map.mode")
            if "transformation" in om:
                om_fields["transformation"] = _build_map_transformation(om["transformation"])
            op_fields["map"] = {
                "$codec": "native",
                "type": "MaterialOpacityMapOptions",
                "fields": om_fields,
            }
        fields["opacity"] = {
            "$codec": "native",
            "type": "MaterialOpacityOptions",
            "fields": op_fields,
        }
    if "displacement_map" in spec:
        dm = spec["displacement_map"]
        if not isinstance(dm, Mapping):
            raise MaterialOpsError("INVALID_FACE_OPTIONS", "displacement_map must be a mapping")
        dm_fields: dict[str, Any] = {}
        for fkey in ("amount_mm", "clipping_mm", "particle_distance_mm", "shift_mm"):
            if fkey in dm:
                dm_fields[fkey] = _require_finite_float(dm[fkey], f"displacement_map.{fkey}")
        for bkey in ("has_displacement_map", "keep_continuity"):
            if bkey in dm:
                dm_fields[bkey] = _require_bool(dm[bkey], f"displacement_map.{bkey}")
        if "image_path" in dm:
            if type(dm["image_path"]) is not str:
                raise MaterialOpsError("INVALID_PATH", "displacement_map.image_path must be str")
            dm_fields["image_path"] = dm["image_path"]
        fields["displacement_map"] = {
            "$codec": "native",
            "type": "MaterialDisplacementMapOptions",
            "fields": dm_fields,
        }
    return {"$codec": "native", "type": "MaterialFaceOptions", "fields": fields}


def build_material_property_options(
    *,
    front: Mapping[str, Any] | None = None,
    back: Mapping[str, Any] | None = None,
    side: Mapping[str, Any] | None = None,
    material_type: int | None = None,
    physical_preset: str | None = None,
    physical_thickness_mm: float | None = None,
    physical_type: int | None = None,
    target_component: str | None = None,
    context_material_type: int | None = None,
    context_print_type: int | None = None,
    context_texture_mapping_type: int | None = None,
) -> dict[str, Any]:
    """Build a 4-level nested V4 ``$codec: native`` ``MaterialPropertyOptions`` envelope."""
    fields: dict[str, Any] = {}
    if front is not None:
        fields["front"] = _build_face_options(front)
    if back is not None:
        fields["back"] = _build_face_options(back)
    if side is not None:
        fields["side"] = _build_face_options(side)
    if material_type is not None:
        fields["material_type"] = _require_nonneg_int(material_type, "material_type")
    if physical_preset is not None:
        if type(physical_preset) is not str:
            raise MaterialOpsError("INVALID_STRING", "physical_preset must be str")
        fields["physical_preset"] = physical_preset
    if physical_thickness_mm is not None:
        val = _require_finite_float(physical_thickness_mm, "physical_thickness_mm")
        if val < 0.0:
            raise MaterialOpsError("INVALID_NUMBER", "physical_thickness_mm must be >= 0")
        fields["physical_thickness_mm"] = val
    if physical_type is not None:
        fields["physical_type"] = _require_nonneg_int(physical_type, "physical_type")

    ctx_fields: dict[str, Any] = {}
    if target_component is not None:
        if (
            not isinstance(target_component, str)
            or target_component not in _VALID_TARGET_COMPONENTS
        ):
            raise MaterialOpsError(
                "INVALID_TARGET_COMPONENT",
                f"target_component must be one of {sorted(_VALID_TARGET_COMPONENTS)}, "
                f"got {target_component!r}",
            )
        ctx_fields["targetComponent"] = {
            "$codec": "enum",
            "type": "MaterialTargetComponent",
            "name": target_component,
        }
    if context_material_type is not None:
        ctx_fields["materialType"] = _require_nonneg_int(
            context_material_type, "context_material_type"
        )
    if context_print_type is not None:
        ctx_fields["printType"] = _require_nonneg_int(context_print_type, "context_print_type")
    if context_texture_mapping_type is not None:
        ctx_fields["textureMappingType"] = _require_nonneg_int(
            context_texture_mapping_type, "context_texture_mapping_type"
        )
    if ctx_fields:
        fields["contextOptions"] = {
            "$codec": "native",
            "type": "MaterialContextOptions",
            "fields": ctx_fields,
        }
    return {"$codec": "native", "type": "MaterialPropertyOptions", "fields": fields}


def verify_zfab_archive(path: Path | str) -> dict[str, Any]:
    """Validate that ``path`` is a non-empty, CRC-clean `.zfab` ZIP archive with SHA-256."""
    target = Path(path)
    if not target.is_file():
        raise MaterialOpsError("ZFAB_ARCHIVE_MISSING", f".zfab file not found: {target}")
    raw = target.read_bytes()
    if not raw:
        raise MaterialOpsError("ZFAB_ARCHIVE_EMPTY", f".zfab file is empty: {target}")
    sha256 = hashlib.sha256(raw).hexdigest()
    zip_start = raw.find(b"PK\x03\x04")
    if zip_start < 0:
        raise MaterialOpsError(
            "ZFAB_ARCHIVE_INVALID",
            f".zfab file contains no ZIP payload (PK\\x03\\x04 header missing): {target}",
        )
    prefix = raw[:zip_start]
    has_clo_header = prefix.startswith(_CLO_ZFAB_HEADER)
    try:
        with zipfile.ZipFile(io.BytesIO(raw), "r") as archive:
            bad_entry = archive.testzip()
            if bad_entry is not None:
                raise MaterialOpsError(
                    "ZFAB_ARCHIVE_CORRUPT",
                    f"CRC check failed for entry {bad_entry!r} in {target}",
                )
            entries = sorted(archive.namelist())
    except zipfile.BadZipFile as exc:
        raise MaterialOpsError(
            "ZFAB_ARCHIVE_INVALID",
            f"Invalid ZIP structure inside .zfab {target}: {exc}",
        ) from exc
    if not entries:
        raise MaterialOpsError("ZFAB_ARCHIVE_EMPTY", f".zfab archive has no entries: {target}")
    fab_entries = [name for name in entries if name.lower().endswith(".fab")]
    physics_fields: dict[str, float] | None = None
    if len(fab_entries) == 1:
        try:
            physics_fields = fabric_physics.read_physics(target)["fields"]
        except ValueError:
            physics_fields = None
    return {
        "path": str(target.resolve()),
        "size_bytes": len(raw),
        "sha256": sha256,
        "prefix_bytes": len(prefix),
        "has_clo_header": has_clo_header,
        "entries": entries,
        "fab_entries": fab_entries,
        "has_fab_entry": bool(fab_entries),
        "physics_fields": physics_fields,
    }


def _normalize_path_for_compare(value: str) -> str:
    return os.path.normcase(os.path.normpath(value.strip()))


def _diff_values(
    key: str,
    expected: Any,
    observed: Any,
    *,
    tol: float,
    mismatches: list[dict[str, Any]],
) -> None:
    if isinstance(expected, Mapping):
        if not isinstance(observed, Mapping):
            mismatches.append(
                {
                    "field": key,
                    "expected": dict(expected),
                    "observed": observed,
                    "reason": "type_mismatch",
                }
            )
            return
        for sub_key, sub_exp in expected.items():
            full_key = f"{key}.{sub_key}"
            if sub_key not in observed:
                mismatches.append(
                    {
                        "field": full_key,
                        "expected": sub_exp,
                        "observed": None,
                        "reason": "missing_in_observed",
                    }
                )
            else:
                _diff_values(full_key, sub_exp, observed[sub_key], tol=tol, mismatches=mismatches)
        return

    if type(expected) is bool:
        if type(observed) is not bool or observed is not expected:
            mismatches.append(
                {
                    "field": key,
                    "expected": expected,
                    "observed": observed,
                    "reason": "bool_mismatch",
                }
            )
        return

    if type(expected) is int:
        if type(observed) is not int or observed != expected:
            mismatches.append(
                {
                    "field": key,
                    "expected": expected,
                    "observed": observed,
                    "reason": "int_mismatch",
                }
            )
        return

    if type(expected) is float:
        if (
            type(observed) not in (int, float)
            or not math.isfinite(float(observed))
            or not math.isclose(float(expected), float(observed), rel_tol=0.0, abs_tol=tol)
        ):
            mismatches.append(
                {
                    "field": key,
                    "expected": expected,
                    "observed": observed,
                    "reason": "float_tolerance_exceeded",
                }
            )
        return

    if isinstance(expected, (tuple, list)):
        if not isinstance(observed, (tuple, list)) or len(expected) != len(observed):
            mismatches.append(
                {
                    "field": key,
                    "expected": list(expected),
                    "observed": observed,
                    "reason": "sequence_length_or_type_mismatch",
                }
            )
            return
        for idx, (e_item, o_item) in enumerate(zip(expected, observed, strict=True)):
            _diff_values(f"{key}[{idx}]", e_item, o_item, tol=tol, mismatches=mismatches)
        return

    if isinstance(expected, str):
        if not isinstance(observed, str):
            mismatches.append(
                {
                    "field": key,
                    "expected": expected,
                    "observed": observed,
                    "reason": "string_type_mismatch",
                }
            )
            return
        is_path = key.endswith(("_path", "_map")) or ".maps." in f".{key}."
        if is_path:
            if _normalize_path_for_compare(expected) != _normalize_path_for_compare(observed):
                mismatches.append(
                    {
                        "field": key,
                        "expected": expected,
                        "observed": observed,
                        "reason": "path_mismatch",
                    }
                )
        elif expected != observed:
            mismatches.append(
                {
                    "field": key,
                    "expected": expected,
                    "observed": observed,
                    "reason": "string_mismatch",
                }
            )
        return

    if expected != observed:
        mismatches.append(
            {
                "field": key,
                "expected": expected,
                "observed": observed,
                "reason": "value_mismatch",
            }
        )


def diff_fabric_readback(
    expected: Mapping[str, Any],
    observed: Mapping[str, Any],
    *,
    tol: float = 1e-4,
) -> dict[str, Any]:
    """Compare expected fabric/PBR properties against live readbacks within ``tol``."""
    tolerance = _require_finite_float(tol, "tol")
    if tolerance < 0.0:
        raise MaterialOpsError("INVALID_TOLERANCE", f"tol must be >= 0, got {tolerance}")
    mismatches: list[dict[str, Any]] = []
    checked_keys = sorted(expected.keys())
    for key in checked_keys:
        if key not in observed:
            mismatches.append(
                {
                    "field": key,
                    "expected": expected[key],
                    "observed": None,
                    "reason": "missing_in_observed",
                }
            )
            continue
        _diff_values(key, expected[key], observed[key], tol=tolerance, mismatches=mismatches)
    return {
        "matched": not mismatches,
        "mismatches": mismatches,
        "checked_keys": checked_keys,
        "tolerance": tolerance,
    }
