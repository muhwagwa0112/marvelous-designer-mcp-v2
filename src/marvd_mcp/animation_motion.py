"""Checkpoint-owned FBX import; native acceptance is separate from loaded motion identity."""
from dataclasses import dataclass
from pathlib import Path

from .adapters.animation import MotionSource
from .adapters.simulation import settled_result
from .animation_observation import call_with_frame_observation
from .contracts import runtime_fingerprint
from .fabric_checkpoint import returned
from .scene.snapshots import snapshot_hash
from .shared.codec import digest

CAPABILITY = 'api.import_api.ImportFBXW'
SIGNATURE = 'ImportFBXW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool'
FRAMES = ('GetStartAnimationFrame', 'GetEndAnimationFrame', 'GetCurrentAnimationFrame',
          'GetTotalEndAnimationFrame')
#: The semantic observer this profile requires. Until a run registers it, the workflow
#: refuses before any side effect instead of reporting an unverified import.
MOTION_OBSERVER = 'motion_loaded_v1'


def motion_load_profile(runtime, *, profile_id, motion_observer=MOTION_OBSERVER):
    # This existing parser pins every DTO field/type/value to the observed ABI.
    # Its avatar postcondition is deliberately not reused for an FBX import.
    from .avatar_import_profile import avatar_import_binding
    schema, options = avatar_import_binding(runtime, profile_id=profile_id)
    module = runtime.get('modules', {}).get('import_api', {})
    entries = [r for r in module.get('functions', []) if r.get('name') == 'ImportFBXW']
    if module.get('available') is not True or len(entries) != 1 or entries[0].get('signatures') != [SIGNATURE]:
        raise ValueError('MOTION_IMPORT_SIGNATURE_UNOBSERVED')
    binding = {'profile_id': profile_id, 'kind': 'api', 'module': 'import_api',
        'function': 'ImportFBXW', 'workflow': None, 'signature': SIGNATURE,
        'effects': ['scene_read', 'scene_write'], 'return_rule': 'BooleanSuccess',
        'paths': [{'position': 0, 'name': 'arg0', 'direction': 'input'}],
        'preconditions': ['checkpoint_valid', 'motion_source_validated'],
        'required_postconditions': [], 'invalidates_topology': True,
        'option_fields': schema['option_fields'], 'runtime_fingerprint': schema['runtime_fingerprint'],
        'scope': 'native FBX import acceptance only; loaded clip, skeleton and timebase require semantic observation'}
    binding['contract_sha256'] = digest(binding)
    return {'bindings': {CAPABILITY: binding}, 'profile': {
        'kind': 'motion_load', 'capability_id': CAPABILITY, 'options': options,
        'runtime_fingerprint': schema['runtime_fingerprint'], 'timeout': 120,
        'motion_observer': motion_observer}}


def resolve_motion_observer(session, config):
    """Resolve the configured semantic observer before the workflow starts.

    The loaded clip, skeleton and timebase cannot be inferred from the import's boolean, so
    a run without a registered observer is a configuration error of this job - not an
    "unverified" outcome of an import that already changed the document. An adapter may
    declare ``required_bindings``; every declared capability must exist in this runtime.
    """
    name = config.get('motion_observer')
    if not isinstance(name, str) or not name:
        raise ValueError('MOTION_OBSERVER_NOT_CONFIGURED')
    observer = session.bridge.observation_adapters.get(name)
    if observer is None:
        raise ValueError('MOTION_OBSERVER_UNAVAILABLE:' + name)
    missing = sorted(capability for capability in getattr(observer, 'required_bindings', ())
                     if capability not in session.bridge.bindings)
    if missing:
        raise ValueError('MOTION_OBSERVER_BINDINGS_MISSING:' + ','.join(missing))
    return observer


@dataclass(frozen=True)
class LoadedMotionObservation:
    """Code-owned native/export adapter output; never accepted from the tool payload."""
    source: object
    snapshot_sha256: str
    import_request_id: str
    motion_sha256: str
    rest_pose_sha256: str
    clip_identity: str
    skeleton_identity: str
    evidence_id: str
    observation: object = None


def load_motion(session, config, motion: MotionSource, *, cancel=lambda: False):
    if config.get('kind') != 'motion_load' or config.get('capability_id') != CAPABILITY:
        raise ValueError('MOTION_LOAD_PROFILE_INVALID')
    if Path(motion.path).suffix.lower() != '.fbx':
        raise ValueError('MOTION_LOAD_REQUIRES_FBX_SOURCE')
    motion.validate_file()
    if cancel():
        return {'status': 'cancelled', 'effect_state': 'none', 'loaded_verified': False}
    # The observer is resolved before the writer, the checkpoint and the import: a run that
    # cannot observe the loaded motion must not change the document at all.
    observer = resolve_motion_observer(session, config)
    with session.writer():
        runtime = session.read('runtime_manifest')
        expected = motion_load_profile(runtime, profile_id='motion-live')['profile']
        binding = session.bridge.bindings.get(CAPABILITY, {})
        if (runtime_fingerprint(runtime) != config['runtime_fingerprint']
                or binding.get('runtime_fingerprint') != config['runtime_fingerprint']
                or binding.get('signature') != SIGNATURE or config['options'] != expected['options']):
            raise ValueError('MOTION_IMPORT_RUNTIME_OR_OPTIONS_CHANGED')
        grant = (session.bridge.job_context or {}).get('policy_grant') or {}
        if grant.get('mutation') is not True or not grant.get('fixture_ref'):
            raise ValueError('MOTION_IMPORT_OWNED_FIXTURE_REQUIRED')
        checkpoint = session.checkpoint({'purpose': 'animation_motion_import'})
        if checkpoint.get('valid') is not True:
            return {'status': 'blocked', 'reason_code': 'MOTION_CHECKPOINT_INVALID',
                    'checkpoint': checkpoint, 'effect_state': 'none', 'loaded_verified': False}
        motion.validate_file()
        if cancel():
            return {'status': 'cancelled', 'checkpoint': checkpoint,
                    'effect_state': 'none', 'loaded_verified': False}
        operation = {'kind': 'api', 'capability_id': CAPABILITY, 'module': 'import_api',
            'function': 'ImportFBXW', 'workflow': None,
            'args': [motion.path, config['options']], 'kwargs': {}}
        result = session.call(operation, timeout=config['timeout'],
            observed_preconditions=('checkpoint_valid', 'motion_source_validated'))
        report = {'status': 'recovery_required', 'reason_code': 'MOTION_IMPORT_UNSETTLED',
            'checkpoint': checkpoint, 'result': result, 'loaded_verified': False,
            'animation_complete': False, 'effect_state': result.get('effect_state', 'unknown'),
            'source_sha256': motion.source_sha256, 'automatic_replay_allowed': False,
            'native_started': result.get('native_started'), 'frame_observations': []}
        if not settled_result(result):
            return report
        if returned(result) is not True:
            report['reason_code'] = 'MOTION_IMPORT_NOT_ACCEPTED'
            return report
        # Import changes document generation even when loaded clip identity cannot
        # be observed. Never reuse pre-import refs or infer a path from input FBX.
        report['native_import_accepted'] = True
        try:
            report['document_transition'] = session.record_document_transition('import_confirmed')
            report.update(status='unverified', reason_code='LOADED_MOTION_SEMANTIC_OBSERVER_UNAVAILABLE')
            motion.validate_file()
            snapshot = session.inspect()
            for function in FRAMES:
                op = {'kind': 'api', 'capability_id': 'api.utility_api.' + function,
                      'module': 'utility_api', 'function': function, 'workflow': None,
                      'args': [], 'kwargs': {}}
                if op['capability_id'] not in session.bridge.bindings:
                    continue
                receipt = call_with_frame_observation(session, op, timeout=config['timeout'])
                report['frame_observations'].append({'function': function, 'receipt': receipt,
                                                     'value': returned(receipt)})
            snapshot = session.inspect()
            observed = observer(session, snapshot, result)
            if (not isinstance(observed, LoadedMotionObservation) or observed.source is not session
                    or observed.snapshot_sha256 != snapshot_hash(snapshot.value)
                    or observed.import_request_id != result['request_id']
                    or observed.motion_sha256 != motion.source_sha256
                    or observed.rest_pose_sha256 != motion.rest_pose_sha256
                    or not all(type(v) is str and v for v in
                               (observed.clip_identity, observed.skeleton_identity, observed.evidence_id))):
                raise ValueError('LOADED_MOTION_OBSERVATION_MISMATCH')
            report.update(status='imported', reason_code=None, loaded_verified=True,
                          clip_identity=observed.clip_identity, skeleton_identity=observed.skeleton_identity,
                          evidence_id=observed.evidence_id)
            if observed.observation is not None:
                report['observation'] = observed.observation
        except (ValueError, OSError, KeyError, TypeError) as error:
            report.update(status='recovery_required' if 'document_transition' not in report else 'unverified',
                          reason_code='MOTION_IMPORT_READBACK_FAILED',
                          error=str(error), error_type=type(error).__name__)
        return report
