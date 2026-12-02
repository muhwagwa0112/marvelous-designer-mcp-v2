from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from marvd_mcp import recording_mode_transition as recording


@pytest.mark.parametrize(
    ('before', 'samples', 'native_outcome', 'result'),
    (
        ((True, 1), [(False, 3), (False, 4)], 'success', 'passed'),
        ((True, 1), [(False, 3), (False, 4)], 'unknown', 'unavailable'),
        ((True, 1), [(False, 100)], 'success', 'unavailable'),
        ((True, 1), [(False, 3), (True, 4), (True, 100)], 'success', 'unavailable'),
        ((False, 2), [], 'success', 'already_off'),
    ),
)
def test_off_requires_two_observations_before_natural_end_without_replaying(
    monkeypatch, before, samples, native_outcome, result
):
    values = iter([before, *samples])
    mutations = []
    calls = []
    operation = {'capability_id': recording.MODE, 'args': [False], 'kwargs': {}}

    def call(op, **kwargs):
        rid = str(len(calls))
        calls.append(op)
        if op == operation:
            mutations.append(rid)
            return {
                'request_id': rid,
                'transport_state': 'responded',
                'api_outcome': native_outcome,
            }
        armed, frame = next(values)
        return {
            'request_id': rid,
            'value': {'state': armed, 'current_frame': frame, 'end_frame': 100},
        }

    session = SimpleNamespace(
        bridge=SimpleNamespace(
            job_context={
                'job_id': 'job',
                'policy_grant': {'mutation': True, 'fixture_ref': 'garment'},
            }
        ),
        instance=SimpleNamespace(pid=1),
        document_id='doc',
        document_generation=1,
        writer=nullcontext,
        operation=lambda name: {'capability_id': 'workflow.' + name},
        call=call,
    )
    monkeypatch.setattr(recording, 'supported', lambda session: True)
    monkeypatch.setattr(recording, 'sleep', lambda delay: None)
    monkeypatch.setattr(
        recording,
        '_signed',
        lambda session, op, receipt, doc, job: (
            receipt.get('value'),
            {'request_id': receipt['request_id']},
        ),
    )
    monkeypatch.setattr(recording, '_mode', lambda value, pid: (value['state'], 'same-action'))
    if result == 'already_off':
        with pytest.raises(ValueError, match='RECORDING_MODE_TRANSITION_REQUIRED'):
            recording.set_recording_mode(session, operation, timeout=10, observed_preconditions=())
        assert not mutations
        return
    observed = recording.set_recording_mode(
        session, operation, timeout=10, observed_preconditions=()
    )
    assert len(mutations) == 1
    assert observed['postcondition_state'] == result
    assert observed['native_result']['api_outcome'] == native_outcome
    if native_outcome != 'success':
        assert len(calls) == 2
