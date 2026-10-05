"""Version-pinned CPU simulation preset setter; no convergence or GPU claims."""

from __future__ import annotations

from .contracts import runtime_fingerprint
from .shared.codec import digest

GETTER = 'api.utility_api.GetSimulationQuality'
SETTER = 'api.utility_api.SetSimulationQuality'
GETTER_SIGNATURE = 'GetSimulationQuality() -> Tuple[int, int]'
SETTER_SIGNATURE = 'SetSimulationQuality(arg0: int, arg1: int) -> None'
ADAPTER = 'cpu_simulation_quality_matches'


def build_simulation_quality_bindings(runtime, bindings, *, profile_id='final-candidate'):
    """Require the observed ABI and an already installed matching getter binding."""
    if runtime.get('md_build') != '2026.1.149.58486' or runtime.get('python_abi') != 'cpython-311':
        raise ValueError('SIMULATION_QUALITY_RUNTIME_UNQUALIFIED')
    fingerprint = runtime_fingerprint(runtime)
    module = runtime.get('modules', {}).get('utility_api', {})
    if not fingerprint or module.get('available') is not True:
        raise ValueError('SIMULATION_QUALITY_RUNTIME_UNOBSERVED')
    for function, signature in (
        ('GetSimulationQuality', GETTER_SIGNATURE),
        ('SetSimulationQuality', SETTER_SIGNATURE),
    ):
        rows = [row for row in module.get('functions', ()) if row.get('name') == function]
        if len(rows) != 1 or rows[0].get('signatures') != [signature]:
            raise ValueError('SIMULATION_QUALITY_SIGNATURE_CHANGED:' + function)
    getter = bindings.get(GETTER)
    if (
        not isinstance(getter, dict)
        or getter.get('kind') != 'api'
        or getter.get('module') != 'utility_api'
        or getter.get('function') != 'GetSimulationQuality'
        or getter.get('workflow') is not None
        or getter.get('signature') != GETTER_SIGNATURE
        or getter.get('runtime_fingerprint') != fingerprint
        or getter.get('effects') != ['scene_read']
        or getter.get('return_rule') != 'GetterValue'
        or getter.get('contract_sha256')
        != digest({key: value for key, value in getter.items() if key != 'contract_sha256'})
    ):
        raise ValueError('SIMULATION_QUALITY_GETTER_BINDING_UNQUALIFIED')
    binding = {
        'profile_id': profile_id,
        'kind': 'api',
        'module': 'utility_api',
        'function': 'SetSimulationQuality',
        'workflow': None,
        'signature': SETTER_SIGNATURE,
        'runtime_fingerprint': fingerprint,
        'documented_signature': 'SetSimulationQuality(_quality: int, _simulationMode: int) -> None',
        'argument_aliases': {'_quality': 'arg0', '_simulationMode': 'arg1'},
        'effects': ['scene_write'],
        'return_rule': 'VoidReadback',
        'paths': [],
        'preconditions': ['owned_fixture_checkpoint'],
        'required_postconditions': [ADAPTER],
        'postcondition_adapter': ADAPTER,
        'validators': [
            {'argument': 'arg0', 'choices': [0, 1, 2]},
            {'argument': 'arg1', 'choices': [0]},
        ],
        'readback_capability_id': GETTER,
        'readback_contract_sha256': getter['contract_sha256'],
        'scope': 'CPU preset selection and exact same-call tuple readback; no settling or GPU '
        'proof',
        'source': 'https://developer.marvelousdesigner.com/list.html',
    }
    binding['contract_sha256'] = digest(binding)
    if SETTER in bindings and bindings[SETTER] != binding:
        raise ValueError('SIMULATION_QUALITY_SETTER_BINDING_CONFLICT')
    return {SETTER: binding}
