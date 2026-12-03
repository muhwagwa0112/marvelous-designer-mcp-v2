"""Pure option encoders, JSON parsers, and face resolvers for WP-7 hardware & graphics."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..hardware_bindings import (
    BUTTON_PAIR_EDGE_ORIGIN_MEMBERS,
    CLOAPI_ANCHOR_POINT_MEMBERS,
    ZIPPER_OBJECT_TYPE_MEMBERS,
    ZIPPER_SCALE_UNIT_MEMBERS,
)
from ..shared.codec import CodecError, loads
from ..shared.graphic_catalog import graphic_face

_EDGE_ORIGIN_ALIASES: dict[str, str] = {
    "top": "BUTTON_PAIR_EDGE_ORIGIN_TOP",
    "bottom": "BUTTON_PAIR_EDGE_ORIGIN_BOTTOM",
    "BUTTON_PAIR_EDGE_ORIGIN_TOP": "BUTTON_PAIR_EDGE_ORIGIN_TOP",
    "BUTTON_PAIR_EDGE_ORIGIN_BOTTOM": "BUTTON_PAIR_EDGE_ORIGIN_BOTTOM",
}

_ZIPPER_OBJECT_ALIASES: dict[str, str] = {
    "bottom_closed_stopper": "ZIPPER_OBJECT_BOTTOM_CLOSED_STOPPER",
    "bottom_open_stopper": "ZIPPER_OBJECT_BOTTOM_OPEN_STOPPER",
    "puller": "ZIPPER_OBJECT_PULLER",
    "slider": "ZIPPER_OBJECT_SLIDER",
    "slider_puller": "ZIPPER_OBJECT_SLIDER_PULLER",
    "teeth": "ZIPPER_OBJECT_TEETH",
    "top_stopper": "ZIPPER_OBJECT_TOP_STOPPER",
    **{member: member for member in ZIPPER_OBJECT_TYPE_MEMBERS},
}

_ZIPPER_UNIT_ALIASES: dict[str, str] = {
    "auto": "ZIPPER_SCALE_AUTO",
    "mm": "ZIPPER_SCALE_MM",
    "cm": "ZIPPER_SCALE_CM",
    "m": "ZIPPER_SCALE_M",
    "inch": "ZIPPER_SCALE_INCH",
    "in": "ZIPPER_SCALE_INCH",
    "feet": "ZIPPER_SCALE_FEET",
    "ft": "ZIPPER_SCALE_FEET",
    **{member: member for member in ZIPPER_SCALE_UNIT_MEMBERS},
}

_ANCHOR_ALIASES: dict[str, str] = {
    "center": "CLOAPI_ANCHOR_CENTER",
    "down": "CLOAPI_ANCHOR_DOWN",
    "left": "CLOAPI_ANCHOR_LEFT",
    "left_down": "CLOAPI_ANCHOR_LEFT_DOWN",
    "left_up": "CLOAPI_ANCHOR_LEFT_UP",
    "right": "CLOAPI_ANCHOR_RIGHT",
    "right_down": "CLOAPI_ANCHOR_RIGHT_DOWN",
    "right_up": "CLOAPI_ANCHOR_RIGHT_UP",
    "up": "CLOAPI_ANCHOR_UP",
    **{member: member for member in CLOAPI_ANCHOR_POINT_MEMBERS},
}


def _finite_float(
    name: str, value: Any, *, positive: bool = False, non_negative: bool = False
) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"HARDWARE_NUMERIC_INVALID:{name}")
    out = float(value)
    if positive and out <= 0.0:
        raise ValueError(f"HARDWARE_NUMERIC_POSITIVE_REQUIRED:{name}")
    if non_negative and out < 0.0:
        raise ValueError(f"HARDWARE_NUMERIC_NONNEGATIVE_REQUIRED:{name}")
    return out


def _non_negative_int(name: str, value: Any) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"HARDWARE_INDEX_INVALID:{name}")
    return value


def _nonempty_path(name: str, value: Any) -> str:
    if type(value) is not str or not value.strip() or "\x00" in value:
        raise ValueError(f"HARDWARE_PATH_INVALID:{name}")
    return value


@dataclass(frozen=True)
class ButtonPairPlacementSpec:
    """Typed parameters for ``ButtonPairPlacementOption``."""

    button_head_style_index: int = 0
    buttonhole_style_index: int = 0
    buttonhole_width_mm: float = 15.0
    buttonhole_height_mm: float = 3.0
    button_angle_deg: float = 0.0
    buttonhole_angle_deg: float = 0.0
    edge_origin: str = "BUTTON_PAIR_EDGE_ORIGIN_TOP"


def build_button_pair_option(
    spec: ButtonPairPlacementSpec | Mapping[str, Any] | None = None,
    *,
    button_head_style_index: int = 0,
    buttonhole_style_index: int = 0,
    buttonhole_width_mm: float = 15.0,
    buttonhole_height_mm: float = 3.0,
    button_angle_deg: float = 0.0,
    buttonhole_angle_deg: float = 0.0,
    edge_origin: str = "BUTTON_PAIR_EDGE_ORIGIN_TOP",
) -> dict[str, Any]:
    """Encode a ``ButtonPairPlacementOption`` with nested ``ButtonPairEdgeOrigin`` enum."""
    if isinstance(spec, ButtonPairPlacementSpec):
        button_head_style_index = spec.button_head_style_index
        buttonhole_style_index = spec.buttonhole_style_index
        buttonhole_width_mm = spec.buttonhole_width_mm
        buttonhole_height_mm = spec.buttonhole_height_mm
        button_angle_deg = spec.button_angle_deg
        buttonhole_angle_deg = spec.buttonhole_angle_deg
        edge_origin = spec.edge_origin
    elif isinstance(spec, Mapping):
        button_head_style_index = spec.get(
            "button_head_style_index",
            spec.get("buttonHeadStyleIndex", button_head_style_index),
        )
        buttonhole_style_index = spec.get(
            "buttonhole_style_index",
            spec.get("buttonholeStyleIndex", buttonhole_style_index),
        )
        buttonhole_width_mm = spec.get(
            "buttonhole_width_mm",
            spec.get("buttonholeWidth", buttonhole_width_mm),
        )
        buttonhole_height_mm = spec.get(
            "buttonhole_height_mm",
            spec.get("buttonholeHeight", buttonhole_height_mm),
        )
        button_angle_deg = spec.get(
            "button_angle_deg",
            spec.get("buttonAngleDegree", button_angle_deg),
        )
        buttonhole_angle_deg = spec.get(
            "buttonhole_angle_deg",
            spec.get("buttonholeAngleDegree", buttonhole_angle_deg),
        )
        edge_origin = spec.get("edge_origin", spec.get("edgeOrigin", edge_origin))
    elif spec is not None:
        raise ValueError("BUTTON_PAIR_SPEC_INVALID")

    if type(edge_origin) is not str:
        raise ValueError("BUTTON_PAIR_EDGE_ORIGIN_INVALID")
    resolved_origin = _EDGE_ORIGIN_ALIASES.get(edge_origin) or _EDGE_ORIGIN_ALIASES.get(
        edge_origin.lower()
    )
    if resolved_origin not in BUTTON_PAIR_EDGE_ORIGIN_MEMBERS:
        raise ValueError(f"BUTTON_PAIR_EDGE_ORIGIN_INVALID:{edge_origin}")

    return {
        "$codec": "native",
        "type": "ButtonPairPlacementOption",
        "fields": {
            "buttonHeadStyleIndex": _non_negative_int(
                "buttonHeadStyleIndex", button_head_style_index
            ),
            "buttonholeStyleIndex": _non_negative_int(
                "buttonholeStyleIndex", buttonhole_style_index
            ),
            "buttonholeWidth": _finite_float("buttonholeWidth", buttonhole_width_mm, positive=True),
            "buttonholeHeight": _finite_float(
                "buttonholeHeight", buttonhole_height_mm, positive=True
            ),
            "buttonAngleDegree": _finite_float("buttonAngleDegree", button_angle_deg),
            "buttonholeAngleDegree": _finite_float("buttonholeAngleDegree", buttonhole_angle_deg),
            "edgeOrigin": {
                "$codec": "enum",
                "type": "ButtonPairEdgeOrigin",
                "name": resolved_origin,
            },
        },
    }


def build_zipper_register_options(
    obj_file_path: str,
    *,
    object_type: str,
    scale_unit: str = "ZIPPER_SCALE_MM",
    scale_value: float = 1.0,
    add_to_object_browser: bool = True,
    axis_x: int = 0,
    axis_y: int = 1,
    axis_z: int = 2,
    invert_x: bool = False,
    invert_y: bool = False,
    invert_z: bool = False,
    second_obj_file_path: str = "",
    slider_mesh_names: Sequence[str] = (),
    puller_mesh_names: Sequence[str] = (),
    puller_position: tuple[float, float, float] = (0.0, 0.0, 0.0),
    teeth_space: float = 0.0,
) -> dict[str, Any]:
    """Encode an ``ObjRegisterOptions`` envelope with nested zipper enums."""
    clean_obj_path = _nonempty_path("objFilePath", obj_file_path)
    if type(second_obj_file_path) is not str or "\x00" in second_obj_file_path:
        raise ValueError("HARDWARE_PATH_INVALID:secondObjFilePath")
    if type(object_type) is not str:
        raise ValueError("ZIPPER_OBJECT_TYPE_INVALID")
    resolved_obj_type = _ZIPPER_OBJECT_ALIASES.get(object_type) or _ZIPPER_OBJECT_ALIASES.get(
        object_type.lower()
    )
    if resolved_obj_type not in ZIPPER_OBJECT_TYPE_MEMBERS:
        raise ValueError(f"ZIPPER_OBJECT_TYPE_INVALID:{object_type}")

    if type(scale_unit) is not str:
        raise ValueError("ZIPPER_SCALE_UNIT_INVALID")
    resolved_unit = _ZIPPER_UNIT_ALIASES.get(scale_unit) or _ZIPPER_UNIT_ALIASES.get(
        scale_unit.lower()
    )
    if resolved_unit not in ZIPPER_SCALE_UNIT_MEMBERS:
        raise ValueError(f"ZIPPER_SCALE_UNIT_INVALID:{scale_unit}")

    for flag_name, flag_val in (
        ("addToObjectBrowser", add_to_object_browser),
        ("invertX", invert_x),
        ("invertY", invert_y),
        ("invertZ", invert_z),
    ):
        if type(flag_val) is not bool:
            raise ValueError(f"ZIPPER_BOOL_INVALID:{flag_name}")

    for axis_name, axis_val in (("axisX", axis_x), ("axisY", axis_y), ("axisZ", axis_z)):
        if type(axis_val) is not int or axis_val not in (0, 1, 2):
            raise ValueError(f"ZIPPER_AXIS_INVALID:{axis_name}")

    if len(puller_position) != 3:
        raise ValueError("ZIPPER_PULLER_POSITION_INVALID")
    px = _finite_float("pullerPositionX", puller_position[0])
    py = _finite_float("pullerPositionY", puller_position[1])
    pz = _finite_float("pullerPositionZ", puller_position[2])

    slider_list = list(slider_mesh_names)
    puller_list = list(puller_mesh_names)
    if any(type(name) is not str or not name for name in (*slider_list, *puller_list)):
        raise ValueError("ZIPPER_MESH_NAMES_INVALID")

    return {
        "$codec": "native",
        "type": "ObjRegisterOptions",
        "fields": {
            "addToObjectBrowser": add_to_object_browser,
            "axisX": axis_x,
            "axisY": axis_y,
            "axisZ": axis_z,
            "invertX": invert_x,
            "invertY": invert_y,
            "invertZ": invert_z,
            "objFilePath": clean_obj_path,
            "objectType": {
                "$codec": "enum",
                "type": "ZipperObjectType",
                "name": resolved_obj_type,
            },
            "pullerMeshNames": puller_list,
            "pullerPositionX": px,
            "pullerPositionY": py,
            "pullerPositionZ": pz,
            "scaleUnit": {
                "$codec": "enum",
                "type": "ZipperScaleUnit",
                "name": resolved_unit,
            },
            "scaleValue": _finite_float("scaleValue", scale_value, positive=True),
            "secondObjFilePath": second_obj_file_path,
            "sliderMeshNames": slider_list,
            "teethSpace": _finite_float("teethSpace", teeth_space, non_negative=True),
        },
    }


def build_anchor_point_enum(anchor: str) -> dict[str, Any]:
    """Encode a ``CloApiAnchorPoint`` enum envelope."""
    if type(anchor) is not str:
        raise ValueError("GRAPHIC_ANCHOR_INVALID")
    resolved = _ANCHOR_ALIASES.get(anchor) or _ANCHOR_ALIASES.get(anchor.lower())
    if resolved not in CLOAPI_ANCHOR_POINT_MEMBERS:
        raise ValueError(f"GRAPHIC_ANCHOR_INVALID:{anchor}")
    return {"$codec": "enum", "type": "CloApiAnchorPoint", "name": resolved}


def _pair_is_fastened(pair: Mapping[str, Any]) -> bool:
    for key in ("fastened", "isFastened", "bFastened", "is_fastened"):
        val = pair.get(key)
        if type(val) is bool:
            return val
    status = pair.get("status") or pair.get("state")
    if isinstance(status, str):
        return status.strip().lower() in {"fastened", "closed", "buttoned"}
    return False


def parse_button_pair_json(raw: str) -> dict[str, Any]:
    """Parse JSON returned by button placement or ``GetButtonPairInfoAsJson``."""
    if type(raw) is not str or not raw.strip():
        raise ValueError("BUTTON_PAIR_JSON_INVALID")
    try:
        parsed = loads(raw)
    except (CodecError, ValueError) as exc:
        raise ValueError("BUTTON_PAIR_JSON_INVALID") from exc

    pairs: list[dict[str, Any]] = []
    status: str | None = None
    reason: str | None = None
    ok = True
    fastened_override: int | None = None
    total_override: int | None = None

    if isinstance(parsed, list):
        if any(not isinstance(row, dict) for row in parsed):
            raise ValueError("BUTTON_PAIR_JSON_INVALID")
        pairs = list(parsed)
    elif isinstance(parsed, dict):
        raw_status = parsed.get("status") or parsed.get("result")
        if isinstance(raw_status, str):
            status = raw_status
            low = raw_status.strip().lower()
            if low in {"error", "failed", "failure"}:
                ok = False
        raw_reason = parsed.get("reason")
        if isinstance(raw_reason, str) and raw_reason.strip():
            reason = raw_reason.strip()
        if type(parsed.get("success")) is bool and not parsed["success"]:
            ok = False
        if parsed.get("error"):
            ok = False
        for list_key in ("pairs", "buttonPairs", "button_pairs", "placements", "items"):
            candidate = parsed.get(list_key)
            if isinstance(candidate, list):
                pairs = [row for row in candidate if isinstance(row, dict)]
                break
        for fkey in ("fastenedCount", "fastened_count", "fastened"):
            if type(parsed.get(fkey)) is int:
                fastened_override = parsed[fkey]
                break
        for tkey in (
            "totalCount",
            "total_count",
            "createdCount",
            "buttonHeadCount",
            "count",
            "placed",
            "placedCount",
        ):
            if type(parsed.get(tkey)) is int:
                total_override = parsed[tkey]
                break
    else:
        raise ValueError("BUTTON_PAIR_JSON_INVALID")

    total_pairs = total_override if total_override is not None else len(pairs)
    if fastened_override is not None:
        fastened_count = fastened_override
    else:
        fastened_count = sum(1 for row in pairs if _pair_is_fastened(row))
    unfastened_count = max(0, total_pairs - fastened_count)

    return {
        "raw": parsed,
        "ok": ok,
        "status": status,
        "reason": reason,
        "total_pairs": total_pairs,
        "fastened_count": fastened_count,
        "unfastened_count": unfastened_count,
        "pairs": pairs,
    }


def resolve_graphic_face_263(face: int | str, mapping: str = "MD2026.1.263") -> int:
    """Resolve graphic face name or raw enum using explicit versioned mapping."""
    return graphic_face(face, mapping=mapping)
