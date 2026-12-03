"""Bounded v2 wire serialization for observed ApiTypes public DTO fields.

The field lists below come from the v2 runtime option_types inventory. They are
not derived from an object's name or from walking an arbitrary returned object.
Unknown native values retain the legacy opaque $type/$repr representation.
"""

from __future__ import annotations

import importlib
import math
from types import GetSetDescriptorType, MemberDescriptorType
from typing import Any

DTO_FIELDS = {
    "AttachFileInfo": ("fileName", "filePath"),
    "ButtonPairPlacementOption": (
        "buttonAngleDegree",
        "buttonHeadStyleIndex",
        "buttonholeAngleDegree",
        "buttonholeHeight",
        "buttonholeStyleIndex",
        "buttonholeWidth",
        "edgeOrigin",
    ),
    "CleanedPathResult": (
        "detected_type",
        "http_safe_filename",
        "isolated_filename",
        "universal_clean_path",
        "windows_long_path_variant",
        "windows_native_path",
    ),
    "CloApiAvatarMeasurement": (
        "basicLength",
        "measurementName",
        "measurementType",
        "surfaceLength",
        "unit",
        "value",
    ),
    "CloApiGraphicDimensions": ("width", "height"),
    "CloApiGraphicPlacementPoints": ("center", "corners", "edgeCenters"),
    "CloApiGraphicPosition": ("x", "y"),
    "CloApiInternalShape": ("name", "lines", "intersections"),
    "CloApiIntersectionPoint": ("coordinate", "lineANumber", "lineBNumber"),
    "CloApiLine": ("lineNumber", "start", "end"),
    "CloApiPoint": ("x", "y"),
    "CloApiRestRequest": ("attachements", "formData", "header", "method", "payload", "url"),
    "CloApiRestResponse": ("buffer", "header", "responseCode"),
    "CloApiRgb": ("R", "G", "B"),
    "CloApiRgba": ("R", "G", "B", "A"),
    "CloGroundData": ("avg_pos", "b", "g", "index", "r", "y"),
    "ExportComponentSelection": (
        "avatar",
        "avatarList",
        "button",
        "buttonHole",
        "buttonHoleList",
        "buttonList",
        "graphic",
        "graphicList",
        "pattern",
        "patternList",
        "piping",
        "puckering",
        "topstitch",
        "trim",
        "trimList",
        "zipper",
        "zipperList",
    ),
    "ExportDxfOption": (
        "m_ExportBBType",
        "m_ExportDXFFormatType",
        "m_RotateAngle",
        "m_bCheckedConvertCtoS",
        "m_bDuplicateNotch",
        "m_bExportSelectedPatterns",
        "m_bExportWithoutBaselines",
        "m_bExportWithoutGrading",
        "m_bMetric",
        "m_bOptimizeCurvePoints",
        "m_fScale",
    ),
    "ExportTechpackOption": (
        "m_AuthenticationKeyForAPI",
        "m_ExportType",
        "m_ShowBaseLineFor3DCapturePerColorway",
        "m_bCaptureHighResolutionFrontThumbnail",
        "m_bCaptureItemThumbnail",
        "m_bCapturePatternLayoutThumbnail",
        "m_bCapturePatternLayoutThumbnailForCloset2DPatternWindow",
        "m_bCapturePatternLayoutThumbnailWithFabricMark",
        "m_bCapturePatternLayoutThumbnailWithTrimMark",
        "m_bCaptureSceneThumbnailWithAvatar",
        "m_bCaptureSceneThumbnailWithMark",
        "m_bCaptureSceneThumbnailWithoutAvatar",
        "m_bCaptureTurntableThumbnail",
        "m_bExportTextures",
        "m_bSaveZpac",
        "m_bSaveZprj",
        "m_bShowModalProgressBar",
        "m_bUseAverageColor",
        "m_bUseCustomImageAsThumbnail",
    ),
    "ExportUSDOption": (
        "m_avatarPrimPath",
        "m_bAssignAvatar",
        "m_bAssignGarment",
        "m_bAssignSceneNProp",
        "m_bExportSimulationData",
        "m_bExportStrandData",
        "m_garmentPrimPath",
        "m_metersPerUnit",
        "m_sceneNPropPrimPath",
        "m_upAxis",
    ),
    "ImportAlembicOption": (
        "aLoadType",
        "aScale",
        "aUnit",
        "axisX",
        "axisY",
        "axisZ",
        "bInvertX",
        "bInvertY",
        "bInvertZ",
        "boolAddArrangementPoints",
        "boolAlignBottonToGround",
        "boolAutoCreateFittingSuit",
        "boolMoveGarmentToStartPosition",
        "boolTrace2DPatternsFromUVMap",
        "loadObjectType",
        "morphingFrameCount",
        "translationValueX",
        "translationValueY",
        "translationValueZ",
    ),
    "ImportDxfOption": (
        "m_Angle",
        "m_Scale",
        "m_SwapCuttingLineAndSewingLine",
        "m_bAppend",
        "m_bAutoDistribute",
        "m_bAutoScale",
        "m_bAutoTraceAsInternalLines",
        "m_bConvertToSeamAllowance",
        "m_bImportAllDrawCurvePoint",
        "m_bImportNotchTo",
        "m_bImportPatternAnnotation",
        "m_bIncludeNotchs",
        "m_bOptimizeAllCurvePoints",
        "m_bRemoveNonGradingPoints",
        "m_eNotchImportPlacement",
    ),
    "ImportZPRJOption": (
        "bAppend",
        "bLoadAvatar",
        "bLoadCustomView",
        "bLoadDisplaySettings",
        "bLoadGarment",
        "bLoadRenderProperties",
        "bLoadSceneAndProps",
        "translationUnit",
        "translationValueX",
        "translationValueY",
        "translationValueZ",
    ),
    "MaterialBaseColorMapOptions": (
        "desaturate_enabled",
        "has_map",
        "image_path",
        "recolor_enabled",
        "shadow_brightness",
        "shadow_intensity",
        "switch_enabled",
        "transformation",
    ),
    "MaterialBaseColorOptions": ("color_hex_or_name", "map"),
    "MaterialContextOptions": (
        "materialType",
        "printType",
        "targetComponent",
        "textureMappingType",
    ),
    "MaterialDisplacementMapOptions": (
        "amount_mm",
        "clipping_mm",
        "has_displacement_map",
        "image_path",
        "keep_continuity",
        "particle_distance_mm",
        "shift_mm",
    ),
    "MaterialFaceOptions": (
        "base_color",
        "displacement_map",
        "normal_map",
        "opacity",
        "reflection",
        "texture_mapping",
        "type",
    ),
    "MaterialMapTransformationOptions": (
        "angle",
        "aspect_ratio_on",
        "height_mm",
        "height_percent",
        "position_x_mm",
        "position_y_mm",
        "width_mm",
        "width_percent",
    ),
    "MaterialMetalnessMapOptions": ("has_map", "image_path", "transformation"),
    "MaterialNormalMapOptions": ("has_normal_map", "image_path", "intensity", "transformation"),
    "MaterialOpacityMapOptions": ("has_map", "image_path", "mode", "transformation"),
    "MaterialOpacityOptions": ("map", "opacity_value"),
    "MaterialPropertyOptions": (
        "back",
        "contextOptions",
        "front",
        "material_type",
        "physical_preset",
        "physical_thickness_mm",
        "physical_type",
        "side",
    ),
    "MaterialReflectionOptions": (
        "metalness",
        "metalness_map",
        "reflection_intensity",
        "roughness",
    ),
    "MaterialRoughnessOptions": ("has_map", "image_path", "invert", "map_intensity", "type"),
    "MimeData": ("mimeNmae", "mimeType", "mimeValue"),
    "ObjRegisterOptions": (
        "addToObjectBrowser",
        "axisX",
        "axisY",
        "axisZ",
        "invertX",
        "invertY",
        "invertZ",
        "objFilePath",
        "objectType",
        "pullerMeshNames",
        "pullerPositionX",
        "pullerPositionY",
        "pullerPositionZ",
        "scaleUnit",
        "scaleValue",
        "secondObjFilePath",
        "sliderMeshNames",
        "teethSpace",
    ),
    "ObjectBrowserContextOptions": (
        "bIncludePrints",
        "bIncludeUnusedObjects",
        "bShowAllColorways",
        "colorwayIndex",
        "folderName",
        "showAllColorways",
        "styleChipIndex",
        "subItemIndex",
        "targetPrint",
        "type",
    ),
    "ObjectBrowserResult": ("message", "objectUid", "success"),
    "PatternSnapShotColorwayOption": ("ColorwayOption", "m_customSelectColorwayIndexes"),
    "PatternSnapShotImageOption": (
        "FabricTextureOpacity",
        "ShowFabricTexture",
        "ShowGraphicTexture",
        "ShowPatternTexture",
    ),
    "PatternSnapShotInformationOption": (
        "ButtonHoleType",
        "GradingSizeNameType",
        "GrainLineType",
        "LineLengthType",
        "Measurement2DType",
        "NestInformationType",
        "PatternAnnotationType",
        "PatternNameType",
        "SeamTapingType",
        "ShowButtonHole",
        "ShowGradingSizeName",
        "ShowGrainLine",
        "ShowLineLength",
        "ShowMeasurement2D",
        "ShowNestInformation",
        "ShowPatternAnnotation",
        "ShowPatternName",
        "ShowSeamTaping",
    ),
    "PatternSnapShotLineOption": (
        "BaselineColor",
        "BaselineType",
        "GraphicOutlineColor",
        "GraphicOutlineType",
        "InternalLineColor",
        "InternalLineType",
        "NotchColor",
        "NotchType",
        "PatternOutLineType",
        "PatternOutlineColor",
        "ReferenceLineColor",
        "ReferenceLineType",
        "SeamAllowanceColor",
        "SeamAllowanceType",
        "ShowBaseline",
        "ShowGraphicOutline",
        "ShowInternalLine",
        "ShowNotch",
        "ShowPatternOutline",
        "ShowReferenceLine",
        "ShowSeamAllowance",
        "ShowSymmetricInstanceLine",
        "SymmetricInstanceLineColor",
        "SymmetricInstanceLineType",
    ),
    "PatternSnapShotSizeOption": (
        "m_height",
        "m_orientation",
        "m_paperPreset",
        "m_resolution",
        "m_unit",
        "m_width",
    ),
    "PropertyEditorContextOptions": ("mapType", "materialSide"),
    "RenderImageVideoOptions": (
        "m_AnimationFPS",
        "m_ColorHex",
        "m_Colorway",
        "m_FileName",
        "m_FilePath",
        "m_FrameDuration",
        "m_Height",
        "m_ImageCount",
        "m_ImageFormat",
        "m_ImageSize",
        "m_ImageVideo",
        "m_Orientation",
        "m_Region",
        "m_Resolution",
        "m_RotationAngle",
        "m_RotationAxis",
        "m_RotationAxisX",
        "m_RotationAxisZ",
        "m_RotationDirection",
        "m_Texture",
        "m_TotalDuration",
        "m_Unit",
        "m_VideoFormat",
        "m_ViewPoint",
        "m_Width",
        "m_bAnimSaveGIF",
        "m_bAnimationSaveVideo",
        "m_bBackgroundCrop",
        "m_bMaintainRatio",
        "m_bPanaromicColorways",
        "m_bPanaromicCustomView",
        "m_bSaveGIF",
        "m_bSaveHtml",
        "m_bTransparency",
        "m_bTurnTableSaveVideo",
    ),
    "RenderPropertyOptions": (
        "m_BurnValue",
        "m_ColorMappingType",
        "m_ImageFilterSize",
        "m_LightQuality",
        "m_MaterialQuality",
        "m_MaxRenderTime",
        "m_NoiseThreshold",
        "m_RenderEngineType",
        "m_SeamPuckeringIntensity",
        "m_bCPUSupporting",
        "m_bKnitWearFrustumCulling",
        "m_bKnitWearLOD",
        "m_bLinearWorkFlow",
        "m_bLowGPUPriority",
    ),
    "TransformOptions": (
        "angle",
        "aspectRatioFixed",
        "heightMm",
        "heightPercent",
        "posX",
        "posY",
        "widthMm",
        "widthPercent",
    ),
    "VideoExportOption": ("endFrame", "fps", "height", "startFrame", "width"),
    "WindControllerOptions": (
        "bWindActive",
        "decay",
        "frequency",
        "rotationX",
        "rotationY",
        "rotationZ",
        "strength",
        "turbulence",
        "windType",
        "x",
        "y",
        "z",
    ),
}

MAX_DEPTH = 8
MAX_ITEMS = 100_000
MAX_SCALAR_BYTES = 4 * 1024 * 1024
# At most 617 decimal digits, below Python's minimum configurable digit limit.
MAX_INTEGER_BITS = 2048
_SCALAR_TYPES = (type(None), bool, int, float, str)
_DATA_DESCRIPTORS = (property, GetSetDescriptorType, MemberDescriptorType)


def public_data_fields(cls: type) -> tuple[str, ...]:
    """Inspect class metadata only; never construct an instance or read getters."""
    members: dict[str, Any] = {}
    for base in reversed(type.__getattribute__(cls, "__mro__")):
        members.update(type.__getattribute__(base, "__dict__"))
    return tuple(
        sorted(
            name
            for name, descriptor in members.items()
            if name.isidentifier()
            and not name.startswith("_")
            and (
                isinstance(descriptor, _DATA_DESCRIPTORS)
                or type(descriptor) in (bool, int, float, str)
                or type(descriptor) is cls
            )
        )
    )


def _opaque(value: Any, reason: str | None = None) -> dict[str, str]:
    # object.__repr__ avoids calling arbitrary native/user repr implementations.
    return {
        "$type": type.__getattribute__(type(value), "__name__"),
        "$repr": reason if reason is not None else object.__repr__(value)[:4000],
    }


def serialize(value: Any, depth: int = 0) -> Any:
    """Keep v2 arrays/bytes/tags, expanding only exact observed native DTO types."""
    remaining = MAX_ITEMS
    remaining_scalar_bytes = MAX_SCALAR_BYTES
    active: set[int] = set()
    native_types = None

    def scalar_error(item: Any) -> str | None:
        """Validate exact builtin scalars before conversion and charge their size."""
        nonlocal remaining_scalar_bytes
        kind = type(item)
        if kind not in _SCALAR_TYPES:
            return "<unsupported scalar type>"
        if kind is int and item.bit_length() > MAX_INTEGER_BITS:
            return "<serialization integer limit>"
        if kind is float and not math.isfinite(item):
            return "<non-finite float>"
        text = item if kind is str else str(item)
        if len(text) > remaining_scalar_bytes:
            return "<serialization scalar limit>"
        try:
            size = len(text.encode("utf-8"))
        except UnicodeEncodeError:
            return "<invalid UTF-8 scalar>"
        if size > remaining_scalar_bytes:
            return "<serialization scalar limit>"
        remaining_scalar_bytes -= size
        return None

    def visit(item: Any, level: int) -> Any:
        nonlocal remaining, remaining_scalar_bytes, native_types
        if level > MAX_DEPTH:
            return _opaque(item, "<serialization depth limit>")
        if remaining <= 0:
            return _opaque(item, "<serialization item limit>")
        remaining -= 1
        if type(item) in _SCALAR_TYPES:
            error = scalar_error(item)
            if error:
                return _opaque(item, error)
            return item
        if type(item) is bytes:
            if len(item) * 2 > remaining_scalar_bytes:
                return _opaque(item, "<serialization bytes limit>")
            remaining_scalar_bytes -= len(item) * 2
            return {"$type": "bytes", "hex": item.hex()}
        identity = id(item)
        if identity in active:
            return _opaque(item, "<serialization cycle>")
        active.add(identity)
        try:
            if isinstance(item, (list, tuple, set)):
                if len(item) > remaining:
                    return _opaque(item, "<serialization item limit>")
                result = []
                for child in item:
                    if remaining <= 0:
                        result.append(_opaque(item, "<serialization item limit>"))
                        break
                    result.append(visit(child, level + 1))
                return result
            if isinstance(item, dict):
                if len(item) * 2 > remaining:
                    return _opaque(item, "<serialization item limit>")
                result = {}
                for key, child in item.items():
                    if remaining < 2:
                        return _opaque(item, "<serialization item limit>")
                    remaining -= 1
                    error = scalar_error(key)
                    if error:
                        return _opaque(item, "<dictionary key rejected: " + error[1:-1] + ">")
                    # Only exact builtin scalars reach str(); no user hooks run.
                    result[str(key)] = visit(child, level + 1)
                return result

            cls = type(item)
            name = type.__getattribute__(cls, "__name__")
            if native_types is None:
                try:
                    native_types = vars(importlib.import_module("ApiTypes"))
                except ImportError:
                    native_types = {}
            if native_types.get(name) is cls:
                members = getattr(cls, "__members__", None)
                if hasattr(members, "items"):
                    enum_name = getattr(item, "name", None)
                    enum_val = getattr(item, "value", None)
                    if type(enum_name) is str and type(enum_val) is int:
                        return {"$enum": name, "name": enum_name, "value": enum_val}
            fields = DTO_FIELDS.get(name)
            if fields is None:
                return _opaque(item)
            # A matching spelling alone never grants access to native properties.
            if native_types.get(name) is not cls:
                return _opaque(item)
            available = public_data_fields(cls)
            values = {}
            errors = {}
            for field in fields:
                if field not in available:
                    errors[field] = "public data descriptor absent"
                    continue
                try:
                    values[field] = visit(getattr(item, field), level + 1)
                except Exception as error:
                    errors[field] = type(error).__name__
            result = {"$type": name, "fields": values}
            if errors:
                result["$field_errors"] = errors
            return result
        finally:
            active.remove(identity)

    return visit(value, depth)
