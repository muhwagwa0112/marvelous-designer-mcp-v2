"""Read native solver configuration/timeline at chunk boundaries, never infer continuity."""

import math
from copy import deepcopy

from .adapters.simulation import settled_result
from .fabric_checkpoint import returned
from .presets.simulation_profiles import SimulationError

_GETTERS = (
    ('quality', 'GetSimulationQuality', 'GetSimulationQuality() -> Tuple[int, int]'),
    ('start_frame', 'GetStartAnimationFrame', 'GetStartAnimationFrame() -> float'),
    ('end_frame', 'GetEndAnimationFrame', 'GetEndAnimationFrame() -> float'),
    ('current_frame', 'GetCurrentAnimationFrame', 'GetCurrentAnimationFrame() -> float'),
)


class NativeSimulationStateObserver:
    """Optional installed readbacks; no setter, reset, resume or extra solver steps."""

    def __init__(self, session, *, runtime_fingerprint, timeout):
        self.session, self.timeout = session, timeout
        self.bindings = {}
        self.unavailable = {}
        self.records = []
        self.pending = False
        self.configuration = None
        self.scope = None
        for key, function, signature in _GETTERS:
            binding = session.bridge.bindings.get('api.utility_api.' + function)
            if (
                not isinstance(binding, dict)
                or binding.get('kind') != 'api'
                or binding.get('module') != 'utility_api'
                or binding.get('function') != function
                or binding.get('workflow') is not None
                or binding.get('signature') != signature
                or binding.get('runtime_fingerprint') != runtime_fingerprint
                or binding.get('effects') != ['scene_read']
                or not set(binding.get('preconditions', ())) <= {'scene_observed'}
            ):
                self.unavailable[key] = 'installed matching read-only binding unavailable'
            else:
                self.bindings[key] = deepcopy(binding)

    def observe(self, phase, *, simulation_request_id=None):
        session = self.session
        record = {
            'phase': phase,
            'simulation_request_id': simulation_request_id,
            'observed': {},
            'unavailable': dict(self.unavailable),
            'receipts': [],
            'solver_state_identity': None,
            'solver_state_continuity_verified': None,
            'scope': 'observed configuration and timeline only; no hidden solver state or '
            'avatar-motion proof',
        }
        self.records.append(record)
        if not self.bindings:
            return record
        snapshot = session.inspect()
        if snapshot.source is not session:
            raise SimulationError('SETTLING_STATE_SOURCE_MISMATCH')
        scope = {
            'instance': session.instance.to_dict(),
            'document_id': session.document_id,
            'document_generation': session.document_generation,
        }
        if self.scope is not None and scope != self.scope:
            raise SimulationError('SETTLING_STATE_DOCUMENT_CHANGED')
        self.scope = scope
        record['document'] = deepcopy(scope)
        for key, binding in self.bindings.items():
            capability = 'api.utility_api.' + binding['function']
            if session.bridge.bindings.get(capability) != binding:
                raise SimulationError('SETTLING_STATE_BINDING_CHANGED')
            self.pending = True
            receipt = session.call(
                {
                    'kind': 'api',
                    'capability_id': capability,
                    'module': 'utility_api',
                    'function': binding['function'],
                    'workflow': None,
                    'args': [],
                    'kwargs': {},
                },
                timeout=self.timeout,
                observed_preconditions=tuple(binding.get('preconditions', ())),
            )
            record['receipts'].append(receipt)
            self.pending = False
            if (
                not settled_result(receipt)
                or receipt.get('evidence_origin') != 'md_native'
                or receipt.get('native_started') is not True
                or receipt.get('effect_state') != 'none'
            ):
                error = SimulationError('SETTLING_STATE_READ_UNCONFIRMED')
                error.host_failure_diagnostic = {'reported_result_axes': deepcopy(receipt)}
                raise error
            try:
                value = returned(receipt)
            except ValueError as error:
                record['unavailable'][key] = str(error)
                continue
            valid = (
                (
                    type(value) in (tuple, list)
                    and len(value) == 2
                    and all(type(item) is int for item in value)
                )
                if key == 'quality'
                else (type(value) in (int, float) and math.isfinite(value) and value >= 0)
            )
            if not valid:
                record['unavailable'][key] = 'native value is not an observed quality tuple/frame'
                continue
            record['observed'][key] = list(value) if key == 'quality' else value
        configuration = {
            key: value for key, value in record['observed'].items() if key != 'current_frame'
        }
        if self.configuration is None:
            self.configuration = deepcopy(configuration)
        elif configuration.keys() != self.configuration.keys():
            raise SimulationError('SETTLING_SOLVER_CONFIGURATION_UNOBSERVED')
        elif configuration != self.configuration:
            raise SimulationError('SETTLING_SOLVER_CONFIGURATION_CHANGED')
        if len(self.records) > 1:
            previous = self.records[-2]['observed'].get('current_frame')
            current = record['observed'].get('current_frame')
            if previous is not None and current is not None:
                record['observed_frame_delta'] = current - previous
                record['timeline_unchanged'] = current == previous
                if current != previous:
                    # A returned chunk remains applied, but sampling a moving
                    # timeline cannot qualify static geometric rest. The caller
                    # retains its receipt/sample and stops before another chunk.
                    raise SimulationError(
                        'SETTLING_TIMELINE_CHANGED_WITHOUT_SOLVER'
                        if simulation_request_id is None
                        else 'SETTLING_TIMELINE_ADVANCED_DURING_CHUNK'
                    )
        return record
