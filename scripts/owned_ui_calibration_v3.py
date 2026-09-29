"""Hold one owned fixture session while the operator observes its UI dimensions."""

import argparse
from pathlib import Path
from uuid import uuid4

from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.scene.snapshots import snapshot_hash
from marvd_mcp.shared.codec import canonical_bytes


def main(args):
    if not args.execute or sha256_file(args.fixture) != args.fixture_sha256:
        raise ValueError('Explicit execution and hash-owned fixture required')
    root = args.output_root.resolve() / ('ui-calibration-' + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        'kind': 'owned_UI_native_dimension_calibration',
        'status': 'running',
        'observations': [],
    }

    def persist(phase):
        record['phase'] = phase
        (root / 'journey.json').write_bytes(canonical_bytes(record))
        print(phase, str(root), flush=True)

    def api(module, function, values):
        result = session.call(
            {
                'kind': 'api',
                'capability_id': f'api.{module}.{function}',
                'module': module,
                'function': function,
                'workflow': None,
                'args': values,
                'kwargs': {},
            },
            observed_preconditions=(
                'owned_fixture_target_observed',
                'target_resolved',
                'scene_observed',
            ),
        )
        record['observations'].append({'function': function, 'args': values, 'result': result})
        return returned(result)

    try:
        with session.writer():
            original = session.inspect().value
            if original['patterns'] or api('export_api', 'GetAvatarCount', []) != 0:
                raise ValueError('Original scene must be pattern/avatar empty')
            original_path = Path(session.original_path)
            record.update(
                original_snapshot=original,
                original_path=str(original_path),
                original_sha256=sha256_file(original_path),
            )
            checkpoint = session.checkpoint({'purpose': 'owned_UI_dimension_calibration'})
            record['checkpoint'] = checkpoint
            persist('checkpoint')
            if not checkpoint['valid']:
                raise ValueError('Original checkpoint invalid')
            loaded = session.call(
                compile_open_project(str(args.fixture.resolve())),
                internal_restore=True,
                observed_preconditions=(
                    'project_load_semantics_explicit',
                    'checkpoint_valid',
                    'import_zprj_codec_registered',
                ),
            )
            record['fixture_import'] = loaded
            returned(loaded)
            session._accept_native_project_path(loaded)
            expected = session.inspect().value
            if expected['patterns_count'] != 2:
                raise ValueError('Expected owned two-pattern fixture')
            record['fixture_snapshot'] = expected
            persist('READY_FOR_UI')
            for line in __import__('sys').stdin:
                command = line.strip()
                if command == 'lengths':
                    record['latest_lengths'] = [
                        api('pattern_api', 'GetLineLength', [0, edge]) for edge in (0, 1)
                    ]
                    record['latest_line_info'] = api('pattern_api', 'GetPatternLineInfo', [0])
                    persist('lengths_observed')
                    print(record['latest_lengths'], flush=True)
                elif command == 'schema':
                    for function, values in (
                        ('GetPatternInputInformation', [0]),
                        ('GetPatternInputInformationW', [0]),
                        ('GetPatternInputInformation', [1]),
                        ('GetSeamlinePairGroupCount', []),
                        ('GetSeamlinePairGroupListInPattern', [0]),
                        ('GetSeamlinePairGroupListInPattern', [1]),
                        ('GetAllStitchProperty', []),
                    ):
                        value = api('pattern_api', function, values)
                        persist('schema:' + function)
                        print(str(value)[:3000], flush=True)
                elif command == 'records':
                    result = session.call(
                        session.operation('internal_shape_records', {'query_index': 0}),
                        observed_preconditions=('scene_observed',),
                    )
                    record['internal_records_result'] = result
                    record['internal_records'] = returned(result)
                    persist('internal_records_observed')
                    print(str(record['internal_records'])[:5000], flush=True)
                elif command == 'restore':
                    actual = session.inspect().value
                    if snapshot_hash(actual) != snapshot_hash(expected):
                        record['unexpected_snapshot'] = actual
                        raise ValueError('Scene changed during UI observation; restore refused')
                    record['restore'] = session.restore(checkpoint)
                    record['final_snapshot'] = session.inspect().value
                    if (
                        not record['restore']['valid']
                        or record['final_snapshot']['patterns']
                        or api('export_api', 'GetAvatarCount', []) != 0
                        or sha256_file(original_path) != record['original_sha256']
                    ):
                        raise ValueError('Original restore failed')
                    record.update(status='restored', original_file_preserved=True)
                    persist('RESTORED')
                    return
                else:
                    raise ValueError(
                        'Only lengths/schema/records/restore observation commands are supported'
                    )
            raise RuntimeError('Operator input closed; fixture retained for explicit recovery')
    except BaseException as error:
        record.update(
            status='incomplete',
            error_type=type(error).__name__,
            error=str(error),
            replay_allowed=False,
        )
        persist('STOPPED')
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
    main(parser.parse_args())
