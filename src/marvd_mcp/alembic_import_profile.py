"""Version-pinned native Alembic import, limited to the observed signature and native defaults.

The bundled official API manifest documents ImportAlembic(filePath, option: ImportAlembicOption),
and the installed runtime reports exactly that signature. The option type fields are not part of
any recorded observation on this runtime - the option probe constructs the two reviewed types
(plus a documentation-only USD probe) - so this binding sends the type native defaults: the
envelope names the observed type and sets no field value. An unavailable type is refused by the
plugin own codec (OPTION_TYPE_UNAVAILABLE -> DISPATCH_PRECONDITION_FAILED), never guessed here, and
no unit, scale, axis or animation semantics are claimed for the import.
"""

from __future__ import annotations

from .contracts import runtime_fingerprint
from .shared.codec import digest

SIGNATURE = 'ImportAlembic(arg0: str, arg1: Marvelous::ImportAlembicOption) -> bool'
OPTION_TYPE = 'ImportAlembicOption'
OBSERVED_SIGNATURE_SOURCE = 'execution-inputs/runtime.json import_api ImportAlembic signatures'


def alembic_import_binding(runtime: dict, *, profile_id: str) -> tuple[dict, dict]:
    """The reviewed import binding and the default-option envelope it sends."""
    if type(profile_id) is not str or not profile_id:
        raise ValueError('ALEMBIC_IMPORT_PROFILE_ID_REQUIRED')
    module = runtime.get('modules', {}).get('import_api', {})
    entries = [row for row in module.get('functions', []) if row.get('name') == 'ImportAlembic']
    if (
        module.get('available') is not True
        or len(entries) != 1
        or entries[0].get('signatures') != [SIGNATURE]
    ):
        raise ValueError('ALEMBIC_IMPORT_SIGNATURE_UNOBSERVED')
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError('ALEMBIC_IMPORT_RUNTIME_FINGERPRINT_UNRESOLVED')
    binding = {
        'profile_id': profile_id,
        'kind': 'api',
        'module': 'import_api',
        'function': 'ImportAlembic',
        'workflow': None,
        'signature': SIGNATURE,
        'effects': ['scene_read', 'scene_write'],
        'return_rule': 'BooleanSuccess',
        'paths': [{'position': 0, 'name': 'arg0', 'direction': 'input'}],
        'preconditions': ['checkpoint_valid', 'motion_source_validated'],
        'required_postconditions': [],
        'option_fields': {OPTION_TYPE: {}},
        'runtime_fingerprint': fingerprint,
        'source': 'https://developer.marvelousdesigner.com/list.html',
        'observed_signature_source': OBSERVED_SIGNATURE_SOURCE,
        'option_fields_provenance': (
            'observed type name only; the import sends the native '
            'defaults of that type and sets no field value'
        ),
        'scope': (
            'native Alembic import acceptance only; whether and how the archive animation '
            'reaches the document is measured separately and never inferred from the boolean'
        ),
    }
    binding['contract_sha256'] = digest(binding)
    return binding, {'$codec': 'native', 'type': OPTION_TYPE, 'fields': {}}
