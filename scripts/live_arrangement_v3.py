"""Owned two-pattern/avatar placement through MCP, before/after OBJ, original restore."""

import argparse
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from mcp.shared.memory import create_connected_server_and_client_session

from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.export_calibration import calibration_options
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.scene.snapshots import snapshot_hash
from marvd_mcp.server import create_server
from marvd_mcp.shared.arrangement import select_arrangement
from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.workflows.export import ExportRunner


async def run(args):
    if not args.execute or sha256_file(args.fixture) != args.fixture_sha256:
        raise ValueError('Explicit execution and unchanged owned fixture required')
    root = args.output_root.resolve() / ('arrangement-' + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    server = create_server(context)
    record = {
        'status': 'running',
        'kind': 'actual_MCP_arrangement_selection',
        'placements': [],
        'transport': 'in_process_MCP_protocol',
        'collision_verified': False,
        'fit_verified': False,
    }

    def persist(phase):
        record['phase'] = phase
        (root / 'journey.json').write_bytes(canonical_bytes(record))
        print(phase, str(root), flush=True)

    def read(module, function, values=()):
        result = session.call(
            {
                'kind': 'api',
                'capability_id': 'api.' + module + '.' + function,
                'module': module,
                'function': function,
                'workflow': None,
                'args': list(values),
                'kwargs': {},
            },
            observed_preconditions=('scene_observed',),
        )
        record.setdefault('readbacks', []).append(result)
        return returned(result)

    def export_sample(label):
        snapshot = session.inspect().value
        binding = context.bridge.bindings['api.export_api.ExportOBJW']
        options = calibration_options(binding, scale=1.0, axes=(0, 1, 2))
        runner = ExportRunner(
            session,
            output_root=args.output_root.resolve(),
            protected_paths=(original, args.fixture.resolve()),
        )
        result = runner.run_bundle(
            filename=label + '.obj',
            format='obj',
            expected_files=(label + '.obj',),
            required_level='dependency_closure',
            require_uv=True,
            require_materials=True,
            operation_factory=lambda path: {
                'kind': 'api',
                'capability_id': 'api.export_api.ExportOBJW',
                'module': 'export_api',
                'function': 'ExportOBJW',
                'workflow': None,
                'args': [str(path), options],
                'kwargs': {},
            },
            metadata={
                'purpose': 'arrangement_geometry_observation',
                'physical_units_verified': False,
            },
            observed_preconditions=('calibration_options_explicit', 'fresh_output_approved'),
        )
        record[label + '_export'] = result
        persist(label + '_export')
        if not result['complete'] or snapshot_hash(session.inspect().value) != snapshot_hash(
            snapshot
        ):
            raise ValueError('Export incomplete or scene changed during observation')

    try:
        with session.writer():
            before = session.inspect().value
            if before['patterns'] or read('export_api', 'GetAvatarCount') != 0:
                raise ValueError('Original must be pattern/avatar empty')
            original = Path(session.original_path)
            record.update(
                before=before, original_path=str(original), original_sha256=sha256_file(original)
            )
            checkpoint = session.checkpoint({'purpose': 'owned_arrangement_original'})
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
            snapshot = session.inspect().value
            if snapshot['patterns_count'] != 2 or read('export_api', 'GetAvatarCount') != 1:
                raise ValueError('Expected two-pattern/single-avatar fixture')
            points = read('pattern_api', 'GetArrangementList')
            targets = []
            for name, index, point_name in [
                ('__MCP_FA_FRONT', 59, 'Body_Front_Center_1'),
                ('__MCP_FA_BACK', 42, 'Body_Back_Center_1'),
            ]:
                point = select_arrangement(points, index=index, name=point_name)
                matches = [
                    row
                    for row in snapshot['patterns']
                    if row['name'] == name and row['resolution'] == 'resolved'
                ]
                if len(matches) != 1:
                    raise ValueError('Fixture pattern identity mismatch')
                targets.append((matches[0]['index'], point))
            export_sample('before')
        async with create_connected_server_and_client_session(
            server, read_timeout_seconds=timedelta(minutes=5)
        ) as client:
            for pattern_index, point in targets:
                response = await client.call_tool(
                    'md_api_invoke',
                    {
                        'module': 'pattern_api',
                        'function': 'SetArrangement',
                        'args': [pattern_index, int(point['ArrangementIndex'])],
                        'pid': args.pid,
                        'timeout': 180.0,
                    },
                )
                if response.isError:
                    record['failed_response'] = response.model_dump(mode='json')
                    raise ValueError('MCP arrangement invocation failed')
                result = response.structuredContent or json.loads(response.content[0].text)
                record['placements'].append(result)
                persist('placement:' + str(pattern_index))
                if (
                    result['status'] != 'ok'
                    or result.get('postcondition_observation', {})
                    .get('after', {})
                    .get('ArrangementName')
                    != point['ArrangementName']
                ):
                    raise ValueError('Native placement association not verified')
        with session.writer():
            export_sample('after')
            record['arranged_fixture'] = session.save_copy(str(root / 'arranged-fixture.zprj'))
            if not record['arranged_fixture']['valid']:
                raise ValueError('Arranged fixture save failed')
            record['restore'] = session.restore(checkpoint)
            record['final'] = session.inspect().value
            record['final_avatar_count'] = read('export_api', 'GetAvatarCount')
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
        server.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deployment', type=Path, required=True)
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--fixture-sha256', required=True)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--output-root', type=Path, required=True)
    parser.add_argument('--execute', action='store_true')
    asyncio.run(run(parser.parse_args()))
