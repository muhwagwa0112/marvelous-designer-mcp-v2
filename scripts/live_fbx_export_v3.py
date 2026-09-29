"""Owned fixture: native FBX export -> bounded Blender structure inspection -> restore."""

import argparse
from pathlib import Path
from uuid import uuid4

from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.artifacts.blender_fbx import BlenderFbxInspector, addon_digest
from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.export_calibration import calibration_options
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.scene.snapshots import snapshot_hash
from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.workflows.export import ExportRunner


def run(args):
    if not args.execute or sha256_file(args.fixture) != args.fixture_sha256:
        raise ValueError('Explicit execution and unchanged owned fixture required')
    root = args.output_root.resolve() / ('fbx-export-' + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        'status': 'running',
        'kind': 'actual_MD_FBX_structure_observation',
        'physical_basis_verified': False,
        'consumer_verified': False,
    }

    def persist(phase):
        record['phase'] = phase
        (root / 'journey.json').write_bytes(canonical_bytes(record))
        print(phase, str(root), flush=True)

    def avatars():
        return returned(
            session.call(
                {
                    'kind': 'api',
                    'capability_id': 'api.export_api.GetAvatarCount',
                    'module': 'export_api',
                    'function': 'GetAvatarCount',
                    'workflow': None,
                    'args': [],
                    'kwargs': {},
                }
            )
        )

    try:
        with session.writer():
            before = session.inspect().value
            if before['patterns'] or avatars() != 0:
                raise ValueError('Expected empty original scene')
            original = Path(session.original_path)
            record.update(
                before=before, original_path=str(original), original_sha256=sha256_file(original)
            )
            checkpoint = session.checkpoint({'purpose': 'fbx_export_original'})
            record['checkpoint'] = checkpoint
            persist('checkpoint')
            if not checkpoint['valid']:
                raise ValueError('Original checkpoint invalid')
            imported = session.call(
                compile_open_project(str(args.fixture.resolve())),
                internal_restore=True,
                observed_preconditions=(
                    'project_load_semantics_explicit',
                    'checkpoint_valid',
                    'import_zprj_codec_registered',
                ),
            )
            record['fixture_import'] = imported
            returned(imported)
            session._accept_native_project_path(imported)
            source = session.inspect().value
            if source['patterns_count'] != 2:
                raise ValueError('Expected owned two-pattern fixture')
            binding = context.bridge.bindings['api.export_api.ExportFBXW']
            options = calibration_options(binding, scale=1.0, axes=(0, 1, 2))
            inspector = BlenderFbxInspector(
                executable=args.blender,
                executable_sha256=sha256_file(args.blender),
                addon_path=args.blender_addon,
                addon_sha256=addon_digest(args.blender_addon),
                evidence_root=root / 'blender-evidence',
                timeout=args.blender_timeout,
            )
            runner = ExportRunner(
                session,
                output_root=args.output_root.resolve(),
                protected_paths=(original, args.fixture.resolve()),
                inspectors={'fbx': inspector},
            )

            def operation(path):
                return {
                    'kind': 'api',
                    'capability_id': 'api.export_api.ExportFBXW',
                    'module': 'export_api',
                    'function': 'ExportFBXW',
                    'workflow': None,
                    'args': [str(path), options],
                    'kwargs': {},
                }

            result = runner.run_bundle(
                filename='calibration.fbx',
                format='fbx',
                expected_files=('calibration.fbx',),
                required_level='structure',
                operation_factory=operation,
                metadata={
                    'purpose': 'fbx_structure_observation',
                    'coordinate_mapping_verified': False,
                    'reference_closure_verified': False,
                },
                observed_preconditions=('calibration_options_explicit', 'fresh_output_approved'),
            )
            record['export'] = result
            persist('fbx_export_returned')
            levels = (result.get('verification') or {}).get('levels', {})
            if not result['complete'] or levels.get('structure') != 'passed':
                raise ValueError('FBX structure verification not passed')
            if levels.get('dependency_closure') != 'unavailable':
                raise ValueError('FBX reference-closure scope mismatch')
            record['source_unchanged'] = snapshot_hash(session.inspect().value) == snapshot_hash(
                source
            )
        with session.writer():
            if snapshot_hash(session.inspect().value) != snapshot_hash(source):
                raise ValueError('Source scene changed; restore refused')
            record['restore'] = session.restore(checkpoint)
            record['final'] = session.inspect().value
            record['final_avatar_count'] = avatars()
            if (
                not record['restore']['valid']
                or record['final']['patterns']
                or record['final_avatar_count'] != 0
                or sha256_file(original) != record['original_sha256']
            ):
                raise ValueError('Original restoration failed')
            record.update(status='observed_and_restored', original_file_preserved=True)
            persist('observed_and_restored')
    except BaseException as error:
        record.update(
            status='incomplete',
            error=str(error),
            error_type=type(error).__name__,
            replay_allowed=False,
        )
        persist('stopped')
        raise
    finally:
        context.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deployment', type=Path, required=True)
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--fixture-sha256', required=True)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--output-root', type=Path, required=True)
    parser.add_argument(
        '--blender',
        type=Path,
        default=Path('C:/Program Files/Blender Foundation/Blender 4.5/blender.exe'),
    )
    parser.add_argument(
        '--blender-addon',
        type=Path,
        default=Path(
            'C:/Program Files/Blender Foundation/Blender 4.5/4.5/scripts/addons_core/io_scene_fbx'
        ),
    )
    parser.add_argument('--blender-timeout', type=float, default=90.0)
    parser.add_argument('--execute', action='store_true')
    run(parser.parse_args())
