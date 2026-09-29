"""Exact read-only schema probes; no interpretation of undocumented JSON fields."""

from .contracts import runtime_fingerprint
from .docs_api import parse_signature
from .geometry_probe import geometry_probe_bindings
from .shared.codec import digest


def geometry_schema_bindings(runtime: dict, *, profile_id: str) -> dict:
    geometry_probe_bindings(runtime, profile_id=profile_id)  # Same observed build/ABI gate.
    table = {
        'GetPatternInputInformation': (
            [
                'GetPatternInputInformation(*args, **kwargs)',
                '1. GetPatternInputInformation(arg0: int) -> str',
                '2. GetPatternInputInformation() -> str',
            ],
            'GetPatternInputInformation(arg0: int) -> str',
        ),
        'GetPatternInputInformationW': (
            [
                'GetPatternInputInformationW(*args, **kwargs)',
                '1. GetPatternInputInformationW(arg0: int) -> str',
                '2. GetPatternInputInformationW() -> str',
            ],
            'GetPatternInputInformationW(arg0: int) -> str',
        ),
        'GetSeamlinePairGroupCount': (
            ['GetSeamlinePairGroupCount() -> int'],
            'GetSeamlinePairGroupCount() -> int',
        ),
        'GetSeamlinePairGroupListInPattern': (
            ['GetSeamlinePairGroupListInPattern(arg0: int) -> List[int]'],
            'GetSeamlinePairGroupListInPattern(arg0: int) -> List[int]',
        ),
        'GetSeamlinePairGroupName': (
            ['GetSeamlinePairGroupName(arg0: int) -> str'],
            'GetSeamlinePairGroupName(arg0: int) -> str',
        ),
    }
    functions = {entry['name']: entry for entry in runtime['modules']['pattern_api']['functions']}
    result = {}
    for name, (observed, selected) in table.items():
        if functions.get(name, {}).get('signatures') != observed:
            raise ValueError('GEOMETRY_SCHEMA_PROBE_SIGNATURE_CHANGED:' + name)
        binding = {
            'profile_id': profile_id,
            'kind': 'api',
            'module': 'pattern_api',
            'function': name,
            'workflow': None,
            'signature': selected,
            'observed_signatures': observed,
            'effects': ['scene_read'],
            'return_rule': 'GetterValue',
            'paths': [],
            'preconditions': ['target_resolved']
            if parse_signature(selected).parameters
            else ['scene_observed'],
            'required_postconditions': [],
            'validators': [
                {'argument': parameter.name, 'minimum': 0}
                for parameter in parse_signature(selected).parameters
            ],
            'runtime_fingerprint': runtime_fingerprint(runtime),
            'scope': (
                'raw schema observation; group counts/membership do not prove seam endpoints or '
                'direction'
            ),
        }
        binding['contract_sha256'] = digest(binding)
        result['api.pattern_api.' + name] = binding
    return result
