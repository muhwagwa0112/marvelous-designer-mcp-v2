"""Read-only public observation of the fixed, reviewed native DTO query context."""

from .adapters.internal_geometry import correlate_internal_paths
from .docs_api import parse_signature
from .fabric_checkpoint import returned
from .geometry_probe import observed_pattern_unit
from .internal_shape_probe import INTERNAL_LINE_LENGTH_CAPABILITY
from .scene.snapshots import resolve_ref, snapshot_hash
from .shared.codec import digest


def inspect_internal_records(session, pattern_ref: str):
    binding = session.bridge.bindings.get('workflow.internal_shape_records')
    if binding is None:
        return {
            'status': 'precondition_failed',
            'reason_code': 'INTERNAL_RECORD_BINDING_UNAVAILABLE',
        }
    with session.writer():
        before = session.inspect().value
        if before['patterns_count'] == 0:
            return {'status': 'precondition_failed', 'reason_code': 'PATTERN_REQUIRED'}
        if binding.get('runtime_fingerprint') != before['runtime_fingerprint']:
            raise ValueError('INTERNAL_RECORD_RUNTIME_UNQUALIFIED')
        target = resolve_ref(before, pattern_ref)
        unit = observed_pattern_unit(session._runtime_snapshot, session.instance)
        receipts = []

        def read(function, args):
            capability = (
                INTERNAL_LINE_LENGTH_CAPABILITY
                if function == 'GetLineLength'
                else 'api.pattern_api.' + function
            )
            value = session.call(
                {
                    'kind': 'api',
                    'capability_id': capability,
                    'module': 'pattern_api',
                    'function': function,
                    'workflow': None,
                    'args': args,
                    'kwargs': {},
                },
                observed_preconditions=('target_resolved',),
            )
            receipts.append(value)
            return returned(value)

        raw_input = read('GetPatternInputInformation', [target['index']])
        result = session.call(
            session.operation('internal_shape_records', {'query_index': target['index']}),
            observed_preconditions=('scene_observed',),
        )
        records = returned(result)
        correlation = correlate_internal_paths(
            raw_input,
            records,
            expected_name=target['name'],
            pattern_position_2d=target['position_2d'],
        )
        length_binding = session.bridge.bindings.get(INTERNAL_LINE_LENGTH_CAPABILITY, {})
        length_signature = parse_signature(length_binding.get('signature', ''))
        edge_count = sum(len(path['edges']) for path in correlation['paths'])
        if edge_count and (len(length_signature.parameters) != 3 or edge_count > 16):
            correlation['unresolved'].append(
                {'reason_code': 'INTERNAL_LENGTH_READBACK_UNAVAILABLE_OR_OVER_BUDGET'}
            )
        elif edge_count:
            for path in correlation['paths']:
                measurements = []
                for edge in path['edges']:
                    length = read(
                        'GetLineLength',
                        [target['index'], path['child_index'], edge['segment_index']],
                    )
                    measurements.append(
                        {
                            'segment_index': edge['segment_index'],
                            'native_length': length,
                            'matched': type(length) in (int, float)
                            and abs(length - edge['length_mm']) <= 0.001,
                        }
                    )
                path['length_measurements'] = measurements
                path['native_length_call_verified'] = all(item['matched'] for item in measurements)
                if not path['native_length_call_verified']:
                    correlation['unresolved'].append(
                        {
                            'reason_code': 'INTERNAL_NATIVE_INDEX_LENGTH_MISMATCH',
                            'child_index': path['child_index'],
                        }
                    )
        confirmed = read('GetPatternInputInformation', [target['index']])
        if digest(raw_input) != digest(confirmed):
            raise ValueError('INTERNAL_GEOMETRY_CHANGED_DURING_OBSERVATION')
        if snapshot_hash(session.inspect().value) != snapshot_hash(before):
            raise ValueError('SCENE_CHANGED_DURING_INTERNAL_RECORD_OBSERVATION')
        return {
            'status': 'observed',
            'snapshot': before,
            'native_result': result,
            'pattern_ref': pattern_ref,
            'pattern_index': target['index'],
            'internal_records': records,
            'input_information': raw_input,
            'native_readbacks': receipts,
            'unit_binding': unit,
            'correlation': correlation,
            'target_correlation_verified': correlation['all_listed_inner_shapes_matched']
            and not correlation['unresolved'],
            'sewing_verified': False,
            'scope': 'listed inner paths only; unexposed child slots remain separate',
        }
