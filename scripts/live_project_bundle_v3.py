"""Exercise the installed project_archive domain profile through MCP on an owned fixture."""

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
    root = args.output_root.resolve() / ('project-bundle-' + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    server = create_server(context)
    record = {'status': 'running', 'transport': 'in_process_MCP_protocol'}

    def save(phase):
        record['phase'] = phase
        (root / 'journey.json').write_bytes(canonical_bytes(record))
        print(phase, str(root), flush=True)

    def avatars():
        response = session.call(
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
        record.setdefault('avatar_receipts', []).append(response)
        return returned(response)

    try:
        with session.writer():
            before = session.inspect().value
            if before['patterns'] or avatars() != 0:
                raise ValueError('Expected empty original scene')
            original = Path(session.original_path)
            record.update(
                before=before, original_path=str(original), original_sha256=sha256_file(original)
            )
            checkpoint = session.checkpoint({'purpose': 'project_bundle_original'})
            record['checkpoint'] = checkpoint
            save('checkpoint')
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
            if source['patterns_count'] != 2 or avatars() != 0:
                raise ValueError('Expected two-pattern owned fixture')
            record['fixture_snapshot'] = source
        async with create_connected_server_and_client_session(
            server, read_timeout_seconds=timedelta(minutes=5)
        ) as client:
            response = await client.call_tool(
                'md_domain_run',
                {
                    'domain': 'export',
                    'profile_id': 'project_archive',
                    'payload': {},
                    'pid': args.pid,
                },
            )
            if response.isError:
                record['failed_response'] = response.model_dump(mode='json')
                raise ValueError('MCP project export failed')
            result = response.structuredContent or json.loads(response.content[0].text)
            record['export'] = result
            save('project_export_returned')
            if (
                not result['complete']
                or result['verification']['levels']['structure'] != 'passed'
                or result['verification']['levels']['dependency_closure'] != 'unavailable'
                or result['project_reopen_verified'] is not False
            ):
                raise ValueError('Project verification scope mismatch')
        with session.writer():
            if snapshot_hash(session.inspect().value) != snapshot_hash(source):
                raise ValueError('Source scene changed; restoration refused')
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
    asyncio.run(run(parser.parse_args()))
