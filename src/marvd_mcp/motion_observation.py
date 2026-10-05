"""P03: decide whether the host really loaded the source motion, from its own measurements.

The observation runs inside a real motion-load job: it reads the frame range the host reports,
walks three sampled frames (declared scene_write), exports the host's own pose at each frame, and
compares those exports with the source through one pinned reader. A mismatch, a static range or an
export that cannot be read is a measured refusal - never a loaded_verified claim.
"""

import json
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
from pathlib import Path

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
_EXECUTING_DOMAIN = ContextVar('marvd_motion_executing_domain', default=None)


def bind_motion_domain_factory(factory, domain):
    """Attach execution context only at the trusted installed-factory boundary.

    This is not authority and never enters tool JSON or the broker grant. It
    identifies which declared lifecycle stage is actually calling the observer.
    """
    if domain not in {'animation', 'simulation'}:
        raise ValueError('MOTION_OBSERVE_DOMAIN_CONTEXT_INVALID')

    @wraps(factory)
    def bound_factory(session, profile_id):
        handler = factory(session, profile_id)

        @wraps(handler)
        def execute(payload, *, cancel=lambda: False):
            job = getattr(session.bridge, 'job_context', None) or {}
            declared = deepcopy(payload)
            token = _EXECUTING_DOMAIN.set(
                {
                    'session': session,
                    'job_id': job.get('job_id'),
                    'domain': domain,
                    'profile_id': profile_id,
                    'payload': declared,
                }
            )
            try:
                return handler(payload, cancel=cancel)
            finally:
                _EXECUTING_DOMAIN.reset(token)

        return execute

    return bound_factory


def _declared_motion_domains(request):
    """Read only the exact wrapper shapes executed by FinalScenarioRunner."""
    if type(request) is not dict or type(request.get('payload')) is not dict:
        raise ValueError('MOTION_OBSERVE_JOB_PAYLOAD_INVALID')
    domain, profile, payload = request.get('domain'), request.get('profile_id'), request['payload']
    if domain in {'animation', 'simulation'}:
        return [(domain, profile, payload)]
    if domain != 'recipe':
        raise ValueError('MOTION_OBSERVE_JOB_DOMAIN_UNSUPPORTED')
    if profile in {'final.animation', 'final.simulation'}:
        stages = [
            (
                profile.split('.')[1],
                {
                    'profile_id': payload.get('profile_id'),
                    'payload': payload.get('payload'),
                },
            )
        ]
    elif profile == 'final.integrated':
        stages = [(name, payload[name]) for name in ('simulation', 'animation') if name in payload]
    else:
        raise ValueError('MOTION_OBSERVE_JOB_DOMAIN_UNSUPPORTED')
    result = []
    for name, stage in stages:
        if (
            type(stage) is not dict
            or set(stage) != {'profile_id', 'payload'}
            or type(stage['profile_id']) is not str
            or not stage['profile_id']
            or type(stage['payload']) is not dict
        ):
            raise ValueError('MOTION_OBSERVE_LIFECYCLE_STAGE_INVALID')
        result.append((name, stage['profile_id'], stage['payload']))
    return result


def _operation(module, function, args=()):
    return {
        'kind': 'api',
        'capability_id': f'api.{module}.{function}',
        'module': module,
        'function': function,
        'workflow': None,
        'args': list(args),
        'kwargs': {},
    }


def _job_motion(session):
    """Resolve the executing domain's source against the broker's own job record."""
    from .broker.store import JobStore
    from .shared.codec import canonical_bytes
    from .shared.protocol import sha256

    context = getattr(session.bridge, 'job_context', None) or {}
    job_id = context.get('job_id')
    if not job_id:
        raise ValueError('MOTION_OBSERVE_JOB_REQUIRED')
    row = JobStore(Path(session.bridge.verify_authority_root())).status(str(job_id))
    request = (row or {}).get('request') or {}
    if (row or {}).get('job_id') != str(job_id):
        raise ValueError('MOTION_OBSERVE_JOB_CONTEXT_MISMATCH')
    declared = _declared_motion_domains(request)
    executing = _EXECUTING_DOMAIN.get()
    if executing is not None:
        if executing['session'] is not session or executing['job_id'] != job_id:
            raise ValueError('MOTION_OBSERVE_EXECUTING_CONTEXT_MISMATCH')
        matches = [
            (domain, profile, payload)
            for domain, profile, payload in declared
            if domain == executing['domain']
            and profile == executing['profile_id']
            and canonical_bytes(payload) == canonical_bytes(executing['payload'])
        ]
        if len(matches) != 1:
            raise ValueError('MOTION_OBSERVE_EXECUTING_STAGE_NOT_DECLARED')
        domain, profile, payload = matches[0]
    else:
        # Direct legacy integrations and single-domain wrappers are unambiguous.
        # An integrated journey always needs the trusted executing-stage context,
        # even if two stages happen to name the same file or only one has motion.
        if request.get('domain') == 'recipe' and request.get('profile_id') == 'final.integrated':
            raise ValueError('MOTION_OBSERVE_EXECUTING_STAGE_REQUIRED')
        if len(declared) != 1:
            raise ValueError('MOTION_OBSERVE_SOURCE_AMBIGUOUS')
        domain, profile, payload = declared[0]
    if type(profile) is not str or not profile:
        raise ValueError('MOTION_OBSERVE_DOMAIN_PROFILE_REQUIRED')
    installed = session.bridge.domain_profiles.get(domain, {}).get(profile)
    if type(installed) is not dict:
        raise ValueError('MOTION_OBSERVE_DOMAIN_PROFILE_NOT_INSTALLED')
    motion = payload.get('motion')
    if 'motion' not in payload and domain == 'simulation':
        grant = context.get('policy_grant') or {}
        if (
            installed.get('motion_load_profile')
            and grant.get('mutation') is True
            and grant.get('fixture_ref')
        ):
            avatar = payload.get('avatar') or {}
            if type(avatar) is not dict:
                raise ValueError('MOTION_OBSERVE_SOURCE_UNOBSERVED')
            # Preserve the existing simulation rule: only the broker's real
            # owned-fixture mutation grant authorizes this declared avatar source.
            motion = {
                'path': avatar.get('path'),
                'source_sha256': avatar.get('source_sha256'),
                'rest_pose_sha256': avatar.get('pose_sha256'),
                'authorized_local_source': True,
            }
    if type(motion) is not dict or motion.get('authorized_local_source') is not True:
        raise ValueError('MOTION_OBSERVE_AUTHORIZED_SOURCE_REQUIRED')
    for key in ('path', 'source_sha256', 'rest_pose_sha256'):
        if not isinstance(motion.get(key), str) or not motion[key]:
            raise ValueError('MOTION_OBSERVE_SOURCE_UNOBSERVED')
    if not Path(motion['path']).is_absolute():
        raise ValueError('MOTION_OBSERVE_SOURCE_UNOBSERVED')
    sha256(motion['source_sha256'])
    sha256(motion['rest_pose_sha256'])
    return deepcopy(motion)


def preflight_motion_source(session, motion):
    """Resolve authority and match the actual import source without native calls."""
    from .adapters.animation import MotionSource

    declared = _job_motion(session)
    if (
        not isinstance(motion, MotionSource)
        or motion.authorized_local_source is not True
        or Path(declared['path']).resolve() != Path(motion.path).resolve()
        or declared['source_sha256'] != motion.source_sha256
        or declared['rest_pose_sha256'] != motion.rest_pose_sha256
    ):
        raise ValueError('MOTION_OBSERVE_IMPORT_SOURCE_MISMATCH')
    # Re-read the actual file against that same broker-declared digest before
    # checkpoint/import. The post-import observer retains its own hash checks.
    motion.validate_file()
    return declared


def _frame(session, function, *, timeout):
    from .animation_observation import call_with_frame_observation

    receipt = call_with_frame_observation(
        session, _operation('utility_api', function), timeout=timeout
    )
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
        session, _operation('utility_api', 'GetAnimationLayerFrameRange', [0]), timeout=timeout
    )
    value = returned(receipt)
    if (
        type(value) not in (list, tuple)
        or len(value) != 2
        or any(type(item) not in (int, float) for item in value)
    ):
        return None
    start, end = float(value[0]), float(value[1])
    if not end > start:
        return None
    return {
        'layer': 0,
        'frame_start': start,
        'frame_end': end,
        'request_id': receipt.get('request_id'),
    }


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
    return MotionSourceSampler(
        executable=executable,
        executable_sha256=digest,
        sampler_id='motion-observation',
        evidence_root=evidence_root,
        mode=mode,
    )


def host_timebase(session):
    """The host timeline rate the motion profile sealed from a positive-control measurement.

    This runtime exposes no frame-rate getter. A host rate is admitted only as a sealed profile
    value carrying the evidence of the control that measured it; nothing is assumed from the
    source file or from documentation.
    """
    # The resident Qt integration reads the host's actual FPS control and
    # timeline origin. A source clip's rate is never used as the host rate.
    if 'workflow.qt_animation_state' in getattr(session.bridge, 'bindings', {}):
        from .shared.codec import digest

        observed = session.read('qt_animation_state')
        numerator, denominator = observed.get('fps_numerator'), observed.get('fps_denominator')
        if (
            observed.get('available') is True
            and type(numerator) is int
            and numerator > 0
            and type(denominator) is int
            and denominator > 0
            and type(observed.get('start_frame')) is int
        ):
            return {
                'fps': numerator / denominator,
                'frame_start': observed['start_frame'],
                'evidence_id': 'native-qt-timebase:' + digest(observed),
                'source': 'in_process_md_qt_controls',
            }
    profiles = getattr(session.bridge, 'domain_profiles', None) or {}
    entry = (profiles.get(EXPORT_OPTIONS_PROFILE[0]) or {}).get(EXPORT_OPTIONS_PROFILE[1]) or {}
    value = entry.get('host_timebase')
    if (
        not isinstance(value, dict)
        or type(value.get('fps')) not in (int, float)
        or value['fps'] <= 0
        or type(value.get('frame_start')) not in (int, float)
        or not isinstance(value.get('evidence_id'), str)
        or not value['evidence_id']
    ):
        return None
    return {
        'fps': float(value['fps']),
        'frame_start': float(value['frame_start']),
        'evidence_id': value['evidence_id'],
    }


def _sample_frames(source_timebase, host, *, document_start, document_end):
    """Host frames at the same physical times as the source clip's own samples.

    Frame numbers are not times: source frame f is t=(f-source_start)/source_fps seconds into the
    clip, and the host frame for t is host_start + t*host_fps. Without a measured host rate there
    is no mapping, and equal frame numbers are never taken as equal times (a 24 fps source and a
    30 fps host differ at every frame but the first). A time outside the host document range is
    a measured refusal rather than a silently shifted sample.
    """
    source_timebase = source_timebase or {}
    frames = [float(frame) for frame in (source_timebase.get('sample_frames') or [])]
    if len(frames) < 2 or len(set(frames)) < 2:
        raise ValueError('MOTION_OBSERVE_SOURCE_FRAMES_UNOBSERVED')
    source_fps, source_start = source_timebase.get('fps'), source_timebase.get('frame_start')
    if (
        type(source_fps) not in (int, float)
        or source_fps <= 0
        or type(source_start) not in (int, float)
    ):
        raise ValueError('MOTION_OBSERVE_SOURCE_TIMEBASE_UNOBSERVED')
    if host is None:
        raise ValueError('MOTION_OBSERVE_HOST_TIMEBASE_UNOBSERVED')
    samples = []
    for frame in frames:
        seconds = (frame - float(source_start)) / float(source_fps)
        samples.append(
            {
                'source_frame': frame,
                'seconds': seconds,
                'host_frame': round(host['frame_start'] + seconds * host['fps'], 6),
            }
        )
    outside = [
        s['host_frame']
        for s in samples
        if s['host_frame'] < document_start or s['host_frame'] > document_end
    ]
    if outside:
        raise ValueError(
            'MOTION_OBSERVE_SOURCE_FRAME_OUTSIDE_HOST_RANGE:'
            + ','.join(f'{frame:g}' for frame in outside)
        )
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
        timeout=timeout,
        observed_preconditions=FRAME_SET_PRECONDITIONS,
    )
    settled = (
        receipt.get('transport_state') == 'responded'
        and receipt.get('api_outcome') == 'success'
        and receipt.get('postcondition_state') == 'passed'
        and receipt.get('effect_state') == 'applied'
    )
    if not settled:
        raise ValueError('MOTION_OBSERVE_RECORDING_UNSETTLED:' + str(receipt.get('reason_code')))
    return {
        'requested_range': [float(start), float(end)],
        'receipt': receipt,
        'layer_after_recording': _layer_range(session, timeout=timeout),
        'evidence': 'RunAnimationRecording same-call animation layer range readback',
    }


def export_profile(session):
    """The reviewed avatar export profile this motion load declares, or a refusal."""
    profiles = getattr(session.bridge, 'domain_profiles', None) or {}
    entry = (profiles.get(EXPORT_OPTIONS_PROFILE[0]) or {}).get(EXPORT_OPTIONS_PROFILE[1]) or {}
    entry = entry.get('export_profile')
    if (
        not isinstance(entry, dict)
        or not isinstance(entry.get('profile'), dict)
        or not isinstance(entry.get('binding'), dict)
        or entry['profile'].get('options', {}).get('bExportAvatar') is not True
        or entry['profile'].get('options', {}).get('bExportGarment') is not False
    ):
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
    options = compile_export_options(
        profile, binding, runtime_fingerprint=values['runtime_fingerprint']
    )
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
    entry = (profiles.get(EXPORT_OPTIONS_PROFILE[0]) or {}).get(EXPORT_OPTIONS_PROFILE[1]) or {}
    entry = entry.get('alembic_export_profile')
    if (
        not isinstance(entry, dict)
        or not isinstance(entry.get('profile'), dict)
        or not isinstance(entry.get('binding'), dict)
    ):
        return None
    profile = profile_from_mapping(entry['profile'])
    values = dict(entry['binding'])
    for key in ('inactive_fields', 'unavailable_fields'):
        values[key] = frozenset(values.get(key, []))
    options = compile_export_options(
        profile, ReviewedExportBinding(**values), runtime_fingerprint=values['runtime_fingerprint']
    )
    target = Path(directory) / 'motion.abc'
    if target.exists():
        raise ValueError('MOTION_OBSERVE_ALEMBIC_TARGET_EXISTS')
    receipt = session.call(
        export_operation(profile, target, options),
        timeout=timeout,
        observed_preconditions=EXPORT_PRECONDITIONS,
    )
    evidence = {
        'target': str(target),
        'exists': target.is_file(),
        'sha256': sha256_file(target) if target.is_file() else None,
        'size': target.stat().st_size if target.is_file() else None,
        'transport_state': receipt.get('transport_state'),
        'api_outcome': receipt.get('api_outcome'),
        'postcondition_state': receipt.get('postcondition_state'),
        'effect_state': receipt.get('effect_state'),
        'reason_code': receipt.get('reason_code'),
        'request_id': receipt.get('request_id'),
        'document_frame_range': [document_start, document_end],
    }
    (Path(directory) / 'alembic-export.json').write_text(
        json.dumps(evidence, ensure_ascii=False, indent=1, default=str), encoding='utf-8'
    )
    return evidence


def observe_loaded_motion(
    session, snapshot, result, *, source_measurement=None, source_scale_multiplier=1.0
):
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
    timeout = float(
        (session.bridge.bindings.get('api.import_api.ImportFBXW') or {}).get('timeout') or 120
    )
    layer = _layer_range(session, timeout=timeout)
    document_start = _frame(session, 'GetStartAnimationFrame', timeout=timeout)
    document_end = _frame(session, 'GetEndAnimationFrame', timeout=timeout)
    original = _frame(session, 'GetCurrentAnimationFrame', timeout=timeout)
    if not document_end > document_start:
        raise ValueError('MOTION_OBSERVE_RANGE_TOO_SHORT')
    source_sampler = _sampler(
        session,
        mode='clip',
        evidence_root=Path(session.bridge.output_roots[0])
        / 'motion-observation'
        / request_id
        / 'source-read',
    )
    measured_source = (
        source_measurement if source_measurement is not None else source_sampler(str(source), {})
    )
    if measured_source.get('state') != 'passed':
        raise ValueError(
            'MOTION_OBSERVE_SOURCE_READ_FAILED:' + str(measured_source.get('reason_code'))
        )
    if (measured_source.get('measurements') or {}).get('source_sha256') != motion['source_sha256']:
        raise ValueError('MOTION_OBSERVE_SOURCE_CHANGED')
    host = host_timebase(session)
    # Playback controls can retain a short prior range after a long FBX import.
    # The native imported layer provides its own bounds and origin; do not
    # mistake a playback window for the available clip or invent a new range.
    sampling_start, sampling_end = document_start, document_end
    if layer is not None:
        sampling_start, sampling_end = layer['frame_start'], layer['frame_end']
        if host is not None:
            host = {
                **host,
                'frame_start': sampling_start,
                'evidence_id': 'native-layer-timebase:' + digest({'fps': host, 'layer': layer}),
                'origin_request_id': layer['request_id'],
            }
    samples = _sample_frames(
        measured_source['measurements'].get('timebase'),
        host,
        document_start=sampling_start,
        document_end=sampling_end,
    )
    range_source = 'source_clip_seconds_mapped_to_host_frames'
    host_frames = [sample['host_frame'] for sample in samples]
    output_root = Path(session.bridge.output_roots[0])
    directory = output_root / 'motion-observation' / request_id
    directory.mkdir(parents=True, exist_ok=True)
    # The animation-carrying export is measured before the recording attempt: a recording that
    # produces no layer would otherwise take this measurement with it.
    alembic = export_alembic_evidence(
        session,
        directory,
        document_start=document_start,
        document_end=document_end,
        timeout=timeout,
    )
    # Imported avatar poses establish motion identity before garment recording.
    # Recording belongs to AnimationRunner after bind_loaded_motion/prepare;
    # an identity observation must not silently bake or repeat a cloth cache.
    exports, receipts = [], []
    for frame in host_frames:
        moved = session.call(
            _operation('utility_api', FRAME_MOVE_FUNCTION, [float(frame)]),
            timeout=timeout,
            observed_preconditions=FRAME_SET_PRECONDITIONS,
        )
        receipts.append(moved)
        if moved.get('transport_state') != 'responded':
            raise ValueError('MOTION_OBSERVE_FRAME_MOVE_UNSETTLED:' + str(frame))
        if (
            abs(_frame(session, 'GetCurrentAnimationFrame', timeout=timeout) - frame)
            > FRAME_TOLERANCE
        ):
            raise ValueError('MOTION_OBSERVE_FRAME_MOVE_READBACK_MISMATCH:' + str(frame))
        target = directory / ('pose-{}.fbx'.format((f'{frame:g}').replace('.', '_')))
        if target.exists():
            raise ValueError('MOTION_OBSERVE_EXPORT_TARGET_EXISTS')
        exported = session.call(
            _export_operation(session, target),
            timeout=timeout,
            observed_preconditions=EXPORT_PRECONDITIONS,
        )
        receipts.append(exported)
        if exported.get('transport_state') != 'responded' or not target.is_file():
            raise ValueError('MOTION_OBSERVE_EXPORT_UNSETTLED:' + str(frame))
        exports.append({'frame': frame, 'path': str(target), 'sha256': sha256_file(target)})
    restored = session.call(
        _operation('utility_api', FRAME_MOVE_FUNCTION, [float(original)]),
        timeout=timeout,
        observed_preconditions=FRAME_SET_PRECONDITIONS,
    )
    receipts.append(restored)
    observed_back = _frame(session, 'GetCurrentAnimationFrame', timeout=timeout)
    frame_restore = {
        'original': original,
        'restored': observed_back,
        'operation': FRAME_MOVE_FUNCTION,
        'verified': abs(observed_back - original) <= FRAME_TOLERANCE,
    }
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
    pose_signatures = [
        digest([pose['matrix'] for pose in read['pose_samples'][0]['poses']]) for read in pose_reads
    ]
    if len(set(pose_signatures)) < 2:
        # Measured 2026-09-28 on this runtime: MD's ExportFBXW writes one avatar pose no matter
        # which animation frame the session reports as current (six exports at frames
        # 0/50/100/1/13/25 carried one identical pose signature while the getter confirmed each
        # move). A host that exports a frame-independent pose cannot witness a loaded motion
        # through this path, so the observation refuses instead of comparing one pose with three.
        raise ValueError('MOTION_OBSERVE_HOST_POSE_FRAME_INDEPENDENT')
    combined = {
        'source_sha256': digest([row['sha256'] for row in exports]),
        'mode': 'pose',
        'blender_version': first['blender_version'],
        'action': first.get('action'),
        'skeleton': first['skeleton'],
        'pose_samples': [sample for read in pose_reads for sample in read['pose_samples']],
        'timebase': {
            'sample_frames': [row['frame'] for row in exports],
            'frame_start': host_frames[0],
            'frame_end': host_frames[-1],
            'sample_seconds': [sample['seconds'] for sample in samples],
            'fps': host['fps'],
            'host_timebase_evidence': host['evidence_id'],
            'timecode_origin': 'host_frames_at_source_sample_seconds',
        },
    }
    combined['samples'] = combined['pose_samples']
    comparison = compare_motion(measured_source['measurements'], combined)
    # Skeleton comparison deliberately fits local coordinate units. Separately
    # check the physical unit class using the same existing area calibration on
    # actual consumer-world geometry, so a ten-times-small avatar cannot pass as
    # a correctly scaled external-motion target.
    from .settling_observation import identify_unit

    source_world = measured_source['measurements'].get('world_geometry') or {}
    host_world = first.get('world_geometry') or {}
    source_area = source_world.get('surface_area_m2')
    expected_area = (
        source_area * source_scale_multiplier**2 * 1_000_000
        if type(source_area) in (float, int)
        else None
    )
    unit_observation = identify_unit(host_world.get('surface_area_m2'), expected_area)
    comparison['world_unit_observation'] = unit_observation
    comparison['world_unit_class_verified'] = unit_observation['unit'] == 'm'
    comparison['world_geometry'] = {
        'source': source_world,
        'native_export': host_world,
        'requested_scale_multiplier': source_scale_multiplier,
        'scope': 'meter unit class, not world vertex correspondence',
    }
    if source_measurement is not None and not comparison['world_unit_class_verified']:
        comparison.update(matches=False, reason_code='MOTION_IMPORTED_WORLD_UNIT_MISMATCH')
    # The comparison is written beside the sampler responses: a refusal has to be readable as
    # measurements (deltas, bone names, ranges), not only as a reason code.
    (directory / 'comparison.json').write_text(
        json.dumps(
            {
                'comparison': comparison,
                'host_timebase': combined['timebase'],
                'exports': exports,
                'frame_range': {
                    'source': range_source,
                    'sample_frames': samples,
                    'document': {'frame_start': document_start, 'frame_end': document_end},
                    'animation_layer': layer,
                },
            },
            ensure_ascii=False,
            indent=1,
            default=str,
        ),
        encoding='utf-8',
    )
    if comparison.get('matches') is not True:
        raise ValueError('MOTION_OBSERVE_COMPARISON_FAILED:' + str(comparison.get('reason_code')))
    identity = semantic_identity(measured_source['measurements'], combined, comparison)
    evidence_id = digest(
        {
            'request_id': request_id,
            'exports': exports,
            'comparison': comparison,
            'clip_identity': identity['clip_identity'],
        }
    )
    observation = {
        'identity_kind': identity['identity_kind'],
        'provenance': {
            'source_path': str(source),
            'source_sha256': motion['source_sha256'],
            'source_file_unit_cm': measured_source['measurements'].get('file_unit_cm'),
            'rest_pose_sha256': motion['rest_pose_sha256'],
            'rest_pose_source': (
                'native_matched_motion_source_bind_pose'
                if motion['rest_pose_sha256'] == motion['source_sha256']
                else 'declared_input'
            ),
            'import_request_id': request_id,
        },
        'timebase': {
            'host': {
                'document_frame_start': document_start,
                'document_frame_end': document_end,
                'sample_frames': combined['timebase']['sample_frames'],
            },
            'source': measured_source['measurements'].get('timebase'),
        },
        'frame_range': {
            'source': range_source,
            'sample_frames': samples,
            'document': {'frame_start': document_start, 'frame_end': document_end},
            'animation_layer': layer,
        },
        'recording': {
            'attempted': False,
            'scope': 'loaded avatar pose observation before garment recording',
        },
        'alembic_export': alembic,
        'comparison': comparison,
        'frame_restore': frame_restore,
        'evidence': {
            'exports': exports,
            'source_read': measured_source.get('response_path'),
            'host_reads': [read.get('response_path') for read in pose_reads],
            'receipt_request_ids': [
                row.get('request_id') for row in receipts if isinstance(row, dict)
            ],
        },
    }
    return LoadedMotionObservation(
        source=session,
        snapshot_sha256=snapshot_hash(snapshot.value),
        import_request_id=request_id,
        motion_sha256=motion['source_sha256'],
        rest_pose_sha256=motion['rest_pose_sha256'],
        clip_identity=identity['clip_identity'],
        skeleton_identity=identity['skeleton_identity'],
        evidence_id=evidence_id,
        observation=observation,
    )


observe_loaded_motion.required_bindings = REQUIRED_BINDINGS
observe_loaded_motion.accepts_source_measurement = True
observe_loaded_motion.preflight_source = preflight_motion_source


STANDARD_RATES = (23.976, 24.0, 25.0, 29.97, 30.0, 48.0, 50.0, 59.94, 60.0, 120.0)


def seal_host_timebase(export_evidence, reader_result):
    """Derive the host timeline rate from a positive-control Alembic export (R02).

    ``export_evidence`` is what export_alembic_evidence recorded (the native document frame range
    the host was asked to write); ``reader_result`` is the pinned Blender reader's measurement of
    that same file. Blender maps the archive's time span onto its own scene rate and rounds the
    imported range to whole frames, so the host rate is the host frame span divided by the
    archive's time span, known only to within that +/-1 frame rounding. A rate is sealed only
    when exactly one standard rate lies inside that bound; otherwise nothing is assumed.
    """
    if (
        not isinstance(export_evidence, dict)
        or not isinstance(reader_result, dict)
        or reader_result.get('state') != 'passed'
        or not reader_result.get('evidence_id')
    ):
        raise ValueError('HOST_TIMEBASE_CONTROL_UNPASSED')
    target = Path(str(export_evidence.get('target') or ''))
    if (
        not export_evidence.get('sha256')
        or reader_result.get('source_sha256') != export_evidence['sha256']
        or not target.is_file()
        or sha256_file(target) != export_evidence['sha256']
    ):
        raise ValueError('HOST_TIMEBASE_CONTROL_SCOPE_MISMATCH')
    document_start, document_end = export_evidence.get('document_frame_range') or (None, None)
    measured = reader_result.get('measurements') or {}
    blender_fps, start, end = (
        measured.get('fps'),
        measured.get('frame_start'),
        measured.get('frame_end'),
    )
    if (
        type(document_start) not in (int, float)
        or type(document_end) not in (int, float)
        or type(blender_fps) not in (int, float)
        or type(start) is not int
        or type(end) is not int
    ):
        raise ValueError('HOST_TIMEBASE_CONTROL_INCOMPLETE')
    host_span, archive_span = float(document_end - document_start), end - start
    if host_span <= 0 or archive_span < 2 or blender_fps <= 0:
        raise ValueError('HOST_TIMEBASE_CONTROL_RANGE_TOO_SHORT')
    low = host_span * blender_fps / (archive_span + 1)
    high = host_span * blender_fps / (archive_span - 1)
    candidates = [rate for rate in STANDARD_RATES if low <= rate <= high]
    if len(candidates) != 1:
        raise ValueError('HOST_TIMEBASE_AMBIGUOUS' if candidates else 'HOST_TIMEBASE_NONSTANDARD')
    return {
        'fps': candidates[0],
        'frame_start': float(document_start),
        'evidence_id': str(reader_result.get('evidence_id')),
        'derivation': {
            'host_frame_span': host_span,
            'archive_frame_span': archive_span,
            'reader_fps': float(blender_fps),
            'bound': [low, high],
            'source_sha256': export_evidence['sha256'],
        },
    }
