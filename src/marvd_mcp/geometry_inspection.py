"""Actual correlated geometry reads behind the MCP scene observation surface."""

from .adapters.md2026_geometry import parse_observed_geometry
from .fabric_checkpoint import returned
from .geometry_probe import observed_pattern_unit
from .scene.snapshots import resolve_ref, snapshot_hash
from .shared.codec import digest


def inspect_pattern_geometry(session, pattern_ref: str) -> dict:
    required = {'api.pattern_api.GetPatternInputInformation', 'api.pattern_api.GetPatternLineInfo'}
    if required - session.bridge.bindings.keys():
        raise ValueError('GEOMETRY_OBSERVATION_BINDINGS_UNAVAILABLE')
    with session.writer():
        before = session.inspect().value
        target = resolve_ref(before, pattern_ref)
        unit = observed_pattern_unit(session._runtime_snapshot, session.instance)
        receipts = []

        def read(function):
            receipt = session.call(
                {
                    'kind': 'api',
                    'capability_id': 'api.pattern_api.' + function,
                    'module': 'pattern_api',
                    'function': function,
                    'workflow': None,
                    'args': [target['index']],
                    'kwargs': {},
                },
                observed_preconditions=('target_resolved',),
            )
            receipts.append(receipt)
            return returned(receipt)

        raw_input = read('GetPatternInputInformation')
        raw_lines = read('GetPatternLineInfo')
        confirmed_input = read('GetPatternInputInformation')
        if digest(raw_input) != digest(confirmed_input):
            raise ValueError('GEOMETRY_INPUT_CHANGED_DURING_OBSERVATION')
        after = session.inspect().value
        if snapshot_hash(before) != snapshot_hash(after):
            raise ValueError('GEOMETRY_CHANGED_DURING_OBSERVATION')
        geometry = parse_observed_geometry(
            raw_input, raw_lines, pattern_index=target['index'], expected_name=target['name']
        )
        return {
            'status': 'observed',
            'pattern_ref': pattern_ref,
            'snapshot': before,
            'geometry': geometry,
            'unit_binding': unit,
            'native_receipts': receipts,
            'raw_responses': {'input_information': raw_input, 'line_information': raw_lines},
            'sewing_verified': False,
        }
