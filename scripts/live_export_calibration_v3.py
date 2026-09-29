"""Collect OBJ scale/axis samples on a hashed owned fixture, never assert units."""

import argparse
from pathlib import Path
from uuid import uuid4

from marvd_mcp.adapters.project import compile_open_project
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
    root = args.output_root.resolve() / ('export-calibration-' + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    record = {
        'kind': 'real_MD_OBJ_clearance_pair'
        if args.clearance_pair
        else 'real_MD_OBJ_calibration_samples',
        'status': 'running',
        'coordinate_mapping_verified': False,
        'physical_units_verified': False,
        'samples': [],
    }

    def persist(phase):
        record['phase'] = phase
        (root / 'journey.json').write_bytes(canonical_bytes(record))
        print(phase, flush=True)

    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)

    def avatar_count():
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
            if before['patterns'] or avatar_count() != 0:
                raise ValueError('Owned calibration starts only from a pattern/avatar-empty scene')
            original = Path(session.original_path)
            record.update(
                before=before, original_path=str(original), original_sha256=sha256_file(original)
            )
            checkpoint = session.checkpoint({'purpose': 'export_calibration_original_scene'})
            record['original_checkpoint'] = checkpoint
            persist('original_checkpoint')
            if not checkpoint['valid']:
                raise ValueError('Original checkpoint failed')
            opened = session.call(
                compile_open_project(str(args.fixture.resolve())),
                internal_restore=True,
                observed_preconditions=(
                    'project_load_semantics_explicit',
                    'checkpoint_valid',
                    'import_zprj_codec_registered',
                ),
            )
            record['fixture_import'] = opened
            persist('fixture_import_returned')
            if opened['api_outcome'] != 'success' or opened['postcondition_state'] != 'passed':
                raise ValueError('Owned fixture import not settled')
            session._accept_native_project_path(opened)
            record['fixture_snapshot'] = session.inspect().value
            if record['fixture_snapshot']['patterns_count'] != 2:
                raise ValueError('Expected the owned two-pattern fixture')
            if args.clearance_pair and avatar_count() != 1:
                raise ValueError('Clearance pair requires one actual avatar')
            runner = ExportRunner(
                session,
                output_root=args.output_root.resolve(),
                protected_paths=(original, args.fixture.resolve()),
                normalize_identical_mtl=args.normalize_identical_mtl,
            )
            binding = context.bridge.bindings['api.export_api.ExportOBJW']
            samples = (
                ('baseline', 1.0, (0, 1, 2), (False, False, False)),
                ('scale2', 2.0, (0, 1, 2), (False, False, False)),
                ('cycle_invert', 1.0, (1, 2, 0), (True, False, False)),
            )
            if args.clearance_pair:
                samples = tuple(
                    (label, 1.0, (0, 1, 2), (False, False, False)) for label in ('cloth', 'avatar')
                )
            for label, scale, axes, invert in samples:
                if snapshot_hash(session.inspect().value) != snapshot_hash(
                    record['fixture_snapshot']
                ):
                    raise ValueError('Source fixture changed before calibration sample')
                options = calibration_options(binding, scale=scale, axes=axes, invert=invert)
                if args.clearance_pair:
                    options['fields'].update(
                        bExportGarment=label == 'cloth', bExportAvatar=label == 'avatar'
                    )

                def operation(path, *, options=options):
                    return {
                        'kind': 'api',
                        'capability_id': 'api.export_api.ExportOBJW',
                        'module': 'export_api',
                        'function': 'ExportOBJW',
                        'workflow': None,
                        'args': [str(path), options],
                        'kwargs': {},
                    }

                result = runner.run_bundle(
                    filename=label + '.obj',
                    format='obj',
                    expected_files=(label + '.obj',),
                    required_level='dependency_closure',
                    operation_factory=operation,
                    require_uv=True,
                    require_materials=True,
                    metadata={
                        'purpose': 'coordinate_calibration_sample',
                        'candidate_options': options['fields'],
                        'coordinate_mapping_verified': False,
                        'physical_units_verified': False,
                        'unavailable_documented_fields': binding['unavailable_documented_fields'],
                    },
                    observed_preconditions=(
                        'calibration_options_explicit',
                        'fresh_output_approved',
                    ),
                )
                record['samples'].append({'label': label, 'result': result})
                persist('sample:' + label)
                if not result['complete']:
                    raise ValueError('Export artifact incomplete: ' + str(result['reason_code']))
                if snapshot_hash(session.inspect().value) != snapshot_hash(
                    record['fixture_snapshot']
                ):
                    raise ValueError('Source fixture changed during calibration sample')
            restored = session.restore(checkpoint)
            record['original_restore'] = restored
            final = session.inspect().value
            record['final'] = final
            if (
                not restored['valid']
                or final['patterns']
                or avatar_count() != 0
                or sha256_file(original) != record['original_sha256']
            ):
                raise ValueError('Original scene restoration failed')
            record.update(
                status='samples_collected',
                original_file_preserved=True,
                original_scene_restored=True,
                production_export_profile_verified=False,
            )
            persist('samples_collected')
    except BaseException as error:
        record.update(
            status='incomplete',
            error_type=type(error).__name__,
            error=str(error),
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
    parser.add_argument('--clearance-pair', action='store_true')
    parser.add_argument('--normalize-identical-mtl', action='store_true')
    run(parser.parse_args())
