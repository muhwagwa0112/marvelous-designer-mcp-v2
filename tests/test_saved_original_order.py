"""R1: authenticated issued order must outrank a supplied Save history projection."""

from copy import deepcopy

import pytest
from test_full_completion_fixture_resume import SDKPort, prepared_save
from test_ipc_v4 import SECRET

from marvd_mcp.atomic import atomic_write_json
from marvd_mcp.shared.codec import loads
from marvd_mcp.shared.protocol import signed
from marvd_mcp.workflows.fixture_stage_evidence import StageEvidence


def mutation(kind):
    if kind == 'name':
        module, function, args = 'pattern_api', 'SetPatternPieceName', [0, 'Wrong final name']
    else:
        module, function, args = 'fabric_api', 'AssignFabricToPattern', [1, 0, 1]
    return {
        'kind': 'api',
        'capability_id': 'api.' + module + '.' + function,
        'module': module,
        'function': function,
        'workflow': None,
        'args': args,
        'kwargs': {},
    }


def change_supplied_history(case, transform):
    # Deliberately adversarial signed *projection*, never alter native receipts,
    # execution events or authentication code. Local signing is not native proof.
    found = []
    for path in case.stages.root.glob('*.json'):
        if path.name.endswith('.index.json'):
            continue
        envelope = loads(path.read_bytes())
        if (
            envelope.get('kind') == 'fixture_substep'
            and envelope['value']['key'] == 'save_prepared'
        ):
            found.append((path, envelope))
    assert len(found) == 1
    path, envelope = found[0]
    transform(envelope['value']['result']['operations'])
    atomic_write_json(path, signed(envelope, SECRET))


def before_save_case(tmp_path, monkeypatch, kind):
    original_call = SDKPort.call
    extra = []
    op = mutation(kind)

    def call(port, session, operation, **options):
        if operation['capability_id'] == 'workflow.save_project':
            original_reply = port.reply
            port.reply = lambda unused: (True, [])
            try:
                result = original_call(port, session, op)
                extra.append({'capability_id': op['capability_id'], 'result': result})
            finally:
                port.reply = original_reply
        return original_call(port, session, operation, **options)

    # SDK call boundary only; all publication, signing and storage remains real.
    with monkeypatch.context() as boundary:
        boundary.setattr(SDKPort, 'call', call)
        case = prepared_save(tmp_path)
    assert len(extra) == 1
    evidence = StageEvidence(case.stages)
    _, wrong_result, wrong_command, wrong_op, wrong_sequence = evidence.read(
        extra[0]['result']['request_id']
    )
    _, save_result, save_command, save_op, save_sequence = evidence.read(case.saved['request_id'])
    assert wrong_op == op and save_op['capability_id'] == 'workflow.save_project'
    assert wrong_result['request_id'] != save_result['request_id']
    assert all(
        wrong_command[k] == save_command[k]
        for k in ('job_id', 'document_id', 'document_generation')
    )
    assert wrong_sequence < save_sequence
    save_ref = case.stages.primitive_ref((case.execution_id, 'SAVED', 'save'))
    save_intent = case.stages._load(save_ref, 'fixture_primitive')
    assert save_intent['request_id'] == case.saved['request_id']
    assert save_intent['request_id'] != extra[0]['result']['request_id']
    return case, extra[0]


def test_valid_prepared_save_has_admissible_original_history(tmp_path):
    case = prepared_save(tmp_path)
    before = deepcopy(case.sdk.entries)
    ref = case.stages.complete('SAVED', case.record)
    observed = case.stages.load(ref, expected='SAVED')
    assert observed['record']['save_result']['result']['request_id'] == case.saved['request_id']
    assert observed['record']['artifact'] == case.record['artifact']
    assert case.sdk.entries == before


def test_reversed_supplied_history_cannot_hide_later_wrong_assignment(tmp_path, monkeypatch):
    case, wrong = before_save_case(tmp_path, monkeypatch, 'assignment')
    # Wrong assignment was issued LAST before Save, but list it FIRST so the
    # earlier correct assignment looks last to a projection-order implementation.
    change_supplied_history(case, lambda operations: operations.insert(0, wrong))
    before = deepcopy(case.sdk.entries)
    with pytest.raises(ValueError, match='^STAGE_PATTERN_ASSIGNMENT_UNPROVEN$'):
        case.stages.complete('SAVED', case.record)
    assert case.stages.existing('SAVED') is None
    assert case.sdk.entries == before


@pytest.mark.parametrize('kind', ['name', 'assignment'])
def test_omitted_later_wrong_mutation_is_found_in_original_same_job_history(
    tmp_path, monkeypatch, kind
):
    case, wrong = before_save_case(tmp_path, monkeypatch, kind)
    supplied = case.stages.substep('save_prepared')['operations']
    assert wrong['result']['request_id'] not in {row['result']['request_id'] for row in supplied}
    before = deepcopy(case.sdk.entries)
    with pytest.raises(ValueError, match='^STAGE_CREATION_HISTORY_INCOMPLETE$'):
        case.stages.complete('SAVED', case.record)
    assert case.stages.existing('SAVED') is None
    assert case.sdk.entries == before


def test_post_save_reference_cannot_be_creation_provenance(tmp_path):
    case = prepared_save(tmp_path)
    # Correct name, wrong temporal scope: isolate order rather than bad value.
    op = mutation('name')
    op['args'][1] = 'Left'
    case.sdk.reply = lambda unused: (True, [])
    later = case.session.call(op)
    evidence = StageEvidence(case.stages)
    assert evidence.read(later['request_id'])[4] > evidence.read(case.saved['request_id'])[4]
    change_supplied_history(
        case,
        lambda operations: operations.append(
            {'capability_id': op['capability_id'], 'result': later}
        ),
    )
    before = deepcopy(case.sdk.entries)
    with pytest.raises(ValueError, match='^STAGE_CREATION_AFTER_SAVE$'):
        case.stages.complete('SAVED', case.record)
    assert case.stages.existing('SAVED') is None
    assert case.sdk.entries == before
