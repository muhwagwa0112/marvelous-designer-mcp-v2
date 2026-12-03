"""Verified MD 2026.1.263.59265 visual, snapshot, turntable, video & render bindings (WP-2).

Every signature and ApiTypes option field below is pinned verbatim against the
observed MD 2026.1.263.59265 runtime manifest. No heuristic matching or fallback
is performed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .contracts import runtime_fingerprint
from .sdk_binding_builder import BindingSpec, build_verified_bindings
from .shared.codec import digest

_OVERLOAD_PREFIX = re.compile(r"^\d+\.\s*")

VIDEO_EXPORT_OPTION_FIELDS: dict[str, str] = {
    "startFrame": "int",
    "endFrame": "int",
    "fps": "int",
    "width": "int",
    "height": "int",
}

RENDER_PROPERTY_OPTIONS_FIELDS: dict[str, str] = {
    "m_RenderEngineType": "int",
    "m_LightQuality": "int",
    "m_MaterialQuality": "int",
    "m_NoiseThreshold": "float",
    "m_MaxRenderTime": "float",
    "m_ImageFilterSize": "float",
    "m_ColorMappingType": "int",
    "m_BurnValue": "float",
    "m_SeamPuckeringIntensity": "float",
    "m_bCPUSupporting": "bool",
    "m_bLinearWorkFlow": "bool",
    "m_bLowGPUPriority": "bool",
    "m_bKnitWearLOD": "bool",
    "m_bKnitWearFrustumCulling": "bool",
}

RENDER_IMAGE_VIDEO_OPTIONS_FIELDS: dict[str, str] = {
    "m_Width": "int",
    "m_Height": "int",
    "m_Resolution": "int",
    "m_Unit": "int",
    "m_ImageFormat": "int",
    "m_VideoFormat": "int",
    "m_FileName": "str",
    "m_FilePath": "str",
    "m_ColorHex": "str",
    "m_bTransparency": "bool",
    "m_bBackgroundCrop": "bool",
    "m_bMaintainRatio": "bool",
    "m_ViewPoint": "int",
    "m_ImageCount": "int",
    "m_AnimationFPS": "int",
    "m_FrameDuration": "float",
    "m_TotalDuration": "float",
    "m_RotationAngle": "float",
    "m_RotationAxis": "int",
    "m_RotationAxisX": "float",
    "m_RotationAxisZ": "float",
    "m_RotationDirection": "int",
    "m_bTurnTableSaveVideo": "bool",
    "m_bAnimationSaveVideo": "bool",
    "m_bSaveGIF": "bool",
    "m_bAnimSaveGIF": "bool",
    "m_bSaveHtml": "bool",
    "m_Colorway": "int",
    "m_ImageSize": "int",
    "m_ImageVideo": "int",
    "m_Orientation": "int",
    "m_Region": "int",
    "m_Texture": "int",
    "m_bPanaromicColorways": "bool",
    "m_bPanaromicCustomView": "bool",
}

PATTERN_SNAPSHOT_IMAGE_OPTION_FIELDS: dict[str, str] = {
    "ShowFabricTexture": "bool",
    "ShowGraphicTexture": "bool",
    "ShowPatternTexture": "bool",
    "FabricTextureOpacity": "int",
}

PATTERN_SNAPSHOT_INFORMATION_OPTION_FIELDS: dict[str, str] = {
    "ShowButtonHole": "bool",
    "ShowGradingSizeName": "bool",
    "ShowGrainLine": "bool",
    "ShowLineLength": "bool",
    "ShowMeasurement2D": "bool",
    "ShowNestInformation": "bool",
    "ShowPatternAnnotation": "bool",
    "ShowPatternName": "bool",
    "ShowSeamTaping": "bool",
    "ButtonHoleType": "int",
    "GradingSizeNameType": "int",
    "GrainLineType": "int",
    "LineLengthType": "int",
    "Measurement2DType": "int",
    "NestInformationType": "int",
    "PatternAnnotationType": "int",
    "PatternNameType": "int",
    "SeamTapingType": "int",
}

PATTERN_SNAPSHOT_LINE_OPTION_FIELDS: dict[str, str] = {
    "ShowBaseline": "bool",
    "ShowGraphicOutline": "bool",
    "ShowInternalLine": "bool",
    "ShowNotch": "bool",
    "ShowPatternOutline": "bool",
    "ShowReferenceLine": "bool",
    "ShowSeamAllowance": "bool",
    "ShowSymmetricInstanceLine": "bool",
    "BaselineColor": "str",
    "GraphicOutlineColor": "str",
    "InternalLineColor": "str",
    "NotchColor": "str",
    "PatternOutlineColor": "str",
    "ReferenceLineColor": "str",
    "SeamAllowanceColor": "str",
    "SymmetricInstanceLineColor": "str",
    "BaselineType": "int",
    "GraphicOutlineType": "int",
    "InternalLineType": "int",
    "NotchType": "int",
    "PatternOutLineType": "int",
    "ReferenceLineType": "int",
    "SeamAllowanceType": "int",
    "SymmetricInstanceLineType": "int",
}

PATTERN_SNAPSHOT_SIZE_OPTION_FIELDS: dict[str, str] = {
    "m_width": "float",
    "m_height": "float",
    "m_resolution": "int",
    "m_unit": "int",
    "m_orientation": "int",
    "m_paperPreset": "int",
}


def _output_path(name: str, position: int, *, kind: str = "file") -> dict[str, Any]:
    return {"position": position, "name": name, "direction": "output", "kind": kind}


def _input_path(name: str, position: int) -> dict[str, Any]:
    return {"position": position, "name": name, "direction": "input", "kind": "file"}


VISUAL_SPECS: tuple[BindingSpec, ...] = (
    # --- 3D & 2D Viewport Snapshots & Thumbnails (export_api) ---
    BindingSpec(
        module="export_api",
        function="ExportSnapshot3DW",
        signature="ExportSnapshot3DW(arg0: str) -> List[List[str]]",
        effects=("scene_read", "file_write"),
        return_rule="NestedPathList",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=({"argument": "arg0", "nonempty": True},),
        paths=(_output_path("arg0", 0),),
        scope="Export 3D viewport snapshot image set to an approved output path.",
    ),
    BindingSpec(
        module="export_api",
        function="ExportSnapshot2D",
        signature="ExportSnapshot2D(arg0: str, arg1: int) -> List[str]",
        effects=("scene_read", "file_write"),
        return_rule="ArtifactSet",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=(
            {"argument": "arg0", "nonempty": True},
            {"argument": "arg1", "minimum": 0, "maximum": 10},
        ),
        paths=(_output_path("arg0", 0),),
        scope="Export 2D pattern canvas snapshot image set to an approved output path.",
    ),
    BindingSpec(
        module="export_api",
        function="ExportCustomViewSnapshotW",
        signature=(
            "ExportCustomViewSnapshotW(_targetFolderPath: str, _width: int, "
            "_height: int, _outputPrefix: str = '') -> List[str]"
        ),
        effects=("scene_read", "file_write"),
        return_rule="ArtifactSet",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=(
            {"argument": "_targetFolderPath", "nonempty": True},
            {"argument": "_width", "minimum": 64, "maximum": 16384},
            {"argument": "_height", "minimum": 64, "maximum": 16384},
        ),
        paths=(_output_path("_targetFolderPath", 0, kind="directory"),),
        scope="Export snapshots for all saved custom camera views into an approved folder.",
    ),
    BindingSpec(
        module="export_api",
        function="ExportStdViewImage",
        signature=(
            "ExportStdViewImage(arg0: int, arg1: str, arg2: int, arg3: int, "
            "arg4: int, arg5: bool) -> str"
        ),
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=(
            {"argument": "arg0", "minimum": 0, "maximum": 32},
            {"argument": "arg1", "nonempty": True},
            {"argument": "arg2", "minimum": 64, "maximum": 16384},
            {"argument": "arg3", "minimum": 64, "maximum": 16384},
            {"argument": "arg4", "minimum": 0, "maximum": 4096},
        ),
        paths=(_output_path("arg1", 1),),
        scope="Export a single standard orthographic/3D camera view image.",
    ),
    BindingSpec(
        module="export_api",
        function="ExportThumbnail3DW",
        signature="ExportThumbnail3DW(arg0: str) -> str",
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=({"argument": "arg0", "nonempty": True},),
        paths=(_output_path("arg0", 0),),
        scope="Export 3D window thumbnail image to an approved output path.",
    ),
    BindingSpec(
        module="export_api",
        function="ExportThumbnail2D",
        signature="ExportThumbnail2D(arg0: str) -> str",
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=({"argument": "arg0", "nonempty": True},),
        paths=(_output_path("arg0", 0),),
        scope="Export 2D pattern window thumbnail image to an approved output path.",
    ),
    # --- Turntable & Animation Media (export_api) ---
    BindingSpec(
        module="export_api",
        function="ExportTurntableImagesW",
        signature=(
            "ExportTurntableImagesW(_filePath: str, _numberOfImages: int, "
            "_width: int = 2500, _height: int = 2500, _startIndex: int = 0) -> List[str]"
        ),
        effects=("scene_read", "file_write"),
        return_rule="ArtifactSet",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=(
            {"argument": "_filePath", "nonempty": True},
            {"argument": "_numberOfImages", "minimum": 1, "maximum": 360},
            {"argument": "_width", "minimum": 64, "maximum": 16384},
            {"argument": "_height", "minimum": 64, "maximum": 16384},
            {"argument": "_startIndex", "minimum": 0, "maximum": 360},
        ),
        paths=(_output_path("_filePath", 0),),
        scope="Export turntable image sequence around the active 3D scene.",
    ),
    BindingSpec(
        module="export_api",
        function="ExportTurntableImages",
        signature="ExportTurntableImages(arg0: int) -> List[str]",
        effects=("scene_read", "file_write"),
        return_rule="ArtifactSet",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=({"argument": "arg0", "minimum": 1, "maximum": 360},),
        capability_suffix="by_count",
        scope="Export native 1-arg N-frame turntable image sequence (works on MD Personal .263).",
    ),
    BindingSpec(
        module="export_api",
        function="ExportTurntableVideoW",
        signature="ExportTurntableVideoW(arg0: str) -> str",
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=({"argument": "arg0", "nonempty": True},),
        paths=(_output_path("arg0", 0),),
        scope="Export turntable video file to an approved output path.",
    ),
    BindingSpec(
        module="export_api",
        function="ExportAnimationVideoW",
        signature="ExportAnimationVideoW(arg0: str, arg1: Marvelous::VideoExportOption) -> str",
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=({"argument": "arg0", "nonempty": True},),
        paths=(_output_path("arg0", 0),),
        option_fields={"VideoExportOption": VIDEO_EXPORT_OPTION_FIELDS},
        scope="Export animation video with explicit VideoExportOption bounds.",
    ),
    # --- Offline Raytraced Rendering & Camera Files (export_api + utility_api) ---
    BindingSpec(
        module="export_api",
        function="GenerateZcmrFrom3DWindow",
        signature="GenerateZcmrFrom3DWindow(arg0: str, arg1: bool) -> List[str]",
        effects=("scene_read", "file_write"),
        return_rule="ArtifactSet",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=({"argument": "arg0", "nonempty": True},),
        paths=(_output_path("arg0", 0),),
        scope="Capture current 3D window camera into a .zcmr camera file.",
    ),
    BindingSpec(
        module="export_api",
        function="ExportZCMR",
        signature="ExportZCMR(arg0: str) -> List[str]",
        effects=("scene_read", "file_write"),
        return_rule="ArtifactSet",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=({"argument": "arg0", "nonempty": True},),
        paths=(_output_path("arg0", 0, kind="directory"),),
        scope="Export all saved custom views as .zcmr files into an approved folder.",
    ),
    BindingSpec(
        module="export_api",
        function="ExportRenderingImageForCustomView",
        signature="ExportRenderingImageForCustomView(arg0: str, arg1: int, arg2: int) -> str",
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=(
            {"argument": "arg0", "nonempty": True},
            {"argument": "arg1", "minimum": 0, "maximum": 1024},
            {"argument": "arg2", "minimum": 0, "maximum": 1024},
        ),
        paths=(_output_path("arg0", 0),),
        scope="Render offline raytraced image for custom view selected by index.",
    ),
    BindingSpec(
        module="export_api",
        function="ExportRenderingImageForCustomView",
        signature="ExportRenderingImageForCustomView(arg0: str, arg1: str, arg2: int) -> str",
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=(
            {"argument": "arg0", "nonempty": True},
            {"argument": "arg1", "nonempty": True},
            {"argument": "arg2", "minimum": 0, "maximum": 1024},
        ),
        paths=(_output_path("arg0", 0),),
        capability_suffix="by_name",
        scope="Render offline raytraced image for custom view selected by name.",
    ),
    BindingSpec(
        module="export_api",
        function="ExportRenderingImageForZcmrFile",
        signature="ExportRenderingImageForZcmrFile(arg0: str, arg1: str, arg2: int) -> str",
        effects=("scene_read", "file_write"),
        return_rule="NonEmptyPath",
        required_postconditions=("visual_artifact_written",),
        postcondition_adapter="visual_artifact_written",
        validators=(
            {"argument": "arg0", "nonempty": True},
            {"argument": "arg1", "nonempty": True},
            {"argument": "arg2", "minimum": 0, "maximum": 1024},
        ),
        paths=(_output_path("arg0", 0), _input_path("arg1", 1)),
        scope="Render offline raytraced image using an approved .zcmr camera file.",
    ),
    BindingSpec(
        module="utility_api",
        function="GetCustomViewInformationW",
        signature="GetCustomViewInformationW() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read JSON metadata of custom views registered in the 3D window.",
    ),
    BindingSpec(
        module="utility_api",
        function="LoadCustomViewIn3DWindow",
        signature="LoadCustomViewIn3DWindow(arg0: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 1024},),
        scope="Activate a saved custom view in the 3D viewport by index.",
    ),
    BindingSpec(
        module="utility_api",
        function="GetViewPoint",
        signature="GetViewPoint() -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read current 3D window viewpoint index.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetViewPoint",
        signature="SetViewPoint(arg0: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 32},),
        scope="Set render-property viewpoint index.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetCamViewPoint",
        signature="SetCamViewPoint(arg0: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 32},),
        scope="Set 3D camera viewpoint preset index.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetZoomView",
        signature="SetZoomView() -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        scope="Zoom the 3D viewport to fit the active garment.",
    ),
    BindingSpec(
        module="utility_api",
        function="Refresh3DWindow",
        signature="Refresh3DWindow() -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        scope="Force immediate 3D viewport redraw.",
    ),
    BindingSpec(
        module="utility_api",
        function="GetRenderingProperties",
        signature="GetRenderingProperties() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read current offline renderer properties as JSON text.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetRenderingProperties",
        signature="SetRenderingProperties(arg0: Marvelous::RenderPropertyOptions) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        option_fields={"RenderPropertyOptions": RENDER_PROPERTY_OPTIONS_FIELDS},
        scope="Configure offline raytracer settings with bounded max render time.",
    ),
    BindingSpec(
        module="utility_api",
        function="GetRenderImageVideoProperties",
        signature="GetRenderImageVideoProperties() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read current render image/video output properties as JSON text.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetRenderImageVideoProperties",
        signature="SetRenderImageVideoProperties(arg0: Marvelous::RenderImageVideoOptions) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        option_fields={"RenderImageVideoOptions": RENDER_IMAGE_VIDEO_OPTIONS_FIELDS},
        scope="Configure offline render image/video format, resolution, and turntable options.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetQualityRender",
        signature="SetQualityRender(arg0: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        scope="Toggle 3D viewport high-quality render mode.",
    ),
    BindingSpec(
        module="utility_api",
        function="GetQualityRenderStatus",
        signature="GetQualityRenderStatus() -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read current 3D viewport high-quality render status.",
    ),
    # --- 2D Snapshot Options & 3D Display / Schematic Styling (utility_api) ---
    BindingSpec(
        module="utility_api",
        function="GetPatternSnapShotImageOption",
        signature=(
            "GetPatternSnapShotImageOption(arg0: int) -> Marvelous::PatternSnapShotImageOption"
        ),
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 10},),
        option_fields={"PatternSnapShotImageOption": PATTERN_SNAPSHOT_IMAGE_OPTION_FIELDS},
        scope="Read 2D pattern snapshot image texture options.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetPatternSnapShotImageOption",
        signature=(
            "SetPatternSnapShotImageOption(arg0: Marvelous::PatternSnapShotImageOption, "
            "arg1: int) -> None"
        ),
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=({"argument": "arg1", "minimum": 0, "maximum": 10},),
        option_fields={"PatternSnapShotImageOption": PATTERN_SNAPSHOT_IMAGE_OPTION_FIELDS},
        scope="Configure 2D pattern snapshot image texture visibility and opacity.",
    ),
    BindingSpec(
        module="utility_api",
        function="GetPatternSnapShotInformationOption",
        signature=(
            "GetPatternSnapShotInformationOption(arg0: int) -> "
            "Marvelous::PatternSnapShotInformationOption"
        ),
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 10},),
        option_fields={
            "PatternSnapShotInformationOption": PATTERN_SNAPSHOT_INFORMATION_OPTION_FIELDS
        },
        scope="Read 2D pattern snapshot annotation/grainline/length overlay options.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetPatternSnapShotInformationOption",
        signature=(
            "SetPatternSnapShotInformationOption("
            "arg0: Marvelous::PatternSnapShotInformationOption, arg1: int) -> None"
        ),
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=({"argument": "arg1", "minimum": 0, "maximum": 10},),
        option_fields={
            "PatternSnapShotInformationOption": PATTERN_SNAPSHOT_INFORMATION_OPTION_FIELDS
        },
        scope="Configure 2D pattern snapshot annotation, grainline, and measurement overlays.",
    ),
    BindingSpec(
        module="utility_api",
        function="GetPatternSnapShotLineOption",
        signature="GetPatternSnapShotLineOption(arg0: int) -> Marvelous::PatternSnapShotLineOption",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 10},),
        option_fields={"PatternSnapShotLineOption": PATTERN_SNAPSHOT_LINE_OPTION_FIELDS},
        scope="Read 2D pattern snapshot line visibility, styles, and colors.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetPatternSnapShotLineOption",
        signature=(
            "SetPatternSnapShotLineOption(arg0: Marvelous::PatternSnapShotLineOption, "
            "arg1: int) -> None"
        ),
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=({"argument": "arg1", "minimum": 0, "maximum": 10},),
        option_fields={"PatternSnapShotLineOption": PATTERN_SNAPSHOT_LINE_OPTION_FIELDS},
        scope="Configure 2D pattern snapshot outline/internal/baseline/notch line options.",
    ),
    BindingSpec(
        module="utility_api",
        function="GetPatternSnapShotSizeOption",
        signature="GetPatternSnapShotSizeOption(arg0: int) -> Marvelous::PatternSnapShotSizeOption",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 10},),
        option_fields={"PatternSnapShotSizeOption": PATTERN_SNAPSHOT_SIZE_OPTION_FIELDS},
        scope="Read 2D pattern snapshot canvas size and resolution options.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetPatternSnapShotSizeOption",
        signature=(
            "SetPatternSnapShotSizeOption(arg0: Marvelous::PatternSnapShotSizeOption, "
            "arg1: int) -> None"
        ),
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=({"argument": "arg1", "minimum": 0, "maximum": 10},),
        option_fields={"PatternSnapShotSizeOption": PATTERN_SNAPSHOT_SIZE_OPTION_FIELDS},
        scope="Configure 2D pattern snapshot output dimensions, DPI, and paper preset.",
    ),
    BindingSpec(
        module="utility_api",
        function="Set3DGarmentRenderingStyle",
        signature="Set3DGarmentRenderingStyle(arg0: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 10},),
        scope="Set 3D garment surface rendering style index (textured, monochrome, mesh, etc.).",
    ),
    BindingSpec(
        module="utility_api",
        function="Get3DGarmentRenderingStyle",
        signature="Get3DGarmentRenderingStyle() -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read current 3D garment surface rendering style index.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetGarmentDisplayProperties",
        signature="SetGarmentDisplayProperties(arg0: int, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 64},),
        scope="Toggle 3D garment display option flag.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetEnvironmentDisplayProperties",
        signature="SetEnvironmentDisplayProperties(arg0: int, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=({"argument": "arg0", "minimum": 0, "maximum": 64},),
        scope="Toggle 3D environment display option flag.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetFormat3DBackground",
        signature="SetFormat3DBackground(arg0: float, arg1: float, arg2: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=(
            {"argument": "arg0", "minimum": 0.0, "maximum": 255.0},
            {"argument": "arg1", "minimum": 0.0, "maximum": 255.0},
            {"argument": "arg2", "minimum": 0.0, "maximum": 255.0},
        ),
        scope="Set 3D viewport background RGB color.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetCropBackground",
        signature="SetCropBackground(arg0: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        scope="Toggle automatic background cropping for 3D snapshots.",
    ),
    BindingSpec(
        module="utility_api",
        function="SetSchematicRender",
        signature="SetSchematicRender(arg0: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        scope="Toggle schematic line-art render mode in the 3D window.",
    ),
    BindingSpec(
        module="utility_api",
        function="GetSchematicRender",
        signature="GetSchematicRender() -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read current schematic render toggle state.",
    ),
    BindingSpec(
        module="utility_api",
        function="GetStartAnimationFrame",
        signature="GetStartAnimationFrame() -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        extra_fields={"value_normalizer": "animation_frame_getter_value"},
        scope="Read start frame of the active animation timeline.",
    ),
    BindingSpec(
        module="utility_api",
        function="GetEndAnimationFrame",
        signature="GetEndAnimationFrame() -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        extra_fields={"value_normalizer": "animation_frame_getter_value"},
        scope="Read end frame of the active animation timeline.",
    ),
)


def _normalize_overload_signatures(runtime: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    """Expose pybind11 numbered overloads (`1. Foo(...)`) alongside raw signatures.

    Live MD runtime manifests list overloaded functions with leading ordinal prefixes
    (e.g. ``2. ExportAnimationVideoW(arg0: str, arg1: Marvelous::VideoExportOption) -> str``),
    whereas V4 bindings pin the exact parseable signature without the ordinal prefix.
    """
    modules = runtime.get("modules")
    if not isinstance(modules, Mapping):
        return dict(runtime), False
    changed = False
    normalized_modules: dict[str, Any] = {}
    for mod_name, mod_data in modules.items():
        if not isinstance(mod_data, Mapping) or not isinstance(mod_data.get("functions"), list):
            normalized_modules[mod_name] = mod_data
            continue
        new_funcs = []
        for entry in mod_data["functions"]:
            if not isinstance(entry, Mapping):
                new_funcs.append(entry)
                continue
            raw_sigs = list(entry.get("signatures") or [])
            expanded: list[str] = []
            seen: set[str] = set()
            for raw in raw_sigs:
                sig = str(raw)
                if sig not in seen:
                    expanded.append(sig)
                    seen.add(sig)
                stripped = _OVERLOAD_PREFIX.sub("", sig).strip()
                if stripped != sig and stripped not in seen:
                    expanded.append(stripped)
                    seen.add(stripped)
                    changed = True
            new_funcs.append({**entry, "signatures": expanded})
        normalized_modules[mod_name] = {**mod_data, "functions": new_funcs}
    if not changed:
        return dict(runtime), False
    return {**runtime, "modules": normalized_modules}, True


def visual_bindings(
    runtime: Mapping[str, Any],
    *,
    profile_id: str = "visual",
    strict_option_types: bool = False,
) -> dict[str, dict[str, Any]]:
    """Build verbatim verified V4 binding records for all WP-2 visual/rendering APIs."""
    original_fp = runtime_fingerprint(dict(runtime))
    if original_fp is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    normalized_runtime, changed = _normalize_overload_signatures(runtime)
    bindings = build_verified_bindings(
        normalized_runtime,
        VISUAL_SPECS,
        profile_id=profile_id,
        strict_option_types=strict_option_types,
    )
    if changed:
        for record in bindings.values():
            record["runtime_fingerprint"] = original_fp
            unsigned = {k: v for k, v in record.items() if k != "contract_sha256"}
            record["contract_sha256"] = digest(unsigned)
    return bindings
