"""Version-pinned read-only geometry probes, without claiming topology or units."""

from .contracts import runtime_fingerprint
from .shared import build_qualification as builds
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
    identity = {
        'executable_sha256': getattr(instance, 'executable_identity', None),
        'md_build': runtime.get('md_build'),
        'python_abi': runtime.get('python_abi'),
    }
    selected = builds.select_build_contract(
        'pattern_2d_linear', **identity, source=runtime.get('build_source_contract')
    )
    if selected['legacy']:
        # Historical geometry profiles advertised only these two raw getters.
        # Keep their exact signature gate within the exact historical image key.
        geometry_probe_bindings(runtime, profile_id='unit-observation')
    else:
        # The recipe factory uses this same unit entry point. A newly installed
        # build must use the actual manifest/source pair, never the old probe's
        # hard-coded build or a caller-provided unit flag.
        selected = builds.select_build_contract(
            'pattern_2d_linear',
            **identity,
            source=runtime.get('build_source_contract'),
            signatures=builds.runtime_signatures(
                runtime, [('pattern_api', name) for name in builds.PATTERN_SIGNATURES]
            ),
        )
    unit = {
        **selected['calibration'],
        **identity,
        'evidence_id': selected['evidence_id'],
        'build_qualification': selected['binding'],
    }
    builds.validate_unit_binding(unit)
    if selected['legacy']:
        # Preserve the signed historical observation projection. Revalidating
        # its exact image key does not rewrite existing v1 artifact evidence.
        unit = {
            **selected['calibration'],
            'evidence_id': selected['evidence_id'],
            'evidence_path': 'artifacts/host-fixtures/ui-unit-calibration/length-calibration.json',
            'display_settings_observed': ['mm', 'cm'],
        }
    return unit


def geometry_probe_bindings(runtime: dict, *, profile_id: str, for_edit=False) -> dict:
    # Raw getter ABIs were also observed on .263. Derived edit adapters have
    # independent postconditions and retain their historical build scope.
    supported_builds = (
        {'2026.1.149.58486'} if for_edit else {'2026.1.149.58486', '2026.1.263.59265'}
    )
    if (
        runtime.get('md_build') not in supported_builds
        or runtime.get('python_abi') != 'cpython-311'
    ):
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
