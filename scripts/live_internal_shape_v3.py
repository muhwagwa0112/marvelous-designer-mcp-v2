"""One guarded internal polyline, raw child-index probe, then original restore."""

import argparse
import math
from pathlib import Path
from uuid import uuid4

from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes, digest, loads


def run(args):
    if not args.execute or sha256_file(args.fixture) != args.fixture_sha256:
        raise ValueError('Explicit execution and unchanged owned fixture required')
    if args.simulate_steps is not None and not 1 <= args.simulate_steps <= 16:
        raise ValueError('Fixture simulation is bounded to 1..16 frames')
    folder = args.output_root.resolve() / ('internal-shape-' + str(uuid4()))
    folder.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        'kind': 'actual_internal_shape_geometry_and_index_probe',
        'status': 'running',
        'operations': [],
        'sewing_verified': False,
    }

    def save(phase):
        record['phase'] = phase
        (folder / 'journey.json').write_bytes(canonical_bytes(record))
        print(phase, str(folder), flush=True)

    def call(module, function, values, **kwargs):
        from marvd_mcp.internal_shape_probe import INTERNAL_LINE_LENGTH_CAPABILITY

        capability = (
            INTERNAL_LINE_LENGTH_CAPABILITY
            if module == 'pattern_api' and function == 'GetLineLength'
            else f'api.{module}.{function}'
        )
        result = session.call(
            {
                'kind': 'api',
                'capability_id': capability,
                'module': module,
                'function': function,
                'workflow': None,
                'args': values,
                'kwargs': {},
            },
            observed_preconditions=(
                'owned_fixture_checkpoint',
                'target_resolved',
                'scene_observed',
            ),
            **kwargs,
        )
        record['operations'].append(
            {'module': module, 'function': function, 'args': values, 'result': result}
        )
        save('native:' + function)
        return result

    try:
        with session.writer():
            before = session.inspect().value
            if before['patterns'] or returned(call('export_api', 'GetAvatarCount', [])) != 0:
                raise ValueError('Expected empty original scene')
            original = Path(session.original_path)
            record.update(
                before=before, original_path=str(original), original_sha256=sha256_file(original)
            )
            checkpoint = session.checkpoint({'purpose': 'internal_shape_original_scene'})
            record['checkpoint'] = checkpoint
            save('checkpoint')
            if not checkpoint['valid']:
                raise ValueError('Checkpoint invalid')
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
            returned(opened)
            session._accept_native_project_path(opened)
            fixture = session.inspect().value
            if fixture['patterns_count'] != 2:
                raise ValueError('Expected two owned patterns')
            target_index, untouched_index = args.target_pattern, 1 - args.target_pattern
            pattern = next(row for row in fixture['patterns'] if row['index'] == target_index)
            if args.shared_fabric:
                other = next(row for row in fixture['patterns'] if row['index'] == untouched_index)
                fabric = next(
                    row for row in fixture['fabrics'] if row['index'] == other['fabric_index']
                )
                assigned = session.call(
                    {
                        'kind': 'api',
                        'capability_id': 'api.fabric_api.AssignFabricToPattern',
                        'module': 'fabric_api',
                        'function': 'AssignFabricToPattern',
                        'workflow': None,
                        'args': [fabric['index'], target_index, 1],
                        'kwargs': {},
                    },
                    observed_preconditions=('target_resolved', 'colorway_scope_resolved'),
                    target_preconditions=session.target_guard(pattern, fixture, fabric),
                )
                record['shared_fabric_assignment'] = assigned
                returned(assigned)
                fixture = session.inspect().value
                pattern = next(row for row in fixture['patterns'] if row['index'] == target_index)
            if args.observe_query_scope:
                probe = session.call(
                    session.operation('internal_shape_records', {'query_index': 0}),
                    observed_preconditions=('scene_observed',),
                )
                record['query0_before'] = {'result': probe, 'value': returned(probe)}
            record['target_pattern_index'] = target_index
            raw_before = returned(call('pattern_api', 'GetPatternInputInformation', [target_index]))
            untouched_input = returned(
                call('pattern_api', 'GetPatternInputInformation', [untouched_index])
            )
            record['untouched_pattern_input'] = untouched_input
            guard = session.target_guard(pattern, fixture)
            guard['pattern_input_sha256'] = digest(raw_before)
            points = (
                [(20.0, 30.0, 0), (80.0, 30.0, 0), (65.0, 90.0, 0)]
                if target_index == 0
                else [(220.0, 20.0, 0), (270.0, 40.0, 0), (240.0, 90.0, 0)]
            )
            created = call(
                'pattern_api',
                'CreateInternalShapeWithPoints',
                [target_index, NativeCodec().encode(points), False],
                target_preconditions=guard,
            )
            native_index = returned(created)
            post = NativeCodec().decode(created['result'])['postcondition']
            child = post['observed_child_index']
            record.update(
                creation_return=native_index,
                observed_child_index=child,
                geometry_readback=post,
                before_input=raw_before,
            )
            raw_after = returned(call('pattern_api', 'GetPatternInputInformation', [target_index]))
            record['after_input'] = raw_after
            probes = [
                returned(call('pattern_api', 'GetLineLength', [target_index, child, line]))
                for line in (0, 1)
            ]
            expected = [math.dist(points[i][:2], points[i + 1][:2]) for i in range(2)]
            record['child_address_probe'] = {
                'lengths': probes,
                'expected_lengths': expected,
                'matched': all(
                    type(a) in (int, float) and abs(a - b) <= 0.001
                    for a, b in zip(probes, expected, strict=False)
                ),
            }
            saved = session.save_copy(str(folder / 'fixture-internal.zprj'))
            record['internal_fixture_save'] = saved
            if not saved['valid']:
                raise ValueError('Internal fixture persistence failed')
            save('child_address_observed')
            if args.observe_query_scope:
                probe = session.call(
                    session.operation('internal_shape_records', {'query_index': 0}),
                    observed_preconditions=('scene_observed',),
                )
                record['query0_after'] = {'result': probe, 'value': returned(probe)}
                record['query0_unchanged'] = (
                    record['query0_before']['value'] == record['query0_after']['value']
                )
                save('query_scope_observed')
            if args.simulate_steps is not None:
                from marvd_mcp.adapters.simulation import NativeBindingMap, completed_step_count
                from marvd_mcp.config import OFFICIAL_MANIFEST_PATH

                simulation = NativeBindingMap(
                    loads(OFFICIAL_MANIFEST_PATH.read_bytes()),
                    session.read('runtime_manifest'),
                    context.bridge.bindings,
                    {
                        'simulate': {
                            'capability_id': 'api.utility_api.Simulate',
                            'parameters': {'steps': 'arg0'},
                            'constants': {},
                        }
                    },
                )
                current = session.inspect().value
                if current['patterns_count'] != 2 or not checkpoint['valid']:
                    raise ValueError('Simulation fixture preconditions changed')
                record['simulation_scope'] = {
                    'requested_steps': args.simulate_steps,
                    'scope': 'owned garment finite-step native completion probe',
                    'settings': 'current MD settings retained, not qualified as a named preset',
                    'fit_verified': False,
                    'collisions_verified': False,
                    'convergence_verified': False,
                }
                result = simulation.call(
                    session,
                    'simulate',
                    {'steps': args.simulate_steps},
                    timeout=60,
                    observed_preconditions=('simulation_preconditions_observed',),
                )
                record['simulation_result'] = result
                save('simulation_returned')
                if (
                    completed_step_count(result, requested=args.simulate_steps)
                    != args.simulate_steps
                ):
                    raise ValueError('Native finite-step completion unconfirmed')
            if (
                returned(call('pattern_api', 'GetPatternInputInformation', [target_index]))
                != raw_after
            ):
                raise ValueError('Target geometry changed; restore refused')
            if (
                returned(call('pattern_api', 'GetPatternInputInformation', [untouched_index]))
                != untouched_input
                or returned(call('export_api', 'GetAvatarCount', [])) != 0
            ):
                raise ValueError('Untouched scene content changed; restore refused')
            record['restore'] = session.restore(checkpoint)
            record['final'] = session.inspect().value
            if (
                not record['restore']['valid']
                or record['final']['patterns']
                or returned(call('export_api', 'GetAvatarCount', [])) != 0
                or sha256_file(original) != record['original_sha256']
            ):
                raise ValueError('Original restoration failed')
            record.update(status='observed_and_restored', original_file_preserved=True)
            save('observed_and_restored')
    except BaseException as error:
        record.update(
            status='incomplete',
            error=str(error),
            error_type=type(error).__name__,
            replay_allowed=False,
        )
        save('stopped')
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
    parser.add_argument('--simulate-steps', type=int)
    parser.add_argument('--target-pattern', type=int, choices=(0, 1), default=0)
    parser.add_argument('--shared-fabric', action='store_true')
    parser.add_argument('--observe-query-scope', action='store_true')
    run(parser.parse_args())
