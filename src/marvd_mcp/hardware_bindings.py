"""Verified MD 2026.1.263.59265 button, buttonhole, zipper, trim & graphic SDK bindings (WP-7).

Every native signature, nested ``ApiTypes`` option struct, and enum member tuple in this
module is pinned verbatim from the observed MD 2026.1.263.59265 runtime manifest,
including asymmetric signatures such as 6-arg ``SetButtonHeadStyleColor`` vs 5-arg
``SetButtonHoleStyleColor`` and 2-arg ``GetButtonHeadStyleColor`` vs 1-arg
``GetButtonHoleStyleColor``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .contracts import runtime_fingerprint
from .sdk_binding_builder import BindingSpec, build_verified_bindings
from .shared.codec import digest

_OVERLOAD_PREFIX_RE = re.compile(r"^\d+\.\s+")

BUTTON_PAIR_EDGE_ORIGIN_MEMBERS: tuple[str, ...] = (
    "BUTTON_PAIR_EDGE_ORIGIN_BOTTOM",
    "BUTTON_PAIR_EDGE_ORIGIN_TOP",
)

BUTTON_PAIR_OPTION_FIELDS: dict[str, dict[str, str]] = {
    "ButtonPairPlacementOption": {
        "buttonAngleDegree": "float",
        "buttonHeadStyleIndex": "int",
        "buttonholeAngleDegree": "float",
        "buttonholeHeight": "float",
        "buttonholeStyleIndex": "int",
        "buttonholeWidth": "float",
        "edgeOrigin": "ButtonPairEdgeOrigin",
    }
}

BUTTON_PAIR_ENUM_TYPES: dict[str, tuple[str, ...]] = {
    "ButtonPairEdgeOrigin": BUTTON_PAIR_EDGE_ORIGIN_MEMBERS,
}

ZIPPER_OBJECT_TYPE_MEMBERS: tuple[str, ...] = (
    "ZIPPER_OBJECT_BOTTOM_CLOSED_STOPPER",
    "ZIPPER_OBJECT_BOTTOM_OPEN_STOPPER",
    "ZIPPER_OBJECT_PULLER",
    "ZIPPER_OBJECT_SLIDER",
    "ZIPPER_OBJECT_SLIDER_PULLER",
    "ZIPPER_OBJECT_TEETH",
    "ZIPPER_OBJECT_TOP_STOPPER",
)

ZIPPER_SCALE_UNIT_MEMBERS: tuple[str, ...] = (
    "ZIPPER_SCALE_8_6_FEET",
    "ZIPPER_SCALE_8_FEET",
    "ZIPPER_SCALE_AUTO",
    "ZIPPER_SCALE_CM",
    "ZIPPER_SCALE_FEET",
    "ZIPPER_SCALE_INCH",
    "ZIPPER_SCALE_M",
    "ZIPPER_SCALE_MM",
)

OBJ_REGISTER_OPTION_FIELDS: dict[str, dict[str, str]] = {
    "ObjRegisterOptions": {
        "addToObjectBrowser": "bool",
        "axisX": "int",
        "axisY": "int",
        "axisZ": "int",
        "invertX": "bool",
        "invertY": "bool",
        "invertZ": "bool",
        "objFilePath": "str",
        "objectType": "ZipperObjectType",
        "pullerMeshNames": "list",
        "pullerPositionX": "float",
        "pullerPositionY": "float",
        "pullerPositionZ": "float",
        "scaleUnit": "ZipperScaleUnit",
        "scaleValue": "float",
        "secondObjFilePath": "str",
        "sliderMeshNames": "list",
        "teethSpace": "float",
    }
}

ZIPPER_ENUM_TYPES: dict[str, tuple[str, ...]] = {
    "ZipperObjectType": ZIPPER_OBJECT_TYPE_MEMBERS,
    "ZipperScaleUnit": ZIPPER_SCALE_UNIT_MEMBERS,
}

CLOAPI_ANCHOR_POINT_MEMBERS: tuple[str, ...] = (
    "CLOAPI_ANCHOR_CENTER",
    "CLOAPI_ANCHOR_DOWN",
    "CLOAPI_ANCHOR_LEFT",
    "CLOAPI_ANCHOR_LEFT_DOWN",
    "CLOAPI_ANCHOR_LEFT_UP",
    "CLOAPI_ANCHOR_RIGHT",
    "CLOAPI_ANCHOR_RIGHT_DOWN",
    "CLOAPI_ANCHOR_RIGHT_UP",
    "CLOAPI_ANCHOR_UP",
)

ANCHOR_ENUM_TYPES: dict[str, tuple[str, ...]] = {
    "CloApiAnchorPoint": CLOAPI_ANCHOR_POINT_MEMBERS,
}

GRAPHIC_REMOVE_MODE_MEMBERS: tuple[str, ...] = (
    "GRAPHIC_REMOVE_BROWSER_ONLY",
    "GRAPHIC_REMOVE_PATTERN_AND_BROWSER",
    "GRAPHIC_REMOVE_PATTERN_ONLY",
)

GRAPHIC_DIMENSIONS_OPTION_FIELDS: dict[str, dict[str, str]] = {
    "CloApiGraphicDimensions": {"width": "float", "height": "float"},
}

GRAPHIC_PLACEMENT_OPTION_FIELDS: dict[str, dict[str, str]] = {
    "CloApiPoint": {"x": "float", "y": "float"},
    "CloApiGraphicPlacementPoints": {
        "center": "CloApiPoint",
        "corners": "list[CloApiPoint]",
        "edgeCenters": "list[CloApiPoint]",
    },
}

GRAPHIC_INTERNAL_LINE_OPTION_FIELDS: dict[str, dict[str, str]] = {
    **GRAPHIC_PLACEMENT_OPTION_FIELDS,
    "CloApiLine": {"lineNumber": "int", "start": "CloApiPoint", "end": "CloApiPoint"},
    "CloApiIntersectionPoint": {
        "coordinate": "CloApiPoint",
        "lineANumber": "int",
        "lineBNumber": "int",
    },
    "CloApiInternalShape": {
        "name": "str",
        "lines": "list[CloApiLine]",
        "intersections": "list[CloApiIntersectionPoint]",
    },
}

RGBA_OPTION_FIELDS: dict[str, dict[str, str]] = {
    "CloApiRgba": {"R": "int", "G": "int", "B": "int", "A": "int"}
}

_IDX0 = ({"argument": "arg0", "minimum": 0},)
_IDX0_1 = ({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "minimum": 0})
_RGBA_6ARG_VALIDATORS = (
    {"argument": "arg0", "minimum": 0},
    {"argument": "arg1", "minimum": 0},
    {"argument": "arg2", "minimum": 0, "maximum": 255},
    {"argument": "arg3", "minimum": 0, "maximum": 255},
    {"argument": "arg4", "minimum": 0, "maximum": 255},
    {"argument": "arg5", "minimum": 0, "maximum": 255},
)
_RGBA_5ARG_VALIDATORS = (
    {"argument": "arg0", "minimum": 0},
    {"argument": "arg1", "minimum": 0, "maximum": 255},
    {"argument": "arg2", "minimum": 0, "maximum": 255},
    {"argument": "arg3", "minimum": 0, "maximum": 255},
    {"argument": "arg4", "minimum": 0, "maximum": 255},
)
_BTN_POST = ("button_pair_info_readback",)
_GFX_POST = ("graphic_placement_readback",)


BUTTON_SPECS: tuple[BindingSpec, ...] = (
    BindingSpec(
        module="pattern_api",
        function="AddButtonToPattern",
        signature="AddButtonToPattern(arg0: int, arg1: float, arg2: float, arg3: float) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=_IDX0,
        scope="place single button head on a pattern piece at 2D coordinates and rotation",
    ),
    BindingSpec(
        module="pattern_api",
        function="AddButtonHoleToPattern",
        signature=(
            "AddButtonHoleToPattern(arg0: int, arg1: float, arg2: float, arg3: float) -> bool"
        ),
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=_IDX0,
        scope="place single buttonhole on a pattern piece at 2D coordinates and rotation",
    ),
    BindingSpec(
        module="pattern_api",
        function="DistributeButtonPairsOnEdge",
        signature=(
            "DistributeButtonPairsOnEdge(arg0: int, arg1: int, arg2: int, arg3: int, "
            "arg4: float, arg5: int, arg6: float, arg7: float, "
            "arg8: Marvelous::ButtonPairPlacementOption) -> str"
        ),
        effects=("scene_write",),
        return_rule="JsonSuccessPayload",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg2", "minimum": 0},
            {"argument": "arg3", "minimum": 0},
            {"argument": "arg5", "minimum": 1},
        ),
        option_fields=BUTTON_PAIR_OPTION_FIELDS,
        enum_types=BUTTON_PAIR_ENUM_TYPES,
        scope="evenly distribute button and buttonhole pairs along paired placket edges",
    ),
    BindingSpec(
        module="pattern_api",
        function="PlaceButtonPairsOnEdge",
        signature=(
            "PlaceButtonPairsOnEdge(arg0: int, arg1: int, arg2: int, arg3: int, "
            "arg4: float, arg5: List[float], "
            "arg6: Marvelous::ButtonPairPlacementOption) -> str"
        ),
        effects=("scene_write",),
        return_rule="JsonSuccessPayload",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg2", "minimum": 0},
            {"argument": "arg3", "minimum": 0},
            {"argument": "arg5", "nonempty": True},
        ),
        option_fields=BUTTON_PAIR_OPTION_FIELDS,
        enum_types=BUTTON_PAIR_ENUM_TYPES,
        scope="place button and buttonhole pairs at explicit edge offsets",
    ),
    BindingSpec(
        module="utility_api",
        function="CreateButtonholesForButtonHeads",
        signature="CreateButtonholesForButtonHeads() -> int",
        effects=("scene_write",),
        return_rule="NonNegativeIndex",
        scope="generate matching buttonholes for placed button heads",
    ),
    BindingSpec(
        module="utility_api",
        function="ConvertTrimsToButtons",
        signature="ConvertTrimsToButtons(arg0: int, arg1: bool) -> int",
        effects=("scene_write",),
        return_rule="NonNegativeIndex",
        validators=_IDX0,
        scope="convert trim instances of a style into buttons",
    ),
    BindingSpec(
        module="utility_api",
        function="FastenButtons",
        signature="FastenButtons(arg0: float) -> int",
        effects=("scene_write",),
        return_rule="NonNegativeIndex",
        validators=({"argument": "arg0", "minimum": 0.0},),
        scope="fasten button/buttonhole pairs within distance tolerance",
    ),
    BindingSpec(
        module="utility_api",
        function="UnfastenAllButtons",
        signature="UnfastenAllButtons() -> int",
        effects=("scene_write",),
        return_rule="NonNegativeIndex",
        scope="unfasten all fastened buttons in the scene",
    ),
    BindingSpec(
        module="utility_api",
        function="GetButtonHeadStyleListWithIndex",
        signature="GetButtonHeadStyleListWithIndex() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read indexed JSON catalog of button head styles",
    ),
    BindingSpec(
        module="utility_api",
        function="OpenButtonHeadStyleFileByIndex",
        signature="OpenButtonHeadStyleFileByIndex(arg0: str, arg1: int) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=({"argument": "arg0", "nonempty": True}, {"argument": "arg1", "minimum": 0}),
        paths=({"name": "arg0", "position": 0, "direction": "input", "kind": "file"},),
        scope="load button head style asset file into an indexed style slot",
    ),
    BindingSpec(
        module="utility_api",
        function="GetButtonHeadStyleColor",
        signature="GetButtonHeadStyleColor(arg0: int, arg1: int) -> Marvelous::CloApiRgba",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0_1,
        option_fields=RGBA_OPTION_FIELDS,
        scope="read RGBA color of a button head style for a colorway",
    ),
    BindingSpec(
        module="utility_api",
        function="SetButtonHeadStyleColor",
        signature=(
            "SetButtonHeadStyleColor(arg0: int, arg1: int, arg2: int, "
            "arg3: int, arg4: int, arg5: int) -> None"
        ),
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=_RGBA_6ARG_VALIDATORS,
        scope="set 6-arg RGBA color (style, colorway, r, g, b, a) on a button head style",
    ),
    BindingSpec(
        module="utility_api",
        function="GetButtonHoleStyleColor",
        signature="GetButtonHoleStyleColor(arg0: int) -> Marvelous::CloApiRgba",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        option_fields=RGBA_OPTION_FIELDS,
        scope="read 1-arg RGBA color of a buttonhole style (verbatim .263 signature)",
    ),
    BindingSpec(
        module="utility_api",
        function="SetButtonHoleStyleColor",
        signature=(
            "SetButtonHoleStyleColor(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int) -> None"
        ),
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=_RGBA_5ARG_VALIDATORS,
        scope="set 5-arg RGBA color (style, r, g, b, a) on a buttonhole style",
    ),
    BindingSpec(
        module="utility_api",
        function="GetButtonPairInfoAsJson",
        signature="GetButtonPairInfoAsJson(arg0: float, arg1: float) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(
            {"argument": "arg0", "minimum": 0.0},
            {"argument": "arg1", "minimum": 0.0},
        ),
        scope="read button/buttonhole pair placement and fastening info JSON",
    ),
)

ZIPPER_SPECS: tuple[BindingSpec, ...] = (
    BindingSpec(
        module="utility_api",
        function="GenerateZippersFromObj",
        signature=(
            "GenerateZippersFromObj(_outputFilePathWithExt: str, "
            "_options: Marvelous::ObjRegisterOptions, _zipperIndex: int = -1) -> bool"
        ),
        effects=("scene_write", "file_write"),
        return_rule="BooleanSuccess",
        validators=({"argument": "_outputFilePathWithExt", "nonempty": True},),
        paths=(
            {
                "name": "_outputFilePathWithExt",
                "position": 0,
                "direction": "output",
                "kind": "file",
            },
        ),
        option_fields=OBJ_REGISTER_OPTION_FIELDS,
        enum_types=ZIPPER_ENUM_TYPES,
        scope="register and generate custom zipper component asset from OBJ mesh",
    ),
    BindingSpec(
        module="utility_api",
        function="GetZipperStyleName",
        signature="GetZipperStyleName(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read zipper style name",
    ),
    BindingSpec(
        module="utility_api",
        function="SetZipperStyleName",
        signature="SetZipperStyleName(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "nonempty": True}),
        scope="set zipper style name",
    ),
    BindingSpec(
        module="utility_api",
        function="GetZipperStyleAssetType",
        signature="GetZipperStyleAssetType(arg0: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read zipper style asset type enum value",
    ),
    BindingSpec(
        module="utility_api",
        function="SetZipperStyleAssetType",
        signature="SetZipperStyleAssetType(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=_IDX0_1,
        scope="set zipper style asset type enum value",
    ),
    BindingSpec(
        module="utility_api",
        function="GetZipperStyleFunctionType",
        signature="GetZipperStyleFunctionType(arg0: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read zipper style function type (open-end / closed-end / two-way)",
    ),
    BindingSpec(
        module="utility_api",
        function="SetZipperStyleFunctionType",
        signature="SetZipperStyleFunctionType(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=_IDX0_1,
        scope="set zipper style function type",
    ),
    BindingSpec(
        module="utility_api",
        function="GetZipperStyleTeethType",
        signature="GetZipperStyleTeethType(arg0: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read zipper teeth type",
    ),
    BindingSpec(
        module="utility_api",
        function="SetZipperStyleTeethType",
        signature="SetZipperStyleTeethType(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=_IDX0_1,
        scope="set zipper teeth type",
    ),
    BindingSpec(
        module="utility_api",
        function="GetZipperStyleTeethWidth",
        signature="GetZipperStyleTeethWidth(arg0: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read zipper teeth width (mm)",
    ),
    BindingSpec(
        module="utility_api",
        function="SetZipperStyleTeethWidth",
        signature="SetZipperStyleTeethWidth(arg0: int, arg1: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "minimum": 0.1}),
        scope="set zipper teeth width (mm)",
    ),
    BindingSpec(
        module="utility_api",
        function="GetZipperStyleTapeThickness",
        signature="GetZipperStyleTapeThickness(arg0: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read zipper tape thickness (mm)",
    ),
    BindingSpec(
        module="utility_api",
        function="SetZipperStyleTapeThickness",
        signature="SetZipperStyleTapeThickness(arg0: int, arg1: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "minimum": 0.05}),
        scope="set zipper tape thickness (mm)",
    ),
    BindingSpec(
        module="utility_api",
        function="GetZipperStyleWeight",
        signature="GetZipperStyleWeight(arg0: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read zipper style weight",
    ),
    BindingSpec(
        module="utility_api",
        function="SetZipperStyleWeight",
        signature="SetZipperStyleWeight(arg0: int, arg1: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "minimum": 0.0}),
        scope="set zipper style weight",
    ),
    BindingSpec(
        module="utility_api",
        function="SetZipperSliderStyle",
        signature="SetZipperSliderStyle(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "nonempty": True}),
        scope="assign zipper slider style by name/path",
    ),
    BindingSpec(
        module="utility_api",
        function="SetZipperPullerStyle",
        signature="SetZipperPullerStyle(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "nonempty": True}),
        scope="assign zipper puller style by name/path",
    ),
    BindingSpec(
        module="utility_api",
        function="SetZipperTopStopperStyle",
        signature="SetZipperTopStopperStyle(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "nonempty": True}),
        scope="assign zipper top stopper style by name/path",
    ),
    BindingSpec(
        module="utility_api",
        function="SetZipperBottomStopperStyle",
        signature="SetZipperBottomStopperStyle(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "nonempty": True}),
        scope="assign zipper bottom stopper style by name/path",
    ),
)

TRIM_SPECS: tuple[BindingSpec, ...] = (
    BindingSpec(
        module="import_api",
        function="ImportTrim",
        signature="ImportTrim(arg0: str, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=({"argument": "arg0", "nonempty": True},),
        paths=({"name": "arg0", "position": 0, "direction": "input", "kind": "file"},),
        scope="import 3D trim OBJ/TRM asset into Object Browser",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTrimStyleCount",
        signature="GetTrimStyleCount(arg0: bool) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read trim style count",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTrimStyleIndex",
        signature="GetTrimStyleIndex(arg0: str) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "nonempty": True},),
        scope="look up trim style index by name",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTrimStyleName",
        signature="GetTrimStyleName(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read trim style name by index",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTrimStyleListWithIndex",
        signature="GetTrimStyleListWithIndex() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read indexed JSON catalog of trim styles",
    ),
    BindingSpec(
        module="utility_api",
        function="OpenTrimStyleFileByIndex",
        signature="OpenTrimStyleFileByIndex(arg0: str, arg1: int) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=({"argument": "arg0", "nonempty": True}, {"argument": "arg1", "minimum": 0}),
        paths=({"name": "arg0", "position": 0, "direction": "input", "kind": "file"},),
        scope="load trim style asset file into an indexed style slot",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTrimStyleColor",
        signature="GetTrimStyleColor(arg0: int, arg1: int) -> Marvelous::CloApiRgba",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0_1,
        option_fields=RGBA_OPTION_FIELDS,
        scope="read RGBA color of a trim style",
    ),
    BindingSpec(
        module="utility_api",
        function="SetTrimStyleColor",
        signature=(
            "SetTrimStyleColor(arg0: int, arg1: int, arg2: int, "
            "arg3: int, arg4: int, arg5: int) -> None"
        ),
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=_RGBA_6ARG_VALIDATORS,
        scope="set 6-arg RGBA color on a trim style",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTrimMaterialProperties",
        signature="GetTrimMaterialProperties(arg0: int, arg1: int) -> Dict[str, str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0_1,
        scope="read trim material properties dictionary",
    ),
    BindingSpec(
        module="utility_api",
        function="SetTrimMaterialProperties",
        signature="SetTrimMaterialProperties(arg0: int, arg1: int, arg2: Dict[str, str]) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=_IDX0_1,
        scope="set trim material properties dictionary",
    ),
    BindingSpec(
        module="utility_api",
        function="SetTrimDisplaySettings",
        signature="SetTrimDisplaySettings(arg0: int, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_BTN_POST,
        postcondition_adapter="button_pair_info_readback",
        validators=_IDX0,
        scope="toggle trim display setting flag",
    ),
)

GRAPHIC_SPECS: tuple[BindingSpec, ...] = (
    BindingSpec(
        module="import_api",
        function="ImportGraphicStyleFromImage",
        signature="ImportGraphicStyleFromImage(arg0: str) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=({"argument": "arg0", "nonempty": True},),
        paths=({"name": "arg0", "position": 0, "direction": "input", "kind": "file"},),
        scope="import image file as graphic style via import_api",
    ),
    BindingSpec(
        module="utility_api",
        function="AddGraphicStyleFromImageFile",
        signature="AddGraphicStyleFromImageFile(arg0: str, arg1: int) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=({"argument": "arg0", "nonempty": True}, {"argument": "arg1", "minimum": 0}),
        paths=({"name": "arg0", "position": 0, "direction": "input", "kind": "file"},),
        scope="register graphic style from image file for colorway index",
    ),
    BindingSpec(
        module="utility_api",
        function="AddGraphicStyleToPattern",
        signature=(
            "AddGraphicStyleToPattern(arg0: int, arg1: int, arg2: float, arg3: float, "
            "arg4: float, arg5: float, arg6: int, arg7: float, arg8: float) -> bool"
        ),
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg6", "minimum": 0, "maximum": 2},
        ),
        scope="place graphic style onto a pattern piece (legacy boolean return)",
    ),
    BindingSpec(
        module="utility_api",
        function="AddGraphicStyleToPatternV2",
        signature=(
            "AddGraphicStyleToPatternV2(arg0: int, arg1: int, arg2: float, arg3: float, "
            "arg4: float, arg5: float, arg6: int, arg7: float, arg8: float) -> str"
        ),
        effects=("scene_write",),
        return_rule="JsonSuccessPayload",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg6", "minimum": 0, "maximum": 2},
        ),
        scope="place graphic style onto a pattern piece with JSON status payload",
    ),
    BindingSpec(
        module="utility_api",
        function="PlaceGraphicOnInternalShape",
        signature=(
            "PlaceGraphicOnInternalShape(_colorwayIndex: int, _graphicStyleIndex: int, "
            "_shapeName: str, _face: int = 0, _zOffset: float = 0.0) -> bool"
        ),
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=(
            {"argument": "_colorwayIndex", "minimum": 0},
            {"argument": "_graphicStyleIndex", "minimum": 0},
            {"argument": "_shapeName", "nonempty": True},
            {"argument": "_face", "minimum": 0, "maximum": 2},
        ),
        scope="place graphic style inside a named internal shape",
    ),
    BindingSpec(
        module="utility_api",
        function="RepositionGraphicByAnchor",
        signature=(
            "RepositionGraphicByAnchor(arg0: int, arg1: int, arg2: int, "
            "arg3: Marvelous::CloApiAnchorPoint, arg4: float, arg5: float) -> bool"
        ),
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg2", "minimum": 0},
        ),
        enum_types=ANCHOR_ENUM_TYPES,
        scope="reposition placed graphic instance relative to a CloApiAnchorPoint",
    ),
    BindingSpec(
        module="utility_api",
        function="CopyGraphicStyle",
        signature="CopyGraphicStyle(arg0: int) -> int",
        effects=("scene_write",),
        return_rule="NonNegativeIndex",
        validators=_IDX0,
        scope="duplicate an existing graphic style and return new style index",
    ),
    BindingSpec(
        module="utility_api",
        function="RemoveGraphicStyle",
        signature="RemoveGraphicStyle(arg0: int) -> str",
        effects=("scene_write",),
        return_rule="JsonSuccessPayload",
        validators=_IDX0,
        scope="remove a graphic style by index",
    ),
    BindingSpec(
        module="utility_api",
        function="RemoveGraphicStyle",
        signature="RemoveGraphicStyle(arg0: int, arg1: int, arg2: int, arg3: int) -> str",
        effects=("scene_write",),
        return_rule="JsonSuccessPayload",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg2", "minimum": 0},
            {"argument": "arg3", "minimum": 0},
        ),
        capability_suffix="scoped",
        scope="remove graphic style with explicit removal mode and target indices",
    ),
    BindingSpec(
        module="utility_api",
        function="ReplaceGraphicStyleFromImageW",
        signature="ReplaceGraphicStyleFromImageW(arg0: int, arg1: str, arg2: int) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "nonempty": True},
            {"argument": "arg2", "minimum": 0},
        ),
        paths=({"name": "arg1", "position": 1, "direction": "input", "kind": "file"},),
        scope="replace existing graphic style texture from image file (Unicode)",
    ),
    BindingSpec(
        module="utility_api",
        function="DrawInternalLinesAroundGraphic",
        signature=(
            "DrawInternalLinesAroundGraphic(arg0: int, "
            "arg1: Marvelous::CloApiGraphicPlacementPoints) -> Marvelous::CloApiInternalShape"
        ),
        effects=("scene_write",),
        return_rule="GetterValue",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=_IDX0,
        option_fields=GRAPHIC_INTERNAL_LINE_OPTION_FIELDS,
        scope="trace internal shape lines around placed graphic bounds",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicStyleCount",
        signature="GetGraphicStyleCount() -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read graphic style count",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicStyleListWithIndex",
        signature="GetGraphicStyleListWithIndex() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read indexed JSON catalog of graphic styles",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicStyleName",
        signature="GetGraphicStyleName(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read graphic style name by index",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTotalGraphicItemQuantity",
        signature="GetTotalGraphicItemQuantity() -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read total number of placed graphic instances in scene",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicStyleDimensions",
        signature="GetGraphicStyleDimensions(arg0: int) -> Marvelous::CloApiGraphicDimensions",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        option_fields=GRAPHIC_DIMENSIONS_OPTION_FIELDS,
        scope="read graphic style default width/height dimensions",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicStyleDimensionsOnPattern",
        signature=(
            "GetGraphicStyleDimensionsOnPattern(arg0: int, arg1: int, arg2: int) -> "
            "Marvelous::CloApiGraphicDimensions"
        ),
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg2", "minimum": 0},
        ),
        option_fields=GRAPHIC_DIMENSIONS_OPTION_FIELDS,
        scope="read width/height of a graphic instance placed on a pattern",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicStyleDimensions",
        signature="SetGraphicStyleDimensions(arg0: int, arg1: float, arg2: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0.1},
            {"argument": "arg2", "minimum": 0.1},
        ),
        scope="set graphic style width and height dimensions",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicStyleDimensionsOnPattern",
        signature=(
            "SetGraphicStyleDimensionsOnPattern(arg0: int, arg1: int, arg2: int, "
            "arg3: float, arg4: float) -> bool"
        ),
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg2", "minimum": 0},
            {"argument": "arg3", "minimum": 0.1},
            {"argument": "arg4", "minimum": 0.1},
        ),
        scope="set width and height of a specific graphic instance on a pattern",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicStylePositionOnPattern",
        signature=(
            "SetGraphicStylePositionOnPattern(arg0: int, arg1: int, arg2: int, "
            "arg3: float, arg4: float) -> bool"
        ),
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg2", "minimum": 0},
        ),
        scope="set 2D position of a specific graphic instance on a pattern",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicStylePosition",
        signature="GetGraphicStylePosition(arg0: int, arg1: bool) -> Dict[int, List[List[float]]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read 2D placement positions of a graphic style across patterns",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicStylePlacementPoints",
        signature=(
            "GetGraphicStylePlacementPoints(arg0: int, arg1: int, arg2: int, arg3: bool) -> "
            "Marvelous::CloApiGraphicPlacementPoints"
        ),
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg2", "minimum": 0},
        ),
        option_fields=GRAPHIC_PLACEMENT_OPTION_FIELDS,
        scope="read center/corners/edgeCenters placement points of a graphic instance",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicStylePatternPieceIndices",
        signature="GetGraphicStylePatternPieceIndices(arg0: int) -> List[int]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read list of pattern piece indices carrying a graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicStyleColor",
        signature="GetGraphicStyleColor(arg0: int) -> Marvelous::CloApiRgba",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        option_fields=RGBA_OPTION_FIELDS,
        scope="read RGBA color tint of a graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicStyleColor",
        signature=(
            "SetGraphicStyleColor(arg0: int, arg1: float, arg2: float, "
            "arg3: float, arg4: float) -> bool"
        ),
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0.0, "maximum": 1.0},
            {"argument": "arg2", "minimum": 0.0, "maximum": 1.0},
            {"argument": "arg3", "minimum": 0.0, "maximum": 1.0},
            {"argument": "arg4", "minimum": 0.0, "maximum": 1.0},
        ),
        scope="set normalized float RGBA color tint on a graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicStyleName",
        signature="SetGraphicStyleName(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "nonempty": True}),
        scope="rename a graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="IsGraphicStyleLocked",
        signature="IsGraphicStyleLocked(arg0: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read graphic style lock flag",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicStyleLocked",
        signature="SetGraphicStyleLocked(arg0: int, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=_IDX0,
        scope="lock or unlock a graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="IsGraphicInstanceLocked",
        signature="IsGraphicInstanceLocked(arg0: int, arg1: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0_1,
        scope="read graphic instance lock flag",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicInstanceLocked",
        signature="SetGraphicInstanceLocked(arg0: int, arg1: int, arg2: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=_IDX0_1,
        scope="lock or unlock a placed graphic instance",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicBaseColorMapTexture",
        signature="SetGraphicBaseColorMapTexture(arg0: str, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=({"argument": "arg0", "nonempty": True}, {"argument": "arg1", "minimum": 0}),
        paths=({"name": "arg0", "position": 0, "direction": "input", "kind": "file"},),
        scope="set base color texture map on graphic style (str path first, int index second)",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicNormalMapTexture",
        signature="SetGraphicNormalMapTexture(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "nonempty": True}),
        paths=({"name": "arg1", "position": 1, "direction": "input", "kind": "file"},),
        scope="set normal map texture on graphic style by index",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicRoughnessMapTexture",
        signature="SetGraphicRoughnessMapTexture(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "nonempty": True}),
        paths=({"name": "arg1", "position": 1, "direction": "input", "kind": "file"},),
        scope="set roughness map texture on graphic style by index",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicMetalnessMapTexture",
        signature="SetGraphicMetalnessMapTexture(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "nonempty": True}),
        paths=({"name": "arg1", "position": 1, "direction": "input", "kind": "file"},),
        scope="set metalness map texture on graphic style by index",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicOpacityMapTexture",
        signature="SetGraphicOpacityMapTexture(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "nonempty": True}),
        paths=({"name": "arg1", "position": 1, "direction": "input", "kind": "file"},),
        scope="set opacity map texture on graphic style by index",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicDisplacementMapTexture",
        signature="SetGraphicDisplacementMapTexture(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "nonempty": True}),
        paths=({"name": "arg1", "position": 1, "direction": "input", "kind": "file"},),
        scope="set displacement map texture on graphic style by index",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicNormalMapTexture",
        signature="GetGraphicNormalMapTexture(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read graphic normal map texture file path",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicRoughnessMapTexture",
        signature="GetGraphicRoughnessMapTexture(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read graphic roughness map texture file path",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicMetalnessMapTexture",
        signature="GetGraphicMetalnessMapTexture(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read graphic metalness map texture file path",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicOpacityMapTexture",
        signature="GetGraphicOpacityMapTexture(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read graphic opacity map texture file path",
    ),
    BindingSpec(
        module="utility_api",
        function="GetGraphicDisplacementMapTexture",
        signature="GetGraphicDisplacementMapTexture(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=_IDX0,
        scope="read graphic displacement map texture file path",
    ),
    BindingSpec(
        module="utility_api",
        function="AutoGenerateGraphicNormalMap",
        signature="AutoGenerateGraphicNormalMap(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=_IDX0_1,
        scope="auto-generate normal map from base color texture for graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="AutoGenerateGraphicRoughnessMap",
        signature="AutoGenerateGraphicRoughnessMap(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=_IDX0_1,
        scope="auto-generate roughness map from base color texture for graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="AutoGenerateGraphicOpacityMap",
        signature="AutoGenerateGraphicOpacityMap(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=_IDX0_1,
        scope="auto-generate opacity map from base color texture for graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="AutoGenerateGraphicDisplacementMap",
        signature="AutoGenerateGraphicDisplacementMap(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=_IDX0_1,
        scope="auto-generate displacement map from base color texture for graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="DeleteGraphicNormalMap",
        signature="DeleteGraphicNormalMap(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=_IDX0_1,
        scope="remove normal map from graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="DeleteGraphicRoughnessMap",
        signature="DeleteGraphicRoughnessMap(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=_IDX0_1,
        scope="remove roughness map from graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="DeleteGraphicOpacityMap",
        signature="DeleteGraphicOpacityMap(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=_IDX0_1,
        scope="remove opacity map from graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="DeleteGraphicDisplacementMap",
        signature="DeleteGraphicDisplacementMap(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=_IDX0_1,
        scope="remove displacement map from graphic style",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicStyleWidth",
        signature="SetGraphicStyleWidth(arg0: int, arg1: float, arg2: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "minimum": 0.1}),
        scope="set graphic style width (optional independent aspect ratio flag)",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicStyleHeight",
        signature="SetGraphicStyleHeight(arg0: int, arg1: float, arg2: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=({"argument": "arg0", "minimum": 0}, {"argument": "arg1", "minimum": 0.1}),
        scope="set graphic style height (optional independent aspect ratio flag)",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGraphicStyleBaseColorMapTextureDesaturation",
        signature=(
            "SetGraphicStyleBaseColorMapTextureDesaturation(arg0: int, arg1: int, arg2: bool) "
            "-> None"
        ),
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=_GFX_POST,
        postcondition_adapter="graphic_placement_readback",
        validators=_IDX0_1,
        scope="enable or disable base color map desaturation for a graphic style",
    ),
)

HARDWARE_SPECS: tuple[BindingSpec, ...] = BUTTON_SPECS + ZIPPER_SPECS + TRIM_SPECS + GRAPHIC_SPECS


def _strip_overload_numbers(runtime: Mapping[str, Any]) -> dict[str, Any]:
    """Strip pybind11 '1. '/'2. ' overload numbering on a shallow copy of runtime."""
    modules = runtime.get("modules")
    if not isinstance(modules, Mapping):
        return dict(runtime)
    normalized_modules: dict[str, Any] = {}
    for mod_name, mod_info in modules.items():
        if not isinstance(mod_info, Mapping):
            normalized_modules[mod_name] = mod_info
            continue
        new_funcs = []
        for fn in mod_info.get("functions") or []:
            if not isinstance(fn, Mapping):
                new_funcs.append(fn)
                continue
            raw_sigs = [str(s) for s in (fn.get("signatures") or [])]
            expanded = list(raw_sigs)
            for sig in raw_sigs:
                stripped = _OVERLOAD_PREFIX_RE.sub("", sig)
                if stripped != sig and stripped not in expanded:
                    expanded.append(stripped)
            new_funcs.append({**fn, "signatures": expanded})
        normalized_modules[mod_name] = {**mod_info, "functions": new_funcs}
    return {**runtime, "modules": normalized_modules}


def hardware_bindings(
    runtime: Mapping[str, Any],
    *,
    profile_id: str = "hardware_graphics",
    strict_option_types: bool = False,
) -> dict[str, dict[str, Any]]:
    """Build and verify all WP-7 hardware/graphics bindings against ``runtime``."""
    orig_fp = runtime_fingerprint(dict(runtime))
    if orig_fp is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    normalized = _strip_overload_numbers(runtime)
    built = build_verified_bindings(
        normalized,
        HARDWARE_SPECS,
        profile_id=profile_id,
        strict_option_types=strict_option_types,
    )
    if runtime_fingerprint(normalized) == orig_fp:
        return built
    rebound: dict[str, dict[str, Any]] = {}
    for cap_id, record in built.items():
        updated = {k: v for k, v in record.items() if k != "contract_sha256"}
        updated["runtime_fingerprint"] = orig_fp
        updated["contract_sha256"] = digest(updated)
        rebound[cap_id] = updated
    return rebound
