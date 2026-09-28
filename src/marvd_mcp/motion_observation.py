"""P03: decide whether the host really loaded the source motion, from its own measurements.

The observation runs inside a real motion-load job: it reads the frame range the host reports,
walks three sampled frames (declared scene_write), exports the host's own pose at each frame, and
compares those exports with the source through one pinned reader. A mismatch, a static range or an
export that cannot be read is a measured refusal - never a loaded_verified claim.
"""
from pathlib import Path
import json

from .atomic import sha256_file
from .fabric_checkpoint import returned

MOTION_OBSERVER = 'motion_loaded_v1'
#: Required before any side effect; resolve_motion_observer refuses a run without them.
REQUIRED_BINDINGS = (
    'api.import_api.ImportFBXW',
    'api.utility_api.GetStartAnimationFrame',
    'api.utility_api.GetEndAnimationFrame',
    'api.utility_api.GetCurrentAnimationFrame',
    'api.utility_api.GetAnimationLayerFrameRange',
    'api.utility_api.MoveAnimationFrame',
    'api.utility_api.RunAnimationRecording',
    'api.utility_api.SetCurrentAnimationFrame',
    'api.export_api.ExportFBXW',
)
FRAME_TOLERANCE = 1e-6
#: The documented frame move that advances the animation, as opposed to the plain timeline
#: setter. Measured 2026-09-28: with SetCurrentAnimationFrame the host reported each frame as
#: current and exported one identical pose for every frame (0/50/100 and 1/13/25), so the
#: sampling uses the animation move and records both, letting a run show which one moved the pose.
FRAME_MOVE_FUNCTION = 'MoveAnimationFrame'
FRAME_SET_FUNCTION = 'SetCurrentAnimationFrame'
# The host's own copy of what it loaded is an avatar pose, so the export that carries it is the
# reviewed avatar export profile the motion load declares, not the garment FBX profile the
# document exports use.
EXPORT_OPTIONS_PROFILE = ('animation', 'motion_load')
#: The declarations each binding requires of its caller (the same reviewed labels the dimension
#: and fabric-checkpoint journeys declare for the same owned-fixture scope).
FRAME_SET_PRECONDITIONS = ('owned_fixture_checkpoint',)
EXPORT_PRECONDITIONS = ('calibration_options_explicit', 'fresh_output_approved')


def _operation(module, function, args=()):
    return {'kind': 'api', 'capability_id': 'api.%s.%s' % (module, function), 'module': module,
            'function': function, 'workflow': None, 'args': list(args), 'kwargs': {}}


def _job_motion(session):
    """The motion source this job declared, read from the broker's own job record."""
    from .broker.store import JobStore

    context = getattr(session.bridge, 'job_context', None) or {}
    job_id = context.get('job_id')
    if not job_id:
        raise ValueError('MOTION_OBSERVE_JOB_REQUIRED')
    row = JobStore(Path(session.bridge.verify_authority_root())).status(str(job_id))
    payload = ((row or {}).get('request') or {}).get('payload') or {}
    motion = payload.get('motion') or {}
    if motion.get('authorized_local_source') is not True:
        raise ValueError('MOTION_OBSERVE_AUTHORIZED_SOURCE_REQUIRED')
    for key in ('path', 'source_sha256', 'rest_pose_sha256'):
        if not isinstance(motion.get(key), str) or not motion[key]:
            raise ValueError('MOTION_OBSERVE_SOURCE_UNOBSERVED')
    return motion


def _frame(session, function, *, timeout):
    from .animation_observation import call_with_frame_observation
    receipt = call_with_frame_observation(session, _operation('utility_api', function), timeout=timeout)
    value = returned(receipt)
    if type(value) not in (int, float):
        raise ValueError('MOTION_OBSERVE_FRAME_UNOBSERVED:' + function)
    return float(value)


def _layer_range(session, *, timeout):
    """The animation layer's own frame range when this runtime exposes one.

    Measured 2026-09-28 on the runtime this profile is pinned to: the getter answers with the
    documented invalid-value sentinel for an imported avatar motion, and the document range
    (0..100) is not the clip's range either, so the source clip's own sampled frames are what
    the comparison is aligned on. The layer answer is still read and recorded as evidence of
    what the host reports, never interpreted as a frame number when it is a tagged sentinel.
    """
    capability = 'api.utility_api.GetAnimationLayerFrameRange'
    if capability not in session.bridge.bindings:
        return None
    from .animation_observation import call_with_frame_observation
    receipt = call_with_frame_observation(
        session, _operation('utility_api', 'GetAnimationLayerFrameRange', [0]), timeout=timeout)
    value = returned(receipt)
    if (type(value) not in (list, tuple) or len(value) != 2
            or any(type(item) not in (int, float) for item in value)):
        return None
    start, end = float(value[0]), float(value[1])
    if not end > start:
        return None
    return {'layer': 0, 'frame_start': start, 'frame_end': end,
            'request_id': receipt.get('request_id')}


def _sampler(session, *, mode, evidence_root):
    from .artifacts.motion_source_sampler import MotionSourceSampler
    from .shared.protocol import sha256

    profiles = getattr(session.bridge, 'domain_profiles', None) or {}
    consumer = ((profiles.get('export') or {}).get('obj_export') or {}).get('consumer') or {}
    executable, digest = consumer.get('executable'), consumer.get('executable_sha256')
    if not isinstance(executable, str) or not isinstance(digest, str) or not digest:
        raise ValueError('MOTION_OBSERVE_CONSUMER_UNAVAILABLE')
    sha256(digest)
    if not Path(executable).is_file():
        raise ValueError('MOTION_OBSERVE_CONSUMER_EXECUTABLE_MISSING')
    return MotionSourceSampler(executable=executable, executable_sha256=digest,
                               sampler_id='motion-observation', evidence_root=evidence_root, mode=mode)


def _sample_frames(source_frames, *, document_start, document_end):
    """The frames the host is sampled at: the source clip's own sampled frames.

    The host exposes no clip-range getter for an imported avatar motion (measured 2026-09-28:
    the animation-list getter answers with the documented invalid sentinel and the document
    range is 0..100 while the clip occupies its own first frames), so the clip's own frame
    numbers are the phase authority. A source frame the document range does not contain is a
    measured refusal rather than a silently shifted sample.
    """
    samples = [int(round(float(frame))) for frame in (source_frames or [])]
    if len(samples) < 2 or len(set(samples)) < 2:
        raise ValueError('MOTION_OBSERVE_SOURCE_FRAMES_UNOBSERVED')
    outside = [frame for frame in samples if frame < document_start or frame > document_end]
    if outside:
        raise ValueError('MOTION_OBSERVE_SOURCE_FRAME_OUTSIDE_HOST_RANGE:'
                         + ','.join(map(str, outside)))
    return samples


def _record_animation(session, start, end, *, timeout):
    """Bake the loaded motion into an animation layer over the clip's own span.

    RunAnimationRecording is the reviewed recording entry point: its binding carries a same-call
    readback that an animation layer covers the requested span, so a settled receipt is native
    evidence that the host recorded over that span, and the layer ranges it read are kept here.
    The recording toggle is deliberately not used - measured 2026-09-22 on this build it has no
    readback at all, so calling it is an unknown-effect mutation that quarantines the writer.
    """
    receipt = session.call(
        _operation('utility_api', 'RunAnimationRecording', [float(start), float(end)]),
        timeout=timeout, observed_preconditions=FRAME_SET_PRECONDITIONS)
    settled = (receipt.get('transport_state') == 'responded' and receipt.get('api_outcome') == 'success'
               and receipt.get('postcondition_state') == 'passed'
               and receipt.get('effect_state') == 'applied')
    if not settled:
        raise ValueError('MOTION_OBSERVE_RECORDING_UNSETTLED:' + str(receipt.get('reason_code')))
    return {'requested_range': [float(start), float(end)], 'receipt': receipt,
            'layer_after_recording': _layer_range(session, timeout=timeout),
            'evidence': 'RunAnimationRecording same-call animation layer range readback'}


def export_profile(session):
    """The reviewed avatar export profile this motion load declares, or a refusal."""
    profiles = getattr(session.bridge, 'domain_profiles', None) or {}
    entry = ((profiles.get(EXPORT_OPTIONS_PROFILE[0]) or {}).get(EXPORT_OPTIONS_PROFILE[1]) or {})
    entry = entry.get('export_profile')
    if (not isinstance(entry, dict) or not isinstance(entry.get('profile'), dict)
            or not isinstance(entry.get('binding'), dict)
            or entry['profile'].get('options', {}).get('bExportAvatar') is not True
            or entry['profile'].get('options', {}).get('bExportGarment') is not False):
        raise ValueError('MOTION_OBSERVE_AVATAR_EXPORT_PROFILE_UNOBSERVED')
    return entry


def _export_operation(session, target):
    """One avatar export operation built exactly like the export journeys build theirs.

    The native DTO envelope is compiled from the sealed profile by the same reviewed compiler
    the export runner uses; an option set that is incomplete against the runtime contract, or a
    target outside this format, is refused there instead of being hand-assembled here.
    """
    from .adapters.export import compile_export_options, export_operation
    from .presets.export_profiles import ReviewedExportBinding, profile_from_mapping

    entry = export_profile(session)
    profile = profile_from_mapping(entry['profile'])
    values = dict(entry['binding'])
    for key in ('inactive_fields', 'unavailable_fields'):
        values[key] = frozenset(values.get(key, []))
    binding = ReviewedExportBinding(**values)
    options = compile_export_options(profile, binding,
                                     runtime_fingerprint=values['runtime_fingerprint'])
    return export_operation(profile, Path(target), options)


def export_alembic_evidence(session, directory, *, document_start, document_end, timeout):
    """Ask the host for frame samples in the one animation-carrying format it exports.

    Alembic is the format that carries animation rather than one static pose, so it is the
    surface that can still answer "is there a loaded motion at all". The export is recorded as
    evidence beside the poses (receipt axes, file hash, size) and read by the pinned reader
    afterwards; it is deliberately not a success gate, because a format that turns out to write
    one frame must not be read as motion.
    """
    from .adapters.export import compile_export_options, export_operation
    from .presets.export_profiles import ReviewedExportBinding, profile_from_mapping

    profiles = getattr(session.bridge, 'domain_profiles', None) or {}
    entry = ((profiles.get(EXPORT_OPTIONS_PROFILE[0]) or {}).get(EXPORT_OPTIONS_PROFILE[1]) or {})
    entry = entry.get('alembic_export_profile')
    if (not isinstance(entry, dict) or not isinstance(entry.get('profile'), dict)
            or not isinstance(entry.get('binding'), dict)):
        return None
    profile = profile_from_mapping(entry['profile'])
    values = dict(entry['binding'])
    for key in ('inactive_fields', 'unavailable_fields'):
        values[key] = frozenset(values.get(key, []))
    options = compile_export_options(profile, ReviewedExportBinding(**values),
                                     runtime_fingerprint=values['runtime_fingerprint'])
    target = Path(directory) / 'motion.abc'
    if target.exists():
        raise ValueError('MOTION_OBSERVE_ALEMBIC_TARGET_EXISTS')
    receipt = session.call(export_operation(profile, target, options), timeout=timeout,
                           observed_preconditions=EXPORT_PRECONDITIONS)
    evidence = {'target': str(target), 'exists': target.is_file(),
                'sha256': sha256_file(target) if target.is_file() else None,
                'size': target.stat().st_size if target.is_file() else None,
                'transport_state': receipt.get('transport_state'),
                'api_outcome': receipt.get('api_outcome'),
                'postcondition_state': receipt.get('postcondition_state'),
                'effect_state': receipt.get('effect_state'),
                'reason_code': receipt.get('reason_code'), 'request_id': receipt.get('request_id'),
                'document_frame_range': [document_start, document_end]}
    (Path(directory) / 'alembic-export.json').write_text(
        json.dumps(evidence, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    return evidence


def observe_loaded_motion(session, snapshot, result):
    """Semantic observation of the motion this job imported (see module docstring)."""
    from .animation_motion import LoadedMotionObservation
    from .atomic import sha256_file
    from .motion_comparison import compare_motion, semantic_identity
    from .scene.snapshots import snapshot_hash
    from .shared.codec import digest

    motion = _job_motion(session)
    request_id = str(result.get('request_id') or '')
    if not request_id:
        raise ValueError('MOTION_OBSERVE_IMPORT_REQUEST_REQUIRED')
    source = Path(motion['path']).resolve()
    if not source.is_file():
        raise ValueError('MOTION_OBSERVE_SOURCE_MISSING')
    if sha256_file(source) != motion['source_sha256']:
        raise ValueError('MOTION_OBSERVE_SOURCE_CHANGED')
    timeout = float((session.bridge.bindings.get('api.import_api.ImportFBXW') or {}).get('timeout') or 120)
    layer = _layer_range(session, timeout=timeout)
    document_start = _frame(session, 'GetStartAnimationFrame', timeout=timeout)
    document_end = _frame(session, 'GetEndAnimationFrame', timeout=timeout)
    original = _frame(session, 'GetCurrentAnimationFrame', timeout=timeout)
    if not document_end > document_start:
        raise ValueError('MOTION_OBSERVE_RANGE_TOO_SHORT')
    source_sampler = _sampler(session, mode='clip', evidence_root=Path(session.bridge.output_roots[0])
                              / 'motion-observation' / request_id / 'source-read')
    measured_source = source_sampler(str(source), {})
    if measured_source.get('state') != 'passed':
        raise ValueError('MOTION_OBSERVE_SOURCE_READ_FAILED:' + str(measured_source.get('reason_code')))
    source_frames = ((measured_source['measurements'].get('timebase') or {}).get('sample_frames')
                     or [])
    samples = _sample_frames(source_frames, document_start=document_start,
                             document_end=document_end)
    range_source = 'source_clip_frames'
    output_root = Path(session.bridge.output_roots[0])
    directory = output_root / 'motion-observation' / request_id
    directory.mkdir(parents=True, exist_ok=True)
    # The animation-carrying export is measured before the recording attempt: a recording that
    # produces no layer would otherwise take this measurement with it.
    alembic = export_alembic_evidence(session, directory, document_start=document_start,
                                     document_end=document_end, timeout=timeout)
    # The host exposes no clip-range getter, so the reviewed recording entry point is what turns
    # the loaded motion into a host-side artifact with its own native range readback.
    recorded = _record_animation(session, samples[0], samples[-1], timeout=timeout)
    exports, receipts = [], []
    for frame in samples:
        moved = session.call(_operation('utility_api', FRAME_MOVE_FUNCTION, [float(frame)]),
                             timeout=timeout, observed_preconditions=FRAME_SET_PRECONDITIONS)
        receipts.append(moved)
        if moved.get('transport_state') != 'responded':
            raise ValueError('MOTION_OBSERVE_FRAME_MOVE_UNSETTLED:' + str(frame))
        target = directory / ('pose-%d.fbx' % frame)
        if target.exists():
            raise ValueError('MOTION_OBSERVE_EXPORT_TARGET_EXISTS')
        exported = session.call(_export_operation(session, target), timeout=timeout,
                                observed_preconditions=EXPORT_PRECONDITIONS)
        receipts.append(exported)
        if exported.get('transport_state') != 'responded' or not target.is_file():
            raise ValueError('MOTION_OBSERVE_EXPORT_UNSETTLED:' + str(frame))
        exports.append({'frame': frame, 'path': str(target), 'sha256': sha256_file(target)})
    restored = session.call(_operation('utility_api', FRAME_SET_FUNCTION, [float(original)]),
                            timeout=timeout, observed_preconditions=FRAME_SET_PRECONDITIONS)
    receipts.append(restored)
    observed_back = _frame(session, 'GetCurrentAnimationFrame', timeout=timeout)
    frame_restore = {'original': original, 'restored': observed_back,
                     'verified': abs(observed_back - original) <= FRAME_TOLERANCE}
    if frame_restore['verified'] is not True:
        raise ValueError('MOTION_OBSERVE_FRAME_RESTORE_UNVERIFIED')
    pose_sampler = _sampler(session, mode='pose', evidence_root=directory / 'host-read')
    pose_reads = []
    for row in exports:
        read = pose_sampler(row['path'], {})
        if read.get('state') != 'passed':
            raise ValueError('MOTION_OBSERVE_HOST_POSE_READ_FAILED:' + str(read.get('reason_code')))
        pose_reads.append(read['measurements'])
    first = pose_reads[0]
    pose_signatures = [digest([pose['matrix'] for pose in read['pose_samples'][0]['poses']])
                       for read in pose_reads]
    if len(set(pose_signatures)) < 2:
        # Measured 2026-09-28 on this runtime: MD's ExportFBXW writes one avatar pose no matter
        # which animation frame the session reports as current (six exports at frames
        # 0/50/100/1/13/25 carried one identical pose signature while the getter confirmed each
        # move). A host that exports a frame-independent pose cannot witness a loaded motion
        # through this path, so the observation refuses instead of comparing one pose with three.
        raise ValueError('MOTION_OBSERVE_HOST_POSE_FRAME_INDEPENDENT')
    combined = {'source_sha256': digest([row['sha256'] for row in exports]), 'mode': 'pose',
                'blender_version': first['blender_version'], 'action': first.get('action'),
                'skeleton': first['skeleton'],
                'pose_samples': [sample for read in pose_reads for sample in read['pose_samples']],
                'timebase': {'sample_frames': [row['frame'] for row in exports],
                             'frame_start': samples[0], 'frame_end': samples[-1],
                             'timecode_origin': 'source_clip_frame_numbers'}}
    combined['samples'] = combined['pose_samples']
    comparison = compare_motion(measured_source['measurements'], combined)
    # The comparison is written beside the sampler responses: a refusal has to be readable as
    # measurements (deltas, bone names, ranges), not only as a reason code.
    (directory / 'comparison.json').write_text(
        json.dumps({'comparison': comparison, 'host_timebase': combined['timebase'],
                    'exports': exports,
                    'frame_range': {'source': range_source, 'sample_frames': samples,
                                    'document': {'frame_start': document_start,
                                                 'frame_end': document_end},
                                    'animation_layer': layer}},
                   ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    if comparison.get('matches') is not True:
        raise ValueError('MOTION_OBSERVE_COMPARISON_FAILED:' + str(comparison.get('reason_code')))
    identity = semantic_identity(measured_source['measurements'], combined, comparison)
    evidence_id = digest({'request_id': request_id, 'exports': exports,
                          'comparison': comparison, 'clip_identity': identity['clip_identity']})
    observation = {'identity_kind': identity['identity_kind'],
                  'provenance': {'source_path': str(source), 'source_sha256': motion['source_sha256'],
                                 'rest_pose_sha256': motion['rest_pose_sha256'],
                                  'rest_pose_source': 'declared_input',
                                  'import_request_id': request_id},
                   'timebase': {'host': {'document_frame_start': document_start,
                                         'document_frame_end': document_end,
                                         'sample_frames': combined['timebase']['sample_frames']},
                                'source': measured_source['measurements'].get('timebase')},
                   'frame_range': {'source': range_source, 'sample_frames': samples,
                                  'document': {'frame_start': document_start,
                                               'frame_end': document_end},
                                  'animation_layer': layer},
                  'recording': {'requested_range': recorded['requested_range'],
                                'layer_after_recording': recorded['layer_after_recording'],
                                'request_id': recorded['receipt'].get('request_id'),
                                'evidence': recorded['evidence'],
                                'observation': ((recorded['receipt'].get('operation_result') or {})
                                                .get('result'))},
                  'alembic_export': alembic,
                   'comparison': comparison,
                   'frame_restore': frame_restore,
                   'evidence': {'exports': exports, 'source_read': measured_source.get('response_path'),
                                'host_reads': [read.get('response_path') for read in pose_reads],
                                'receipt_request_ids': [row.get('request_id') for row in receipts if isinstance(row, dict)]}}
    return LoadedMotionObservation(source=session, snapshot_sha256=snapshot_hash(snapshot.value),
        import_request_id=request_id, motion_sha256=motion['source_sha256'],
        rest_pose_sha256=motion['rest_pose_sha256'], clip_identity=identity['clip_identity'],
        skeleton_identity=identity['skeleton_identity'], evidence_id=evidence_id,
        observation=observation)


observe_loaded_motion.required_bindings = REQUIRED_BINDINGS
