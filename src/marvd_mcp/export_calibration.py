"""Explicit MD2026 OBJ calibration calls; coordinate meanings remain unqualified.

This is not a production ExportProfile. Native output and parsed dependencies can
be observed before a length/axis mapping is qualified. Missing native options are
reported rather than invented, and no consumer or physical-unit evidence is issued.
"""

from __future__ import annotations

from .contracts import runtime_fingerprint
from .presets.export_profiles import EXPORT_FIELD_TYPES, USD_FIELD_TYPES, USD_OPTION_EVIDENCE
from .shared.codec import canonical_bytes, digest, loads

SIGNATURE = 'ExportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]'
FBX_SIGNATURE = 'ExportFBXW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]'
ALEMBIC_SIGNATURE = 'ExportAlembicW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]'
USD_SIGNATURE = (
    'ExportUSDW(arg0: str, arg1: Marvelous::ImportExportOption, '
    'arg2: Marvelous::ExportUSDOption) -> List[str]'
)


def _mesh_fields(runtime, *, strict_types):
    options = [
        row for row in runtime.get('option_types', []) if row.get('name') == 'ImportExportOption'
    ]
    if len(options) != 1 or options[0].get('error') is not None:
        raise ValueError('EXPORT_CALIBRATION_OPTIONS_UNAVAILABLE')
    observed = {row['name']: row for row in options[0]['fields']}
    if strict_types:
        unavailable = observed.get('bExportAnimation', {})
        if (
            len(observed) != len(options[0]['fields'])
            or unavailable.get('default_observed') is not False
            or unavailable.get('error') != 'AttributeError'
            or any(
                type(observed.get(name, {}).get('value')).__name__ != kind
                for name, kind in EXPORT_FIELD_TYPES.items()
                if name != 'bExportAnimation'
            )
        ):
            raise ValueError('EXPORT_CALIBRATION_OPTION_SCHEMA_CHANGED')
    fields = {
        name: kind
        for name, kind in EXPORT_FIELD_TYPES.items()
        if name in observed
        and observed[name].get('default_observed') is True
        and observed[name].get('runtime_type') == kind
    }
    missing = set(EXPORT_FIELD_TYPES) - set(fields)
    # Only this exact observed mismatch has been scoped. A different missing field
    # requires investigation; there is no general omit-unavailable-options rule.
    if missing != {'bExportAnimation'}:
        raise ValueError('EXPORT_CALIBRATION_OPTION_SCHEMA_CHANGED')
    return fields, missing


def build_calibration_binding(
    runtime: dict, *, profile_id: str, function: str = 'ExportOBJW', signature: str = SIGNATURE
) -> dict:
    """Reviewed calibration binding for one observed mesh exporter overload."""
    current_mesh = runtime.get('md_build') == '2026.1.263.59265' and (function, signature) in {
        ('ExportOBJW', SIGNATURE),
        ('ExportFBXW', FBX_SIGNATURE),
        ('ExportAlembicW', ALEMBIC_SIGNATURE),
    }
    if (runtime.get('md_build') != '2026.1.149.58486' and not current_mesh) or runtime.get(
        'python_abi'
    ) != 'cpython-311':
        raise ValueError('EXPORT_CALIBRATION_RUNTIME_UNSUPPORTED')
    fingerprint = runtime_fingerprint(runtime)
    functions = runtime.get('modules', {}).get('export_api', {}).get('functions', [])
    actual = [row for row in functions if row.get('name') == function]
    if not fingerprint or len(actual) != 1 or actual[0].get('signatures') != [signature]:
        raise ValueError('EXPORT_CALIBRATION_SIGNATURE_UNRESOLVED')
    fields, missing = _mesh_fields(runtime, strict_types=current_mesh)
    binding = {
        'profile_id': profile_id,
        'kind': 'api',
        'module': 'export_api',
        'function': function,
        'workflow': None,
        'signature': signature,
        'effects': ['scene_read', 'file_write'],
        'return_rule': 'ArtifactSet',
        'required_postconditions': ['artifact_presence'],
        'preconditions': ['calibration_options_explicit', 'fresh_output_approved'],
        'paths': [{'position': 0, 'name': 'arg0', 'direction': 'output'}],
        'option_fields': {'ImportExportOption': fields},
        'runtime_fingerprint': fingerprint,
        'scope': function
        + ' calibration artifact only; unit/axes/animation-option semantics unqualified',
        'unavailable_documented_fields': sorted(missing),
        'source': 'https://developer.marvelousdesigner.com/optiontype.html',
        'observed_signature_source': 'signed runtime manifest: ' + fingerprint
        if current_mesh
        else 'artifacts/host-fixtures/catalogfix-runtime-manifest.json',
    }
    binding['contract_sha256'] = digest(binding)
    return binding


def calibration_options(
    binding: dict,
    *,
    scale: float,
    axes: tuple[int, int, int],
    invert: tuple[bool, bool, bool] = (False, False, False),
) -> dict:
    import math

    if (
        type(scale) is not float
        or not math.isfinite(scale)
        or scale <= 0
        or len(axes) != 3
        or set(axes) != {0, 1, 2}
        or any(type(item) is not int for item in axes)
        or len(invert) != 3
        or any(type(item) is not bool for item in invert)
    ):
        raise ValueError('EXPORT_CALIBRATION_CANDIDATE_INVALID')
    schema = binding['option_fields']['ImportExportOption']
    if set(schema) != set(EXPORT_FIELD_TYPES) - {'bExportAnimation'}:
        raise ValueError('EXPORT_CALIBRATION_OPTION_SCHEMA_CHANGED')
    # Explicit choices, not native constructor defaults. Numeric axis values are
    # experimental inputs here, not an asserted X/Y/Z enumeration mapping.
    values = {name: False for name, kind in schema.items() if kind == 'bool'}
    values.update(
        bExportGarment=True,
        bExportAvatar=False,
        bSingleObject=False,
        bThin=True,
        bExportFabric=True,
        unifiedTextureSize=2048.0,
        unifiedTextureFillSeamSize=0,
        unifiedTextureBakeMargin=0.0,
        scale=scale,
        axisX=axes[0],
        axisY=axes[1],
        axisZ=axes[2],
        bInvertX=invert[0],
        bInvertY=invert[1],
        bInvertZ=invert[2],
    )
    if set(values) != set(schema):
        raise ValueError('EXPORT_CALIBRATION_OPTIONS_INCOMPLETE')
    return loads(
        canonical_bytes({'$codec': 'native', 'type': 'ImportExportOption', 'fields': values})
    )


def build_usd_calibration_binding(runtime: dict, *, profile_id: str) -> dict:
    """Reviewed USD calibration binding built from the observed option schemas.

    ExportUSDOption is absent from the official option list, so the schema comes from the
    runtime probe: the pybind11 class dictionary gives member names and kinds, and one
    constructed value object gives each field its runtime type and default. A field whose
    observed type or default is missing keeps the binding unresolved instead of guessing.
    """
    current_usd = runtime.get("md_build") == "2026.1.263.59265"
    if (runtime.get("md_build") != "2026.1.149.58486" and not current_usd) or runtime.get(
        "python_abi"
    ) != "cpython-311":
        raise ValueError("EXPORT_CALIBRATION_RUNTIME_UNSUPPORTED")
    fingerprint = runtime_fingerprint(runtime)
    functions = runtime.get("modules", {}).get("export_api", {}).get("functions", [])
    actual = [row for row in functions if row.get("name") == "ExportUSDW"]
    if not fingerprint or len(actual) != 1 or actual[0].get("signatures") != [USD_SIGNATURE]:
        raise ValueError("EXPORT_USD_SIGNATURE_UNRESOLVED")
    fields, missing = _mesh_fields(runtime, strict_types=current_usd)
    probes = [
        row for row in runtime.get("usd_option_probe", []) if row.get("name") == "ExportUSDOption"
    ]
    if (
        len(probes) != 1
        or probes[0].get("present") is not True
        or probes[0].get("constructor_called") is not True
    ):
        raise ValueError("EXPORT_USD_OPTION_SCHEMA_UNOBSERVED")
    measured = {row["name"]: row for row in probes[0].get("observed_fields") or []}
    if set(measured) != set(USD_FIELD_TYPES) or any(
        measured[name].get("runtime_type") != kind
        or measured[name].get("default_observed") is not True
        for name, kind in USD_FIELD_TYPES.items()
    ):
        raise ValueError("EXPORT_USD_OPTION_SCHEMA_CHANGED")
    if current_usd and (
        len(measured) != len(probes[0]['observed_fields'])
        or any(
            type(measured[name].get('value')).__name__ != kind
            for name, kind in USD_FIELD_TYPES.items()
        )
    ):
        raise ValueError('EXPORT_USD_OPTION_SCHEMA_CHANGED')
    binding = {
        "profile_id": profile_id,
        "kind": "api",
        "module": "export_api",
        "function": "ExportUSDW",
        "workflow": None,
        "signature": USD_SIGNATURE,
        "effects": ["scene_read", "file_write"],
        "return_rule": "ArtifactSet",
        "required_postconditions": ["artifact_presence"],
        "preconditions": ["calibration_options_explicit", "fresh_output_approved"],
        "paths": [{"position": 0, "name": "arg0", "direction": "output"}],
        "option_fields": {"ImportExportOption": fields, "ExportUSDOption": dict(USD_FIELD_TYPES)},
        "runtime_fingerprint": fingerprint,
        "scope": (
            "USD calibration artifact only; the USD option schema is runtime-observed and "
            "the export unit/axis consumer mapping is unqualified"
        ),
        "unavailable_documented_fields": sorted(missing),
        "usd_option_evidence": "md-.263-usd-dafbd3bd-faae-4054-a30d-baad7fb51441"
        if current_usd
        else USD_OPTION_EVIDENCE,
        "source": "official option list plus the runtime usd option probe",
        "observed_signature_source": "signed runtime manifest: " + fingerprint
        if current_usd
        else "artifacts/host-fixtures/export-runtime-manifest.json",
    }
    binding["contract_sha256"] = digest(binding)
    return binding
