"""One .263 mode setter followed by separately authenticated Qt observations."""

from time import monotonic, sleep

from .presets.simulation_profiles import SimulationError
from .shared.codec import NativeCodec, digest

MODE = 'api.utility_api.SetAnimationRecording'
QT = 'workflow.qt_animation_state'
ADAPTER = 'qt_recording_mode_after_dispatch'
# Signed paired .263/Qt 6.10.3 controls on an imported motion and sewn garment.
# The native setter returns void. Its signed receipt never establishes mode by itself.
_BINDINGS = {
    MODE: {
        '5c9551ba2e9564780c8d13c1ed04d4bd36539e24d43fb066793231164ff18dd2',
        '45ec1cb7664acd13727f344e3ab19beba8fbce93ef50312d44f32cba2d07a87c',
    },
    QT: {'8d741c3d033ba8f16745c09f58f87187b5269f630b92f82cd493436a9bbb598b'},
}


def supported(session):
    if getattr(getattr(session, 'bridge', None), 'profile_version', None) != 4:
        return False
    for capability, approved in _BINDINGS.items():
        binding = session.bridge.bindings.get(capability, {})
        expected = binding.get('contract_sha256')
        if (
            expected not in approved
            or digest({key: value for key, value in binding.items() if key != 'contract_sha256'})
            != expected
        ):
            return False
    return True


def _require(condition):
    if not condition:
        raise SimulationError('RECORDING_MODE_EVIDENCE_UNCONFIRMED')


def _signed(session, operation, result, document, job):
    rid = result['request_id']
    client = session._native_budget_observer()
    command = client.authenticated_request(rid)
    receipt = client.authenticated_receipt(rid, expected_request=command)
    _require(
        receipt
        and receipt['native_entry_state'] == 'returned'
        and receipt['return_kind'] == 'synchronous'
        and receipt['document_generation'] == document[1]
        and receipt['job_id'] == job
        and command['instance'] == session.instance.to_dict()
        and command['document_id'] == receipt['document_id'] == document[0]
        and command['session_id'] == session.bridge.session_id
        and command['config_sha256'] == session.bridge.config_sha256
        and command['contract_sha256']
        == session.bridge.bindings[operation['capability_id']]['contract_sha256']
        and command['contract_sha256'] in _BINDINGS[operation['capability_id']]
    )
    actual = command['operation']
    _require(
        all(
            actual[key] == operation[key]
            for key in ('kind', 'module', 'function', 'workflow', 'capability_id', 'args')
        )
    )
    _require(not {k: v for k, v in actual['kwargs'].items() if k != '__marvd_guard_v3'})
    if operation['capability_id'] == MODE:
        active_path = session._active_path
        _require(
            active_path
            and actual['kwargs'].get('__marvd_guard_v3', {}).get('project_path') == active_path
        )
    native = receipt['operation_result']
    _require(
        native['evidence_origin'] == 'md_native'
        and native['native_started'] is True
        and native['transport_state'] == 'responded'
        and native['api_outcome'] == 'success'
        and native['postcondition_state'] in {'not_applicable', 'passed'}
        and not native['reason_code']
        and all(
            native[key] == result[key]
            for key in (
                'request_id',
                'result',
                'native_started',
                'transport_state',
                'api_outcome',
                'postcondition_state',
                'effect_state',
            )
        )
    )
    return NativeCodec().decode(native['result']), {
        'request_id': rid,
        'signed_receipt_sha256': digest(receipt),
    }


def _mode(value, pid):
    record = value['controls']['record']
    action = record['action']
    state = value['recording_armed']
    _require(
        value.get('available') is True
        and value['source'] == 'in_process_qt_read_only'
        and value['pid'] == pid
        and record['object_name'] == 'action_RecordAnimation'
        and record['class_name'] == 'QAction'
        and record['parent_object_name'] == 'CLO'
        and action['checkable'] is True
        and type(state) is bool
        and action['checked'] is state
        and record['object_id']
    )
    return state, record['object_id']


def set_recording_mode(session, operation, *, timeout, observed_preconditions):
    """The caller must own a mutation grant. No failed setter is replayed or upgraded."""
    _require(supported(session) and operation['capability_id'] == MODE and not operation['kwargs'])
    _require(len(operation['args']) == 1 and type(operation['args'][0]) is bool)
    target = operation['args'][0]
    ctx = session.bridge.job_context or {}
    grant = ctx.get('policy_grant') or {}
    _require(ctx.get('job_id') and grant.get('mutation') is True and grant.get('fixture_ref'))
    evidence = []
    read = session.operation('qt_animation_state')

    def observe(deadline):
        remaining = deadline - monotonic()
        _require(remaining > 0)
        result = session.call(read, timeout=min(remaining, 5))
        value, row = _signed(session, read, result, document, ctx['job_id'])
        state, identity = _mode(value, session.instance.pid)
        _require(all(entry['request_id'] != row['request_id'] for entry in evidence))
        _require(
            type(value.get('current_frame')) in (int, float) and type(value.get('end_frame')) is int
        )
        evidence.append(
            {
                **row,
                'recording_armed': state,
                'action_id': identity,
                'current_frame': value['current_frame'],
                'end_frame': value['end_frame'],
            }
        )
        return state, identity, value['current_frame'], value['end_frame']

    with session.writer():
        document = (session.document_id, session.document_generation)
        expires = monotonic() + timeout
        previous, action_id, initial, end = observe(monotonic() + min(timeout, 5))
        if previous is target:
            raise SimulationError('RECORDING_MODE_TRANSITION_REQUIRED')
        _require(0 <= initial < end)
        remaining = expires - monotonic()
        _require(remaining > 0)
        result = session.call(
            operation, timeout=remaining, observed_preconditions=observed_preconditions
        )
        report = {
            'request_id': result.get('request_id'),
            'reason_code': 'RECORDING_MODE_TRANSITION_UNCONFIRMED',
            'native_started': result.get('native_started'),
            'transport_state': result.get('transport_state'),
            'api_outcome': 'unknown',
            'effect_state': 'unknown',
            'postcondition_state': 'unavailable',
            'evidence_origin': 'host_observation',
            'adapter': ADAPTER,
            'native_result': result,
            'requested_mode': target,
            'qt_observations': evidence,
            'solver_running_observed': False,
        }
        if result.get('transport_state') != 'responded' or result.get('api_outcome') != 'success':
            report['reason_code'] = result.get('reason_code') or report['reason_code']
            return report
        try:
            value, setter = _signed(session, operation, result, document, ctx['job_id'])
            _require(value is None)
            report['setter_receipt'] = setter
            deadline = min(expires, monotonic() + 20)
            consecutive = 0
            for _ in range(16):
                sleep(min(0.4, max(0, deadline - monotonic())))
                current, observed_id, frame, last = observe(deadline)
                _require(last == end and initial <= frame < end)
                _require(
                    observed_id == action_id
                    and (session.document_id, session.document_generation) == document
                )
                consecutive = consecutive + 1 if current is target else 0
                if consecutive == 2:
                    report.update(
                        reason_code=None,
                        api_outcome='success',
                        effect_state='applied',
                        postcondition_state='passed',
                    )
                    break
        except (LookupError, ValueError, TypeError) as error:
            report['observation_error'] = str(error)
        return report
