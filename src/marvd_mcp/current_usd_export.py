"""Current-garment USD export against fresh, authenticated OBJ observations.

The fixed USD calibration profile is never modified or used as current geometry.
Existing calibrated export choices remain pinned; this is a cross-export
consumer comparison, not new physical unit or simulation qualification.
"""

from __future__ import annotations

import time
from copy import deepcopy
from pathlib import Path

from .adapters.export import compile_export_options, export_operation
from .artifacts.current_usd_consumer import (
    LIMITS,
    compare_meshes,
    obj_meshes,
    read_static_usd,
    require,
)
from .artifacts.paths import checked_path, file_record
from .contracts import runtime_fingerprint
from .presets.export_profiles import ReviewedExportBinding, profile_from_mapping
from .scene.snapshots import ObservedSnapshot, snapshot_hash
from .shared.codec import digest
from .shared.protocol import positive_seconds
from .simulation_geometry import NativeObjGeometryObserver
from .workflows.export import ExportRunner

PROFILE_ID = 'usd_current'
KIND = 'native_current_garment_usd'
REFERENCE_ID = 'obj_export'
REFERENCE_CALIBRATION = 'export-consumer-calibration-0ec519b8-objectives'
REFERENCE_CALIBRATION_263 = 'md-.263-obj-9933aeb5-1399-4d3f-8aea-b95661eb1ad8'
REFERENCE_CALIBRATIONS = frozenset({REFERENCE_CALIBRATION, REFERENCE_CALIBRATION_263})


def install_current_usd_profile(profiles):
    """Separate producer, using exactly the installed static calibration options."""
    exports = profiles['export']
    reference = exports[REFERENCE_ID]
    calibrated = exports['usd_export']
    value = deepcopy(calibrated)
    value.pop('consumer', None)
    value.update(kind=KIND, reference_profile_id=REFERENCE_ID)
    value['profile'].update(
        id=PROFILE_ID, expected_files=['current_garment.usd'], required_level='dependency_closure'
    )
    value['profile'].pop('consumer_id', None)
    value['profile'].pop('consumer_expectation', None)
    _profiles(value, reference)
    if PROFILE_ID in exports:
        require(exports[PROFILE_ID] == value, 'CURRENT_USD_PROFILE_ALREADY_INSTALLED')
    else:
        exports[PROFILE_ID] = value


def _profiles(config, reference):
    require(
        config.get('kind') == KIND and config.get('reference_profile_id') == REFERENCE_ID,
        'CURRENT_USD_PROFILE_INVALID',
    )
    source = profile_from_mapping(reference['profile'])
    target = profile_from_mapping(config['profile'])
    require(
        source.id == REFERENCE_ID
        and source.format == 'obj'
        and source.required_level == 'consumer'
        and (source.consumer_expectation or {}).get('kind') == 'obj_group_meshes'
        and source.coordinates.evidence_id in REFERENCE_CALIBRATIONS,
        'CURRENT_USD_CALIBRATED_OBJ_REFERENCE_REQUIRED',
    )
    require(
        target.id == PROFILE_ID
        and target.format == 'usd'
        and target.required_level == 'dependency_closure'
        and target.consumer_id is None
        and target.consumer_expectation is None
        and source.animation_scope == target.animation_scope == 'none',
        'CURRENT_USD_STATIC_PROFILE_REQUIRED',
    )
    # Preserve both exporters' calibrated numeric choices; do not infer a new
    # axis permutation, fit a scale to the USD, or reuse fixed fixture counts.
    require(source.options == target.options, 'CURRENT_USD_EXPORT_OPTIONS_DIFFER')
    for field in ('unit', 'meters_per_unit', 'scale', 'axes', 'native_axes', 'invert'):
        require(
            getattr(source.coordinates, field) == getattr(target.coordinates, field),
            'CURRENT_USD_COORDINATE_MAPPING_DIFFER',
        )
    require(
        source.coordinates.unit == 'mm'
        and source.coordinates.meters_per_unit == 0.001
        and source.coordinates.scale == 0.001
        and source.options['bExportGarment'] is True
        and source.options['bExportAvatar'] is False
        and source.options['bSingleObject'] is False
        and source.options['bThin'] is True,
        'CURRENT_USD_CALIBRATED_GARMENT_SCOPE_REQUIRED',
    )
    units = source.coordinates.meters_per_unit / source.coordinates.scale
    usd = target.usd_options or {}
    require(
        usd.get('m_bAssignGarment') is True
        and all(
            usd.get(name) is False
            for name in (
                'm_bAssignAvatar',
                'm_bAssignSceneNProp',
                'm_bExportSimulationData',
                'm_bExportStrandData',
            )
        )
        and usd.get('m_garmentPrimPath') == '/Garment'
        and usd.get('m_metersPerUnit') == units,
        'CURRENT_USD_GARMENT_UNIT_SCOPE_REQUIRED',
    )
    require(
        config['binding']['runtime_fingerprint'] == reference['binding']['runtime_fingerprint'],
        'CURRENT_USD_REFERENCE_RUNTIME_MISMATCH',
    )
    return source, target, units


class NativeCurrentUsdRunner:
    def __init__(self, session, config, export_factory):
        self.session = session
        self.config = deepcopy(config)
        self.export_factory = export_factory
        self.reference = deepcopy(session.bridge.domain_profiles['export'][REFERENCE_ID])
        self.source_profile, self.profile, self.units = _profiles(self.config, self.reference)

    def _scope(self):
        observed = self.session.inspect()
        require(
            isinstance(observed, ObservedSnapshot) and observed.source is self.session,
            'CURRENT_USD_NATIVE_SNAPSHOT_REQUIRED',
        )
        value = observed.value
        path = value.get('document_observation', {}).get('active_path')
        require(
            isinstance(path, str) and path not in ('', 'NULL') and Path(path).is_absolute(),
            'EXPORT_UNSAVED_PROJECT_REQUIRES_CHECKPOINT',
        )
        require(
            bool(value.get('patterns'))
            and value.get('instance') == self.session.instance.to_dict()
            and value.get('document_id') == self.session.document_id,
            'CURRENT_USD_CURRENT_GARMENT_REQUIRED',
        )
        return {
            'instance': self.session.instance.to_dict(),
            'document_id': self.session.document_id,
            'document_generation': self.session.document_generation,
            'active_path': path,
            'snapshot_sha256': snapshot_hash(value),
            'runtime_fingerprint': value['runtime_fingerprint'],
        }

    def run(self, payload, *, cancel=lambda: False):
        if set(payload) - {'timeout', 'usd_normals_compatibility'}:
            raise ValueError('EXPORT_PAYLOAD_FIELDS_INVALID')
        compatibility = payload.get('usd_normals_compatibility', False)
        require(type(compatibility) is bool, 'USD_NORMALS_COMPATIBILITY_OPTION_INVALID')
        deadline = time.monotonic() + positive_seconds(payload.get('timeout', 120))
        report = {
            'status': 'failed',
            'complete': False,
            'profile_id': PROFILE_ID,
            'reference_exports': [],
            'usd_export': None,
            'comparison': None,
            'effect_state': 'none',
            'native_started': False,
            'automatic_retry_allowed': False,
            'new_absolute_unit_calibration': False,
        }

        def remaining():
            return positive_seconds(deadline - time.monotonic())

        def cancelled():
            if cancel():
                report.update(status='cancelled', reason_code='CURRENT_USD_CANCELLED')
                return True
            return False

        def record_effects():
            exports = [
                *report['reference_exports'],
                *([report['usd_export']] if report['usd_export'] is not None else []),
            ]
            states = [row.get('effect_state', 'unknown') for row in exports]
            report['effect_state'] = (
                'unknown'
                if 'unknown' in states
                else 'applied'
                if any(state in {'applied', 'partial'} for state in states)
                else 'none'
            )
            report['native_started'] = (
                True
                if any(row.get('native_started') is True for row in exports)
                else None
                if any(row.get('native_started') is None for row in exports)
                else False
            )

        try:
            if cancelled():
                return report
            with self.session.writer():
                require(
                    self.session.evidence_origin == 'md_native',
                    'CURRENT_USD_NATIVE_SESSION_REQUIRED',
                )
                scope = self._scope()
                require(
                    scope['runtime_fingerprint'] == self.config['binding']['runtime_fingerprint'],
                    'CURRENT_USD_RUNTIME_CHANGED',
                )
                reference_handler = self.export_factory(self.session, REFERENCE_ID)
                observer = NativeObjGeometryObserver(
                    self.session,
                    lambda _: reference_handler({'timeout': remaining()}),
                    profile_config=self.reference,
                    limits=LIMITS,
                )

                def sample():
                    count = len(observer.records)
                    report.update(effect_state='unknown', native_started=None)
                    try:
                        acquired = observer(None)
                    finally:
                        if len(observer.records) > count:
                            exported = observer.records[-1]['export']
                            report['reference_exports'].append(exported)
                            record_effects()
                    require(
                        acquired.source is self.session
                        and acquired.evidence['evidence_origin'] == 'md_native',
                        'CURRENT_USD_REFERENCE_PROVENANCE_INVALID',
                    )
                    require(self._scope() == scope, 'CURRENT_USD_DOCUMENT_CHANGED')
                    return acquired.evidence

                before = sample()
                expected = obj_meshes(before['mesh'])
                if cancelled():
                    return report
                values = dict(self.config['binding'])
                for key in ('inactive_fields', 'unavailable_fields'):
                    values[key] = frozenset(values.get(key, ()))
                binding = ReviewedExportBinding(**values)
                fingerprint = runtime_fingerprint(self.session.read('runtime_manifest'))
                options = compile_export_options(
                    self.profile, binding, runtime_fingerprint=fingerprint
                )
                native_binding = self.session.bridge.bindings['api.export_api.ExportUSDW']
                require(
                    native_binding['runtime_fingerprint']
                    == fingerprint
                    == scope['runtime_fingerprint'],
                    'CURRENT_USD_EXPORT_BINDING_STALE',
                )
                # The installed animation route can expose this optional field.
                # Explicitly disable it for this static call without modifying
                # the shared compiler or the original calibration profile.
                cache_field = (
                    native_binding.get('option_fields', {})
                    .get('ImportExportOption', {})
                    .get('bCreateClothCacheAnimation')
                )
                if cache_field is not None:
                    require(cache_field == 'bool', 'CURRENT_USD_CACHE_OPTION_SCHEMA_CHANGED')
                    options[0]['fields']['bCreateClothCacheAnimation'] = False
                root = Path(self.config['output_root']).resolve()
                require(
                    root
                    in tuple(Path(path).resolve() for path in self.session.bridge.output_roots),
                    'EXPORT_ROOT_NOT_APPROVED',
                )
                protected = tuple(
                    {
                        Path(scope['active_path']),
                        *(
                            [Path(self.session.original_path)]
                            if self.session.original_path
                            and self.session.original_path not in ('', 'NULL')
                            else []
                        ),
                    }
                )
                runner = ExportRunner(
                    self.session,
                    output_root=root,
                    binding=binding,
                    runtime_fingerprint=fingerprint,
                    protected_paths=protected,
                    approved_source_roots=tuple(
                        Path(path) for path in self.config.get('approved_source_roots', ())
                    ),
                    inspectors=dict(self.session.bridge.format_inspectors),
                )
                report.update(effect_state='unknown', native_started=None)
                exported = runner.run_bundle(
                    filename=self.profile.expected_files[0],
                    format='usd',
                    expected_files=self.profile.expected_files,
                    required_level='dependency_closure',
                    operation_factory=lambda path: export_operation(self.profile, path, options),
                    metadata={
                        'profile_id': PROFILE_ID,
                        'effective_options': options,
                        'reference_request': before['export_request'],
                        'reference_artifact': before['mesh']['artifact'],
                        'reference_profile_sha256': digest(self.reference),
                        'coordinate_mapping_evidence': self.source_profile.coordinates.evidence_id,
                        'comparison_pending': True,
                    },
                    timeout=remaining(),
                    require_uv=self.profile.require_uv,
                    require_materials=self.profile.require_materials,
                    observed_preconditions=(
                        'calibration_options_explicit',
                        'export_options_validated',
                        'fresh_output_approved',
                    ),
                )
                report['usd_export'] = exported
                report['native_result'] = exported.get('native_result')
                record_effects()
                require(
                    exported.get('complete') is True
                    and exported['verification']['levels'].get('dependency_closure') == 'passed',
                    exported.get('reason_code') or 'CURRENT_USD_EXPORT_INCOMPLETE',
                )
                require(self._scope() == scope, 'CURRENT_USD_DOCUMENT_CHANGED')
                native = exported['native_result']
                command, receipt, reference = observer._authenticated(
                    native['request_id'], 'api.export_api.ExportUSDW', before['scope']
                )
                require(
                    all(
                        native.get(key) == receipt['operation_result'].get(key)
                        for key in (
                            'request_id',
                            'native_started',
                            'transport_state',
                            'api_outcome',
                            'postcondition_state',
                            'effect_state',
                            'result',
                            'artifacts',
                        )
                    ),
                    'CURRENT_USD_SIGNED_RESULT_MISMATCH',
                )
                staging = checked_path(Path(exported['staging_path']), (root,))
                path = checked_path(staging / self.profile.expected_files[0], (staging,))
                actual = command.request_view['operation']
                require(
                    actual['args'] == [str(path), *options], 'CURRENT_USD_SIGNED_OPTIONS_MISMATCH'
                )
                artifact = file_record(path, LIMITS)
                signed_files = receipt['operation_result'].get('artifacts', ())
                for files in (signed_files, exported['verification']['files']):
                    matches = [row for row in files if row.get('path') == str(path)]
                    require(
                        len(matches) == 1 and matches[0].get('sha256') == artifact['sha256'],
                        'CURRENT_USD_SIGNED_ARTIFACT_MISMATCH',
                    )
                if cancelled():
                    return report
                after = sample()
                source_stability = compare_meshes(expected, obj_meshes(after['mesh']), named=True)
                require(
                    file_record(Path(before['mesh']['artifact']['path']), LIMITS)
                    == before['mesh']['artifact'],
                    'CURRENT_USD_REFERENCE_ARTIFACT_CHANGED',
                )
                measured, reader = read_static_usd(
                    path,
                    expected_meters_per_unit=self.units,
                    garment_path=self.profile.usd_options['m_garmentPrimPath'],
                )
                require(reader['artifact'] == artifact, 'CURRENT_USD_ARTIFACT_CHANGED')
                comparison = compare_meshes(expected, measured, allow_vertex_splits=True)
                require(self._scope() == scope, 'CURRENT_USD_DOCUMENT_CHANGED')
                remaining()
                if cancelled():
                    return report
                report.update(
                    status='completed',
                    complete=True,
                    effect_state='applied',
                    native_started=True,
                    postcondition_state='passed',
                    comparison={
                        **comparison,
                        'reader': reader,
                        'signed_usd_request': reference,
                        'source_stability': source_stability,
                        'reference_artifacts': [
                            before['mesh']['artifact'],
                            after['mesh']['artifact'],
                        ],
                        'coordinate_mapping_evidence': self.source_profile.coordinates.evidence_id,
                        'expected_meters_per_unit': self.units,
                    },
                    scope={**scope, 'manual_same_path_reopen_observed': False},
                    artifact_path=str(path),
                    evidence_origin='md_native',
                )
        except Exception as error:
            report.update(
                status='unknown_outcome' if report['effect_state'] == 'unknown' else 'failed',
                complete=False,
                reason_code=getattr(error, 'reason_code', 'CURRENT_USD_EXPORT_FAILED'),
                exception_type=type(error).__name__,
                exception_detail=str(error)[:240],
            )
        if compatibility and report.get('complete') is True:
            from .artifacts.usd_normalization import with_usd_normals_compatibility

            return with_usd_normals_compatibility(
                report, Path(report['artifact_path']), cancel=cancel
            )
        return report
