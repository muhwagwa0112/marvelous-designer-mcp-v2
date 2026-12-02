"""Named, independently invokable .263 recording controls on a recoverable project copy."""

from pathlib import Path

from .broker.documents import normalize_path
from .contracts import runtime_fingerprint
from .presets.simulation_profiles import SimulationError
from .recording_mode_transition import MODE, QT, set_recording_mode, supported
from .shared.codec import digest
from .shared.protocol import positive_seconds
from .workorder.policy import document_session_ref, load_fixture_manifest, revalidate_policy_grant

TARGETS = {'animation_record_on': True, 'animation_record_off': False}


# Public .263 jobs on the registered two-panel post-import ZPRJ, independently submitted.
# Each setter returned void; only the two subsequent pre-end QAction receipts verified its effect.
QUALIFIED_RUNTIME = '4aa2e6b818d9a928f3cc7b06b07cf6800397818744878a99ce830d67c94c3902'
FINAL_CONTRACTS = {
    MODE: '45ec1cb7664acd13727f344e3ab19beba8fbce93ef50312d44f32cba2d07a87c',
    QT: '8d741c3d033ba8f16745c09f58f87187b5269f630b92f82cd493436a9bbb598b',
}
QUALIFICATION_JOBS = {
    'animation_record_on': '5aaad6ae-5697-4223-9fb1-5c2f7596ab55',
    'animation_record_off': '94a6a847-a3e9-47fc-894c-e45eb1d03707',
}


def measured_recording_controls(fingerprint, bindings):
    if fingerprint != QUALIFIED_RUNTIME:
        return {}
    for capability, expected in FINAL_CONTRACTS.items():
        binding = bindings.get(capability, {})
        if (
            binding.get('contract_sha256') != expected
            or digest({k: v for k, v in binding.items() if k != 'contract_sha256'}) != expected
        ):
            return {}
    return {
        name: {'kind': 'native_recording_mode', 'runtime_fingerprint': fingerprint}
        for name in QUALIFICATION_JOBS
    }


def build_recording_mode_handler(session, profile_id, config):
    if profile_id not in TARGETS or not supported(session):
        raise ValueError('RECORDING_MODE_PROFILE_UNSUPPORTED')
    expected = session.bridge.bindings[MODE]['runtime_fingerprint']
    controls = measured_recording_controls(expected, session.bridge.bindings)
    if controls.get(profile_id) != config:
        raise ValueError('RECORDING_MODE_RUNTIME_MISMATCH')
    target = TARGETS[profile_id]

    def execute(payload, *, cancel=lambda: False):
        if set(payload) - {'timeout'}:
            raise ValueError('ADVANCED_UI_ARGUMENTS_FORBIDDEN')
        timeout = positive_seconds(payload.get('timeout', 30))
        if cancel():
            return {'status': 'cancelled', 'effect_state': 'none'}
        with session.writer():
            context = session.bridge.job_context or {}
            grant = context.get('policy_grant') or {}
            root = session.bridge.verify_authority_root()
            fixture = load_fixture_manifest(root, grant.get('fixture_ref'))
            if not fixture or fixture.get('registration_kind') != 'project_copy':
                raise ValueError('RECORDING_MODE_REGISTERED_PROJECT_COPY_REQUIRED')
            scene = session.read('scene_info')
            path = fixture['canonical_path']
            if not (
                Path(path).suffix.casefold() == '.zprj'
                and normalize_path(scene['project_path']) == normalize_path(path)
                and runtime_fingerprint(session.read('runtime_manifest')) == expected
            ):
                raise ValueError('RECORDING_MODE_PROJECT_OR_RUNTIME_CHANGED')
            revalidate_policy_grant(
                grant,
                root=root,
                fixture_manifest=fixture,
                observed_session_ref=document_session_ref(
                    session.document_id, session.document_generation
                ),
            )
            operation = {
                'kind': 'api',
                'capability_id': MODE,
                'module': 'utility_api',
                'function': 'SetAnimationRecording',
                'workflow': None,
                'args': [target],
                'kwargs': {},
            }
            try:
                result = set_recording_mode(
                    session,
                    operation,
                    timeout=timeout,
                    observed_preconditions=('owned_fixture_checkpoint',),
                )
            except SimulationError as error:
                if str(error) != 'RECORDING_MODE_TRANSITION_REQUIRED':
                    raise
                return {
                    'status': 'precondition_failed',
                    'reason_code': str(error),
                    'effect_state': 'none',
                    'native_started': False,
                }
        passed = (
            result.get('effect_state') == 'applied'
            and result.get('postcondition_state') == 'passed'
            and result.get('native_started') is True
            and result.get('api_outcome') == 'success'
            and result.get('reason_code') is None
        )
        return {
            **result,
            'status': 'ok' if passed else 'unknown_outcome',
            'scope': 'recording_mode_only',
            'recovery_project_sha256': fixture['sha256'],
            'animation_complete': False,
        }

    return execute
