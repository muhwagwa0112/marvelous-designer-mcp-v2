"""R1 evidence binding negatives with original signed commands and receipts.

The existing Save/capture harness and a read-only SDK port feed production
StageEvidence. Geometry unit calibration is intentionally not bypassed.
"""

from copy import deepcopy

import pytest
from test_full_completion_fixture_resume import prepared_save
from test_ipc_v4 import SECRET, scripted_result

from marvd_mcp.shared.codec import NativeCodec, loads
from marvd_mcp.shared.command_v4 import parse_command
from marvd_mcp.workflows.fixture_stage_evidence import StageEvidence


def owner_for(case, results):
    # Authenticate originals rather than inventing membership hashes.
    return {
        'document_id': case.session.document_id,
        'document_generation': case.session.document_generation,
        'instance': case.session.instance.to_dict(),
        'native_receipts': [case.stages._authenticate(result)[0] for result in results],
    }


def read_receipts(case):
    """Script only the native read return; parsing, entry and receipt storage stay real."""
    entered = []
    raw = {'native_marker': 'original getter value'}

    def trigger(request_id, budget):
        with case.h.port.claim(request_id) as claimed:
            parsed = parse_command(
                loads(bytes(case.h.execution.command(request_id)['raw_bytes'])),
                SECRET,
                authority_root=case.h.authority,
            )
            operation = parsed.request_view['operation']
            assert operation['function'] in {'GetPatternInputInformation', 'GetPatternLineInfo'}
            entered.append(request_id)
            case.h.port.write_receipt(
                claimed,
                {
                    **scripted_result(request_id),
                    'effect_state': 'none',
                    'postcondition_state': 'not_applicable',
                    'result': NativeCodec().encode({'native_return': raw}),
                },
            )

    case.h.client.trigger = trigger
    results = []
    for name in ('GetPatternInputInformation', 'GetPatternLineInfo', 'GetPatternInputInformation'):
        results.append(
            case.session.call(
                {
                    'kind': 'api',
                    'capability_id': 'api.pattern_api.' + name,
                    'module': 'pattern_api',
                    'function': name,
                    'workflow': None,
                    'args': [0],
                    'kwargs': {},
                }
            )
        )
    return results, entered


def test_successful_save_cannot_be_geometry_even_when_in_boundary(tmp_path):
    case = prepared_save(tmp_path)
    evidence = StageEvidence(case.stages)
    owner = owner_for(case, [case.saved])
    # Positive control: this original is a valid successful Save in the same scope.
    observed, _, _ = evidence.bound(
        case.saved['request_id'], owner=owner, capability='workflow.save_project'
    )
    assert observed['request_id'] == case.saved['request_id']
    pattern = {
        'index': 0,
        'name': 'Left',
        'dimensions': {'native_receipts': [deepcopy(case.saved) for _ in range(3)]},
    }
    before = deepcopy(case.sdk.entries)
    with pytest.raises(ValueError, match='STAGE_MEASUREMENT_OPERATION_MISMATCH'):
        evidence.geometry(pattern, owner, after=0)
    assert case.sdk.entries == before


@pytest.mark.parametrize(
    'changed,reason',
    [
        ('target', 'STAGE_MEASUREMENT_OPERATION_MISMATCH'),
        ('document', 'STAGE_MEASUREMENT_DOCUMENT_GENERATION_MISMATCH'),
        ('generation', 'STAGE_MEASUREMENT_DOCUMENT_GENERATION_MISMATCH'),
        ('before_boundary', 'STAGE_MEASUREMENT_ORDER_OR_ENTRY_INVALID'),
        ('read_order', 'STAGE_GEOMETRY_CONFIRMATION_CHANGED'),
    ],
)
def test_geometry_rejects_wrong_target_scope_or_order(tmp_path, changed, reason):
    case = prepared_save(tmp_path)
    results, entered = read_receipts(case)
    evidence = StageEvidence(case.stages)
    owner = owner_for(case, results)
    first = results[0]['request_id']
    # Isolate the negative: authentic reader, target and owner are admissible first.
    observed, _, sequence = evidence.bound(
        first, owner=owner, capability='api.pattern_api.GetPatternInputInformation', args=[0]
    )
    assert observed['request_id'] == first and observed['effect_state'] == 'none'
    pattern = {'index': 0, 'name': 'Left', 'dimensions': {'native_receipts': deepcopy(results)}}
    after = 0
    if changed == 'target':
        pattern['index'] = 1
    elif changed == 'document':
        owner['document_id'] = 'another-document'
    elif changed == 'generation':
        owner['document_generation'] += 1
    elif changed == 'before_boundary':
        after = sequence  # A measurement must be strictly later than its boundary.
    else:
        pattern['dimensions']['native_receipts'].reverse()
    before = list(entered)
    with pytest.raises(ValueError, match=reason):
        evidence.geometry(pattern, owner, after=after)
    assert entered == before


def test_catalog_uses_original_native_value_not_saved_receipt_projection(tmp_path):
    case = prepared_save(tmp_path)
    evidence = StageEvidence(case.stages)
    # Coherent positive control uses the production capture and original Save.
    evidence.catalog(case.record, case.saved['request_id'])
    altered = deepcopy(case.record)
    entry = altered['fabric_checkpoint']['entries'][0]
    original_id = entry['information_receipt']['request_id']
    stored = deepcopy(case.h.execution.receipt(original_id))
    invented = {'styleChipList': [{'materialFront': {'roughness': 999}}]}
    entry['information'] = deepcopy(invented)
    entry['properties'] = deepcopy(invented)
    # Corrupt the saved projection too; its request ID still names the original.
    entry['information_receipt']['result'] = NativeCodec().encode({'native_return': invented})
    before = deepcopy(case.sdk.entries)
    with pytest.raises(ValueError, match='STAGE_CAPTURE_INFORMATION_CHANGED'):
        StageEvidence(case.stages).catalog(altered, case.saved['request_id'])
    assert case.h.execution.receipt(original_id) == stored
    assert case.sdk.entries == before
