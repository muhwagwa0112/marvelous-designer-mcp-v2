"""Owned fixture: native scale candidates -> real Blender consumer measurement -> restore.

Establishes which explicit export `scale` option makes a real consumer read the
known physical size of the fixture. No profile is promoted by this script.
"""

import argparse
from pathlib import Path
from uuid import uuid4

from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.artifacts.blender_fbx import BlenderFbxInspector, addon_digest
from marvd_mcp.artifacts.mesh_import_consumer import MeshImportConsumer
from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.export_calibration import calibration_options
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.scene.snapshots import snapshot_hash
from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.workflows.export import ExportRunner

BLENDER = Path('C:/Program Files/Blender Foundation/Blender 4.5/blender.exe')
FBX_ADDON = Path(
    'C:/Program Files/Blender Foundation/Blender 4.5/4.5/scripts/addons_core/io_scene_fbx'
)
CONSUMER_AXES = {'fbx': {'forward': '-Z', 'up': 'Y'}, 'obj': {'forward': 'NEGATIVE_Z', 'up': 'Y'}}


def run(args):
    if not args.execute or sha256_file(args.fixture) != args.fixture_sha256:
        raise ValueError('Explicit execution and unchanged owned fixture required')
    root = args.output_root.resolve() / ('export-consumer-calibration-' + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        'status': 'running',
        'kind': 'actual_MD_export_scale_to_consumer_mapping',
        'candidates': [],
        'profile_promoted': False,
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

    candidates = [
        ('obj_scale1', 'obj', 1.0),
        ('obj_scale0001', 'obj', 0.001),
        ('fbx_scale1', 'fbx', 1.0),
        ('fbx_scale01', 'fbx', 0.1),
    ]
    try:
        with session.writer():
            before = session.inspect().value
            if before['patterns'] or avatars() != 0:
                raise ValueError('Expected empty original scene')
            original = Path(session.original_path)
            record.update(
                before=before, original_path=str(original), original_sha256=sha256_file(original)
            )
            checkpoint = session.checkpoint({'purpose': 'export_consumer_calibration_original'})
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
            record['fixture_snapshot'] = source
            fbx_inspector = BlenderFbxInspector(
                executable=BLENDER,
                executable_sha256=sha256_file(BLENDER),
                addon_path=FBX_ADDON,
                addon_sha256=addon_digest(FBX_ADDON),
                evidence_root=root / 'blender-structure-evidence',
            )
            for label, fmt, scale in candidates:
                if snapshot_hash(session.inspect().value) != snapshot_hash(source):
                    raise ValueError('Source fixture changed between candidates')
                binding = context.bridge.bindings[
                    'api.export_api.' + ('ExportOBJW' if fmt == 'obj' else 'ExportFBXW')
                ]
                options = calibration_options(binding, scale=scale, axes=(0, 1, 2))
                function = 'ExportOBJW' if fmt == 'obj' else 'ExportFBXW'
                runner = ExportRunner(
                    session,
                    output_root=args.output_root.resolve(),
                    protected_paths=(original, args.fixture.resolve()),
                    inspectors={'fbx': fbx_inspector} if fmt == 'fbx' else None,
                )
                filename = label + '.' + fmt
                export = runner.run_bundle(
                    filename=filename,
                    format=fmt,
                    expected_files=(filename,),
                    required_level='structure',
                    operation_factory=lambda path, f=function, o=options: {
                        'kind': 'api',
                        'capability_id': 'api.export_api.' + f,
                        'module': 'export_api',
                        'function': f,
                        'workflow': None,
                        'args': [str(path), o],
                        'kwargs': {},
                    },
                    metadata={
                        'purpose': 'export_scale_consumer_calibration',
                        'candidate_scale': scale,
                        'coordinate_mapping_verified': False,
                    },
                    observed_preconditions=(
                        'calibration_options_explicit',
                        'fresh_output_approved',
                    ),
                )
                entry = {
                    'label': label,
                    'format': fmt,
                    'scale': scale,
                    'export_complete': export['complete'],
                    'export_reason': export.get('reason_code'),
                }
                if export['complete']:
                    artifact = Path(export['staging_path']) / filename
                    consumer = MeshImportConsumer(
                        format=fmt,
                        executable=str(BLENDER),
                        executable_sha256=sha256_file(BLENDER),
                        consumer_id='blender-4.5-' + fmt + '-consumer',
                        evidence_root=root / ('consumer-evidence-' + label),
                        import_axes=CONSUMER_AXES[fmt],
                    )
                    observed = consumer(artifact, {})
                    entry.update(
                        consumer_state=observed['state'],
                        consumer_reason=observed.get('reason_code'),
                        artifact=str(artifact),
                        artifact_sha256=sha256_file(artifact),
                        dimensions_m=sorted(
                            sorted(float(v) for v in row['dimensions'])
                            for row in (observed.get('measurements') or {}).get('meshes', [])
                        ),
                        mesh_count=(observed.get('measurements') or {}).get('mesh_count'),
                    )
                record['candidates'].append(entry)
                persist('candidate:' + label)
            if snapshot_hash(session.inspect().value) != snapshot_hash(source):
                raise ValueError('Source fixture changed during calibration')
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
    parser.add_argument('--execute', action='store_true')
    run(parser.parse_args())
