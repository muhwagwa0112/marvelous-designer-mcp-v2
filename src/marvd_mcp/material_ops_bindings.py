"""Verbatim MD 2026.1.263.59265 SDK bindings for WP-5 (Fabrics, .zfab, PBR, Textures & Substance).

Note: ``fabric_api.ExportFabric`` and ``fabric_api.ExportFabricW`` are deliberately excluded
because exporting CLO-SET library fabrics triggers a blocking modal dialog (guarded by
``modal_hazards.py``); use ``ExportZFabW`` + ``fabric_physics`` instead.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .contracts import runtime_fingerprint
from .sdk_binding_builder import OFFICIAL_RUNTIME_SOURCE, BindingSpec, build_verified_bindings
from .shared.codec import digest

_OVERLOAD_PREFIX_RE = re.compile(r"^\d+\.\s+")

OBJECT_BROWSER_TYPE_ENUM: tuple[str, ...] = (
    "OB_TYPE_AVATAR",
    "OB_TYPE_BUTTON",
    "OB_TYPE_BUTTON_HOLE",
    "OB_TYPE_FABRIC",
    "OB_TYPE_GRADING",
    "OB_TYPE_GRAPHIC",
    "OB_TYPE_PATTERN",
    "OB_TYPE_POM",
    "OB_TYPE_PUCKERING",
    "OB_TYPE_TOPSTITCH",
    "OB_TYPE_TRIM",
    "OB_TYPE_ZIPPER",
)

MATERIAL_TARGET_COMPONENT_ENUM: tuple[str, ...] = (
    "COMPONENT_BACK",
    "COMPONENT_BUTTON",
    "COMPONENT_FRONT",
    "COMPONENT_NONE",
    "COMPONENT_SIDE",
    "COMPONENT_THREAD",
)

TEXTURE_MAP_TARGET_ENUM: tuple[str, ...] = (
    "TEXTURE_MAP_BASE_COLOR",
    "TEXTURE_MAP_DISPLACEMENT",
    "TEXTURE_MAP_METALNESS",
    "TEXTURE_MAP_NORMAL",
    "TEXTURE_MAP_OPACITY",
    "TEXTURE_MAP_ROUGHNESS",
)

TRANSFORM_OPTIONS_FIELDS: dict[str, str] = {
    "angle": "float",
    "aspectRatioFixed": "bool",
    "heightMm": "float",
    "heightPercent": "float",
    "posX": "float",
    "posY": "float",
    "widthMm": "float",
    "widthPercent": "float",
}

OBJECT_BROWSER_CONTEXT_FIELDS: dict[str, str] = {
    "bIncludePrints": "bool",
    "bIncludeUnusedObjects": "bool",
    "bShowAllColorways": "bool",
    "colorwayIndex": "int",
    "folderName": "str",
    "showAllColorways": "bool",
    "styleChipIndex": "int",
    "subItemIndex": "int",
    "targetPrint": "str",
    "type": "ObjectBrowserType",
}

PROPERTY_EDITOR_CONTEXT_FIELDS: dict[str, str] = {
    "mapType": "TextureMapTarget",
    "materialSide": "int",
}

MATERIAL_PROPERTY_OPTION_FIELDS: dict[str, dict[str, str]] = {
    "ObjectBrowserContextOptions": OBJECT_BROWSER_CONTEXT_FIELDS,
    "MaterialContextOptions": {
        "materialType": "int",
        "printType": "int",
        "targetComponent": "MaterialTargetComponent",
        "textureMappingType": "int",
    },
    "MaterialMapTransformationOptions": {
        "angle": "float",
        "aspect_ratio_on": "bool",
        "height_mm": "float",
        "height_percent": "float",
        "position_x_mm": "float",
        "position_y_mm": "float",
        "width_mm": "float",
        "width_percent": "float",
    },
    "MaterialBaseColorMapOptions": {
        "desaturate_enabled": "bool",
        "has_map": "bool",
        "image_path": "str",
        "recolor_enabled": "bool",
        "shadow_brightness": "float",
        "shadow_intensity": "float",
        "switch_enabled": "bool",
        "transformation": "MaterialMapTransformationOptions",
    },
    "MaterialBaseColorOptions": {
        "color_hex_or_name": "str",
        "map": "MaterialBaseColorMapOptions",
    },
    "MaterialNormalMapOptions": {
        "has_normal_map": "bool",
        "image_path": "str",
        "intensity": "float",
        "transformation": "MaterialMapTransformationOptions",
    },
    "MaterialRoughnessOptions": {
        "has_map": "bool",
        "image_path": "str",
        "invert": "bool",
        "map_intensity": "int",
        "type": "int",
    },
    "MaterialMetalnessMapOptions": {
        "has_map": "bool",
        "image_path": "str",
        "transformation": "MaterialMapTransformationOptions",
    },
    "MaterialReflectionOptions": {
        "metalness": "float",
        "metalness_map": "MaterialMetalnessMapOptions",
        "reflection_intensity": "float",
        "roughness": "MaterialRoughnessOptions",
    },
    "MaterialOpacityMapOptions": {
        "has_map": "bool",
        "image_path": "str",
        "mode": "int",
        "transformation": "MaterialMapTransformationOptions",
    },
    "MaterialOpacityOptions": {
        "map": "MaterialOpacityMapOptions",
        "opacity_value": "float",
    },
    "MaterialDisplacementMapOptions": {
        "amount_mm": "float",
        "clipping_mm": "float",
        "has_displacement_map": "bool",
        "image_path": "str",
        "keep_continuity": "bool",
        "particle_distance_mm": "float",
        "shift_mm": "float",
    },
    "MaterialFaceOptions": {
        "base_color": "MaterialBaseColorOptions",
        "displacement_map": "MaterialDisplacementMapOptions",
        "normal_map": "MaterialNormalMapOptions",
        "opacity": "MaterialOpacityOptions",
        "reflection": "MaterialReflectionOptions",
        "texture_mapping": "int",
        "type": "int",
    },
    "MaterialPropertyOptions": {
        "back": "MaterialFaceOptions",
        "contextOptions": "MaterialContextOptions",
        "front": "MaterialFaceOptions",
        "material_type": "int",
        "physical_preset": "str",
        "physical_thickness_mm": "float",
        "physical_type": "int",
        "side": "MaterialFaceOptions",
    },
}

MATERIAL_PROPERTY_ENUM_TYPES: dict[str, tuple[str, ...]] = {
    "ObjectBrowserType": OBJECT_BROWSER_TYPE_ENUM,
    "MaterialTargetComponent": MATERIAL_TARGET_COMPONENT_ENUM,
}

TEXTURE_TRANSFORM_OPTION_FIELDS: dict[str, dict[str, str]] = {
    "ObjectBrowserContextOptions": OBJECT_BROWSER_CONTEXT_FIELDS,
    "PropertyEditorContextOptions": PROPERTY_EDITOR_CONTEXT_FIELDS,
    "TransformOptions": TRANSFORM_OPTIONS_FIELDS,
}

TEXTURE_TRANSFORM_ENUM_TYPES: dict[str, tuple[str, ...]] = {
    "ObjectBrowserType": OBJECT_BROWSER_TYPE_ENUM,
    "TextureMapTarget": TEXTURE_MAP_TARGET_ENUM,
}


def _nonneg(arg: str) -> dict[str, Any]:
    return {"argument": arg, "minimum": 0}


def _unit_float(arg: str) -> dict[str, Any]:
    return {"argument": arg, "minimum": 0.0, "maximum": 1.0}


def _face_arg(arg: str) -> dict[str, Any]:
    return {"argument": arg, "minimum": 0, "maximum": 2}


def _nonempty(arg: str) -> dict[str, Any]:
    return {"argument": arg, "nonempty": True}


MATERIAL_OPS_SPECS: tuple[BindingSpec, ...] = (
    # --- Fabric catalog & pattern assignment ---
    BindingSpec(
        module="fabric_api",
        function="AddFabricW",
        signature="AddFabricW(arg0: str) -> int",
        effects=("scene_read", "scene_write"),
        return_rule="NonNegativeIndex",
        required_postconditions=("fabric_catalog_delta",),
        postcondition_adapter="fabric_catalog_delta",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        validators=(_nonempty("arg0"),),
        scope="Add a .zfab/.sbsar fabric file to the fabric catalog",
    ),
    BindingSpec(
        module="fabric_api",
        function="DeleteFabric",
        signature="DeleteFabric(arg0: int) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("fabric_catalog_delta",),
        postcondition_adapter="fabric_catalog_delta",
        validators=(_nonneg("arg0"),),
        scope="Delete a fabric entry from the fabric catalog by index",
    ),
    BindingSpec(
        module="fabric_api",
        function="ReplaceFabric",
        signature="ReplaceFabric(arg0: int, arg1: str) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("fabric_catalog_delta",),
        postcondition_adapter="fabric_catalog_delta",
        paths=({"position": 1, "name": "arg1", "direction": "input"},),
        validators=(_nonneg("arg0"), _nonempty("arg1")),
        scope="Replace an existing fabric slot with a .zfab file",
    ),
    BindingSpec(
        module="fabric_api",
        function="ExportZFabW",
        signature="ExportZFabW(arg0: str, arg1: int) -> str",
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        validators=(_nonempty("arg0"), _nonneg("arg1")),
        scope=(
            "Export a fabric slot to a .zfab archive "
            "(non-blocking safe alternative to ExportFabric)"
        ),
    ),
    BindingSpec(
        module="fabric_api",
        function="AssignFabricToPattern",
        signature="AssignFabricToPattern(arg0: int, arg1: int, arg2: int) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(
            _nonneg("arg0"),
            _nonneg("arg1"),
            {"argument": "arg2", "choices": [1, 2, 3]},
        ),
        scope=(
            "Assign fabric index to pattern index with assignOption "
            "(1=current, 2=unlinked, 3=linked)"
        ),
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceFabricIndex",
        signature="SetPatternPieceFabricIndex(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Assign fabric index directly on a pattern piece",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternPieceFabricIndex",
        signature="GetPatternPieceFabricIndex(arg0: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read assigned fabric index from pattern_api",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetFabricIndexForPattern",
        signature="GetFabricIndexForPattern(arg0: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read assigned fabric index for a pattern piece from fabric_api",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetFabricCount",
        signature="GetFabricCount(_bCurrentColorway: bool = True) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read fabric count in current or all colorways",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetFabricIndexW",
        signature="GetFabricIndexW(arg0: str) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonempty("arg0"),),
        scope="Resolve fabric index from Unicode name",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetFabricNameW",
        signature="GetFabricNameW(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read Unicode fabric name by index",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetFabricNameW",
        signature="SetFabricNameW(arg0: int, arg1: str) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _nonempty("arg1")),
        scope="Rename a fabric by index",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetFabricInfoW",
        signature="GetFabricInfoW(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read fabric summary info string",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetFabricInformationW",
        signature="GetFabricInformationW(arg0: int) -> Dict[str, str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read structured fabric metadata dictionary",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetFabricInformationW",
        signature="SetFabricInformationW(arg0: int, arg1: Dict[str, str]) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"),),
        scope="Update structured fabric metadata dictionary",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetFabricLength",
        signature="GetFabricLength(arg0: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read consumed fabric length",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetFabricStyleNameList",
        signature="GetFabricStyleNameList() -> List[str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="List all fabric style names in the scene",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetCurrentFabricIndex",
        signature="GetCurrentFabricIndex() -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read currently active fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetCurrentFabricIndex",
        signature="SetCurrentFabricIndex(arg0: int) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"),),
        scope="Select active fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetPrimaryFabric",
        signature="GetPrimaryFabric() -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read primary fabric index",
    ),
    # --- PBR color, material type & front/back/side flags ---
    BindingSpec(
        module="fabric_api",
        function="SetFabricPBRMaterialBaseColor",
        capability_suffix="rgba",
        signature=(
            "SetFabricPBRMaterialBaseColor(arg0: int, arg1: int, arg2: float, arg3: float, "
            "arg4: float, arg5: float) -> bool"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(
            _nonneg("arg0"),
            _face_arg("arg1"),
            _unit_float("arg2"),
            _unit_float("arg3"),
            _unit_float("arg4"),
            _unit_float("arg5"),
        ),
        scope="Set fabric PBR base color using normalized RGBA floats in [0.0, 1.0]",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetFabricPBRMaterialBaseColor",
        capability_suffix="hex",
        signature="SetFabricPBRMaterialBaseColor(arg0: int, arg1: int, arg2: str) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1"), _nonempty("arg2")),
        scope="Set fabric PBR base color using hex string or color name",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetFabricPBRMaterialBaseColor",
        signature=(
            "GetFabricPBRMaterialBaseColor(arg0: int, arg1: int) -> "
            "Tuple[float, float, float, float]"
        ),
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read fabric PBR base color as normalized (r, g, b, a) tuple",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetMaterialType",
        signature="SetMaterialType(arg0: int, arg1: int, arg2: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1"), _nonneg("arg2")),
        scope="Set fabric material shader type (Matte, Shiny, Silk, Velvet, Leather, Metal, etc.)",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetMaterialType",
        signature="GetMaterialType(arg0: int, arg1: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read fabric material shader type",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetUseSameColorAsFront",
        signature="SetUseSameColorAsFront(arg0: int, arg1: int, arg2: bool) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Toggle whether back/side face inherits front base color",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetUseSameColorAsFront",
        signature="GetUseSameColorAsFront(arg0: int, arg1: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read whether back/side face inherits front base color",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetUseSameMaterialAsFront",
        signature="SetUseSameMaterialAsFront(arg0: int, arg1: int, arg2: bool) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Toggle whether back/side face inherits front material",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetUseSameMaterialAsFront",
        signature="GetUseSameMaterialAsFront(arg0: int, arg1: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read whether back/side face inherits front material",
    ),
    # --- PBR texture maps & intensities ---
    BindingSpec(
        module="fabric_api",
        function="SetBaseTextureMapImageGivenFilePathW",
        signature="SetBaseTextureMapImageGivenFilePathW(arg0: str, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        validators=(_nonempty("arg0"), _nonneg("arg1")),
        scope="Assign base/diffuse color texture map image to explicit fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetBaseTextureMapImageFilePathW",
        signature="GetBaseTextureMapImageFilePathW(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read base/diffuse texture map file path for explicit fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetNormalMapImageGivenFilePathW",
        signature="SetNormalMapImageGivenFilePathW(arg0: str, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        validators=(_nonempty("arg0"), _nonneg("arg1")),
        scope="Assign normal map image to explicit fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetNormalMapImageFilePathW",
        signature="GetNormalMapImageFilePathW(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read normal map image file path for explicit fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetNormalMapIntensity",
        signature="SetNormalMapIntensity(arg0: int, arg1: int, arg2: float) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Set fabric normal map intensity",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetNormalMapIntensity",
        signature="GetNormalMapIntensity(arg0: int, arg1: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read fabric normal map intensity",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetRoughnessMapImageGivenFilePathW",
        signature="SetRoughnessMapImageGivenFilePathW(arg0: str, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        validators=(_nonempty("arg0"), _nonneg("arg1")),
        scope="Assign roughness map image to explicit fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetRoughnessMapImageFilePathW",
        signature="GetRoughnessMapImageFilePathW(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read roughness map image file path for explicit fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetRoughnessType",
        signature="SetRoughnessType(arg0: int, arg1: int, arg2: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1"), _nonneg("arg2")),
        scope="Set fabric roughness mode (intensity vs map)",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetRoughnessType",
        signature="GetRoughnessType(arg0: int, arg1: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read fabric roughness mode",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetRoughnessValueIntensity",
        signature="SetRoughnessValueIntensity(arg0: int, arg1: int, arg2: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(
            _nonneg("arg0"),
            _face_arg("arg1"),
            {"argument": "arg2", "minimum": 0, "maximum": 100},
        ),
        scope="Set scalar roughness intensity (0..100)",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetRoughnessValueIntensity",
        signature="GetRoughnessValueIntensity(arg0: int, arg1: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read scalar roughness intensity",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetRoughnessValueMapIntensity",
        signature="SetRoughnessValueMapIntensity(arg0: int, arg1: int, arg2: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(
            _nonneg("arg0"),
            _face_arg("arg1"),
            {"argument": "arg2", "minimum": 0, "maximum": 100},
        ),
        scope="Set roughness map intensity (0..100)",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetRoughnessValueMapIntensity",
        signature="GetRoughnessValueMapIntensity(arg0: int, arg1: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read roughness map intensity",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetRoughnessValueMapInvert",
        signature="SetRoughnessValueMapInvert(arg0: int, arg1: int, arg2: bool) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Toggle inversion of fabric roughness map",
    ),
    BindingSpec(
        module="fabric_api",
        function="IsRoughnessValueMapInvert",
        signature="IsRoughnessValueMapInvert(arg0: int, arg1: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read whether fabric roughness map is inverted",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetReflectionIntensity",
        signature="SetReflectionIntensity(arg0: int, arg1: int, arg2: float) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1"), {"argument": "arg2", "minimum": 0.0}),
        scope="Set fabric specular reflection intensity",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetReflectionIntensity",
        signature="GetReflectionIntensity(arg0: int, arg1: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read fabric specular reflection intensity",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetReflectionRoughness",
        signature="SetReflectionRoughness(arg0: int, arg1: int, arg2: float) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1"), {"argument": "arg2", "minimum": 0.0}),
        scope="Set fabric reflection roughness scalar",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetReflectionRoughness",
        signature="GetReflectionRoughness(arg0: int, arg1: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read fabric reflection roughness scalar",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetMetalness",
        signature="SetMetalness(arg0: int, arg1: int, arg2: float) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1"), _unit_float("arg2")),
        scope="Set fabric metalness scalar in [0.0, 1.0]",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetMetalness",
        signature="GetMetalness(arg0: int, arg1: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read fabric metalness scalar",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetMetalnessMapImageGivenFilePathW",
        signature="SetMetalnessMapImageGivenFilePathW(arg0: str, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        validators=(_nonempty("arg0"), _nonneg("arg1")),
        scope="Assign metalness map image to explicit fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetMetalnessMapImageFilePathW",
        signature="GetMetalnessMapImageFilePathW(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read metalness map image file path for explicit fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetOpacityIntensity",
        signature="SetOpacityIntensity(arg0: int, arg1: int, arg2: float) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1"), _unit_float("arg2")),
        scope="Set fabric opacity scalar in [0.0, 1.0]",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetOpacityIntensity",
        signature="GetOpacityIntensity(arg0: int, arg1: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Read fabric opacity scalar",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetOpacityMapImageGivenFilePathW",
        signature="SetOpacityMapImageGivenFilePathW(arg0: str, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        validators=(_nonempty("arg0"), _nonneg("arg1")),
        scope="Assign opacity map image to explicit fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetOpacityMapImageFilePathW",
        signature="GetOpacityMapImageFilePathW(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read opacity map image file path for explicit fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetDisplacementMapImageGivenFilePathW",
        signature="SetDisplacementMapImageGivenFilePathW(arg0: str, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        validators=(_nonempty("arg0"), _nonneg("arg1")),
        scope="Assign displacement map image to explicit fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetDisplacementMapImageFilePathW",
        signature="GetDisplacementMapImageFilePathW(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read displacement map image file path for explicit fabric index",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetPBRMaterialDisplacementMap",
        signature="SetPBRMaterialDisplacementMap(arg0: int, arg1: str) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        paths=({"position": 1, "name": "arg1", "direction": "input"},),
        validators=(_nonneg("arg0"), _nonempty("arg1")),
        scope="Assign PBR displacement map by fabric index and image path",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetPBRMaterialDisplacementMapValue",
        signature=(
            "SetPBRMaterialDisplacementMapValue(arg0: int, arg1: float, arg2: float, "
            "arg3: float, arg4: float, arg5: bool) -> bool"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), {"argument": "arg4", "minimum": 0.0}),
        scope="Set displacement amount, shift, clipping, particle distance, and continuity",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetPBRMaterialDisplacementMapValue",
        signature=(
            "GetPBRMaterialDisplacementMapValue(arg0: int) -> "
            "Tuple[float, float, float, float, bool]"
        ),
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read displacement amount, shift, clipping, particle distance, and continuity",
    ),
    # --- Auto-generate & delete fabric PBR maps ---
    BindingSpec(
        module="fabric_api",
        function="AutoGenerateFabricNormalMap",
        signature="AutoGenerateFabricNormalMap(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Auto-generate normal map from fabric base texture",
    ),
    BindingSpec(
        module="fabric_api",
        function="AutoGenerateFabricRoughnessMap",
        signature="AutoGenerateFabricRoughnessMap(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Auto-generate roughness map from fabric base texture",
    ),
    BindingSpec(
        module="fabric_api",
        function="AutoGenerateFabricOpacityMap",
        signature="AutoGenerateFabricOpacityMap(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Auto-generate opacity map from fabric base texture",
    ),
    BindingSpec(
        module="fabric_api",
        function="AutoGenerateFabricDisplacementMap",
        signature="AutoGenerateFabricDisplacementMap(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Auto-generate displacement map from fabric base texture",
    ),
    BindingSpec(
        module="fabric_api",
        function="DeleteFabricNormalMap",
        signature="DeleteFabricNormalMap(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Remove normal map from fabric face",
    ),
    BindingSpec(
        module="fabric_api",
        function="DeleteFabricRoughnessMap",
        signature="DeleteFabricRoughnessMap(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Remove roughness map from fabric face",
    ),
    BindingSpec(
        module="fabric_api",
        function="DeleteFabricOpacityMap",
        signature="DeleteFabricOpacityMap(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Remove opacity map from fabric face",
    ),
    BindingSpec(
        module="fabric_api",
        function="DeleteFabricDisplacementMap",
        signature="DeleteFabricDisplacementMap(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1")),
        scope="Remove displacement map from fabric face",
    ),
    # --- Texture mapping, AOP, .zfab packaging, Substance & MaterialProperties ---
    BindingSpec(
        module="fabric_api",
        function="SetTextureMapping",
        signature="SetTextureMapping(arg0: int, arg1: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Set fabric texture mapping mode (Repeat vs Unified)",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetFabricTextureMappingType",
        signature="GetFabricTextureMappingType(arg0: int) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"),),
        scope="Read fabric texture mapping mode",
    ),
    BindingSpec(
        module="fabric_api",
        function="AddTextureToPatterns",
        signature=(
            "AddTextureToPatterns(_imageFilePath: str, _colorwayIndex: int, _fabricIndex: int, "
            "_styleChipIndex: int, _aopMode: int = 0, _materialSide: int = 0) -> str"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="JsonSuccessPayload",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        paths=({"position": 0, "name": "_imageFilePath", "direction": "input"},),
        validators=(
            _nonempty("_imageFilePath"),
            _nonneg("_colorwayIndex"),
            _nonneg("_fabricIndex"),
            _nonneg("_styleChipIndex"),
            _nonneg("_aopMode"),
            _face_arg("_materialSide"),
        ),
        scope="Apply all-over-print (AOP) texture image onto patterns for a fabric",
    ),
    BindingSpec(
        module="fabric_api",
        function="TransformAOPOnFabric",
        signature=(
            "TransformAOPOnFabric(_aopMode: int, _colorwayIndex: int, _fabricIndex: int, "
            "_styleChipIndex: int, _transformOptions: Marvelous::TransformOptions, "
            "_materialSide: int = 0) -> str"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="JsonSuccessPayload",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(
            _nonneg("_aopMode"),
            _nonneg("_colorwayIndex"),
            _nonneg("_fabricIndex"),
            _nonneg("_styleChipIndex"),
            _face_arg("_materialSide"),
        ),
        option_fields={"TransformOptions": TRANSFORM_OPTIONS_FIELDS},
        scope="Transform AOP texture scale, offset, and rotation on a fabric",
    ),
    BindingSpec(
        module="fabric_api",
        function="CreateZfabFromTextures",
        signature=(
            "CreateZfabFromTextures(arg0: str, arg1: str, arg2: str, arg3: str, "
            "arg4: str, arg5: str, arg6: str) -> bool"
        ),
        effects=("scene_read", "file_write"),
        return_rule="BooleanSuccess",
        paths=({"position": 0, "name": "arg0", "direction": "output"},),
        validators=(_nonempty("arg0"),),
        scope=(
            "Package (output_zfab, base, normal, displacement, opacity, roughness, metalness) "
            "into a .zfab archive"
        ),
    ),
    BindingSpec(
        module="fabric_api",
        function="CombineZfab",
        signature="CombineZfab(arg0: str, arg1: str, arg2: str) -> None",
        effects=("scene_read", "file_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        paths=(
            {"position": 0, "name": "arg0", "direction": "output"},
            {"position": 1, "name": "arg1", "direction": "input"},
            {"position": 2, "name": "arg2", "direction": "input"},
        ),
        validators=(_nonempty("arg0"), _nonempty("arg1"), _nonempty("arg2")),
        scope="Combine base and target .zfab archives into an output .zfab",
    ),
    BindingSpec(
        module="fabric_api",
        function="ImportSubstanceFileW",
        signature="ImportSubstanceFileW(arg0: int, arg1: str) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        paths=({"position": 1, "name": "arg1", "direction": "input"},),
        validators=(_nonneg("arg0"), _nonempty("arg1")),
        scope="Import a Substance .sbsar material onto a fabric slot",
    ),
    BindingSpec(
        module="fabric_api",
        function="ImportSubstanceFileAsFaceTypeW",
        signature="ImportSubstanceFileAsFaceTypeW(arg0: int, arg1: str, arg2: str) -> bool",
        effects=("scene_read", "scene_write"),
        return_rule="BooleanSuccess",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        paths=({"position": 1, "name": "arg1", "direction": "input"},),
        validators=(_nonneg("arg0"), _nonempty("arg1"), _nonempty("arg2")),
        scope="Import a Substance .sbsar material onto an explicit fabric face type",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetSubstancePreset",
        signature="SetSubstancePreset(arg0: int, arg1: int, arg2: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1"), _nonneg("arg2")),
        scope="Select preset index on a Substance fabric",
    ),
    BindingSpec(
        module="fabric_api",
        function="SetSubstanceResolution",
        signature="SetSubstanceResolution(arg0: int, arg1: int, arg2: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _face_arg("arg1"), _nonneg("arg2")),
        scope="Set output texture resolution index on a Substance fabric",
    ),
    BindingSpec(
        module="utility_api",
        function="GetMaterialProperties",
        signature=(
            "GetMaterialProperties(arg0: int, arg1: int, "
            "arg2: Marvelous::ObjectBrowserContextOptions, "
            "arg3: Marvelous::MaterialPropertyOptions) -> Marvelous::MaterialPropertyOptions"
        ),
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        option_fields=MATERIAL_PROPERTY_OPTION_FIELDS,
        enum_types=MATERIAL_PROPERTY_ENUM_TYPES,
        scope="Read full nested MaterialPropertyOptions for an object browser material",
    ),
    BindingSpec(
        module="utility_api",
        function="SetMaterialProperties",
        signature=(
            "SetMaterialProperties(arg0: int, arg1: int, "
            "arg2: Marvelous::ObjectBrowserContextOptions, "
            "arg3: Marvelous::MaterialPropertyOptions, "
            "arg4: Marvelous::MaterialPropertyOptions) -> str"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="JsonSuccessPayload",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        option_fields=MATERIAL_PROPERTY_OPTION_FIELDS,
        enum_types=MATERIAL_PROPERTY_ENUM_TYPES,
        scope="Apply nested MaterialPropertyOptions delta to an object browser material",
    ),
    BindingSpec(
        module="utility_api",
        function="GetMaterialTextureTransformations",
        signature=(
            "GetMaterialTextureTransformations(arg0: int, arg1: int, "
            "arg2: Marvelous::ObjectBrowserContextOptions, "
            "arg3: Marvelous::PropertyEditorContextOptions) -> Marvelous::TransformOptions"
        ),
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        option_fields=TEXTURE_TRANSFORM_OPTION_FIELDS,
        enum_types=TEXTURE_TRANSFORM_ENUM_TYPES,
        scope="Read material texture transformation options",
    ),
    BindingSpec(
        module="utility_api",
        function="SetMaterialTextureTransformations",
        signature=(
            "SetMaterialTextureTransformations(arg0: int, arg1: int, "
            "arg2: Marvelous::ObjectBrowserContextOptions, "
            "arg3: Marvelous::PropertyEditorContextOptions, "
            "arg4: Marvelous::TransformOptions) -> None"
        ),
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        option_fields=TEXTURE_TRANSFORM_OPTION_FIELDS,
        enum_types=TEXTURE_TRANSFORM_ENUM_TYPES,
        scope="Update material texture scale, offset, and rotation via TransformOptions",
    ),
    BindingSpec(
        module="utility_api",
        function="IsReadableImageFormatW",
        signature="IsReadableImageFormatW(arg0: str) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonempty("arg0"),),
        scope="Verify whether MD can read an image texture file format",
    ),
    BindingSpec(
        module="utility_api",
        function="GetMaterialPropertiesAsJson",
        signature=(
            "GetMaterialPropertiesAsJson(arg0: int, arg1: int, "
            "arg2: Marvelous::ObjectBrowserContextOptions, "
            "arg3: Marvelous::MaterialPropertyOptions) -> str"
        ),
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        option_fields=MATERIAL_PROPERTY_OPTION_FIELDS,
        enum_types=MATERIAL_PROPERTY_ENUM_TYPES,
        scope="Read full nested MaterialPropertyOptions serialized as JSON string",
    ),
    BindingSpec(
        module="utility_api",
        function="GetObjectBrowserContext",
        signature="GetObjectBrowserContext() -> Marvelous::ObjectBrowserContextOptions",
        effects=("scene_read",),
        return_rule="GetterValue",
        option_fields={"ObjectBrowserContextOptions": OBJECT_BROWSER_CONTEXT_FIELDS},
        enum_types={"ObjectBrowserType": OBJECT_BROWSER_TYPE_ENUM},
        scope="Read active Object Browser context options",
    ),
    BindingSpec(
        module="utility_api",
        function="GetObjectBrowserItems",
        signature="GetObjectBrowserItems(arg0: Marvelous::ObjectBrowserContextOptions) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        option_fields={"ObjectBrowserContextOptions": OBJECT_BROWSER_CONTEXT_FIELDS},
        enum_types={"ObjectBrowserType": OBJECT_BROWSER_TYPE_ENUM},
        scope="List Object Browser items matching context options as JSON string",
    ),
    BindingSpec(
        module="utility_api",
        function="SetObjectBrowserContext",
        signature="SetObjectBrowserContext(arg0: Marvelous::ObjectBrowserContextOptions) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        option_fields={"ObjectBrowserContextOptions": OBJECT_BROWSER_CONTEXT_FIELDS},
        enum_types={"ObjectBrowserType": OBJECT_BROWSER_TYPE_ENUM},
        scope="Set active Object Browser context options",
    ),
    BindingSpec(
        module="utility_api",
        function="SetBaseTextureMapImageDesaturation",
        signature="SetBaseTextureMapImageDesaturation(arg0: int, arg1: int, arg2: bool) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"), _nonneg("arg1")),
        scope="Enable or disable base texture map desaturation for a fabric material",
    ),
    BindingSpec(
        module="utility_api",
        function="GetNormalBlendingMethod",
        signature="GetNormalBlendingMethod() -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read active normal map blending method index",
    ),
    BindingSpec(
        module="utility_api",
        function="SetNormalBlendingMethod",
        signature="SetNormalBlendingMethod(arg0: int) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonneg("arg0"),),
        scope="Set normal map blending method index",
    ),
    BindingSpec(
        module="pattern_api",
        function="ExportObjectBrowserMaterialsList",
        signature="ExportObjectBrowserMaterialsList() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read list of material names used in the garment from Object Browser",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetFirstFabricTextureNameW",
        signature="GetFirstFabricTextureNameW() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read main texture image file name of the first fabric in Object Browser",
    ),
    BindingSpec(
        module="fabric_api",
        function="GetAPIMetaDataFromFileW",
        signature="GetAPIMetaDataFromFileW(arg0: str) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        paths=({"position": 0, "name": "arg0", "direction": "input"},),
        validators=(_nonempty("arg0"),),
        scope="Read API metadata JSON string from a fabric file on disk (Unicode)",
    ),
    BindingSpec(
        module="utility_api",
        function="GetMetaDataForCurrentGarmentW",
        signature="GetMetaDataForCurrentGarmentW() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read metadata JSON string attached to the active garment (Unicode)",
    ),
    BindingSpec(
        module="utility_api",
        function="SetMetaDataForCurrentGarment",
        signature="SetMetaDataForCurrentGarment(arg0: str) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonempty("arg0"),),
        scope="Overwrite metadata JSON string on the active garment",
    ),
    BindingSpec(
        module="utility_api",
        function="ChangeMetaDataValueForCurrentGarment",
        signature="ChangeMetaDataValueForCurrentGarment(arg0: str, arg1: str) -> None",
        effects=("scene_read", "scene_write"),
        return_rule="VoidReadback",
        required_postconditions=("fabric_pbr_matches",),
        postcondition_adapter="fabric_pbr_matches",
        validators=(_nonempty("arg0"),),
        scope="Update a single metadata key/value entry on the active garment",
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


def material_ops_bindings(
    runtime: dict[str, Any],
    *,
    profile_id: str = "material_ops",
    strict_option_types: bool = False,
) -> dict[str, dict[str, Any]]:
    """Build verified WP-5 fabric catalog, PBR material, texture & Substance bindings."""
    original_fp = runtime_fingerprint(dict(runtime))
    if original_fp is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    normalized, stripped = _strip_overload_prefixes(runtime)
    bindings = build_verified_bindings(
        normalized,
        MATERIAL_OPS_SPECS,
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
