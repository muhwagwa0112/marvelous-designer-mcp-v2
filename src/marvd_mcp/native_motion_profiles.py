"""Compose existing export, simulation and animation contracts without probing MD."""

import math
from copy import deepcopy

from .contracts import runtime_fingerprint
from .native_animation_cache import CACHE_OBSERVER, USD_CACHE_READER
from .native_animation_recording import RECORDING_OBSERVER
from .shared.codec import digest

CONTINUITY_CONTRACT = 'simulation_split_call_continuity_v1'


def validate_simulation_continuity_receipt(receipt, *, runtime):
    """Validate a signed split-call Simulate continuity receipt strictly against ``runtime``."""
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError('SIMULATION_CONTINUITY_RUNTIME_UNRESOLVED')
    if type(receipt) is not dict:
        raise ValueError('SIMULATION_CONTINUITY_RECEIPT_INVALID')
    supplied_sha = receipt.get('receipt_sha256')
    body = {key: value for key, value in receipt.items() if key != 'receipt_sha256'}
    if type(supplied_sha) is not str or not supplied_sha or digest(body) != supplied_sha:
        raise ValueError('SIMULATION_CONTINUITY_RECEIPT_TAMPERED')
    if (
        receipt.get('contract') != CONTINUITY_CONTRACT
        or receipt.get('runtime_fingerprint') != fingerprint
        or receipt.get('md_build') != runtime.get('md_build')
        or receipt.get('quality_pair') != [0, 0]
        or receipt.get('same_vertex_count') is not True
        or receipt.get('same_face_topology') is not True
        or receipt.get('passed') is not True
    ):
        raise ValueError('SIMULATION_CONTINUITY_RECEIPT_UNQUALIFIED')
    max_delta = receipt.get('max_delta_mm')
    tolerance = receipt.get('tolerance_mm')
    if (
        type(max_delta) not in (int, float)
        or type(tolerance) not in (int, float)
        or not math.isfinite(max_delta)
        or not math.isfinite(tolerance)
        or max_delta < 0
        or tolerance < 0
        or max_delta > tolerance
    ):
        raise ValueError('SIMULATION_CONTINUITY_DELTA_EXCEEDED')
    return deepcopy(receipt)


def install_observed_settling_lifecycle_profile(runtime, bindings, profiles, continuity_receipt):
    """Install the full-lifecycle ``observed_settling`` profile once continuity is proved."""
    if continuity_receipt is None:
        return
    validated = validate_simulation_continuity_receipt(continuity_receipt, runtime=runtime)
    required_caps = (
        'api.utility_api.Simulate',
        'api.utility_api.GetSimulationQuality',
        'api.utility_api.SetSimulationQuality',
        'api.export_api.ExportOBJW',
        'workflow.checkpoint',
    )
    if not all(cap in bindings for cap in required_caps):
        return
    if 'obj_export' not in profiles.get('export', {}):
        return
    profiles.setdefault('simulation', {})['observed_settling_lifecycle'] = {
        'kind': 'observed_settling_lifecycle',
        'roles': {
            'simulate': 'api.utility_api.Simulate',
            'get_quality': 'api.utility_api.GetSimulationQuality',
            'set_quality': 'api.utility_api.SetSimulationQuality',
        },
        'runtime': {
            'md_build': runtime.get('md_build'),
            'runtime_fingerprint': validated['runtime_fingerprint'],
            'quality_pair': [0, 0],
        },
        'profile': {
            'id': 'observed_settling_lifecycle',
            'mode': 'observed_settling',
            'quality_pair': [0, 0],
            'continuity_verified': True,
            'continuity_evidence': validated,
            'max_steps': 280,
            'slice_steps': 14,
            'convergence_mm': 0.05,
        },
        'arrangement_observer': 'native_arrangement_clearance_v1',
        'geometry_observer': 'signed_garment_obj_v1',
        'collision_observer': 'signed_avatar_surface_and_self_collision',
        'export_profile_id': 'obj_export',
        'timeout': 120,
    }


def install_measured_settling_profile(runtime, bindings, profiles):
    """Pair the measured garment-only exporter with the bounded .263 CPU contract."""
    from .simulation_quality import GETTER, MEASURED_BUILD, measured_cpu_control

    if runtime.get('md_build') != MEASURED_BUILD:
        return
    simulate = bindings.get('api.utility_api.Simulate', {})
    export = profiles['export'].get('obj_export', {})
    if not (
        simulate.get('max_call_steps') == 1
        and simulate.get('postcondition_adapter') == 'fixed_steps_completed'
        and GETTER in bindings
        and 'workflow.checkpoint' in bindings
        and 'api.export_api.ExportOBJW' in bindings
        and export.get('binding', {}).get('runtime_fingerprint') == simulate['runtime_fingerprint']
        # All 38 fields from the .263 no-op and one-step garment OBJ measurements.
        and digest(export.get('profile', {}).get('options', {}))
        == 'a02022bce6d532e87af7bd02742f6da6be5b2893b08151295ec8513b04387f90'
        and simulate.get('simulation_build_qualification')
        == measured_cpu_control(runtime)['binding']
    ):
        return
    profiles['simulation']['settle_current'] = {
        'kind': 'native_settling',
        'export_profile_id': 'obj_export',
        'timeout': 120,
    }


def install_external_motion_profiles(runtime, bindings, profiles):
    from .static_avatar_import import install_static_avatar_profile

    install_static_avatar_profile(runtime, bindings, profiles)
    from .simulation_quality import (
        GETTER,
        MEASURED_BUILD,
        SETTER,
        build_simulation_quality_bindings,
    )

    if GETTER in bindings:
        profile_id = bindings.get(SETTER, {}).get('profile_id', 'final-candidate')
        bindings.update(build_simulation_quality_bindings(runtime, bindings, profile_id=profile_id))
    fingerprint = runtime_fingerprint(runtime)
    for module, function, signature, adapter, effects, preconditions in (
        (
            'pattern_api',
            'SetArrangementPosition',
            'SetArrangementPosition(arg0: int, arg1: int, arg2: int, arg3: int) -> None',
            'arrangement_position_matches',
            ['scene_read', 'scene_write'],
            ['target_resolved'],
        ),
        (
            'export_api',
            'ExportZPacW',
            'ExportZPacW(arg0: str) -> str',
            'artifact_presence',
            ['scene_read', 'scene_write', 'file_write'],
            ['fresh_output_approved'],
        ),
    ):
        rows = [
            row
            for row in runtime.get('modules', {}).get(module, {}).get('functions', [])
            if row.get('name') == function
        ]
        if len(rows) == 1 and rows[0].get('signatures') == [signature]:
            value = {
                'profile_id': 'final-candidate',
                'kind': 'api',
                'module': module,
                'function': function,
                'workflow': None,
                'signature': signature,
                'effects': effects,
                'preconditions': preconditions,
                'required_postconditions': [adapter],
                'postcondition_adapter': adapter,
                'return_rule': 'NonEmptyPath' if module == 'export_api' else 'VoidReadback',
                'runtime_fingerprint': fingerprint,
                'invalidates_topology': False,
            }
            if module == 'export_api':
                value['paths'] = [{'position': 0, 'name': 'arg0', 'direction': 'output'}]
            value['contract_sha256'] = digest(value)
            bindings['api.' + module + '.' + function] = value
    measured = runtime.get('md_build') == MEASURED_BUILD
    if measured:
        install_measured_settling_profile(runtime, bindings, profiles)
    elif 'obj_export' in profiles.get('export', {}) and 'api.utility_api.Simulate' in bindings:
        profiles['simulation']['settle_current'] = {
            'kind': 'native_settling',
            'export_profile_id': 'obj_export',
            'timeout': 120,
        }
    _install_motion_lifecycle(runtime, bindings, profiles, measured=measured)


def install_candidate_motion_lifecycle(runtime, bindings, profiles):
    """Compose a qualification run using only already installed measured V4 bindings."""
    if profiles['animation'].get('record_current', {}).get('qualified_fps') != 30:
        return
    _install_motion_lifecycle(runtime, bindings, profiles, measured=True, prior_job=True)


def _install_motion_lifecycle(runtime, bindings, profiles, *, measured, prior_job=False):
    fingerprint = runtime_fingerprint(runtime)
    required = (
        'Simulate',
        'SetStartAnimationFrame',
        'SetEndAnimationFrame',
        'MoveAnimationFrame',
        'SetAnimationRecording',
        'RunAnimationRecording',
    )
    if (
        any('api.utility_api.' + name not in bindings for name in required)
        or not {'obj_export', 'usd_animation_cache'} <= profiles.get('export', {}).keys()
        or 'motion_load' not in profiles.get('animation', {})
    ):
        return
    source = profiles['animation']['motion_load']
    if (
        source.get('options', {}).get('fields', {}).get('bCreateAvatarJointAnimation') is not True
        or source.get('import_scale_policy') != 'fbx_source_unit_to_native_mm'
    ):
        return
    # Keep both geometry exports in identical native coordinates. No consumer
    # expectation for the earlier rectangular calibration garment applies here.
    for identifier, avatar in (
        ('arrangement_garment_obj', False),
        ('arrangement_avatar_obj', True),
    ):
        value = deepcopy(profiles['export']['obj_export'])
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
        profiles['export'][identifier] = value
    if not measured:
        profiles['simulation']['settle_current']['export_profile_id'] = 'arrangement_garment_obj'
    roles = {
        'simulate': {
            'capability_id': 'api.utility_api.Simulate',
            'parameters': {'steps': 'arg0'},
            'constants': {},
        }
    }
    for role, function in (
        ('set_start_frame', 'SetStartAnimationFrame'),
        ('set_end_frame', 'SetEndAnimationFrame'),
        ('set_current_frame', 'MoveAnimationFrame'),
    ):
        roles[role] = {
            'capability_id': 'api.utility_api.' + function,
            'parameters': {'frame': 'arg0'},
            'constants': {},
        }
    for role, enabled in (('record_start', True), ('record_stop', False)):
        roles[role] = {
            'capability_id': 'api.utility_api.SetAnimationRecording',
            'parameters': {},
            'constants': {'arg0': enabled},
        }
    roles['record_range'] = {
        'capability_id': 'api.utility_api.RunAnimationRecording',
        'parameters': {'start': 'arg0', 'end': 'arg1'},
        'constants': {},
    }
    steps = bindings['api.utility_api.Simulate']['max_call_steps']
    simulate_qual = bindings['api.utility_api.Simulate'].get('simulation_build_qualification')
    cpu_qualified = (
        measured
        and isinstance(simulate_qual, dict)
        and 'api.utility_api.SetSimulationQuality' in bindings
        and 'api.utility_api.GetSimulationQuality' in bindings
    )
    if cpu_qualified:
        roles['set_simulation_quality'] = {
            'capability_id': 'api.utility_api.SetSimulationQuality',
            'parameters': {'quality': 'arg0', 'mode': 'arg1'},
            'constants': {},
        }
        sim_runtime = {
            'runtime_fingerprint': fingerprint,
            'backend': 'cpu',
            'hardware_observed': True,
            'evidence_id': simulate_qual['evidence_id'],
            'settings': [{'role': 'set_simulation_quality', 'values': {'quality': 0, 'mode': 0}}],
        }
        sim_backend = 'cpu'
    else:
        sim_runtime = {
            'runtime_fingerprint': fingerprint,
            'backend': 'current',
            'evidence_id': 'installed-current-solver:' + fingerprint,
            'settings': [],
        }
        sim_backend = 'current'
    profiles['simulation']['external_motion_preview'] = {
        'motion_load_profile': 'motion_load',
        'roles': deepcopy(roles),
        'runtime': sim_runtime,
        'profile': {
            'id': 'external_motion_preview',
            'purpose': 'preview',
            'mode': 'fixed_steps',
            'backend': sim_backend,
            'total_steps': steps,
            'chunk_steps': steps,
            'max_call_steps': steps,
            'timeout': 600,
        },
        'arrangement_observer': {
            'kind': 'matched_motion_obj',
            'garment_export_profile': 'arrangement_garment_obj',
            'avatar_export_profile': 'arrangement_avatar_obj',
        },
        'geometry_observer': {
            'kind': 'native_obj_export',
            'export_profile_id': 'arrangement_garment_obj',
        },
        **({'settings_observer': 'native_simulation_quality_v1'} if cpu_qualified else {}),
    }
    profiles['animation']['external_motion'] = {
        'motion_load_profile': 'motion_load',
        'simulation_profile': 'external_motion_preview',
        'roles': roles,
        'recording_observer': RECORDING_OBSERVER,
        'cache_observer': CACHE_OBSERVER,
        'export_cache_reader': USD_CACHE_READER,
        'export_profile_id': 'usd_animation_cache',
        'cadence_profile': 'record_current',
        'recording_contract': {
            'runtime_fingerprint': fingerprint,
            'fixture_id': 'matched-motion-owned-document',
            'safe_stop_on_failure': True,
            'continuous_chunks_verified': False,
            'topology_policy': 'fixed',
        },
    }
    if prior_job:
        config = profiles['animation']['external_motion']
        del config['cadence_profile']
        alembic_pose_refresh = isinstance(source.get('alembic_export_profile'), dict)
        qualified_cadence = (
            profiles['animation'].get('record_current', {}).get('qualified_fps') == 30
        )
        if measured and cpu_qualified and alembic_pose_refresh and qualified_cadence:
            config.update(requires_cadence_job=True)
        else:
            config.update(requires_cadence_job=True, qualification_only=True)
        return
    # Calibration records its own bounded scene mutation. A later full journey
    # can start again from its original garment with the measured host cadence.
    profiles['animation']['measure_motion_cadence'] = {
        **deepcopy(profiles['animation']['external_motion']),
        'cadence_measurement_only': True,
    }
