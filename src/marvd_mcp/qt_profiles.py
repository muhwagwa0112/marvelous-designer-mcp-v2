"""Installer-owned bindings for fixed native Qt routes, never caller selectors."""

from copy import deepcopy

from .animation_bindings import animation_bindings
from .contracts import runtime_fingerprint
from .shared.codec import digest


def native_qt_bindings(runtime, *, profile_id, retopology_dialog=None):
    fingerprint = runtime_fingerprint(runtime)
    if not fingerprint or runtime.get('md_build') != '2026.1.149.58486':
        raise ValueError('QT_NATIVE_RUNTIME_UNQUALIFIED')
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
