"""Version-pinned import for checkpoint-owned garment schema observation."""

from .export_calibration import build_calibration_binding
from .shared.codec import digest


def garment_import_binding(runtime, *, profile_id):
    schema = build_calibration_binding(runtime, profile_id=profile_id)
    signature = 'ImportZpac(arg0: str, arg1: Marvelous::ImportExportOption) -> bool'
    entry = next(
        (
            row
            for row in runtime['modules']['import_api']['functions']
            if row['name'] == 'ImportZpac'
        ),
        None,
    )
    if not entry or entry.get('signatures') != [signature]:
        raise ValueError('GARMENT_IMPORT_SIGNATURE_CHANGED')
    binding = {
        'profile_id': profile_id,
        'kind': 'api',
        'module': 'import_api',
        'function': 'ImportZpac',
        'workflow': None,
        'signature': signature,
        'effects': ['scene_read', 'scene_write'],
        'return_rule': 'BooleanSuccess',
        'paths': [{'position': 0, 'name': 'arg0', 'direction': 'input'}],
        'preconditions': ['owned_fixture_checkpoint', 'empty_scene_observed'],
        'required_postconditions': ['garment_import_observed'],
        'invalidates_topology': True,
        'option_fields': schema['option_fields'],
        'runtime_fingerprint': schema['runtime_fingerprint'],
        'source': 'https://developer.marvelousdesigner.com/list.html',
        'scope': (
            'garment presence and raw stitch observation; sewing relations and import geometry '
            'unqualified'
        ),
    }
    binding['contract_sha256'] = digest(binding)
    fields = next(row for row in runtime['option_types'] if row['name'] == 'ImportExportOption')[
        'fields'
    ]
    values = {
        row['name']: row['value']
        for row in fields
        if row['name'] in schema['option_fields']['ImportExportOption']
    }
    return binding, {'$codec': 'native', 'type': 'ImportExportOption', 'fields': values}
