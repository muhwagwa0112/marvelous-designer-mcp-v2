"""Verbatim MD 2026.1.263.59265 SDK bindings for WP-4 (Sewing, Seamtaping & Topstitching).

Every BindingSpec pins the exact observed runtime signature from MD 2026.1.263.59265
(excluding pybind11's ``1. ``/``2. `` overload display index prefix so ``parse_signature``
accepts every bound signature cleanly).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .contracts import runtime_fingerprint
from .sdk_binding_builder import OFFICIAL_RUNTIME_SOURCE, BindingSpec, build_verified_bindings
from .shared.codec import digest

_OVERLOAD_PREFIX_RE = re.compile(r"^\d+\.\s+")

SEAMLINE_PAIR_GROUP_RESULT_ENUM: tuple[str, ...] = (
    "SEAMLINE_PAIR_SUCCESS",
    "SEAMLINE_PAIR_ERROR_NO_PATTERN_EDITOR",
    "SEAMLINE_PAIR_ERROR_INVALID_PATTERN",
    "SEAMLINE_PAIR_ERROR_INVALID_LINE",
    "SEAMLINE_PAIR_ERROR_INVALID_INNER_SHAPE",
    "SEAMLINE_PAIR_ERROR_RATIO_OUT_OF_RANGE",
    "SEAMLINE_PAIR_ERROR_EMPTY_SEGMENT",
    "SEAMLINE_PAIR_ERROR_CREATE_FAILED",
)

CLO_API_ANCHOR_POINT_ENUM: tuple[str, ...] = (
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

_CLO_API_POINT_FIELDS: dict[str, str] = {"x": "float", "y": "float"}
_CLO_API_LINE_FIELDS: dict[str, str] = {
    "lineNumber": "int",
    "start": "CloApiPoint",
    "end": "CloApiPoint",
}
_CLO_API_RGBA_FIELDS: dict[str, str] = {"R": "int", "G": "int", "B": "int", "A": "int"}


def _nonneg(arg: str) -> dict[str, Any]:
    return {"argument": arg, "minimum": 0}


def _ratio(arg: str) -> dict[str, Any]:
    return {"argument": arg, "minimum": 0.0, "maximum": 1.0}


def _byte_channel(arg: str) -> dict[str, Any]:
    return {"argument": arg, "minimum": 0, "maximum": 255}


SEWING_OPS_SPECS: tuple[BindingSpec, ...] = (
    # --- Full sewing: all 3 overloads of AddSeamlinePairGroup ---
    BindingSpec(
        module="pattern_api",
        function="AddSeamlinePairGroup",
        capability_suffix="outline_outline",
        signature=(
            "AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, arg3: int, "
            "arg4: bool, arg5: bool) -> bool"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("seam_count_delta",),
        postcondition_adapter="seam_count_delta",
        validators=(_nonneg("arg0"), _nonneg("arg1"), _nonneg("arg2"), _nonneg("arg3")),
        scope="Full outline-to-outline seamline pair group creation",
    ),
    BindingSpec(
        module="pattern_api",
        function="AddSeamlinePairGroup",
        capability_suffix="outline_internal",
        signature=(
            "AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, arg3: int, "
            "arg4: int, arg5: bool, arg6: bool) -> bool"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("seam_count_delta",),
        postcondition_adapter="seam_count_delta",
        validators=(
            _nonneg("arg0"),
            _nonneg("arg1"),
            _nonneg("arg2"),
            _nonneg("arg3"),
            _nonneg("arg4"),
        ),
        scope="Full outline-to-internal-line seamline pair group creation",
    ),
    BindingSpec(
        module="pattern_api",
        function="AddSeamlinePairGroup",
        capability_suffix="internal_internal",
        signature=(
            "AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, arg3: int, "
            "arg4: int, arg5: int, arg6: bool, arg7: bool) -> bool"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("seam_count_delta",),
        postcondition_adapter="seam_count_delta",
        validators=(
            _nonneg("arg0"),
            _nonneg("arg1"),
            _nonneg("arg2"),
            _nonneg("arg3"),
            _nonneg("arg4"),
            _nonneg("arg5"),
        ),
        scope="Full internal-line-to-internal-line seamline pair group creation",
    ),
    # --- Partial sewing: all 3 overloads of AddSeamlinePairGroupPartial ---
    BindingSpec(
        module="pattern_api",
        function="AddSeamlinePairGroupPartial",
        capability_suffix="outline_outline",
        signature=(
            "AddSeamlinePairGroupPartial(arg0: int, arg1: int, arg2: float, arg3: float, "
            "arg4: bool, arg5: int, arg6: int, arg7: float, arg8: float, arg9: bool) -> int"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="SeamlineResultCode",
        required_postconditions=("seam_count_delta",),
        postcondition_adapter="seam_count_delta",
        validators=(
            _nonneg("arg0"),
            _nonneg("arg1"),
            _ratio("arg2"),
            _ratio("arg3"),
            _nonneg("arg5"),
            _nonneg("arg6"),
            _ratio("arg7"),
            _ratio("arg8"),
        ),
        enum_types={"SeamlinePairGroupResult": SEAMLINE_PAIR_GROUP_RESULT_ENUM},
        scope="Partial outline-to-outline seamline pair group (0 == SEAMLINE_PAIR_SUCCESS)",
    ),
    BindingSpec(
        module="pattern_api",
        function="AddSeamlinePairGroupPartial",
        capability_suffix="outline_internal",
        signature=(
            "AddSeamlinePairGroupPartial(arg0: int, arg1: int, arg2: float, arg3: float, "
            "arg4: bool, arg5: int, arg6: int, arg7: int, arg8: float, arg9: float, "
            "arg10: bool) -> int"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="SeamlineResultCode",
        required_postconditions=("seam_count_delta",),
        postcondition_adapter="seam_count_delta",
        validators=(
            _nonneg("arg0"),
            _nonneg("arg1"),
            _ratio("arg2"),
            _ratio("arg3"),
            _nonneg("arg5"),
            _nonneg("arg6"),
            _nonneg("arg7"),
            _ratio("arg8"),
            _ratio("arg9"),
        ),
        enum_types={"SeamlinePairGroupResult": SEAMLINE_PAIR_GROUP_RESULT_ENUM},
        scope="Partial outline-to-internal-line seamline pair group (0 == SEAMLINE_PAIR_SUCCESS)",
    ),
    BindingSpec(
        module="pattern_api",
        function="AddSeamlinePairGroupPartial",
        capability_suffix="internal_internal",
        signature=(
            "AddSeamlinePairGroupPartial(arg0: int, arg1: int, arg2: int, arg3: float, "
            "arg4: float, arg5: bool, arg6: int, arg7: int, arg8: int, arg9: float, "
            "arg10: float, arg11: bool) -> int"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="SeamlineResultCode",
        required_postconditions=("seam_count_delta",),
        postcondition_adapter="seam_count_delta",
        validators=(
            _nonneg("arg0"),
            _nonneg("arg1"),
            _nonneg("arg2"),
            _ratio("arg3"),
            _ratio("arg4"),
            _nonneg("arg6"),
            _nonneg("arg7"),
            _nonneg("arg8"),
            _ratio("arg9"),
            _ratio("arg10"),
        ),
        enum_types={"SeamlinePairGroupResult": SEAMLINE_PAIR_GROUP_RESULT_ENUM},
        scope="Partial internal-to-internal seamline pair group (0 == SEAMLINE_PAIR_SUCCESS)",
    ),
    # --- Line length helpers used for ease/gather arc-length checks ---
    BindingSpec(
        module="pattern_api",
        function="GetLineLength",
        capability_suffix="outline",
        signature="GetLineLength(arg0: int, arg1: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Read physical outline segment arc length in mm",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetLineLength",
        capability_suffix="internal",
        signature="GetLineLength(arg0: int, arg1: int, arg2: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1"), _nonneg("arg2")),
        scope="Read physical internal shape line arc length in mm",
    ),
    # --- Seam inspection, connectivity & CPX export ---
    BindingSpec(
        module="pattern_api",
        function="GetSeamlinePairGroupCount",
        signature="GetSeamlinePairGroupCount() -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read total seamline pair group count",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetSeamlinePairGroupNameW",
        signature="GetSeamlinePairGroupNameW(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read Unicode seamline pair group name by index",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetSeamlinePairGroupIndexFromNameW",
        signature="GetSeamlinePairGroupIndexFromNameW(arg0: str) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "nonempty": True},),
        scope="Resolve seamline pair group index from Unicode name",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetSeamlinePairGroupListInPattern",
        signature="GetSeamlinePairGroupListInPattern(arg0: int) -> List[int]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="List seamline pair group indices attached to a pattern",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternGroupsBySeamlineConnectivity",
        signature=(
            "GetPatternGroupsBySeamlineConnectivity(_bIncludeAttachments: bool = False, "
            "_bIncludeComponents: bool = False) -> str"
        ),
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Inspect connected pattern components via seamline connectivity JSON",
    ),
    BindingSpec(
        module="pattern_api",
        function="ExportPatternCPX",
        signature="ExportPatternCPX(arg0: str) -> bool",
        effects=("scene_read", "file_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        validators=({"argument": "arg0", "nonempty": True},),
        scope="Export binary CPX pattern + seam topology archive",
    ),
    # --- Seamtaping (exact SDK spelling including Sametaping typo!) ---
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceSeamtaping",
        signature="SetPatternPieceSeamtaping(arg0: int, arg1: int, arg2: bool) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Enable or disable stay-tape seamtaping on a pattern segment",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceSametapingWidth",
        signature="SetPatternPieceSametapingWidth(arg0: int, arg1: int, arg2: float) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1"), {"argument": "arg2", "minimum": 0.0}),
        scope="Set stay-tape seamtaping width in mm (exact SDK spelling: Sametaping)",
    ),
    # --- Topstitch assignment & placement ---
    BindingSpec(
        module="pattern_api",
        function="AddSeamlineTopstitch",
        signature="AddSeamlineTopstitch(arg0: int, arg1: float, arg2: float, arg3: int) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _ratio("arg1"), _ratio("arg2"), _nonneg("arg3")),
        scope="Assign topstitch style along a seamline pair group interval",
    ),
    BindingSpec(
        module="pattern_api",
        function="AddSegmentTopstitch",
        signature="AddSegmentTopstitch(arg0: int, arg1: int, arg2: int) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1"), _nonneg("arg2")),
        scope="Assign topstitch style to a pattern outline segment",
    ),
    BindingSpec(
        module="utility_api",
        function="PlaceTopstitchOnInternalLine",
        signature=(
            "PlaceTopstitchOnInternalLine(arg0: int, arg1: int, arg2: int, "
            "arg3: Marvelous::CloApiLine, arg4: Marvelous::CloApiAnchorPoint) -> bool"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1"), _nonneg("arg2")),
        option_fields={
            "CloApiPoint": _CLO_API_POINT_FIELDS,
            "CloApiLine": _CLO_API_LINE_FIELDS,
        },
        enum_types={"CloApiAnchorPoint": CLO_API_ANCHOR_POINT_ENUM},
        scope="Place topstitch along an internal line using CloApiLine and CloApiAnchorPoint",
    ),
    # --- Topstitch style catalog & I/O ---
    BindingSpec(
        module="pattern_api",
        function="GetTopstitchStyleList",
        signature="GetTopstitchStyleList() -> List[Dict[str, str]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="List available topstitch styles in the object browser",
    ),
    BindingSpec(
        module="pattern_api",
        function="ImportTopStitchStyle",
        signature="ImportTopStitchStyle(arg0: str) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        validators=({"argument": "arg0", "nonempty": True},),
        scope="Import a .sst topstitch style file",
    ),
    BindingSpec(
        module="export_api",
        function="ExportTopStitchStyle",
        signature="ExportTopStitchStyle(arg0: str, arg1: int) -> str",
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        validators=({"argument": "arg0", "nonempty": True}, _nonneg("arg1")),
        scope="Export a topstitch style by index to a .sst file",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetTopstitchStyleModelType",
        signature="GetTopstitchStyleModelType(arg0: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Get topstitch style model type (Texture vs OBJ)",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetTopstitchStyleModelType",
        signature="SetTopstitchStyleModelType(arg0: int, arg1: int) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Set topstitch style model type",
    ),
    # --- Per-pattern assigned topstitch inspection & modifiers ---
    BindingSpec(
        module="pattern_api",
        function="GetPatternAssignedTopstitch",
        signature="GetPatternAssignedTopstitch(arg0: int) -> List[Dict[str, str]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read topstitch instances assigned to a pattern",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternAssignedTopstitchStyle",
        signature="GetPatternAssignedTopstitchStyle(arg0: int) -> List[Dict[str, str]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read topstitch styles assigned to a pattern",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternAssignedTopstitchStyle",
        signature="SetPatternAssignedTopstitchStyle(arg0: int, arg1: int, arg2: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1"), _nonneg("arg2")),
        scope="Change style index of an assigned segment topstitch",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternAssignedTopstitchZOffset",
        signature="SetPatternAssignedTopstitchZOffset(arg0: int, arg1: int, arg2: float) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Set Z-offset of an assigned pattern topstitch",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternAssignedTopstitchZOffset",
        signature="GetPatternAssignedTopstitchZOffset(arg0: int, arg1: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Get Z-offset of an assigned pattern topstitch",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternAssignedTopstitchCurved",
        signature="SetPatternAssignedTopstitchCurved(arg0: int, arg1: int, arg2: bool) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Toggle curved corner option on an assigned pattern topstitch",
    ),
    BindingSpec(
        module="pattern_api",
        function="IsPatternAssignedTopstitchCurved",
        signature="IsPatternAssignedTopstitchCurved(arg0: int, arg1: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Check whether an assigned pattern topstitch is curved",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternAssignedTopstitchCurvedLength",
        signature=(
            "SetPatternAssignedTopstitchCurvedLength(arg0: int, arg1: int, arg2: int) -> None"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1"), _nonneg("arg2")),
        scope="Set curved corner length of an assigned pattern topstitch",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternAssignedTopstitchCurvedLength",
        signature="GetPatternAssignedTopstitchCurvedLength(arg0: int, arg1: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Get curved corner length of an assigned pattern topstitch",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternAssignedTopstitchCurvedRightAngled",
        signature=(
            "SetPatternAssignedTopstitchCurvedRightAngled(arg0: int, arg1: int, arg2: bool) -> None"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Toggle right-angled curve option on an assigned pattern topstitch",
    ),
    BindingSpec(
        module="pattern_api",
        function="IsPatternAssignedTopstitchCurvedRightAngled",
        signature="IsPatternAssignedTopstitchCurvedRightAngled(arg0: int, arg1: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Check right-angled curve flag on an assigned pattern topstitch",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternAssignedTopstitchExtendStart",
        signature=(
            "SetPatternAssignedTopstitchExtendStart(arg0: int, arg1: int, arg2: bool) -> None"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Toggle extend-start option on an assigned pattern topstitch",
    ),
    BindingSpec(
        module="pattern_api",
        function="IsPatternAssignedTopstitchExtendStart",
        signature="IsPatternAssignedTopstitchExtendStart(arg0: int, arg1: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Check extend-start flag on an assigned pattern topstitch",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternAssignedTopstitchExtendEnd",
        signature="SetPatternAssignedTopstitchExtendEnd(arg0: int, arg1: int, arg2: bool) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Toggle extend-end option on an assigned pattern topstitch",
    ),
    BindingSpec(
        module="pattern_api",
        function="IsPatternAssignedTopstitchExtendEnd",
        signature="IsPatternAssignedTopstitchExtendEnd(arg0: int, arg1: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Check extend-end flag on an assigned pattern topstitch",
    ),
    # --- Topstitch style property getters & setters (utility_api) ---
    BindingSpec(
        module="utility_api",
        function="SetTopStitchName",
        signature="SetTopStitchName(arg0: int, arg1: str) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), {"argument": "arg1", "nonempty": True}),
        scope="Rename a topstitch style",
    ),
    BindingSpec(
        module="utility_api",
        function="SetTopStitchColor",
        capability_suffix="rgba",
        signature=(
            "SetTopStitchColor(arg0: int, arg1: int, arg2: int, arg3: int, "
            "arg4: int, arg5: int) -> None"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(
            _nonneg("arg0"),
            _nonneg("arg1"),
            _byte_channel("arg2"),
            _byte_channel("arg3"),
            _byte_channel("arg4"),
            _byte_channel("arg5"),
        ),
        scope="Set topstitch style RGBA color (0..255)",
    ),
    BindingSpec(
        module="utility_api",
        function="SetTopStitchColor",
        capability_suffix="color_name",
        signature="SetTopStitchColor(arg0: int, arg1: int, arg2: str) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1"), {"argument": "arg2", "nonempty": True}),
        scope="Set topstitch style color by hex or color name",
    ),
    BindingSpec(
        module="utility_api",
        function="SetTopStitchColor",
        capability_suffix="colorway_color_name",
        signature="SetTopStitchColor(arg0: int, arg1: int, arg2: int, arg3: str) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(
            _nonneg("arg0"),
            _nonneg("arg1"),
            _nonneg("arg2"),
            {"argument": "arg3", "nonempty": True},
        ),
        scope="Set topstitch style color for an explicit colorway index",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTopStitchColor",
        signature="GetTopStitchColor(arg0: int, arg1: int) -> Marvelous::CloApiRgba",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        option_fields={"CloApiRgba": _CLO_API_RGBA_FIELDS},
        scope="Read topstitch style CloApiRgba color",
    ),
    BindingSpec(
        module="utility_api",
        function="SetTopStitchNumberOfLines",
        signature="SetTopStitchNumberOfLines(arg0: int, arg1: int, arg2: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1"), {"argument": "arg2", "minimum": 1}),
        scope="Set number of parallel topstitch lines (single/twin/triple needle)",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTopStitchNumberOfLines",
        signature="GetTopStitchNumberOfLines(arg0: int, arg1: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Read number of parallel topstitch lines",
    ),
    BindingSpec(
        module="utility_api",
        function="SetTopStitchDistanceValue",
        signature="SetTopStitchDistanceValue(arg0: int, arg1: int, arg2: float) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1"), {"argument": "arg2", "minimum": 0.0}),
        scope="Set spacing distance between parallel topstitch lines",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTopStitchDistanceValue",
        signature="GetTopStitchDistanceValue(arg0: int, arg1: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Read spacing distance between parallel topstitch lines",
    ),
    BindingSpec(
        module="utility_api",
        function="SetTopStitchWidthValue",
        signature="SetTopStitchWidthValue(arg0: int, arg1: int, arg2: float) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1"), {"argument": "arg2", "minimum": 0.0}),
        scope="Set topstitch thread width",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTopStitchWidthValue",
        signature="GetTopStitchWidthValue(arg0: int, arg1: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Read topstitch thread width",
    ),
    BindingSpec(
        module="utility_api",
        function="SetTopStitchOffsetIndex",
        signature="SetTopStitchOffsetIndex(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Set topstitch offset preset index",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTopStitchOffsetIndex",
        signature="GetTopStitchOffsetIndex(arg0: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read topstitch offset preset index",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTopStitchOffsetValue",
        signature="GetTopStitchOffsetValue(arg0: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read topstitch offset value in mm (read-only in MD .263)",
    ),
    BindingSpec(
        module="utility_api",
        function="SetTopStitchOpacity",
        signature="SetTopStitchOpacity(arg0: int, arg1: int, arg2: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("topstitch_assigned_matches",),
        postcondition_adapter="topstitch_assigned_matches",
        validators=(
            _nonneg("arg0"),
            _nonneg("arg1"),
            {"argument": "arg2", "minimum": 0, "maximum": 100},
        ),
        scope="Set topstitch opacity percentage (0..100)",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTopStitchOpacity",
        signature="GetTopStitchOpacity(arg0: int, arg1: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Read topstitch opacity percentage",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetAllStitchProperty",
        signature="GetAllStitchProperty() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read JSON properties for all stitches in the scene",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternAssignedTopstitchCount",
        signature="GetPatternAssignedTopstitchCount(arg0: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read number of topstitch assignments on a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternAssignedTopstitchStyleIndex",
        signature="GetPatternAssignedTopstitchStyleIndex(arg0: int, arg1: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Read style index of an assigned segment topstitch on a pattern piece",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTopStitchCount",
        signature="GetTopStitchCount(arg0: bool) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read count of topstitch styles (arg0=usedOnly)",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTopStitchIndex",
        signature="GetTopStitchIndex(arg0: str) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "nonempty": True},),
        scope="Resolve topstitch style index by name",
    ),
    BindingSpec(
        module="utility_api",
        function="GetTopStitchName",
        signature="GetTopStitchName(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read topstitch style name by index",
    ),
    BindingSpec(
        module="pattern_api",
        function="ImportPatternCPX",
        signature="ImportPatternCPX(arg0: str) -> bool",
        effects=("scene_read", "scene_write", "destructive"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        validators=({"argument": "arg0", "nonempty": True},),
        invalidates_topology=True,
        scope="Scene-replacing binary .cpx pattern import (requires destructive authorization)",
    ),
    BindingSpec(
        module="pattern_api",
        function="ConvertPatternJSONToCPX",
        signature="ConvertPatternJSONToCPX(arg0: str, arg1: str) -> bool",
        effects=("scene_read", "scene_write", "file_write", "destructive"),
        return_rule="BooleanSuccess",
        paths=(
            {"position": 0, "name": "arg0", "direction": "input"},
            {"position": 1, "name": "arg1", "direction": "output"},
        ),
        validators=(
            {"argument": "arg0", "nonempty": True},
            {"argument": "arg1", "nonempty": True},
        ),
        invalidates_topology=True,
        scope="Convert Pattern JSON to binary .cpx (replaces active scene; destructive)",
    ),
)


def _strip_overload_prefixes(runtime: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    """Strip only pybind11's ``N. `` overload numbering prefix for verbatim matching."""
    modules = runtime.get("modules")
    if not isinstance(modules, Mapping):
        return dict(runtime), False
    changed = False
    new_modules: dict[str, Any] = {}
    for mod_name, mod_info in modules.items():
        if not isinstance(mod_info, Mapping):
            new_modules[mod_name] = mod_info
            continue
        new_funcs = []
        for fn in mod_info.get("functions") or []:
            if not isinstance(fn, Mapping):
                new_funcs.append(fn)
                continue
            raw_sigs = list(fn.get("signatures") or [])
            cleaned_sigs = []
            for sig in raw_sigs:
                text = str(sig)
                cleaned = _OVERLOAD_PREFIX_RE.sub("", text.strip())
                if cleaned != text:
                    changed = True
                cleaned_sigs.append(cleaned)
            new_funcs.append({**fn, "signatures": cleaned_sigs})
        new_modules[mod_name] = {**mod_info, "functions": new_funcs}
    if not changed:
        return dict(runtime), False
    return {**runtime, "modules": new_modules}, True


def sewing_ops_bindings(
    runtime: dict[str, Any],
    *,
    profile_id: str = "sewing_ops",
    strict_option_types: bool = False,
) -> dict[str, dict[str, Any]]:
    """Build verified WP-4 sewing, connectivity, seamtaping & topstitch bindings."""
    original_fp = runtime_fingerprint(dict(runtime))
    if original_fp is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    normalized, stripped = _strip_overload_prefixes(runtime)
    bindings = build_verified_bindings(
        normalized,
        SEWING_OPS_SPECS,
        profile_id=profile_id,
        source=OFFICIAL_RUNTIME_SOURCE,
        strict_option_types=strict_option_types,
    )
    if stripped:
        for record in bindings.values():
            record["runtime_fingerprint"] = original_fp
            payload = {k: v for k, v in record.items() if k != "contract_sha256"}
            record["contract_sha256"] = digest(payload)
    return bindings
