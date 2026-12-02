"""Reviewed finite-step MD2026 simulation contract, not convergence qualification."""

from dataclasses import asdict

from .adapters.simulation import NativeBindingMap, simulation_role_binding
from .contracts import ContractRegistry, reviewed_builtin_bindings, runtime_fingerprint
from .shared.codec import digest
from .simulation_quality import (
    GETTER,
    MEASURED_BUILD,
    build_simulation_quality_bindings,
    measured_cpu_control,
)


def bounded_simulation_binding(
    official: dict, runtime: dict, *, profile_id: str, max_call_steps: int = 16
) -> dict:
    if type(max_call_steps) is not int or not 1 <= max_call_steps <= 256:
        raise ValueError('SIMULATION_CALL_STEP_LIMIT_INVALID')
    measured = runtime.get('md_build') == MEASURED_BUILD
    record = measured_cpu_control(runtime) if measured else None
    if record:
        max_call_steps = min(max_call_steps, record['calibration']['max_call_steps'])
    elif (
        runtime.get('md_build') != '2026.1.149.58486' or runtime.get('python_abi') != 'cpython-311'
    ):
        raise ValueError('SIMULATION_RUNTIME_UNQUALIFIED')
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError('SIMULATION_RUNTIME_UNRESOLVED')
    approved = reviewed_builtin_bindings(
        official,
        runtime=runtime,
        runtime_fingerprint=fingerprint,
        approval_id='md2026-fixed-step-completion-adapter',
    )
    contract = ContractRegistry(official, runtime, approved_bindings=approved).get(
        'api.utility_api.Simulate'
    )
    overloads = [item for item in contract.overloads if item.resolved]
    if contract.contract_state != 'resolved' or len(overloads) != 1:
        raise ValueError('SIMULATION_NATIVE_CONTRACT_UNRESOLVED')
    overload = overloads[0]
    base = overload.binding
    binding = {
        'profile_id': profile_id,
        'kind': 'api',
        'module': 'utility_api',
        'function': 'Simulate',
        'workflow': None,
        'signature': overload.signature.raw,
        'effects': sorted(base.effects),
        'return_rule': base.return_rule,
        'runtime_fingerprint': fingerprint,
        'paths': [],
        'preconditions': list(base.preconditions),
        'required_postconditions': ['fixed_steps_completed'],
        'argument_aliases': dict(base.argument_aliases),
        'signature_adapter_id': base.signature_adapter_id,
        'documented_signature': base.documented_signature or base.signature,
        'validators': [
            {**asdict(item), 'choices': list(item.choices), 'maximum': max_call_steps}
            for item in base.validators
        ],
        'contract_sha256': contract.contract_hash,
        'scope': (
            'bounded native completion only; no collision, fit, settling or hardware qualification'
        ),
    }
    binding = simulation_role_binding(
        {'api.utility_api.Simulate': binding}, max_call_steps=max_call_steps
    )
    if record:
        binding['simulation_build_qualification'] = record['binding']
    binding['contract_sha256'] = digest(
        {key: value for key, value in binding.items() if key != 'contract_sha256'}
    )
    bindings = {'api.utility_api.Simulate': binding}
    if record:
        from .simulation_inspection import simulation_observation_bindings

        bindings[GETTER] = simulation_observation_bindings(runtime, profile_id=profile_id)[GETTER]
        bindings.update(build_simulation_quality_bindings(runtime, bindings, profile_id=profile_id))
    roles = {
        'simulate': {
            'capability_id': 'api.utility_api.Simulate',
            'parameters': {'steps': 'arg0'},
            'constants': {},
        }
    }
    NativeBindingMap(official, runtime, bindings, roles)  # Validate the actual adapter seam.
    return {
        'bindings': bindings,
        'roles': roles,
        'max_call_steps': max_call_steps,
        'convergence_verified': False,
        'collisions_verified': False,
    }
