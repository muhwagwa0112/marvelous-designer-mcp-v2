"""Version-pinned read-only geometry probes, without claiming topology or units."""

from .contracts import runtime_fingerprint
from .shared.codec import digest

UNIT_EVIDENCE_ID = 'md2026-pattern-length-mm-ui-cm-20260922'
CALIBRATED_EXECUTABLE = '97854b7ca3a79f075e3ba2ed7fffde517cf9de983baff80b4a53afd003b878de'


def observed_pattern_unit(runtime: dict, instance) -> dict:
    """Resolve the measured pattern unit from actual trusted session observations.

    The UI/native experiment used two straight edges and both mm/cm display
    settings. This does not establish a 3D basis, arbitrary curve representation,
    internal-child addressing or sewing connectivity. Do not call with tool JSON
    in place of the backend's observed runtime and InstanceIdentity.
    """
    geometry_probe_bindings(runtime, profile_id='unit-observation')
    if getattr(instance, 'executable_identity', None) != CALIBRATED_EXECUTABLE:
        raise ValueError('PATTERN_UNIT_EXECUTABLE_UNQUALIFIED')
    return {
        'unit': 'mm',
        'meters_per_native_unit': 0.001,
        'evidence_id': UNIT_EVIDENCE_ID,
        'evidence_path': 'artifacts/host-fixtures/ui-unit-calibration/length-calibration.json',
        'scope': 'pattern linear-vertex coordinates and outer edge length',
        'display_settings_observed': ['mm', 'cm'],
        'native_3d_basis_verified': False,
    }


def geometry_probe_bindings(runtime: dict, *, profile_id: str) -> dict:
    if runtime.get('md_build') != '2026.1.149.58486' or runtime.get('python_abi') != 'cpython-311':
        raise ValueError('GEOMETRY_PROBE_RUNTIME_UNSUPPORTED')
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError('GEOMETRY_PROBE_RUNTIME_UNRESOLVED')
    expected = {
        'GetPatternLineInfo': ['GetPatternLineInfo(arg0: int) -> str'],
        'GetLineLength': [
            'GetLineLength(*args, **kwargs)',
            '1. GetLineLength(arg0: int, arg1: int) -> float',
            '2. GetLineLength(arg0: int, arg1: int, arg2: int) -> float',
        ],
    }
    functions = {row['name']: row for row in runtime['modules']['pattern_api']['functions']}
    bindings = {}
    for name, signatures in expected.items():
        if functions.get(name, {}).get('signatures') != signatures:
            raise ValueError('GEOMETRY_PROBE_SIGNATURE_CHANGED:' + name)
        signature = (
            signatures[0]
            if name == 'GetPatternLineInfo'
            else 'GetLineLength(arg0: int, arg1: int) -> float'
        )
        binding = {
            'profile_id': profile_id,
            'kind': 'api',
            'module': 'pattern_api',
            'function': name,
            'workflow': None,
            'signature': signature,
            'observed_signatures': signatures,
            'effects': ['scene_read'],
            'return_rule': 'GetterValue',
            'paths': [],
            'preconditions': ['target_resolved'],
            'required_postconditions': [],
            'runtime_fingerprint': fingerprint,
            'validators': [{'argument': 'arg0', 'minimum': 0}]
            + ([{'argument': 'arg1', 'minimum': 0}] if name == 'GetLineLength' else []),
            'scope': (
                'raw native geometry observation; physical unit and topology completeness '
                'unqualified'
            ),
        }
        binding['contract_sha256'] = digest(binding)
        bindings['api.pattern_api.' + name] = binding
    return bindings
