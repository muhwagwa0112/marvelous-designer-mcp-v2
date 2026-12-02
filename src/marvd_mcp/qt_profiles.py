"""Installer-owned bindings for fixed native Qt routes, never caller selectors."""

from copy import deepcopy
from importlib.resources import files

from .animation_bindings import animation_bindings
from .contracts import runtime_fingerprint
from .shared.codec import digest, loads


def native_qt_bindings(runtime, *, profile_id, retopology_dialog=None):
    fingerprint = runtime_fingerprint(runtime)
    if not fingerprint or runtime.get('md_build') != '2026.1.149.58486':
        raise ValueError('QT_NATIVE_RUNTIME_UNQUALIFIED')
    binding = _retopology_binding(fingerprint, profile_id, retopology_dialog)
    recording = deepcopy(
        animation_bindings(runtime, profile_id='animation-native-qt')[
            'api.utility_api.SetAnimationRecording'
        ]
    )
    recording.update(
        profile_id=profile_id,
        return_rule='VoidReadback',
        required_postconditions=['qt_recording_mode_matches'],
        postcondition_adapter='qt_recording_mode_matches',
        scope='native recording MODE with same-call QAction observation; no solver-running claim',
    )
    recording['contract_sha256'] = digest(
        {k: v for k, v in recording.items() if k != 'contract_sha256'}
    )
    return {'workflow.qt_retopology': binding, 'api.utility_api.SetAnimationRecording': recording}


def measured_retopology_binding(runtime, export, export_api, *, profile_id):
    """Install the observed Qt dialog only with its measured host and native OBJ surface."""
    fingerprint = runtime_fingerprint(runtime)
    measurements = {
        'dc82c540412f7914be8357143fef7daea0adc0c2042acc70d5071e63f0cd0ac3': (
            'retopology_263.json',
            'd585b0497da8860c86a1433b0a11999c932e1065dbffd4b10733a26a52dca52d',
        ),
        '4aa2e6b818d9a928f3cc7b06b07cf6800397818744878a99ce830d67c94c3902': (
            'retopology_263_transport.json',
            'e3cb58a4e541e867e4bee33832a9c0f321f1980bd03ceb754aa739b09489bf0e',
        ),
    }
    if fingerprint not in measurements:
        raise ValueError('QT_RETOPOLOGY_CAPTURE_RUNTIME_MISMATCH')
    filename, expected_digest = measurements[fingerprint]
    record = loads(files('marvd_mcp').joinpath('data', filename).read_bytes())
    if (
        digest(record) != expected_digest
        or fingerprint != record['runtime_fingerprint']
        or runtime.get('md_build') != record['md_build']
        or runtime.get('python_abi') != record['python_abi']
    ):
        raise ValueError('QT_RETOPOLOGY_CAPTURE_RUNTIME_MISMATCH')
    profile = export.get('profile', {})
    options = profile.get('options', {})
    if (
        export_api.get('runtime_fingerprint') != fingerprint
        or export_api.get('function') != 'ExportOBJW'
        or export.get('binding', {}).get('runtime_fingerprint') != fingerprint
        or profile.get('format') != 'obj'
        or profile.get('required_level') != 'consumer'
        or profile.get('require_uv') is not True
        or profile.get('require_materials') is not True
        or options.get('bExportAvatar') is not False
        or options.get('bExportGarment') is not True
        or options.get('bExportFabric') is not True
        or export.get('consumer', {}).get('kind') != 'blender_mesh_import'
    ):
        raise ValueError('QT_RETOPOLOGY_QUALIFIED_OBJ_REQUIRED')
    return {
        'workflow.qt_retopology': _retopology_binding(
            fingerprint, profile_id, record['dialog_capture']['contract']
        )
    }


def _retopology_binding(fingerprint, profile_id, retopology_dialog):
    binding = {
        'profile_id': profile_id,
        'kind': 'workflow',
        'module': None,
        'function': None,
        'workflow': 'qt_retopology',
        'effects': ['scene_read', 'scene_write'],
        'return_rule': 'GetterValue',
        'runtime_fingerprint': fingerprint,
        'preconditions': ['target_resolved'],
        'required_postconditions': ['qt_route_completed'],
        'postcondition_adapter': 'qt_route_completed',
        'invalidates_topology': True,
        'scope': 'native Apply route; applied mesh/UV/material correspondence is observed '
        'separately',
    }
    if retopology_dialog is not None:
        if (
            type(retopology_dialog) is not dict
            or set(retopology_dialog) != {'dialog', 'polygon_count', 'apply'}
            or any(
                type(row) is not dict
                or set(row) != {'object_name', 'class_name'}
                or any(type(value) is not str or not value for value in row.values())
                for row in retopology_dialog.values()
            )
        ):
            raise ValueError('QT_RETOPOLOGY_DIALOG_CAPTURE_INVALID')
        binding['qt_dialog_contract'] = deepcopy(retopology_dialog)
        binding['finalize_action'] = 'actionTopologyReplacePattern'
        binding['whole_document_finalize_action'] = 'actionTopologyReplacePatternAll'
        binding['single_pattern_document_finalize_action'] = 'actionTopologyReplacePatternAll'
        binding['scope'] = (
            'checkpoint-backed explicit whole-document Convert Replace; '
            'subsets require unavailable native topology context targeting; '
            'replacement identities and exported surfaces require observation; '
            'selected-pattern sewing is removed by MD'
        )
    binding['contract_sha256'] = digest(binding)
    return binding
