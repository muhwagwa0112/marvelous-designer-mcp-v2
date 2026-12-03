"""Verbatim MD 2026.1.263.59265 SDK bindings for WP-8: Avatar, Pose, Measurements & Arrangement.

Every signature, option type field, and intentional SDK spelling quirk (including
``SetAvatarTexureMap`` and ``GetAvatarTexureMap``) is pinned directly against the
observed MD ``2026.1.263.59265`` runtime manifest.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .contracts import runtime_fingerprint
from .sdk_binding_builder import OFFICIAL_RUNTIME_SOURCE, BindingSpec, build_verified_bindings
from .shared.codec import digest

_OVERLOAD_PREFIX_RE = re.compile(r"^\d+\.\s*")

# Verified subset of ImportExportOption fields observed on MD 2026.1.263.59265
# (note: bExportAnimation is absent on .263 and intentionally excluded; exact SDK
# spellings bUseInifinteSeams and unifiedTextureBakeRelateive are preserved verbatim).
AVATAR_IMPORT_EXPORT_OPTION_FIELDS: dict[str, str] = {
    "ImportObjectType": "int",
    "axisX": "int",
    "axisY": "int",
    "axisZ": "int",
    "bAdd": "bool",
    "bAddArrangementPoints": "bool",
    "bAutoCreateFittingSuit": "bool",
    "bAutoTranslate": "bool",
    "bCreateAvatarBlendShapeAnimation": "bool",
    "bCreateAvatarCacheAnimation": "bool",
    "bCreateAvatarJointAnimation": "bool",
    "bCreateClothCacheAnimation": "bool",
    "bExportAvatar": "bool",
    "bExportFabric": "bool",
    "bExportGarment": "bool",
    "bIncludeAvatarShape": "bool",
    "bIncludeHiddenObject": "bool",
    "bIncludeInnerShape": "bool",
    "bInvertX": "bool",
    "bInvertY": "bool",
    "bInvertZ": "bool",
    "bMoveGarment": "bool",
    "bSaveInZip": "bool",
    "bSingleObject": "bool",
    "bSizeAndPoseFromAvatar": "bool",
    "bThin": "bool",
    "scale": "float",
    "translationValueX": "float",
    "translationValueY": "float",
    "translationValueZ": "float",
}

CLO_AVATAR_MEASUREMENT_FIELDS: dict[str, str] = {
    "basicLength": "float",
    "measurementName": "str",
    "measurementType": "str",
    "surfaceLength": "float",
    "unit": "str",
    "value": "float",
}

AVATAR_ARRANGE_SPECS: tuple[BindingSpec, ...] = (
    # --- Avatar & Pose Lifecycle ---
    BindingSpec(
        module="import_api",
        function="ImportAvatar",
        signature="ImportAvatar(arg0: str, arg1: Marvelous::ImportExportOption) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        required_postconditions=("avatar_count_delta",),
        option_fields={"ImportExportOption": AVATAR_IMPORT_EXPORT_OPTION_FIELDS},
        invalidates_topology=False,
        scope="import avatar file with explicit ImportExportOption",
    ),
    BindingSpec(
        module="export_api",
        function="ExportAVTW",
        signature="ExportAVTW(arg0: str) -> str",
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        required_postconditions=("artifact_presence",),
        scope="export active avatar as .avt file",
    ),
    BindingSpec(
        module="import_api",
        function="ImportPoseW",
        signature="ImportPoseW(arg0: str, arg1: bool, arg2: bool) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        scope="import avatar pose (.pos) with explicit apply flags",
    ),
    BindingSpec(
        module="import_api",
        function="ImportPoseW",
        signature="ImportPoseW(arg0: str) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        scope="import avatar pose (.pos) via 1-arg overload",
        capability_suffix="simple",
    ),
    BindingSpec(
        module="export_api",
        function="ExportPoseW",
        signature="ExportPoseW(arg0: str) -> str",
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        required_postconditions=("artifact_presence",),
        scope="export current avatar pose to .pos file",
    ),
    BindingSpec(
        module="utility_api",
        function="DeleteAvatar",
        signature="DeleteAvatar(arg0: List[int]) -> bool",
        effects=("scene_read", "scene_write", "destructive"),
        return_rule="BooleanSuccess",
        required_postconditions=("avatar_count_delta",),
        validators=({"argument": "arg0", "nonempty": True},),
        invalidates_topology=True,
        scope="delete avatars by index list",
    ),
    BindingSpec(
        module="export_api",
        function="GetAvatarCount",
        signature="GetAvatarCount() -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read count of loaded avatars",
    ),
    BindingSpec(
        module="export_api",
        function="GetAvatarNameListW",
        signature="GetAvatarNameListW() -> List[str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read Unicode list of loaded avatar names",
    ),
    BindingSpec(
        module="export_api",
        function="GetAvatarGenderList",
        signature="GetAvatarGenderList() -> List[int]",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read avatar gender code list",
    ),
    BindingSpec(
        module="utility_api",
        function="GetAvatarProperties",
        signature="GetAvatarProperties(arg0: int) -> Dict[str, str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        scope="read avatar properties dictionary",
    ),
    BindingSpec(
        module="utility_api",
        function="SetAvatarProperties",
        signature="SetAvatarProperties(arg0: int, arg1: Dict[str, str]) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        validators=({"argument": "arg0", "minimum": 0},),
        scope="update avatar properties dictionary",
    ),
    BindingSpec(
        module="utility_api",
        function="SetShowHideAvatar",
        signature="SetShowHideAvatar(arg0: bool, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        validators=({"argument": "arg1", "minimum": 0},),
        scope="show or hide an indexed avatar",
    ),
    BindingSpec(
        module="utility_api",
        function="SetShowHideAvatar",
        signature="SetShowHideAvatar(arg0: bool) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        scope="show or hide all avatars",
        capability_suffix="all",
    ),
    BindingSpec(
        module="utility_api",
        function="IsShowAvatar",
        signature="IsShowAvatar(arg0: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        scope="read visibility state of indexed avatar",
    ),
    BindingSpec(
        module="utility_api",
        function="SetAvatarActivation",
        signature="SetAvatarActivation(arg0: str, arg1: bool) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        validators=({"argument": "arg0", "nonempty": True},),
        scope="activate or deactivate avatar collision/simulation by name",
    ),
    BindingSpec(
        module="utility_api",
        function="SetAvatarSmooth",
        signature="SetAvatarSmooth(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0, "maximum": 4},
        ),
        scope="set avatar subdivision smoothing level",
    ),
    BindingSpec(
        module="utility_api",
        function="GetAvatarSubdivisionLevel",
        signature="GetAvatarSubdivisionLevel(arg0: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        scope="read avatar subdivision level",
    ),
    BindingSpec(
        module="utility_api",
        function="SetAvatarSoftBodyStiffness",
        signature="SetAvatarSoftBodyStiffness(arg0: int, arg1: float) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0.0},
        ),
        scope="set avatar soft-body stiffness",
    ),
    BindingSpec(
        module="utility_api",
        function="GetAvatarSoftBodyStiffness",
        signature="GetAvatarSoftBodyStiffness(arg0: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        scope="read avatar soft-body stiffness",
    ),
    BindingSpec(
        module="utility_api",
        function="SetAvatarMeshTexture",
        signature="SetAvatarMeshTexture(arg0: str, arg1: int, arg2: str) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        validators=(
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg2", "nonempty": True},
        ),
        scope="assign texture map to a named avatar mesh",
    ),
    # Exact MD 2026.1.263.59265 SDK spelling: "Texure" (missing 't') — never autocorrect!
    BindingSpec(
        module="utility_api",
        function="SetAvatarTexureMap",
        signature="SetAvatarTexureMap(arg0: str, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        required_postconditions=("pattern_property_matches",),
        validators=({"argument": "arg1", "minimum": 0},),
        scope="set avatar texture map by index (exact SDK spelling SetAvatarTexureMap)",
    ),
    BindingSpec(
        module="utility_api",
        function="GetAvatarTexureMap",
        signature="GetAvatarTexureMap(arg0: int) -> List[str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        scope="read avatar texture map list by index (exact SDK spelling GetAvatarTexureMap)",
    ),
    BindingSpec(
        module="utility_api",
        function="SetAvatarOpacityMapByIndex",
        signature="SetAvatarOpacityMapByIndex(arg0: str, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        required_postconditions=("pattern_property_matches",),
        validators=({"argument": "arg1", "minimum": 0},),
        scope="set avatar opacity map by index",
    ),
    BindingSpec(
        module="utility_api",
        function="GetAvatarOpacityMaps",
        signature="GetAvatarOpacityMaps() -> List[str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read avatar opacity maps list",
    ),
    BindingSpec(
        module="utility_api",
        function="AlignAvatarsAndGarmentToCenter",
        signature="AlignAvatarsAndGarmentToCenter() -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("arrangement_property_readback",),
        postcondition_adapter="arrangement_property_readback",
        scope="align loaded avatars and garment to scene origin",
    ),
    BindingSpec(
        module="utility_api",
        function="AutoHang",
        signature=(
            "AutoHang(arg0: str, arg1: str, arg2: int, arg3: Marvelous::ImportExportOption) -> bool"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=(
            {"position": 0, "name": "arg0", "direction": "input"},
            {"position": 1, "name": "arg1", "direction": "input"},
        ),
        option_fields={"ImportExportOption": AVATAR_IMPORT_EXPORT_OPTION_FIELDS},
        validators=({"argument": "arg2", "minimum": 0},),
        scope="automatically hang garment on hanger/avatar fixture",
    ),
    # --- Avatar Measurements & Pattern-to-Avatar Measure Attachment ---
    BindingSpec(
        module="utility_api",
        function="GetAvatarMeasurements",
        signature="GetAvatarMeasurements(arg0: int) -> List[Marvelous::CloApiAvatarMeasurement]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        option_fields={"CloApiAvatarMeasurement": CLO_AVATAR_MEASUREMENT_FIELDS},
        scope="read avatar body measurement DTOs",
    ),
    BindingSpec(
        module="import_api",
        function="ImportAvatarMeasurement",
        signature=(
            "ImportAvatarMeasurement(arg0: str, arg1: str, "
            "arg2: Marvelous::ImportExportOption) -> bool"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=(
            {"position": 0, "name": "arg0", "direction": "input"},
            {"position": 1, "name": "arg1", "direction": "input"},
        ),
        option_fields={"ImportExportOption": AVATAR_IMPORT_EXPORT_OPTION_FIELDS},
        scope="import avatar with body measurement file",
    ),
    BindingSpec(
        module="import_api",
        function="ImportMeasurement",
        signature="ImportMeasurement(arg0: str) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        scope="import .avs/.avm measurement file onto active avatar",
    ),
    BindingSpec(
        module="pattern_api",
        function="AttachPatternToAvatarMeasure",
        signature="AttachPatternToAvatarMeasure(arg0: int, arg1: int, arg2: str) -> str",
        effects=("scene_read", "scene_write"),
        return_rule="JsonSuccessPayload",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg2", "nonempty": True},
        ),
        scope="attach pattern edge to named avatar measurement",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternEdgeToAvatarMeasure",
        signature=(
            "SetPatternEdgeToAvatarMeasure(arg0: int, arg1: int, arg2: str, arg3: bool) -> bool"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg2", "nonempty": True},
        ),
        scope="bind pattern edge to avatar measurement with reverse flag",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetAllPatternToAvatarMeasures",
        signature="GetAllPatternToAvatarMeasures() -> List[Tuple[str, str]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="list all pattern-to-avatar measurement bindings",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternsAttachedToAvatarMeasures",
        signature="GetPatternsAttachedToAvatarMeasures() -> List[Dict[str, str]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="list patterns attached to avatar measurements",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternOnBodyDetails",
        signature="GetPatternOnBodyDetails() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read pattern-on-body placement details JSON",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternEdgeToAvatarMeasureAttachment",
        signature="GetPatternEdgeToAvatarMeasureAttachment(arg0: int, arg1: str) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "nonempty": True},
        ),
        scope="read pattern-edge to avatar-measure attachment JSON for a pattern and measure",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternToAvatarMeasureByAvatar",
        signature="GetPatternToAvatarMeasureByAvatar(arg0: int) -> List[Tuple[str, str]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        scope="list pattern-to-avatar measurement bindings for an avatar index",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternToAvatarMeasureByMeasures",
        signature="GetPatternToAvatarMeasureByMeasures(arg0: List[str]) -> List[Tuple[str, str]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "nonempty": True},),
        scope="list pattern-to-avatar measurement bindings filtered by measure names",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternToAvatarMeasureByPatterns",
        signature="GetPatternToAvatarMeasureByPatterns(arg0: List[str]) -> List[Tuple[str, str]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "nonempty": True},),
        scope="list pattern-to-avatar measurement bindings filtered by pattern names",
    ),
    # --- 3D Arrangement Plates & Positioning ---
    BindingSpec(
        module="pattern_api",
        function="GetArrangementList",
        signature="GetArrangementList() -> List[Dict[str, str]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read avatar arrangement point catalog",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetArrangementOfPattern",
        signature="GetArrangementOfPattern(arg0: int) -> Dict[str, str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        scope="read active 3D arrangement metadata for pattern index",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetArrangement",
        signature="SetArrangement(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        preconditions=("target_resolved", "arrangement_point_observed"),
        required_postconditions=("arrangement_selection_observed",),
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0, "maximum": 16383},
        ),
        scope="assign pattern to avatar arrangement plate index",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetArrangementPosition",
        signature="SetArrangementPosition(arg0: int, arg1: int, arg2: int, arg3: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        preconditions=("target_resolved",),
        required_postconditions=("arrangement_position_matches",),
        validators=({"argument": "arg0", "minimum": 0},),
        scope="set pattern 3D arrangement offset (x, y, z)",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetArrangementOrientation",
        signature="SetArrangementOrientation(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        preconditions=("target_resolved",),
        required_postconditions=("arrangement_property_readback",),
        postcondition_adapter="arrangement_property_readback",
        validators=({"argument": "arg0", "minimum": 0},),
        scope="set pattern 3D arrangement orientation angle",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetArrangementShapeStyleW",
        signature="SetArrangementShapeStyleW(arg0: int, arg1: str) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        preconditions=("target_resolved",),
        required_postconditions=("arrangement_property_readback",),
        postcondition_adapter="arrangement_property_readback",
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "choices": ["Flat", "Curved"]},
        ),
        scope="set pattern 3D arrangement shape style ('Flat' or 'Curved')",
    ),
)


def _runtime_with_stripped_overloads(runtime: Mapping[str, Any]) -> dict[str, Any]:
    """Return a shallow lookup view where pybind11 numbered overloads also appear unnumbered."""
    modules = runtime.get("modules")
    if not isinstance(modules, Mapping):
        return dict(runtime)
    normalized_modules: dict[str, Any] = {}
    for mod_name, mod_entry in modules.items():
        if not isinstance(mod_entry, Mapping):
            normalized_modules[mod_name] = mod_entry
            continue
        funcs = []
        for fn in mod_entry.get("functions") or []:
            if not isinstance(fn, Mapping):
                funcs.append(fn)
                continue
            raw_sigs = [str(s) for s in (fn.get("signatures") or [])]
            expanded: list[str] = []
            for sig in raw_sigs:
                if sig not in expanded:
                    expanded.append(sig)
                cleaned = _OVERLOAD_PREFIX_RE.sub("", sig)
                if cleaned and cleaned not in expanded:
                    expanded.append(cleaned)
            funcs.append({**fn, "signatures": expanded})
        normalized_modules[mod_name] = {**mod_entry, "functions": funcs}
    return {**runtime, "modules": normalized_modules}


def avatar_arrange_bindings(
    runtime: Mapping[str, Any],
    *,
    profile_id: str = "avatar_arrange",
    strict_option_types: bool = False,
    source: str = OFFICIAL_RUNTIME_SOURCE,
) -> dict[str, dict[str, Any]]:
    """Build verified WP-8 avatar, pose, measurement, and arrangement bindings for ``runtime``."""
    orig_fp = runtime_fingerprint(dict(runtime))
    if orig_fp is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    view = _runtime_with_stripped_overloads(runtime)
    bindings = build_verified_bindings(
        view,
        AVATAR_ARRANGE_SPECS,
        profile_id=profile_id,
        source=source,
        strict_option_types=strict_option_types,
    )
    for record in bindings.values():
        if record["runtime_fingerprint"] != orig_fp:
            record.pop("contract_sha256", None)
            record["runtime_fingerprint"] = orig_fp
            record["contract_sha256"] = digest(record)
    return bindings
