"""Verbatim MD 2026.1.263 operational return contracts & domain readback map.

Stdlib-only module bundled into the MD host alongside shared/api_returns.py.
Bridges all WP-2..WP-9 BindingSpec return contracts and reviewed
shared/domain_readbacks.py adapters into the ordinary authoring dispatcher.
"""

from __future__ import annotations

MD263_EXTRA_SIGNATURES: dict[tuple[str, str], tuple[str, tuple[str, ...]]] = {
    ('export_api', 'ExportAVTW'): (
        'NonEmptyPath',
        (
            'ExportAVTW(arg0: str) -> str',
        ),
    ),
    ('export_api', 'ExportAlembicW'): (
        'ArtifactSet',
        (
            'ExportAlembicW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]',
        ),
    ),
    ('export_api', 'ExportAnimationVideoW'): (
        'NonEmptyPath',
        (
            'ExportAnimationVideoW(arg0: str) -> str',
            'ExportAnimationVideoW(arg0: str, arg1: Marvelous::VideoExportOption) -> str',
        ),
    ),
    ('export_api', 'ExportCustomViewSnapshotW'): (
        'ArtifactSet',
        (
            (
                'ExportCustomViewSnapshotW(_targetFolderPath: str, _width: int, _height: int,'
                " _outputPrefix: str = '') -> List[str]"
            ),
        ),
    ),
    ('export_api', 'ExportFBXW'): (
        'ArtifactSet',
        (
            'ExportFBXW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]',
        ),
    ),
    ('export_api', 'ExportOBJW'): (
        'ArtifactSet',
        (
            'ExportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]',
        ),
    ),
    ('export_api', 'ExportPoseW'): (
        'NonEmptyPath',
        (
            'ExportPoseW(arg0: str) -> str',
        ),
    ),
    ('export_api', 'ExportRenderingImageForCustomView'): (
        'NonEmptyPath',
        (
            'ExportRenderingImageForCustomView(arg0: str, arg1: int, arg2: int) -> str',
            'ExportRenderingImageForCustomView(arg0: str, arg1: str, arg2: int) -> str',
        ),
    ),
    ('export_api', 'ExportRenderingImageForZcmrFile'): (
        'NonEmptyPath',
        (
            'ExportRenderingImageForZcmrFile(arg0: str, arg1: str, arg2: int) -> str',
        ),
    ),
    ('export_api', 'ExportSnapshot2D'): (
        'ArtifactSet',
        (
            'ExportSnapshot2D(arg0: str, arg1: int) -> List[str]',
        ),
    ),
    ('export_api', 'ExportSnapshot3DW'): (
        'NestedPathList',
        (
            'ExportSnapshot3DW(arg0: str) -> List[List[str]]',
        ),
    ),
    ('export_api', 'ExportStdViewImage'): (
        'NonEmptyPath',
        (
            (
                'ExportStdViewImage(arg0: int, arg1: str, arg2: int, arg3: int, arg4: int, ar'
                'g5: bool) -> str'
            ),
        ),
    ),
    ('export_api', 'ExportThumbnail2D'): (
        'NonEmptyPath',
        (
            'ExportThumbnail2D(arg0: str) -> str',
        ),
    ),
    ('export_api', 'ExportThumbnail3DW'): (
        'NonEmptyPath',
        (
            'ExportThumbnail3DW(arg0: str) -> str',
        ),
    ),
    ('export_api', 'ExportTopStitchStyle'): (
        'NonEmptyPath',
        (
            'ExportTopStitchStyle(arg0: str, arg1: int) -> str',
        ),
    ),
    ('export_api', 'ExportTurntableImages'): (
        'ArtifactSet',
        (
            (
                'ExportTurntableImages(_filePath: str, _numberOfImages: int, _width: int = 25'
                '00, _height: int = 2500, _startIndex: int = 0) -> List[str]'
            ),
            'ExportTurntableImages(arg0: int) -> List[str]',
        ),
    ),
    ('export_api', 'ExportTurntableImagesW'): (
        'ArtifactSet',
        (
            (
                'ExportTurntableImagesW(_filePath: str, _numberOfImages: int, _width: int = 2'
                '500, _height: int = 2500, _startIndex: int = 0) -> List[str]'
            ),
        ),
    ),
    ('export_api', 'ExportTurntableVideoW'): (
        'NonEmptyPath',
        (
            'ExportTurntableVideoW(arg0: str) -> str',
        ),
    ),
    ('export_api', 'ExportUSDW'): (
        'ArtifactSet',
        (
            (
                'ExportUSDW(arg0: str, arg1: Marvelous::ImportExportOption, arg2: Marvelous::'
                'ExportUSDOption) -> List[str]'
            ),
        ),
    ),
    ('export_api', 'ExportZCMR'): (
        'ArtifactSet',
        (
            'ExportZCMR(arg0: str) -> List[str]',
        ),
    ),
    ('export_api', 'ExportZPacW'): (
        'NonEmptyPath',
        (
            'ExportZPacW(arg0: str) -> str',
        ),
    ),
    ('export_api', 'ExportZPrjW'): (
        'NonEmptyPath',
        (
            'ExportZPrjW(arg0: str, arg1: bool) -> str',
        ),
    ),
    ('export_api', 'GenerateZcmrFrom3DWindow'): (
        'ArtifactSet',
        (
            'GenerateZcmrFrom3DWindow(arg0: str, arg1: bool) -> List[str]',
        ),
    ),
    ('export_api', 'GetAvatarCount'): (
        'GetterValue',
        (
            'GetAvatarCount() -> int',
        ),
    ),
    ('export_api', 'GetAvatarGenderList'): (
        'GetterValue',
        (
            'GetAvatarGenderList() -> List[int]',
        ),
    ),
    ('export_api', 'GetAvatarNameListW'): (
        'GetterValue',
        (
            'GetAvatarNameListW() -> List[str]',
        ),
    ),
    ('fabric_api', 'AddFabricW'): (
        'NonNegativeIndex',
        (
            'AddFabricW(arg0: str) -> int',
        ),
    ),
    ('fabric_api', 'AddTextureToPatterns'): (
        'JsonSuccessPayload',
        (
            (
                'AddTextureToPatterns(_imageFilePath: str, _colorwayIndex: int, _fabricIndex:'
                ' int, _styleChipIndex: int, _aopMode: int = 0, _materialSide: int = 0) -> st'
                'r'
            ),
        ),
    ),
    ('fabric_api', 'AssignFabricToPattern'): (
        'BooleanSuccess',
        (
            'AssignFabricToPattern(arg0: int, arg1: int, arg2: int) -> bool',
        ),
    ),
    ('fabric_api', 'AutoGenerateFabricDisplacementMap'): (
        'VoidReadback',
        (
            'AutoGenerateFabricDisplacementMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'AutoGenerateFabricNormalMap'): (
        'VoidReadback',
        (
            'AutoGenerateFabricNormalMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'AutoGenerateFabricOpacityMap'): (
        'VoidReadback',
        (
            'AutoGenerateFabricOpacityMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'AutoGenerateFabricRoughnessMap'): (
        'VoidReadback',
        (
            'AutoGenerateFabricRoughnessMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'CombineZfab'): (
        'VoidReadback',
        (
            'CombineZfab(arg0: str, arg1: str, arg2: str) -> None',
        ),
    ),
    ('fabric_api', 'CreateZfabFromTextures'): (
        'BooleanSuccess',
        (
            (
                'CreateZfabFromTextures(arg0: str, arg1: str, arg2: str, arg3: str, arg4: str'
                ', arg5: str, arg6: str) -> bool'
            ),
        ),
    ),
    ('fabric_api', 'DeleteFabric'): (
        'BooleanSuccess',
        (
            'DeleteFabric(arg0: int) -> bool',
        ),
    ),
    ('fabric_api', 'DeleteFabricDisplacementMap'): (
        'VoidReadback',
        (
            'DeleteFabricDisplacementMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'DeleteFabricNormalMap'): (
        'VoidReadback',
        (
            'DeleteFabricNormalMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'DeleteFabricOpacityMap'): (
        'VoidReadback',
        (
            'DeleteFabricOpacityMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'DeleteFabricRoughnessMap'): (
        'VoidReadback',
        (
            'DeleteFabricRoughnessMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'ExportZFabW'): (
        'NonEmptyPath',
        (
            'ExportZFabW(arg0: str, arg1: int) -> str',
        ),
    ),
    ('fabric_api', 'GetAPIMetaDataFromFileW'): (
        'GetterValue',
        (
            'GetAPIMetaDataFromFileW(arg0: str) -> str',
        ),
    ),
    ('fabric_api', 'GetBaseTextureMapImageFilePathW'): (
        'GetterValue',
        (
            'GetBaseTextureMapImageFilePathW() -> str',
            'GetBaseTextureMapImageFilePathW(arg0: int) -> str',
        ),
    ),
    ('fabric_api', 'GetCurrentFabricIndex'): (
        'GetterValue',
        (
            'GetCurrentFabricIndex() -> int',
        ),
    ),
    ('fabric_api', 'GetDisplacementMapImageFilePathW'): (
        'GetterValue',
        (
            'GetDisplacementMapImageFilePathW() -> str',
            'GetDisplacementMapImageFilePathW(arg0: int) -> str',
        ),
    ),
    ('fabric_api', 'GetFabricCount'): (
        'GetterValue',
        (
            'GetFabricCount(_bCurrentColorway: bool = True) -> int',
        ),
    ),
    ('fabric_api', 'GetFabricIndexForPattern'): (
        'GetterValue',
        (
            'GetFabricIndexForPattern(arg0: int) -> int',
        ),
    ),
    ('fabric_api', 'GetFabricIndexW'): (
        'GetterValue',
        (
            'GetFabricIndexW(arg0: str) -> int',
        ),
    ),
    ('fabric_api', 'GetFabricInfoW'): (
        'GetterValue',
        (
            'GetFabricInfoW(arg0: int) -> str',
        ),
    ),
    ('fabric_api', 'GetFabricInformationW'): (
        'GetterValue',
        (
            'GetFabricInformationW(arg0: int) -> Dict[str, str]',
        ),
    ),
    ('fabric_api', 'GetFabricLength'): (
        'GetterValue',
        (
            'GetFabricLength(arg0: int) -> float',
        ),
    ),
    ('fabric_api', 'GetFabricNameW'): (
        'GetterValue',
        (
            'GetFabricNameW(arg0: int) -> str',
        ),
    ),
    ('fabric_api', 'GetFabricPBRMaterialBaseColor'): (
        'GetterValue',
        (
            (
                'GetFabricPBRMaterialBaseColor(arg0: int, arg1: int) -> Tuple[float, float, f'
                'loat, float]'
            ),
        ),
    ),
    ('fabric_api', 'GetFabricStyleNameList'): (
        'GetterValue',
        (
            'GetFabricStyleNameList() -> List[str]',
        ),
    ),
    ('fabric_api', 'GetFabricTextureMappingType'): (
        'GetterValue',
        (
            'GetFabricTextureMappingType(arg0: int) -> int',
        ),
    ),
    ('fabric_api', 'GetFirstFabricTextureNameW'): (
        'GetterValue',
        (
            'GetFirstFabricTextureNameW() -> str',
        ),
    ),
    ('fabric_api', 'GetMaterialType'): (
        'GetterValue',
        (
            'GetMaterialType(arg0: int, arg1: int) -> int',
        ),
    ),
    ('fabric_api', 'GetMetalness'): (
        'GetterValue',
        (
            'GetMetalness(arg0: int, arg1: int) -> float',
        ),
    ),
    ('fabric_api', 'GetMetalnessMapImageFilePathW'): (
        'GetterValue',
        (
            'GetMetalnessMapImageFilePathW() -> str',
            'GetMetalnessMapImageFilePathW(arg0: int) -> str',
        ),
    ),
    ('fabric_api', 'GetNormalMapImageFilePathW'): (
        'GetterValue',
        (
            'GetNormalMapImageFilePathW() -> str',
            'GetNormalMapImageFilePathW(arg0: int) -> str',
        ),
    ),
    ('fabric_api', 'GetNormalMapIntensity'): (
        'GetterValue',
        (
            'GetNormalMapIntensity(arg0: int, arg1: int) -> float',
        ),
    ),
    ('fabric_api', 'GetOpacityIntensity'): (
        'GetterValue',
        (
            'GetOpacityIntensity(arg0: int, arg1: int) -> float',
        ),
    ),
    ('fabric_api', 'GetOpacityMapImageFilePathW'): (
        'GetterValue',
        (
            'GetOpacityMapImageFilePathW() -> str',
            'GetOpacityMapImageFilePathW(arg0: int) -> str',
        ),
    ),
    ('fabric_api', 'GetPBRMaterialDisplacementMapValue'): (
        'GetterValue',
        (
            (
                'GetPBRMaterialDisplacementMapValue(arg0: int) -> Tuple[float, float, float, '
                'float, bool]'
            ),
        ),
    ),
    ('fabric_api', 'GetPrimaryFabric'): (
        'GetterValue',
        (
            'GetPrimaryFabric() -> int',
        ),
    ),
    ('fabric_api', 'GetReflectionIntensity'): (
        'GetterValue',
        (
            'GetReflectionIntensity(arg0: int, arg1: int) -> float',
        ),
    ),
    ('fabric_api', 'GetReflectionRoughness'): (
        'GetterValue',
        (
            'GetReflectionRoughness(arg0: int, arg1: int) -> float',
        ),
    ),
    ('fabric_api', 'GetRoughnessMapImageFilePathW'): (
        'GetterValue',
        (
            'GetRoughnessMapImageFilePathW() -> str',
            'GetRoughnessMapImageFilePathW(arg0: int) -> str',
        ),
    ),
    ('fabric_api', 'GetRoughnessType'): (
        'GetterValue',
        (
            'GetRoughnessType(arg0: int, arg1: int) -> int',
        ),
    ),
    ('fabric_api', 'GetRoughnessValueIntensity'): (
        'GetterValue',
        (
            'GetRoughnessValueIntensity(arg0: int, arg1: int) -> int',
        ),
    ),
    ('fabric_api', 'GetRoughnessValueMapIntensity'): (
        'GetterValue',
        (
            'GetRoughnessValueMapIntensity(arg0: int, arg1: int) -> int',
        ),
    ),
    ('fabric_api', 'GetUseSameColorAsFront'): (
        'GetterValue',
        (
            'GetUseSameColorAsFront(arg0: int, arg1: int) -> bool',
        ),
    ),
    ('fabric_api', 'GetUseSameMaterialAsFront'): (
        'GetterValue',
        (
            'GetUseSameMaterialAsFront(arg0: int, arg1: int) -> bool',
        ),
    ),
    ('fabric_api', 'ImportSubstanceFileAsFaceTypeW'): (
        'BooleanSuccess',
        (
            'ImportSubstanceFileAsFaceTypeW(arg0: int, arg1: str, arg2: str) -> bool',
        ),
    ),
    ('fabric_api', 'ImportSubstanceFileW'): (
        'BooleanSuccess',
        (
            'ImportSubstanceFileW(arg0: int, arg1: str) -> bool',
        ),
    ),
    ('fabric_api', 'IsRoughnessValueMapInvert'): (
        'GetterValue',
        (
            'IsRoughnessValueMapInvert(arg0: int, arg1: int) -> bool',
        ),
    ),
    ('fabric_api', 'ReplaceFabric'): (
        'BooleanSuccess',
        (
            'ReplaceFabric(arg0: int, arg1: str) -> bool',
        ),
    ),
    ('fabric_api', 'SetBaseTextureMapImageGivenFilePathW'): (
        'VoidReadback',
        (
            'SetBaseTextureMapImageGivenFilePathW(arg0: str) -> None',
            'SetBaseTextureMapImageGivenFilePathW(arg0: str, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'SetCurrentFabricIndex'): (
        'BooleanSuccess',
        (
            'SetCurrentFabricIndex(arg0: int) -> bool',
        ),
    ),
    ('fabric_api', 'SetDisplacementMapImageGivenFilePathW'): (
        'VoidReadback',
        (
            'SetDisplacementMapImageGivenFilePathW(arg0: str) -> None',
            'SetDisplacementMapImageGivenFilePathW(arg0: str, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'SetFabricInformationW'): (
        'VoidReadback',
        (
            'SetFabricInformationW(arg0: int, arg1: Dict[str, str]) -> None',
        ),
    ),
    ('fabric_api', 'SetFabricPBRMaterialBaseColor'): (
        'BooleanSuccess',
        (
            (
                'SetFabricPBRMaterialBaseColor(arg0: int, arg1: int, arg2: float, arg3: float'
                ', arg4: float, arg5: float) -> bool'
            ),
            'SetFabricPBRMaterialBaseColor(arg0: int, arg1: int, arg2: str) -> bool',
        ),
    ),
    ('fabric_api', 'SetMetalnessMapImageGivenFilePathW'): (
        'VoidReadback',
        (
            'SetMetalnessMapImageGivenFilePathW(arg0: str) -> None',
            'SetMetalnessMapImageGivenFilePathW(arg0: str, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'SetNormalMapImageGivenFilePathW'): (
        'VoidReadback',
        (
            'SetNormalMapImageGivenFilePathW(arg0: str) -> None',
            'SetNormalMapImageGivenFilePathW(arg0: str, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'SetOpacityMapImageGivenFilePathW'): (
        'VoidReadback',
        (
            'SetOpacityMapImageGivenFilePathW(arg0: str) -> None',
            'SetOpacityMapImageGivenFilePathW(arg0: str, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'SetPBRMaterialDisplacementMap'): (
        'BooleanSuccess',
        (
            'SetPBRMaterialDisplacementMap(arg0: int, arg1: str) -> bool',
        ),
    ),
    ('fabric_api', 'SetPBRMaterialDisplacementMapValue'): (
        'BooleanSuccess',
        (
            (
                'SetPBRMaterialDisplacementMapValue(arg0: int, arg1: float, arg2: float, arg3'
                ': float, arg4: float, arg5: bool) -> bool'
            ),
        ),
    ),
    ('fabric_api', 'SetRoughnessMapImageGivenFilePathW'): (
        'VoidReadback',
        (
            'SetRoughnessMapImageGivenFilePathW(arg0: str) -> None',
            'SetRoughnessMapImageGivenFilePathW(arg0: str, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'SetRoughnessType'): (
        'VoidReadback',
        (
            'SetRoughnessType(arg0: int, arg1: int, arg2: int) -> None',
        ),
    ),
    ('fabric_api', 'SetRoughnessValueIntensity'): (
        'VoidReadback',
        (
            'SetRoughnessValueIntensity(arg0: int, arg1: int, arg2: int) -> None',
        ),
    ),
    ('fabric_api', 'SetRoughnessValueMapIntensity'): (
        'VoidReadback',
        (
            'SetRoughnessValueMapIntensity(arg0: int, arg1: int, arg2: int) -> None',
        ),
    ),
    ('fabric_api', 'SetRoughnessValueMapInvert'): (
        'VoidReadback',
        (
            'SetRoughnessValueMapInvert(arg0: int, arg1: int, arg2: bool) -> None',
        ),
    ),
    ('fabric_api', 'SetSubstancePreset'): (
        'VoidReadback',
        (
            'SetSubstancePreset(arg0: int, arg1: int, arg2: int) -> None',
        ),
    ),
    ('fabric_api', 'SetSubstanceResolution'): (
        'VoidReadback',
        (
            'SetSubstanceResolution(arg0: int, arg1: int, arg2: int) -> None',
        ),
    ),
    ('fabric_api', 'SetTextureMapping'): (
        'VoidReadback',
        (
            'SetTextureMapping(arg0: int, arg1: int) -> None',
        ),
    ),
    ('fabric_api', 'SetUseSameColorAsFront'): (
        'VoidReadback',
        (
            'SetUseSameColorAsFront(arg0: int, arg1: int, arg2: bool) -> None',
        ),
    ),
    ('fabric_api', 'SetUseSameMaterialAsFront'): (
        'VoidReadback',
        (
            'SetUseSameMaterialAsFront(arg0: int, arg1: int, arg2: bool) -> None',
        ),
    ),
    ('fabric_api', 'TransformAOPOnFabric'): (
        'JsonSuccessPayload',
        (
            (
                'TransformAOPOnFabric(_aopMode: int, _colorwayIndex: int, _fabricIndex: int, '
                '_styleChipIndex: int, _transformOptions: Marvelous::TransformOptions, _mater'
                'ialSide: int = 0) -> str'
            ),
        ),
    ),
    ('import_api', 'ImportAlembic'): (
        'BooleanSuccess',
        (
            'ImportAlembic(arg0: str, arg1: Marvelous::ImportAlembicOption) -> bool',
        ),
    ),
    ('import_api', 'ImportAvatar'): (
        'BooleanSuccess',
        (
            'ImportAvatar(arg0: str, arg1: Marvelous::ImportExportOption) -> bool',
        ),
    ),
    ('import_api', 'ImportAvatarMeasurement'): (
        'BooleanSuccess',
        (
            (
                'ImportAvatarMeasurement(arg0: str, arg1: str, arg2: Marvelous::ImportExportO'
                'ption) -> bool'
            ),
        ),
    ),
    ('import_api', 'ImportFBXW'): (
        'BooleanSuccess',
        (
            'ImportFBXW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool',
        ),
    ),
    ('import_api', 'ImportFileW'): (
        'BooleanSuccess',
        (
            'ImportFileW(arg0: str) -> bool',
            'ImportFileW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool',
        ),
    ),
    ('import_api', 'ImportGraphicStyleFromImage'): (
        'BooleanSuccess',
        (
            'ImportGraphicStyleFromImage(arg0: str) -> bool',
        ),
    ),
    ('import_api', 'ImportMeasurement'): (
        'BooleanSuccess',
        (
            'ImportMeasurement(arg0: str) -> bool',
        ),
    ),
    ('import_api', 'ImportOBJW'): (
        'BooleanSuccess',
        (
            'ImportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool',
        ),
    ),
    ('import_api', 'ImportPoseW'): (
        'BooleanSuccess',
        (
            'ImportPoseW(arg0: str) -> bool',
            'ImportPoseW(arg0: str, arg1: bool, arg2: bool) -> bool',
        ),
    ),
    ('import_api', 'ImportTrim'): (
        'VoidReadback',
        (
            'ImportTrim(arg0: str, arg1: bool) -> None',
        ),
    ),
    ('import_api', 'ImportZpac'): (
        'BooleanSuccess',
        (
            'ImportZpac(arg0: str, arg1: Marvelous::ImportExportOption) -> bool',
        ),
    ),
    ('import_api', 'ImportZprjW'): (
        'BooleanSuccess',
        (
            'ImportZprjW(arg0: str, arg1: Marvelous::ImportZPRJOption) -> bool',
        ),
    ),
    ('pattern_api', 'ActivateAllPatterns'): (
        'BooleanSuccess',
        (
            'ActivateAllPatterns(arg0: bool, arg1: bool) -> bool',
        ),
    ),
    ('pattern_api', 'AddButtonHoleToPattern'): (
        'BooleanSuccess',
        (
            'AddButtonHoleToPattern(arg0: int, arg1: float, arg2: float, arg3: float) -> bool',
        ),
    ),
    ('pattern_api', 'AddButtonToPattern'): (
        'BooleanSuccess',
        (
            'AddButtonToPattern(arg0: int, arg1: float, arg2: float, arg3: float) -> bool',
        ),
    ),
    ('pattern_api', 'AddSeamlinePairGroup'): (
        'BooleanSuccess',
        (
            (
                'AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, arg3: int, arg4: bool,'
                ' arg5: bool) -> bool'
            ),
            (
                'AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int, '
                'arg5: bool, arg6: bool) -> bool'
            ),
            (
                'AddSeamlinePairGroup(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int, '
                'arg5: int, arg6: bool, arg7: bool) -> bool'
            ),
        ),
    ),
    ('pattern_api', 'AddSeamlinePairGroupPartial'): (
        'SeamlineResultCode',
        (
            (
                'AddSeamlinePairGroupPartial(arg0: int, arg1: int, arg2: float, arg3: float, '
                'arg4: bool, arg5: int, arg6: int, arg7: float, arg8: float, arg9: bool) -> i'
                'nt'
            ),
            (
                'AddSeamlinePairGroupPartial(arg0: int, arg1: int, arg2: float, arg3: float, '
                'arg4: bool, arg5: int, arg6: int, arg7: int, arg8: float, arg9: float, arg10'
                ': bool) -> int'
            ),
            (
                'AddSeamlinePairGroupPartial(arg0: int, arg1: int, arg2: int, arg3: float, ar'
                'g4: float, arg5: bool, arg6: int, arg7: int, arg8: int, arg9: float, arg10: '
                'float, arg11: bool) -> int'
            ),
        ),
    ),
    ('pattern_api', 'AddSeamlineTopstitch'): (
        'BooleanSuccess',
        (
            'AddSeamlineTopstitch(arg0: int, arg1: float, arg2: float, arg3: int) -> bool',
        ),
    ),
    ('pattern_api', 'AddSegmentTopstitch'): (
        'BooleanSuccess',
        (
            'AddSegmentTopstitch(arg0: int, arg1: int, arg2: int) -> bool',
        ),
    ),
    ('pattern_api', 'AttachPatternToAvatarMeasure'): (
        'JsonSuccessPayload',
        (
            'AttachPatternToAvatarMeasure(arg0: int, arg1: int, arg2: str) -> str',
        ),
    ),
    ('pattern_api', 'ConvertPatternJSONToCPX'): (
        'BooleanSuccess',
        (
            'ConvertPatternJSONToCPX(arg0: str, arg1: str) -> bool',
        ),
    ),
    ('pattern_api', 'CopyPatternPieceMove'): (
        'NonNegativeIndex',
        (
            'CopyPatternPieceMove(arg0: int, arg1: float, arg2: float) -> int',
        ),
    ),
    ('pattern_api', 'CopyPatternPiecePos'): (
        'NonNegativeIndex',
        (
            'CopyPatternPiecePos(arg0: int, arg1: float, arg2: float) -> int',
        ),
    ),
    ('pattern_api', 'CreateInternalShapeWithPoints'): (
        'NonNegativeIndex',
        (
            (
                'CreateInternalShapeWithPoints(arg0: int, arg1: List[Tuple[float, float, int]'
                '], arg2: bool) -> int'
            ),
        ),
    ),
    ('pattern_api', 'CreatePatternWithPoints'): (
        'NonNegativeIndex',
        (
            'CreatePatternWithPoints(arg0: List[Tuple[float, float, int]]) -> int',
        ),
    ),
    ('pattern_api', 'CutPatternAlongInternalShapes'): (
        'BooleanSuccess',
        (
            'CutPatternAlongInternalShapes(arg0: int, arg1: int, arg2: bool) -> bool',
        ),
    ),
    ('pattern_api', 'DeleteLine'): (
        'VoidReadback',
        (
            'DeleteLine(arg0: int, arg1: int) -> None',
        ),
    ),
    ('pattern_api', 'DeletePatternPiece'): (
        'VoidReadback',
        (
            'DeletePatternPiece(arg0: int) -> None',
        ),
    ),
    ('pattern_api', 'DeletePoint'): (
        'VoidReadback',
        (
            'DeletePoint(arg0: int, arg1: int) -> None',
        ),
    ),
    ('pattern_api', 'DistribueInternalLinesbetweenSegments'): (
        'VoidReadback',
        (
            (
                'DistribueInternalLinesbetweenSegments(arg0: int, arg1: List[int], arg2: int,'
                ' arg3: bool, arg4: bool, arg5: bool) -> None'
            ),
        ),
    ),
    ('pattern_api', 'DistributeButtonPairsOnEdge'): (
        'JsonSuccessPayload',
        (
            (
                'DistributeButtonPairsOnEdge(arg0: int, arg1: int, arg2: int, arg3: int, arg4'
                ': float, arg5: int, arg6: float, arg7: float, arg8: Marvelous::ButtonPairPla'
                'cementOption) -> str'
            ),
        ),
    ),
    ('pattern_api', 'ExportObjectBrowserMaterialsList'): (
        'GetterValue',
        (
            'ExportObjectBrowserMaterialsList() -> str',
        ),
    ),
    ('pattern_api', 'ExportPatternCPX'): (
        'BooleanSuccess',
        (
            'ExportPatternCPX(arg0: str) -> bool',
        ),
    ),
    ('pattern_api', 'FitPatternUVToUDIM'): (
        'BooleanSuccess',
        (
            'FitPatternUVToUDIM(_patternIndex: int, _udim: int, _fillRatio: float = 1.0) -> bool',
        ),
    ),
    ('pattern_api', 'FlipPatternNormal'): (
        'BooleanSuccess',
        (
            'FlipPatternNormal(arg0: List[int]) -> bool',
        ),
    ),
    ('pattern_api', 'FlipPatternPiece'): (
        'VoidReadback',
        (
            'FlipPatternPiece(arg0: int, arg1: bool, arg2: bool) -> None',
        ),
    ),
    ('pattern_api', 'GetAddlThicknessCollisionValue'): (
        'GetterValue',
        (
            'GetAddlThicknessCollisionValue(arg0: int) -> float',
        ),
    ),
    ('pattern_api', 'GetAllPatternToAvatarMeasures'): (
        'GetterValue',
        (
            'GetAllPatternToAvatarMeasures() -> List[Tuple[str, str]]',
        ),
    ),
    ('pattern_api', 'GetAllStitchProperty'): (
        'GetterValue',
        (
            'GetAllStitchProperty() -> str',
        ),
    ),
    ('pattern_api', 'GetArrangementList'): (
        'GetterValue',
        (
            'GetArrangementList() -> List[Dict[str, str]]',
        ),
    ),
    ('pattern_api', 'GetArrangementOfPattern'): (
        'GetterValue',
        (
            'GetArrangementOfPattern() -> List[Dict[str, str]]',
            'GetArrangementOfPattern(arg0: int) -> Dict[str, str]',
            'GetArrangementOfPattern(arg0: str) -> Dict[str, str]',
        ),
    ),
    ('pattern_api', 'GetBackUVExpansion'): (
        'GetterValue',
        (
            'GetBackUVExpansion(arg0: int) -> bool',
        ),
    ),
    ('pattern_api', 'GetBoundingBoxOfPattern'): (
        'GetterValue',
        (
            'GetBoundingBoxOfPattern() -> List[Dict[str, str]]',
            'GetBoundingBoxOfPattern(arg0: int) -> Dict[str, str]',
            'GetBoundingBoxOfPattern(arg0: str) -> Dict[str, str]',
        ),
    ),
    ('pattern_api', 'GetBoundingBoxOfPatternW'): (
        'GetterValue',
        (
            'GetBoundingBoxOfPatternW(arg0: str) -> Dict[str, str]',
        ),
    ),
    ('pattern_api', 'GetHiResTolerance'): (
        'GetterValue',
        (
            'GetHiResTolerance(arg0: int) -> List[float]',
        ),
    ),
    ('pattern_api', 'GetLineLength'): (
        'GetterValue',
        (
            'GetLineLength(arg0: int, arg1: int) -> float',
            'GetLineLength(arg0: int, arg1: int, arg2: int) -> float',
        ),
    ),
    ('pattern_api', 'GetLinkedPatternIndex'): (
        'GetterValue',
        (
            'GetLinkedPatternIndex(arg0: int) -> List[int]',
        ),
    ),
    ('pattern_api', 'GetLinkedPatternLists'): (
        'GetterValue',
        (
            'GetLinkedPatternLists() -> str',
        ),
    ),
    ('pattern_api', 'GetMeshCountByType'): (
        'GetterValue',
        (
            'GetMeshCountByType(arg0: int) -> Dict[str, str]',
            'GetMeshCountByType(arg0: str) -> Dict[str, str]',
        ),
    ),
    ('pattern_api', 'GetParticleDistanceOfPattern'): (
        'GetterValue',
        (
            'GetParticleDistanceOfPattern(arg0: int) -> float',
            'GetParticleDistanceOfPattern(arg0: str) -> float',
        ),
    ),
    ('pattern_api', 'GetPatternArchiveState'): (
        'GetterValue',
        (
            'GetPatternArchiveState(arg0: int) -> bool',
        ),
    ),
    ('pattern_api', 'GetPatternAssignedTopstitch'): (
        'GetterValue',
        (
            'GetPatternAssignedTopstitch(arg0: int) -> List[Dict[str, str]]',
        ),
    ),
    ('pattern_api', 'GetPatternAssignedTopstitchCount'): (
        'GetterValue',
        (
            'GetPatternAssignedTopstitchCount(arg0: int) -> int',
        ),
    ),
    ('pattern_api', 'GetPatternAssignedTopstitchCurvedLength'): (
        'GetterValue',
        (
            'GetPatternAssignedTopstitchCurvedLength(arg0: int, arg1: int) -> int',
        ),
    ),
    ('pattern_api', 'GetPatternAssignedTopstitchStyle'): (
        'GetterValue',
        (
            'GetPatternAssignedTopstitchStyle(arg0: int) -> List[Dict[str, str]]',
        ),
    ),
    ('pattern_api', 'GetPatternAssignedTopstitchStyleIndex'): (
        'GetterValue',
        (
            'GetPatternAssignedTopstitchStyleIndex(arg0: int, arg1: int) -> int',
        ),
    ),
    ('pattern_api', 'GetPatternAssignedTopstitchZOffset'): (
        'GetterValue',
        (
            'GetPatternAssignedTopstitchZOffset(arg0: int, arg1: int) -> float',
        ),
    ),
    ('pattern_api', 'GetPatternComponents'): (
        'GetterValue',
        (
            'GetPatternComponents(arg0: int, arg1: List[str]) -> str',
        ),
    ),
    ('pattern_api', 'GetPatternCount'): (
        'GetterValue',
        (
            'GetPatternCount() -> int',
        ),
    ),
    ('pattern_api', 'GetPatternEdgeToAvatarMeasureAttachment'): (
        'GetterValue',
        (
            'GetPatternEdgeToAvatarMeasureAttachment(arg0: int, arg1: str) -> str',
        ),
    ),
    ('pattern_api', 'GetPatternGroupsBySeamlineConnectivity'): (
        'GetterValue',
        (
            (
                'GetPatternGroupsBySeamlineConnectivity(_bIncludeAttachments: bool = False, _'
                'bIncludeComponents: bool = False) -> str'
            ),
        ),
    ),
    ('pattern_api', 'GetPatternIndexW'): (
        'GetterValue',
        (
            'GetPatternIndexW(arg0: str) -> int',
        ),
    ),
    ('pattern_api', 'GetPatternInformationW'): (
        'GetterValue',
        (
            'GetPatternInformationW(arg0: int) -> str',
        ),
    ),
    ('pattern_api', 'GetPatternInternalShapePoints'): (
        'GetterValue',
        (
            'GetPatternInternalShapePoints(arg0: int, arg1: int) -> List[List[float]]',
        ),
    ),
    ('pattern_api', 'GetPatternLayer'): (
        'GetterValue',
        (
            'GetPatternLayer(arg0: int) -> int',
        ),
    ),
    ('pattern_api', 'GetPatternLineInfo'): (
        'GetterValue',
        (
            'GetPatternLineInfo(arg0: int) -> str',
        ),
    ),
    ('pattern_api', 'GetPatternOnBodyDetails'): (
        'GetterValue',
        (
            'GetPatternOnBodyDetails() -> str',
        ),
    ),
    ('pattern_api', 'GetPatternOutlinePoints'): (
        'GetterValue',
        (
            'GetPatternOutlinePoints(arg0: int) -> List[List[float]]',
        ),
    ),
    ('pattern_api', 'GetPatternPieceArea'): (
        'GetterValue',
        (
            'GetPatternPieceArea(arg0: int) -> float',
        ),
    ),
    ('pattern_api', 'GetPatternPieceClassification'): (
        'GetterValue',
        (
            'GetPatternPieceClassification(arg0: int) -> str',
        ),
    ),
    ('pattern_api', 'GetPatternPieceFabricIndex'): (
        'GetterValue',
        (
            'GetPatternPieceFabricIndex(arg0: int) -> int',
        ),
    ),
    ('pattern_api', 'GetPatternPieceGrainDirection'): (
        'GetterValue',
        (
            'GetPatternPieceGrainDirection(arg0: int) -> float',
        ),
    ),
    ('pattern_api', 'GetPatternPieceName'): (
        'GetterValue',
        (
            'GetPatternPieceName(arg0: int) -> str',
        ),
    ),
    ('pattern_api', 'GetPatternPiecePos'): (
        'GetterValue',
        (
            'GetPatternPiecePos(arg0: int) -> List[float]',
        ),
    ),
    ('pattern_api', 'GetPatternPieceSolidifyStrengthen'): (
        'GetterValue',
        (
            'GetPatternPieceSolidifyStrengthen(arg0: int) -> float',
        ),
    ),
    ('pattern_api', 'GetPatternSize'): (
        'GetterValue',
        (
            'GetPatternSize() -> int',
        ),
    ),
    ('pattern_api', 'GetPatternToAvatarMeasureByAvatar'): (
        'GetterValue',
        (
            'GetPatternToAvatarMeasureByAvatar(arg0: int) -> List[Tuple[str, str]]',
        ),
    ),
    ('pattern_api', 'GetPatternToAvatarMeasureByMeasures'): (
        'GetterValue',
        (
            'GetPatternToAvatarMeasureByMeasures(arg0: List[str]) -> List[Tuple[str, str]]',
        ),
    ),
    ('pattern_api', 'GetPatternToAvatarMeasureByPatterns'): (
        'GetterValue',
        (
            'GetPatternToAvatarMeasureByPatterns(arg0: List[str]) -> List[Tuple[str, str]]',
        ),
    ),
    ('pattern_api', 'GetPatternUVSpace'): (
        'GetterValue',
        (
            'GetPatternUVSpace(arg0: int) -> str',
        ),
    ),
    ('pattern_api', 'GetPatternsAttachedToAvatarMeasures'): (
        'GetterValue',
        (
            'GetPatternsAttachedToAvatarMeasures() -> List[Dict[str, str]]',
        ),
    ),
    ('pattern_api', 'GetPinListSize'): (
        'GetterValue',
        (
            'GetPinListSize() -> int',
        ),
    ),
    ('pattern_api', 'GetSeamlinePairGroupCount'): (
        'GetterValue',
        (
            'GetSeamlinePairGroupCount() -> int',
        ),
    ),
    ('pattern_api', 'GetSeamlinePairGroupIndexFromNameW'): (
        'GetterValue',
        (
            'GetSeamlinePairGroupIndexFromNameW(arg0: str) -> int',
        ),
    ),
    ('pattern_api', 'GetSeamlinePairGroupListInPattern'): (
        'GetterValue',
        (
            'GetSeamlinePairGroupListInPattern(arg0: int) -> List[int]',
        ),
    ),
    ('pattern_api', 'GetSeamlinePairGroupNameW'): (
        'GetterValue',
        (
            'GetSeamlinePairGroupNameW(arg0: int) -> str',
        ),
    ),
    ('pattern_api', 'GetSelectedPattern'): (
        'GetterValue',
        (
            'GetSelectedPattern() -> List[str]',
        ),
    ),
    ('pattern_api', 'GetSelectedPatternViaIndex'): (
        'GetterValue',
        (
            'GetSelectedPatternViaIndex(arg0: int) -> bool',
        ),
    ),
    ('pattern_api', 'GetShrinkagePercentage'): (
        'GetterValue',
        (
            'GetShrinkagePercentage(arg0: int) -> Dict[str, str]',
            'GetShrinkagePercentage(arg0: str) -> Dict[str, str]',
        ),
    ),
    ('pattern_api', 'GetSideUVExpansion'): (
        'GetterValue',
        (
            'GetSideUVExpansion(arg0: int) -> bool',
        ),
    ),
    ('pattern_api', 'GetTopstitchStyleList'): (
        'GetterValue',
        (
            'GetTopstitchStyleList() -> List[Dict[str, str]]',
        ),
    ),
    ('pattern_api', 'GetTopstitchStyleModelType'): (
        'GetterValue',
        (
            'GetTopstitchStyleModelType(arg0: int) -> int',
        ),
    ),
    ('pattern_api', 'GetUnusedSinglePatterns'): (
        'GetterValue',
        (
            'GetUnusedSinglePatterns() -> str',
        ),
    ),
    ('pattern_api', 'ImportPatternCPX'): (
        'BooleanSuccess',
        (
            'ImportPatternCPX(arg0: str) -> bool',
        ),
    ),
    ('pattern_api', 'ImportTopStitchStyle'): (
        'BooleanSuccess',
        (
            'ImportTopStitchStyle(arg0: str) -> bool',
        ),
    ),
    ('pattern_api', 'InstancePatternPiece'): (
        'VoidReadback',
        (
            'InstancePatternPiece(arg0: int) -> None',
        ),
    ),
    ('pattern_api', 'InstancePatternPieceWithPatternName'): (
        'VoidReadback',
        (
            'InstancePatternPieceWithPatternName(arg0: str) -> None',
        ),
    ),
    ('pattern_api', 'IsPatternAssignedTopstitchCurved'): (
        'GetterValue',
        (
            'IsPatternAssignedTopstitchCurved(arg0: int, arg1: int) -> bool',
        ),
    ),
    ('pattern_api', 'IsPatternAssignedTopstitchCurvedRightAngled'): (
        'GetterValue',
        (
            'IsPatternAssignedTopstitchCurvedRightAngled(arg0: int, arg1: int) -> bool',
        ),
    ),
    ('pattern_api', 'IsPatternAssignedTopstitchExtendEnd'): (
        'GetterValue',
        (
            'IsPatternAssignedTopstitchExtendEnd(arg0: int, arg1: int) -> bool',
        ),
    ),
    ('pattern_api', 'IsPatternAssignedTopstitchExtendStart'): (
        'GetterValue',
        (
            'IsPatternAssignedTopstitchExtendStart(arg0: int, arg1: int) -> bool',
        ),
    ),
    ('pattern_api', 'IsPatternPieceSolidify'): (
        'GetterValue',
        (
            'IsPatternPieceSolidify(arg0: int) -> bool',
        ),
    ),
    ('pattern_api', 'LayerClonePatternPieceMove'): (
        'VoidReadback',
        (
            'LayerClonePatternPieceMove(arg0: int, arg1: float, arg2: float, arg3: bool) -> None',
        ),
    ),
    ('pattern_api', 'LayerClonePatternPiecePos'): (
        'VoidReadback',
        (
            'LayerClonePatternPiecePos(arg0: int, arg1: float, arg2: float, arg3: bool) -> None',
        ),
    ),
    ('pattern_api', 'MergeSewnPatterns'): (
        'BooleanSuccess',
        (
            'MergeSewnPatterns(arg0: int, arg1: int) -> bool',
        ),
    ),
    ('pattern_api', 'MoveNonFabricObjectsToUVSpace'): (
        'JsonSuccessPayload',
        (
            (
                'MoveNonFabricObjectsToUVSpace(_patternIndices: List[int], _uvTileX: int, _uv'
                'TileY: int, _offsetX: float = 0.0, _offsetY: float = 0.0, _bAllowRotation: b'
                'ool = False, _scale: float = 1.0, _padding: float = 0.0, _componentTypes: Li'
                'st[str] = []) -> str'
            ),
        ),
    ),
    ('pattern_api', 'MovePatternPoint'): (
        'VoidReadback',
        (
            'MovePatternPoint(arg0: int, arg1: int, arg2: float, arg3: float) -> None',
        ),
    ),
    ('pattern_api', 'MovePatternToUVSpace'): (
        'JsonSuccessPayload',
        (
            (
                'MovePatternToUVSpace(_patternIndex: int, _uvTileX: int, _uvTileY: int, _offs'
                'etX: float = 0.0, _offsetY: float = 0.0, _bAllowRotation: bool = False, _sca'
                'le: float = 1.0, _padding: float = 0.0) -> str'
            ),
        ),
    ),
    ('pattern_api', 'MovePatternsToUVSpace'): (
        'JsonSuccessPayload',
        (
            (
                'MovePatternsToUVSpace(_patternIndices: List[int], _uvTileX: int, _uvTileY: i'
                'nt, _offsetX: float = 0.0, _offsetY: float = 0.0, _bAllowRotation: bool = Fa'
                'lse, _scale: float = 1.0, _padding: float = 0.0) -> str'
            ),
        ),
    ),
    ('pattern_api', 'OffsetAsInternalLine'): (
        'VoidReadback',
        (
            (
                'OffsetAsInternalLine(arg0: int, arg1: int, arg2: int, arg3: float, arg4: boo'
                'l, arg5: bool) -> None'
            ),
        ),
    ),
    ('pattern_api', 'PlaceButtonPairsOnEdge'): (
        'JsonSuccessPayload',
        (
            (
                'PlaceButtonPairsOnEdge(arg0: int, arg1: int, arg2: int, arg3: int, arg4: flo'
                'at, arg5: List[float], arg6: Marvelous::ButtonPairPlacementOption) -> str'
            ),
        ),
    ),
    ('pattern_api', 'RemoveAllPins'): (
        'BooleanSuccess',
        (
            'RemoveAllPins() -> bool',
        ),
    ),
    ('pattern_api', 'RemovePin'): (
        'BooleanSuccess',
        (
            'RemovePin() -> bool',
        ),
    ),
    ('pattern_api', 'SelectPatternViaIndex'): (
        'VoidReadback',
        (
            'SelectPatternViaIndex(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('pattern_api', 'SelectPatternViaName'): (
        'VoidReadback',
        (
            'SelectPatternViaName(arg0: str, arg1: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetAddlThicknessCollision'): (
        'VoidReadback',
        (
            'SetAddlThicknessCollision(arg0: int, arg1: float) -> None',
        ),
    ),
    ('pattern_api', 'SetArrangement'): (
        'VoidReadback',
        (
            'SetArrangement(arg0: int, arg1: int) -> None',
        ),
    ),
    ('pattern_api', 'SetArrangementOrientation'): (
        'VoidReadback',
        (
            'SetArrangementOrientation(arg0: int, arg1: int) -> None',
        ),
    ),
    ('pattern_api', 'SetArrangementPosition'): (
        'VoidReadback',
        (
            'SetArrangementPosition(arg0: int, arg1: int, arg2: int, arg3: int) -> None',
        ),
    ),
    ('pattern_api', 'SetArrangementShapeStyle'): (
        'VoidReadback',
        (
            'SetArrangementShapeStyle(arg0: int, arg1: str) -> None',
        ),
    ),
    ('pattern_api', 'SetArrangementShapeStyleW'): (
        'VoidReadback',
        (
            'SetArrangementShapeStyleW(arg0: int, arg1: str) -> None',
        ),
    ),
    ('pattern_api', 'SetBackUVExpansion'): (
        'VoidReadback',
        (
            'SetBackUVExpansion(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetHeightShrinkagePercentage'): (
        'VoidReadback',
        (
            'SetHeightShrinkagePercentage(arg0: int, arg1: float) -> None',
        ),
    ),
    ('pattern_api', 'SetHiResTolerance'): (
        'BooleanSuccess',
        (
            'SetHiResTolerance(arg0: int, arg1: float, arg2: float) -> bool',
        ),
    ),
    ('pattern_api', 'SetParticleDistanceOfPatterns'): (
        'VoidReadback',
        (
            'SetParticleDistanceOfPatterns(arg0: float) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternArchiveState'): (
        'VoidReadback',
        (
            'SetPatternArchiveState(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternAssignedTopstitchCurved'): (
        'VoidReadback',
        (
            'SetPatternAssignedTopstitchCurved(arg0: int, arg1: int, arg2: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternAssignedTopstitchCurvedLength'): (
        'VoidReadback',
        (
            'SetPatternAssignedTopstitchCurvedLength(arg0: int, arg1: int, arg2: int) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternAssignedTopstitchCurvedRightAngled'): (
        'VoidReadback',
        (
            (
                'SetPatternAssignedTopstitchCurvedRightAngled(arg0: int, arg1: int, arg2: boo'
                'l) -> None'
            ),
        ),
    ),
    ('pattern_api', 'SetPatternAssignedTopstitchExtendEnd'): (
        'VoidReadback',
        (
            'SetPatternAssignedTopstitchExtendEnd(arg0: int, arg1: int, arg2: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternAssignedTopstitchExtendStart'): (
        'VoidReadback',
        (
            'SetPatternAssignedTopstitchExtendStart(arg0: int, arg1: int, arg2: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternAssignedTopstitchStyle'): (
        'VoidReadback',
        (
            'SetPatternAssignedTopstitchStyle(arg0: int, arg1: int, arg2: int) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternAssignedTopstitchZOffset'): (
        'VoidReadback',
        (
            'SetPatternAssignedTopstitchZOffset(arg0: int, arg1: int, arg2: float) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternEdgeToAvatarMeasure'): (
        'BooleanSuccess',
        (
            'SetPatternEdgeToAvatarMeasure(arg0: int, arg1: int, arg2: str, arg3: bool) -> bool',
        ),
    ),
    ('pattern_api', 'SetPatternFreeze'): (
        'VoidReadback',
        (
            'SetPatternFreeze(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternHide3D'): (
        'VoidReadback',
        (
            'SetPatternHide3D(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternLock'): (
        'VoidReadback',
        (
            'SetPatternLock(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPieceClassification'): (
        'VoidReadback',
        (
            'SetPatternPieceClassification(arg0: int, arg1: str) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPieceElastic'): (
        'VoidReadback',
        (
            'SetPatternPieceElastic(arg0: int, arg1: int, arg2: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPieceElasticSegmentLength'): (
        'VoidReadback',
        (
            'SetPatternPieceElasticSegmentLength(arg0: int, arg1: int, arg2: float) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPieceElasticStrength'): (
        'VoidReadback',
        (
            'SetPatternPieceElasticStrength(arg0: int, arg1: int, arg2: float) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPieceElasticStrengthRatio'): (
        'VoidReadback',
        (
            'SetPatternPieceElasticStrengthRatio(arg0: int, arg1: int, arg2: int) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPieceElasticTotalLength'): (
        'VoidReadback',
        (
            'SetPatternPieceElasticTotalLength(arg0: int, arg1: int, arg2: float) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPieceFabricIndex'): (
        'VoidReadback',
        (
            'SetPatternPieceFabricIndex(arg0: int, arg1: int) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPieceMove'): (
        'VoidReadback',
        (
            'SetPatternPieceMove(arg0: int, arg1: float, arg2: float) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPiecePos'): (
        'VoidReadback',
        (
            'SetPatternPiecePos(arg0: int, arg1: float, arg2: float) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPieceSametapingWidth'): (
        'VoidReadback',
        (
            'SetPatternPieceSametapingWidth(arg0: int, arg1: int, arg2: float) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPieceSeamtaping'): (
        'VoidReadback',
        (
            'SetPatternPieceSeamtaping(arg0: int, arg1: int, arg2: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPieceSolidify'): (
        'VoidReadback',
        (
            'SetPatternPieceSolidify(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternPieceSolidifyStrengthen'): (
        'VoidReadback',
        (
            'SetPatternPieceSolidifyStrengthen(arg0: int, arg1: float) -> None',
        ),
    ),
    ('pattern_api', 'SetPatternStrengthen'): (
        'VoidReadback',
        (
            'SetPatternStrengthen(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetSideUVExpansion'): (
        'VoidReadback',
        (
            'SetSideUVExpansion(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('pattern_api', 'SetTopstitchStyleModelType'): (
        'BooleanSuccess',
        (
            'SetTopstitchStyleModelType(arg0: int, arg1: int) -> bool',
        ),
    ),
    ('pattern_api', 'SetWidthShrinkagePercentage'): (
        'VoidReadback',
        (
            'SetWidthShrinkagePercentage(arg0: int, arg1: float) -> None',
        ),
    ),
    ('pattern_api', 'SymmetryPatternPiece'): (
        'VoidReadback',
        (
            'SymmetryPatternPiece(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('pattern_api', 'SymmetryPatternPieceWithPatternName'): (
        'VoidReadback',
        (
            'SymmetryPatternPieceWithPatternName(arg0: str, arg1: bool) -> None',
        ),
    ),
    ('pattern_api', 'UnfoldPatternPiece'): (
        'BooleanSuccess',
        (
            'UnfoldPatternPiece(arg0: int, arg1: int, arg2: bool) -> bool',
        ),
    ),
    ('pattern_api', 'UnfoldPatternPieceWithPatternName'): (
        'BooleanSuccess',
        (
            'UnfoldPatternPieceWithPatternName(arg0: str, arg1: int, arg2: bool) -> bool',
        ),
    ),
    ('utility_api', 'AddGraphicStyleFromImageFile'): (
        'BooleanSuccess',
        (
            'AddGraphicStyleFromImageFile(arg0: str, arg1: int) -> bool',
        ),
    ),
    ('utility_api', 'AddGraphicStyleToPattern'): (
        'BooleanSuccess',
        (
            (
                'AddGraphicStyleToPattern(arg0: int, arg1: int, arg2: float, arg3: float, arg'
                '4: float, arg5: float, arg6: int, arg7: float, arg8: float) -> bool'
            ),
        ),
    ),
    ('utility_api', 'AddGraphicStyleToPatternV2'): (
        'JsonSuccessPayload',
        (
            (
                'AddGraphicStyleToPatternV2(arg0: int, arg1: int, arg2: float, arg3: float, a'
                'rg4: float, arg5: float, arg6: int, arg7: float, arg8: float) -> str'
            ),
        ),
    ),
    ('utility_api', 'AddPinsForFabricValidation'): (
        'BooleanSuccess',
        (
            (
                'AddPinsForFabricValidation(arg0: float, arg1: float, arg2: float, arg3: floa'
                't) -> bool'
            ),
        ),
    ),
    ('utility_api', 'AlignAvatarsAndGarmentToCenter'): (
        'VoidReadback',
        (
            'AlignAvatarsAndGarmentToCenter() -> None',
        ),
    ),
    ('utility_api', 'AutoGenerateGraphicDisplacementMap'): (
        'VoidReadback',
        (
            'AutoGenerateGraphicDisplacementMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'AutoGenerateGraphicNormalMap'): (
        'VoidReadback',
        (
            'AutoGenerateGraphicNormalMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'AutoGenerateGraphicOpacityMap'): (
        'VoidReadback',
        (
            'AutoGenerateGraphicOpacityMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'AutoGenerateGraphicRoughnessMap'): (
        'VoidReadback',
        (
            'AutoGenerateGraphicRoughnessMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'AutoHang'): (
        'BooleanSuccess',
        (
            (
                'AutoHang(arg0: str, arg1: str, arg2: int, arg3: Marvelous::ImportExportOptio'
                'n) -> bool'
            ),
        ),
    ),
    ('utility_api', 'BakeUVTextureW'): (
        'ArtifactSet',
        (
            (
                'BakeUVTextureW(arg0: str, arg1: Marvelous::ImportExportOption, arg2: bool) -'
                '> List[str]'
            ),
        ),
    ),
    ('utility_api', 'ChangeMetaDataValueForCurrentGarment'): (
        'VoidReadback',
        (
            'ChangeMetaDataValueForCurrentGarment(arg0: str, arg1: str) -> None',
        ),
    ),
    ('utility_api', 'CheckZPRJForUnsavedChanges'): (
        'GetterValue',
        (
            'CheckZPRJForUnsavedChanges() -> bool',
        ),
    ),
    ('utility_api', 'ConvertTrimsToButtons'): (
        'NonNegativeIndex',
        (
            'ConvertTrimsToButtons(arg0: int, arg1: bool) -> int',
        ),
    ),
    ('utility_api', 'CopyGraphicStyle'): (
        'NonNegativeIndex',
        (
            'CopyGraphicStyle(arg0: int) -> int',
        ),
    ),
    ('utility_api', 'CreateButtonholesForButtonHeads'): (
        'NonNegativeIndex',
        (
            'CreateButtonholesForButtonHeads() -> int',
        ),
    ),
    ('utility_api', 'DeleteAvatar'): (
        'BooleanSuccess',
        (
            'DeleteAvatar(arg0: List[int]) -> bool',
        ),
    ),
    ('utility_api', 'DeleteGraphicDisplacementMap'): (
        'VoidReadback',
        (
            'DeleteGraphicDisplacementMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'DeleteGraphicNormalMap'): (
        'VoidReadback',
        (
            'DeleteGraphicNormalMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'DeleteGraphicOpacityMap'): (
        'VoidReadback',
        (
            'DeleteGraphicOpacityMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'DeleteGraphicRoughnessMap'): (
        'VoidReadback',
        (
            'DeleteGraphicRoughnessMap(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'DrawInternalLinesAroundGraphic'): (
        'GetterValue',
        (
            (
                'DrawInternalLinesAroundGraphic(arg0: int, arg1: Marvelous::CloApiGraphicPlac'
                'ementPoints) -> Marvelous::CloApiInternalShape'
            ),
        ),
    ),
    ('utility_api', 'FastenButtons'): (
        'NonNegativeIndex',
        (
            'FastenButtons(arg0: float) -> int',
        ),
    ),
    ('utility_api', 'FitAllUV'): (
        'VoidReadback',
        (
            'FitAllUV(arg0: int, arg1: int, arg2: bool, arg3: float) -> None',
        ),
    ),
    ('utility_api', 'GenerateZippersFromObj'): (
        'BooleanSuccess',
        (
            (
                'GenerateZippersFromObj(_outputFilePathWithExt: str, _options: Marvelous::Obj'
                'RegisterOptions, _zipperIndex: int = -1) -> bool'
            ),
        ),
    ),
    ('utility_api', 'Get3DGarmentRenderingStyle'): (
        'GetterValue',
        (
            'Get3DGarmentRenderingStyle() -> int',
        ),
    ),
    ('utility_api', 'GetActiveWorkspaceFileNameW'): (
        'GetterValue',
        (
            'GetActiveWorkspaceFileNameW() -> str',
        ),
    ),
    ('utility_api', 'GetAvatarMeasurements'): (
        'GetterValue',
        (
            'GetAvatarMeasurements(arg0: int) -> List[Marvelous::CloApiAvatarMeasurement]',
        ),
    ),
    ('utility_api', 'GetAvatarOpacityMaps'): (
        'GetterValue',
        (
            'GetAvatarOpacityMaps() -> List[str]',
        ),
    ),
    ('utility_api', 'GetAvatarProperties'): (
        'GetterValue',
        (
            'GetAvatarProperties(arg0: int) -> Dict[str, str]',
        ),
    ),
    ('utility_api', 'GetAvatarSoftBodyStiffness'): (
        'GetterValue',
        (
            'GetAvatarSoftBodyStiffness(arg0: int) -> float',
        ),
    ),
    ('utility_api', 'GetAvatarSubdivisionLevel'): (
        'GetterValue',
        (
            'GetAvatarSubdivisionLevel(arg0: int) -> int',
        ),
    ),
    ('utility_api', 'GetAvatarTexureMap'): (
        'GetterValue',
        (
            'GetAvatarTexureMap(arg0: int) -> List[str]',
        ),
    ),
    ('utility_api', 'GetButtonHeadStyleColor'): (
        'GetterValue',
        (
            'GetButtonHeadStyleColor(arg0: int, arg1: int) -> Marvelous::CloApiRgba',
        ),
    ),
    ('utility_api', 'GetButtonHeadStyleListWithIndex'): (
        'GetterValue',
        (
            'GetButtonHeadStyleListWithIndex() -> str',
        ),
    ),
    ('utility_api', 'GetButtonHoleStyleColor'): (
        'GetterValue',
        (
            'GetButtonHoleStyleColor(arg0: int) -> Marvelous::CloApiRgba',
        ),
    ),
    ('utility_api', 'GetButtonPairInfoAsJson'): (
        'GetterValue',
        (
            'GetButtonPairInfoAsJson(arg0: float, arg1: float) -> str',
        ),
    ),
    ('utility_api', 'GetCustomViewInformationW'): (
        'GetterValue',
        (
            'GetCustomViewInformationW() -> str',
        ),
    ),
    ('utility_api', 'GetEndAnimationFrame'): (
        'GetterValue',
        (
            'GetEndAnimationFrame() -> float',
        ),
    ),
    ('utility_api', 'GetGraphicDisplacementMapTexture'): (
        'GetterValue',
        (
            'GetGraphicDisplacementMapTexture() -> str',
            'GetGraphicDisplacementMapTexture(arg0: int) -> str',
        ),
    ),
    ('utility_api', 'GetGraphicMetalnessMapTexture'): (
        'GetterValue',
        (
            'GetGraphicMetalnessMapTexture() -> str',
            'GetGraphicMetalnessMapTexture(arg0: int) -> str',
        ),
    ),
    ('utility_api', 'GetGraphicNormalMapTexture'): (
        'GetterValue',
        (
            'GetGraphicNormalMapTexture() -> str',
            'GetGraphicNormalMapTexture(arg0: int) -> str',
        ),
    ),
    ('utility_api', 'GetGraphicOpacityMapTexture'): (
        'GetterValue',
        (
            'GetGraphicOpacityMapTexture() -> str',
            'GetGraphicOpacityMapTexture(arg0: int) -> str',
        ),
    ),
    ('utility_api', 'GetGraphicRoughnessMapTexture'): (
        'GetterValue',
        (
            'GetGraphicRoughnessMapTexture() -> str',
            'GetGraphicRoughnessMapTexture(arg0: int) -> str',
        ),
    ),
    ('utility_api', 'GetGraphicStyleColor'): (
        'GetterValue',
        (
            'GetGraphicStyleColor() -> Tuple[float, float, float, float]',
            'GetGraphicStyleColor(arg0: int) -> Marvelous::CloApiRgba',
        ),
    ),
    ('utility_api', 'GetGraphicStyleCount'): (
        'GetterValue',
        (
            'GetGraphicStyleCount() -> int',
        ),
    ),
    ('utility_api', 'GetGraphicStyleDimensions'): (
        'GetterValue',
        (
            'GetGraphicStyleDimensions(arg0: int) -> Marvelous::CloApiGraphicDimensions',
        ),
    ),
    ('utility_api', 'GetGraphicStyleDimensionsOnPattern'): (
        'GetterValue',
        (
            (
                'GetGraphicStyleDimensionsOnPattern(arg0: int, arg1: int, arg2: int) -> Marve'
                'lous::CloApiGraphicDimensions'
            ),
        ),
    ),
    ('utility_api', 'GetGraphicStyleListWithIndex'): (
        'GetterValue',
        (
            'GetGraphicStyleListWithIndex() -> str',
        ),
    ),
    ('utility_api', 'GetGraphicStyleName'): (
        'GetterValue',
        (
            'GetGraphicStyleName(arg0: int) -> str',
        ),
    ),
    ('utility_api', 'GetGraphicStylePatternPieceIndices'): (
        'GetterValue',
        (
            'GetGraphicStylePatternPieceIndices(arg0: int) -> List[int]',
            'GetGraphicStylePatternPieceIndices(arg0: int, arg1: int) -> List[int]',
        ),
    ),
    ('utility_api', 'GetGraphicStylePlacementPoints'): (
        'GetterValue',
        (
            (
                'GetGraphicStylePlacementPoints(arg0: int, arg1: int, arg2: int, arg3: bool) '
                '-> Marvelous::CloApiGraphicPlacementPoints'
            ),
        ),
    ),
    ('utility_api', 'GetGraphicStylePosition'): (
        'GetterValue',
        (
            'GetGraphicStylePosition(arg0: int, arg1: bool) -> Dict[int, List[List[float]]]',
            (
                'GetGraphicStylePosition(arg0: int, arg1: int, arg2: bool) -> Dict[int, List['
                'List[float]]]'
            ),
        ),
    ),
    ('utility_api', 'GetInternalShapeInformation'): (
        'GetterValue',
        (
            'GetInternalShapeInformation(arg0: int) -> List[Marvelous::CloApiInternalShape]',
        ),
    ),
    ('utility_api', 'GetIntersectionPoints'): (
        'GetterValue',
        (
            (
                'GetIntersectionPoints(arg0: List[Marvelous::CloApiLine]) -> Marvelous::CloAp'
                'iInternalShape'
            ),
        ),
    ),
    ('utility_api', 'GetMaterialProperties'): (
        'GetterValue',
        (
            (
                'GetMaterialProperties(arg0: int, arg1: int, arg2: Marvelous::ObjectBrowserCo'
                'ntextOptions, arg3: Marvelous::MaterialPropertyOptions) -> Marvelous::Materi'
                'alPropertyOptions'
            ),
        ),
    ),
    ('utility_api', 'GetMaterialPropertiesAsJson'): (
        'GetterValue',
        (
            (
                'GetMaterialPropertiesAsJson(arg0: int, arg1: int, arg2: Marvelous::ObjectBro'
                'wserContextOptions, arg3: Marvelous::MaterialPropertyOptions) -> str'
            ),
        ),
    ),
    ('utility_api', 'GetMaterialTextureTransformations'): (
        'GetterValue',
        (
            (
                'GetMaterialTextureTransformations(arg0: int, arg1: int, arg2: Marvelous::Obj'
                'ectBrowserContextOptions, arg3: Marvelous::PropertyEditorContextOptions) -> '
                'Marvelous::TransformOptions'
            ),
        ),
    ),
    ('utility_api', 'GetMetaDataForCurrentGarmentW'): (
        'GetterValue',
        (
            'GetMetaDataForCurrentGarmentW() -> str',
        ),
    ),
    ('utility_api', 'GetNormalBlendingMethod'): (
        'GetterValue',
        (
            'GetNormalBlendingMethod() -> int',
        ),
    ),
    ('utility_api', 'GetObjectBrowserContext'): (
        'GetterValue',
        (
            'GetObjectBrowserContext() -> Marvelous::ObjectBrowserContextOptions',
        ),
    ),
    ('utility_api', 'GetObjectBrowserItems'): (
        'GetterValue',
        (
            'GetObjectBrowserItems(arg0: Marvelous::ObjectBrowserContextOptions) -> str',
        ),
    ),
    ('utility_api', 'GetPatternSnapShotImageOption'): (
        'GetterValue',
        (
            'GetPatternSnapShotImageOption(arg0: int) -> Marvelous::PatternSnapShotImageOption',
        ),
    ),
    ('utility_api', 'GetPatternSnapShotInformationOption'): (
        'GetterValue',
        (
            (
                'GetPatternSnapShotInformationOption(arg0: int) -> Marvelous::PatternSnapShot'
                'InformationOption'
            ),
        ),
    ),
    ('utility_api', 'GetPatternSnapShotLineOption'): (
        'GetterValue',
        (
            'GetPatternSnapShotLineOption(arg0: int) -> Marvelous::PatternSnapShotLineOption',
        ),
    ),
    ('utility_api', 'GetPatternSnapShotSizeOption'): (
        'GetterValue',
        (
            'GetPatternSnapShotSizeOption(arg0: int) -> Marvelous::PatternSnapShotSizeOption',
        ),
    ),
    ('utility_api', 'GetProjectFilePathW'): (
        'GetterValue',
        (
            'GetProjectFilePathW() -> str',
        ),
    ),
    ('utility_api', 'GetProjectNameW'): (
        'GetterValue',
        (
            'GetProjectNameW() -> str',
        ),
    ),
    ('utility_api', 'GetQualityRenderStatus'): (
        'GetterValue',
        (
            'GetQualityRenderStatus() -> bool',
        ),
    ),
    ('utility_api', 'GetRenderImageVideoProperties'): (
        'GetterValue',
        (
            'GetRenderImageVideoProperties() -> str',
        ),
    ),
    ('utility_api', 'GetRenderingProperties'): (
        'GetterValue',
        (
            'GetRenderingProperties() -> str',
        ),
    ),
    ('utility_api', 'GetSchematicRender'): (
        'GetterValue',
        (
            'GetSchematicRender() -> bool',
        ),
    ),
    ('utility_api', 'GetSimulationQuality'): (
        'GetterValue',
        (
            'GetSimulationQuality() -> Tuple[int, int]',
        ),
    ),
    ('utility_api', 'GetStartAnimationFrame'): (
        'GetterValue',
        (
            'GetStartAnimationFrame() -> float',
        ),
    ),
    ('utility_api', 'GetTopStitchColor'): (
        'GetterValue',
        (
            'GetTopStitchColor(arg0: int, arg1: int) -> Marvelous::CloApiRgba',
        ),
    ),
    ('utility_api', 'GetTopStitchCount'): (
        'GetterValue',
        (
            'GetTopStitchCount(arg0: bool) -> int',
        ),
    ),
    ('utility_api', 'GetTopStitchDistanceValue'): (
        'GetterValue',
        (
            'GetTopStitchDistanceValue(arg0: int, arg1: int) -> float',
        ),
    ),
    ('utility_api', 'GetTopStitchIndex'): (
        'GetterValue',
        (
            'GetTopStitchIndex(arg0: str) -> int',
        ),
    ),
    ('utility_api', 'GetTopStitchName'): (
        'GetterValue',
        (
            'GetTopStitchName(arg0: int) -> str',
        ),
    ),
    ('utility_api', 'GetTopStitchNumberOfLines'): (
        'GetterValue',
        (
            'GetTopStitchNumberOfLines(arg0: int, arg1: int) -> int',
        ),
    ),
    ('utility_api', 'GetTopStitchOffsetIndex'): (
        'GetterValue',
        (
            'GetTopStitchOffsetIndex(arg0: int) -> int',
        ),
    ),
    ('utility_api', 'GetTopStitchOffsetValue'): (
        'GetterValue',
        (
            'GetTopStitchOffsetValue(arg0: int) -> float',
        ),
    ),
    ('utility_api', 'GetTopStitchOpacity'): (
        'GetterValue',
        (
            'GetTopStitchOpacity(arg0: int, arg1: int) -> int',
        ),
    ),
    ('utility_api', 'GetTopStitchWidthValue'): (
        'GetterValue',
        (
            'GetTopStitchWidthValue(arg0: int, arg1: int) -> float',
        ),
    ),
    ('utility_api', 'GetTotalGraphicItemQuantity'): (
        'GetterValue',
        (
            'GetTotalGraphicItemQuantity() -> int',
        ),
    ),
    ('utility_api', 'GetTrimMaterialProperties'): (
        'GetterValue',
        (
            'GetTrimMaterialProperties(arg0: int, arg1: int) -> Dict[str, str]',
        ),
    ),
    ('utility_api', 'GetTrimStyleColor'): (
        'GetterValue',
        (
            'GetTrimStyleColor(arg0: int, arg1: int) -> Marvelous::CloApiRgba',
        ),
    ),
    ('utility_api', 'GetTrimStyleCount'): (
        'GetterValue',
        (
            'GetTrimStyleCount(arg0: bool) -> int',
        ),
    ),
    ('utility_api', 'GetTrimStyleIndex'): (
        'GetterValue',
        (
            'GetTrimStyleIndex(arg0: str) -> int',
        ),
    ),
    ('utility_api', 'GetTrimStyleListWithIndex'): (
        'GetterValue',
        (
            'GetTrimStyleListWithIndex() -> str',
        ),
    ),
    ('utility_api', 'GetTrimStyleName'): (
        'GetterValue',
        (
            'GetTrimStyleName(arg0: int) -> str',
        ),
    ),
    ('utility_api', 'GetViewPoint'): (
        'GetterValue',
        (
            'GetViewPoint() -> int',
        ),
    ),
    ('utility_api', 'GetWindActive'): (
        'GetterValue',
        (
            'GetWindActive() -> bool',
        ),
    ),
    ('utility_api', 'GetWindControllerSettings'): (
        'GetterValue',
        (
            'GetWindControllerSettings(arg0: int) -> Marvelous::WindControllerOptions',
        ),
    ),
    ('utility_api', 'GetWindPosition'): (
        'GetterValue',
        (
            'GetWindPosition() -> List[float]',
        ),
    ),
    ('utility_api', 'GetWindRotation'): (
        'GetterValue',
        (
            'GetWindRotation() -> List[float]',
        ),
    ),
    ('utility_api', 'GetZipperStyleAssetType'): (
        'GetterValue',
        (
            'GetZipperStyleAssetType(arg0: int) -> int',
        ),
    ),
    ('utility_api', 'GetZipperStyleFunctionType'): (
        'GetterValue',
        (
            'GetZipperStyleFunctionType(arg0: int) -> int',
        ),
    ),
    ('utility_api', 'GetZipperStyleName'): (
        'GetterValue',
        (
            'GetZipperStyleName(arg0: int) -> str',
        ),
    ),
    ('utility_api', 'GetZipperStyleTapeThickness'): (
        'GetterValue',
        (
            'GetZipperStyleTapeThickness(arg0: int) -> float',
        ),
    ),
    ('utility_api', 'GetZipperStyleTeethType'): (
        'GetterValue',
        (
            'GetZipperStyleTeethType(arg0: int) -> int',
        ),
    ),
    ('utility_api', 'GetZipperStyleTeethWidth'): (
        'GetterValue',
        (
            'GetZipperStyleTeethWidth(arg0: int) -> float',
        ),
    ),
    ('utility_api', 'GetZipperStyleWeight'): (
        'GetterValue',
        (
            'GetZipperStyleWeight(arg0: int) -> float',
        ),
    ),
    ('utility_api', 'IsGraphicInstanceLocked'): (
        'GetterValue',
        (
            'IsGraphicInstanceLocked(arg0: int, arg1: int) -> bool',
        ),
    ),
    ('utility_api', 'IsGraphicStyleLocked'): (
        'GetterValue',
        (
            'IsGraphicStyleLocked(arg0: int) -> bool',
        ),
    ),
    ('utility_api', 'IsReadableImageFormatW'): (
        'GetterValue',
        (
            'IsReadableImageFormatW(arg0: str) -> bool',
        ),
    ),
    ('utility_api', 'IsShowAvatar'): (
        'GetterValue',
        (
            'IsShowAvatar(arg0: int) -> bool',
        ),
    ),
    ('utility_api', 'LoadCustomViewIn3DWindow'): (
        'VoidReadback',
        (
            'LoadCustomViewIn3DWindow(arg0: int) -> None',
        ),
    ),
    ('utility_api', 'NewProject'): (
        'VoidReadback',
        (
            'NewProject() -> None',
        ),
    ),
    ('utility_api', 'OpenButtonHeadStyleFileByIndex'): (
        'BooleanSuccess',
        (
            'OpenButtonHeadStyleFileByIndex(arg0: str, arg1: int) -> bool',
        ),
    ),
    ('utility_api', 'OpenTrimStyleFileByIndex'): (
        'BooleanSuccess',
        (
            'OpenTrimStyleFileByIndex(arg0: str, arg1: int) -> bool',
        ),
    ),
    ('utility_api', 'PlaceGraphicOnInternalShape'): (
        'BooleanSuccess',
        (
            (
                'PlaceGraphicOnInternalShape(_colorwayIndex: int, _graphicStyleIndex: int, _s'
                'hapeName: str, _face: int = 0, _zOffset: float = 0.0) -> bool'
            ),
        ),
    ),
    ('utility_api', 'PlaceTopstitchOnInternalLine'): (
        'BooleanSuccess',
        (
            (
                'PlaceTopstitchOnInternalLine(arg0: int, arg1: int, arg2: int, arg3: Marvelou'
                's::CloApiLine, arg4: Marvelous::CloApiAnchorPoint) -> bool'
            ),
        ),
    ),
    ('utility_api', 'Refresh3DWindow'): (
        'VoidReadback',
        (
            'Refresh3DWindow() -> None',
        ),
    ),
    ('utility_api', 'RemoveGraphicStyle'): (
        'JsonSuccessPayload',
        (
            'RemoveGraphicStyle(arg0: int) -> str',
            'RemoveGraphicStyle(arg0: int, arg1: int, arg2: int, arg3: int) -> str',
        ),
    ),
    ('utility_api', 'ReplaceGraphicStyleFromImageW'): (
        'BooleanSuccess',
        (
            (
                'ReplaceGraphicStyleFromImageW(arg0: int, arg1: int, arg2: str, arg3: int, ar'
                'g4: float, arg5: float) -> bool'
            ),
            'ReplaceGraphicStyleFromImageW(arg0: int, arg1: str, arg2: int) -> bool',
        ),
    ),
    ('utility_api', 'RepositionGraphicByAnchor'): (
        'BooleanSuccess',
        (
            (
                'RepositionGraphicByAnchor(arg0: int, arg1: int, arg2: int, arg3: Marvelous::'
                'CloApiAnchorPoint, arg4: float, arg5: float) -> bool'
            ),
        ),
    ),
    ('utility_api', 'ResetClothArrangement'): (
        'VoidReadback',
        (
            'ResetClothArrangement() -> None',
        ),
    ),
    ('utility_api', 'ResetUVTo2DArrangement'): (
        'VoidReadback',
        (
            'ResetUVTo2DArrangement() -> None',
        ),
    ),
    ('utility_api', 'Set3DGarmentRenderingStyle'): (
        'VoidReadback',
        (
            'Set3DGarmentRenderingStyle(arg0: int) -> None',
        ),
    ),
    ('utility_api', 'SetAvatarActivation'): (
        'BooleanSuccess',
        (
            'SetAvatarActivation(arg0: str, arg1: bool) -> bool',
        ),
    ),
    ('utility_api', 'SetAvatarMeshTexture'): (
        'BooleanSuccess',
        (
            'SetAvatarMeshTexture(arg0: str, arg1: int, arg2: str) -> bool',
        ),
    ),
    ('utility_api', 'SetAvatarOpacityMapByIndex'): (
        'VoidReadback',
        (
            'SetAvatarOpacityMapByIndex(arg0: str, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'SetAvatarProperties'): (
        'VoidReadback',
        (
            'SetAvatarProperties(arg0: int, arg1: Dict[str, str]) -> None',
        ),
    ),
    ('utility_api', 'SetAvatarSmooth'): (
        'VoidReadback',
        (
            'SetAvatarSmooth(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'SetAvatarSoftBodyStiffness'): (
        'VoidReadback',
        (
            'SetAvatarSoftBodyStiffness(arg0: int, arg1: float) -> None',
        ),
    ),
    ('utility_api', 'SetAvatarTexureMap'): (
        'VoidReadback',
        (
            'SetAvatarTexureMap(arg0: str, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'SetBaseTextureMapImageDesaturation'): (
        'VoidReadback',
        (
            'SetBaseTextureMapImageDesaturation(arg0: int, arg1: int, arg2: bool) -> None',
        ),
    ),
    ('utility_api', 'SetButtonHeadStyleColor'): (
        'VoidReadback',
        (
            (
                'SetButtonHeadStyleColor(arg0: int, arg1: int, arg2: int, arg3: int, arg4: in'
                't, arg5: int) -> None'
            ),
        ),
    ),
    ('utility_api', 'SetButtonHoleStyleColor'): (
        'VoidReadback',
        (
            (
                'SetButtonHoleStyleColor(arg0: int, arg1: int, arg2: int, arg3: int, arg4: in'
                't) -> None'
            ),
        ),
    ),
    ('utility_api', 'SetCamViewPoint'): (
        'VoidReadback',
        (
            'SetCamViewPoint(arg0: int) -> None',
        ),
    ),
    ('utility_api', 'SetCropBackground'): (
        'VoidReadback',
        (
            'SetCropBackground(arg0: bool) -> None',
        ),
    ),
    ('utility_api', 'SetEnvironmentDisplayProperties'): (
        'VoidReadback',
        (
            'SetEnvironmentDisplayProperties(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('utility_api', 'SetFormat3DBackground'): (
        'VoidReadback',
        (
            'SetFormat3DBackground(arg0: float, arg1: float, arg2: float) -> None',
        ),
    ),
    ('utility_api', 'SetGarmentDisplayProperties'): (
        'VoidReadback',
        (
            'SetGarmentDisplayProperties(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('utility_api', 'SetGraphicBaseColorMapTexture'): (
        'VoidReadback',
        (
            'SetGraphicBaseColorMapTexture(arg0: str, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'SetGraphicDisplacementMapTexture'): (
        'VoidReadback',
        (
            'SetGraphicDisplacementMapTexture(arg0: int, arg1: str) -> None',
            'SetGraphicDisplacementMapTexture(arg0: str) -> None',
        ),
    ),
    ('utility_api', 'SetGraphicInstanceLocked'): (
        'VoidReadback',
        (
            'SetGraphicInstanceLocked(arg0: int, arg1: int, arg2: bool) -> None',
        ),
    ),
    ('utility_api', 'SetGraphicMetalnessMapTexture'): (
        'VoidReadback',
        (
            'SetGraphicMetalnessMapTexture(arg0: int, arg1: str) -> None',
            'SetGraphicMetalnessMapTexture(arg0: str) -> None',
        ),
    ),
    ('utility_api', 'SetGraphicNormalMapTexture'): (
        'VoidReadback',
        (
            'SetGraphicNormalMapTexture(arg0: int, arg1: str) -> None',
            'SetGraphicNormalMapTexture(arg0: str) -> None',
        ),
    ),
    ('utility_api', 'SetGraphicOpacityMapTexture'): (
        'VoidReadback',
        (
            'SetGraphicOpacityMapTexture(arg0: int, arg1: str) -> None',
            'SetGraphicOpacityMapTexture(arg0: str) -> None',
        ),
    ),
    ('utility_api', 'SetGraphicRoughnessMapTexture'): (
        'VoidReadback',
        (
            'SetGraphicRoughnessMapTexture(arg0: int, arg1: str) -> None',
            'SetGraphicRoughnessMapTexture(arg0: str) -> None',
        ),
    ),
    ('utility_api', 'SetGraphicStyleBaseColorMapTextureDesaturation'): (
        'VoidReadback',
        (
            (
                'SetGraphicStyleBaseColorMapTextureDesaturation(arg0: int, arg1: int, arg2: b'
                'ool) -> None'
            ),
        ),
    ),
    ('utility_api', 'SetGraphicStyleColor'): (
        'BoolOrVoidReadback',
        (
            'SetGraphicStyleColor(arg0: float, arg1: float, arg2: float, arg3: float) -> bool',
            (
                'SetGraphicStyleColor(arg0: int, arg1: float, arg2: float, arg3: float, arg4:'
                ' float) -> bool'
            ),
            'SetGraphicStyleColor(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int) -> None',
            'SetGraphicStyleColor(arg0: int, arg1: int, arg2: str) -> bool',
            'SetGraphicStyleColor(arg0: int, arg1: str) -> bool',
        ),
    ),
    ('utility_api', 'SetGraphicStyleDimensions'): (
        'VoidReadback',
        (
            'SetGraphicStyleDimensions(arg0: int, arg1: float, arg2: float) -> None',
            'SetGraphicStyleDimensions(arg0: int, arg1: int, arg2: float, arg3: float) -> None',
        ),
    ),
    ('utility_api', 'SetGraphicStyleDimensionsOnPattern'): (
        'BooleanSuccess',
        (
            (
                'SetGraphicStyleDimensionsOnPattern(arg0: int, arg1: int, arg2: int, arg3: fl'
                'oat, arg4: float) -> bool'
            ),
        ),
    ),
    ('utility_api', 'SetGraphicStyleHeight'): (
        'VoidReadback',
        (
            'SetGraphicStyleHeight(arg0: int, arg1: float, arg2: bool) -> None',
        ),
    ),
    ('utility_api', 'SetGraphicStyleLocked'): (
        'VoidReadback',
        (
            'SetGraphicStyleLocked(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('utility_api', 'SetGraphicStyleName'): (
        'VoidReadback',
        (
            'SetGraphicStyleName(arg0: int, arg1: str) -> None',
        ),
    ),
    ('utility_api', 'SetGraphicStylePositionOnPattern'): (
        'BooleanSuccess',
        (
            (
                'SetGraphicStylePositionOnPattern(arg0: int, arg1: int, arg2: int, arg3: floa'
                't, arg4: float) -> bool'
            ),
        ),
    ),
    ('utility_api', 'SetGraphicStyleWidth'): (
        'VoidReadback',
        (
            'SetGraphicStyleWidth(arg0: int, arg1: float, arg2: bool) -> None',
        ),
    ),
    ('utility_api', 'SetMaterialProperties'): (
        'JsonSuccessPayload',
        (
            (
                'SetMaterialProperties(arg0: int, arg1: int, arg2: Marvelous::ObjectBrowserCo'
                'ntextOptions, arg3: Marvelous::MaterialPropertyOptions, arg4: Marvelous::Mat'
                'erialPropertyOptions) -> str'
            ),
        ),
    ),
    ('utility_api', 'SetMaterialTextureTransformations'): (
        'VoidReadback',
        (
            (
                'SetMaterialTextureTransformations(arg0: int, arg1: int, arg2: Marvelous::Obj'
                'ectBrowserContextOptions, arg3: Marvelous::PropertyEditorContextOptions, arg'
                '4: Marvelous::TransformOptions) -> None'
            ),
        ),
    ),
    ('utility_api', 'SetMetaDataForCurrentGarment'): (
        'VoidReadback',
        (
            'SetMetaDataForCurrentGarment(arg0: str) -> None',
        ),
    ),
    ('utility_api', 'SetNormalBlendingMethod'): (
        'VoidReadback',
        (
            'SetNormalBlendingMethod(arg0: int) -> None',
        ),
    ),
    ('utility_api', 'SetObjectBrowserContext'): (
        'VoidReadback',
        (
            'SetObjectBrowserContext(arg0: Marvelous::ObjectBrowserContextOptions) -> None',
        ),
    ),
    ('utility_api', 'SetPatternSnapShotImageOption'): (
        'VoidReadback',
        (
            (
                'SetPatternSnapShotImageOption(arg0: Marvelous::PatternSnapShotImageOption, a'
                'rg1: int) -> None'
            ),
        ),
    ),
    ('utility_api', 'SetPatternSnapShotInformationOption'): (
        'VoidReadback',
        (
            (
                'SetPatternSnapShotInformationOption(arg0: Marvelous::PatternSnapShotInformat'
                'ionOption, arg1: int) -> None'
            ),
        ),
    ),
    ('utility_api', 'SetPatternSnapShotLineOption'): (
        'VoidReadback',
        (
            (
                'SetPatternSnapShotLineOption(arg0: Marvelous::PatternSnapShotLineOption, arg'
                '1: int) -> None'
            ),
        ),
    ),
    ('utility_api', 'SetPatternSnapShotSizeOption'): (
        'VoidReadback',
        (
            (
                'SetPatternSnapShotSizeOption(arg0: Marvelous::PatternSnapShotSizeOption, arg'
                '1: int) -> None'
            ),
        ),
    ),
    ('utility_api', 'SetQualityRender'): (
        'VoidReadback',
        (
            'SetQualityRender(arg0: bool) -> None',
        ),
    ),
    ('utility_api', 'SetRenderImageVideoProperties'): (
        'VoidReadback',
        (
            'SetRenderImageVideoProperties(arg0: Marvelous::RenderImageVideoOptions) -> None',
        ),
    ),
    ('utility_api', 'SetRenderingProperties'): (
        'VoidReadback',
        (
            'SetRenderingProperties(arg0: Marvelous::RenderPropertyOptions) -> None',
        ),
    ),
    ('utility_api', 'SetSchematicRender'): (
        'VoidReadback',
        (
            'SetSchematicRender(arg0: bool) -> None',
        ),
    ),
    ('utility_api', 'SetShowHideAvatar'): (
        'VoidReadback',
        (
            'SetShowHideAvatar(arg0: bool) -> None',
            'SetShowHideAvatar(arg0: bool, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationAirDamping'): (
        'VoidReadback',
        (
            'SetSimulationAirDamping(arg0: float) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationCGFinishCondition'): (
        'VoidReadback',
        (
            'SetSimulationCGFinishCondition(arg0: int) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationCGIterationCount'): (
        'VoidReadback',
        (
            'SetSimulationCGIterationCount(arg0: int) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationCGResidual'): (
        'VoidReadback',
        (
            'SetSimulationCGResidual(arg0: float) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationGravity'): (
        'VoidReadback',
        (
            'SetSimulationGravity(arg0: float) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationGroundCollision'): (
        'VoidReadback',
        (
            'SetSimulationGroundCollision(arg0: bool) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationGroundHeight'): (
        'VoidReadback',
        (
            'SetSimulationGroundHeight(arg0: float) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationLayerBasedCollisionDetection'): (
        'VoidReadback',
        (
            'SetSimulationLayerBasedCollisionDetection(arg0: bool) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationNonlinearSimulation'): (
        'VoidReadback',
        (
            'SetSimulationNonlinearSimulation(arg0: bool) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationNumberOfCPUInUse'): (
        'VoidReadback',
        (
            'SetSimulationNumberOfCPUInUse(arg0: int) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationNumberOfSimulation'): (
        'VoidReadback',
        (
            'SetSimulationNumberOfSimulation(arg0: int) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationSelfCollisionAvoidanceStiffness'): (
        'VoidReadback',
        (
            'SetSimulationSelfCollisionAvoidanceStiffness(arg0: float) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationSelfCollisionIterationCount'): (
        'VoidReadback',
        (
            'SetSimulationSelfCollisionIterationCount(arg0: int) -> None',
        ),
    ),
    ('utility_api', 'SetSimulationTimeStep'): (
        'VoidReadback',
        (
            'SetSimulationTimeStep(arg0: float) -> None',
        ),
    ),
    ('utility_api', 'SetTopStitchColor'): (
        'BoolOrVoidReadback',
        (
            (
                'SetTopStitchColor(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int, arg'
                '5: int) -> None'
            ),
            'SetTopStitchColor(arg0: int, arg1: int, arg2: int, arg3: str) -> bool',
            'SetTopStitchColor(arg0: int, arg1: int, arg2: str) -> bool',
        ),
    ),
    ('utility_api', 'SetTopStitchOffsetIndex'): (
        'VoidReadback',
        (
            'SetTopStitchOffsetIndex(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'SetTrimDisplaySettings'): (
        'VoidReadback',
        (
            'SetTrimDisplaySettings(arg0: int, arg1: bool) -> None',
        ),
    ),
    ('utility_api', 'SetTrimMaterialProperties'): (
        'VoidReadback',
        (
            'SetTrimMaterialProperties(arg0: int, arg1: int, arg2: Dict[str, str]) -> None',
        ),
    ),
    ('utility_api', 'SetTrimStyleColor'): (
        'BoolOrVoidReadback',
        (
            (
                'SetTrimStyleColor(arg0: int, arg1: int, arg2: int, arg3: int, arg4: int, arg'
                '5: int) -> None'
            ),
            'SetTrimStyleColor(arg0: int, arg1: int, arg2: int, arg3: str) -> bool',
            'SetTrimStyleColor(arg0: int, arg1: int, arg2: str) -> bool',
        ),
    ),
    ('utility_api', 'SetViewPoint'): (
        'VoidReadback',
        (
            'SetViewPoint(arg0: int) -> None',
        ),
    ),
    ('utility_api', 'SetWindControllerSettings'): (
        'BooleanSuccess',
        (
            'SetWindControllerSettings(arg0: int, arg1: Marvelous::WindControllerOptions) -> bool',
        ),
    ),
    ('utility_api', 'SetWindPosition'): (
        'VoidReadback',
        (
            'SetWindPosition(arg0: float, arg1: float, arg2: float) -> None',
        ),
    ),
    ('utility_api', 'SetWindRotation'): (
        'VoidReadback',
        (
            'SetWindRotation(arg0: float, arg1: float, arg2: float) -> None',
        ),
    ),
    ('utility_api', 'SetZipperBottomStopperStyle'): (
        'VoidReadback',
        (
            'SetZipperBottomStopperStyle(arg0: int, arg1: str) -> None',
        ),
    ),
    ('utility_api', 'SetZipperPullerStyle'): (
        'VoidReadback',
        (
            'SetZipperPullerStyle(arg0: int, arg1: str) -> None',
        ),
    ),
    ('utility_api', 'SetZipperSliderStyle'): (
        'VoidReadback',
        (
            'SetZipperSliderStyle(arg0: int, arg1: str) -> None',
        ),
    ),
    ('utility_api', 'SetZipperStyleAssetType'): (
        'VoidReadback',
        (
            'SetZipperStyleAssetType(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'SetZipperStyleFunctionType'): (
        'VoidReadback',
        (
            'SetZipperStyleFunctionType(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'SetZipperStyleName'): (
        'VoidReadback',
        (
            'SetZipperStyleName(arg0: int, arg1: str) -> None',
        ),
    ),
    ('utility_api', 'SetZipperStyleTapeThickness'): (
        'VoidReadback',
        (
            'SetZipperStyleTapeThickness(arg0: int, arg1: float) -> None',
        ),
    ),
    ('utility_api', 'SetZipperStyleTeethType'): (
        'VoidReadback',
        (
            'SetZipperStyleTeethType(arg0: int, arg1: int) -> None',
        ),
    ),
    ('utility_api', 'SetZipperStyleTeethWidth'): (
        'VoidReadback',
        (
            'SetZipperStyleTeethWidth(arg0: int, arg1: float) -> None',
        ),
    ),
    ('utility_api', 'SetZipperStyleWeight'): (
        'VoidReadback',
        (
            'SetZipperStyleWeight(arg0: int, arg1: float) -> None',
        ),
    ),
    ('utility_api', 'SetZipperTopStopperStyle'): (
        'VoidReadback',
        (
            'SetZipperTopStopperStyle(arg0: int, arg1: str) -> None',
        ),
    ),
    ('utility_api', 'SetZoomView'): (
        'VoidReadback',
        (
            'SetZoomView() -> None',
        ),
    ),
    ('utility_api', 'Simulate'): (
        'BooleanSuccess',
        (
            'Simulate(arg0: int) -> bool',
        ),
    ),
    ('utility_api', 'UVPacking'): (
        'BooleanSuccess',
        (
            (
                'UVPacking(_bAll: bool, _bFixScaleRatio: bool, _bAdvancedSearch: bool, _paddi'
                'ng: float, _fidelity: int = 3, _roationAngleOptions: List[int] = [0]) -> boo'
                'l'
            ),
        ),
    ),
    ('utility_api', 'UnfastenAllButtons'): (
        'NonNegativeIndex',
        (
            'UnfastenAllButtons() -> int',
        ),
    ),
    ('utility_api', 'ValidateCLOFileW'): (
        'GetterValue',
        (
            'ValidateCLOFileW(arg0: str) -> Dict[str, str]',
        ),
    ),
}

MD263_DOMAIN_VOID_ADAPTERS: dict[tuple[str, str], str] = {
    ('fabric_api', 'AutoGenerateFabricDisplacementMap'): 'fabric_pbr_matches',
    ('fabric_api', 'AutoGenerateFabricNormalMap'): 'fabric_pbr_matches',
    ('fabric_api', 'AutoGenerateFabricOpacityMap'): 'fabric_pbr_matches',
    ('fabric_api', 'AutoGenerateFabricRoughnessMap'): 'fabric_pbr_matches',
    ('fabric_api', 'CombineZfab'): 'fabric_pbr_matches',
    ('fabric_api', 'DeleteFabricDisplacementMap'): 'fabric_pbr_matches',
    ('fabric_api', 'DeleteFabricNormalMap'): 'fabric_pbr_matches',
    ('fabric_api', 'DeleteFabricOpacityMap'): 'fabric_pbr_matches',
    ('fabric_api', 'DeleteFabricRoughnessMap'): 'fabric_pbr_matches',
    ('fabric_api', 'SetBaseTextureMapImageGivenFilePathW'): 'fabric_pbr_matches',
    ('fabric_api', 'SetDisplacementMapImageGivenFilePathW'): 'fabric_pbr_matches',
    ('fabric_api', 'SetFabricInformationW'): 'fabric_pbr_matches',
    ('fabric_api', 'SetMetalnessMapImageGivenFilePathW'): 'fabric_pbr_matches',
    ('fabric_api', 'SetNormalMapImageGivenFilePathW'): 'fabric_pbr_matches',
    ('fabric_api', 'SetOpacityMapImageGivenFilePathW'): 'fabric_pbr_matches',
    ('fabric_api', 'SetRoughnessMapImageGivenFilePathW'): 'fabric_pbr_matches',
    ('fabric_api', 'SetRoughnessType'): 'fabric_pbr_matches',
    ('fabric_api', 'SetRoughnessValueIntensity'): 'fabric_pbr_matches',
    ('fabric_api', 'SetRoughnessValueMapIntensity'): 'fabric_pbr_matches',
    ('fabric_api', 'SetRoughnessValueMapInvert'): 'fabric_pbr_matches',
    ('fabric_api', 'SetSubstancePreset'): 'fabric_pbr_matches',
    ('fabric_api', 'SetSubstanceResolution'): 'fabric_pbr_matches',
    ('fabric_api', 'SetTextureMapping'): 'fabric_pbr_matches',
    ('fabric_api', 'SetUseSameColorAsFront'): 'fabric_pbr_matches',
    ('fabric_api', 'SetUseSameMaterialAsFront'): 'fabric_pbr_matches',
    ('import_api', 'ImportTrim'): 'button_pair_info_readback',
    ('pattern_api', 'DeleteLine'): 'pattern_geometry_readback',
    ('pattern_api', 'DeletePoint'): 'pattern_geometry_readback',
    ('pattern_api', 'DistribueInternalLinesbetweenSegments'): 'pattern_geometry_readback',
    ('pattern_api', 'FlipPatternPiece'): 'pattern_geometry_readback',
    ('pattern_api', 'MovePatternPoint'): 'pattern_geometry_readback',
    ('pattern_api', 'OffsetAsInternalLine'): 'pattern_geometry_readback',
    ('pattern_api', 'SelectPatternViaIndex'): 'pattern_property_matches',
    ('pattern_api', 'SelectPatternViaName'): 'pattern_property_matches',
    ('pattern_api', 'SetAddlThicknessCollision'): 'physics_property_matches',
    ('pattern_api', 'SetArrangementOrientation'): 'arrangement_property_readback',
    ('pattern_api', 'SetArrangementShapeStyleW'): 'arrangement_property_readback',
    ('pattern_api', 'SetHeightShrinkagePercentage'): 'physics_property_matches',
    ('pattern_api', 'SetParticleDistanceOfPatterns'): 'physics_property_matches',
    ('pattern_api', 'SetPatternArchiveState'): 'physics_property_matches',
    ('pattern_api', 'SetPatternAssignedTopstitchCurved'): 'topstitch_assigned_matches',
    ('pattern_api', 'SetPatternAssignedTopstitchCurvedLength'): 'topstitch_assigned_matches',
    ('pattern_api', 'SetPatternAssignedTopstitchCurvedRightAngled'): 'topstitch_assigned_matches',
    ('pattern_api', 'SetPatternAssignedTopstitchExtendEnd'): 'topstitch_assigned_matches',
    ('pattern_api', 'SetPatternAssignedTopstitchExtendStart'): 'topstitch_assigned_matches',
    ('pattern_api', 'SetPatternAssignedTopstitchStyle'): 'topstitch_assigned_matches',
    ('pattern_api', 'SetPatternAssignedTopstitchZOffset'): 'topstitch_assigned_matches',
    ('pattern_api', 'SetPatternFreeze'): 'physics_property_matches',
    ('pattern_api', 'SetPatternHide3D'): 'physics_property_matches',
    ('pattern_api', 'SetPatternLock'): 'physics_property_matches',
    ('pattern_api', 'SetPatternPieceClassification'): 'pattern_property_matches',
    ('pattern_api', 'SetPatternPieceElastic'): 'physics_property_matches',
    ('pattern_api', 'SetPatternPieceElasticSegmentLength'): 'physics_property_matches',
    ('pattern_api', 'SetPatternPieceElasticStrength'): 'physics_property_matches',
    ('pattern_api', 'SetPatternPieceElasticStrengthRatio'): 'physics_property_matches',
    ('pattern_api', 'SetPatternPieceElasticTotalLength'): 'physics_property_matches',
    ('pattern_api', 'SetPatternPieceFabricIndex'): 'fabric_pbr_matches',
    ('pattern_api', 'SetPatternPieceMove'): 'pattern_property_matches',
    ('pattern_api', 'SetPatternPiecePos'): 'pattern_property_matches',
    ('pattern_api', 'SetPatternPieceSametapingWidth'): 'pattern_property_matches',
    ('pattern_api', 'SetPatternPieceSeamtaping'): 'pattern_property_matches',
    ('pattern_api', 'SetPatternPieceSolidify'): 'physics_property_matches',
    ('pattern_api', 'SetPatternPieceSolidifyStrengthen'): 'physics_property_matches',
    ('pattern_api', 'SetPatternStrengthen'): 'physics_property_matches',
    ('pattern_api', 'SetWidthShrinkagePercentage'): 'physics_property_matches',
    ('utility_api', 'AlignAvatarsAndGarmentToCenter'): 'arrangement_property_readback',
    ('utility_api', 'AutoGenerateGraphicDisplacementMap'): 'graphic_placement_readback',
    ('utility_api', 'AutoGenerateGraphicNormalMap'): 'graphic_placement_readback',
    ('utility_api', 'AutoGenerateGraphicOpacityMap'): 'graphic_placement_readback',
    ('utility_api', 'AutoGenerateGraphicRoughnessMap'): 'graphic_placement_readback',
    ('utility_api', 'ChangeMetaDataValueForCurrentGarment'): 'fabric_pbr_matches',
    ('utility_api', 'DeleteGraphicDisplacementMap'): 'graphic_placement_readback',
    ('utility_api', 'DeleteGraphicNormalMap'): 'graphic_placement_readback',
    ('utility_api', 'DeleteGraphicOpacityMap'): 'graphic_placement_readback',
    ('utility_api', 'DeleteGraphicRoughnessMap'): 'graphic_placement_readback',
    ('utility_api', 'LoadCustomViewIn3DWindow'): 'pattern_property_matches',
    ('utility_api', 'Refresh3DWindow'): 'pattern_property_matches',
    ('utility_api', 'ResetClothArrangement'): 'physics_property_matches',
    ('utility_api', 'Set3DGarmentRenderingStyle'): 'pattern_property_matches',
    ('utility_api', 'SetBaseTextureMapImageDesaturation'): 'fabric_pbr_matches',
    ('utility_api', 'SetButtonHeadStyleColor'): 'button_pair_info_readback',
    ('utility_api', 'SetButtonHoleStyleColor'): 'button_pair_info_readback',
    ('utility_api', 'SetCamViewPoint'): 'pattern_property_matches',
    ('utility_api', 'SetCropBackground'): 'pattern_property_matches',
    ('utility_api', 'SetEnvironmentDisplayProperties'): 'pattern_property_matches',
    ('utility_api', 'SetFormat3DBackground'): 'pattern_property_matches',
    ('utility_api', 'SetGarmentDisplayProperties'): 'pattern_property_matches',
    ('utility_api', 'SetGraphicBaseColorMapTexture'): 'graphic_placement_readback',
    ('utility_api', 'SetGraphicDisplacementMapTexture'): 'graphic_placement_readback',
    ('utility_api', 'SetGraphicInstanceLocked'): 'graphic_placement_readback',
    ('utility_api', 'SetGraphicMetalnessMapTexture'): 'graphic_placement_readback',
    ('utility_api', 'SetGraphicNormalMapTexture'): 'graphic_placement_readback',
    ('utility_api', 'SetGraphicOpacityMapTexture'): 'graphic_placement_readback',
    ('utility_api', 'SetGraphicRoughnessMapTexture'): 'graphic_placement_readback',
    ('utility_api', 'SetGraphicStyleBaseColorMapTextureDesaturation'): 'graphic_placement_readback',
    ('utility_api', 'SetGraphicStyleDimensions'): 'graphic_placement_readback',
    ('utility_api', 'SetGraphicStyleHeight'): 'graphic_placement_readback',
    ('utility_api', 'SetGraphicStyleLocked'): 'graphic_placement_readback',
    ('utility_api', 'SetGraphicStyleName'): 'graphic_placement_readback',
    ('utility_api', 'SetGraphicStyleWidth'): 'graphic_placement_readback',
    ('utility_api', 'SetMaterialTextureTransformations'): 'fabric_pbr_matches',
    ('utility_api', 'SetMetaDataForCurrentGarment'): 'fabric_pbr_matches',
    ('utility_api', 'SetNormalBlendingMethod'): 'fabric_pbr_matches',
    ('utility_api', 'SetObjectBrowserContext'): 'fabric_pbr_matches',
    ('utility_api', 'SetPatternSnapShotImageOption'): 'pattern_property_matches',
    ('utility_api', 'SetPatternSnapShotInformationOption'): 'pattern_property_matches',
    ('utility_api', 'SetPatternSnapShotLineOption'): 'pattern_property_matches',
    ('utility_api', 'SetPatternSnapShotSizeOption'): 'pattern_property_matches',
    ('utility_api', 'SetQualityRender'): 'pattern_property_matches',
    ('utility_api', 'SetRenderImageVideoProperties'): 'pattern_property_matches',
    ('utility_api', 'SetRenderingProperties'): 'pattern_property_matches',
    ('utility_api', 'SetSchematicRender'): 'pattern_property_matches',
    ('utility_api', 'SetSimulationAirDamping'): 'physics_property_matches',
    ('utility_api', 'SetSimulationCGFinishCondition'): 'physics_property_matches',
    ('utility_api', 'SetSimulationCGIterationCount'): 'physics_property_matches',
    ('utility_api', 'SetSimulationCGResidual'): 'physics_property_matches',
    ('utility_api', 'SetSimulationGravity'): 'physics_property_matches',
    ('utility_api', 'SetSimulationGroundCollision'): 'physics_property_matches',
    ('utility_api', 'SetSimulationGroundHeight'): 'physics_property_matches',
    ('utility_api', 'SetSimulationLayerBasedCollisionDetection'): 'physics_property_matches',
    ('utility_api', 'SetSimulationNonlinearSimulation'): 'physics_property_matches',
    ('utility_api', 'SetSimulationNumberOfCPUInUse'): 'physics_property_matches',
    ('utility_api', 'SetSimulationNumberOfSimulation'): 'physics_property_matches',
    ('utility_api', 'SetSimulationSelfCollisionAvoidanceStiffness'): 'physics_property_matches',
    ('utility_api', 'SetSimulationSelfCollisionIterationCount'): 'physics_property_matches',
    ('utility_api', 'SetSimulationTimeStep'): 'physics_property_matches',
    ('utility_api', 'SetTopStitchColor'): 'topstitch_assigned_matches',
    ('utility_api', 'SetTopStitchOffsetIndex'): 'topstitch_assigned_matches',
    ('utility_api', 'SetTrimDisplaySettings'): 'button_pair_info_readback',
    ('utility_api', 'SetTrimMaterialProperties'): 'button_pair_info_readback',
    ('utility_api', 'SetTrimStyleColor'): 'button_pair_info_readback',
    ('utility_api', 'SetViewPoint'): 'pattern_property_matches',
    ('utility_api', 'SetWindPosition'): 'physics_property_matches',
    ('utility_api', 'SetWindRotation'): 'physics_property_matches',
    ('utility_api', 'SetZipperBottomStopperStyle'): 'button_pair_info_readback',
    ('utility_api', 'SetZipperPullerStyle'): 'button_pair_info_readback',
    ('utility_api', 'SetZipperSliderStyle'): 'button_pair_info_readback',
    ('utility_api', 'SetZipperStyleAssetType'): 'button_pair_info_readback',
    ('utility_api', 'SetZipperStyleFunctionType'): 'button_pair_info_readback',
    ('utility_api', 'SetZipperStyleName'): 'button_pair_info_readback',
    ('utility_api', 'SetZipperStyleTapeThickness'): 'button_pair_info_readback',
    ('utility_api', 'SetZipperStyleTeethType'): 'button_pair_info_readback',
    ('utility_api', 'SetZipperStyleTeethWidth'): 'button_pair_info_readback',
    ('utility_api', 'SetZipperStyleWeight'): 'button_pair_info_readback',
    ('utility_api', 'SetZipperTopStopperStyle'): 'button_pair_info_readback',
    ('utility_api', 'SetZoomView'): 'pattern_property_matches',
}

MD263_SPECIAL_VOID_READBACKS: dict[tuple[str, str], str] = {
    ('pattern_api', 'DeletePatternPiece'): 'pattern_count_decrement',
    ('pattern_api', 'InstancePatternPiece'): 'pattern_count_increment',
    ('pattern_api', 'InstancePatternPieceWithPatternName'): 'pattern_count_increment',
    ('pattern_api', 'LayerClonePatternPieceMove'): 'pattern_count_increment',
    ('pattern_api', 'LayerClonePatternPiecePos'): 'pattern_count_increment',
    ('pattern_api', 'SetArrangement'): 'arrangement_of_pattern',
    ('pattern_api', 'SetArrangementPosition'): 'arrangement_of_pattern',
    ('pattern_api', 'SetArrangementShapeStyle'): 'arrangement_of_pattern',
    ('pattern_api', 'SetBackUVExpansion'): 'pattern_bool_getter:GetBackUVExpansion',
    ('pattern_api', 'SetSideUVExpansion'): 'pattern_bool_getter:GetSideUVExpansion',
    ('pattern_api', 'SymmetryPatternPiece'): 'pattern_count_increment',
    ('pattern_api', 'SymmetryPatternPieceWithPatternName'): 'pattern_count_increment',
    ('utility_api', 'FitAllUV'): 'pattern_count_stable',
    ('utility_api', 'NewProject'): 'pattern_count_zero',
    ('utility_api', 'ResetUVTo2DArrangement'): 'pattern_count_stable',
    ('utility_api', 'SetAvatarOpacityMapByIndex'): 'avatar_opacity_maps_readback',
    ('utility_api', 'SetAvatarProperties'): 'avatar_properties_readback',
    ('utility_api', 'SetAvatarSmooth'): 'avatar_count_stable',
    ('utility_api', 'SetAvatarSoftBodyStiffness'): 'avatar_float_getter:GetAvatarSoftBodyStiffness',
    ('utility_api', 'SetAvatarTexureMap'): 'avatar_list_getter:GetAvatarTexureMap',
    ('utility_api', 'SetShowHideAvatar'): 'avatar_count_stable',
}
