"""Verbatim MD 2026.1.263.59265 SDK bindings for WP-9: Mesh, UV/UDIM, Baking & Full Format I/O.

Every signature, option type field, and intentional SDK spelling quirk (including
``_roationAngleOptions`` in ``UVPacking``, ``bUseInifinteSeams``, and
``unifiedTextureBakeRelateive`` in ``ImportExportOption``) is pinned directly against
the observed MD ``2026.1.263.59265`` runtime manifest.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .contracts import runtime_fingerprint
from .sdk_binding_builder import OFFICIAL_RUNTIME_SOURCE, BindingSpec, build_verified_bindings
from .shared.codec import digest

_OVERLOAD_PREFIX_RE = re.compile(r"^\d+\.\s*")

WELD_TYPE_MEMBERS: tuple[str, ...] = (
    "DEFAULT_WELDED",
    "FULLY_UNWELDED",
    "FULLY_WELDED",
    "SELECTED_WELDED",
)

# Verified MD 2026.1.263.59265 ImportExportOption fields used for baking and format I/O.
# Note: bExportAnimation is absent on .263 and omitted; exact SDK typos bUseInifinteSeams
# and unifiedTextureBakeRelateive are preserved verbatim.
UV_IO_IMPORT_EXPORT_OPTION_FIELDS: dict[str, str] = {
    "ImportObjectType": "int",
    "axisX": "int",
    "axisY": "int",
    "axisZ": "int",
    "bAdd": "bool",
    "bAddArrangementPoints": "bool",
    "bAutoCreateFittingSuit": "bool",
    "bAutoTranslate": "bool",
    "bAvatarUnifiedUVCoordinates": "bool",
    "bClothUnifiedUVCoordinates": "bool",
    "bCreateClothCacheAnimation": "bool",
    "bCreateMetallicRoughnessMap": "bool",
    "bCreateUnifiedTexture": "bool",
    "bDiffuseColorCombined": "bool",
    "bEmbedded": "bool",
    "bExcludeAmbient": "bool",
    "bExportAvatar": "bool",
    "bExportFabric": "bool",
    "bExportGarment": "bool",
    "bExportLight": "bool",
    "bIncludeAvatarShape": "bool",
    "bIncludeHiddenObject": "bool",
    "bIncludeInnerShape": "bool",
    "bInvertX": "bool",
    "bInvertY": "bool",
    "bInvertZ": "bool",
    "bMetaData": "bool",
    "bMoveGarment": "bool",
    "bOpacityMap": "bool",
    "bSaveColorWays": "bool",
    "bSaveColorWaysSingleFile": "bool",
    "bSaveInZip": "bool",
    "bSingleObject": "bool",
    "bThin": "bool",
    "bTrace2DPatternsUVMap": "bool",
    "bUnifiedDiffuseMap": "bool",
    "bUnifiedDisplacementMap": "bool",
    "bUnifiedMetalnessMap": "bool",
    "bUnifiedNormalMap": "bool",
    "bUnifiedOpacityMap": "bool",
    "bUnifiedRoughnessMap": "bool",
    "bUnifiedUVCoordinates": "bool",
    "bUseInifinteSeams": "bool",
    "bUseSelectComponent": "bool",
    "scale": "float",
    "unifiedTextureBakeMargin": "float",
    "unifiedTextureBakeRelateive": "bool",
    "unifiedTextureFillSeamSize": "int",
    "unifiedTextureSize": "float",
    "weldType": "WELD_TYPE",
}

EXPORT_USD_OPTION_FIELDS: dict[str, str] = {
    "m_avatarPrimPath": "str",
    "m_bAssignAvatar": "bool",
    "m_bAssignGarment": "bool",
    "m_bAssignSceneNProp": "bool",
    "m_bExportSimulationData": "bool",
    "m_bExportStrandData": "bool",
    "m_garmentPrimPath": "str",
    "m_metersPerUnit": "float",
    "m_sceneNPropPrimPath": "str",
    "m_upAxis": "int",
}

IMPORT_ZPRJ_OPTION_FIELDS: dict[str, str] = {
    "bAppend": "bool",
    "bLoadAvatar": "bool",
    "bLoadCustomView": "bool",
    "bLoadDisplaySettings": "bool",
    "bLoadGarment": "bool",
    "bLoadRenderProperties": "bool",
    "bLoadSceneAndProps": "bool",
    "translationUnit": "int",
    "translationValueX": "float",
    "translationValueY": "float",
    "translationValueZ": "float",
}

# Verified verbatim MD 2026.1.263.59265 ImportAlembicOption fields.
# Note: exact SDK typo "boolAlignBottonToGround" (missing 'm') is preserved verbatim.
IMPORT_ALEMBIC_OPTION_FIELDS: dict[str, str] = {
    "aLoadType": "int",
    "aScale": "float",
    "aUnit": "int",
    "axisX": "int",
    "axisY": "int",
    "axisZ": "int",
    "bInvertX": "bool",
    "bInvertY": "bool",
    "bInvertZ": "bool",
    "boolAddArrangementPoints": "bool",
    "boolAlignBottonToGround": "bool",
    "boolAutoCreateFittingSuit": "bool",
    "boolMoveGarmentToStartPosition": "bool",
    "boolTrace2DPatternsFromUVMap": "bool",
    "loadObjectType": "int",
    "morphingFrameCount": "int",
    "translationValueX": "float",
    "translationValueY": "float",
    "translationValueZ": "float",
}

UV_MESH_IO_SPECS: tuple[BindingSpec, ...] = (
    # --- Mesh Topology, UV Packing / UDIM & Texture Baking ---
    BindingSpec(
        module="pattern_api",
        function="SetMeshTypeW",
        signature="SetMeshTypeW(arg0: int, arg1: str) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        preconditions=("target_resolved",),
        required_postconditions=("pattern_property_matches",),
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "choices": ["Triangle", "Quad"]},
        ),
        scope="switch pattern mesh topology between Triangle and Quad",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetMeshCountByType",
        signature="GetMeshCountByType(arg0: int) -> Dict[str, str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        scope="read pattern polygon counts by mesh type",
    ),
    # Exact MD 2026.1.263.59265 SDK spelling: "_roationAngleOptions" — never autocorrect!
    BindingSpec(
        module="utility_api",
        function="UVPacking",
        signature=(
            "UVPacking(_bAll: bool, _bFixScaleRatio: bool, _bAdvancedSearch: bool, "
            "_padding: float, _fidelity: int = 3, _roationAngleOptions: List[int] = [0]) -> bool"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("uv_space_readback",),
        validators=(
            {"argument": "_padding", "minimum": 0.0, "maximum": 0.5},
            {"argument": "_fidelity", "minimum": 1, "maximum": 5},
        ),
        scope="pack pattern UVs into UV space (exact SDK param _roationAngleOptions)",
    ),
    BindingSpec(
        module="utility_api",
        function="FitAllUV",
        signature="FitAllUV(arg0: int, arg1: int, arg2: bool, arg3: float) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("uv_space_readback",),
        validators=(
            {"argument": "arg0", "minimum": 0},
            {"argument": "arg1", "minimum": 0},
            {"argument": "arg3", "minimum": 0.0, "maximum": 0.5},
        ),
        scope="fit all pattern UVs to target tile grid with margin",
    ),
    BindingSpec(
        module="pattern_api",
        function="FitPatternUVToUDIM",
        signature=(
            "FitPatternUVToUDIM(_patternIndex: int, _udim: int, _fillRatio: float = 1.0) -> bool"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("uv_space_readback",),
        validators=(
            {"argument": "_patternIndex", "minimum": 0},
            {"argument": "_udim", "minimum": 1001, "maximum": 1999},
            {"argument": "_fillRatio", "minimum": 0.05, "maximum": 1.0},
        ),
        scope="fit a pattern piece UV island into a specific UDIM tile",
    ),
    BindingSpec(
        module="pattern_api",
        function="MovePatternToUVSpace",
        signature=(
            "MovePatternToUVSpace(_patternIndex: int, _uvTileX: int, _uvTileY: int, "
            "_offsetX: float = 0.0, _offsetY: float = 0.0, _bAllowRotation: bool = False, "
            "_scale: float = 1.0, _padding: float = 0.0) -> str"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="JsonSuccessPayload",
        required_postconditions=("uv_space_readback",),
        validators=(
            {"argument": "_patternIndex", "minimum": 0},
            {"argument": "_uvTileX", "minimum": 0, "maximum": 9},
            {"argument": "_uvTileY", "minimum": 0, "maximum": 99},
        ),
        scope="move a single pattern UV island to a target (tileX, tileY) space",
    ),
    BindingSpec(
        module="pattern_api",
        function="MovePatternsToUVSpace",
        signature=(
            "MovePatternsToUVSpace(_patternIndices: List[int], _uvTileX: int, _uvTileY: int, "
            "_offsetX: float = 0.0, _offsetY: float = 0.0, _bAllowRotation: bool = False, "
            "_scale: float = 1.0, _padding: float = 0.0) -> str"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="JsonSuccessPayload",
        required_postconditions=("uv_space_readback",),
        validators=(
            {"argument": "_patternIndices", "nonempty": True},
            {"argument": "_uvTileX", "minimum": 0, "maximum": 9},
            {"argument": "_uvTileY", "minimum": 0, "maximum": 99},
        ),
        scope="move a group of pattern UV islands into a target (tileX, tileY) space",
    ),
    BindingSpec(
        module="pattern_api",
        function="MoveNonFabricObjectsToUVSpace",
        signature=(
            "MoveNonFabricObjectsToUVSpace(_patternIndices: List[int], _uvTileX: int, "
            "_uvTileY: int, _offsetX: float = 0.0, _offsetY: float = 0.0, "
            "_bAllowRotation: bool = False, _scale: float = 1.0, _padding: float = 0.0, "
            "_componentTypes: List[str] = []) -> str"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="JsonSuccessPayload",
        required_postconditions=("uv_space_readback",),
        validators=(
            {"argument": "_uvTileX", "minimum": 0, "maximum": 9},
            {"argument": "_uvTileY", "minimum": 0, "maximum": 99},
        ),
        scope="move trims/buttons/zippers/topstitch UVs into a target (tileX, tileY) space",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternUVSpace",
        signature="GetPatternUVSpace(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        scope="read pattern UV tile and bounds JSON",
    ),
    BindingSpec(
        module="utility_api",
        function="ResetUVTo2DArrangement",
        signature="ResetUVTo2DArrangement() -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("uv_space_readback",),
        scope="reset all UV islands back to 2D pattern arrangement",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetBackUVExpansion",
        signature="SetBackUVExpansion(arg0: int, arg1: bool) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        validators=({"argument": "arg0", "minimum": 0},),
        scope="enable or disable back-face UV expansion for pattern",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetBackUVExpansion",
        signature="GetBackUVExpansion(arg0: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        scope="read back-face UV expansion flag",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetSideUVExpansion",
        signature="SetSideUVExpansion(arg0: int, arg1: bool) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        validators=({"argument": "arg0", "minimum": 0},),
        scope="enable or disable side-thickness UV expansion for pattern",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetSideUVExpansion",
        signature="GetSideUVExpansion(arg0: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0},),
        scope="read side-thickness UV expansion flag",
    ),
    BindingSpec(
        module="utility_api",
        function="BakeUVTextureW",
        signature=(
            "BakeUVTextureW(arg0: str, arg1: Marvelous::ImportExportOption, arg2: bool) "
            "-> List[str]"
        ),
        effects=("scene_read", "file_write"),
        return_rule="ArtifactSet",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        required_postconditions=("visual_artifact_written",),
        option_fields={"ImportExportOption": UV_IO_IMPORT_EXPORT_OPTION_FIELDS},
        enum_types={"WELD_TYPE": WELD_TYPE_MEMBERS},
        scope="bake unified PBR UV texture maps to disk",
    ),
    # --- Full Format I/O & Project State ---
    BindingSpec(
        module="export_api",
        function="ExportZPacW",
        signature="ExportZPacW(arg0: str) -> str",
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        required_postconditions=("artifact_presence",),
        scope="export garment-only .zpac package",
    ),
    BindingSpec(
        module="import_api",
        function="ImportZpac",
        signature="ImportZpac(arg0: str, arg1: Marvelous::ImportExportOption) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        option_fields={"ImportExportOption": UV_IO_IMPORT_EXPORT_OPTION_FIELDS},
        enum_types={"WELD_TYPE": WELD_TYPE_MEMBERS},
        invalidates_topology=True,
        scope="import .zpac garment package with explicit ImportExportOption",
    ),
    BindingSpec(
        module="import_api",
        function="ImportOBJW",
        signature="ImportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        option_fields={"ImportExportOption": UV_IO_IMPORT_EXPORT_OPTION_FIELDS},
        enum_types={"WELD_TYPE": WELD_TYPE_MEMBERS},
        invalidates_topology=True,
        scope="import OBJ mesh with explicit ImportExportOption",
    ),
    BindingSpec(
        module="import_api",
        function="ImportFBXW",
        signature="ImportFBXW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        option_fields={"ImportExportOption": UV_IO_IMPORT_EXPORT_OPTION_FIELDS},
        enum_types={"WELD_TYPE": WELD_TYPE_MEMBERS},
        invalidates_topology=True,
        scope="import FBX asset with explicit ImportExportOption",
    ),
    BindingSpec(
        module="import_api",
        function="ImportFileW",
        signature="ImportFileW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        option_fields={"ImportExportOption": UV_IO_IMPORT_EXPORT_OPTION_FIELDS},
        enum_types={"WELD_TYPE": WELD_TYPE_MEMBERS},
        invalidates_topology=True,
        scope="import generic file with explicit ImportExportOption",
    ),
    BindingSpec(
        module="export_api",
        function="ExportOBJW",
        signature="ExportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]",
        effects=("scene_read", "file_write"),
        return_rule="ArtifactSet",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        required_postconditions=("artifact_presence",),
        option_fields={"ImportExportOption": UV_IO_IMPORT_EXPORT_OPTION_FIELDS},
        enum_types={"WELD_TYPE": WELD_TYPE_MEMBERS},
        scope="export garment/avatar OBJ bundle with explicit ImportExportOption",
    ),
    BindingSpec(
        module="export_api",
        function="ExportFBXW",
        signature="ExportFBXW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]",
        effects=("scene_read", "file_write"),
        return_rule="ArtifactSet",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        required_postconditions=("artifact_presence",),
        option_fields={"ImportExportOption": UV_IO_IMPORT_EXPORT_OPTION_FIELDS},
        enum_types={"WELD_TYPE": WELD_TYPE_MEMBERS},
        scope="export garment/avatar FBX bundle with explicit ImportExportOption",
    ),
    BindingSpec(
        module="export_api",
        function="ExportUSDW",
        signature=(
            "ExportUSDW(arg0: str, arg1: Marvelous::ImportExportOption, "
            "arg2: Marvelous::ExportUSDOption) -> List[str]"
        ),
        effects=("scene_read", "file_write"),
        return_rule="ArtifactSet",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        required_postconditions=("artifact_presence",),
        option_fields={
            "ImportExportOption": UV_IO_IMPORT_EXPORT_OPTION_FIELDS,
            "ExportUSDOption": EXPORT_USD_OPTION_FIELDS,
        },
        enum_types={"WELD_TYPE": WELD_TYPE_MEMBERS},
        scope="export OpenUSD bundle with explicit ImportExportOption and ExportUSDOption",
    ),
    BindingSpec(
        module="export_api",
        function="ExportAlembicW",
        signature="ExportAlembicW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]",
        effects=("scene_read", "file_write"),
        return_rule="ArtifactSet",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        required_postconditions=("artifact_presence",),
        option_fields={"ImportExportOption": UV_IO_IMPORT_EXPORT_OPTION_FIELDS},
        enum_types={"WELD_TYPE": WELD_TYPE_MEMBERS},
        scope="export Alembic cache with explicit ImportExportOption",
    ),
    BindingSpec(
        module="export_api",
        function="ExportZPrjW",
        signature="ExportZPrjW(arg0: str, arg1: bool) -> str",
        effects=("scene_read", "scene_write", "file_write"),
        return_rule="NonEmptyPath",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        required_postconditions=("fresh_project_artifact",),
        scope="save full editable .zprj project file",
    ),
    BindingSpec(
        module="import_api",
        function="ImportAlembic",
        signature="ImportAlembic(arg0: str, arg1: Marvelous::ImportAlembicOption) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        validators=({"argument": "arg0", "nonempty": True},),
        option_fields={"ImportAlembicOption": IMPORT_ALEMBIC_OPTION_FIELDS},
        invalidates_topology=True,
        scope="import Alembic (.abc) geometry/animation archive with explicit ImportAlembicOption",
    ),
    BindingSpec(
        module="import_api",
        function="ImportZprjW",
        signature="ImportZprjW(arg0: str, arg1: Marvelous::ImportZPRJOption) -> bool",
        effects=("scene_read", "scene_write", "destructive"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        option_fields={"ImportZPRJOption": IMPORT_ZPRJ_OPTION_FIELDS},
        invalidates_topology=True,
        scope="open/restore .zprj project file with explicit ImportZPRJOption",
    ),
    BindingSpec(
        module="utility_api",
        function="CheckZPRJForUnsavedChanges",
        signature="CheckZPRJForUnsavedChanges() -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="check whether current project has unsaved changes",
    ),
    BindingSpec(
        module="utility_api",
        function="ValidateCLOFileW",
        signature="ValidateCLOFileW(arg0: str) -> Dict[str, str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        scope="validate a .zprj/.zpac/.avt CLO/MD file integrity",
    ),
    BindingSpec(
        module="utility_api",
        function="GetProjectFilePathW",
        signature="GetProjectFilePathW() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read active project file path",
    ),
    BindingSpec(
        module="utility_api",
        function="GetProjectNameW",
        signature="GetProjectNameW() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read active project display name",
    ),
    BindingSpec(
        module="utility_api",
        function="GetActiveWorkspaceFileNameW",
        signature="GetActiveWorkspaceFileNameW() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="read active workspace file name",
    ),
    BindingSpec(
        module="utility_api",
        function="NewProject",
        signature="NewProject() -> None",
        effects=("scene_read", "scene_write", "destructive"),
        return_rule="VoidReadback",
        preconditions=("project_new_semantics_explicit", "checkpoint_valid"),
        required_postconditions=("new_project_observed",),
        postcondition_adapter="new_project_observed",
        invalidates_topology=True,
        scope="reset active scene to a new empty project (requires checkpoint & readback)",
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


def uv_mesh_bindings(
    runtime: Mapping[str, Any],
    *,
    profile_id: str = "uv_mesh_io",
    strict_option_types: bool = False,
    source: str = OFFICIAL_RUNTIME_SOURCE,
) -> dict[str, dict[str, Any]]:
    """Build verified WP-9 mesh topology, UV/UDIM, baking, and format I/O bindings."""
    orig_fp = runtime_fingerprint(dict(runtime))
    if orig_fp is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    view = _runtime_with_stripped_overloads(runtime)
    bindings = build_verified_bindings(
        view,
        UV_MESH_IO_SPECS,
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
