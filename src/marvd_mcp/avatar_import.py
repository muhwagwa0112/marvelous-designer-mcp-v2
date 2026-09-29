"""Avatar import: the documented ImportAvatar call, observed by the host's own avatar inventory.

The candidate bindings already carry a reviewed ImportAvatar binding (avatar_import_profile) whose
same-call postcondition requires an empty-avatar scene, exactly one avatar afterwards and a
preserved pattern count. Nothing wired that binding to a job: the domain factories registered
export/recipe/simulation/animation/advanced/qualification only, and the policy had no avatar job
kind. This workflow is that missing consumer. It observes the empty-avatar precondition itself
before the checkpoint, requires the settled receipt the plugin only issues when its own readback
matched, and then re-reads the inventory in a second, independent read.
"""

from dataclasses import dataclass

from .adapters.simulation import settled_result
from .fabric_checkpoint import returned

CAPABILITY = 'api.import_api.ImportAvatar'
AVATAR_COUNT = 'api.export_api.GetAvatarCount'
AVATAR_NAMES = 'api.export_api.GetAvatarNameList'


@dataclass(frozen=True)
class ImportedAvatarObservation:
    """Code-owned native observation; never accepted from a tool payload."""

    source: object
    avatar_count: int
    names: tuple
    import_request_id: str
    source_sha256: str


def avatar_load_profile(runtime, *, profile_id):
    from .avatar_import_profile import avatar_import_binding

    binding, options = avatar_import_binding(runtime, profile_id=profile_id)
    return {
        'bindings': {CAPABILITY: binding},
        'profile': {
            'kind': 'avatar_import',
            'capability_id': CAPABILITY,
            'options': options,
            'timeout': 120,
            'runtime_fingerprint': binding['runtime_fingerprint'],
        },
    }


def _inventory(session, capability, *, timeout):
    """One read of the host inventory this workflow is judged by; unbound means no claim."""
    if capability not in session.bridge.bindings:
        raise ValueError('AVATAR_INVENTORY_UNBOUND:' + capability)
    # The name-list binding declares scene_observed (measured 2026-09-29: the call is refused with
    # PRECONDITION_UNOBSERVED without it). This workflow establishes exactly that label by
    # inspecting the scene in this session, and refuses any other declared label instead of
    # asserting something it did not observe.
    binding = session.bridge.bindings.get(capability) or {}
    required = tuple(binding.get('preconditions') or ())
    unsupported = [label for label in required if label != 'scene_observed']
    if unsupported:
        raise ValueError('AVATAR_INVENTORY_PRECONDITION_UNSUPPORTED:' + ','.join(unsupported))
    operation = {
        'kind': 'api',
        'capability_id': capability,
        'module': 'export_api',
        'function': capability.rsplit('.', 1)[-1],
        'workflow': None,
        'args': [],
        'kwargs': {},
    }
    with session.writer():
        if 'scene_observed' in required:
            session.inspect()
        receipt = session.call(operation, timeout=timeout, observed_preconditions=required)
    if (
        receipt.get('transport_state') != 'responded'
        or receipt.get('api_outcome') != 'success'
        or receipt.get('native_started') is not True
    ):
        raise ValueError('AVATAR_INVENTORY_READ_UNCONFIRMED:' + capability)
    return returned(receipt), receipt


def load_avatar(session, config, avatar, *, cancel=lambda: False):
    """Import one avatar source under an owned-fixture grant and report the measured inventory."""
    from .adapters.avatar import validate_source_files
    from .animation_motion import _same_option_schema
    from .avatar_import_profile import SIGNATURE
    from .contracts import runtime_fingerprint

    if config.get('kind') != 'avatar_import' or config.get('capability_id') != CAPABILITY:
        raise ValueError('AVATAR_IMPORT_PROFILE_INVALID')
    validate_source_files(avatar)
    if cancel():
        return {'status': 'cancelled', 'effect_state': 'none', 'imported_verified': False}
    timeout = float(config.get('timeout') or 120)
    with session.writer():
        runtime = session.read('runtime_manifest')
        expected = avatar_load_profile(runtime, profile_id='avatar-live')['profile']
        binding = session.bridge.bindings.get(CAPABILITY, {})
        if (
            runtime_fingerprint(runtime) != config['runtime_fingerprint']
            or binding.get('runtime_fingerprint') != config['runtime_fingerprint']
            or binding.get('signature') != SIGNATURE
            or not _same_option_schema(config['options'], expected['options'])
        ):
            raise ValueError('AVATAR_IMPORT_RUNTIME_OR_OPTIONS_CHANGED')
        grant = (session.bridge.job_context or {}).get('policy_grant') or {}
        if grant.get('mutation') is not True or not grant.get('fixture_ref'):
            raise ValueError('AVATAR_IMPORT_OWNED_FIXTURE_REQUIRED')
        before, before_receipt = _inventory(session, AVATAR_COUNT, timeout=timeout)
        if type(before) is not int or before != 0:
            raise ValueError('AVATAR_IMPORT_REQUIRES_EMPTY_AVATAR_SCENE')
        checkpoint = session.checkpoint({'purpose': 'avatar_import'})
        if checkpoint.get('valid') is not True:
            return {
                'status': 'blocked',
                'reason_code': 'AVATAR_CHECKPOINT_INVALID',
                'checkpoint': checkpoint,
                'effect_state': 'none',
                'imported_verified': False,
            }
        validate_source_files(avatar)
        operation = {
            'kind': 'api',
            'capability_id': CAPABILITY,
            'module': 'import_api',
            'function': 'ImportAvatar',
            'workflow': None,
            'args': [avatar.path, config['options']],
            'kwargs': {},
        }
        result = session.call(
            operation,
            timeout=timeout,
            observed_preconditions=('checkpoint_valid', 'empty_avatar_scene_observed'),
        )
        report = {
            'status': 'recovery_required',
            'reason_code': 'AVATAR_IMPORT_UNSETTLED',
            'checkpoint': checkpoint,
            'result': result,
            'imported_verified': False,
            'effect_state': result.get('effect_state', 'unknown'),
            'source_sha256': avatar.source_sha256,
            'native_started': result.get('native_started'),
            'avatar_count_before': before,
            'avatar_count_before_request_id': before_receipt.get('request_id'),
        }
        if not settled_result(result):
            return report
        if returned(result) is not True:
            report['reason_code'] = 'AVATAR_IMPORT_NOT_ACCEPTED'
            return report
        after, after_receipt = _inventory(session, AVATAR_COUNT, timeout=timeout)
        names, names_receipt = _inventory(session, AVATAR_NAMES, timeout=timeout)
        if type(after) is not int or after != 1 or type(names) is not list or not names:
            report['reason_code'] = 'AVATAR_IMPORT_INVENTORY_UNVERIFIED'
            report['avatar_count_after'] = after
            report['avatar_names_after'] = names
            return report
        observed = ImportedAvatarObservation(
            source=session,
            avatar_count=after,
            names=tuple(names),
            import_request_id=str(result.get('request_id')),
            source_sha256=avatar.source_sha256,
        )
        if (
            observed.source is not session
            or observed.avatar_count != 1
            or not observed.import_request_id
        ):
            raise ValueError('AVATAR_IMPORT_OBSERVATION_MISMATCH')
        report.update(
            status='imported',
            reason_code=None,
            imported_verified=True,
            avatar_count_after=after,
            avatar_names_after=list(names),
            avatar_count_request_id=after_receipt.get('request_id'),
            avatar_names_request_id=names_receipt.get('request_id'),
            document_transition=session.record_document_transition('import_confirmed'),
        )
        return report
