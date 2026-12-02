"""Installed named menu profiles through the existing prepared-action UI journal."""

from .adapters.advanced import AdvancedContract, AdvancedDispatcher, AdvancedUIJournal
from .external_actions import FixedExecutionContext, TrustedApproval
from .ipc_v3 import QueuePaths
from .shared.codec import canonical_bytes, loads
from .shared.protocol import validate_request
from .state.db import StateConflict
from .ui_worker import POINTER_ARGUMENTS


class ReviewedUIExecutor:
    """Reject any input not bound to the already-started authenticated journal request.

    Three reviewed UI actions exist: a fixed menu path, one exact control click, and a normalized
    canvas gesture inside installer-declared viewport conditions. Menu and control routes take
    their selector from the installed contract; the canvas gesture additionally takes its
    normalized position from the caller, which is why the contract has to declare the argument
    names, the viewport/zoom/tool-mode/target conditions and any fixed button or duration.
    """

    def __init__(self, session, contract):
        self.session, self.contract = session, contract

    def __call__(self, *, context, request_id, action, selector, arguments, timeout):
        session, contract = self.session, self.contract
        with session.bridge.database.transaction() as db:
            row = db.execute(
                'SELECT payload,state,native_started FROM requests WHERE id=?', (request_id,)
            ).fetchone()
            if row is None or row['state'] != 'native_started' or not row['native_started']:
                raise StateConflict('REVIEWED_UI_JOURNAL_REQUIRED')
            request = validate_request(
                loads(bytes(row['payload'])),
                session.bridge.secret,
                now=session.bridge.database.clock(),
            )
        if (
            request['instance'] != context.instance.to_dict()
            or request['document_id'] != context.document_id
            or request['session_id'] != context.session_id
            or request['config_sha256'] != context.config_sha256
            or request['contract_sha256'] != contract.binding['contract_sha256']
            or request['operation']['capability_id'] != contract.name
            or any(
                request['operation'][key] != contract.binding[key]
                for key in ('kind', 'module', 'function', 'workflow')
            )
            or request['operation']['args'] != []
            or selector != contract.selector
        ):
            raise StateConflict('REVIEWED_UI_EXECUTION_SCOPE_CHANGED')
        expected_kwargs = (
            dict(arguments) if action in POINTER_ARGUMENTS or action == 'reviewed_route' else {}
        )
        if request['operation']['kwargs'] != expected_kwargs:
            raise StateConflict('REVIEWED_UI_EXECUTION_SCOPE_CHANGED')
        if action == 'menu_path':
            if arguments:
                raise StateConflict('REVIEWED_UI_EXECUTION_SCOPE_CHANGED')
            return session.ui.invoke_reviewed_menu(
                request_id, menu_path=selector['menu_path'], timeout=timeout
            )
        if action == 'control_click':
            return session.ui.invoke_reviewed_control(
                request_id,
                selector={
                    'automation_id': selector['automation_id'],
                    'control_type': selector['control_type'],
                },
                timeout=timeout,
            )
        if action in POINTER_ARGUMENTS:
            return session.ui.invoke_reviewed_pointer(
                request_id, gesture=pointer_gesture(contract, arguments), timeout=timeout
            )
        if action == 'dialog_confirm':
            if arguments:
                raise StateConflict('REVIEWED_UI_EXECUTION_SCOPE_CHANGED')
            return session.ui.invoke_reviewed_dialog(
                request_id,
                dialog=selector['dialog_confirm'],
                confirm=selector['confirm'],
                timeout=timeout,
            )
        if action == 'reviewed_route':
            from .reviewed_route import run_reviewed_route

            # The journal request carries exactly the broker-validated path arguments.
            return run_reviewed_route(
                session.ui, request_id, selector['route'], dict(arguments), timeout=min(timeout, 30)
            )
        raise StateConflict('REVIEWED_UI_ACTION_UNSUPPORTED')


def pointer_gesture(contract, values):
    """Build the installer-reviewed canvas gesture from declared argument values.

    The declared conditions come from the installed selector, the button and drag duration from
    the installed constants, and only the normalized positions from the caller.
    """
    from .ui_worker import validate_reviewed_pointer_gesture

    constants = contract.ui_constants or {}
    gesture = {
        'kind': contract.ui_action,
        'start': [values['x'], values['y']],
        'button': constants.get('button', 'left'),
        'conditions': loads(canonical_bytes(contract.selector['conditions'])),
    }
    if contract.ui_action == 'pointer_drag':
        gesture['end'] = [values['end_x'], values['end_y']]
        gesture['duration'] = float(constants.get('duration', 0.0))
    return validate_reviewed_pointer_gesture(gesture)


def build_advanced_handler(session, profile_id, config):
    """Observer functions are installed host code; JSON cannot provide success evidence.

    A UI semantic observer must observe host state without submitting a nested
    native journal request while this UI request remains inflight.
    """
    if config.get('kind') == 'native_recording_mode':
        from .standalone_recording import build_recording_mode_handler

        return build_recording_mode_handler(session, profile_id, config)
    contract = AdvancedContract(**config['contract'])
    selector = contract.selector if type(contract.selector) is dict else {}
    # menu_path: a fixed reviewed menu route with no constants or caller arguments.
    # control_click: one exact control identity; installer constants may carry the target
    # state that the semantic observer checks, but the caller still supplies no arguments.
    reviewed_shape = (
        (
            contract.ui_action == 'menu_path'
            and set(selector) == {'menu_path'}
            and not contract.argument_types
            and not contract.ui_constants
        )
        or (
            contract.ui_action == 'control_click'
            and set(selector) == {'automation_id', 'control_type'}
            and not contract.argument_types
        )
        or (
            contract.ui_action == 'dialog_confirm'
            and set(selector) == {'dialog_confirm', 'confirm'}
            and not contract.argument_types
            and not contract.ui_constants
        )
        or (
            contract.ui_action in POINTER_ARGUMENTS
            and set(selector) == {'conditions'}
            and tuple(contract.argument_types) == POINTER_ARGUMENTS[contract.ui_action]
            and set(contract.argument_types.values()) == {'float'}
            and set(contract.ui_constants or {}) <= {'button', 'duration'}
        )
        or (
            contract.ui_action == 'reviewed_route'
            and set(selector) == {'route'}
            and not contract.ui_constants
        )
    )
    # A reviewed dialog is the only profile allowed to carry a non-credential classification;
    # authentication, licence and CONNECT prompts never reach this builder.
    # A reviewed route always ends in a dialog confirm and may write one validated path argument.
    routed = contract.ui_action == 'reviewed_route'
    required_classification = (
        'reviewed_noncredential' if contract.ui_action == 'dialog_confirm' or routed else 'none'
    )
    allowed_effects = (
        {'scene_read', 'scene_write', 'file_write'} if routed else {'scene_read', 'scene_write'}
    )
    if (
        contract.profile != profile_id
        or contract.route != 'ui'
        or not reviewed_shape
        or contract.dialog_classification != required_classification
        or set(contract.binding['effects']) - allowed_effects
        or (contract.binding.get('paths') and not routed)
        or contract.binding.get('destination')
    ):
        raise ValueError('ADVANCED_UI_PROFILE_UNSUPPORTED')
    # Exact structural validation is also repeated by the isolated UI worker.
    if contract.ui_action in POINTER_ARGUMENTS:
        from .ui_worker import validate_reviewed_pointer_gesture

        sample = {name: 0.5 for name in POINTER_ARGUMENTS[contract.ui_action]}
        validate_reviewed_pointer_gesture(pointer_gesture(contract, sample))
    elif contract.ui_action == 'dialog_confirm':
        from .ui_worker import validate_reviewed_dialog

        validate_reviewed_dialog(selector['dialog_confirm'], selector['confirm'])
    elif routed:
        from .reviewed_route import validate_reviewed_route

        validate_reviewed_route(
            selector,
            contract.argument_types,
            tuple(contract.binding.get('paths', ())),
            set(contract.binding['effects']),
        )
    elif contract.ui_action == 'menu_path':
        from .ui_worker import validate_reviewed_menu_path

        validate_reviewed_menu_path(selector['menu_path'])
    else:
        from .ui_worker import validate_reviewed_control_selector

        validate_reviewed_control_selector(selector)
    observer = session.bridge.observation_adapters.get(config.get('semantic_observer'))
    preconditions = session.bridge.observation_adapters.get(config.get('precondition_observer'))
    if not callable(observer) or not callable(preconditions):
        raise ValueError('ADVANCED_HOST_SEMANTIC_ADAPTER_UNAVAILABLE')
    snapshot = session.inspect().value
    if contract.binding['runtime_fingerprint'] != snapshot['runtime_fingerprint']:
        raise ValueError('ADVANCED_RUNTIME_UNQUALIFIED')
    fixed = FixedExecutionContext(
        session.instance,
        session.document_id,
        session.bridge.session_id,
        session.bridge.config_sha256,
    )

    def live_context():
        session.inspect()
        return session.instance, session.document_id

    def approval(scope, evidence):
        if evidence is not None or not session.bridge.allow_local_edits:
            raise StateConflict('LOCAL_ADVANCED_POLICY_REQUIRED')
        return TrustedApproval(True, session.new_id(), 'local_policy')

    dispatcher = AdvancedDispatcher(
        session,
        fixed,
        {contract.name: contract},
        live_context=live_context,
        preconditions=lambda c, values: preconditions(session, c, values),
        approval_verifier=approval,
        operation_factories={},
        output_roots=session.bridge.output_roots,
        reserved_roots=(session.bridge.root, session.bridge.bundle_root),
        ui_journal=AdvancedUIJournal(
            QueuePaths(session.bridge.root / 'queue', session.instance),
            session.coordinator,
            secret=session.bridge.secret,
        ),
        ui_executor=ReviewedUIExecutor(session, contract),
        semantic_observer=lambda c, values, request_id, delivery: observer(
            session, c, values, request_id, delivery
        ),
    )

    def execute(payload, *, cancel=lambda: False):
        # Only a reviewed route takes caller input, and only its declared path arguments.
        declared = set(contract.argument_types) if routed else set()
        if set(payload) - {'timeout'} - declared or (routed and not declared <= set(payload)):
            raise ValueError('ADVANCED_UI_ARGUMENTS_FORBIDDEN')
        if cancel():
            return {'status': 'cancelled', 'effect_state': 'none'}
        result = dispatcher.invoke(
            contract.name,
            {name: payload[name] for name in declared},
            timeout=payload.get('timeout', 30),
        )
        # The UI journal returns a signed operation result. The durable domain job
        # additionally requires a terminal status after its semantic observer passed.
        if (
            result.get('evidence_origin') == 'host_observation'
            and result.get('transport_state') == 'responded'
            and result.get('api_outcome') == 'success'
            and result.get('native_started') is True
            and result.get('effect_state') == 'applied'
            and result.get('postcondition_state') == 'passed'
            and result.get('result') is True
            and result.get('reason_code') is None
        ):
            from .shared.protocol import validate_result

            validate_result(result, result['request_id'])
            return {**result, 'status': 'ok'}
        return result

    return execute
