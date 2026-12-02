"""Checkpoint-owned internal shape experiment; returned indices are not guessed."""

from .geometry_probe import geometry_probe_bindings
from .shared.codec import digest

INTERNAL_LINE_LENGTH_CAPABILITY = 'api.pattern_api.GetLineLength.internal'


def internal_shape_bindings(runtime, *, profile_id):
    bindings = geometry_probe_bindings(runtime, profile_id=profile_id)
    internal_length = dict(bindings['api.pattern_api.GetLineLength'])
    internal_length.update(
        signature='GetLineLength(arg0: int, arg1: int, arg2: int) -> float',
        validators=[{'argument': name, 'minimum': 0} for name in ('arg0', 'arg1', 'arg2')],
        scope=(
            'three-argument child-line length observation; child addressing requires actual '
            'readback'
        ),
    )
    internal_length['contract_sha256'] = digest(
        {k: v for k, v in internal_length.items() if k != 'contract_sha256'}
    )
    bindings[INTERNAL_LINE_LENGTH_CAPABILITY] = internal_length
    signature = (
        'CreateInternalShapeWithPoints(arg0: int, arg1: List[Tuple[float, float, int]], arg2: '
        'bool) -> int'
    )
    entry = next(
        (
            f
            for f in runtime['modules']['pattern_api']['functions']
            if f['name'] == 'CreateInternalShapeWithPoints'
        ),
        None,
    )
    if not entry or entry.get('signatures') != [signature]:
        raise ValueError('INTERNAL_SHAPE_SIGNATURE_CHANGED')
    value = {
        'profile_id': profile_id,
        'kind': 'api',
        'module': 'pattern_api',
        'function': 'CreateInternalShapeWithPoints',
        'workflow': None,
        'signature': signature,
        'effects': ['scene_read', 'scene_write'],
        'return_rule': 'NonNegativeIndex',
        'paths': [],
        'preconditions': ['owned_fixture_checkpoint', 'target_resolved'],
        'required_postconditions': ['internal_shape_geometry_delta'],
        'invalidates_topology': True,
        'runtime_fingerprint': internal_length['runtime_fingerprint'],
        'scope': (
            'single straight internal shape with same-call geometry delta; no assumed native child '
            'index'
        ),
    }
    if runtime['md_build'] == '2026.1.263.59265':
        value['validators'] = [{'argument': 'arg2', 'choices': [False]}]
        value['scope'] = 'open straight internal path with same-call geometry delta'
    value['contract_sha256'] = digest(value)
    bindings['api.pattern_api.CreateInternalShapeWithPoints'] = value
    expected = 'GetInternalShapeInformation(arg0: int) -> List[Marvelous::CloApiInternalShape]'
    observed = next(
        (
            item
            for item in runtime['modules']['utility_api']['functions']
            if item['name'] == 'GetInternalShapeInformation'
        ),
        None,
    )
    if not observed or observed.get('signatures') != [expected]:
        raise ValueError('INTERNAL_RECORD_GETTER_SIGNATURE_CHANGED')
    record = {
        'profile_id': profile_id,
        'kind': 'workflow',
        'module': None,
        'function': None,
        'workflow': 'internal_shape_records',
        'effects': ['scene_read'],
        'return_rule': 'GetterValue',
        'paths': [],
        'preconditions': ['scene_observed'],
        'required_postconditions': [],
        'runtime_fingerprint': internal_length['runtime_fingerprint'],
        'native_signature': expected,
        'scope': (
            'pattern-indexed DTO observation; match endpoints against independent input geometry'
        ),
        'query_role_evidence': (
            'geometry_edit_263'
            if runtime['md_build'] == '2026.1.263.59265'
            else 'internal-shape-b0797f35-3597-442e-abe2-ee4b0aab6370'
        ),
    }
    record['contract_sha256'] = digest(record)
    bindings['workflow.internal_shape_records'] = record
    return bindings
