"""End-to-end readback-verified workflows for buttons, zippers, trims & graphics (WP-7)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from ..adapters.hardware_graphics import (
    ButtonPairPlacementSpec,
    build_anchor_point_enum,
    build_button_pair_option,
    build_zipper_register_options,
    parse_button_pair_json,
    resolve_graphic_face_263,
)
from ..shared.graphic_catalog import (
    catalog_addition,
    graphic_json_status,
    parse_style_catalog,
)


def _extract_native_return(receipt: Any, *, capability_id: str = "hardware_graphics") -> Any:
    from ..shared.v4_unwrap import unwrap_session_result

    return unwrap_session_result(receipt, capability_id=capability_id)


def _extract_dimensions(raw: Any) -> tuple[float, float] | None:
    """Extract (width, height) from a dict, native DTO envelope, or attribute object."""
    if isinstance(raw, Mapping):
        if "fields" in raw and isinstance(raw["fields"], Mapping):
            raw = raw["fields"]
        w, h = raw.get("width"), raw.get("height")
        if type(w) in (int, float) and type(h) in (int, float):
            return float(w), float(h)
        return None
    w = getattr(raw, "width", None)
    h = getattr(raw, "height", None)
    if type(w) in (int, float) and type(h) in (int, float):
        return float(w), float(h)
    return None


def _validate_rgba_u8(rgba: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    if len(rgba) != 4 or any(type(c) is not int or not 0 <= c <= 255 for c in rgba):
        raise ValueError("HARDWARE_RGBA_U8_INVALID")
    return rgba


def _validate_rgba_unit(
    rgba: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    if len(rgba) != 4 or any(
        type(c) not in (int, float) or not math.isfinite(c) or not 0.0 <= float(c) <= 1.0
        for c in rgba
    ):
        raise ValueError("GRAPHIC_RGBA_UNIT_INVALID")
    return (float(rgba[0]), float(rgba[1]), float(rgba[2]), float(rgba[3]))


class HardwareAndGraphicsRunner:
    """Readback-verified workflow runner for WP-7 buttons, zippers, trims, and graphics."""

    def __init__(
        self,
        session: Any,
        *,
        timeout: float = 60.0,
        face_mapping: str = "MD2026.1.263",
    ) -> None:
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("HARDWARE_WORKFLOW_TIMEOUT_INVALID")
        self.session = session
        self.timeout = float(timeout)
        self.face_mapping = face_mapping

    def _call(
        self,
        module: str,
        function: str,
        args: list[Any],
        *,
        capability_suffix: str | None = None,
    ) -> Any:
        cap = f"api.{module}.{function}"
        if capability_suffix:
            cap = f"{cap}.{capability_suffix}"
        operation = {
            "kind": "api",
            "capability_id": cap,
            "module": module,
            "function": function,
            "workflow": None,
            "args": args,
            "kwargs": {},
        }
        return _extract_native_return(
            self.session.call(operation, timeout=self.timeout), capability_id=cap
        )

    def place_button_placket(
        self,
        button_pattern: int,
        button_line: int,
        hole_pattern: int,
        hole_line: int,
        *,
        inset_mm: float = 15.0,
        count: int | None = 6,
        start_offset_mm: float = 20.0,
        end_offset_mm: float = 20.0,
        distances_mm: Sequence[float] | None = None,
        option: ButtonPairPlacementSpec | Mapping[str, Any] | None = None,
        fasten_tolerance_mm: float = 20.0,
        info_button_tol_mm: float | None = None,
        info_hole_tol_mm: float | None = None,
        head_color_rgba: tuple[int, int, int, int] | None = None,
        hole_color_rgba: tuple[int, int, int, int] | None = None,
        colorway_index: int = 0,
    ) -> dict[str, Any]:
        """Distribute/place button pairs on paired edges, fasten, and verify via JSON readback."""
        for name, idx in (
            ("button_pattern", button_pattern),
            ("button_line", button_line),
            ("hole_pattern", hole_pattern),
            ("hole_line", hole_line),
            ("colorway_index", colorway_index),
        ):
            if type(idx) is not int or idx < 0:
                raise ValueError(f"BUTTON_PLACKET_INDEX_INVALID:{name}")
        if (
            type(fasten_tolerance_mm) not in (int, float)
            or not math.isfinite(fasten_tolerance_mm)
            or fasten_tolerance_mm < 0.0
        ):
            raise ValueError("BUTTON_FASTEN_TOLERANCE_INVALID")

        encoded_option = build_button_pair_option(option)
        head_style_idx = encoded_option["fields"]["buttonHeadStyleIndex"]
        hole_style_idx = encoded_option["fields"]["buttonholeStyleIndex"]

        # Honor verbatim .263 6-arg SetButtonHeadStyleColor vs 5-arg SetButtonHoleStyleColor!
        if head_color_rgba is not None:
            r, g, b, a = _validate_rgba_u8(head_color_rgba)
            self._call(
                "utility_api",
                "SetButtonHeadStyleColor",
                [head_style_idx, colorway_index, r, g, b, a],
            )
        if hole_color_rgba is not None:
            r, g, b, a = _validate_rgba_u8(hole_color_rgba)
            self._call(
                "utility_api",
                "SetButtonHoleStyleColor",
                [hole_style_idx, r, g, b, a],
            )

        if distances_mm is not None:
            dist_list = [float(d) for d in distances_mm]
            if not dist_list or any(not math.isfinite(d) for d in dist_list):
                raise ValueError("BUTTON_PLACKET_DISTANCES_INVALID")
            expected_count = len(dist_list)
            raw_place = self._call(
                "pattern_api",
                "PlaceButtonPairsOnEdge",
                [
                    button_pattern,
                    button_line,
                    hole_pattern,
                    hole_line,
                    float(inset_mm),
                    dist_list,
                    encoded_option,
                ],
            )
        else:
            if type(count) is not int or count < 1:
                raise ValueError("BUTTON_PLACKET_COUNT_INVALID")
            expected_count = count
            raw_place = self._call(
                "pattern_api",
                "DistributeButtonPairsOnEdge",
                [
                    button_pattern,
                    button_line,
                    hole_pattern,
                    hole_line,
                    float(inset_mm),
                    count,
                    float(start_offset_mm),
                    float(end_offset_mm),
                    encoded_option,
                ],
            )

        placement = parse_button_pair_json(raw_place)
        if not placement["ok"]:
            raw_reason = str(placement.get("reason") or "").strip().upper()
            reason_code = (
                "BUTTON_PAIR_EDGES_NOT_SEAM_PAIRED"
                if raw_reason == "NOT_SEAM_PAIRED"
                else "BUTTON_PAIR_PLACEMENT_FAILED"
            )
            return {
                "status": "failed",
                "reason_code": reason_code,
                "expected_count": expected_count,
                "placement": placement,
            }

        fasten_return = self._call("utility_api", "FastenButtons", [float(fasten_tolerance_mm)])
        tol_a = float(fasten_tolerance_mm if info_button_tol_mm is None else info_button_tol_mm)
        tol_b = float(fasten_tolerance_mm if info_hole_tol_mm is None else info_hole_tol_mm)
        raw_info = self._call("utility_api", "GetButtonPairInfoAsJson", [tol_a, tol_b])
        pair_info = parse_button_pair_json(raw_info)

        if (
            type(fasten_return) is not int
            or fasten_return != expected_count
            or pair_info["fastened_count"] != expected_count
        ):
            return {
                "status": "failed",
                "reason_code": "BUTTON_FASTEN_COUNT_MISMATCH",
                "expected_count": expected_count,
                "fasten_return": fasten_return,
                "observed_fastened_count": pair_info["fastened_count"],
                "placement": placement,
                "pair_info": pair_info,
            }

        return {
            "status": "ok",
            "reason_code": None,
            "expected_count": expected_count,
            "fasten_return": fasten_return,
            "fastened_count": pair_info["fastened_count"],
            "placement": placement,
            "pair_info": pair_info,
            "option": encoded_option,
        }

    def register_custom_zipper(
        self,
        output_file_path: str,
        obj_path: str,
        *,
        object_type: str,
        scale_unit: str = "ZIPPER_SCALE_MM",
        scale_value: float = 1.0,
        teeth_width_mm: float | None = None,
        tape_thickness_mm: float | None = None,
        weight: float | None = None,
        style_name: str | None = None,
        asset_type: int | None = None,
        function_type: int | None = None,
        teeth_type: int | None = None,
        slider_style: str | None = None,
        puller_style: str | None = None,
        top_stopper_style: str | None = None,
        bottom_stopper_style: str | None = None,
        zipper_index: int = -1,
        **register_kwargs: Any,
    ) -> dict[str, Any]:
        """Generate a zipper component from OBJ, configure style properties, and read back."""
        if type(output_file_path) is not str or not output_file_path.strip():
            raise ValueError("ZIPPER_OUTPUT_PATH_INVALID")
        if type(zipper_index) is not int or zipper_index < -1:
            raise ValueError("ZIPPER_INDEX_INVALID")

        options = build_zipper_register_options(
            obj_path,
            object_type=object_type,
            scale_unit=scale_unit,
            scale_value=scale_value,
            **register_kwargs,
        )
        generated = self._call(
            "utility_api",
            "GenerateZippersFromObj",
            [output_file_path, options, zipper_index],
        )
        if generated is not True:
            return {
                "status": "failed",
                "reason_code": "ZIPPER_GENERATE_FAILED",
                "generated": generated,
                "options": options,
            }

        target_index = zipper_index if zipper_index >= 0 else 0
        if style_name is not None:
            self._call("utility_api", "SetZipperStyleName", [target_index, style_name])
        if asset_type is not None:
            self._call("utility_api", "SetZipperStyleAssetType", [target_index, asset_type])
        if function_type is not None:
            self._call("utility_api", "SetZipperStyleFunctionType", [target_index, function_type])
        if teeth_type is not None:
            self._call("utility_api", "SetZipperStyleTeethType", [target_index, teeth_type])
        if teeth_width_mm is not None:
            self._call(
                "utility_api", "SetZipperStyleTeethWidth", [target_index, float(teeth_width_mm)]
            )
        if tape_thickness_mm is not None:
            self._call(
                "utility_api",
                "SetZipperStyleTapeThickness",
                [target_index, float(tape_thickness_mm)],
            )
        if weight is not None:
            self._call("utility_api", "SetZipperStyleWeight", [target_index, float(weight)])
        if slider_style is not None:
            self._call("utility_api", "SetZipperSliderStyle", [target_index, slider_style])
        if puller_style is not None:
            self._call("utility_api", "SetZipperPullerStyle", [target_index, puller_style])
        if top_stopper_style is not None:
            self._call("utility_api", "SetZipperTopStopperStyle", [target_index, top_stopper_style])
        if bottom_stopper_style is not None:
            self._call(
                "utility_api",
                "SetZipperBottomStopperStyle",
                [target_index, bottom_stopper_style],
            )

        readback = {
            "name": self._call("utility_api", "GetZipperStyleName", [target_index]),
            "asset_type": self._call("utility_api", "GetZipperStyleAssetType", [target_index]),
            "function_type": self._call(
                "utility_api", "GetZipperStyleFunctionType", [target_index]
            ),
            "teeth_type": self._call("utility_api", "GetZipperStyleTeethType", [target_index]),
            "teeth_width_mm": self._call("utility_api", "GetZipperStyleTeethWidth", [target_index]),
            "tape_thickness_mm": self._call(
                "utility_api", "GetZipperStyleTapeThickness", [target_index]
            ),
            "weight": self._call("utility_api", "GetZipperStyleWeight", [target_index]),
        }
        return {
            "status": "ok",
            "reason_code": None,
            "generated": True,
            "zipper_index": target_index,
            "options": options,
            "readback": readback,
        }

    def place_and_verify_graphic(
        self,
        pattern_index: int,
        image_path: str,
        *,
        x_mm: float = 0.0,
        y_mm: float = 0.0,
        width_mm: float = 100.0,
        height_mm: float = 100.0,
        rotation_deg: float = 0.0,
        face: int | str = "front",
        z_offset_mm: float = 0.0,
        internal_shape_name: str | None = None,
        anchor: str | None = None,
        anchor_offset_mm: tuple[float, float] = (0.0, 0.0),
        colorway_index: int = 0,
        graphic_name: str | None = None,
        locked: bool | None = None,
        color_rgba: tuple[float, float, float, float] | None = None,
        pbr_maps: Mapping[str, str] | None = None,
        dim_tolerance_mm: float = 1.0,
    ) -> dict[str, Any]:
        """Import, catalog-diff, place, and readback-verify a graphic on MD 2026.1.263."""
        if type(pattern_index) is not int or pattern_index < 0:
            raise ValueError("GRAPHIC_PATTERN_INDEX_INVALID")
        if type(image_path) is not str or not image_path.strip() or "\x00" in image_path:
            raise ValueError("GRAPHIC_IMAGE_PATH_INVALID")
        if type(colorway_index) is not int or colorway_index < 0:
            raise ValueError("GRAPHIC_COLORWAY_INDEX_INVALID")

        face_code = resolve_graphic_face_263(face, mapping=self.face_mapping)
        before_catalog = parse_style_catalog(
            self._call("utility_api", "GetGraphicStyleListWithIndex", [])
        )
        before_qty = self._call("utility_api", "GetTotalGraphicItemQuantity", [])

        added = self._call(
            "utility_api", "AddGraphicStyleFromImageFile", [image_path, colorway_index]
        )
        if added is not True:
            return {
                "status": "failed",
                "reason_code": "GRAPHIC_IMPORT_FAILED",
                "image_path": image_path,
            }

        after_catalog = parse_style_catalog(
            self._call("utility_api", "GetGraphicStyleListWithIndex", [])
        )
        diff = catalog_addition(before_catalog, after_catalog)
        if not diff["matched"] or diff["style_index"] is None:
            return {
                "status": "failed",
                "reason_code": "GRAPHIC_CATALOG_DIFF_AMBIGUOUS",
                "catalog_diff": diff,
            }
        style_index: int = diff["style_index"]

        if graphic_name is not None:
            self._call("utility_api", "SetGraphicStyleName", [style_index, graphic_name])
        if color_rgba is not None:
            r, g, b, a = _validate_rgba_unit(color_rgba)
            self._call("utility_api", "SetGraphicStyleColor", [style_index, r, g, b, a])
        if locked is not None:
            if type(locked) is not bool:
                raise ValueError("GRAPHIC_LOCKED_BOOL_REQUIRED")
            self._call("utility_api", "SetGraphicStyleLocked", [style_index, locked])

        if pbr_maps:
            for map_kind, tex_path in pbr_maps.items():
                if type(tex_path) is not str or not tex_path.strip():
                    raise ValueError(f"GRAPHIC_MAP_PATH_INVALID:{map_kind}")
                if map_kind == "base_color":
                    # Verbatim .263: SetGraphicBaseColorMapTexture(arg0: str, arg1: int)
                    self._call(
                        "utility_api",
                        "SetGraphicBaseColorMapTexture",
                        [tex_path, style_index],
                    )
                elif map_kind == "normal":
                    self._call("utility_api", "SetGraphicNormalMapTexture", [style_index, tex_path])
                elif map_kind == "roughness":
                    self._call(
                        "utility_api",
                        "SetGraphicRoughnessMapTexture",
                        [style_index, tex_path],
                    )
                elif map_kind == "metalness":
                    self._call(
                        "utility_api",
                        "SetGraphicMetalnessMapTexture",
                        [style_index, tex_path],
                    )
                elif map_kind == "opacity":
                    self._call(
                        "utility_api",
                        "SetGraphicOpacityMapTexture",
                        [style_index, tex_path],
                    )
                elif map_kind == "displacement":
                    self._call(
                        "utility_api",
                        "SetGraphicDisplacementMapTexture",
                        [style_index, tex_path],
                    )
                else:
                    raise ValueError(f"GRAPHIC_PBR_MAP_KIND_UNKNOWN:{map_kind}")

        if internal_shape_name is not None:
            placed_ok = self._call(
                "utility_api",
                "PlaceGraphicOnInternalShape",
                [
                    colorway_index,
                    style_index,
                    internal_shape_name,
                    face_code,
                    float(z_offset_mm),
                ],
            )
            if placed_ok is not True:
                return {
                    "status": "failed",
                    "reason_code": "GRAPHIC_PLACEMENT_FAILED",
                    "style_index": style_index,
                    "internal_shape_name": internal_shape_name,
                }
            placement_payload: Any = {"internal_shape_name": internal_shape_name, "placed": True}
        else:
            raw_place = self._call(
                "utility_api",
                "AddGraphicStyleToPatternV2",
                [
                    pattern_index,
                    style_index,
                    float(x_mm),
                    float(y_mm),
                    float(width_mm),
                    float(height_mm),
                    face_code,
                    float(rotation_deg),
                    float(z_offset_mm),
                ],
            )
            g_status = graphic_json_status(raw_place)
            if g_status is None or g_status.lower() not in {"success", "ok"}:
                return {
                    "status": "failed",
                    "reason_code": "GRAPHIC_PLACEMENT_FAILED",
                    "style_index": style_index,
                    "raw_placement": raw_place,
                }
            placement_payload = raw_place

        if anchor is not None:
            anchor_enum = build_anchor_point_enum(anchor)
            anchored = self._call(
                "utility_api",
                "RepositionGraphicByAnchor",
                [
                    pattern_index,
                    style_index,
                    0,
                    anchor_enum,
                    float(anchor_offset_mm[0]),
                    float(anchor_offset_mm[1]),
                ],
            )
            if anchored is not True:
                return {
                    "status": "failed",
                    "reason_code": "GRAPHIC_ANCHOR_REPOSITION_FAILED",
                    "style_index": style_index,
                    "anchor": anchor,
                }

        after_qty = self._call("utility_api", "GetTotalGraphicItemQuantity", [])
        if type(before_qty) is not int or type(after_qty) is not int or after_qty <= before_qty:
            return {
                "status": "failed",
                "reason_code": "GRAPHIC_QUANTITY_NOT_INCREMENTED",
                "style_index": style_index,
                "quantity_before": before_qty,
                "quantity_after": after_qty,
            }

        piece_indices = self._call(
            "utility_api", "GetGraphicStylePatternPieceIndices", [style_index]
        )
        if not isinstance(piece_indices, list) or pattern_index not in piece_indices:
            return {
                "status": "failed",
                "reason_code": "GRAPHIC_PATTERN_PIECE_MISMATCH",
                "style_index": style_index,
                "expected_pattern_index": pattern_index,
                "piece_indices": piece_indices,
            }

        raw_dims = self._call(
            "utility_api",
            "GetGraphicStyleDimensionsOnPattern",
            [pattern_index, style_index, 0],
        )
        dims = _extract_dimensions(raw_dims)
        if dims is None:
            return {
                "status": "failed",
                "reason_code": "GRAPHIC_DIMENSIONS_UNAVAILABLE",
                "style_index": style_index,
                "raw_dimensions": raw_dims,
            }
        obs_w, obs_h = dims
        if internal_shape_name is None and (
            abs(obs_w - float(width_mm)) > dim_tolerance_mm
            or abs(obs_h - float(height_mm)) > dim_tolerance_mm
        ):
            return {
                "status": "failed",
                "reason_code": "GRAPHIC_DIMENSIONS_MISMATCH",
                "style_index": style_index,
                "expected_dimensions": {"width": float(width_mm), "height": float(height_mm)},
                "observed_dimensions": {"width": obs_w, "height": obs_h},
            }

        return {
            "status": "ok",
            "reason_code": None,
            "style_index": style_index,
            "style_name": graphic_name or diff["style_name"],
            "face_code": face_code,
            "face_mapping": self.face_mapping,
            "quantity_before": before_qty,
            "quantity_after": after_qty,
            "piece_indices": piece_indices,
            "dimensions": {"width": obs_w, "height": obs_h},
            "placement": placement_payload,
        }

    def configure_trim(
        self,
        *,
        trim_path: str | None = None,
        is_weight_enabled: bool = False,
        trim_style_index: int | None = None,
        trim_style_name: str | None = None,
        colorway_index: int = 0,
        color_rgba: tuple[int, int, int, int] | None = None,
        material_properties: Mapping[str, str] | None = None,
        display_setting: tuple[int, bool] | None = None,
    ) -> dict[str, Any]:
        """Import (optional), style, configure material/display, and read back a 3D trim."""
        if type(colorway_index) is not int or colorway_index < 0:
            raise ValueError("TRIM_COLORWAY_INDEX_INVALID")

        catalog_diff: dict[str, Any] | None = None
        if trim_path is not None:
            if type(trim_path) is not str or not trim_path.strip() or "\x00" in trim_path:
                raise ValueError("TRIM_PATH_INVALID")
            if type(is_weight_enabled) is not bool:
                raise ValueError("TRIM_WEIGHT_FLAG_BOOL_REQUIRED")
            before_catalog = parse_style_catalog(
                self._call("utility_api", "GetTrimStyleListWithIndex", [])
            )
            self._call("import_api", "ImportTrim", [trim_path, is_weight_enabled])
            after_catalog = parse_style_catalog(
                self._call("utility_api", "GetTrimStyleListWithIndex", [])
            )
            catalog_diff = catalog_addition(before_catalog, after_catalog)
            if trim_style_index is None:
                if not catalog_diff["matched"] or catalog_diff["style_index"] is None:
                    return {
                        "status": "failed",
                        "reason_code": "TRIM_CATALOG_DIFF_AMBIGUOUS",
                        "catalog_diff": catalog_diff,
                    }
                trim_style_index = catalog_diff["style_index"]
        elif trim_style_index is None and trim_style_name is not None:
            trim_style_index = self._call("utility_api", "GetTrimStyleIndex", [trim_style_name])

        if type(trim_style_index) is not int or trim_style_index < 0:
            raise ValueError("TRIM_STYLE_INDEX_UNRESOLVED")

        if color_rgba is not None:
            r, g, b, a = _validate_rgba_u8(color_rgba)
            self._call(
                "utility_api",
                "SetTrimStyleColor",
                [trim_style_index, colorway_index, r, g, b, a],
            )
        if material_properties is not None:
            props = {str(k): str(v) for k, v in material_properties.items()}
            self._call(
                "utility_api",
                "SetTrimMaterialProperties",
                [trim_style_index, colorway_index, props],
            )
        if display_setting is not None:
            setting_id, enabled = display_setting
            if type(setting_id) is not int or setting_id < 0 or type(enabled) is not bool:
                raise ValueError("TRIM_DISPLAY_SETTING_INVALID")
            self._call("utility_api", "SetTrimDisplaySettings", [setting_id, enabled])

        readback_name = self._call("utility_api", "GetTrimStyleName", [trim_style_index])
        readback_color = self._call(
            "utility_api", "GetTrimStyleColor", [trim_style_index, colorway_index]
        )
        readback_props = self._call(
            "utility_api", "GetTrimMaterialProperties", [trim_style_index, colorway_index]
        )
        return {
            "status": "ok",
            "reason_code": None,
            "trim_style_index": trim_style_index,
            "trim_name": readback_name,
            "color": readback_color,
            "material_properties": readback_props,
            "catalog_diff": catalog_diff,
        }

    def auto_generate_graphic_pbr_maps(
        self,
        style_index: int,
        *,
        colorway_index: int = 0,
        maps: Sequence[str] = ("normal", "roughness", "opacity", "displacement"),
    ) -> dict[str, Any]:
        """Auto-generate PBR maps for a graphic style and read back each map path."""
        if type(style_index) is not int or style_index < 0:
            raise ValueError("GRAPHIC_STYLE_INDEX_INVALID")
        if type(colorway_index) is not int or colorway_index < 0:
            raise ValueError("GRAPHIC_COLORWAY_INDEX_INVALID")
        spec = {
            "normal": ("AutoGenerateGraphicNormalMap", "GetGraphicNormalMapTexture"),
            "roughness": ("AutoGenerateGraphicRoughnessMap", "GetGraphicRoughnessMapTexture"),
            "opacity": ("AutoGenerateGraphicOpacityMap", "GetGraphicOpacityMapTexture"),
            "displacement": (
                "AutoGenerateGraphicDisplacementMap",
                "GetGraphicDisplacementMapTexture",
            ),
        }
        if not isinstance(maps, Sequence) or isinstance(maps, (str, bytes)):
            raise ValueError(f"GRAPHIC_PBR_MAP_KIND_UNKNOWN:{maps}")
        requested = [str(m).strip().lower() for m in maps]
        if not requested or any(m not in spec for m in requested):
            raise ValueError(f"GRAPHIC_PBR_MAP_KIND_UNKNOWN:{maps}")

        readbacks: dict[str, Any] = {}
        missing: list[str] = []
        for kind in requested:
            gen_fn, get_fn = spec[kind]
            self._call("utility_api", gen_fn, [style_index, colorway_index])
            obs = self._call("utility_api", get_fn, [style_index])
            readbacks[kind] = obs
            if not isinstance(obs, str) or not obs.strip():
                missing.append(kind)
        return {
            "status": "ok" if not missing else "failed",
            "reason_code": None if not missing else "GRAPHIC_PBR_MAP_READBACK_EMPTY",
            "style_index": style_index,
            "colorway_index": colorway_index,
            "maps": requested,
            "readbacks": readbacks,
        }

    def delete_graphic_pbr_maps(
        self,
        style_index: int,
        *,
        colorway_index: int = 0,
        maps: Sequence[str] = ("normal", "roughness", "opacity", "displacement"),
    ) -> dict[str, Any]:
        """Delete generated/assigned PBR maps from a graphic style and read back each slot."""
        if type(style_index) is not int or style_index < 0:
            raise ValueError("GRAPHIC_STYLE_INDEX_INVALID")
        if type(colorway_index) is not int or colorway_index < 0:
            raise ValueError("GRAPHIC_COLORWAY_INDEX_INVALID")
        spec = {
            "normal": ("DeleteGraphicNormalMap", "GetGraphicNormalMapTexture"),
            "roughness": ("DeleteGraphicRoughnessMap", "GetGraphicRoughnessMapTexture"),
            "opacity": ("DeleteGraphicOpacityMap", "GetGraphicOpacityMapTexture"),
            "displacement": (
                "DeleteGraphicDisplacementMap",
                "GetGraphicDisplacementMapTexture",
            ),
        }
        if not isinstance(maps, Sequence) or isinstance(maps, (str, bytes)):
            raise ValueError(f"GRAPHIC_PBR_MAP_KIND_UNKNOWN:{maps}")
        requested = [str(m).strip().lower() for m in maps]
        if not requested or any(m not in spec for m in requested):
            raise ValueError(f"GRAPHIC_PBR_MAP_KIND_UNKNOWN:{maps}")

        readbacks: dict[str, Any] = {}
        remaining: list[str] = []
        for kind in requested:
            del_fn, get_fn = spec[kind]
            self._call("utility_api", del_fn, [style_index, colorway_index])
            obs = self._call("utility_api", get_fn, [style_index])
            readbacks[kind] = obs
            if not isinstance(obs, str) or obs.strip():
                remaining.append(kind)
        return {
            "status": "ok" if not remaining else "failed",
            "reason_code": None if not remaining else "GRAPHIC_PBR_MAP_DELETE_NOT_CLEARED",
            "style_index": style_index,
            "colorway_index": colorway_index,
            "maps": requested,
            "readbacks": readbacks,
        }
