"""Exercise md_geometry_inspect through MCP on the hash-owned fixture."""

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
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.scene.snapshots import snapshot_hash
from marvd_mcp.server import create_server
from marvd_mcp.shared.codec import canonical_bytes


async def run(args):
    if not args.execute or sha256_file(args.fixture) != args.fixture_sha256:
        raise ValueError('Explicit execution and unchanged owned fixture required')
    folder = args.output_root.resolve() / ('geometry-inspection-' + str(uuid4()))
    folder.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    server = create_server(context)
    record = {
        'kind': 'real_MD_MCP_geometry_inspection',
        'status': 'running',
        'results': [],
        'transport': 'in_process_MCP_protocol',
        'whole_topology_verified': False,
    }
    record['tool_under_test'] = (
        'md_internal_records' if args.inspect_internal else 'md_geometry_inspect'
    )

    def save(phase):
        record['phase'] = phase
        (folder / 'journey.json').write_bytes(canonical_bytes(record))
        print(phase, str(folder), flush=True)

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
            checkpoint = session.checkpoint({'purpose': 'geometry_inspection_original_scene'})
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
                raise ValueError('Expected two owned fixture patterns')
            record['fixture_snapshot'] = fixture
        async with create_connected_server_and_client_session(
            server, read_timeout_seconds=timedelta(minutes=5)
        ) as client:
            for target in fixture['patterns']:
                response = await client.call_tool(
                    record['tool_under_test'], {'pattern_ref': target['ref'], 'pid': args.pid}
                )
                if response.isError:
                    record['failed_response'] = response.model_dump(mode='json')
                    raise ValueError('MCP geometry inspection failed')
                value = response.structuredContent or json.loads(response.content[0].text)
                record['results'].append(value)
                save('geometry:' + target['name'])
                if args.inspect_internal:
                    if (
                        value['pattern_index'] != target['index']
                        or not value['target_correlation_verified']
                        or len(value['correlation']['paths']) != 1
                        or not value['correlation']['paths'][0]['native_length_call_verified']
                    ):
                        raise ValueError('Fixture internal target correlation mismatch')
                elif (
                    not value['geometry']['outline_complete']
                    or value['geometry']['pattern_index'] != target['index']
                    or len(value['geometry']['outline']['edges']) != 4
                ):
                    raise ValueError('Fixture outline inspection mismatch')
            with session.writer():
                if snapshot_hash(session.inspect().value) != snapshot_hash(fixture):
                    raise ValueError('Manual edit conflict; restore refused')
                record['restore'] = session.restore(checkpoint)
                record['final'] = session.inspect().value
                if (
                    not record['restore']['valid']
                    or record['final']['patterns']
                    or avatars() != 0
                    or sha256_file(original) != record['original_sha256']
                ):
                    raise ValueError('Original restore failed')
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
        server.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deployment', type=Path, required=True)
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--fixture-sha256', required=True)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--output-root', type=Path, required=True)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--inspect-internal', action='store_true')
    asyncio.run(run(parser.parse_args()))
