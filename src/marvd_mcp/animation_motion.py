"""Checkpoint-owned FBX import; native acceptance is separate from loaded motion identity."""

import math
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from .adapters.animation import MotionSource
from .adapters.simulation import settled_result
from .alembic_import_profile import OPTION_TYPE as ALEMBIC_OPTION_TYPE
from .alembic_import_profile import SIGNATURE as ALEMBIC_SIGNATURE
from .alembic_import_profile import alembic_import_binding
from .animation_observation import call_with_frame_observation
from .contracts import runtime_fingerprint
from .fabric_checkpoint import returned
from .scene.snapshots import snapshot_hash
from .shared.codec import digest

CAPABILITY = 'api.import_api.ImportFBXW'
ALEMBIC_CAPABILITY = 'api.import_api.ImportAlembic'
SIGNATURE = 'ImportFBXW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool'
#: The reviewed source formats and the import each one goes through. Measured 2026-09-29: the FBX
#: import loads the mesh and rig but leaves no animation anywhere observable, so the
#: animation-carrying Alembic import is bound as a second, explicitly declared route.
FUNCTIONS = {'.fbx': 'ImportFBXW', '.abc': 'ImportAlembic'}
AVATAR_CAPABILITY = 'api.export_api.GetAvatarCount'
FRAMES = (
    'GetStartAnimationFrame',
    'GetEndAnimationFrame',
    'GetCurrentAnimationFrame',
    'GetTotalEndAnimationFrame',
)
#: The semantic observer this profile requires. Until a run registers it, the workflow
#: refuses before any side effect instead of reporting an unverified import.
MOTION_OBSERVER = 'motion_loaded_v1'


def motion_load_profile(
    runtime, *, profile_id, motion_observer=MOTION_OBSERVER, export_profile=None, live_schema=False
):
    # This existing parser pins every DTO field/type/value to the observed ABI.
    # Its avatar postcondition is deliberately not reused for an FBX import.
    from .avatar_import_profile import avatar_import_binding

    schema, options = avatar_import_binding(
        runtime, profile_id=profile_id, live_motion_schema=live_schema
    )
    joint_field = 'bCreateAvatarJointAnimation'
    import_fields = schema['option_fields'].get('ImportExportOption', {})
    if import_fields.get(joint_field) == 'bool':
        if any(import_fields.get(name) != 'bool' for name in ('bAdd', 'bMoveGarment')):
            raise ValueError('MOTION_IMPORT_OPTION_SCHEMA_CHANGED')
        # Only this freshly observed native field enables skeletal motion.
        # Cloth-cache export flags and the unavailable bExportAnimation do not.
        options['fields'][joint_field] = True
        options['fields']['bAdd'] = True
        options['fields']['bMoveGarment'] = False
        if import_fields.get('bAddArrangementPoints') == 'bool':
            # Preserve the garment's prepared world placement. Generated avatar
            # points do not establish a matching garment arrangement.
            options['fields']['bAddArrangementPoints'] = False
    # Each route requires only its own import. A runtime without the Alembic import keeps the
    # FBX route; an .abc source is then refused by route selection, before any side effect.
    try:
        alembic_binding, alembic_options = alembic_import_binding(runtime, profile_id=profile_id)
        alembic_unavailable = None
    except ValueError as error:
        alembic_binding, alembic_options, alembic_unavailable = None, None, str(error)
    module = runtime.get('modules', {}).get('import_api', {})
    entries = [r for r in module.get('functions', []) if r.get('name') == 'ImportFBXW']
    if (
        module.get('available') is not True
        or len(entries) != 1
        or entries[0].get('signatures') != [SIGNATURE]
    ):
        raise ValueError('MOTION_IMPORT_SIGNATURE_UNOBSERVED')
    binding = {
        'profile_id': profile_id,
        'kind': 'api',
        'module': 'import_api',
        'function': 'ImportFBXW',
        'workflow': None,
        'signature': SIGNATURE,
        'effects': ['scene_read', 'scene_write'],
        'return_rule': 'BooleanSuccess',
        'paths': [{'position': 0, 'name': 'arg0', 'direction': 'input'}],
        'preconditions': ['checkpoint_valid', 'motion_source_validated'],
        'required_postconditions': ['motion_avatar_import_observed'],
        'info_dialog_policy': 'bind_pose_generated_notice_v1',
        'invalidates_topology': True,
        'option_fields': schema['option_fields'],
        'runtime_fingerprint': schema['runtime_fingerprint'],
        'scope': (
            'native FBX avatar presence and preserved garment count; loaded clip, '
            'skeleton, rest pose and timebase still require semantic observation'
        ),
    }
    binding['contract_sha256'] = digest(binding)
    profile = {
        'kind': 'motion_load',
        'capability_id': CAPABILITY,
        'options': options,
        'runtime_fingerprint': schema['runtime_fingerprint'],
        'timeout': 120,
        'motion_observer': motion_observer,
        'import_scale_policy': 'fbx_source_unit_to_native_mm',
    }
    # The Alembic route travels with the profile: the same job kind, a source format whose own
    # import is the only surface this runtime offers for an animation-carrying archive.
    bindings = {CAPABILITY: binding}
    if alembic_binding is None:
        profile['alembic'] = {'unavailable': alembic_unavailable}
    else:
        profile['alembic'] = {
            'capability_id': ALEMBIC_CAPABILITY,
            'signature': ALEMBIC_SIGNATURE,
            'options': alembic_options,
            'option_type': ALEMBIC_OPTION_TYPE,
        }
        bindings[ALEMBIC_CAPABILITY] = alembic_binding
    if export_profile is not None:
        # The observation exports the avatar the host loaded, so it needs the reviewed avatar
        # export profile (options, coordinates and the reviewed binding). The profile is declared
        # here, in the sealed domain profiles, never passed by a job payload.
        profile['export_profile'] = dict(export_profile)
    return {'bindings': bindings, 'profile': profile}


def motion_route(path):
    """Which reviewed import a source file goes through; the suffix is the only selector."""
    suffix = Path(path).suffix.lower()
    if suffix not in FUNCTIONS:
        raise ValueError('MOTION_LOAD_SOURCE_FORMAT_UNSUPPORTED:' + (suffix or '<none>'))
    return suffix


def _route_settings(config, expected, suffix):
    """Sealed and freshly computed settings of one route, so the ABI check stays per route."""
    if suffix == '.fbx':
        sealed = {
            'capability_id': config.get('capability_id'),
            'signature': SIGNATURE,
            'options': config.get('options'),
        }
        live = {'options': (expected or {}).get('options')}
        return sealed, live
    sealed_entry = config.get('alembic') or {}
    live_entry = (expected or {}).get('alembic') or {}
    if 'capability_id' not in sealed_entry or 'options' not in live_entry:
        raise ValueError('MOTION_LOAD_ROUTE_UNAVAILABLE:' + suffix)
    return (
        {
            'capability_id': sealed_entry.get('capability_id'),
            'signature': sealed_entry.get('signature'),
            'options': sealed_entry.get('options'),
        },
        {'options': live_entry.get('options')},
    )


def _same_option_schema(sealed, live):
    """Whether the sealed DTO schema is still the schema this runtime exposes.

    The option *values* a fresh DTO carries are session state, not ABI: measured 2026-09-28,
    MD reported bSaveColorWaysSingleFile True before a document export and False after one,
    so comparing the sealed values with a live probe refused an unchanged runtime. The field
    set and each field's observed type are the ABI, and the values this profile sends stay the
    sealed, reviewed ones.
    """
    if not isinstance(sealed, dict) or not isinstance(live, dict):
        return False
    if sealed.get('$codec') != live.get('$codec') or sealed.get('type') != live.get('type'):
        return False
    sealed_fields, live_fields = sealed.get('fields'), live.get('fields')
    if not isinstance(sealed_fields, dict) or not isinstance(live_fields, dict):
        return False
    if set(sealed_fields) != set(live_fields):
        return False
    return all(type(sealed_fields[name]) is type(live_fields[name]) for name in sealed_fields)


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
    profile = config.get('export_profile')
    options = (
        ((profile or {}).get('profile') or {}).get('options') if isinstance(profile, dict) else None
    )
    if (
        not isinstance(options, dict)
        or options.get('bExportAvatar') is not True
        or options.get('bExportGarment') is not False
        or not isinstance(profile.get('binding'), dict)
    ):
        # Without it the observation would export garments and could not read the host's own
        # pose at all. Refusing here keeps that a configuration error before any mutation.
        raise ValueError('MOTION_OBSERVER_AVATAR_EXPORT_PROFILE_REQUIRED')
    observer = session.bridge.observation_adapters.get(name)
    if observer is None:
        raise ValueError('MOTION_OBSERVER_UNAVAILABLE:' + name)
    missing = sorted(
        capability
        for capability in getattr(observer, 'required_bindings', ())
        if capability not in session.bridge.bindings
    )
    if missing:
        raise ValueError('MOTION_OBSERVER_BINDINGS_MISSING:' + ','.join(missing))
    return observer


def _avatar_inventory(session, *, timeout):
    """The host's own avatar inventory when this runtime binds it; auxiliary, never the proof.

    The loaded-motion proof is the semantic observation of the host's exported pose. The count
    is recorded beside it because a run that reports a loaded motion while the host reports no
    avatar at all is a different fact than one that reports both, and a reader of the report
    should not have to guess which happened.
    """
    capability = AVATAR_CAPABILITY
    if capability not in session.bridge.bindings:
        return {'capability': capability, 'bound': False, 'value': None}
    operation = {
        'kind': 'api',
        'capability_id': capability,
        'module': 'export_api',
        'function': 'GetAvatarCount',
        'workflow': None,
        'args': [],
        'kwargs': {},
    }
    try:
        receipt = session.call(operation, timeout=timeout)
    except Exception as error:  # noqa: BLE001 - an auxiliary read never replaces the report
        return {
            'capability': capability,
            'bound': True,
            'value': None,
            'error': type(error).__name__ + ': ' + str(error)[:200],
        }
    value = None
    try:
        value = returned(receipt)
    except ValueError:
        value = None
    return {
        'capability': capability,
        'bound': True,
        'value': value,
        'request_id': receipt.get('request_id'),
        'api_outcome': receipt.get('api_outcome'),
        'transport_state': receipt.get('transport_state'),
    }


def _native_boolean(result):
    """The host's own return value of an api receipt, read without the effect axes.

    The shared settled reader requires effect_state in {none, applied}, which a mutating call
    only carries when a same-call postcondition passed. The boolean is read from
    the native return, including a same-call readback envelope; it stays acceptance, never a
    loaded-motion claim, because only the semantic observation below can produce that.
    """
    from .shared.codec import NativeCodec

    if not isinstance(result, dict) or 'result' not in result:
        return None
    try:
        value = NativeCodec().decode(result['result'])
        return value.get('native_return') if isinstance(value, dict) else value
    except Exception:  # noqa: BLE001 - an undecodable return is not an acceptance
        return None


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


def load_motion(session, config, motion: MotionSource, *, cancel=lambda: False, avatar=None):
    if config.get('kind') != 'motion_load' or config.get('capability_id') != CAPABILITY:
        raise ValueError('MOTION_LOAD_PROFILE_INVALID')
    suffix = motion_route(motion.path)
    motion.validate_file()
    if cancel():
        return {'status': 'cancelled', 'effect_state': 'none', 'loaded_verified': False}
    # The observer is resolved before the writer, the checkpoint and the import: a run that
    # cannot observe the loaded motion must not change the document at all.
    observer = resolve_motion_observer(session, config)
    source_preflight = getattr(observer, 'preflight_source', None)
    if source_preflight is not None:
        if not callable(source_preflight):
            raise ValueError('MOTION_OBSERVER_SOURCE_PREFLIGHT_INVALID')
        source_preflight(session, motion)
    measured_source = None
    source_scale = None
    multiplier = 1.0
    if suffix == '.fbx' and config.get('import_scale_policy') == 'fbx_source_unit_to_native_mm':
        from .adapters.avatar import METERS_PER_UNIT, validate_source_files
        from .motion_observation import _sampler

        measured_source = _sampler(
            session,
            mode='clip',
            evidence_root=Path(session.bridge.output_roots[0]) / 'motion-source-preflight',
        )(motion.path, {})
        if measured_source.get('state') != 'passed':
            raise ValueError(
                'MOTION_SOURCE_PREFLIGHT_FAILED:' + str(measured_source.get('reason_code'))
            )
        unit_cm = measured_source['measurements'].get('file_unit_cm')
        if type(unit_cm) not in (int, float) or not math.isfinite(unit_cm) or unit_cm <= 0:
            raise ValueError('MOTION_SOURCE_FILE_UNIT_UNOBSERVED')
        multiplier = 1.0
        if avatar is not None:
            validate_source_files(avatar)
            if (
                Path(avatar.path).resolve() != Path(motion.path).resolve()
                or avatar.source_sha256 != motion.source_sha256
                or METERS_PER_UNIT[avatar.unit] != unit_cm / 100
            ):
                raise ValueError('MOTION_AVATAR_SOURCE_UNIT_MISMATCH')
            multiplier = avatar.scale
        source_scale = float(unit_cm * 10 * multiplier)
        if not math.isfinite(source_scale) or source_scale <= 0:
            raise ValueError('MOTION_NATIVE_IMPORT_SCALE_INVALID')
    with session.writer():
        runtime = session.read('runtime_manifest')
        expected = motion_load_profile(runtime, profile_id='motion-live', live_schema=True)[
            'profile'
        ]
        sealed, live = _route_settings(config, expected, suffix)
        route_binding = session.bridge.bindings.get(sealed['capability_id'], {})
        if (
            runtime_fingerprint(runtime) != config['runtime_fingerprint']
            or route_binding.get('runtime_fingerprint') != config['runtime_fingerprint']
            or route_binding.get('signature') != sealed['signature']
            or not _same_option_schema(sealed['options'], live['options'])
        ):
            raise ValueError('MOTION_IMPORT_RUNTIME_OR_OPTIONS_CHANGED')
        grant = (session.bridge.job_context or {}).get('policy_grant') or {}
        if grant.get('mutation') is not True or not grant.get('fixture_ref'):
            raise ValueError('MOTION_IMPORT_OWNED_FIXTURE_REQUIRED')
        if source_preflight is not None:
            source_preflight(session, motion)
        checkpoint = session.checkpoint({'purpose': 'animation_motion_import'})
        if checkpoint.get('valid') is not True:
            return {
                'status': 'blocked',
                'reason_code': 'MOTION_CHECKPOINT_INVALID',
                'checkpoint': checkpoint,
                'effect_state': 'none',
                'loaded_verified': False,
            }
        motion.validate_file()
        if cancel():
            return {
                'status': 'cancelled',
                'checkpoint': checkpoint,
                'effect_state': 'none',
                'loaded_verified': False,
            }
        avatars_before = _avatar_inventory(session, timeout=config['timeout'])
        operation = {
            'kind': 'api',
            'capability_id': sealed['capability_id'],
            'module': 'import_api',
            'function': FUNCTIONS[suffix],
            'workflow': None,
            'args': [motion.path, deepcopy(sealed['options'])],
            'kwargs': {},
        }
        if source_scale is not None:
            operation['args'][1]['fields']['scale'] = source_scale
        if source_preflight is not None:
            source_preflight(session, motion)
        result = session.call(
            operation,
            timeout=config['timeout'],
            observed_preconditions=('checkpoint_valid', 'motion_source_validated'),
        )
        report = {
            'status': 'recovery_required',
            'reason_code': 'MOTION_IMPORT_UNSETTLED',
            'checkpoint': checkpoint,
            'result': result,
            'loaded_verified': False,
            'animation_complete': False,
            'effect_state': result.get('effect_state', 'unknown'),
            'source_sha256': motion.source_sha256,
            'automatic_replay_allowed': False,
            'native_started': result.get('native_started'),
            'frame_observations': [],
            'avatar_inventory_before': avatars_before,
            'source_preflight': measured_source,
            'native_import_scale': source_scale,
        }
        try:
            accepted = _native_boolean(result)
        except Exception:  # noqa: BLE001 - acceptance stays unproven
            accepted = None
        if not settled_result(result):
            # The host plugin never certifies a mutation by itself: a mutating receipt without a
            # postcondition observation reads as effect_state=unknown. The boolean it does report
            # cannot settle the import, so this profile's own authority decides instead - the
            # semantic observation below reads the host's exported pose through the pinned reader.
            # Anything less than a returned true, a successful transport and a started native call
            # stays unsettled and is refused; the boolean alone is never a loaded-motion claim.
            if (
                result.get('transport_state') != 'responded'
                or result.get('api_outcome') != 'success'
                or result.get('native_started') is not True
                or accepted is not True
            ):
                return report
            report['import_settlement'] = 'semantic_observation_required'
        else:
            report['import_settlement'] = 'receipt_postcondition'
        if accepted is not True:
            report['reason_code'] = 'MOTION_IMPORT_NOT_ACCEPTED'
            return report
        # Import changes document generation even when loaded clip identity cannot
        # be observed. Never reuse pre-import refs or infer a path from input FBX.
        report['native_import_accepted'] = True
        try:
            report['document_transition'] = session.record_document_transition('import_confirmed')
            report.update(
                status='unverified', reason_code='LOADED_MOTION_SEMANTIC_OBSERVER_UNAVAILABLE'
            )
            motion.validate_file()
            snapshot = session.inspect()
            for function in FRAMES:
                op = {
                    'kind': 'api',
                    'capability_id': 'api.utility_api.' + function,
                    'module': 'utility_api',
                    'function': function,
                    'workflow': None,
                    'args': [],
                    'kwargs': {},
                }
                if op['capability_id'] not in session.bridge.bindings:
                    continue
                receipt = call_with_frame_observation(session, op, timeout=config['timeout'])
                entry = {
                    'function': function,
                    'receipt': receipt,
                    'value': None,
                    'unreadable_reason': None,
                }
                try:
                    entry['value'] = returned(receipt)
                except ValueError as error:
                    # A documented invalid-value sentinel arrives tagged: it is evidence about
                    # this getter, not a reason to abandon the observation that follows.
                    entry['unreadable_reason'] = str(error)[:200]
                report['frame_observations'].append(entry)
            snapshot = session.inspect()
            if getattr(observer, 'accepts_source_measurement', False):
                observed = observer(
                    session,
                    snapshot,
                    result,
                    source_measurement=measured_source,
                    source_scale_multiplier=multiplier,
                )
            else:
                observed = observer(session, snapshot, result)
            if (
                not isinstance(observed, LoadedMotionObservation)
                or observed.source is not session
                or observed.snapshot_sha256 != snapshot_hash(snapshot.value)
                or observed.import_request_id != result['request_id']
                or observed.motion_sha256 != motion.source_sha256
                or observed.rest_pose_sha256 != motion.rest_pose_sha256
                or not all(
                    type(v) is str and v
                    for v in (
                        observed.clip_identity,
                        observed.skeleton_identity,
                        observed.evidence_id,
                    )
                )
            ):
                raise ValueError('LOADED_MOTION_OBSERVATION_MISMATCH')
            report.update(
                status='imported',
                reason_code=None,
                loaded_verified=True,
                clip_identity=observed.clip_identity,
                skeleton_identity=observed.skeleton_identity,
                evidence_id=observed.evidence_id,
            )
            if observed.observation is not None:
                report['observation'] = observed.observation
        except (ValueError, OSError, KeyError, TypeError) as error:
            report.update(
                status='recovery_required' if 'document_transition' not in report else 'unverified',
                reason_code='MOTION_IMPORT_READBACK_FAILED',
                error=str(error),
                error_type=type(error).__name__,
            )
        finally:
            report['avatar_inventory_after'] = _avatar_inventory(session, timeout=config['timeout'])
        return report
