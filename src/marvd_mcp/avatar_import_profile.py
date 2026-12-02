"""Version-pinned native avatar import, limited to avatar presence/count readback.

The bundled official API manifest documents ImportAvatar(_avtPath, _opt).
The supplied host manifest observes its arg0/arg1 ABI and option values. Shared
ImportExportOption field names do not establish avatar geometry semantics: this
profile does not qualify units, axes, scale, pose, arrangement, collision or fit.
No native API is called here. The host must implement avatar_import_observed
before this binding can execute, checking the empty-avatar precondition live.
"""

from __future__ import annotations

import math

from .contracts import runtime_fingerprint
from .shared.codec import digest
from .shared.import_options import FBX_IMPORT_FIELD_TYPES, OPTIONAL_IMPORT_FIELD_TYPES

SIGNATURE = 'ImportAvatar(arg0: str, arg1: Marvelous::ImportExportOption) -> bool'
OBSERVED_SOURCE = 'artifacts/host-fixtures/export-runtime-manifest.json'

# Independently pinned to the observed ImportAvatar argument type. These are
# supported DTO fields, not a claim that export flags control imported avatars.
_BOOL_FIELDS = (
    'bExportGarment',
    'bExportAvatar',
    'bSingleObject',
    'bThin',
    'bUnifiedUVCoordinates',
    'bCreateUnifiedTexture',
    'bUseInifinteSeams',
    'unifiedTextureBakeRelateive',
    'bUnifiedDiffuseMap',
    'bUnifiedNormalMap',
    'bUnifiedMetalnessMap',
    'bUnifiedRoughnessMap',
    'bUnifiedOpacityMap',
    'bUnifiedDisplacementMap',
    'bIncludeHiddenObject',
    'bIncludeInnerShape',
    'bInvertX',
    'bInvertY',
    'bInvertZ',
    'bSaveColorWays',
    'bSaveInZip',
    'bDiffuseColorCombined',
    'bExcludeAmbient',
    'bOpacityMap',
    'bMetaData',
    'bEmbedded',
    'bExportLight',
    'bExportFabric',
    'bSaveColorWaysSingleFile',
    'bTrace2DPatternsUVMap',
    'bCreateMetallicRoughnessMap',
)
_FIELD_TYPES = {
    **{name: 'bool' for name in _BOOL_FIELDS},
    'unifiedTextureSize': 'float',
    'unifiedTextureFillSeamSize': 'int',
    'unifiedTextureBakeMargin': 'float',
    'scale': 'float',
    'axisX': 'int',
    'axisY': 'int',
    'axisZ': 'int',
}


def avatar_import_binding(
    runtime: dict, *, profile_id: str, live_motion_schema: bool = False
) -> tuple[dict, dict]:
    """Return the binding and explicit native-codec options from observations.

    Preserve all supported observed values without coercion or export-specific
    overrides. Only bExportAnimation and specifically named optional descriptors
    may be omitted on an observed AttributeError. Other schema changes refuse.
    The caller owns a valid checkpoint and live empty-avatar observation; the
    historical manifest's scene is not evidence for either precondition.
    """
    current = runtime.get('md_build') == '2026.1.263.59265'
    if (not current and runtime.get('md_build') != '2026.1.149.58486') or runtime.get(
        'python_abi'
    ) != 'cpython-311':
        raise ValueError('AVATAR_IMPORT_RUNTIME_UNSUPPORTED')
    if type(profile_id) is not str or not profile_id:
        raise ValueError('AVATAR_IMPORT_PROFILE_ID_REQUIRED')
    module = runtime.get('modules', {}).get('import_api', {})
    entries = [row for row in module.get('functions', []) if row.get('name') == 'ImportAvatar']
    if (
        module.get('available') is not True
        or len(entries) != 1
        or entries[0].get('signatures') != [SIGNATURE]
    ):
        raise ValueError('AVATAR_IMPORT_SIGNATURE_CHANGED')
    options = [
        row for row in runtime.get('option_types', []) if row.get('name') == 'ImportExportOption'
    ]
    if len(options) != 1 or options[0].get('error') is not None:
        raise ValueError('AVATAR_IMPORT_OPTIONS_UNAVAILABLE')
    rows = options[0].get('fields')
    if type(rows) is not list or any(type(row) is not dict for row in rows):
        raise ValueError('AVATAR_IMPORT_OPTION_SCHEMA_CHANGED')
    observed = {row.get('name'): row for row in rows}
    from .presets.export_profiles import CACHE_EXPORT_FIELD_TYPES

    field_types = dict(_FIELD_TYPES)
    field_types.update(
        {name: kind for name, kind in FBX_IMPORT_FIELD_TYPES.items() if name in observed}
    )
    for name, kind in CACHE_EXPORT_FIELD_TYPES.items():
        if name in observed:
            # This observed extension is disabled for avatar-only imports.
            # All other unexpected schema changes still refuse the binding.
            if observed[name].get('value') is not False:
                raise ValueError('AVATAR_IMPORT_OPTION_SCHEMA_CHANGED:' + name)
            field_types[name] = kind
    optional_unavailable = set()
    for name, kind in OPTIONAL_IMPORT_FIELD_TYPES.items():
        if name not in observed:
            continue  # Older whitelists did not probe this field; do not invent a value.
        row = observed[name]
        if (
            row.get('default_observed') is False
            and row.get('documented_type') == kind
            and row.get('error') == 'AttributeError'
            and 'value' not in row
            and 'runtime_type' not in row
        ):
            optional_unavailable.add(name)
        else:
            # The ordinary strict type/value checks below admit only real bool
            # observations and preserve their defaults, including True.
            field_types[name] = kind
    if (
        len(observed) != len(rows)
        or set(observed) != set(field_types) | {'bExportAnimation'} | optional_unavailable
    ):
        raise ValueError('AVATAR_IMPORT_OPTION_SCHEMA_CHANGED')
    unavailable = observed['bExportAnimation']
    if (
        unavailable.get('default_observed') is not False
        or unavailable.get('documented_type') != 'bool'
        or unavailable.get('error') != 'AttributeError'
        or 'value' in unavailable
        or 'runtime_type' in unavailable
    ):
        raise ValueError('AVATAR_IMPORT_OPTION_SCHEMA_CHANGED')
    values = {}
    python_types = {'bool': bool, 'int': int, 'float': float}
    for name, kind in field_types.items():
        row = observed[name]
        if (
            row.get('default_observed') is not True
            or row.get('error') is not None
            or row.get('runtime_type') != kind
            or row.get('documented_type') != kind
        ):
            raise ValueError('AVATAR_IMPORT_OPTION_SCHEMA_CHANGED:' + name)
        value = row.get('value')
        if type(value) is not python_types[kind] or (kind == 'float' and not math.isfinite(value)):
            raise ValueError('AVATAR_IMPORT_OPTION_VALUE_INVALID:' + name)
        values[name] = value
    if current:
        observed_digest = digest(values)
        if (
            live_motion_schema
            and observed_digest
            == 'f9a5ddcecb61209c6e71376c70ae6697d4354520e7b5e938b439debda86964a6'
        ):
            # Signed .263 read 36f520e1-fdbc-4c7b-9d3a-70698685090e after opening
            # the matched garment. A scene read changed this export preference.
            # Retain the qualified sealed value in every outgoing DTO.
            values['bSaveColorWaysSingleFile'] = True
        if digest(values) != '46eabc9710a50a3a5f222f7b3b4bb7fa7caf078bc92a7ff0924244ac7a167f0a':
            raise ValueError('AVATAR_IMPORT_MEASURED_OPTIONS_CHANGED')
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError('AVATAR_IMPORT_RUNTIME_FINGERPRINT_UNRESOLVED')
    binding = {
        'profile_id': profile_id,
        'kind': 'api',
        'module': 'import_api',
        'function': 'ImportAvatar',
        'workflow': None,
        'signature': SIGNATURE,
        'effects': ['scene_read', 'scene_write'],
        'return_rule': 'BooleanSuccess',
        'paths': [{'position': 0, 'name': 'arg0', 'direction': 'input'}],
        'preconditions': ['checkpoint_valid', 'empty_avatar_scene_observed'],
        'required_postconditions': ['avatar_import_observed'],
        # No observed/documented pattern-topology effect justifies advancing the
        # pattern reference epoch. Avatar presence still requires native readback.
        'invalidates_topology': False,
        'option_fields': {'ImportExportOption': field_types},
        'runtime_fingerprint': fingerprint,
        'source': 'https://developer.marvelousdesigner.com/list.html',
        'options_source': 'https://developer.marvelousdesigner.com/optiontype.html',
        'observed_signature_source': 'signed .263 ImportAvatar d42dbda1-9c98-446f-ac66-26d111857290'
        if current
        else OBSERVED_SOURCE,
        'option_fields_provenance': 'observed_runtime_types_and_explicit_observed_values',
        'unavailable_documented_fields': ['bExportAnimation', *sorted(optional_unavailable)],
        'scope': 'native avatar import and count/presence only; source identity, geometry, '
        'units, scale, axes, pose, arrangement, collision and fit unqualified',
    }
    binding['contract_sha256'] = digest(binding)
    return binding, {'$codec': 'native', 'type': 'ImportExportOption', 'fields': values}
