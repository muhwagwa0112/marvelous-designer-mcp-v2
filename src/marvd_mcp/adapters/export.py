"""Compile declared profiles into typed native calls; no native execution or probing."""

from __future__ import annotations

import math
from pathlib import Path

from ..presets.export_profiles import (
    CACHE_EXPORT_FIELD_TYPES,
    EXPORT_FIELD_TYPES,
    FORMATS,
    ExportError,
    ExportProfile,
    ReviewedExportBinding,
)
from ..shared.codec import canonical_bytes, loads


def _typed_fields(values: dict, schema: dict) -> None:
    if type(values) is not dict or set(values) != set(schema):
        raise ExportError("EXPORT_OPTION_FIELDS_MISMATCH")
    for name, value in values.items():
        annotation = schema[name]
        valid = (
            (annotation == "bool" and type(value) is bool)
            or (annotation == "int" and type(value) is int)
            or (annotation in {"float", "double"} and type(value) is float and math.isfinite(value))
            or (annotation == "str" and type(value) is str)
        )
        if not valid:
            raise ExportError("EXPORT_OPTION_TYPE_MISMATCH", name)


def compile_export_options(
    profile: ExportProfile, binding: ReviewedExportBinding, *, runtime_fingerprint: str
) -> list[dict]:
    if (
        binding.runtime_fingerprint != runtime_fingerprint
        or binding.coordinate_evidence_id != profile.coordinates.evidence_id
    ):
        raise ExportError("EXPORT_BINDING_STALE")
    required = set(EXPORT_FIELD_TYPES) - binding.inactive_fields - binding.unavailable_fields
    schema = dict(EXPORT_FIELD_TYPES)
    if profile.animation_scope == 'cloth_cache':
        required.update(CACHE_EXPORT_FIELD_TYPES)
        schema.update(CACHE_EXPORT_FIELD_TYPES)
        if (
            profile.options.get('bCreateClothCacheAnimation') is not True
            or profile.options.get('bExportGarment') is not True
            or profile.options.get('bExportAvatar') is not False
        ):
            raise ExportError('CLOTH_CACHE_EXPORT_SCOPE_REQUIRED')
    if set(profile.options) != required:
        raise ExportError(
            "EXPLICIT_EXPORT_OPTIONS_REQUIRED",
            "missing="
            + ",".join(sorted(required - set(profile.options)))
            + "; unexpected="
            + ",".join(sorted(set(profile.options) - required)),
        )
    known = binding.option_fields.get("ImportExportOption", {})
    if any(known.get(name) != schema[name] for name in required):
        raise ExportError("RUNTIME_OPTION_FIELD_UNCONFIRMED")
    _typed_fields(profile.options, {name: schema[name] for name in required})
    options = profile.options
    coord = profile.coordinates
    if (
        options["scale"] != coord.scale
        or tuple(options["axis" + axis] for axis in "XYZ") != coord.native_axes
        or tuple(options["bInvert" + axis] for axis in "XYZ") != coord.invert
    ):
        raise ExportError("COORDINATE_OPTION_MISMATCH")
    if not (options["bExportGarment"] or options["bExportAvatar"]):
        raise ExportError("EXPORT_TARGET_EMPTY")
    if any(
        options.get(name) for name in ("bSaveInZip", "bSaveColorWays", "bSaveColorWaysSingleFile")
    ):
        raise ExportError("STATIC_EXPORT_SCOPE_UNSUPPORTED")
    # Only a field whose observed runtime failure is recorded on the binding may be
    # absent; an undeclared absence must never silently drop the scope guard.
    animation = options.get("bExportAnimation")
    if animation is not False and "bExportAnimation" not in binding.unavailable_fields:
        raise ExportError("STATIC_EXPORT_SCOPE_UNSUPPORTED")
    if profile.require_materials and not options["bExportFabric"]:
        raise ExportError("MATERIAL_OPTION_MISMATCH")
    for name in ("unifiedTextureSize", "unifiedTextureFillSeamSize", "unifiedTextureBakeMargin"):
        if name in options and options[name] < 0:
            raise ExportError("EXPORT_OPTION_RANGE_INVALID", name)
    result = [{"$codec": "native", "type": "ImportExportOption", "fields": options}]
    if profile.format == "usd":
        schema = binding.option_fields.get("ExportUSDOption")
        if not schema or profile.usd_options is None:
            raise ExportError("USD_OPTION_CONTRACT_UNRESOLVED")
        _typed_fields(profile.usd_options, schema)
        result.append(
            {"$codec": "native", "type": "ExportUSDOption", "fields": profile.usd_options}
        )
    elif profile.usd_options is not None:
        raise ExportError("UNEXPECTED_USD_OPTIONS")
    return loads(canonical_bytes(result))


def export_operation(profile: ExportProfile, output_path: Path, options: list[dict]) -> dict:
    function, extension = FORMATS[profile.format]
    permitted = {".usd", ".usda", ".usdc"} if profile.format == "usd" else {extension}
    if output_path.suffix.lower() not in permitted:
        raise ExportError("EXPORT_EXTENSION_MISMATCH")
    return {
        "kind": "api",
        "capability_id": "api.export_api." + function,
        "module": "export_api",
        "function": function,
        "workflow": None,
        "args": [str(output_path), *options],
        "kwargs": {},
    }
