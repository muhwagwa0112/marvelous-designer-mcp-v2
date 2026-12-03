"""Native return meanings shared by the installed dispatcher and host contracts.

These meanings describe a return, not evidence of a document postcondition.
"""

import os
import re
from pathlib import Path


def exact_primary_path_returned(requested, returned):
    """Match an absolute primary path, changing only Windows return separators.

    This lexical comparison preserves exact case and does not resolve returned
    aliases or authorize a path. Root, reparse and file checks remain separate.
    """
    values = [returned] if type(returned) is str else returned
    if (
        type(requested) is not str
        or not Path(requested).is_absolute()
        or type(values) is not list
        or not values
        or any(type(value) is not str for value in values)
    ):
        return False
    path = str(Path(os.path.abspath(requested)))
    return any(
        Path(value).is_absolute()
        and (value.replace("/", "\\") if os.name == "nt" else value) == path
        for value in values
    )


# Reviewed signatures already recorded by fixture_profiles, builtins, graphics and
# native MD 2026.1.149/219 manifests. A present function with another signature
# remains unresolved. This table grants no execution authority or effect evidence.
_SIGNATURES = {
    ("utility_api", "Simulate"): ("BooleanSuccess", ("Simulate(arg0: int) -> bool",)),
    ("utility_api", "SetSimulationQuality"): (
        "VoidReadback",
        ("SetSimulationQuality(arg0: int, arg1: int) -> None",),
    ),
    ("import_api", "ImportAvatar"): (
        "BooleanSuccess",
        ("ImportAvatar(arg0: str, arg1: Marvelous::ImportExportOption) -> bool",),
    ),
    ("import_api", "ImportOBJW"): (
        "BooleanSuccess",
        ("ImportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool",),
    ),
    **{
        ("export_api", name): (
            "ArtifactSet",
            (
                f"{name}(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]",
                # Observed in MD 2026.1.263 runtime catalogue.
                f"{name}(arg0: str, arg1: ApiTypes.ImportExportOption) -> List[str]",
            ),
        )
        for name in ("ExportFBXW", "ExportAlembicW")
    },
    ("export_api", "ExportOBJW"): (
        "ArtifactSet",
        (
            "ExportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]",
            # Observed in the signed MD 2026.1.237 runtime catalogue. This binding
            # names the same native option DTO through its Python ApiTypes module.
            "ExportOBJW(arg0: str, arg1: ApiTypes.ImportExportOption) -> List[str]",
        ),
    ),
    ("export_api", "ExportUSDW"): (
        "ArtifactSet",
        (
            "ExportUSDW(arg0: str, arg1: Marvelous::ImportExportOption, arg2: "
            "Marvelous::ExportUSDOption) -> List[str]",
            # Observed in MD 2026.1.263 runtime catalogue.
            "ExportUSDW(arg0: str, arg1: ApiTypes.ImportExportOption, arg2: "
            "ApiTypes.ExportUSDOption) -> List[str]",
        ),
    ),
    ("export_api", "ExportZPrjW"): ("NonEmptyPath", ("ExportZPrjW(arg0: str, arg1: bool) -> str",)),
    ("pattern_api", "CreatePatternWithPoints"): (
        "NonNegativeIndex",
        ("CreatePatternWithPoints(arg0: List[Tuple[float, float, int]]) -> int",),
    ),
    ("fabric_api", "AddFabric"): ("NonNegativeIndex", ("AddFabric(arg0: str) -> int",)),
    ("fabric_api", "AssignFabricToPattern"): (
        "BooleanSuccess",
        ("AssignFabricToPattern(arg0: int, arg1: int, arg2: int) -> bool",),
    ),
    ("fabric_api", "ReplaceFabric"): (
        "BooleanSuccess",
        ("ReplaceFabric(arg0: int, arg1: str) -> bool",),
    ),
    ("pattern_api", "ImportPatternJSON"): (
        "BooleanSuccess",
        ("ImportPatternJSON(arg0: str) -> bool",),
    ),
    # Exact signatures in policy-preparation-probe-runtime.json. A true bool
    # alone establishes neither file bytes nor pattern/seam semantics.
    ("pattern_api", "ExportPatternJSON"): (
        "BooleanSuccess",
        ("ExportPatternJSON(arg0: str) -> bool",),
    ),
    ("pattern_api", "ExportPatternCPX"): (
        "BooleanSuccess",
        ("ExportPatternCPX(arg0: str) -> bool",),
    ),
    # Scalar SDK status only. Whole-scene readback is separately unavailable;
    # the native raw exchange entry quarantines these calls after entry.
    ("pattern_api", "ImportPatternCPX"): (
        "BooleanSuccess",
        ("ImportPatternCPX(arg0: str) -> bool",),
    ),
    ("pattern_api", "ConvertPatternJSONToCPX"): (
        "BooleanSuccess",
        ("ConvertPatternJSONToCPX(arg0: str, arg1: str) -> bool",),
    ),
    ("pattern_api", "AddSeamlinePairGroup"): (
        "BooleanSuccess",
        tuple(
            "AddSeamlinePairGroup("
            + ", ".join(f"arg{i}: {'int' if i < count else 'bool'}" for i in range(count + 2))
            + ") -> bool"
            for count in (4, 5, 6)
        ),
    ),
    # Presence/signatures observed read-only on MD 2026.1.237. The status-code
    # meaning is the reviewed adapter contract; this is not effect verification.
    ("pattern_api", "AddSeamlinePairGroupPartial"): (
        "ZeroSuccess",
        tuple(
            "AddSeamlinePairGroupPartial("
            + ", ".join(f"arg{i}: {kind}" for i, kind in enumerate(kinds))
            + ") -> int"
            for kinds in (
                ("int", "int", "float", "float", "bool", "int", "int", "float", "float", "bool"),
                (
                    "int",
                    "int",
                    "float",
                    "float",
                    "bool",
                    "int",
                    "int",
                    "int",
                    "float",
                    "float",
                    "bool",
                ),
                (
                    "int",
                    "int",
                    "int",
                    "float",
                    "float",
                    "bool",
                    "int",
                    "int",
                    "int",
                    "float",
                    "float",
                    "bool",
                ),
            )
        ),
    ),
    ("utility_api", "SetMaterialProperties"): (
        "JSONStatusSuccess",
        (
            'SetMaterialProperties(arg0: int, arg1: int, arg2: '
            'Marvelous::ObjectBrowserContextOptions, '
            'arg3: Marvelous::MaterialPropertyOptions, arg4: '
            'Marvelous::MaterialPropertyOptions) -> str',
        ),
    ),
    ("utility_api", "AddGraphicStyleToPatternV2"): (
        "JSONStatusSuccess",
        (
            'AddGraphicStyleToPatternV2(arg0: int, arg1: int, arg2: float, arg3: float, '
            'arg4: float, '
            "arg5: float, arg6: int, arg7: float, arg8: float) -> str",
        ),
    ),
    ("fabric_api", "SetFabricNameW"): (
        "VoidReadback",
        ("SetFabricNameW(arg0: int, arg1: str) -> None",),
    ),
    ("pattern_api", "SetParticleDistanceOfPattern"): (
        "VoidReadback",
        ("SetParticleDistanceOfPattern(arg0: int, arg1: float) -> None",),
    ),
    ("pattern_api", "SetPatternPieceGrainDirection"): (
        "VoidReadback",
        ("SetPatternPieceGrainDirection(arg0: int, arg1: float) -> None",),
    ),
    ("pattern_api", "GetPatternCount"): (
        "GetterValue",
        ("GetPatternCount() -> int",),
    ),
    ("pattern_api", "GetPatternPieceName"): (
        "GetterValue",
        ("GetPatternPieceName(arg0: int) -> str",),
    ),
    ("pattern_api", "GetPatternLayer"): (
        "GetterValue",
        ("GetPatternLayer(arg0: int) -> int",),
    ),
    **{
        ("pattern_api", name): (
            "VoidReadback",
            (f"{name}(arg0: int, arg1: {kind}) -> None",),
        )
        for name, kind in (
            ("SetPatternPieceName", "str"),
            ("SetPatternLayer", "int"),
            ("SetPatternFreeze", "bool"),
            ("SetPatternHide3D", "bool"),
            ("SetPatternStrengthen", "bool"),
            ("SetMeshTypeW", "str"),
        )
    },
    # Observed live on MD 2026.1.263.59265 operational domains (WP-2..WP-9).
    ("export_api", "ExportSnapshot3DW"): (
        "NestedPathList",
        ("ExportSnapshot3DW(arg0: str) -> List[List[str]]",),
    ),
    ("export_api", "ExportSnapshot2D"): (
        "ArtifactSet",
        ("ExportSnapshot2D(arg0: str, arg1: int) -> List[str]",),
    ),
    ("export_api", "ExportTurntableImagesW"): (
        "ArtifactSet",
        (
            "ExportTurntableImagesW(_filePath: str, _numberOfImages: int, "
            "_width: int = 2500, _height: int = 2500, _startIndex: int = 0) -> List[str]",
        ),
    ),
    ("export_api", "ExportRenderingImageForCustomView"): (
        "NonEmptyPath",
        (
            "ExportRenderingImageForCustomView(arg0: str, arg1: int, arg2: int) -> str",
            "ExportRenderingImageForCustomView(arg0: str, arg1: str, arg2: int) -> str",
        ),
    ),
    ("export_api", "ExportRenderingImageForZcmrFile"): (
        "NonEmptyPath",
        ("ExportRenderingImageForZcmrFile(arg0: str, arg1: str, arg2: int) -> str",),
    ),
    ("export_api", "ExportStdViewImage"): (
        "NonEmptyPath",
        (
            "ExportStdViewImage(arg0: int, arg1: str, arg2: int, arg3: int, "
            "arg4: int, arg5: bool) -> str",
        ),
    ),
    ("export_api", "ExportAnimationVideoW"): (
        "NonEmptyPath",
        (
            "ExportAnimationVideoW(arg0: str) -> str",
            "ExportAnimationVideoW(arg0: str, arg1: Marvelous::VideoExportOption) -> str",
            "ExportAnimationVideoW(arg0: str, arg1: ApiTypes.VideoExportOption) -> str",
        ),
    ),
    ("utility_api", "RunAnimationRecording"): (
        "VoidReadback",
        ("RunAnimationRecording(arg0: float, arg1: float) -> None",),
    ),
    **{
        ("utility_api", name): (
            "VoidReadback",
            (f"{name}(arg0: float) -> None",),
        )
        for name in (
            "SetStartAnimationFrame",
            "SetEndAnimationFrame",
            "SetCurrentAnimationFrame",
        )
    },
    ("export_api", "ExportZPacW"): (
        "NonEmptyPath",
        ("ExportZPacW(arg0: str) -> str",),
    ),
    ("pattern_api", "UnfoldPatternPiece"): (
        "BooleanSuccess",
        ("UnfoldPatternPiece(arg0: int, arg1: int, arg2: bool) -> bool",),
    ),
    ("pattern_api", "CopyPatternPieceMove"): (
        "NonNegativeIndex",
        ("CopyPatternPieceMove(arg0: int, arg1: float, arg2: float) -> int",),
    ),
    ("pattern_api", "CopyPatternPiecePos"): (
        "NonNegativeIndex",
        ("CopyPatternPiecePos(arg0: int, arg1: float, arg2: float) -> int",),
    ),
    ("pattern_api", "CreateInternalShapeWithPoints"): (
        "NonNegativeIndex",
        (
            "CreateInternalShapeWithPoints(arg0: int, "
            "arg1: List[Tuple[float, float, int]], arg2: bool) -> int",
        ),
    ),
    ("pattern_api", "CutPatternAlongInternalShapes"): (
        "BooleanSuccess",
        ("CutPatternAlongInternalShapes(arg0: int, arg1: int, arg2: bool) -> bool",),
    ),
    ("pattern_api", "MergeSewnPatterns"): (
        "BooleanSuccess",
        ("MergeSewnPatterns(arg0: int, arg1: int) -> bool",),
    ),
    ("pattern_api", "AddSeamlineTopstitch"): (
        "BooleanSuccess",
        ("AddSeamlineTopstitch(arg0: int, arg1: float, arg2: float, arg3: int) -> bool",),
    ),
    ("pattern_api", "AddSegmentTopstitch"): (
        "BooleanSuccess",
        ("AddSegmentTopstitch(arg0: int, arg1: int, arg2: int) -> bool",),
    ),
    ("pattern_api", "SetTopstitchStyleModelType"): (
        "BooleanSuccess",
        ("SetTopstitchStyleModelType(arg0: int, arg1: int) -> bool",),
    ),
    ("utility_api", "PlaceTopstitchOnInternalLine"): (
        "BooleanSuccess",
        (
            "PlaceTopstitchOnInternalLine(arg0: int, arg1: int, arg2: int, "
            "arg3: Marvelous::CloApiLine, arg4: Marvelous::CloApiAnchorPoint) -> bool",
        ),
    ),
    ("utility_api", "SetTopStitchNumberOfLines"): (
        "VoidReadback",
        ("SetTopStitchNumberOfLines(arg0: int, arg1: int, arg2: int) -> None",),
    ),
    ("utility_api", "SetTopStitchWidthValue"): (
        "VoidReadback",
        ("SetTopStitchWidthValue(arg0: int, arg1: int, arg2: float) -> None",),
    ),
    ("utility_api", "SetTopStitchDistanceValue"): (
        "VoidReadback",
        ("SetTopStitchDistanceValue(arg0: int, arg1: int, arg2: float) -> None",),
    ),
    ("utility_api", "SetTopStitchOpacity"): (
        "VoidReadback",
        ("SetTopStitchOpacity(arg0: int, arg1: int, arg2: int) -> None",),
    ),
    ("utility_api", "SetTopStitchName"): (
        "VoidReadback",
        ("SetTopStitchName(arg0: int, arg1: str) -> None",),
    ),
    ("fabric_api", "AddFabricW"): (
        "NonNegativeIndex",
        ("AddFabricW(arg0: str) -> int",),
    ),
    ("fabric_api", "CreateZfabFromTextures"): (
        "BooleanSuccess",
        (
            "CreateZfabFromTextures(arg0: str, arg1: str, arg2: str, arg3: str, "
            "arg4: str, arg5: str, arg6: str) -> bool",
        ),
    ),
    ("fabric_api", "ExportZFabW"): (
        "NonEmptyPath",
        ("ExportZFabW(arg0: str, arg1: int) -> str",),
    ),
    ("fabric_api", "ImportSubstanceFileW"): (
        "BooleanSuccess",
        ("ImportSubstanceFileW(arg0: int, arg1: str) -> bool",),
    ),
    ("fabric_api", "ImportSubstanceFileAsFaceTypeW"): (
        "BooleanSuccess",
        ("ImportSubstanceFileAsFaceTypeW(arg0: int, arg1: str, arg2: str) -> bool",),
    ),
    ("fabric_api", "SetFabricPBRMaterialBaseColor"): (
        "BooleanSuccess",
        (
            "SetFabricPBRMaterialBaseColor(arg0: int, arg1: int, arg2: float, "
            "arg3: float, arg4: float, arg5: float) -> bool",
            "SetFabricPBRMaterialBaseColor(arg0: int, arg1: int, arg2: str) -> bool",
        ),
    ),
    ("fabric_api", "TransformAOPOnFabric"): (
        "JsonSuccessPayload",
        (
            "TransformAOPOnFabric(_aopMode: int, _colorwayIndex: int, _fabricIndex: int, "
            "_styleChipIndex: int, _transformOptions: Marvelous::TransformOptions, "
            "_materialSide: int = 0) -> str",
        ),
    ),
    **{
        ("fabric_api", name): (
            "VoidReadback",
            (f"{name}(arg0: int, arg1: int, arg2: {kind}) -> None",),
        )
        for name, kind in (
            ("SetMetalness", "float"),
            ("SetNormalMapIntensity", "float"),
            ("SetOpacityIntensity", "float"),
            ("SetReflectionRoughness", "float"),
            ("SetReflectionIntensity", "float"),
            ("SetMaterialType", "int"),
        )
    },
    ("utility_api", "SetWindControllerSettings"): (
        "BooleanSuccess",
        ("SetWindControllerSettings(arg0: int, arg1: Marvelous::WindControllerOptions) -> bool",),
    ),
    ("utility_api", "SetWindActive"): (
        "VoidReadback",
        ("SetWindActive(arg0: bool) -> None",),
    ),
    ("pattern_api", "AddButtonToPattern"): (
        "BooleanSuccess",
        ("AddButtonToPattern(arg0: int, arg1: float, arg2: float, arg3: float) -> bool",),
    ),
    ("pattern_api", "AddButtonHoleToPattern"): (
        "BooleanSuccess",
        ("AddButtonHoleToPattern(arg0: int, arg1: float, arg2: float, arg3: float) -> bool",),
    ),
    ("pattern_api", "DistributeButtonPairsOnEdge"): (
        "JsonSuccessPayload",
        (
            "DistributeButtonPairsOnEdge(arg0: int, arg1: int, arg2: int, arg3: int, "
            "arg4: float, arg5: int, arg6: float, arg7: float, "
            "arg8: Marvelous::ButtonPairPlacementOption) -> str",
        ),
    ),
    ("pattern_api", "PlaceButtonPairsOnEdge"): (
        "JsonSuccessPayload",
        (
            "PlaceButtonPairsOnEdge(arg0: int, arg1: int, arg2: int, arg3: int, "
            "arg4: float, arg5: List[float], arg6: Marvelous::ButtonPairPlacementOption) -> str",
        ),
    ),
    ("utility_api", "FastenButtons"): (
        "NonNegativeIndex",
        ("FastenButtons(arg0: float) -> int",),
    ),
    ("utility_api", "UnfastenAllButtons"): (
        "NonNegativeIndex",
        ("UnfastenAllButtons() -> int",),
    ),
    ("utility_api", "CreateButtonholesForButtonHeads"): (
        "NonNegativeIndex",
        ("CreateButtonholesForButtonHeads() -> int",),
    ),
    ("utility_api", "ConvertTrimsToButtons"): (
        "NonNegativeIndex",
        ("ConvertTrimsToButtons(arg0: int, arg1: bool) -> int",),
    ),
    ("utility_api", "AddGraphicStyleFromImageFile"): (
        "BooleanSuccess",
        ("AddGraphicStyleFromImageFile(arg0: str, arg1: int) -> bool",),
    ),
    ("utility_api", "PlaceGraphicOnInternalShape"): (
        "BooleanSuccess",
        (
            "PlaceGraphicOnInternalShape(_colorwayIndex: int, _graphicStyleIndex: int, "
            "_shapeName: str, _face: int = 0, _zOffset: float = 0.0) -> bool",
        ),
    ),
    ("utility_api", "RepositionGraphicByAnchor"): (
        "BooleanSuccess",
        (
            "RepositionGraphicByAnchor(arg0: int, arg1: int, arg2: int, "
            "arg3: Marvelous::CloApiAnchorPoint, arg4: float, arg5: float) -> bool",
        ),
    ),
    ("utility_api", "SetGraphicStyleColor"): (
        "BooleanSuccess",
        (
            "SetGraphicStyleColor(arg0: int, arg1: float, arg2: float, "
            "arg3: float, arg4: float) -> bool",
            "SetGraphicStyleColor(arg0: float, arg1: float, arg2: float, arg3: float) -> bool",
            "SetGraphicStyleColor(arg0: int, arg1: str) -> bool",
            "SetGraphicStyleColor(arg0: int, arg1: int, arg2: str) -> bool",
        ),
    ),
    ("utility_api", "GenerateZippersFromObj"): (
        "BooleanSuccess",
        (
            "GenerateZippersFromObj(_outputFilePathWithExt: str, "
            "_options: Marvelous::ObjRegisterOptions, _zipperIndex: int = -1) -> bool",
        ),
    ),
    ("import_api", "ImportMeasurement"): (
        "BooleanSuccess",
        ("ImportMeasurement(arg0: str) -> bool",),
    ),
    ("import_api", "ImportPoseW"): (
        "BooleanSuccess",
        (
            "ImportPoseW(arg0: str) -> bool",
            "ImportPoseW(arg0: str, arg1: bool, arg2: bool) -> bool",
        ),
    ),
    ("import_api", "ImportAlembic"): (
        "BooleanSuccess",
        ("ImportAlembic(arg0: str, arg1: Marvelous::ImportAlembicOption) -> bool",),
    ),
    ("pattern_api", "FitPatternUVToUDIM"): (
        "BooleanSuccess",
        ("FitPatternUVToUDIM(_patternIndex: int, _udim: int, _fillRatio: float = 1.0) -> bool",),
    ),
    ("pattern_api", "MovePatternsToUVSpace"): (
        "JsonSuccessPayload",
        (
            "MovePatternsToUVSpace(_patternIndices: List[int], _uvTileX: int, _uvTileY: int, "
            "_offsetX: float = 0.0, _offsetY: float = 0.0, _bAllowRotation: bool = False, "
            "_scale: float = 1.0, _padding: float = 0.0) -> str",
        ),
    ),
    ("pattern_api", "MoveNonFabricObjectsToUVSpace"): (
        "JsonSuccessPayload",
        (
            "MoveNonFabricObjectsToUVSpace(_patternIndices: List[int], "
            "_uvTileX: int, _uvTileY: int, "
            "_offsetX: float = 0.0, _offsetY: float = 0.0, _bAllowRotation: bool = False, "
            "_scale: float = 1.0, _padding: float = 0.0, _componentTypes: List[str] = []) -> str",
        ),
    ),
    ("utility_api", "UVPacking"): (
        "BooleanSuccess",
        (
            "UVPacking(_bAll: bool, _bFixScaleRatio: bool, _bAdvancedSearch: bool, "
            "_padding: float, _fidelity: int = 3, _roationAngleOptions: List[int] = [0]) -> bool",
        ),
    ),
    ("utility_api", "BakeUVTextureW"): (
        "ArtifactSet",
        (
            "BakeUVTextureW(arg0: str, arg1: Marvelous::ImportExportOption, "
            "arg2: bool) -> List[str]",
        ),
    ),
    ("utility_api", "ValidateCLOFileW"): (
        "GetterValue",
        ("ValidateCLOFileW(arg0: str) -> Dict[str, str]",),
    ),
}


def _load_md263_contracts():
    from .md263_return_contracts import (
        MD263_DOMAIN_VOID_ADAPTERS,
        MD263_EXTRA_SIGNATURES,
        MD263_SPECIAL_VOID_READBACKS,
    )

    return MD263_EXTRA_SIGNATURES, MD263_DOMAIN_VOID_ADAPTERS, MD263_SPECIAL_VOID_READBACKS


def _merge_md263_signatures():
    extra, _, _ = _load_md263_contracts()
    for key, (rule, sigs) in extra.items():
        if key not in _SIGNATURES:
            _SIGNATURES[key] = (rule, sigs)
        else:
            prev_rule, prev_sigs = _SIGNATURES[key]
            merged = tuple(dict.fromkeys((*prev_sigs, *sigs)))
            _SIGNATURES[key] = (prev_rule, merged)


_merge_md263_signatures()


def resolve_return_contract(module, function, signature_text):
    """Resolve only a code-owned exact native signature, independent of call expect."""
    rule, signatures = _SIGNATURES.get((module, function), ("Unresolved", ()))
    observed = {
        re.sub(r"^\d+\.\s*", "", line.strip()) for line in (signature_text or "").splitlines()
    }
    if (
        function.startswith(("Get", "Is"))
        and module in {"pattern_api", "fabric_api", "utility_api", "export_api", "import_api"}
        and any(line.startswith(function + "(") and " -> " in line for line in observed)
    ):
        return "GetterValue"
    return rule if observed.intersection(signatures) else "Unresolved"


def return_contract_available(module, function, rule):
    if rule == "Unresolved":
        return False
    if rule in {"VoidReadback", "BoolOrVoidReadback"}:
        _, domain_adapters, special_voids = _load_md263_contracts()
        key = (module, function)
        return key in _SETTER_READBACKS or key in domain_adapters or key in special_voids
    return True


def _prepare_special_void_readback(operation, kind, import_module):
    args = operation.get("args", [])
    kwargs = operation.get("kwargs", {})

    if kind in {
        "pattern_count_decrement",
        "pattern_count_increment",
        "pattern_count_zero",
        "pattern_count_stable",
    }:
        pat = import_module("pattern_api")
        before = pat.GetPatternCount()

        def verify(value):
            after = pat.GetPatternCount()
            if kind == "pattern_count_decrement":
                ok = value is None and type(after) is int and after == before - 1
            elif kind == "pattern_count_increment":
                ok = value is None and type(after) is int and after > before
            elif kind == "pattern_count_zero":
                ok = value is None and after == 0
            else:
                ok = value is None and type(after) is int and after == before
            return {
                "state": "passed" if ok else "failed",
                "reason_code": None if ok else "READBACK_MISMATCH",
                "before": before,
                "after": after,
            }

        return verify

    if kind == "arrangement_of_pattern":
        pat = import_module("pattern_api")
        pidx = args[0] if args else kwargs.get("arg0")
        if type(pidx) is not int or pidx < 0:
            raise ValueError("READBACK_TARGET_UNRESOLVED")
        before = pat.GetArrangementOfPattern(pidx)

        def verify(value):
            after = pat.GetArrangementOfPattern(pidx)
            ok = value is None and isinstance(after, dict)
            return {
                "state": "passed" if ok else "failed",
                "reason_code": None if ok else "READBACK_MISMATCH",
                "before": before,
                "after": after,
            }

        return verify

    if kind.startswith("pattern_bool_getter:"):
        getter_name = kind.split(":", 1)[1]
        pat = import_module("pattern_api")
        pidx = args[0] if args else kwargs.get("arg0")
        expected = args[1] if len(args) > 1 else kwargs.get("arg1")
        if type(pidx) is not int or pidx < 0 or type(expected) is not bool:
            raise ValueError("READBACK_TARGET_UNRESOLVED")
        getter = getattr(pat, getter_name)

        def verify(value):
            observed = getter(pidx)
            ok = value is None and type(observed) is bool and observed == expected
            return {
                "state": "passed" if ok else "failed",
                "reason_code": None if ok else "READBACK_MISMATCH",
                "expected": expected,
                "observed": observed,
            }

        return verify

    if kind == "avatar_count_stable":
        exp = import_module("export_api")
        before = exp.GetAvatarCount()

        def verify(value):
            after = exp.GetAvatarCount()
            ok = value is None and type(after) is int and after == before
            return {
                "state": "passed" if ok else "failed",
                "reason_code": None if ok else "READBACK_MISMATCH",
                "before": before,
                "after": after,
            }

        return verify

    if kind == "avatar_properties_readback":
        util = import_module("utility_api")
        aidx = args[0] if args else kwargs.get("arg0")
        if type(aidx) is not int or aidx < 0:
            raise ValueError("READBACK_TARGET_UNRESOLVED")

        def verify(value):
            after = util.GetAvatarProperties(aidx)
            ok = value is None and isinstance(after, dict)
            return {
                "state": "passed" if ok else "failed",
                "reason_code": None if ok else "READBACK_MISMATCH",
            }

        return verify

    if kind.startswith("avatar_float_getter:"):
        import math

        getter_name = kind.split(":", 1)[1]
        util = import_module("utility_api")
        aidx = args[0] if args else kwargs.get("arg0")
        expected = args[1] if len(args) > 1 else kwargs.get("arg1")
        if (
            type(aidx) is not int
            or aidx < 0
            or type(expected) not in (int, float)
            or not math.isfinite(expected)
        ):
            raise ValueError("READBACK_TARGET_UNRESOLVED")
        getter = getattr(util, getter_name)

        def verify(value):
            observed = getter(aidx)
            ok = (
                value is None
                and type(observed) in (int, float)
                and math.isfinite(observed)
                and math.isclose(observed, expected, rel_tol=1e-3, abs_tol=1e-2)
            )
            return {
                "state": "passed" if ok else "failed",
                "reason_code": None if ok else "READBACK_MISMATCH",
                "expected": expected,
                "observed": observed,
            }

        return verify

    if kind.startswith("avatar_list_getter:"):
        getter_name = kind.split(":", 1)[1]
        util = import_module("utility_api")
        aidx = args[1] if len(args) > 1 else kwargs.get("arg1")
        if type(aidx) is not int or aidx < 0:
            raise ValueError("READBACK_TARGET_UNRESOLVED")
        getter = getattr(util, getter_name)

        def verify(value):
            observed = getter(aidx)
            ok = value is None and isinstance(observed, (list, tuple))
            return {
                "state": "passed" if ok else "failed",
                "reason_code": None if ok else "READBACK_MISMATCH",
            }

        return verify

    if kind == "avatar_opacity_maps_readback":
        util = import_module("utility_api")

        def verify(value):
            observed = util.GetAvatarOpacityMaps()
            ok = value is None and isinstance(observed, (list, tuple))
            return {
                "state": "passed" if ok else "failed",
                "reason_code": None if ok else "READBACK_MISMATCH",
            }

        return verify

    return None


def prepare_void_return(operation, rule, import_module):
    """Prepare pre-mutation domain/special readbacks for VoidReadback operations.

    Returns a callable ``verify(value) -> dict`` if the operation uses a pre-captured
    readback adapter, or ``None`` when standard post-call ``verify_void_return`` applies.
    """
    if rule not in {"VoidReadback", "BoolOrVoidReadback"}:
        return None
    key = (operation.get("module"), operation.get("function"))
    if key in _SETTER_READBACKS:
        return None
    _, domain_adapters, special_voids = _load_md263_contracts()
    adapter = domain_adapters.get(key)
    if adapter is not None:
        from .domain_readbacks import prepare_domain_readback

        try:
            readback = prepare_domain_readback(
                {"kind": "api", **operation}, adapter, import_module, {}
            )
        except Exception as error:
            err_msg = str(error)
            return lambda _value: {"state": "unavailable", "reason_code": err_msg}

        def verify_domain(value):
            res = readback(value)
            matched = bool(res.get("matched"))
            return {
                "state": "passed" if matched else "failed",
                "reason_code": None if matched else "READBACK_MISMATCH",
                "adapter": adapter,
                "changed": bool(res.get("changed", matched)),
                "observation": res.get("observation"),
            }

        return verify_domain

    special = special_voids.get(key)
    if special is not None:
        try:
            return _prepare_special_void_readback(operation, special, import_module)
        except Exception as error:
            err_msg = str(error)
            return lambda _value: {"state": "unavailable", "reason_code": err_msg}
    return None


_SETTER_READBACKS = {
    ("utility_api", "SetSimulationQuality"): (
        "GetSimulationQuality",
        "GetSimulationQuality() -> Tuple[int, int]",
        "quality_pair",
    ),
    ("pattern_api", "SetPatternPieceName"): (
        "GetPatternPieceName",
        "GetPatternPieceName(arg0: int) -> str",
        "str",
    ),
    ("pattern_api", "SetPatternLayer"): (
        "GetPatternLayer",
        "GetPatternLayer(arg0: int) -> int",
        "int",
    ),
    ("pattern_api", "SetParticleDistanceOfPattern"): (
        "GetParticleDistanceOfPattern",
        "GetParticleDistanceOfPattern(arg0: int) -> float",
        "float",
    ),
    ("pattern_api", "SetPatternPieceGrainDirection"): (
        "GetPatternPieceGrainDirection",
        "GetPatternPieceGrainDirection(arg0: int) -> float",
        "angle_mod360",
    ),
    ("pattern_api", "SetMeshTypeW"): (
        "GetMeshCountByType",
        "GetMeshCountByType(arg0: int) -> Dict[str, str]",
        "mesh_type",
    ),
    ("fabric_api", "SetFabricNameW"): (
        "GetFabricNameW",
        "GetFabricNameW(arg0: int) -> str",
        "str",
    ),
    ("fabric_api", "SetMetalness"): (
        "GetMetalness",
        "GetMetalness(arg0: int, arg1: int) -> float",
        "indexed2_float",
    ),
    ("fabric_api", "SetNormalMapIntensity"): (
        "GetNormalMapIntensity",
        "GetNormalMapIntensity(arg0: int, arg1: int) -> float",
        "indexed2_float",
    ),
    ("fabric_api", "SetOpacityIntensity"): (
        "GetOpacityIntensity",
        "GetOpacityIntensity(arg0: int, arg1: int) -> float",
        "indexed2_float",
    ),
    ("fabric_api", "SetReflectionRoughness"): (
        "GetReflectionRoughness",
        "GetReflectionRoughness(arg0: int, arg1: int) -> float",
        "indexed2_float",
    ),
    ("fabric_api", "SetReflectionIntensity"): (
        "GetReflectionIntensity",
        "GetReflectionIntensity(arg0: int, arg1: int) -> float",
        "indexed2_float",
    ),
    ("fabric_api", "SetMaterialType"): (
        "GetMaterialType",
        "GetMaterialType(arg0: int, arg1: int) -> int",
        "indexed2_int",
    ),
    ("utility_api", "SetWindActive"): (
        "GetWindActive",
        "GetWindActive() -> bool",
        "global_bool",
    ),
    ("utility_api", "SetStartAnimationFrame"): (
        "GetStartAnimationFrame",
        "GetStartAnimationFrame() -> float",
        "global_float",
    ),
    ("utility_api", "SetEndAnimationFrame"): (
        "GetEndAnimationFrame",
        "GetEndAnimationFrame() -> float",
        "global_float",
    ),
    ("utility_api", "SetCurrentAnimationFrame"): (
        "GetCurrentAnimationFrame",
        "GetCurrentAnimationFrame() -> float",
        "global_float",
    ),
    ("utility_api", "RunAnimationRecording"): (
        "GetAnimationLayerFrameRange",
        "GetAnimationLayerFrameRange(arg0: int) -> Tuple[float, float]",
        "animation_layer_range",
    ),
    ("utility_api", "SetTopStitchNumberOfLines"): (
        "GetTopStitchNumberOfLines",
        "GetTopStitchNumberOfLines(arg0: int, arg1: int) -> int",
        "indexed2_int",
    ),
    ("utility_api", "SetTopStitchWidthValue"): (
        "GetTopStitchWidthValue",
        "GetTopStitchWidthValue(arg0: int, arg1: int) -> float",
        "indexed2_float",
    ),
    ("utility_api", "SetTopStitchDistanceValue"): (
        "GetTopStitchDistanceValue",
        "GetTopStitchDistanceValue(arg0: int, arg1: int) -> float",
        "indexed2_float",
    ),
    ("utility_api", "SetTopStitchOpacity"): (
        "GetTopStitchOpacity",
        "GetTopStitchOpacity(arg0: int, arg1: int) -> int",
        "indexed2_int",
    ),
    ("utility_api", "SetTopStitchName"): (
        "GetTopStitchName",
        "GetTopStitchName(arg0: int) -> str",
        "str",
    ),
}


def verify_void_return(operation, value, rule, import_module, invoke):
    """Narrow setter/getter comparison, never treat a void return as effect evidence."""
    if rule != "VoidReadback" or value is not None:
        return {"state": "unavailable", "reason_code": "READBACK_UNAVAILABLE"}
    binding = _SETTER_READBACKS.get((operation["module"], operation["function"]))
    if not binding:
        return {"state": "unavailable", "reason_code": "READBACK_UNAVAILABLE"}
    getter, signature, kind = binding
    module = import_module(operation["module"])
    native = getattr(module, getter, None)
    lines = {
        re.sub(r"^\d+\.\s*", "", line.strip())
        for line in (getattr(native, "__doc__", "") or "").splitlines()
    }
    if not callable(native) or signature not in lines:
        return {"state": "unavailable", "reason_code": "READBACK_SIGNATURE_UNRESOLVED"}
    args, kwargs = operation.get("args", []), operation.get("kwargs", {})
    if kind == "global_bool":
        expected = args[0] if args else kwargs.get("arg0")
        if type(expected) is not bool:
            return {"state": "unavailable", "reason_code": "READBACK_TARGET_UNRESOLVED"}
        observed = invoke(
            {"module": operation["module"], "function": getter, "args": [], "kwargs": {}}
        )
        good = type(observed) is bool and observed == expected
        return {
            "state": "passed" if good else "failed",
            "getter": getter,
            "target": None,
            "expected": expected,
            "observed": observed,
            "reason_code": None if good else "READBACK_MISMATCH",
        }
    if kind == "global_float":
        import math

        expected = args[0] if args else kwargs.get("arg0")
        if type(expected) not in (int, float) or not math.isfinite(expected):
            return {"state": "unavailable", "reason_code": "READBACK_TARGET_UNRESOLVED"}
        observed = invoke(
            {"module": operation["module"], "function": getter, "args": [], "kwargs": {}}
        )
        good = (
            type(observed) in (int, float)
            and math.isfinite(observed)
            and math.isclose(observed, expected, rel_tol=1e-4, abs_tol=1e-3)
        )
        return {
            "state": "passed" if good else "failed",
            "getter": getter,
            "target": None,
            "expected": expected,
            "observed": observed,
            "reason_code": None if good else "READBACK_MISMATCH",
        }
    if kind == "animation_layer_range":
        import math

        start_f = args[0] if args else kwargs.get("arg0")
        end_f = args[1] if len(args) > 1 else kwargs.get("arg1")
        if (
            type(start_f) not in (int, float)
            or type(end_f) not in (int, float)
            or not math.isfinite(start_f)
            or not math.isfinite(end_f)
        ):
            return {"state": "unavailable", "reason_code": "READBACK_TARGET_UNRESOLVED"}
        observed = invoke(
            {"module": operation["module"], "function": getter, "args": [0], "kwargs": {}}
        )
        good = (
            type(observed) in (tuple, list)
            and len(observed) == 2
            and all(type(v) in (int, float) and math.isfinite(v) for v in observed)
            and observed[0] <= start_f + 1e-3
            and observed[1] >= end_f - 1e-3
        )
        return {
            "state": "passed" if good else "failed",
            "getter": getter,
            "target": 0,
            "expected": [start_f, end_f],
            "observed": list(observed) if type(observed) in (tuple, list) else observed,
            "reason_code": None if good else "READBACK_MISMATCH",
        }
    if kind in {"indexed2_float", "indexed2_int"}:
        target0 = args[0] if args else kwargs.get("arg0")
        target1 = args[1] if len(args) > 1 else kwargs.get("arg1")
        expected = args[2] if len(args) > 2 else kwargs.get("arg2")
        if type(target0) is not int or target0 < 0 or type(target1) is not int or target1 < 0:
            return {"state": "unavailable", "reason_code": "READBACK_TARGET_UNRESOLVED"}
        observed = invoke(
            {
                "module": operation["module"],
                "function": getter,
                "args": [target0, target1],
                "kwargs": {},
            }
        )
        if kind == "indexed2_float":
            import math

            good = (
                type(observed) in (int, float)
                and type(expected) in (int, float)
                and math.isfinite(observed)
                and math.isfinite(expected)
                and math.isclose(observed, expected, rel_tol=1e-4, abs_tol=1e-3)
            )
        else:
            good = type(observed) is int and type(expected) is int and observed == expected
        return {
            "state": "passed" if good else "failed",
            "getter": getter,
            "target": [target0, target1],
            "expected": expected,
            "observed": observed,
            "reason_code": None if good else "READBACK_MISMATCH",
        }
    target = args[0] if args else kwargs.get("arg0")
    expected = args[1] if len(args) > 1 else kwargs.get("arg1")
    if type(target) is not int or target < 0:
        return {"state": "unavailable", "reason_code": "READBACK_TARGET_UNRESOLVED"}
    quality_pair = kind == "quality_pair"
    observed = invoke(
        {
            "module": operation["module"],
            "function": getter,
            "args": [] if quality_pair else [target],
            "kwargs": {},
        }
    )
    if quality_pair:
        expected = [target, expected]
        good = (
            type(observed) in (tuple, list)
            and len(observed) == 2
            and all(type(v) is int for v in (*observed, *expected))
            and list(observed) == expected
        )
    elif kind == "mesh_type":
        good = (
            isinstance(observed, dict)
            and isinstance(expected, str)
            and str(observed.get("Mesh Type", "")).strip().lower() == expected.strip().lower()
        )
    elif kind == "angle_mod360":
        import math

        good = (
            type(observed) in (int, float)
            and type(expected) in (int, float)
            and math.isfinite(observed)
            and math.isfinite(expected)
            and abs((observed - expected + 180.0) % 360.0 - 180.0) <= 1e-4
        )
    elif kind == "float":
        import math

        good = (
            type(observed) in (int, float)
            and type(expected) in (int, float)
            and math.isfinite(observed)
            and math.isfinite(expected)
            and math.isclose(observed, expected, rel_tol=1e-6, abs_tol=1e-6)
        )
    else:
        good = type(observed).__name__ == kind and type(expected).__name__ == kind
        good = good and observed == expected
    return {
        "state": "passed" if good else "failed",
        "getter": getter,
        "target": target,
        "expected": expected,
        "observed": observed,
        "reason_code": None if good else "READBACK_MISMATCH",
    }


SEAMLINE_PAIR_RESULT_CODES = {
    0: "SEAMLINE_PAIR_SUCCESS",
    1: "SEAMLINE_PAIR_ERROR_NO_PATTERN_EDITOR",
    2: "SEAMLINE_PAIR_ERROR_INVALID_PATTERN",
    3: "SEAMLINE_PAIR_ERROR_INVALID_LINE",
    4: "SEAMLINE_PAIR_ERROR_INVALID_INNER_SHAPE",
    5: "SEAMLINE_PAIR_ERROR_RATIO_OUT_OF_RANGE",
    6: "SEAMLINE_PAIR_ERROR_EMPTY_SEGMENT",
    7: "SEAMLINE_PAIR_ERROR_CREATE_FAILED",
}


def _result(api_outcome, reason_code=None):
    return {"api_outcome": api_outcome, "reason_code": reason_code}


def evaluate_api_return(value, rule):
    """False, zero, empty collections and void mean different things per binding."""
    if rule == "GetterValue":
        return _result("success")
    if rule == "JSONStatusSuccess":
        from .graphic_catalog import graphic_json_status

        status = graphic_json_status(value)
        if status is None:
            return _result("unknown", "RETURN_STATUS_UNRESOLVED")
        if status.lower() == "success":
            return _result("success")
        if status.lower() in {"error", "failed", "failure"}:
            return _result("failed", "API_REPORTED_FAILURE")
        return _result("unknown", "RETURN_STATUS_UNRESOLVED")
    if rule == "JsonSuccessPayload":
        from .codec import CodecError, loads

        if type(value) is not str or not value.strip():
            return _result("unknown", "RETURN_STATUS_UNRESOLVED")
        try:
            parsed = loads(value)
        except (CodecError, ValueError):
            return _result("unknown", "RETURN_STATUS_UNRESOLVED")
        if type(parsed) is dict:
            status = parsed.get("status") or parsed.get("result")
            if type(status) is str:
                low = status.lower()
                if low in {"success", "ok"}:
                    return _result("success")
                if low in {"error", "failed", "failure"}:
                    return _result("failed", "API_REPORTED_FAILURE")
            if type(parsed.get("success")) is bool:
                return (
                    _result("success")
                    if parsed["success"]
                    else _result("failed", "API_REPORTED_FAILURE")
                )
            if parsed.get("error"):
                return _result("failed", "API_REPORTED_FAILURE")
            return _result("success")
        if type(parsed) is list:
            return _result("success")
        return _result("unknown", "RETURN_STATUS_UNRESOLVED")
    if rule == "SeamlineResultCode":
        if type(value) is not int:
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        if value == 0:
            return _result("success")
        return _result(
            "failed", SEAMLINE_PAIR_RESULT_CODES.get(value, f"SEAMLINE_PAIR_ERROR_{value}")
        )
    if rule == "BooleanSuccess":
        if type(value) is not bool:
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        return _result("success" if value else "failed", None if value else "API_REPORTED_FAILURE")
    if rule == "NonNegativeIndex":
        if type(value) is not int:  # bool is deliberately excluded
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        return _result(
            "success" if value >= 0 else "failed", None if value >= 0 else "INVALID_RETURN_INDEX"
        )
    if rule == "ZeroSuccess":
        if type(value) is not int:
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        return _result(
            "success" if value == 0 else "failed", None if value == 0 else "API_REPORTED_FAILURE"
        )
    if rule == "NonEmptyPath":
        if type(value) is not str:
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        stripped = value.strip()
        if not stripped or "\x00" in value:
            return _result("failed", "EMPTY_RETURN_PATH")
        low = stripped.lower()
        if low.startswith(("failed ", "failed:", "error:", "error ")):
            return _result("failed", "API_REPORTED_FAILURE")
        return _result("success")
    if rule in {"ArtifactSet", "NestedPathList"}:
        if type(value) not in (list, tuple):
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        # Nested path arrays are documented (e.g. snapshot3D). Limit inspection even
        # before the codec's independent wire limits; never touch the filesystem.
        pending = [(value, 0)]
        paths = []
        nodes = 0
        while pending:
            child, depth = pending.pop()
            nodes += 1
            if depth > 32 or nodes > 100_000:
                return _result("unknown", "RETURN_LIMIT_EXCEEDED")
            if type(child) in (tuple, list):
                if not child:
                    return _result("failed", "EMPTY_ARTIFACT_SET")
                pending.extend((item, depth + 1) for item in child)
            elif type(child) is str and child.strip() and "\x00" not in child:
                paths.append(child)
            else:
                return _result("failed", "INVALID_ARTIFACT_PATH")
        return _result("success" if paths else "failed", None if paths else "EMPTY_ARTIFACT_SET")
    if rule == "BoolOrVoidReadback":
        if type(value) is bool:
            return _result(
                "success" if value else "failed",
                None if value else "API_REPORTED_FAILURE",
            )
        if value is None:
            return _result("unknown", "READBACK_REQUIRED")
        return _result("unknown", "RETURN_TYPE_MISMATCH")
    if rule == "VoidReadback":
        if value is not None:
            return _result("unknown", "RETURN_TYPE_MISMATCH")
        return _result("unknown", "READBACK_REQUIRED")
    return _result("unknown", "CONTRACT_UNRESOLVED")
