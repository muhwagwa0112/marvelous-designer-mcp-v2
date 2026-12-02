"""Install the resident MD bridge beside existing registrations.

Without --runtime this installs a read-only discovery bundle. With an actual
runtime manifest it installs the existing reviewed native domain bindings.
The native hook product binds only this installation's generated wrapper.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'src'))

from marvd_mcp.atomic import atomic_write_bytes, atomic_write_json  # noqa: E402
from marvd_mcp.bundle import install_plugin_bundle  # noqa: E402
from marvd_mcp.install_v3 import _protect_state  # noqa: E402
from marvd_mcp.security import load_or_create_secret  # noqa: E402
from marvd_mcp.shared.codec import loads  # noqa: E402
from scripts.build_win32_bootstrap import build_native_bootstrap  # noqa: E402


def install(
    *,
    destination,
    qt_dependencies,
    executable,
    registration,
    runtime=None,
    retopology_dialog=None,
    consumers=None,
    qt_sdk_path=None,
    host_cadence=None,
    plugin_title=None,
    generated_inputs=None,
):
    from scripts.prepare_final_policy import _consumers, _normalize_consumers, build_policy

    if generated_inputs is not None and runtime is None:
        raise ValueError('GENERATED_INSTALLATION_REQUIRES_ACTUAL_RUNTIME')
    resolved_consumers = None
    if runtime is not None:
        resolved_consumers = _normalize_consumers(_consumers() if consumers is None else consumers)
    elif consumers is not None:
        _normalize_consumers(consumers)
    root = Path(destination).resolve()
    executable, registration = (
        Path(executable).resolve(strict=True),
        Path(registration).resolve(strict=True),
    )
    from marvd_mcp.process import find_md_instances

    if any(
        Path(instance.get('exe') or '').resolve() == executable for instance in find_md_instances()
    ):
        raise RuntimeError(
            'MD_MUST_BE_CLOSED_FOR_INSTALL: the running app rewrites its plug-in registry on exit'
        )
    anchor = root / 'deployments' / str(uuid.uuid4())
    state = anchor / 'state' / 'v3'
    state.mkdir(parents=True)
    if not _protect_state(state):
        raise ValueError('INSTALL_STATE_ACL_REQUIRED')
    secret = state / 'secret-v3.bin'
    load_or_create_secret(secret)
    if not _protect_state(secret):
        raise ValueError('INSTALL_SECRET_ACL_REQUIRED')
    bindings, profiles = None, None
    outputs = root / 'outputs'
    outputs.mkdir(parents=True, exist_ok=True)
    if qt_sdk_path is None:
        sdk = root / 'qt-sdk/6.10.3/msvc2022_64'
        qt_sdk_path = sdk if (sdk / 'lib/Qt6Core.lib').is_file() else None
    output_roots = [outputs]
    if runtime is not None:
        from marvd_mcp.qt_profiles import native_qt_bindings

        compiled = build_policy(runtime, root, resolved_consumers)
        bindings, profiles = compiled['bindings'], compiled['domain_profiles']
        bindings.update(
            native_qt_bindings(
                runtime, profile_id='final-candidate', retopology_dialog=retopology_dialog
            )
        )
        cloth_cache_fields = [
            field
            for option in runtime.get('option_types', [])
            if option.get('name') == 'ImportExportOption'
            for field in option.get('fields', [])
            if field.get('name') == 'bCreateClothCacheAnimation'
            and field.get('default_observed') is True
            and field.get('runtime_type') == 'bool'
        ]
        if 'usd_export' in profiles['export'] and len(cloth_cache_fields) == 1:
            from copy import deepcopy

            # A distinct current-document cache profile. The original fixed
            # calibration consumer and its expected geometry stay unchanged.
            cache = deepcopy(profiles['export']['usd_export'])
            cache['profile'].update(
                id='usd_animation_cache',
                animation_scope='cloth_cache',
                expected_files=['current_animation.usd'],
                required_level='dependency_closure',
            )
            cache['profile'].pop('consumer_id', None)
            cache['profile'].pop('consumer_expectation', None)
            cache.pop('consumer', None)
            cache['profile']['options']['bCreateClothCacheAnimation'] = True
            # This profile observes recorded geometry; material exports remain
            # the separate static profiles. Do not ask MD to add a shader graph
            # to the local authored-mesh cache.
            cache['profile']['options']['bExportFabric'] = False
            cache['binding']['option_fields']['ImportExportOption'][
                'bCreateClothCacheAnimation'
            ] = 'bool'
            from marvd_mcp.shared.codec import digest

            usd_binding = bindings['api.export_api.ExportUSDW']
            usd_binding['option_fields']['ImportExportOption']['bCreateClothCacheAnimation'] = (
                'bool'
            )
            usd_binding['contract_sha256'] = digest(
                {key: value for key, value in usd_binding.items() if key != 'contract_sha256'}
            )
            # MD's simulation-data option adds a static SimMesh with CLO cloth
            # properties. Recorded points are controlled independently by the
            # cloth-cache flag; request only those animation meshes here.
            cache['profile']['usd_options'].update(
                m_bExportSimulationData=False,
                m_bAssignAvatar=False,
                m_bAssignGarment=True,
                m_bAssignSceneNProp=False,
            )
            profiles['export']['usd_animation_cache'] = cache
            profiles['animation']['record_current'] = {
                'kind': 'native_current_animation',
                'export_profile_id': 'usd_animation_cache',
            }
        if {'obj_export', 'usd_export'} <= profiles['export'].keys():
            from marvd_mcp.current_usd_export import install_current_usd_profile

            install_current_usd_profile(profiles)
        output_roots.extend(Path(path) for path in compiled['inventory']['artifact_roots'])
        if retopology_dialog is not None and 'obj_export' in profiles['export']:
            profiles['advanced']['native_retopology'] = {
                'kind': 'native_retopology',
                'export_profile_id': 'obj_export',
            }
        from marvd_mcp.native_motion_profiles import install_external_motion_profiles
        from scripts.prepare_final_policy import _refresh_lifecycle_inventory

        install_external_motion_profiles(runtime, bindings, profiles)
        if host_cadence is not None:
            from fractions import Fraction

            from marvd_mcp.contracts import runtime_fingerprint
            from marvd_mcp.qt_recording_observer import NativeQtRecordingReader
            from marvd_mcp.shared.protocol import sha256, signed

            # This is the existing signed prior-measurement profile format.
            # The local installer caller supplies a measurement, never a native
            # success flag. Actual runtime readers revalidate cadence and rate.
            prior = loads(json.dumps(host_cadence))
            measurement = prior.get('measurement', {})
            sha256(measurement.get('cache_sha256'))
            rate = Fraction(prior['fps_numerator'], prior['fps_denominator'])
            step = NativeQtRecordingReader._sample_cadence(
                measurement.get('time_samples_seconds'), rate
            )
            if (
                prior.get('scope') != 'measured_host_recording_cadence'
                or prior.get('runtime_fingerprint') != runtime_fingerprint(runtime)
                or prior.get('qt_version') != '6.10.3'
                or rate <= 0
                or step is None
                or prior.get('sample_every_frames') != step
                or not prior.get('evidence_id')
            ):
                raise ValueError('HOST_CADENCE_MEASUREMENT_MISMATCH')
            profiles['animation']['motion_load']['host_cadence'] = signed(
                prior, load_or_create_secret(secret)
            )
            profiles['animation']['external_motion'].pop('cadence_profile', None)
        if generated_inputs is not None:
            from marvd_mcp.generated_installation_inputs import merge_generated_profile_inputs

            profiles = merge_generated_profile_inputs(
                runtime, bindings, profiles, generated_inputs, output_roots=output_roots
            )
            compiled['domain_profiles'] = profiles
        _refresh_lifecycle_inventory(compiled['inventory'], profiles)
        atomic_write_json(anchor / 'policy-inventory.json', compiled['inventory'])
    record = install_plugin_bundle(
        root / 'bundles',
        sidecar_path=anchor / 'bridge-v3.json',
        state_root=state,
        artifact_roots=output_roots,
        secret_ref='file:' + str(secret),
        profile_id='core' if runtime is None else 'final-candidate',
        source_root=REPO,
        plugin_title=plugin_title,
        native_bindings=bindings,
        domain_profiles=profiles,
        qt_dependency_root=qt_dependencies,
        python_stable_abi_dll=executable.parent / 'python3.dll',
    )
    existing = registration.read_bytes()
    settings = json.loads(existing.decode('utf-8-sig'))
    matches = [
        row
        for row in settings.get('plugins', [])
        if row.get('m_PlugInTitle') == record['plugin_title']
    ]
    if len(matches) > 1:
        raise ValueError('BACKGROUND_REGISTRATION_AMBIGUOUS')
    source = Path(record['wrapper_path']).as_posix()
    if matches:
        row = matches[0]
        old = Path(row.get('m_SourcePath') or row.get('m_PlugInFileName') or '').resolve()
        if not old.is_relative_to(root / 'bundles'):
            raise ValueError('EXISTING_PLUGIN_REGISTRATION_PROTECTED')
        row['m_SourcePath'] = row['m_PlugInFileName'] = source
    else:
        rows = settings.setdefault('plugins', [])
        menu = (
            rows[0].get('m_BaseMenuTreeByObjectName') if rows else None
        ) or '플러그인 / 플러그인'
        rows.append(
            {
                'm_AddingPositionIndex': 1,
                'm_BaseMenuTreeByObjectName': menu,
                'm_PlugInFileName': source,
                'm_PlugInIconFileName': '',
                'm_PlugInTitle': record['plugin_title'],
                'm_SourcePath': source,
                'm_SourceType': 'script',
            }
        )
    atomic_write_bytes(anchor / 'registration.before.json', existing)
    atomic_write_json(registration, settings)
    installed_registration = registration.read_bytes()
    try:
        record['native_bootstrap_binding'] = str(
            build_native_bootstrap(
                wrapper_path=Path(record['wrapper_path']),
                sidecar_path=Path(record['sidecar_path']),
                registration_path=registration,
                executable_path=executable,
                output_root=root / 'native-bootstrap',
                qt_sdk_path=qt_sdk_path,
            )
        )
    except Exception:
        if registration.read_bytes() == installed_registration:
            atomic_write_bytes(registration, existing)
        raise
    record['registration_path'] = str(registration)
    record['broker_root'] = str(root / 'broker')
    record.update(key_provisioned=True, acl_configured=True, registration_performed=True)
    record['deployment_path'] = str(anchor / 'deployment.json')
    atomic_write_json(anchor / 'deployment.json', record)
    atomic_write_json(root / 'deployment.json', record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--destination',
        type=Path,
        default=Path(os.environ['LOCALAPPDATA']) / 'MarvD/MCP/background-goal',
    )
    parser.add_argument('--qt-dependencies', type=Path, default=REPO / '.venv/Lib/site-packages')
    parser.add_argument(
        '--executable',
        type=Path,
        default=Path('C:/Program Files/Marvelous Designer Personal/MarvelousDesigner_Personal.exe'),
    )
    parser.add_argument(
        '--registration',
        type=Path,
        default=Path('C:/Users/Public/Documents/MarvelousDesigner/Plugins/pluginSettings.json'),
    )
    parser.add_argument('--runtime', type=Path)
    parser.add_argument(
        '--generated-inputs',
        type=Path,
        help=(
            'Exact measured generated profiles for the installed source bundle; requires --runtime'
        ),
    )
    parser.add_argument('--retopology-dialog', type=Path)
    parser.add_argument('--consumers', type=Path)
    parser.add_argument('--qt-sdk', type=Path)
    parser.add_argument(
        '--plugin-title', help='Distinct signed title for an isolated v3 installation'
    )
    parser.add_argument(
        '--host-cadence-job',
        help=(
            'Authenticate a completed recording component of the current installation '
            'for cadence calibration'
        ),
    )
    parser.add_argument(
        '--host-cadence-deployment',
        type=Path,
        help=(
            'Explicit source deployment for the measured cadence job; '
            'the new runtime must still match'
        ),
    )
    args = parser.parse_args()
    host_cadence = None
    if args.host_cadence_deployment is not None and not args.host_cadence_job:
        parser.error('--host-cadence-deployment requires --host-cadence-job')
    if args.host_cadence_job:
        if args.runtime is None:
            parser.error('--host-cadence-job requires --runtime')
        from marvd_mcp.recording_calibration import load_recording_calibration

        host_cadence = load_recording_calibration(
            args.host_cadence_deployment or args.destination / 'deployment.json',
            args.host_cadence_job,
        )
    consumers = None
    if args.consumers is not None:
        from scripts.prepare_final_policy import _normalize_consumers

        provided = loads(args.consumers.read_bytes())
        if provided is None:
            raise ValueError('CONSUMER_INPUT_INVALID: explicit JSON null is not omission')
        consumers = _normalize_consumers(provided)
    record = install(
        destination=args.destination,
        qt_dependencies=args.qt_dependencies,
        executable=args.executable,
        registration=args.registration,
        runtime=loads(args.runtime.read_bytes()) if args.runtime else None,
        retopology_dialog=loads(args.retopology_dialog.read_bytes())
        if args.retopology_dialog
        else None,
        consumers=consumers,
        qt_sdk_path=args.qt_sdk,
        plugin_title=args.plugin_title,
        host_cadence=host_cadence,
        generated_inputs=loads(args.generated_inputs.read_bytes())
        if args.generated_inputs
        else None,
    )
    print(record['deployment_path'])


if __name__ == '__main__':
    main()
