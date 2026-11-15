"""Explicit export profiles: no target-tool names, native defaults or guessed enums.

Field spelling/types: https://developer.marvelousdesigner.com/optiontype.html
Axis integer meanings and scale/unit correspondence must come from a reviewed
runtime mapping. Merely describing them does not verify a consumer import.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from ..shared.codec import canonical_bytes, loads
from ..output_quality import OutputQualityProfile

# Export-facing fields documented for ImportExportOption. Import-only properties
# and authentication credentials are intentionally not accepted here.
_BOOL_FIELDS = (
    "bExportGarment",
    "bExportAvatar",
    "bSingleObject",
    "bThin",
    "bUnifiedUVCoordinates",
    "bCreateUnifiedTexture",
    "bUseInifinteSeams",
    "unifiedTextureBakeRelateive",
    "bUnifiedDiffuseMap",
    "bUnifiedNormalMap",
    "bUnifiedMetalnessMap",
    "bUnifiedRoughnessMap",
    "bUnifiedOpacityMap",
    "bUnifiedDisplacementMap",
    "bIncludeHiddenObject",
    "bIncludeInnerShape",
    "bInvertX",
    "bInvertY",
    "bInvertZ",
    "bSaveColorWays",
    "bSaveInZip",
    "bDiffuseColorCombined",
    "bExcludeAmbient",
    "bOpacityMap",
    "bMetaData",
    "bEmbedded",
    "bExportLight",
    "bExportFabric",
    "bExportAnimation",
    "bSaveColorWaysSingleFile",
    "bTrace2DPatternsUVMap",
    "bCreateMetallicRoughnessMap",
)
EXPORT_FIELD_TYPES = {
    **{name: "bool" for name in _BOOL_FIELDS},
    "unifiedTextureSize": "float",
    "unifiedTextureFillSeamSize": "int",
    "unifiedTextureBakeMargin": "float",
    "scale": "float",
    "axisX": "int",
    "axisY": "int",
    "axisZ": "int",
}
# Runtime descriptor observed on MD 2026.1; its value is separately probed
# before an installer may bind it. It does not change static profile defaults.
CACHE_EXPORT_FIELD_TYPES = {'bCreateClothCacheAnimation': 'bool'}
LEVELS = ("presence", "structure", "dependency_closure", "consumer")
# ExportUSDOption is absent from the documented option list. These ten fields were
# observed on MD2026 by reading the pybind11 class dictionary and then one constructed
# value object (artifacts/host-fixtures/usd-option-probe-20260922.json): names, runtime
# types and defaults are measurement, not documentation.
USD_FIELD_TYPES = {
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
USD_OPTION_EVIDENCE = "usd-option-probe-20260922"
FORMATS = {
    "obj": ("ExportOBJW", ".obj"),
    "fbx": ("ExportFBXW", ".fbx"),
    "usd": ("ExportUSDW", ".usd"),
    "alembic": ("ExportAlembicW", ".abc"),
}


class ExportError(ValueError):
    def __init__(self, reason_code: str, detail: str = ""):
        self.reason_code = reason_code
        super().__init__(reason_code + (": " + detail if detail else ""))


@dataclass(frozen=True)
class CoordinateMapping:
    unit: str
    meters_per_unit: float
    scale: float
    axes: tuple[str, str, str]
    native_axes: tuple[int, int, int]
    invert: tuple[bool, bool, bool]
    evidence_id: str

    def __post_init__(self):
        if not self.unit or not self.evidence_id:
            raise ExportError("COORDINATE_MAPPING_REQUIRED")
        for number in (self.meters_per_unit, self.scale):
            if type(number) not in (int, float) or not math.isfinite(number) or number <= 0:
                raise ExportError("COORDINATE_MAPPING_INVALID")
        if (
            len(self.axes) != 3
            or any(a not in {"X", "Y", "Z"} for a in self.axes)
            or len(set(self.axes)) != 3
            or len(self.native_axes) != 3
            or any(type(a) is not int for a in self.native_axes)
            or len(set(self.native_axes)) != 3
            or len(self.invert) != 3
            or any(type(a) is not bool for a in self.invert)
        ):
            raise ExportError("COORDINATE_MAPPING_INVALID")


@dataclass(frozen=True)
class ExportProfile:
    id: str
    format: str
    coordinates: CoordinateMapping
    options: dict[str, Any]
    required_level: str
    require_uv: bool
    require_materials: bool
    material_scope: str
    expected_files: tuple[str, ...]
    # ExportUSDOption fields are absent from the current official option list.
    # A reviewed runtime field schema must be supplied before USD can be called.
    usd_options: dict[str, Any] | None = None
    consumer_id: str | None = None
    consumer_expectation: dict | None = None
    animation_scope: str = 'none'
    quality: OutputQualityProfile | None = None

    def __post_init__(self):
        if not self.id or self.format not in FORMATS or self.required_level not in LEVELS:
            raise ExportError("EXPORT_PROFILE_INVALID")
        if type(self.require_uv) is not bool or type(self.require_materials) is not bool:
            raise ExportError("EXPORT_PROFILE_INVALID")
        if self.material_scope != "current_colorway":
            raise ExportError("MATERIAL_SCOPE_ADAPTER_REQUIRED")
        if self.animation_scope not in ('none', 'cloth_cache'):
            raise ExportError('ANIMATION_EXPORT_SCOPE_INVALID')
        if self.animation_scope == 'cloth_cache' and self.format != 'usd':
            raise ExportError('ANIMATION_EXPORT_FORMAT_UNSUPPORTED')
        if not self.expected_files or len(set(self.expected_files)) != len(self.expected_files):
            raise ExportError("EXPECTED_ARTIFACTS_REQUIRED")
        if self.required_level == "consumer" and not self.consumer_id:
            raise ExportError("CONSUMER_ID_REQUIRED")
        if self.quality is not None and not isinstance(self.quality, OutputQualityProfile):
            raise ExportError("OUTPUT_QUALITY_PROFILE_INVALID")
        # Snapshot mutable caller input, without implicit type conversion.
        object.__setattr__(self, "options", loads(canonical_bytes(self.options)))
        if self.usd_options is not None:
            object.__setattr__(self, "usd_options", loads(canonical_bytes(self.usd_options)))


@dataclass(frozen=True)
class ReviewedExportBinding:
    """Installer/lead-owned configuration; never deserialize this from tool arguments."""

    approval_id: str
    runtime_fingerprint: str
    coordinate_evidence_id: str
    option_fields: dict[str, dict[str, str]]
    # Explicitly reviewed unused fields need not be set; never infer irrelevance.
    inactive_fields: frozenset[str] = frozenset()
    # Documented fields the observed runtime does not expose. Each one must carry
    # its observed failure text; absence is never inferred from a missing value.
    unavailable_fields: frozenset[str] = frozenset()
    unavailable_field_evidence: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        if not self.approval_id or not self.runtime_fingerprint or not self.coordinate_evidence_id:
            raise ExportError("EXPORT_BINDING_UNRESOLVED")
        if not self.inactive_fields <= set(EXPORT_FIELD_TYPES):
            raise ExportError("UNKNOWN_INACTIVE_EXPORT_FIELD")
        if (
            not self.unavailable_fields <= set(EXPORT_FIELD_TYPES)
            or self.unavailable_fields & self.inactive_fields
        ):
            raise ExportError("UNKNOWN_UNAVAILABLE_EXPORT_FIELD")
        if set(self.unavailable_field_evidence) != set(self.unavailable_fields) or any(
            type(value) is not str or not value.strip()
            for value in self.unavailable_field_evidence.values()
        ):
            raise ExportError("UNAVAILABLE_EXPORT_FIELD_EVIDENCE_REQUIRED")
        essential = {
            "bExportGarment",
            "bExportAvatar",
            "bIncludeHiddenObject",
            "bSingleObject",
            "bThin",
            "bUnifiedUVCoordinates",
            "bCreateUnifiedTexture",
            "bExportFabric",
            "scale",
            "axisX",
            "axisY",
            "axisZ",
            "bInvertX",
            "bInvertY",
            "bInvertZ",
            "bExportAnimation",
            "bSaveInZip",
            "bSaveColorWays",
            "bSaveColorWaysSingleFile",
        }
        if self.inactive_fields & essential:
            raise ExportError("ESSENTIAL_EXPORT_FIELD_INACTIVE")


def profile_from_mapping(value: dict[str, Any]) -> ExportProfile:
    """Parse an installer-owned JSON profile without I/O or granting authority.

    This validates the profile's shape and declared values. It does not create a
    ReviewedExportBinding, authenticate evidence IDs, or prove runtime presence.
    compile_export_options still checks completeness against that separate binding.
    The tool boundary should accept a configured profile ID, not this mapping.
    """
    if type(value) is not dict:
        raise ExportError("EXPORT_PROFILE_MAPPING_INVALID")
    value = loads(canonical_bytes(value))
    required = {
        "id",
        "format",
        "coordinates",
        "options",
        "required_level",
        "require_uv",
        "require_materials",
        "material_scope",
        "expected_files",
    }
    optional = {"usd_options", "consumer_id", "consumer_expectation", "animation_scope", "quality"}
    if not required <= set(value) or set(value) - required - optional:
        raise ExportError("EXPORT_PROFILE_FIELDS_MISMATCH")
    for name in ("id", "format", "required_level", "material_scope"):
        if type(value[name]) is not str or not value[name].strip():
            raise ExportError("EXPORT_PROFILE_MAPPING_INVALID", name)
    for name in ("options", "usd_options", "consumer_expectation"):
        if (name == "options" or value.get(name) is not None) and type(value[name]) is not dict:
            raise ExportError("EXPORT_PROFILE_MAPPING_INVALID", name)
    if value.get("consumer_id") is not None and (
        type(value["consumer_id"]) is not str or not value["consumer_id"].strip()
    ):
        raise ExportError("EXPORT_PROFILE_MAPPING_INVALID", "consumer_id")
    names = value["expected_files"]
    if type(names) is not list or any(type(name) is not str or not name.strip() for name in names):
        raise ExportError("EXPORT_PROFILE_MAPPING_INVALID", "expected_files")
    coordinate = value["coordinates"]
    coordinate_fields = {
        "unit",
        "meters_per_unit",
        "scale",
        "axes",
        "native_axes",
        "invert",
        "evidence_id",
    }
    if type(coordinate) is not dict or set(coordinate) != coordinate_fields:
        raise ExportError("COORDINATE_MAPPING_INVALID")
    for name in ("unit", "evidence_id"):
        if type(coordinate[name]) is not str or not coordinate[name].strip():
            raise ExportError("COORDINATE_MAPPING_INVALID", name)
    for name, kind in (("axes", str), ("native_axes", int), ("invert", bool)):
        items = coordinate[name]
        if (
            type(items) is not list
            or len(items) != 3
            or any(type(item) is not kind for item in items)
        ):
            raise ExportError("COORDINATE_MAPPING_INVALID", name)
        coordinate[name] = tuple(items)
    for name, item in value["options"].items():
        annotation = {**EXPORT_FIELD_TYPES, **CACHE_EXPORT_FIELD_TYPES}.get(name)
        kind = {"bool": bool, "int": int, "float": float}.get(annotation)
        if kind is None or type(item) is not kind:
            raise ExportError("EXPORT_OPTION_TYPE_MISMATCH", name)
    value["coordinates"] = CoordinateMapping(**coordinate)
    value["expected_files"] = tuple(names)
    if value.get("quality") is not None:
        from ..output_quality import profile_from_mapping as quality_from_mapping

        value["quality"] = quality_from_mapping(value["quality"])
    return ExportProfile(**value)
