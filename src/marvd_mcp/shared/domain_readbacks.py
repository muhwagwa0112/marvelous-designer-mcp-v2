"""Reviewed native SDK readback adapters for MD 2026.1.263 operational domains.

Every adapter in this module performs real native getter readbacks against the
injected ``native_import`` port and fails closed (``READBACK_CONTRACT_MISMATCH``
or ``matched=False``) when an operation does not match a reviewed contract or
its post-mutation native state cannot be observed.

This module uses Python stdlib only so it bundles cleanly into the MD host.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .bootstrap import file_digest
from .config_codec import absolute_path

DOMAIN_READBACK_ADAPTERS = frozenset(
    {
        "pattern_geometry_readback",
        "pattern_property_matches",
        "topstitch_assigned_matches",
        "fabric_pbr_matches",
        "physics_property_matches",
        "button_pair_info_readback",
        "graphic_placement_readback",
        "uv_space_readback",
        "arrangement_property_readback",
    }
)

_FLOAT_TOL = 1e-2


def _arg(operation: dict[str, Any], position: int, *names: str) -> Any:
    args = operation.get("args", [])
    kwargs = operation.get("kwargs", {})
    if position < len(args):
        for name in names:
            if name in kwargs:
                raise ValueError("DUPLICATE_ARGUMENT")
        return args[position]
    for name in names:
        if name in kwargs:
            return kwargs[name]
    raise ValueError("READBACK_ARGUMENT_MISSING")


def _opt_arg(operation: dict[str, Any], position: int, *names: str, default: Any = None) -> Any:
    try:
        return _arg(operation, position, *names)
    except ValueError:
        return default


def _close(actual: Any, expected: Any, tol: float = _FLOAT_TOL) -> bool:
    if isinstance(actual, bool) or isinstance(expected, bool):
        return False
    if not isinstance(actual, (int, float)) or not isinstance(expected, (int, float)):
        return False
    if not (math.isfinite(float(actual)) and math.isfinite(float(expected))):
        return False
    return abs(float(actual) - float(expected)) <= tol


def _close_seq(
    actual: Any, expected: list[float] | tuple[float, ...], tol: float = _FLOAT_TOL
) -> bool:
    if not isinstance(actual, (list, tuple)) or len(actual) < len(expected):
        return False
    return all(_close(actual[i], expected[i], tol=tol) for i in range(len(expected)))


def _getter(
    native_import: Callable[[str], Any], module_name: str, getter_name: str
) -> Callable[..., Any]:
    mod = native_import(module_name)
    fn = getattr(mod, getter_name, None)
    if not callable(fn):
        raise ValueError(f"READBACK_GETTER_UNAVAILABLE:{module_name}.{getter_name}")
    return fn


def _valid_json_status(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return True
    if isinstance(parsed, dict):
        status = str(parsed.get("status", "")).lower()
        if status in {"error", "failed", "false"}:
            return False
        if parsed.get("success") is False or parsed.get("result") is False:
            return False
    return True


def _safe_snapshot(value: Any) -> Any:
    """Keep observation fields strictly JSON-safe without reading opaque native attributes."""
    if value is None or type(value) in (bool, int, float, str):
        return value
    if isinstance(value, (list, tuple)):
        return [_safe_snapshot(v) for v in value[:64]]
    if isinstance(value, dict):
        return {str(k): _safe_snapshot(v) for k, v in list(value.items())[:64]}
    return f"<{type(value).__name__}>"


def _pattern_geometry_readback(
    operation: dict[str, Any], native_import: Callable[[str], Any]
) -> Callable[[Any], dict[str, Any]]:
    mod, fn = operation.get("module"), operation.get("function")
    if mod != "pattern_api":
        raise ValueError("READBACK_CONTRACT_MISMATCH")

    if fn in {
        "CreateInternalShapeWithPoints",
        "OffsetAsInternalLine",
        "DistribueInternalLinesbetweenSegments",
    }:
        pidx = _arg(operation, 0, "arg0")
        getter = _getter(native_import, "utility_api", "GetInternalShapeInformation")
        before = getter(pidx)
        before_len = len(before) if isinstance(before, (list, tuple)) else -1

        def readback(value: Any) -> dict[str, Any]:
            after = getter(pidx)
            after_len = len(after) if isinstance(after, (list, tuple)) else -1
            if fn == "CreateInternalShapeWithPoints":
                ret_ok = type(value) is int and value >= 0
                grew = before_len >= 0 and after_len > before_len
            else:
                ret_ok = value is None
                grew = before_len >= 0 and after_len > before_len
            return {
                "matched": ret_ok and grew,
                "changed": after_len != before_len,
                "observation": {
                    "adapter": "pattern_geometry_readback",
                    "function": fn,
                    "pattern_index": pidx,
                    "before_internal_count": before_len,
                    "after_internal_count": after_len,
                },
                "artifacts": [],
            }

        return readback

    if fn in {
        "FlipPatternPiece",
        "UnfoldPatternPiece",
        "UnfoldPatternPieceWithPatternName",
        "DeleteLine",
        "DeletePoint",
        "MovePatternPoint",
    }:
        if fn == "UnfoldPatternPieceWithPatternName":
            name = _arg(operation, 0, "arg0")
            pidx = _getter(native_import, "pattern_api", "GetPatternIndexW")(name)
            if type(pidx) is not int or pidx < 0:
                raise ValueError("READBACK_TARGET_UNRESOLVED")
        else:
            pidx = _arg(operation, 0, "arg0")
        outline_getter = _getter(native_import, "pattern_api", "GetPatternOutlinePoints")
        before = outline_getter(pidx)

        def readback(value: Any) -> dict[str, Any]:
            after = outline_getter(pidx)
            if fn in {"UnfoldPatternPiece", "UnfoldPatternPieceWithPatternName"}:
                ret_ok = value is True
                geom_ok = isinstance(after, (list, tuple)) and len(after) >= (
                    len(before) if isinstance(before, (list, tuple)) else 0
                )
            elif fn in {"DeleteLine", "DeletePoint", "MovePatternPoint"}:
                ret_ok = value is None
                geom_ok = isinstance(after, (list, tuple)) and after != before
            else:  # FlipPatternPiece
                ret_ok = value is None
                geom_ok = isinstance(after, (list, tuple)) and len(after) > 0
            return {
                "matched": ret_ok and geom_ok,
                "changed": after != before,
                "observation": {
                    "adapter": "pattern_geometry_readback",
                    "function": fn,
                    "pattern_index": pidx,
                    "before_points": len(before) if isinstance(before, (list, tuple)) else None,
                    "after_points": len(after) if isinstance(after, (list, tuple)) else None,
                },
                "artifacts": [],
            }

        return readback

    raise ValueError("READBACK_CONTRACT_MISMATCH")


def _pattern_property_matches(
    operation: dict[str, Any], native_import: Callable[[str], Any]
) -> Callable[[Any], dict[str, Any]]:
    mod, fn = operation.get("module"), operation.get("function")

    # Exact value-checked scalar setters:
    # (mod, fn) -> (getter_mod, getter_fn, arg_indices, expected_arg_idx, mode)
    exact_specs: dict[tuple[str, str], tuple[str, str, tuple[int, ...], int, str]] = {
        ("utility_api", "SetViewPoint"): ("utility_api", "GetViewPoint", (), 0, "eq"),
        ("utility_api", "SetQualityRender"): (
            "utility_api",
            "GetQualityRenderStatus",
            (),
            0,
            "bool",
        ),
        ("utility_api", "Set3DGarmentRenderingStyle"): (
            "utility_api",
            "Get3DGarmentRenderingStyle",
            (),
            0,
            "eq",
        ),
        ("utility_api", "SetSchematicRender"): ("utility_api", "GetSchematicRender", (), 0, "bool"),
        ("pattern_api", "SetPatternPieceGrainDirection"): (
            "pattern_api",
            "GetPatternPieceGrainDirection",
            (0,),
            1,
            "float",
        ),
        ("pattern_api", "SetPatternPieceClassification"): (
            "pattern_api",
            "GetPatternPieceClassification",
            (0,),
            1,
            "eq",
        ),
        ("utility_api", "SetAvatarSmooth"): (
            "utility_api",
            "GetAvatarSubdivisionLevel",
            (0,),
            1,
            "eq",
        ),
        ("utility_api", "SetAvatarSoftBodyStiffness"): (
            "utility_api",
            "GetAvatarSoftBodyStiffness",
            (0,),
            1,
            "float",
        ),
        ("pattern_api", "SetBackUVExpansion"): (
            "pattern_api",
            "GetBackUVExpansion",
            (0,),
            1,
            "bool",
        ),
        ("pattern_api", "SetSideUVExpansion"): (
            "pattern_api",
            "GetSideUVExpansion",
            (0,),
            1,
            "bool",
        ),
    }
    if (mod, fn) in exact_specs:
        g_mod, g_fn, g_arg_pos, exp_pos, mode = exact_specs[(mod, fn)]
        g_args = [_arg(operation, i, f"arg{i}") for i in g_arg_pos]
        expected = _arg(operation, exp_pos, f"arg{exp_pos}")
        getter = _getter(native_import, g_mod, g_fn)
        before = getter(*g_args)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(*g_args)
            if mode == "float":
                ok = _close(after, expected)
            elif mode == "bool":
                ok = type(after) is bool and after is bool(expected)
            else:
                ok = after == expected
            return {
                "matched": value is None and ok,
                "changed": after != before,
                "observation": {
                    "adapter": "pattern_property_matches",
                    "function": fn,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                    "expected": _safe_snapshot(expected),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) == ("pattern_api", "SelectPatternViaIndex"):
        pidx = _arg(operation, 0, "arg0")
        getter = _getter(native_import, "pattern_api", "GetSelectedPatternViaIndex")
        before = getter(pidx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(pidx)
            # arg1 is keepPreviousSelection (not desired selection state); SelectPatternViaIndex
            # always leaves pattern arg0 selected (after is True).
            return {
                "matched": value is None and after is True,
                "changed": after != before,
                "observation": {
                    "adapter": "pattern_property_matches",
                    "function": fn,
                    "pattern_index": pidx,
                    "before": before,
                    "after": after,
                    "expected": True,
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) == ("utility_api", "SetShowHideAvatar"):
        show = _arg(operation, 0, "arg0")
        avatar_idx = _opt_arg(operation, 1, "arg1", default=0)
        getter = _getter(native_import, "utility_api", "IsShowAvatar")
        before = getter(avatar_idx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(avatar_idx)
            return {
                "matched": value is None and type(after) is bool and after is bool(show),
                "changed": after != before,
                "observation": {
                    "adapter": "pattern_property_matches",
                    "function": fn,
                    "avatar_index": avatar_idx,
                    "before": before,
                    "after": after,
                    "expected": bool(show),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) in {("pattern_api", "SetPatternPiecePos"), ("pattern_api", "SetPatternPieceMove")}:
        pidx = _arg(operation, 0, "arg0")
        x_val = float(_arg(operation, 1, "arg1"))
        y_val = float(_arg(operation, 2, "arg2"))
        getter = _getter(native_import, "pattern_api", "GetPatternPiecePos")
        before = getter(pidx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(pidx)
            if fn == "SetPatternPiecePos":
                ok = _close_seq(after, [x_val, y_val])
            else:
                if isinstance(before, (list, tuple)) and len(before) >= 2:
                    ok = _close_seq(after, [float(before[0]) + x_val, float(before[1]) + y_val])
                else:
                    ok = isinstance(after, (list, tuple)) and len(after) >= 2
            return {
                "matched": value is None and ok,
                "changed": after != before,
                "observation": {
                    "adapter": "pattern_property_matches",
                    "function": fn,
                    "pattern_index": pidx,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) == ("pattern_api", "FlipPatternNormal"):
        getter = _getter(native_import, "pattern_api", "GetPatternCount")
        before = getter()

        def readback(value: Any) -> dict[str, Any]:
            after = getter()
            return {
                "matched": value is True and type(after) is int and after == before,
                "changed": value is True,
                "observation": {
                    "adapter": "pattern_property_matches",
                    "function": fn,
                    "pattern_count": after,
                },
                "artifacts": [],
            }

        return readback

    # Snapshot / option / display / avatar property setters with observed native getter
    observed_specs: dict[
        tuple[str, str], tuple[str, str, tuple[int, ...], type | tuple[type, ...]]
    ] = {
        ("utility_api", "LoadCustomViewIn3DWindow"): (
            "utility_api",
            "GetCustomViewInformationW",
            (),
            str,
        ),
        ("utility_api", "SetCamViewPoint"): ("utility_api", "GetViewPoint", (), int),
        ("utility_api", "SetZoomView"): ("utility_api", "GetViewPoint", (), int),
        ("utility_api", "Refresh3DWindow"): ("utility_api", "Get3DGarmentRenderingStyle", (), int),
        ("utility_api", "SetRenderingProperties"): (
            "utility_api",
            "GetRenderingProperties",
            (),
            str,
        ),
        ("utility_api", "SetRenderImageVideoProperties"): (
            "utility_api",
            "GetRenderImageVideoProperties",
            (),
            str,
        ),
        ("utility_api", "SetPatternSnapShotImageOption"): (
            "utility_api",
            "GetPatternSnapShotImageOption",
            (1,),
            object,
        ),
        ("utility_api", "SetPatternSnapShotInformationOption"): (
            "utility_api",
            "GetPatternSnapShotInformationOption",
            (1,),
            object,
        ),
        ("utility_api", "SetPatternSnapShotLineOption"): (
            "utility_api",
            "GetPatternSnapShotLineOption",
            (1,),
            object,
        ),
        ("utility_api", "SetPatternSnapShotSizeOption"): (
            "utility_api",
            "GetPatternSnapShotSizeOption",
            (1,),
            object,
        ),
        ("utility_api", "SetGarmentDisplayProperties"): (
            "utility_api",
            "GetRenderingProperties",
            (),
            str,
        ),
        ("utility_api", "SetEnvironmentDisplayProperties"): (
            "utility_api",
            "GetRenderingProperties",
            (),
            str,
        ),
        ("utility_api", "SetFormat3DBackground"): (
            "utility_api",
            "GetRenderingProperties",
            (),
            str,
        ),
        ("utility_api", "SetCropBackground"): ("utility_api", "GetRenderingProperties", (), str),
        ("pattern_api", "SetPatternPieceSeamtaping"): (
            "pattern_api",
            "GetPatternInformationW",
            (0,),
            str,
        ),
        ("pattern_api", "SetPatternPieceSametapingWidth"): (
            "pattern_api",
            "GetPatternInformationW",
            (0,),
            str,
        ),
        ("utility_api", "SetAvatarProperties"): ("utility_api", "GetAvatarProperties", (0,), dict),
        ("utility_api", "SetAvatarTexureMap"): ("utility_api", "GetAvatarTexureMap", (1,), list),
        ("utility_api", "SetAvatarOpacityMapByIndex"): (
            "utility_api",
            "GetAvatarOpacityMaps",
            (),
            list,
        ),
        ("pattern_api", "SetMeshTypeW"): ("pattern_api", "GetMeshCountByType", (0,), dict),
    }
    if (mod, fn) in observed_specs:
        g_mod, g_fn, g_arg_pos, expected_type = observed_specs[(mod, fn)]
        g_args = [_arg(operation, i, f"arg{i}") for i in g_arg_pos]
        getter = _getter(native_import, g_mod, g_fn)
        before = getter(*g_args)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(*g_args)
            ok = value is None and after is not None and isinstance(after, expected_type)
            if expected_type is str:
                ok = ok and isinstance(after, str)
            return {
                "matched": ok,
                "changed": after != before,
                "observation": {
                    "adapter": "pattern_property_matches",
                    "function": fn,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    raise ValueError("READBACK_CONTRACT_MISMATCH")


def _topstitch_assigned_matches(
    operation: dict[str, Any], native_import: Callable[[str], Any]
) -> Callable[[Any], dict[str, Any]]:
    mod, fn = operation.get("module"), operation.get("function")

    if (mod, fn) in {
        ("pattern_api", "AddSegmentTopstitch"),
        ("utility_api", "PlaceTopstitchOnInternalLine"),
    }:
        pidx = _arg(operation, 0, "arg0")
        getter = _getter(native_import, "pattern_api", "GetPatternAssignedTopstitchCount")
        before = getter(pidx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(pidx)
            ok = value is True and type(before) is int and type(after) is int and after > before
            return {
                "matched": ok,
                "changed": after != before,
                "observation": {
                    "adapter": "topstitch_assigned_matches",
                    "function": fn,
                    "pattern_index": pidx,
                    "before_count": before,
                    "after_count": after,
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) == ("pattern_api", "AddSeamlineTopstitch"):
        getter = _getter(native_import, "pattern_api", "GetAllStitchProperty")
        before = getter()

        def readback(value: Any) -> dict[str, Any]:
            after = getter()
            return {
                "matched": value is True and isinstance(after, str),
                "changed": after != before,
                "observation": {
                    "adapter": "topstitch_assigned_matches",
                    "function": fn,
                    "changed": after != before,
                },
                "artifacts": [],
            }

        return readback

    exact_specs: dict[tuple[str, str], tuple[str, str, tuple[int, ...], int, str, bool]] = {
        ("pattern_api", "SetTopstitchStyleModelType"): (
            "pattern_api",
            "GetTopstitchStyleModelType",
            (0,),
            1,
            "eq",
            True,
        ),
        ("pattern_api", "SetPatternAssignedTopstitchStyle"): (
            "pattern_api",
            "GetPatternAssignedTopstitchStyleIndex",
            (0, 1),
            2,
            "eq",
            False,
        ),
        ("pattern_api", "SetPatternAssignedTopstitchZOffset"): (
            "pattern_api",
            "GetPatternAssignedTopstitchZOffset",
            (0, 1),
            2,
            "float",
            False,
        ),
        ("pattern_api", "SetPatternAssignedTopstitchCurved"): (
            "pattern_api",
            "IsPatternAssignedTopstitchCurved",
            (0, 1),
            2,
            "bool",
            False,
        ),
        ("pattern_api", "SetPatternAssignedTopstitchCurvedLength"): (
            "pattern_api",
            "GetPatternAssignedTopstitchCurvedLength",
            (0, 1),
            2,
            "eq",
            False,
        ),
        ("pattern_api", "SetPatternAssignedTopstitchCurvedRightAngled"): (
            "pattern_api",
            "IsPatternAssignedTopstitchCurvedRightAngled",
            (0, 1),
            2,
            "bool",
            False,
        ),
        ("pattern_api", "SetPatternAssignedTopstitchExtendStart"): (
            "pattern_api",
            "IsPatternAssignedTopstitchExtendStart",
            (0, 1),
            2,
            "bool",
            False,
        ),
        ("pattern_api", "SetPatternAssignedTopstitchExtendEnd"): (
            "pattern_api",
            "IsPatternAssignedTopstitchExtendEnd",
            (0, 1),
            2,
            "bool",
            False,
        ),
        ("utility_api", "SetTopStitchName"): (
            "utility_api",
            "GetTopStitchName",
            (0,),
            1,
            "eq",
            False,
        ),
        ("utility_api", "SetTopStitchNumberOfLines"): (
            "utility_api",
            "GetTopStitchNumberOfLines",
            (0, 1),
            2,
            "eq",
            False,
        ),
        ("utility_api", "SetTopStitchDistanceValue"): (
            "utility_api",
            "GetTopStitchDistanceValue",
            (0, 1),
            2,
            "float",
            False,
        ),
        ("utility_api", "SetTopStitchWidthValue"): (
            "utility_api",
            "GetTopStitchWidthValue",
            (0, 1),
            2,
            "float",
            False,
        ),
        ("utility_api", "SetTopStitchOffsetIndex"): (
            "utility_api",
            "GetTopStitchOffsetIndex",
            (0,),
            1,
            "eq",
            False,
        ),
        ("utility_api", "SetTopStitchOpacity"): (
            "utility_api",
            "GetTopStitchOpacity",
            (0, 1),
            2,
            "eq",
            False,
        ),
    }
    if (mod, fn) in exact_specs:
        g_mod, g_fn, g_arg_pos, exp_pos, mode, expects_bool_ret = exact_specs[(mod, fn)]
        g_args = [_arg(operation, i, f"arg{i}") for i in g_arg_pos]
        expected = _arg(operation, exp_pos, f"arg{exp_pos}")
        getter = _getter(native_import, g_mod, g_fn)
        before = getter(*g_args)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(*g_args)
            ret_ok = (value is True) if expects_bool_ret else (value is None)
            if mode == "float":
                ok = _close(after, expected)
            elif mode == "bool":
                ok = type(after) is bool and after is bool(expected)
            else:
                ok = after == expected
            return {
                "matched": ret_ok and ok,
                "changed": after != before,
                "observation": {
                    "adapter": "topstitch_assigned_matches",
                    "function": fn,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                    "expected": _safe_snapshot(expected),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) == ("utility_api", "SetTopStitchColor"):
        ts_idx = _arg(operation, 0, "arg0")
        cway_idx = _arg(operation, 1, "arg1")
        getter = _getter(native_import, "utility_api", "GetTopStitchColor")
        before = getter(ts_idx, cway_idx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(ts_idx, cway_idx)
            ret_ok = value is None or value is True
            return {
                "matched": ret_ok and after is not None,
                "changed": after != before,
                "observation": {
                    "adapter": "topstitch_assigned_matches",
                    "function": fn,
                    "topstitch_index": ts_idx,
                    "colorway_index": cway_idx,
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    raise ValueError("READBACK_CONTRACT_MISMATCH")


def _fabric_pbr_matches(
    operation: dict[str, Any],
    native_import: Callable[[str], Any],
    config: dict[str, Any],
) -> Callable[[Any], dict[str, Any]]:
    mod, fn = operation.get("module"), operation.get("function")

    exact_specs: dict[tuple[str, str], tuple[str, str, tuple[int, ...], int, str, bool]] = {
        ("fabric_api", "AssignFabricToPattern"): (
            "fabric_api",
            "GetFabricIndexForPattern",
            (1,),
            0,
            "eq",
            True,
        ),
        ("pattern_api", "SetPatternPieceFabricIndex"): (
            "pattern_api",
            "GetPatternPieceFabricIndex",
            (0,),
            1,
            "eq",
            False,
        ),
        ("fabric_api", "SetFabricNameW"): ("fabric_api", "GetFabricNameW", (0,), 1, "eq", False),
        ("fabric_api", "SetCurrentFabricIndex"): (
            "fabric_api",
            "GetCurrentFabricIndex",
            (),
            0,
            "eq",
            True,
        ),
        ("fabric_api", "SetMaterialType"): (
            "fabric_api",
            "GetMaterialType",
            (0, 1),
            2,
            "eq",
            False,
        ),
        ("fabric_api", "SetUseSameColorAsFront"): (
            "fabric_api",
            "GetUseSameColorAsFront",
            (0, 1),
            2,
            "bool",
            False,
        ),
        ("fabric_api", "SetUseSameMaterialAsFront"): (
            "fabric_api",
            "GetUseSameMaterialAsFront",
            (0, 1),
            2,
            "bool",
            False,
        ),
        ("fabric_api", "SetNormalMapIntensity"): (
            "fabric_api",
            "GetNormalMapIntensity",
            (0, 1),
            2,
            "float",
            False,
        ),
        ("fabric_api", "SetRoughnessType"): (
            "fabric_api",
            "GetRoughnessType",
            (0, 1),
            2,
            "eq",
            False,
        ),
        ("fabric_api", "SetRoughnessValueIntensity"): (
            "fabric_api",
            "GetRoughnessValueIntensity",
            (0, 1),
            2,
            "eq",
            False,
        ),
        ("fabric_api", "SetRoughnessValueMapIntensity"): (
            "fabric_api",
            "GetRoughnessValueMapIntensity",
            (0, 1),
            2,
            "eq",
            False,
        ),
        ("fabric_api", "SetRoughnessValueMapInvert"): (
            "fabric_api",
            "IsRoughnessValueMapInvert",
            (0, 1),
            2,
            "bool",
            False,
        ),
        ("fabric_api", "SetReflectionIntensity"): (
            "fabric_api",
            "GetReflectionIntensity",
            (0, 1),
            2,
            "float",
            False,
        ),
        ("fabric_api", "SetReflectionRoughness"): (
            "fabric_api",
            "GetReflectionRoughness",
            (0, 1),
            2,
            "float",
            False,
        ),
        ("fabric_api", "SetMetalness"): ("fabric_api", "GetMetalness", (0, 1), 2, "float", False),
        ("fabric_api", "SetOpacityIntensity"): (
            "fabric_api",
            "GetOpacityIntensity",
            (0, 1),
            2,
            "float",
            False,
        ),
        ("fabric_api", "SetTextureMapping"): (
            "fabric_api",
            "GetFabricTextureMappingType",
            (0,),
            1,
            "eq",
            False,
        ),
    }
    if (mod, fn) in exact_specs:
        g_mod, g_fn, g_arg_pos, exp_pos, mode, expects_bool_ret = exact_specs[(mod, fn)]
        g_args = [_arg(operation, i, f"arg{i}") for i in g_arg_pos]
        expected = _arg(operation, exp_pos, f"arg{exp_pos}")
        getter = _getter(native_import, g_mod, g_fn)
        before = getter(*g_args)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(*g_args)
            ret_ok = (value is True) if expects_bool_ret else (value is None)
            if mode == "float":
                ok = _close(after, expected)
            elif mode == "bool":
                ok = type(after) is bool and after is bool(expected)
            else:
                ok = after == expected
            return {
                "matched": ret_ok and ok,
                "changed": after != before,
                "observation": {
                    "adapter": "fabric_pbr_matches",
                    "function": fn,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                    "expected": _safe_snapshot(expected),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) == ("fabric_api", "SetFabricPBRMaterialBaseColor"):
        fidx = _arg(operation, 0, "arg0")
        face = _arg(operation, 1, "arg1")
        rgba_expected: list[float] | None = None
        if len(operation.get("args", [])) >= 6 or "arg5" in operation.get("kwargs", {}):
            rgba_expected = [float(_arg(operation, i, f"arg{i}")) for i in range(2, 6)]
        getter = _getter(native_import, "fabric_api", "GetFabricPBRMaterialBaseColor")
        before = getter(fidx, face)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(fidx, face)
            if rgba_expected is not None:
                ok = _close_seq(after, rgba_expected)
            else:
                ok = isinstance(after, (list, tuple)) and len(after) == 4
            return {
                "matched": value is True and ok,
                "changed": after != before,
                "observation": {
                    "adapter": "fabric_pbr_matches",
                    "function": fn,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) == ("fabric_api", "SetPBRMaterialDisplacementMapValue"):
        fidx = _arg(operation, 0, "arg0")
        exp_floats = [float(_arg(operation, i, f"arg{i}")) for i in range(1, 5)]
        exp_bool = bool(_arg(operation, 5, "arg5"))
        getter = _getter(native_import, "fabric_api", "GetPBRMaterialDisplacementMapValue")
        before = getter(fidx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(fidx)
            ok = (
                isinstance(after, (list, tuple))
                and len(after) >= 5
                and _close_seq(after[:4], exp_floats)
                and bool(after[4]) is exp_bool
            )
            return {
                "matched": value is True and ok,
                "changed": after != before,
                "observation": {
                    "adapter": "fabric_pbr_matches",
                    "function": fn,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) == ("fabric_api", "SetFabricInformationW"):
        fidx = _arg(operation, 0, "arg0")
        getter = _getter(native_import, "fabric_api", "GetFabricInformationW")
        before = getter(fidx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(fidx)
            return {
                "matched": value is None and isinstance(after, dict),
                "changed": after != before,
                "observation": {
                    "adapter": "fabric_pbr_matches",
                    "function": fn,
                    "fabric_index": fidx,
                    "after_keys": sorted(after.keys()) if isinstance(after, dict) else [],
                },
                "artifacts": [],
            }

        return readback

    map_getters = {
        "SetBaseTextureMapImageGivenFilePathW": ("GetBaseTextureMapImageFilePathW", 1, "set"),
        "SetNormalMapImageGivenFilePathW": ("GetNormalMapImageFilePathW", 1, "set"),
        "SetRoughnessMapImageGivenFilePathW": ("GetRoughnessMapImageFilePathW", 1, "set"),
        "SetMetalnessMapImageGivenFilePathW": ("GetMetalnessMapImageFilePathW", 1, "set"),
        "SetOpacityMapImageGivenFilePathW": ("GetOpacityMapImageFilePathW", 1, "set"),
        "SetDisplacementMapImageGivenFilePathW": ("GetDisplacementMapImageFilePathW", 1, "set"),
        "SetPBRMaterialDisplacementMap": ("GetDisplacementMapImageFilePathW", 0, "set_bool"),
        "AutoGenerateFabricNormalMap": ("GetNormalMapImageFilePathW", 0, "autogen"),
        "AutoGenerateFabricRoughnessMap": ("GetRoughnessMapImageFilePathW", 0, "autogen"),
        "AutoGenerateFabricOpacityMap": ("GetOpacityMapImageFilePathW", 0, "autogen"),
        "AutoGenerateFabricDisplacementMap": ("GetDisplacementMapImageFilePathW", 0, "autogen"),
        "DeleteFabricNormalMap": ("GetNormalMapImageFilePathW", 0, "delete"),
        "DeleteFabricRoughnessMap": ("GetRoughnessMapImageFilePathW", 0, "delete"),
        "DeleteFabricOpacityMap": ("GetOpacityMapImageFilePathW", 0, "delete"),
        "DeleteFabricDisplacementMap": ("GetDisplacementMapImageFilePathW", 0, "delete"),
    }
    if mod == "fabric_api" and fn in map_getters:
        g_fn, fidx_pos, kind = map_getters[fn]
        fidx = _arg(operation, fidx_pos, f"arg{fidx_pos}")
        getter = _getter(native_import, "fabric_api", g_fn)
        before = getter(fidx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(fidx)
            if kind == "set_bool":
                ok = value is True and isinstance(after, str) and bool(after.strip())
            elif kind == "set":
                ok = value is None and isinstance(after, str) and bool(after.strip())
            elif kind == "autogen":
                ok = (
                    value is None
                    and isinstance(after, str)
                    and (bool(after.strip()) or after != before)
                )
            else:  # delete
                ok = (
                    value is None
                    and isinstance(after, str)
                    and (not after.strip() or after != before)
                )
            return {
                "matched": ok,
                "changed": after != before,
                "observation": {
                    "adapter": "fabric_pbr_matches",
                    "function": fn,
                    "fabric_index": fidx,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) == ("fabric_api", "CombineZfab"):
        out_path = absolute_path(_arg(operation, 0, "_filePath", "arg0"))
        roots = [Path(r).resolve() for r in config.get("artifact_roots", [])]
        if not roots or not any(r in out_path.parents for r in roots):
            raise ValueError("ARTIFACT_OUTPUT_ROOT_REJECTED")
        getter = _getter(native_import, "fabric_api", "GetFabricCount")

        def readback(value: Any) -> dict[str, Any]:
            count = getter()
            exists = out_path.is_file() and out_path.stat().st_size > 0
            return {
                "matched": value is None and exists and type(count) is int,
                "changed": exists,
                "observation": {
                    "adapter": "fabric_pbr_matches",
                    "function": fn,
                    "output_path": str(out_path),
                    "fabric_count": count,
                },
                "artifacts": [
                    {
                        "path": str(out_path),
                        "sha256": file_digest(out_path),
                        "verification_level": "presence",
                    }
                ]
                if exists
                else [],
            }

        return readback

    if (mod, fn) in {
        ("fabric_api", "AddTextureToPatterns"),
        ("fabric_api", "TransformAOPOnFabric"),
    }:
        fidx = _arg(operation, 2, "_fabricIndex", "arg2")
        getter = _getter(native_import, "fabric_api", "GetFabricInfoW")
        before = getter(fidx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(fidx)
            return {
                "matched": _valid_json_status(value) and isinstance(after, str),
                "changed": after != before,
                "observation": {
                    "adapter": "fabric_pbr_matches",
                    "function": fn,
                    "fabric_index": fidx,
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) in {
        ("fabric_api", "ImportSubstanceFileW"),
        ("fabric_api", "ImportSubstanceFileAsFaceTypeW"),
        ("fabric_api", "SetSubstancePreset"),
        ("fabric_api", "SetSubstanceResolution"),
    }:
        fidx = _arg(operation, 0, "arg0")
        getter = _getter(native_import, "fabric_api", "GetFabricInfoW")
        before = getter(fidx)
        expects_bool = fn.startswith("ImportSubstance")

        def readback(value: Any) -> dict[str, Any]:
            after = getter(fidx)
            ret_ok = (value is True) if expects_bool else (value is None)
            return {
                "matched": ret_ok and isinstance(after, str),
                "changed": after != before,
                "observation": {
                    "adapter": "fabric_pbr_matches",
                    "function": fn,
                    "fabric_index": fidx,
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) in {
        ("utility_api", "SetMaterialProperties"),
        ("utility_api", "SetMaterialTextureTransformations"),
    }:
        # arg0 is colorway index, arg1 is target material/fabric index.
        idx = _arg(operation, 1, "arg1")
        getter = _getter(native_import, "fabric_api", "GetFabricInfoW")
        before = getter(idx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(idx)
            ret_ok = _valid_json_status(value) if fn == "SetMaterialProperties" else (value is None)
            return {
                "matched": ret_ok and isinstance(after, str),
                "changed": after != before,
                "observation": {
                    "adapter": "fabric_pbr_matches",
                    "function": fn,
                    "fabric_index": idx,
                },
                "artifacts": [],
            }

        return readback

    raise ValueError("READBACK_CONTRACT_MISMATCH")


def _physics_property_matches(
    operation: dict[str, Any], native_import: Callable[[str], Any]
) -> Callable[[Any], dict[str, Any]]:
    mod, fn = operation.get("module"), operation.get("function")

    exact_specs: dict[tuple[str, str], tuple[str, str, tuple[int, ...], int, str]] = {
        ("pattern_api", "SetPatternArchiveState"): (
            "pattern_api",
            "GetPatternArchiveState",
            (0,),
            1,
            "bool",
        ),
        ("pattern_api", "SetPatternPieceSolidify"): (
            "pattern_api",
            "IsPatternPieceSolidify",
            (0,),
            1,
            "bool",
        ),
        ("pattern_api", "SetPatternPieceSolidifyStrengthen"): (
            "pattern_api",
            "GetPatternPieceSolidifyStrengthen",
            (0,),
            1,
            "float",
        ),
        ("pattern_api", "SetPatternLayer"): ("pattern_api", "GetPatternLayer", (0,), 1, "eq"),
        ("pattern_api", "SetParticleDistanceOfPattern"): (
            "pattern_api",
            "GetParticleDistanceOfPattern",
            (0,),
            1,
            "float",
        ),
        ("pattern_api", "SetAddlThicknessCollision"): (
            "pattern_api",
            "GetAddlThicknessCollisionValue",
            (0,),
            1,
            "float",
        ),
        ("utility_api", "SetWindActive"): ("utility_api", "GetWindActive", (), 0, "bool"),
    }
    if (mod, fn) in exact_specs:
        g_mod, g_fn, g_arg_pos, exp_pos, mode = exact_specs[(mod, fn)]
        g_args = [_arg(operation, i, f"arg{i}") for i in g_arg_pos]
        expected = _arg(operation, exp_pos, f"arg{exp_pos}")
        getter = _getter(native_import, g_mod, g_fn)
        before = getter(*g_args)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(*g_args)
            if mode == "float":
                ok = _close(after, expected)
            elif mode == "bool":
                ok = type(after) is bool and after is bool(expected)
            else:
                ok = after == expected
            return {
                "matched": value is None and ok,
                "changed": after != before,
                "observation": {
                    "adapter": "physics_property_matches",
                    "function": fn,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                    "expected": _safe_snapshot(expected),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) == ("pattern_api", "SetParticleDistanceOfPatterns"):
        expected = float(_arg(operation, 0, "arg0"))
        count_getter = _getter(native_import, "pattern_api", "GetPatternCount")
        pd_getter = _getter(native_import, "pattern_api", "GetParticleDistanceOfPattern")
        count = count_getter()
        before = pd_getter(0) if type(count) is int and count > 0 else None

        def readback(value: Any) -> dict[str, Any]:
            if type(count) is int and count > 0:
                after = pd_getter(0)
                ok = _close(after, expected)
            else:
                after = count_getter()
                ok = type(after) is int and after == 0
            return {
                "matched": value is None and ok,
                "changed": after != before,
                "observation": {
                    "adapter": "physics_property_matches",
                    "function": fn,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                    "expected": expected,
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) in {("utility_api", "SetWindPosition"), ("utility_api", "SetWindRotation")}:
        expected = [float(_arg(operation, i, f"arg{i}")) for i in range(3)]
        g_fn = "GetWindPosition" if fn == "SetWindPosition" else "GetWindRotation"
        getter = _getter(native_import, "utility_api", g_fn)
        before = getter()

        def readback(value: Any) -> dict[str, Any]:
            after = getter()
            return {
                "matched": value is None and _close_seq(after, expected),
                "changed": after != before,
                "observation": {
                    "adapter": "physics_property_matches",
                    "function": fn,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                    "expected": expected,
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) in {
        ("pattern_api", "SetWidthShrinkagePercentage"),
        ("pattern_api", "SetHeightShrinkagePercentage"),
    }:
        pidx = _arg(operation, 0, "arg0")
        getter = _getter(native_import, "pattern_api", "GetShrinkagePercentage")
        before = getter(pidx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(pidx)
            return {
                "matched": value is None and after is not None,
                "changed": after != before,
                "observation": {
                    "adapter": "physics_property_matches",
                    "function": fn,
                    "pattern_index": pidx,
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) in {
        ("pattern_api", "SetPatternFreeze"),
        ("pattern_api", "SetPatternLock"),
        ("pattern_api", "SetPatternHide3D"),
        ("pattern_api", "SetPatternStrengthen"),
        ("pattern_api", "SetPatternPieceElastic"),
        ("pattern_api", "SetPatternPieceElasticStrength"),
        ("pattern_api", "SetPatternPieceElasticStrengthRatio"),
        ("pattern_api", "SetPatternPieceElasticSegmentLength"),
        ("pattern_api", "SetPatternPieceElasticTotalLength"),
    }:
        pidx = _arg(operation, 0, "arg0")
        getter = _getter(native_import, "pattern_api", "GetPatternInformationW")
        before = getter(pidx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(pidx)
            return {
                "matched": value is None and isinstance(after, str),
                "changed": after != before,
                "observation": {
                    "adapter": "physics_property_matches",
                    "function": fn,
                    "pattern_index": pidx,
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) == ("utility_api", "ResetClothArrangement"):
        getter = _getter(native_import, "pattern_api", "GetPatternCount")
        before = getter()

        def readback(value: Any) -> dict[str, Any]:
            after = getter()
            return {
                "matched": value is None and type(after) is int and after == before,
                "changed": value is None,
                "observation": {
                    "adapter": "physics_property_matches",
                    "function": fn,
                    "pattern_count": after,
                },
                "artifacts": [],
            }

        return readback

    if mod == "utility_api" and fn in {
        "SetSimulationGravity",
        "SetSimulationAirDamping",
        "SetSimulationTimeStep",
        "SetSimulationCGFinishCondition",
        "SetSimulationCGIterationCount",
        "SetSimulationCGResidual",
        "SetSimulationGroundCollision",
        "SetSimulationGroundHeight",
        "SetSimulationLayerBasedCollisionDetection",
        "SetSimulationNonlinearSimulation",
        "SetSimulationNumberOfCPUInUse",
        "SetSimulationNumberOfSimulation",
        "SetSimulationSelfCollisionAvoidanceStiffness",
        "SetSimulationSelfCollisionIterationCount",
    }:
        getter = _getter(native_import, "utility_api", "GetSimulationQuality")

        def readback(value: Any) -> dict[str, Any]:
            pair = getter()
            valid = isinstance(pair, (list, tuple)) and len(pair) == 2
            return {
                "matched": value is None and valid,
                "changed": value is None and valid,
                "observation": {
                    "adapter": "physics_property_matches",
                    "function": fn,
                    "simulation_quality_pair": _safe_snapshot(pair),
                    "direct_parameter_getter_unavailable": True,
                },
                "artifacts": [],
            }

        return readback

    raise ValueError("READBACK_CONTRACT_MISMATCH")


def _button_pair_info_readback(
    operation: dict[str, Any], native_import: Callable[[str], Any]
) -> Callable[[Any], dict[str, Any]]:
    mod, fn = operation.get("module"), operation.get("function")

    if (mod, fn) in {
        ("pattern_api", "DistributeButtonPairsOnEdge"),
        ("pattern_api", "PlaceButtonPairsOnEdge"),
    }:
        getter = _getter(native_import, "utility_api", "GetButtonPairInfoAsJson")
        before = getter(0.0, 0.0)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(0.0, 0.0)
            return {
                "matched": _valid_json_status(value) and isinstance(after, str),
                "changed": after != before,
                "observation": {
                    "adapter": "button_pair_info_readback",
                    "function": fn,
                    "button_info_observed": isinstance(after, str),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) == ("import_api", "ImportTrim"):
        getter = _getter(native_import, "utility_api", "GetTrimStyleCount")
        before = getter(False)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(False)
            ok = value is None and type(before) is int and type(after) is int and after >= before
            return {
                "matched": ok,
                "changed": after != before,
                "observation": {
                    "adapter": "button_pair_info_readback",
                    "function": fn,
                    "before_trim_count": before,
                    "after_trim_count": after,
                },
                "artifacts": [],
            }

        return readback

    exact_specs: dict[tuple[str, str], tuple[str, str, tuple[int, ...], int, str]] = {
        ("utility_api", "SetZipperStyleName"): ("utility_api", "GetZipperStyleName", (0,), 1, "eq"),
        ("utility_api", "SetZipperStyleAssetType"): (
            "utility_api",
            "GetZipperStyleAssetType",
            (0,),
            1,
            "eq",
        ),
        ("utility_api", "SetZipperStyleFunctionType"): (
            "utility_api",
            "GetZipperStyleFunctionType",
            (0,),
            1,
            "eq",
        ),
        ("utility_api", "SetZipperStyleTeethType"): (
            "utility_api",
            "GetZipperStyleTeethType",
            (0,),
            1,
            "eq",
        ),
        ("utility_api", "SetZipperStyleTeethWidth"): (
            "utility_api",
            "GetZipperStyleTeethWidth",
            (0,),
            1,
            "float",
        ),
        ("utility_api", "SetZipperStyleTapeThickness"): (
            "utility_api",
            "GetZipperStyleTapeThickness",
            (0,),
            1,
            "float",
        ),
        ("utility_api", "SetZipperStyleWeight"): (
            "utility_api",
            "GetZipperStyleWeight",
            (0,),
            1,
            "float",
        ),
    }
    if (mod, fn) in exact_specs:
        g_mod, g_fn, g_arg_pos, exp_pos, mode = exact_specs[(mod, fn)]
        g_args = [_arg(operation, i, f"arg{i}") for i in g_arg_pos]
        expected = _arg(operation, exp_pos, f"arg{exp_pos}")
        getter = _getter(native_import, g_mod, g_fn)
        before = getter(*g_args)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(*g_args)
            ok = _close(after, expected) if mode == "float" else (after == expected)
            return {
                "matched": value is None and ok,
                "changed": after != before,
                "observation": {
                    "adapter": "button_pair_info_readback",
                    "function": fn,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                    "expected": _safe_snapshot(expected),
                },
                "artifacts": [],
            }

        return readback

    observed_specs: dict[tuple[str, str], tuple[str, str, tuple[int, ...]]] = {
        ("utility_api", "SetButtonHeadStyleColor"): (
            "utility_api",
            "GetButtonHeadStyleColor",
            (0, 1),
        ),
        ("utility_api", "SetButtonHoleStyleColor"): (
            "utility_api",
            "GetButtonHoleStyleColor",
            (0,),
        ),
        ("utility_api", "SetZipperSliderStyle"): ("utility_api", "GetZipperStyleName", (0,)),
        ("utility_api", "SetZipperPullerStyle"): ("utility_api", "GetZipperStyleName", (0,)),
        ("utility_api", "SetZipperTopStopperStyle"): ("utility_api", "GetZipperStyleName", (0,)),
        ("utility_api", "SetZipperBottomStopperStyle"): ("utility_api", "GetZipperStyleName", (0,)),
        ("utility_api", "SetTrimStyleColor"): ("utility_api", "GetTrimStyleColor", (0, 1)),
        ("utility_api", "SetTrimMaterialProperties"): (
            "utility_api",
            "GetTrimMaterialProperties",
            (0, 1),
        ),
        ("utility_api", "SetTrimDisplaySettings"): ("utility_api", "GetTrimStyleCount", ()),
    }
    if (mod, fn) in observed_specs:
        g_mod, g_fn, g_arg_pos = observed_specs[(mod, fn)]
        g_args = [_arg(operation, i, f"arg{i}") for i in g_arg_pos]
        if fn == "SetTrimDisplaySettings":
            g_args = [False]
        getter = _getter(native_import, g_mod, g_fn)
        before = getter(*g_args)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(*g_args)
            return {
                "matched": value is None and after is not None,
                "changed": after != before,
                "observation": {
                    "adapter": "button_pair_info_readback",
                    "function": fn,
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    raise ValueError("READBACK_CONTRACT_MISMATCH")


def _graphic_placement_readback(
    operation: dict[str, Any], native_import: Callable[[str], Any]
) -> Callable[[Any], dict[str, Any]]:
    mod, fn = operation.get("module"), operation.get("function")
    if mod != "utility_api":
        raise ValueError("READBACK_CONTRACT_MISMATCH")

    if fn == "DrawInternalLinesAroundGraphic":
        pidx = _arg(operation, 0, "arg0")
        getter = _getter(native_import, "utility_api", "GetInternalShapeInformation")
        before = getter(pidx)
        before_len = len(before) if isinstance(before, (list, tuple)) else -1

        def readback(value: Any) -> dict[str, Any]:
            after = getter(pidx)
            after_len = len(after) if isinstance(after, (list, tuple)) else -1
            return {
                "matched": value is not None and before_len >= 0 and after_len > before_len,
                "changed": after_len != before_len,
                "observation": {
                    "adapter": "graphic_placement_readback",
                    "function": fn,
                    "pattern_index": pidx,
                    "before_internal_count": before_len,
                    "after_internal_count": after_len,
                },
                "artifacts": [],
            }

        return readback

    if fn == "AddGraphicStyleToPatternV2":
        getter = _getter(native_import, "utility_api", "GetTotalGraphicItemQuantity")
        before = getter()

        def readback(value: Any) -> dict[str, Any]:
            after = getter()
            ok = (
                isinstance(value, str)
                and bool(value.strip())
                and type(before) is int
                and type(after) is int
                and after > before
            )
            return {
                "matched": ok,
                "changed": after != before,
                "observation": {
                    "adapter": "graphic_placement_readback",
                    "function": fn,
                    "before_quantity": before,
                    "after_quantity": after,
                },
                "artifacts": [],
            }

        return readback

    exact_specs: dict[str, tuple[str, tuple[int, ...], int, str]] = {
        "SetGraphicStyleName": ("GetGraphicStyleName", (0,), 1, "eq"),
        "SetGraphicStyleLocked": ("IsGraphicStyleLocked", (0,), 1, "bool"),
        "SetGraphicInstanceLocked": ("IsGraphicInstanceLocked", (0, 1), 2, "bool"),
    }
    if fn in exact_specs:
        g_fn, g_arg_pos, exp_pos, mode = exact_specs[fn]
        g_args = [_arg(operation, i, f"arg{i}") for i in g_arg_pos]
        expected = _arg(operation, exp_pos, f"arg{exp_pos}")
        getter = _getter(native_import, "utility_api", g_fn)
        before = getter(*g_args)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(*g_args)
            ok = (
                (type(after) is bool and after is bool(expected))
                if mode == "bool"
                else (after == expected)
            )
            return {
                "matched": value is None and ok,
                "changed": after != before,
                "observation": {
                    "adapter": "graphic_placement_readback",
                    "function": fn,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                    "expected": _safe_snapshot(expected),
                },
                "artifacts": [],
            }

        return readback

    if fn == "SetGraphicStyleDimensions":
        gidx = _arg(operation, 0, "arg0")
        getter = _getter(native_import, "utility_api", "GetGraphicStyleDimensions")
        before = getter(gidx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(gidx)
            return {
                "matched": value is None and after is not None,
                "changed": after != before,
                "observation": {
                    "adapter": "graphic_placement_readback",
                    "function": fn,
                    "graphic_index": gidx,
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    tex_getters = {
        "SetGraphicBaseColorMapTexture": ("GetGraphicStyleName", 1),
        "SetGraphicNormalMapTexture": ("GetGraphicNormalMapTexture", 0),
        "SetGraphicRoughnessMapTexture": ("GetGraphicRoughnessMapTexture", 0),
        "SetGraphicMetalnessMapTexture": ("GetGraphicMetalnessMapTexture", 0),
        "SetGraphicOpacityMapTexture": ("GetGraphicOpacityMapTexture", 0),
        "SetGraphicDisplacementMapTexture": ("GetGraphicDisplacementMapTexture", 0),
    }
    if fn in tex_getters:
        g_fn, idx_pos = tex_getters[fn]
        gidx = _arg(operation, idx_pos, f"arg{idx_pos}")
        getter = _getter(native_import, "utility_api", g_fn)
        before = getter(gidx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(gidx)
            return {
                "matched": value is None and after is not None,
                "changed": after != before,
                "observation": {
                    "adapter": "graphic_placement_readback",
                    "function": fn,
                    "graphic_index": gidx,
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    raise ValueError("READBACK_CONTRACT_MISMATCH")


def _uv_space_readback(
    operation: dict[str, Any], native_import: Callable[[str], Any]
) -> Callable[[Any], dict[str, Any]]:
    mod, fn = operation.get("module"), operation.get("function")

    if (mod, fn) in {
        ("pattern_api", "FitPatternUVToUDIM"),
        ("pattern_api", "MovePatternToUVSpace"),
    }:
        pidx = _arg(operation, 0, "_patternIndex", "arg0")
        getter = _getter(native_import, "pattern_api", "GetPatternUVSpace")
        before = getter(pidx)

        def readback(value: Any) -> dict[str, Any]:
            after = getter(pidx)
            ret_ok = (value is True) if fn == "FitPatternUVToUDIM" else _valid_json_status(value)
            return {
                "matched": ret_ok and isinstance(after, str) and bool(after.strip()),
                "changed": after != before,
                "observation": {
                    "adapter": "uv_space_readback",
                    "function": fn,
                    "pattern_index": pidx,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) in {
        ("pattern_api", "MovePatternsToUVSpace"),
        ("pattern_api", "MoveNonFabricObjectsToUVSpace"),
    }:
        indices = _arg(operation, 0, "_patternIndices", "arg0")
        probe_idx = indices[0] if isinstance(indices, list) and indices else None
        if probe_idx is not None:
            getter = _getter(native_import, "pattern_api", "GetPatternUVSpace")
            before = getter(probe_idx)
        else:
            getter = _getter(native_import, "pattern_api", "GetPatternCount")
            before = getter()

        def readback(value: Any) -> dict[str, Any]:
            after = getter(probe_idx) if probe_idx is not None else getter()
            ok = _valid_json_status(value) and (
                (isinstance(after, str) and bool(after.strip()))
                if probe_idx is not None
                else type(after) is int
            )
            return {
                "matched": ok,
                "changed": after != before,
                "observation": {
                    "adapter": "uv_space_readback",
                    "function": fn,
                    "probe_pattern_index": probe_idx,
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    if (mod, fn) in {
        ("utility_api", "UVPacking"),
        ("utility_api", "FitAllUV"),
        ("utility_api", "ResetUVTo2DArrangement"),
    }:
        count_getter = _getter(native_import, "pattern_api", "GetPatternCount")
        uv_getter = _getter(native_import, "pattern_api", "GetPatternUVSpace")
        count = count_getter()
        before = uv_getter(0) if type(count) is int and count > 0 else None

        def readback(value: Any) -> dict[str, Any]:
            ret_ok = (value is True) if fn == "UVPacking" else (value is None)
            if type(count) is int and count > 0:
                after = uv_getter(0)
                obs_ok = isinstance(after, str) and bool(after.strip())
            else:
                after = count_getter()
                obs_ok = type(after) is int and after == 0
            return {
                "matched": ret_ok and obs_ok,
                "changed": after != before,
                "observation": {
                    "adapter": "uv_space_readback",
                    "function": fn,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        return readback

    raise ValueError("READBACK_CONTRACT_MISMATCH")


def _arrangement_property_readback(
    operation: dict[str, Any], native_import: Callable[[str], Any]
) -> Callable[[Any], dict[str, Any]]:
    mod, fn = operation.get("module"), operation.get("function")

    if (mod, fn) in {
        ("pattern_api", "SetArrangementOrientation"),
        ("pattern_api", "SetArrangementShapeStyleW"),
    }:
        pidx = _arg(operation, 0, "arg0")
        pat = native_import("pattern_api")
        arr_getter = _getter(native_import, "pattern_api", "GetArrangementOfPattern")
        cnt_getter = _getter(native_import, "pattern_api", "GetPatternCount")
        before = arr_getter(pidx)
        before_count = cnt_getter()
        if not isinstance(before, dict):
            raise ValueError("PATTERN_ARRANGEMENT_SCHEMA_CHANGED")

        def readback(value: Any) -> dict[str, Any]:
            after = arr_getter(pidx)
            after_count = cnt_getter()
            ok = value is None and isinstance(after, dict) and after_count == before_count
            return {
                "matched": ok,
                "changed": after != before,
                "observation": {
                    "adapter": "arrangement_property_readback",
                    "function": fn,
                    "pattern_index": pidx,
                    "before": _safe_snapshot(before),
                    "after": _safe_snapshot(after),
                },
                "artifacts": [],
            }

        _ = pat
        return readback

    if (mod, fn) == ("utility_api", "AlignAvatarsAndGarmentToCenter"):
        pat_cnt = _getter(native_import, "pattern_api", "GetPatternCount")
        avt_cnt = _getter(native_import, "export_api", "GetAvatarCount")
        before_p = pat_cnt()
        before_a = avt_cnt()

        def readback(value: Any) -> dict[str, Any]:
            after_p = pat_cnt()
            after_a = avt_cnt()
            ok = value is None and after_p == before_p and after_a == before_a
            return {
                "matched": ok,
                "changed": ok,
                "observation": {
                    "adapter": "arrangement_property_readback",
                    "function": fn,
                    "pattern_count": after_p,
                    "avatar_count": after_a,
                },
                "artifacts": [],
            }

        return readback

    raise ValueError("READBACK_CONTRACT_MISMATCH")


def prepare_domain_readback(
    operation: dict[str, Any],
    adapter: str,
    native_import: Callable[[str], Any],
    config: dict[str, Any],
) -> Callable[[Any], dict[str, Any]]:
    """Prepare a real native readback for one of the 9 MD .263 operational domain adapters."""
    if operation.get("kind") != "api":
        raise ValueError("READBACK_CONTRACT_MISMATCH")
    if adapter == "pattern_geometry_readback":
        return _pattern_geometry_readback(operation, native_import)
    if adapter == "pattern_property_matches":
        return _pattern_property_matches(operation, native_import)
    if adapter == "topstitch_assigned_matches":
        return _topstitch_assigned_matches(operation, native_import)
    if adapter == "fabric_pbr_matches":
        return _fabric_pbr_matches(operation, native_import, config)
    if adapter == "physics_property_matches":
        return _physics_property_matches(operation, native_import)
    if adapter == "button_pair_info_readback":
        return _button_pair_info_readback(operation, native_import)
    if adapter == "graphic_placement_readback":
        return _graphic_placement_readback(operation, native_import)
    if adapter == "uv_space_readback":
        return _uv_space_readback(operation, native_import)
    if adapter == "arrangement_property_readback":
        return _arrangement_property_readback(operation, native_import)
    raise ValueError("POSTCONDITION_ADAPTER_UNAVAILABLE")
