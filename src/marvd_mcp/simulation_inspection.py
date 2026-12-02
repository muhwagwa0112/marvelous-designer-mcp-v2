"""Bounded native simulation inputs, with raw values and explicit evidence limits."""

from .contracts import runtime_fingerprint
from .fabric_checkpoint import returned
from .scene.snapshots import snapshot_hash
from .shared.codec import digest

_READS = (
    ('export_api', 'GetAvatarNameList', 'GetAvatarNameList() -> List[str]'),
    ('utility_api', 'GetAvatarProperties', 'GetAvatarProperties(arg0: int) -> Dict[str, str]'),
    ('pattern_api', 'GetArrangementList', 'GetArrangementList() -> List[Dict[str, str]]'),
    (
        'pattern_api',
        'GetArrangementOfPattern',
        'GetArrangementOfPattern(arg0: int) -> Dict[str, str]',
    ),
    ('utility_api', 'GetSimulationQuality', 'GetSimulationQuality() -> Tuple[int, int]'),
    ('utility_api', 'GetStartAnimationFrame', 'GetStartAnimationFrame() -> float'),
    ('utility_api', 'GetEndAnimationFrame', 'GetEndAnimationFrame() -> float'),
    ('utility_api', 'GetCurrentAnimationFrame', 'GetCurrentAnimationFrame() -> float'),
)


def simulation_observation_bindings(runtime, *, profile_id):
    if (
        runtime.get('md_build') not in {'2026.1.149.58486', '2026.1.263.59265'}
        or runtime.get('python_abi') != 'cpython-311'
    ):
        raise ValueError('SIMULATION_OBSERVATION_RUNTIME_UNQUALIFIED')
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError('SIMULATION_OBSERVATION_RUNTIME_UNRESOLVED')
    bindings = {}
    for module, function, signature in _READS:
        entries = [
            row for row in runtime['modules'][module]['functions'] if row['name'] == function
        ]
        signatures = [signature]
        if function == 'GetArrangementOfPattern':
            signatures = [
                'GetArrangementOfPattern(*args, **kwargs)',
                '1. GetArrangementOfPattern() -> List[Dict[str, str]]',
                '2. GetArrangementOfPattern(arg0: int) -> Dict[str, str]',
                '3. GetArrangementOfPattern(arg0: str) -> Dict[str, str]',
            ]
        if len(entries) != 1 or entries[0].get('signatures') != signatures:
            raise ValueError('SIMULATION_OBSERVATION_SIGNATURE_CHANGED:' + function)
        binding = {
            'profile_id': profile_id,
            'kind': 'api',
            'module': module,
            'function': function,
            'workflow': None,
            'signature': signature,
            'effects': ['scene_read'],
            'return_rule': 'GetterValue',
            'paths': [],
            'preconditions': ['scene_observed'],
            'required_postconditions': [],
            'runtime_fingerprint': fingerprint,
            'validators': (
                [{'argument': 'arg0', 'minimum': 0, 'maximum': 7}]
                if function == 'GetAvatarProperties'
                else [{'argument': 'arg0', 'minimum': 0}]
                if function == 'GetArrangementOfPattern'
                else []
            ),
            'scope': 'raw native observation; placement, collision and recorded cache not inferred',
        }
        binding['contract_sha256'] = digest(binding)
        bindings['api.' + module + '.' + function] = binding
    return bindings


def inspect_simulation_inputs(session):
    with session.writer():
        before = session.inspect().value
        expected = simulation_observation_bindings(
            session._runtime_snapshot, profile_id='observation'
        )
        for capability in expected:
            installed = session.bridge.bindings.get(capability)
            if (
                installed is None
                or installed.get('runtime_fingerprint') != before['runtime_fingerprint']
            ):
                raise ValueError('SIMULATION_OBSERVATION_BINDINGS_UNAVAILABLE:' + capability)
        receipts = []

        def read(module, function, args=()):
            receipt = session.call(
                {
                    'kind': 'api',
                    'capability_id': 'api.' + module + '.' + function,
                    'module': module,
                    'function': function,
                    'workflow': None,
                    'args': list(args),
                    'kwargs': {},
                },
                observed_preconditions=('scene_observed',),
            )
            receipts.append(receipt)
            return returned(receipt)

        count = read('export_api', 'GetAvatarCount')
        if type(count) is not int or not 0 <= count <= 8:
            raise ValueError('AVATAR_OBSERVATION_LIMIT_EXCEEDED')
        names = read('export_api', 'GetAvatarNameList')
        properties = [read('utility_api', 'GetAvatarProperties', [index]) for index in range(count)]
        arrangement = read('pattern_api', 'GetArrangementList')
        if len(before['patterns']) > 32:
            raise ValueError('PATTERN_ARRANGEMENT_OBSERVATION_LIMIT_EXCEEDED')
        pattern_arrangements = [
            {
                'pattern_ref': row['ref'],
                'pattern_index': row['index'],
                'native_value': read('pattern_api', 'GetArrangementOfPattern', [row['index']]),
            }
            for row in before['patterns']
        ]
        quality = read('utility_api', 'GetSimulationQuality')
        if (
            type(quality) is not tuple
            or len(quality) != 2
            or any(type(value) is not int for value in quality)
        ):
            raise ValueError('SIMULATION_QUALITY_SCHEMA_CHANGED')
        frames = {
            function: read('utility_api', function)
            for function in (
                'GetStartAnimationFrame',
                'GetEndAnimationFrame',
                'GetCurrentAnimationFrame',
            )
        }
        if read('export_api', 'GetAvatarCount') != count or snapshot_hash(
            session.inspect().value
        ) != snapshot_hash(before):
            raise ValueError('SIMULATION_INPUT_SCENE_CHANGED_DURING_OBSERVATION')
        return {
            'status': 'observed',
            'snapshot': before,
            'avatar_count': count,
            'avatar_names': names,
            'avatar_properties': properties,
            'arrangement_points': arrangement,
            'pattern_arrangements': pattern_arrangements,
            'simulation_quality_raw': list(quality),
            'animation_frames_raw': frames,
            'native_receipts': receipts,
            'placement_verified': False,
            'collision_verified': False,
            'recorded_cache_verified': False,
            'scope': (
                'sequential native getters; raw settings, no physical placement or cache inference'
            ),
        }
