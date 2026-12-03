"""Register this work order's local qualification candidate; never default cutover.

Run with the candidate's installed Python -I. All bindings are code-owned. A fresh
native runtime match is still required; the generated runtime is expected config.
"""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

from marvd_mcp.animation_bindings import animation_bindings
from marvd_mcp.arrangement_profile import arrangement_binding
from marvd_mcp.avatar_import_profile import avatar_import_binding
from marvd_mcp.bundle import _source_files, compute_server_bundle_digest
from marvd_mcp.config import OFFICIAL_MANIFEST_PATH
from marvd_mcp.export_calibration import (
    FBX_SIGNATURE,
    build_calibration_binding,
    build_usd_calibration_binding,
)
from marvd_mcp.fixture_profiles import fixture_bindings
from marvd_mcp.garment_import_probe import garment_import_binding
from marvd_mcp.geometry_probe import geometry_probe_bindings
from marvd_mcp.geometry_schema_probe import geometry_schema_bindings
from marvd_mcp.install_v3 import (
    rollback_shadow,
    shadow_install,
    verify_shadow_registration_retirement,
)
from marvd_mcp.internal_shape_probe import internal_shape_bindings
from marvd_mcp.native_profiles import build_profile_bindings
from marvd_mcp.sewing_bindings import sewing_bindings
from marvd_mcp.shared.codec import digest, loads
from marvd_mcp.shared.config_codec import load_bridge_config
from marvd_mcp.simulation_inspection import simulation_observation_bindings
from marvd_mcp.simulation_probe import bounded_simulation_binding


def declared_capabilities(value: str | None) -> frozenset[str]:
    """Install-time capability declaration; the profile name never infers one (N08 step 5)."""
    return frozenset(part.strip() for part in str(value or "").split(",") if part.strip())


def _mesh_options(scale, *, garment=True):
    """Explicit reviewed option set; only the documented-unavailable field is omitted."""
    from marvd_mcp.presets.export_profiles import EXPORT_FIELD_TYPES

    options = {name: False for name, kind in EXPORT_FIELD_TYPES.items() if kind == 'bool'}
    options.update(
        bExportGarment=garment,
        bExportAvatar=not garment,
        bSingleObject=False,
        bThin=True,
        bExportFabric=True,
        unifiedTextureSize=2048.0,
        unifiedTextureFillSeamSize=0,
        unifiedTextureBakeMargin=0.0,
        scale=scale,
        axisX=0,
        axisY=1,
        axisZ=2,
        bInvertX=False,
        bInvertY=False,
        bInvertZ=False,
    )
    options.pop('bExportAnimation', None)
    return options


def _outline_recipe_profile(runtime):
    from marvd_mcp.shared.build_qualification import installed_build_contracts

    matches = [
        row
        for row in installed_build_contracts()
        if row.feature == "pattern_2d_linear"
        and row.md_build == runtime.get("md_build")
        and row.python_abi == runtime.get("python_abi")
    ]
    if len(matches) != 1:
        raise ValueError("RECIPE_NATIVE_UNIT_RECORD_AMBIGUOUS_OR_MISSING")
    record = matches[0]
    # Execution independently validates the live executable, API signatures and source contract.
    return {
        "native_unit": loads(record.calibration_json)["unit"],
        "unit_evidence_id": record.evidence_id,
        "pattern_observer": "straight_paths_v1",
        "seam_observer": "seam_inventory_v1",
        "mapping_tolerance_mm": 0.1,
        "tolerance": {},
    }


def _unit_calibration_profile(runtime, blender_exe, output_root):
    """Measured scale mapping for the owned unit fixture (two 100x150mm patterns).

    scale=0.001 was verified by a real Blender import: the OBJ consumer read
    0.3x0.15 m for the fixture spanning 300x150 mm. The consumer expectation is
    fixture-specific by design; this profile is a unit check, not a general export.
    """
    from marvd_mcp.atomic import sha256_file
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.presets.export_profiles import EXPORT_FIELD_TYPES

    options = _mesh_options(0.001)
    return {
        'profile': {
            'id': 'obj_unit_calibration',
            'format': 'obj',
            'coordinates': {
                'unit': 'mm',
                'meters_per_unit': 0.001,
                'scale': 0.001,
                'axes': ['X', 'Y', 'Z'],
                'native_axes': [0, 1, 2],
                'invert': [False, False, False],
                'evidence_id': 'export-consumer-calibration-0ec519b8-objectives',
            },
            'options': options,
            'required_level': 'consumer',
            'require_uv': True,
            'require_materials': True,
            'material_scope': 'current_colorway',
            'expected_files': ['unit_calibration.obj'],
            'consumer_id': 'blender-4.5-obj-consumer',
            'consumer_expectation': {
                'kind': 'fbx_mesh_extents',
                'object_count': 1,
                'total_vertices': 156,
                'extent_multisets': [[0.0, 0.15, 0.3]],
                'tolerance_mm': 0.001,
            },
        },
        'binding': {
            'approval_id': 'md-mcp-work-order-20260921-export-unit-calibration',
            'runtime_fingerprint': runtime_fingerprint(runtime),
            'coordinate_evidence_id': 'export-consumer-calibration-0ec519b8-objectives',
            'option_fields': {
                'ImportExportOption': {
                    name: kind
                    for name, kind in EXPORT_FIELD_TYPES.items()
                    if name != 'bExportAnimation'
                }
            },
            'inactive_fields': [],
            'unavailable_fields': ['bExportAnimation'],
            'unavailable_field_evidence': {
                'bExportAnimation': 'AttributeError observed on the runtime ImportExportOption '
                '(artifacts/host-fixtures/export-runtime-manifest.json)'
            },
        },
        'output_root': str(output_root),
        'consumer': {
            'kind': 'blender_mesh_import',
            'format': 'obj',
            'executable': str(blender_exe),
            'executable_sha256': sha256_file(blender_exe),
            'import_axes': {'forward': 'NEGATIVE_Z', 'up': 'Y'},
            'timeout': 90.0,
        },
    }


def _fbx_unit_calibration_profile(runtime, blender_exe, fbx_addon, output_root):
    """Measured FBX scale mapping for the owned unit fixture.

    scale=0.1 was verified by a real Blender import: the FBX consumer read
    0.1x0.15 m per pattern with centres 0.2 m apart. External-asset closure is
    resolved from the file's own FileName/RelativeFilename properties; UV and
    material values stay unverified, so this profile does not require them.
    """
    from marvd_mcp.artifacts.blender_fbx import addon_digest
    from marvd_mcp.atomic import sha256_file
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.presets.export_profiles import EXPORT_FIELD_TYPES

    evidence_id = 'export-consumer-calibration-0ec519b8-fbx'
    return {
        'profile': {
            'id': 'fbx_unit_calibration',
            'format': 'fbx',
            'coordinates': {
                'unit': 'mm',
                'meters_per_unit': 0.001,
                'scale': 0.1,
                'axes': ['X', 'Y', 'Z'],
                'native_axes': [0, 1, 2],
                'invert': [False, False, False],
                'evidence_id': evidence_id,
            },
            'options': _mesh_options(0.1),
            'required_level': 'consumer',
            'require_uv': False,
            'require_materials': False,
            'material_scope': 'current_colorway',
            'expected_files': ['unit_calibration.fbx'],
            'consumer_id': 'blender-4.5-fbx-consumer',
            'consumer_expectation': {
                'kind': 'fbx_mesh_extents',
                'object_count': 2,
                'total_vertices': 156,
                'extent_multisets': [[0.0, 0.1, 0.15], [0.0, 0.1, 0.15]],
                'pair_separation_mm': 0.2,
                'tolerance_mm': 0.001,
            },
        },
        'binding': {
            'approval_id': 'md-mcp-work-order-20260921-export-unit-calibration-fbx',
            'runtime_fingerprint': runtime_fingerprint(runtime),
            'coordinate_evidence_id': evidence_id,
            'option_fields': {
                'ImportExportOption': {
                    name: kind
                    for name, kind in EXPORT_FIELD_TYPES.items()
                    if name != 'bExportAnimation'
                }
            },
            'inactive_fields': [],
            'unavailable_fields': ['bExportAnimation'],
            'unavailable_field_evidence': {
                'bExportAnimation': 'AttributeError observed on the runtime ImportExportOption '
                '(artifacts/host-fixtures/export-runtime-manifest.json)'
            },
        },
        'output_root': str(output_root),
        'fbx_inspector': {
            'kind': 'blender_binary_fbx',
            'executable': str(blender_exe),
            'executable_sha256': sha256_file(blender_exe),
            'addon_path': str(fbx_addon),
            'addon_sha256': addon_digest(fbx_addon),
            'timeout': 90.0,
        },
        'consumer': {
            'kind': 'blender_mesh_import',
            'format': 'fbx',
            'executable': str(blender_exe),
            'executable_sha256': sha256_file(blender_exe),
            'import_axes': {'forward': '-Z', 'up': 'Y'},
            'timeout': 90.0,
        },
    }


def _current_mesh_measurements(runtime):
    measured = json.loads(
        Path(__file__)
        .with_name('calibration')
        .joinpath('native_mesh_formats_263.json')
        .read_bytes()
    )
    if (runtime['md_build'], runtime['python_abi']) != (
        measured['md_build'],
        measured['python_abi'],
    ):
        raise ValueError('MESH_CALIBRATION_RUNTIME_CHANGED')
    return measured


def _general_mesh_profiles(runtime, blender_exe, fbx_addon, output_root, *, current_fbx=False):
    """Non-fixture export profiles: explicit options, axes and measured scale.

    OBJ compares native pattern identities and the actual exported groups with
    Blender's imported meshes. FBX stops at dependency closure until its consumer
    mapping is qualified.
    """
    from marvd_mcp.artifacts.blender_fbx import addon_digest
    from marvd_mcp.atomic import sha256_file
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.presets.export_profiles import EXPORT_FIELD_TYPES

    option_fields = {
        'ImportExportOption': {
            name: kind for name, kind in EXPORT_FIELD_TYPES.items() if name != 'bExportAnimation'
        }
    }
    unavailable = {
        'bExportAnimation': 'AttributeError observed on the runtime ImportExportOption '
        '(artifacts/host-fixtures/export-runtime-manifest.json)'
    }

    def entry(
        profile_id,
        fmt,
        scale,
        evidence_id,
        expected_file,
        require_uv,
        require_materials,
        fbx_inspector=None,
        garment=True,
    ):
        value = {
            'profile': {
                'id': profile_id,
                'format': fmt,
                'coordinates': {
                    'unit': 'mm',
                    'meters_per_unit': 0.001,
                    'scale': scale,
                    'axes': ['X', 'Y', 'Z'],
                    'native_axes': [0, 1, 2],
                    'invert': [False, False, False],
                    'evidence_id': evidence_id,
                },
                'options': _mesh_options(scale, garment=garment),
                'required_level': 'dependency_closure',
                'require_uv': require_uv,
                'require_materials': require_materials,
                'material_scope': 'current_colorway',
                'expected_files': [expected_file],
            },
            'binding': {
                'approval_id': 'md-mcp-work-order-20260921-export-' + fmt + '-general',
                'runtime_fingerprint': runtime_fingerprint(runtime),
                'coordinate_evidence_id': evidence_id,
                'option_fields': option_fields,
                'inactive_fields': [],
                'unavailable_fields': ['bExportAnimation'],
                'unavailable_field_evidence': unavailable,
            },
            'output_root': str(output_root),
        }
        if fbx_inspector is not None:
            value['fbx_inspector'] = fbx_inspector
        return value

    def fbx_entry(evidence_id):
        return entry(
            'fbx_export',
            'fbx',
            0.1,
            evidence_id,
            'garment.fbx',
            False,
            False,
            {
                'kind': 'blender_binary_fbx',
                'executable': str(blender_exe),
                'executable_sha256': sha256_file(blender_exe),
                'addon_path': str(fbx_addon),
                'addon_sha256': addon_digest(fbx_addon),
                'timeout': 90.0,
            },
        )

    if current_fbx:
        from marvd_mcp.shared.codec import digest

        native = build_calibration_binding(
            runtime, profile_id='fbx_export', function='ExportFBXW', signature=FBX_SIGNATURE
        )
        measured = _current_mesh_measurements(runtime)
        case = measured['cases']['FBX-sewn-fixture']
        if not fbx_addon or not Path(fbx_addon).is_dir():
            raise ValueError('FBX_INSPECTOR_UNAVAILABLE')
        fbx = fbx_entry('md-.263-fbx-' + case['request_id'])
        inspector = fbx['fbx_inspector']
        if (
            case['structure'] != 'passed'
            or case['reference_state'] != 'passed'
            or case['consumer_state'] != 'passed'
            or case['native_bound_comparison_passed'] is not True
            or inspector['executable_sha256'] != measured['blender_sha256']
            or inspector['addon_sha256'] != measured['fbx_addon_sha256']
            or digest(fbx['profile']['options']) != case['import_export_fields_sha256']
        ):
            raise ValueError('FBX_CONSUMER_CALIBRATION_IDENTITY_CHANGED')
        fbx['binding']['option_fields'] = native['option_fields']
        fbx['binding']['unavailable_field_evidence'] = {
            'bExportAnimation': native['observed_signature_source'] + ': AttributeError'
        }
        measurements = {
            'e6c493a60dbaae578d92b3b2d4b63c3f2663ab81f84b4c4ff4552229e6d0dbe7': (
                'motion_fbx_263.json',
                '467cbc69b33f9e43adeec0953c8fcbaffb1ec16119f63d9a463d3772057c4de8',
            ),
            '42ead2fcf22f5f7fd4d096293929e6998ba56c9ebf6d3f0470b36ff3889defc8': (
                'motion_fbx_263_publication.json',
                '9cf88fdc60799a724a1a1003cf782e01f306bc4f6b5bb7277eb8b616371a83f6',
            ),
        }
        measurement = measurements.get(runtime.get('plugin_hash'))
        if measurement is None:
            return {'fbx_export': fbx}
        filename, expected_digest = measurement
        observed = json.loads(
            Path(__file__).with_name('calibration').joinpath(filename).read_bytes()
        )
        if digest(observed) != expected_digest:
            return {'fbx_export': fbx}
        motion = entry(
            'motion_export',
            'fbx',
            0.1,
            'md-.263-avatar-fbx-' + observed['pose_exports'][0]['request_id'],
            'motion.fbx',
            False,
            False,
            garment=False,
        )
        if (
            observed['md_build'] != runtime['md_build']
            or observed['python_abi'] != runtime['python_abi']
            or observed['plugin_hash'] != runtime['plugin_hash']
            or observed['blender_sha256'] != inspector['executable_sha256']
            or observed['options_sha256'] != digest(motion['profile']['options'])
            or observed['world_unit_class_verified'] is not True
            or observed['independent_pose_comparison'] is not True
        ):
            return {'fbx_export': fbx}
        motion['binding']['option_fields'] = native['option_fields']
        motion['binding']['unavailable_field_evidence'] = fbx['binding'][
            'unavailable_field_evidence'
        ]
        result = {'fbx_export': fbx, 'motion_export': motion}
        alembic_rows = [
            row
            for row in runtime.get('modules', {}).get('export_api', {}).get('functions', [])
            if row.get('name') == 'ExportAlembicW'
        ]
        alembic_sigs = (alembic_rows[0].get('signatures') if len(alembic_rows) == 1 else None) or []
        if len(alembic_rows) == 1 and len(alembic_sigs) == 1:
            alembic_native = build_calibration_binding(
                runtime,
                profile_id='alembic_export',
                function='ExportAlembicW',
                signature=alembic_sigs[0],
            )
            alembic = entry(
                'alembic_export',
                'alembic',
                0.1,
                motion['binding']['coordinate_evidence_id'],
                'motion.abc',
                False,
                False,
                garment=False,
            )
            alembic['binding']['option_fields'] = alembic_native['option_fields']
            alembic['binding']['unavailable_field_evidence'] = {
                'bExportAnimation': alembic_native['observed_signature_source'] + ': AttributeError'
            }
            result['alembic_export'] = alembic
        return result

    current_obj = runtime.get('md_build') == '2026.1.263.59265'
    evidence_id = (
        'md-.263-obj-9933aeb5-1399-4d3f-8aea-b95661eb1ad8'
        if current_obj
        else 'export-consumer-calibration-0ec519b8-objectives'
    )
    obj = entry('obj_export', 'obj', 0.001, evidence_id, 'garment.obj', True, True)
    # MD writes named g records for bSingleObject=False. The measured Blender 4.5
    # route needs split_groups to retain those pattern identities. At 0.1/0.15 m
    # dimensions observed float32 error was below 2e-8; 1e-6 also covers OBJ's
    # six-decimal representation. Axis permutations are deliberately not certified.
    obj['profile'].update(
        required_level='consumer',
        consumer_id='blender-obj-pattern-groups',
        consumer_expectation={'kind': 'obj_group_meshes', 'tolerance': 1e-6},
    )
    obj['consumer'] = {
        'kind': 'blender_mesh_import',
        'format': 'obj',
        'executable': str(blender_exe),
        'executable_sha256': sha256_file(blender_exe),
        'import_axes': {'forward': 'NEGATIVE_Y', 'up': 'Z'},
        'split_groups': True,
    }
    if current_obj:
        from marvd_mcp.export_calibration import calibration_options
        from marvd_mcp.shared.codec import canonical_bytes, digest

        native = build_calibration_binding(runtime, profile_id='obj_export')
        fields = calibration_options(native, scale=0.001, axes=(0, 1, 2))['fields']
        measured = json.loads(
            Path(__file__).with_name('calibration').joinpath('canonical_obj_263.json').read_bytes()
        )
        if (
            measured['request_id'] not in evidence_id
            or measured['md_build'] != runtime['md_build']
            or measured['python_abi'] != runtime['python_abi']
            or measured['groups']['passed'] is not True
            or measured['physical_scale_passed'] is not True
            or measured['tolerance'] != obj['profile']['consumer_expectation']['tolerance']
            or measured['blender_import']
            != {
                'format': obj['consumer']['format'],
                'import_axes': obj['consumer']['import_axes'],
                'split_groups': obj['consumer']['split_groups'],
                'normalize_uv': obj['consumer'].get('normalize_uv', False),
            }
            or obj['consumer']['executable_sha256'] != measured['blender_sha256']
            or digest(fields) != measured['option_values_sha256']
            or canonical_bytes(fields) != canonical_bytes(obj['profile']['options'])
        ):
            raise ValueError('OBJ_CONSUMER_CALIBRATION_IDENTITY_CHANGED')
        obj['binding']['option_fields'] = native['option_fields']
        obj['binding']['unavailable_field_evidence'] = {
            'bExportAnimation': native['observed_signature_source'] + ': AttributeError'
        }
        return {'obj_export': obj}
    profiles = {
        'obj_export': obj,
        'fbx_export': fbx_entry('export-consumer-calibration-0ec519b8-fbx'),
        # The motion observation exports the avatar the host loaded, so it needs the reviewed
        # avatar scope (bExportAvatar true with bExportGarment false, the same pairing the
        # simulation silhouette profile requires) at the scale the FBX calibration measured.
        'motion_export': entry(
            'motion_export',
            'fbx',
            0.1,
            'export-consumer-calibration-0ec519b8-fbx',
            'motion.fbx',
            False,
            False,
            garment=False,
        ),
        # Alembic is the animation-carrying format: the same avatar scope exported as .abc is how
        # the observation can ask the host for frame samples instead of one static pose.
        'alembic_export': entry(
            'alembic_export',
            'alembic',
            0.1,
            'export-consumer-calibration-0ec519b8-fbx',
            'motion.abc',
            False,
            False,
            garment=False,
        ),
    }
    return profiles


def _usd_calibration_profile(runtime, output_root):
    """USD calibration profile from the runtime-observed USD option schema.

    ``ExportUSDOption`` is absent from the official option list; the schema and defaults
    here come from the runtime probe (artifacts/host-fixtures/usd-option-probe-20260922.json).
    Only the structure level is claimed: the produced USD file is parsed by the OpenUSD
    inspector, while the export unit/axis consumer mapping stays unqualified.
    """
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.presets.export_profiles import EXPORT_FIELD_TYPES, USD_FIELD_TYPES

    evidence_id = 'usd-option-probe-20260922'
    usd_options = {
        'm_avatarPrimPath': '/Avatar',
        'm_bAssignAvatar': False,
        'm_bAssignGarment': True,
        'm_bAssignSceneNProp': False,
        'm_bExportSimulationData': False,
        'm_bExportStrandData': False,
        'm_garmentPrimPath': '/Garment',
        # measured: scale 0.001 already writes metres, so the stage must declare
        # metres too; declaring millimetres made a consumer read 1000x too small.
        'm_metersPerUnit': 1.0,
        'm_sceneNPropPrimPath': '/SceneAndProp',
        'm_upAxis': 1,
    }
    mesh_fields = {
        name: kind for name, kind in EXPORT_FIELD_TYPES.items() if name != 'bExportAnimation'
    }
    value = {
        'profile': {
            'id': 'usd_export',
            'format': 'usd',
            'coordinates': {
                'unit': 'mm',
                'meters_per_unit': 0.001,
                'scale': 0.001,
                'axes': ['X', 'Y', 'Z'],
                'native_axes': [0, 1, 2],
                'invert': [False, False, False],
                'evidence_id': evidence_id,
            },
            'options': _mesh_options(0.001),
            'usd_options': usd_options,
            'required_level': 'consumer',
            'require_uv': False,
            'require_materials': False,
            'material_scope': 'current_colorway',
            'expected_files': ['unit_calibration.usd'],
            'consumer_id': 'openusd-25-usd-consumer',
            # Measured by usd-core on the corrected artifact: two 78-vertex meshes of
            # 0.1x0.15 m, 0.2 m apart (artifacts/host-fixtures/unit-calibration-e1f1b5f0-
            # 78ae-4b47-b625-3245762b6cce/usd-consumer-measurement.json).
            'consumer_expectation': {
                'kind': 'usd_mesh_extents',
                'object_count': 2,
                'total_vertices': 156,
                'extent_multisets': [[0.0, 0.1, 0.15], [0.0, 0.1, 0.15]],
                'pair_separation_mm': 0.2,
                'tolerance_mm': 0.001,
            },
        },
        'binding': {
            'approval_id': 'md-mcp-work-order-20260921-export-usd-calibration',
            'runtime_fingerprint': runtime_fingerprint(runtime),
            'coordinate_evidence_id': evidence_id,
            'option_fields': {
                'ImportExportOption': mesh_fields,
                'ExportUSDOption': dict(USD_FIELD_TYPES),
            },
            'inactive_fields': [],
            'unavailable_fields': ['bExportAnimation'],
            'unavailable_field_evidence': {
                'bExportAnimation': 'AttributeError observed on the runtime ImportExportOption '
                '(artifacts/host-fixtures/export-runtime-manifest.json)'
            },
        },
        'consumer': {'kind': 'usd_mesh_extents'},
        'output_root': str(output_root),
    }
    if runtime.get('md_build') == '2026.1.263.59265':
        from marvd_mcp.shared.codec import digest

        native = build_usd_calibration_binding(runtime, profile_id='usd_export')
        measured = _current_mesh_measurements(runtime)['cases']['USD-unit-fixture']
        profile = value['profile']
        if (
            measured['canonical_comparison']['passed'] is not True
            or measured['consumer_state'] != 'passed'
            or digest(profile['options']) != measured['import_export_fields_sha256']
            or digest(profile['usd_options']) != measured['usd_fields_sha256']
            or digest(profile['consumer_expectation']) != measured['consumer_expectation_sha256']
        ):
            raise ValueError('USD_CONSUMER_CALIBRATION_IDENTITY_CHANGED')
        evidence = 'md-.263-usd-' + measured['request_id']
        profile['coordinates']['evidence_id'] = evidence
        value['binding'].update(
            coordinate_evidence_id=evidence,
            option_fields=native['option_fields'],
            unavailable_field_evidence={
                'bExportAnimation': native['observed_signature_source'] + ': AttributeError'
            },
        )
    return value


def _advanced_profiles(runtime):
    """Reviewed advanced UI profiles measured on this build.

    * animation_editor_open: fixed menu path 애니메이션 -> Animation Editor (view state only).
    * animation_record_on / _off: one exact control click on the Animation Editor record
      toggle, carrying the installer-owned target state the semantic observer checks.
    All three declare scene_read only: they change view/application mode, never the document.
    """
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.shared.codec import digest

    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError('ADVANCED_RUNTIME_UNRESOLVED')

    def workflow_binding(workflow, preconditions, scope):
        value = {
            'kind': 'workflow',
            'module': None,
            'function': None,
            'workflow': workflow,
            'effects': ['scene_read'],
            'paths': [],
            'preconditions': list(preconditions),
            'runtime_fingerprint': fingerprint,
            'scope': scope,
        }
        value['contract_sha256'] = digest(value)
        return value

    def profile(
        name,
        profile_id,
        ui_action,
        selector,
        ui_constants,
        postcondition,
        preconditions,
        workflow,
        scope,
        observer,
        precondition_observer,
    ):
        return {
            'contract': {
                'name': name,
                'profile': profile_id,
                'route': 'ui',
                'ui_action': ui_action,
                'selector': selector,
                'argument_types': {},
                'ui_constants': ui_constants,
                'dialog_classification': 'none',
                'postcondition': postcondition,
                'binding': workflow_binding(workflow, preconditions, scope),
            },
            'semantic_observer': observer,
            'precondition_observer': precondition_observer,
        }

    # Measured 2026-09-22 through the Animation Editor observation; the click resolves this
    # exact control identity and the semantic observer reads the resulting CheckBox state.
    record_selector = {
        'automation_id': (
            'MVSingleApplication.TitleFrame.CloUICommon::Frame.CloUICommon::Frame.CLO.'
            'centralWg.DummyDockingWindow.Animation Editor.QSplitter.QWidget.'
            'ControlPanel.action_RecordAnimation'
        ),
        'control_type': 'CheckBox',
    }
    record_scope = (
        'reviewed single control click on the Animation Editor record toggle: '
        'application mode only, no document change, no simulation, no cache'
    )
    editor = profile(
        'ui.animation_editor_open',
        'animation_editor_open',
        'menu_path',
        {'menu_path': [['애니메이션'], ['Animation Editor']]},
        None,
        'animation_editor_observed',
        ['animation_editor_state_observed'],
        'animation_editor_open',
        'reviewed menu path only: opens the Animation Editor and observes its inventory',
        'animation_editor_v1',
        'animation_editor_v1_preconditions',
    )
    record_on = profile(
        'ui.animation_record_on',
        'animation_record_on',
        'control_click',
        dict(record_selector),
        {'target_state': 1},
        'animation_record_target_state_observed',
        ['animation_record_toggle_ready'],
        'animation_record_toggle',
        record_scope,
        'animation_record_v1',
        'animation_record_v1_preconditions',
    )
    record_off = profile(
        'ui.animation_record_off',
        'animation_record_off',
        'control_click',
        dict(record_selector),
        {'target_state': 0},
        'animation_record_target_state_observed',
        ['animation_record_toggle_ready'],
        'animation_record_toggle',
        record_scope,
        'animation_record_v1',
        'animation_record_v1_preconditions',
    )
    return {
        'animation_editor_open': editor,
        'animation_record_on': record_on,
        'animation_record_off': record_off,
    }


def register(args):
    root = Path(__file__).resolve().parents[1]
    candidate = args.candidate.resolve(strict=True)
    if (
        not candidate.is_relative_to(root / 'artifacts')
        or re.fullmatch(r'[a-z][a-z0-9-]{0,30}', args.profile) is None
    ):
        raise ValueError('Invalid candidate/profile scope')
    build = loads((candidate / 'build-result.json').read_bytes())
    if Path(sys.executable).resolve() != Path(build['python']).resolve():
        raise ValueError('Use the exact installed candidate interpreter')
    if compute_server_bundle_digest(candidate) != compute_server_bundle_digest():
        raise ValueError('Installed package differs from candidate snapshot')
    runtime = loads(args.runtime.read_bytes())
    files, _ = _source_files(None)
    runtime['plugin_hash'] = digest(
        {
            name: hashlib.sha256(value).hexdigest()
            for name, value in files.items()
            if name.endswith('.py')
        }
    )
    official = loads(OFFICIAL_MANIFEST_PATH.read_bytes())
    bindings = build_profile_bindings(official, runtime, profile_id=args.profile)
    for builder in (
        fixture_bindings,
        geometry_probe_bindings,
        geometry_schema_bindings,
        internal_shape_bindings,
        simulation_observation_bindings,
        animation_bindings,
    ):
        bindings.update(builder(runtime, profile_id=args.profile))
    bindings.update(
        sewing_bindings(
            runtime, profile_id=args.profile, capabilities=declared_capabilities(args.capabilities)
        )
    )
    bindings['api.export_api.ExportOBJW'] = build_calibration_binding(
        runtime, profile_id=args.profile
    )
    bindings['api.export_api.ExportFBXW'] = build_calibration_binding(
        runtime, profile_id=args.profile, function='ExportFBXW', signature=FBX_SIGNATURE
    )
    bindings['api.export_api.ExportUSDW'] = build_usd_calibration_binding(
        runtime, profile_id=args.profile
    )
    bindings['api.import_api.ImportZpac'] = garment_import_binding(
        runtime, profile_id=args.profile
    )[0]
    bindings['api.import_api.ImportAvatar'] = avatar_import_binding(
        runtime, profile_id=args.profile
    )[0]
    bindings['api.pattern_api.SetArrangement'] = arrangement_binding(
        runtime, profile_id=args.profile
    )
    bindings.update(
        bounded_simulation_binding(official, runtime, profile_id=args.profile, max_call_steps=16)[
            'bindings'
        ]
    )
    (candidate / 'expected-runtime.json').write_text(
        json.dumps(
            {'kind': 'expected_configuration_requires_fresh_native_match', 'runtime': runtime},
            indent=2,
        ),
        encoding='utf-8',
    )
    (candidate / 'native-bindings.json').write_text(
        json.dumps(bindings, indent=2), encoding='utf-8'
    )
    pointer = root / 'artifacts/current-deployment-path.txt'
    if pointer.exists():
        old = loads(Path(pointer.read_text(encoding='utf-8').strip()).read_bytes())
        config = load_bridge_config(old['sidecar_path'])
        old_bindings = loads(
            (Path(old['wrapper_path']).parent / 'native_bindings.json').read_bytes()
        )
        if any('external' in value.get('effects', []) for value in old_bindings.values()):
            raise ValueError('External profiles require their own retirement procedure')
        database = Path(config['state_root']) / 'state-v3.sqlite3'
        if not database.is_file():
            # A prior deployment that never reached a session has no durable state,
            # so it cannot hold writers or unsettled requests. Record the absence
            # rather than treating an unreadable path as an empty database.
            prior_state = {'database_present': False, 'writers': 0, 'unsettled_requests': 0}
        else:
            connection = sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)
            try:
                writers = connection.execute('SELECT COUNT(*) FROM writers').fetchone()[0]
                # An instance that went through a signed operator recovery is already
                # retired: it can never claim another writer, and its preserved unknown
                # request is evidence, not in-flight work. Only unsettled requests of
                # live instances block a new namespace.
                unsettled = connection.execute(
                    "SELECT COUNT(*) FROM requests WHERE state NOT IN ('responded','cancelled') "
                    "AND instance_key NOT IN (SELECT instance_key FROM retired_instances)"
                ).fetchone()[0]
                retired_instances = connection.execute(
                    'SELECT COUNT(*) FROM retired_instances'
                ).fetchone()[0]
            finally:
                connection.close()
            if writers or unsettled:
                raise ValueError('Unsettled prior deployment; no namespace bypass')
            prior_state = {
                'database_present': True,
                'writers': writers,
                'unsettled_requests': unsettled,
                'retired_instances': retired_instances,
            }
        if args.prior_registration_evidence is None:
            rollback = rollback_shadow(Path(old['backup_path']))
        else:
            # The Codex application also owns config.toml and rewrites unrelated
            # settings, so a whole-file restore can no longer succeed there. The
            # recorded retirement is re-verified against the current host bytes
            # instead of trusted: plugin settings carry no dispatcher entry and the
            # MCP table for this deployment is gone from a still-valid config file.
            rollback = verify_shadow_registration_retirement(args.prior_registration_evidence, old)
        rollback['prior_state'] = prior_state
        (candidate / 'prior-config-rollback.json').write_text(
            json.dumps(rollback, indent=2), encoding='utf-8'
        )
    fixtures = root / 'artifacts/host-fixtures'
    profiles = {
        'export': {
            'project_archive': {
                'kind': 'project_zprj',
                'output_root': str(fixtures),
                'filename': 'project.zprj',
                'required_level': 'structure',
            },
            'obj_unit_calibration': _unit_calibration_profile(runtime, args.blender, fixtures),
            'fbx_unit_calibration': _fbx_unit_calibration_profile(
                runtime, args.blender, args.blender_addon, fixtures
            ),
            'usd_export': _usd_calibration_profile(runtime, fixtures),
            **_general_mesh_profiles(runtime, args.blender, args.blender_addon, fixtures),
        }
    }
    profiles['recipe'] = {'outline_recipe': _outline_recipe_profile(runtime)}
    profiles['advanced'] = _advanced_profiles(runtime)
    if args.route_captures is not None:
        # Installer-captured reviewed UI routes (menu -> form -> confirm), reviewed before
        # registration.
        from marvd_mcp.contracts import runtime_fingerprint
        from marvd_mcp.reviewed_route import route_profiles

        routed, blocked = route_profiles(
            runtime_fingerprint(runtime), loads(args.route_captures.read_bytes())
        )
        profiles['advanced'].update(routed)
        if blocked:
            print(json.dumps({'reviewed_routes_blocked': blocked}), file=sys.stderr)
    installed = shadow_install(
        destination=Path(os.environ['LOCALAPPDATA'])
        / 'MarvD/MCP'
        / ('v3-workorder-' + args.profile),
        artifact_root=root / 'artifacts/host-fixtures',
        native_bindings=bindings,
        profile_id=args.profile,
        register=True,
        allow_local_edits=False,
        domain_profiles=profiles,
    )
    for name, value in [
        ('current-deployment-path.txt', installed['deployment_path']),
        ('current-python-path.txt', str(Path(sys.executable).resolve())),
        ('current-candidate-path.txt', str(candidate)),
    ]:
        (root / 'artifacts' / name).write_text(value, encoding='utf-8')
    print(
        json.dumps(
            {
                'deployment': installed['deployment_path'],
                'bundle_id': installed['bundle_id'],
                'registered_readonly': True,
                'host_refresh_required': True,
            }
        )
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--profile', required=True)
    parser.add_argument('--route-captures', type=Path, default=None)
    parser.add_argument(
        '--capabilities',
        default='',
        help='comma-separated manifest capabilities the profile declares; '
        'a name prefix never grants a capability',
    )
    parser.add_argument(
        '--blender',
        type=Path,
        default=Path('C:/Program Files/Blender Foundation/Blender 4.5/blender.exe'),
    )
    parser.add_argument(
        '--prior-registration-evidence',
        type=Path,
        help='verified retirement evidence for the current deployment registration',
    )
    parser.add_argument(
        '--blender-addon',
        type=Path,
        default=Path(
            'C:/Program Files/Blender Foundation/Blender 4.5/4.5/scripts/addons_core/io_scene_fbx'
        ),
    )
    register(parser.parse_args())
