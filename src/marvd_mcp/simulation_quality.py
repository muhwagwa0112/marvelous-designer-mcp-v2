"""Version-pinned CPU simulation preset setter; no convergence or GPU claims."""

from __future__ import annotations

from .contracts import runtime_fingerprint
from .shared.codec import digest

GETTER = 'api.utility_api.GetSimulationQuality'
SETTER = 'api.utility_api.SetSimulationQuality'
GETTER_SIGNATURE = 'GetSimulationQuality() -> Tuple[int, int]'
SETTER_SIGNATURE = 'SetSimulationQuality(arg0: int, arg1: int) -> None'
ADAPTER = 'cpu_simulation_quality_matches'
MEASURED_BUILD = '2026.1.263.59265'
MEASURED_EXECUTABLE = '1df67e5b4eef19c06e35769d4660861ee37650345c5d10d2f44fd7bea8fee64a'


def measured_cpu_control(runtime):
    from .shared import build_qualification as builds
    from .simulation_completion import CONTROL_SIGNATURES

    record = builds.select_build_contract(
        'garment_simulation_control_v1',
        executable_sha256=MEASURED_EXECUTABLE,
        md_build=runtime['md_build'],
        python_abi=runtime['python_abi'],
        signatures=builds.runtime_signatures(runtime, CONTROL_SIGNATURES),
        source=runtime.get('build_source_contract'),
    )
    calibration = record['calibration']
    if (
        record['legacy']
        or not record['evidence_id'].startswith('measured:')
        or calibration.get('candidate_only')
        or calibration.get('execution_model') != 'synchronous_bounded_cpu_chunks'
        or calibration.get('quality_pairs') != [[0, 0]]
        or calibration.get('max_call_steps') != 1
        or not calibration.get('validation_receipts')
    ):
        raise ValueError('SIMULATION_CONTROL_BUILD_RECORD_INCOMPLETE')
    return record


def build_simulation_quality_bindings(runtime, bindings, *, profile_id='final-candidate'):
    """Require the observed ABI and an already installed matching getter binding."""
    measured = runtime.get('md_build') == MEASURED_BUILD
    record = measured_cpu_control(runtime) if measured else None
    if not measured and (
        runtime.get('md_build') != '2026.1.149.58486' or runtime.get('python_abi') != 'cpython-311'
    ):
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
            {'argument': 'arg0', 'choices': [0] if measured else [0, 1, 2]},
            {'argument': 'arg1', 'choices': [0]},
        ],
        'readback_capability_id': GETTER,
        'readback_contract_sha256': getter['contract_sha256'],
        'scope': 'CPU preset selection and exact same-call tuple readback; no settling or GPU '
        'proof',
        'source': 'https://developer.marvelousdesigner.com/list.html',
    }
    if record:
        binding['simulation_build_qualification'] = record['binding']
    binding['contract_sha256'] = digest(binding)
    if SETTER in bindings and bindings[SETTER] != binding:
        raise ValueError('SIMULATION_QUALITY_SETTER_BINDING_CONFLICT')
    return {SETTER: binding}
