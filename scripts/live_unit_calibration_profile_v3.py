"""Run the installed obj_unit_calibration export profile through public MCP, then restore."""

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
    root = args.output_root.resolve() / ('unit-calibration-' + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    server = create_server(context)
    record = {
        'status': 'running',
        'transport': 'in_process_MCP_protocol',
        'profile_id': args.profile_id,
        'physical_basis_verified': True,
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
            checkpoint = session.checkpoint({'purpose': 'unit_calibration_original'})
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
                raise ValueError('Expected the owned two-pattern unit fixture')
            record['fixture_snapshot'] = source
        async with create_connected_server_and_client_session(
            server, read_timeout_seconds=timedelta(minutes=10)
        ) as client:
            record['exports'] = []
            for profile_id in args.profile_id:
                response = await client.call_tool(
                    'md_domain_run',
                    {'domain': 'export', 'profile_id': profile_id, 'payload': {}, 'pid': args.pid},
                )
                if response.isError:
                    record['failed_response'] = response.model_dump(mode='json')
                    raise ValueError('MCP export failed for ' + profile_id)
                result = response.structuredContent or json.loads(response.content[0].text)
                # `md_domain_run` wraps the domain handler output; unwrap only the
                # known envelope shape and keep the raw response for audit.
                inner = result.get('result') if isinstance(result, dict) else None
                export = result if isinstance(result, dict) and 'complete' in result else inner
                if not isinstance(export, dict) or 'verification' not in export:
                    raise ValueError('Export response envelope unrecognized for ' + profile_id)
                record['exports'].append(
                    {'profile_id': profile_id, 'raw_response': result, 'export': export}
                )
                persist('profile_returned:' + profile_id)
                levels = (export.get('verification') or {}).get('levels', {})
                if not export.get('complete') or levels.get(args.required_level) != 'passed':
                    raise ValueError(profile_id + ' did not reach ' + args.required_level)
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
        with session.writer():
            try:
                record['failure_restore'] = session.restore(checkpoint)
                record['final'] = session.inspect().value
                record['failure_restore_valid'] = bool(record['failure_restore']['valid'])
            except Exception as restore_error:
                record['failure_restore_error'] = type(restore_error).__name__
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
    parser.add_argument('--profile-id', action='append')
    parser.add_argument(
        '--required-level',
        default='consumer',
        choices=('presence', 'structure', 'dependency_closure', 'consumer'),
    )
    parser.add_argument('--execute', action='store_true')
    parsed = parser.parse_args()
    parsed.profile_id = parsed.profile_id or ['obj_unit_calibration']
    asyncio.run(run(parsed))
