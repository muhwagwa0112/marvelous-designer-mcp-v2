"""Guarded static OBJ avatar import with independent native geometry readback.

No animation is authored by the input OBJ. That does not prove MD has no active
animation driver: bounded layer observations remain separate and unverified.
"""

from __future__ import annotations

import math
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path

from .adapters.avatar import METERS_PER_UNIT
from .adapters.simulation import settled_result
from .artifacts.current_usd_consumer import compare_meshes, obj_meshes
from .artifacts.formats import inspect_mtl, inspect_obj
from .artifacts.mesh_observation import read_obj_geometry
from .artifacts.paths import InspectionLimits, checked_path, file_record, resolve_reference
from .avatar_import_profile import avatar_import_binding
from .contracts import runtime_fingerprint
from .fabric_checkpoint import returned
from .scene.snapshots import snapshot_hash
from .shared.codec import digest
from .shared.protocol import positive_seconds, sha256
from .simulation_geometry import NativeObjGeometryObserver

CAPABILITY = 'api.import_api.ImportOBJW'
SIGNATURE = 'ImportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> bool'
ADAPTER = 'static_obj_avatar_import_observed'
LIMITS = InspectionLimits()
EXPORTS = ('arrangement_garment_obj', 'arrangement_avatar_obj')
_DISABLED = (
    'bAutoTranslate',
    'bMoveGarment',
    'bAddArrangementPoints',
    'bCreateAvatarJointAnimation',
    'bCreateAvatarCacheAnimation',
    'bCreateAvatarBlendShapeAnimation',
    'bCreateClothCacheAnimation',
    'bAutoCreateFittingSuit',
)
_ESSENTIAL = {
    'ImportObjectType': 'int',
    'scale': 'float',
    'axisX': 'int',
    'axisY': 'int',
    'axisZ': 'int',
    'bInvertX': 'bool',
    'bInvertY': 'bool',
    'bInvertZ': 'bool',
    'bAdd': 'bool',
    'bAutoTranslate': 'bool',
    'bMoveGarment': 'bool',
}


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def build_static_avatar_profile(runtime, *, profile_id='static_obj'):
    """Return {available, bindings, profile} or concrete observed-contract gaps."""
    functions = [
        row
        for row in runtime.get('modules', {}).get('import_api', {}).get('functions', ())
        if row.get('name') == 'ImportOBJW'
    ]
    options = [
        row for row in runtime.get('option_types', ()) if row.get('name') == 'ImportExportOption'
    ]
    fields = options[0].get('fields') if len(options) == 1 else None
    # Ordinary discovery lists descriptor names without constructing the DTO.
    # Preserve which fields exist, but require independent typed observations.
    if isinstance(fields, list) and all(isinstance(item, str) for item in fields):
        fields = [{'name': name} for name in fields]
    valid_fields = isinstance(fields, list) and all(
        isinstance(row, dict) and isinstance(row.get('name'), str) for row in fields
    )
    observed = {row['name']: row for row in fields} if valid_fields else {}
    missing = [
        name
        for name, kind in _ESSENTIAL.items()
        if observed.get(name, {}).get('default_observed') is not True
        or observed[name].get('runtime_type') != kind
        or observed[name].get('error') is not None
    ]
    base = {
        'available': False,
        'capability_id': CAPABILITY,
        'observed_signatures': [row.get('signatures') for row in functions],
        'missing_observed_fields': missing,
        'unprobed_fields': [name for name in missing if name not in observed],
        'field_observations': {name: deepcopy(observed.get(name)) for name in missing},
    }
    if not valid_fields or len(observed) != len(fields):
        return {**base, 'reason_code': 'STATIC_OBJ_IMPORT_OPTION_SCHEMA_CHANGED'}
    if len(functions) != 1 or functions[0].get('signatures') != [SIGNATURE]:
        return {**base, 'reason_code': 'STATIC_OBJ_IMPORT_SIGNATURE_UNOBSERVED'}
    if missing:
        return {**base, 'reason_code': 'STATIC_OBJ_IMPORT_OPTION_UNOBSERVED'}
    try:
        # The shared builder preserves observed defaults and omits only named,
        # actually unavailable optional fields. Essential bAutoTranslate was
        # checked above, so this static route never silently omits that control.
        binding, envelope = avatar_import_binding(runtime, profile_id=profile_id)
        fields = envelope['fields']
        schema = binding['option_fields']['ImportExportOption']
        fields.update(
            ImportObjectType=0,
            bAdd=True,
            bAutoTranslate=False,
            bMoveGarment=False,
            scale=1000.0,
            axisX=0,
            axisY=1,
            axisZ=2,
            bInvertX=False,
            bInvertY=False,
            bInvertZ=False,
        )
        for name in _DISABLED:
            if name in schema:
                _require(schema[name] == 'bool', 'STATIC_OBJ_IMPORT_OPTION_TYPE_CHANGED:' + name)
                fields[name] = False
        fingerprint = runtime_fingerprint(runtime)
        _require(bool(fingerprint), 'STATIC_OBJ_RUNTIME_UNOBSERVED')
        binding.update(
            function='ImportOBJW',
            signature=SIGNATURE,
            runtime_fingerprint=fingerprint,
            required_postconditions=[ADAPTER],
            postcondition_adapter=ADAPTER,
            scope='static OBJ avatar presence only; independent geometry and motion evidence '
            'required',
            observed_signature_source='supplied runtime manifest: ImportOBJW',
            option_fields_provenance='existing observed DTO plus explicitly observed static-import '
            'extensions',
        )
        binding['contract_sha256'] = digest(
            {key: value for key, value in binding.items() if key != 'contract_sha256'}
        )
        return {
            'available': True,
            'bindings': {CAPABILITY: binding},
            'profile': {
                'kind': 'static_obj_avatar_import',
                'profile_id': profile_id,
                'capability_id': CAPABILITY,
                'options': envelope,
                'runtime_fingerprint': fingerprint,
                'garment_export_profile': EXPORTS[0],
                'avatar_export_profile': EXPORTS[1],
            },
        }
    except (ValueError, KeyError, TypeError) as error:
        return {**base, 'reason_code': str(error)}


def install_static_avatar_profile(runtime, bindings, profiles):
    """Registration only; missing observed fields never create a usable profile."""
    built = build_static_avatar_profile(runtime, profile_id='final-candidate')
    if not built['available']:
        return built
    exports = profiles.get('export', {})
    if 'obj_export' not in exports:
        return {**built, 'available': False, 'reason_code': 'STATIC_OBJ_EXPORT_PROFILE_UNAVAILABLE'}
    for identifier, avatar in ((EXPORTS[0], False), (EXPORTS[1], True)):
        if identifier not in exports:
            value = deepcopy(exports['obj_export'])
            value.pop('consumer', None)
            value['profile'].update(
                id=identifier,
                required_level='dependency_closure',
                require_uv=False,
                require_materials=False,
            )
            value['profile'].pop('consumer_id', None)
            value['profile'].pop('consumer_expectation', None)
            value['profile']['options'].update(
                bExportGarment=not avatar, bExportAvatar=avatar, bExportFabric=False
            )
            exports[identifier] = value
    if CAPABILITY in bindings and bindings[CAPABILITY] != built['bindings'][CAPABILITY]:
        raise ValueError('STATIC_OBJ_IMPORT_BINDING_CONFLICT')
    bindings.update(built['bindings'])
    profiles.setdefault('avatar', {})['static_obj'] = built['profile']
    return built


def _source(path, expected_hash, roots):
    """Validate the complete OBJ/MTL dependency closure within its local directory."""
    path = checked_path(Path(path), roots)
    _require(path.suffix.lower() == '.obj', 'STATIC_OBJ_SOURCE_REQUIRED')
    artifact = file_record(path, LIMITS)
    _require(artifact['sha256'] == expected_hash, 'STATIC_OBJ_SOURCE_CHANGED')
    mesh = read_obj_geometry(path, limits=LIMITS)
    pending = [(path, inspect_obj(path, LIMITS).references)]
    files = {str(path): artifact}
    total = artifact['bytes']
    while pending:
        origin, references = pending.pop()
        for reference in references:
            dependency = resolve_reference(origin, reference, (path.parent,))
            if str(dependency) in files:
                continue
            _require(len(files) < LIMITS.max_files, 'STATIC_OBJ_DEPENDENCY_LIMIT')
            record = file_record(dependency, LIMITS)
            files[str(dependency)] = record
            total += record['bytes']
            _require(total <= LIMITS.max_total_bytes, 'STATIC_OBJ_DEPENDENCY_BYTES_LIMIT')
            if origin == path:
                _require(dependency.suffix.lower() == '.mtl', 'STATIC_OBJ_MATERIAL_LIBRARY_INVALID')
                pending.append((dependency, inspect_mtl(dependency, LIMITS).references))
    _require(
        all(file_record(Path(name), LIMITS) == record for name, record in files.items()),
        'STATIC_OBJ_DEPENDENCY_CHANGED',
    )
    return mesh, files


def build_static_avatar_handler(session, config, *, export_factory):
    """Return the static avatar import handler.

    Signature: handler({path, source_sha256, authorized_local_source, unit, scale, timeout?},
    cancel=...).
    """
    _require(
        config.get('kind') == 'static_obj_avatar_import'
        and config.get('capability_id') == CAPABILITY,
        'STATIC_OBJ_PROFILE_INVALID',
    )

    def run(payload, *, cancel=lambda: False):
        report = {
            'status': 'precondition_failed',
            'complete': False,
            'imported_verified': False,
            'geometry_verified': False,
            'garment_preserved': False,
            'static_verified': False,
            'no_motion_verified': False,
            'effect_state': 'none',
            'native_started': False,
            'automatic_retry_allowed': False,
            'automatic_restore_attempted': False,
            'exports': [],
            'document_transition_attempted': False,
            'document_transition_state': 'not_attempted',
        }
        attempted = False

        def effects(previous, current):
            priority = {'none': 0, 'applied': 1, 'partial': 2, 'unknown': 3}
            return max((previous, current), key=lambda value: priority.get(value, 3))

        def advance_document():
            # Registered exactly once for a settled applied import. Run after
            # comparisons, but before releasing the writer, on every exit path.
            # Bookkeeping failure must never erase or retry the native import.
            report['document_transition_attempted'] = True
            try:
                report['document_transition'] = session.record_document_transition(
                    'import_confirmed'
                )
                report['document_transition_state'] = 'recorded'
            except Exception as error:
                report.update(
                    document_transition_state='failed',
                    complete=False,
                    document_transition_error=str(error),
                    document_transition_error_type=type(error).__name__,
                    status='unknown_outcome'
                    if report['effect_state'] == 'unknown'
                    else 'recovery_required',
                )
                report.setdefault('reason_code', 'STATIC_OBJ_DOCUMENT_TRANSITION_FAILED')

        try:
            required = {'path', 'source_sha256', 'authorized_local_source', 'unit', 'scale'}
            _require(
                type(payload) is dict
                and required <= payload.keys()
                and not payload.keys() - required - {'timeout'},
                'STATIC_OBJ_PAYLOAD_INVALID',
            )
            _require(
                payload['authorized_local_source'] is True
                and payload['unit'] in METERS_PER_UNIT
                and type(payload['scale']) in (int, float)
                and math.isfinite(payload['scale'])
                and payload['scale'] > 0,
                'STATIC_OBJ_AUTHORIZED_UNIT_SCALE_REQUIRED',
            )
            sha256(payload['source_sha256'])
            timeout = positive_seconds(payload.get('timeout', 120))
            source, dependencies = _source(
                payload['path'],
                payload['source_sha256'],
                tuple(Path(root).resolve() for root in session.bridge.output_roots),
            )
            grant = (session.bridge.job_context or {}).get('policy_grant') or {}
            _require(
                grant.get('mutation') is True and bool(grant.get('fixture_ref')),
                'STATIC_OBJ_OWNED_FIXTURE_REQUIRED',
            )
            if cancel():
                report['status'] = 'cancelled'
                return report
            with session.writer(), ExitStack() as finalization:
                runtime = session.read('runtime_manifest')
                built = build_static_avatar_profile(runtime, profile_id=config['profile_id'])
                _require(
                    built['available'], built.get('reason_code', 'STATIC_OBJ_RUNTIME_UNOBSERVED')
                )
                _require(
                    built['profile'] == config
                    and session.bridge.bindings.get(CAPABILITY) == built['bindings'][CAPABILITY],
                    'STATIC_OBJ_INSTALLED_CONTRACT_CHANGED',
                )

                def read(module, function, args=()):
                    operation = {
                        'kind': 'api',
                        'capability_id': 'api.' + module + '.' + function,
                        'module': module,
                        'function': function,
                        'workflow': None,
                        'args': list(args),
                        'kwargs': {},
                    }
                    binding = session.binding(operation)
                    labels = tuple(binding.get('preconditions', ()))
                    _require(
                        set(labels) <= {'scene_observed'},
                        'STATIC_OBJ_OBSERVER_PRECONDITIONS_UNSUPPORTED',
                    )
                    session.inspect()
                    try:
                        result = session.call(
                            operation, timeout=timeout, observed_preconditions=labels
                        )
                    except Exception:
                        report.update(effect_state='unknown', native_started=None)
                        raise
                    report.setdefault('observations', []).append(result)
                    if (
                        result.get('transport_state') != 'responded'
                        or result.get('api_outcome') != 'success'
                        or result.get('effect_state') == 'unknown'
                    ):
                        report.update(
                            effect_state='unknown', native_started=result.get('native_started')
                        )
                        raise ValueError('STATIC_OBJ_OBSERVATION_UNCONFIRMED')
                    return returned(result)

                avatar_count = read('export_api', 'GetAvatarCount')
                _require(
                    type(avatar_count) is int and avatar_count == 0,
                    'STATIC_OBJ_EMPTY_AVATAR_REQUIRED',
                )
                # Refuse missing preservation observers before checkpoint/import.
                for function in ('GetAllStitchProperty', 'GetSeamlinePairGroupCount'):
                    _require(
                        'api.pattern_api.' + function in session.bridge.bindings,
                        'STATIC_OBJ_SEAM_OBSERVER_UNAVAILABLE:' + function,
                    )
                for key in ('garment_export_profile', 'avatar_export_profile'):
                    _require(
                        config[key] in session.bridge.domain_profiles.get('export', {}),
                        'STATIC_OBJ_EXPORT_PROFILE_UNAVAILABLE',
                    )
                attempted = True
                report['effect_state'] = 'unknown'
                checkpoint = session.checkpoint(
                    {'purpose': 'static_obj_avatar_import'}, timeout=timeout
                )
                report['checkpoint'] = checkpoint
                report['effect_state'] = checkpoint.get('effect_state', 'unknown')
                report['native_started'] = (checkpoint.get('result') or {}).get('native_started')
                _require(
                    checkpoint.get('valid') is True and settled_result(checkpoint['result']),
                    'STATIC_OBJ_CHECKPOINT_UNCONFIRMED',
                )
                # Export factories require an observed saved project path. The
                # owned checkpoint also supports a freshly imported ZPac (NULL).
                observers = []
                for key, kind in (
                    ('garment_export_profile', 'garment'),
                    ('avatar_export_profile', 'avatar'),
                ):
                    identifier = config[key]
                    export_config = session.bridge.domain_profiles['export'][identifier]
                    observer = NativeObjGeometryObserver(
                        session,
                        export_factory(session, identifier),
                        profile_config=export_config,
                        target_kind=kind,
                    )
                    options = observer.options[0]['fields']
                    _require(
                        [options['axis' + axis] for axis in 'XYZ'] == [0, 1, 2]
                        and not any(options['bInvert' + axis] for axis in 'XYZ')
                        and options['bThin'] is True
                        and options['scale'] == 0.001,
                        'STATIC_OBJ_READBACK_COORDINATE_PROFILE_UNSUPPORTED',
                    )
                    observers.append(observer)
                before = session.inspect().value
                seams = (
                    read('pattern_api', 'GetSeamlinePairGroupCount'),
                    read('pattern_api', 'GetAllStitchProperty'),
                )

                def export(observer):
                    previous = report['effect_state']
                    report['effect_state'] = 'unknown'
                    count = len(observer.records)
                    try:
                        return observer(None).evidence['mesh']
                    finally:
                        if len(observer.records) > count:
                            result = observer.records[-1]['export']
                            report['exports'].append(result)
                            report['effect_state'] = effects(
                                previous, result.get('effect_state', 'unknown')
                            )

                garment_before = export(observers[0]) if before['patterns'] else None
                if cancel():
                    report['status'] = 'cancelled'
                    return report
                _require(
                    all(
                        file_record(Path(name), LIMITS) == record
                        for name, record in dependencies.items()
                    ),
                    'STATIC_OBJ_DEPENDENCY_CHANGED',
                )
                options = deepcopy(config['options'])
                native_scale = METERS_PER_UNIT[payload['unit']] * 1000.0 * payload['scale']
                _require(
                    math.isfinite(native_scale) and native_scale > 0, 'STATIC_OBJ_SCALE_INVALID'
                )
                options['fields']['scale'] = float(native_scale)
                previous_effect = report['effect_state']
                report.update(
                    native_import_scale=native_scale,
                    declared_source_unit=payload['unit'],
                    declared_scale=payload['scale'],
                    source_artifact=source['artifact'],
                    source_dependencies=list(dependencies.values()),
                    effect_state='unknown',
                    native_started=None,
                )
                result = session.call(
                    {
                        'kind': 'api',
                        'capability_id': CAPABILITY,
                        'module': 'import_api',
                        'function': 'ImportOBJW',
                        'workflow': None,
                        'args': [str(source['artifact']['path']), options],
                        'kwargs': {},
                    },
                    timeout=timeout,
                    observed_preconditions=('checkpoint_valid', 'empty_avatar_scene_observed'),
                )
                report.update(
                    native_result=result,
                    effect_state=effects(previous_effect, result.get('effect_state', 'unknown')),
                    native_started=result.get('native_started'),
                    import_request_id=result.get('request_id'),
                )
                if (
                    settled_result(result)
                    and result.get('effect_state') == 'applied'
                    and result.get('native_started') is True
                ):
                    finalization.callback(advance_document)
                _require(
                    settled_result(result) and returned(result) is True,
                    'STATIC_OBJ_IMPORT_UNCONFIRMED',
                )
                avatar_count = read('export_api', 'GetAvatarCount')
                report['imported_verified'] = type(avatar_count) is int and avatar_count == 1
                _require(report['imported_verified'], 'STATIC_OBJ_AVATAR_READBACK_FAILED')
                after = session.inspect().value
                _require(
                    snapshot_hash(before) == snapshot_hash(after),
                    'STATIC_OBJ_GARMENT_METADATA_CHANGED',
                )
                _require(
                    seams
                    == (
                        read('pattern_api', 'GetSeamlinePairGroupCount'),
                        read('pattern_api', 'GetAllStitchProperty'),
                    ),
                    'STATIC_OBJ_SEAMS_CHANGED',
                )
                if cancel():
                    report['status'] = 'cancelled'
                    return report
                if garment_before is not None:
                    garment_after = export(observers[0])
                    report['garment_geometry'] = compare_meshes(
                        obj_meshes(garment_before), obj_meshes(garment_after), named=True
                    )
                report['garment_preserved'] = True
                imported = export(observers[1])
                factor = native_scale * observers[1].options[0]['fields']['scale']
                expected = {
                    'vertices': [
                        [value * factor for value in point] for point in source['vertices']
                    ],
                    'faces': source['faces'],
                }
                report['avatar_geometry'] = compare_meshes(
                    {'avatar': expected}, {'avatar': imported}, named=True
                )
                report['geometry_verified'] = True
                report['animation_observation'] = {
                    'scope': 'no_complete_native_motion_disable_or_layer_count_contract',
                    'no_motion_verified': False,
                    'input_obj_has_animation_tracks': False,
                }
                if 'api.utility_api.GetAnimationLayerFrameRange' in session.bridge.bindings:
                    ranges = []
                    try:
                        for index in range(16):
                            ranges.append(
                                {
                                    'index': index,
                                    'range': read(
                                        'utility_api', 'GetAnimationLayerFrameRange', [index]
                                    ),
                                }
                            )
                    except (ValueError, OSError, KeyError, TypeError) as error:
                        report['animation_observation']['readback_error'] = str(error)
                        if report['effect_state'] == 'unknown':
                            raise
                    report['animation_observation']['bounded_layer_ranges'] = ranges
                _require(
                    all(
                        file_record(Path(name), LIMITS) == record
                        for name, record in dependencies.items()
                    ),
                    'STATIC_OBJ_DEPENDENCY_CHANGED',
                )
                report.update(
                    status='partial',
                    complete=False,
                    effect_state='applied',
                    reason_code='STATIC_OBJ_NATIVE_NO_MOTION_UNVERIFIED',
                    geometry_scope='full_current_pose_polygon_geometry_not_temporal_static_proof',
                )
        except Exception as error:
            report.update(
                status='unknown_outcome'
                if report['effect_state'] == 'unknown'
                else 'recovery_required'
                if report['document_transition_state'] == 'failed'
                else 'partial'
                if attempted
                else 'precondition_failed',
                complete=False,
                reason_code=getattr(error, 'reason_code', None) or str(error),
                error_type=type(error).__name__,
            )
        return report

    return run
