"""Run one outline-only recipe through MCP: create -> observe -> bind -> restore."""

import argparse
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from mcp.shared.memory import create_connected_server_and_client_session

from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.server import create_server
from marvd_mcp.shared.codec import canonical_bytes

RECIPE = {
    'schema_version': 1,
    'id': 'outline-recipe-1',
    'patterns': [
        {
            'id': 'front',
            'name': 'MCP_OUTLINE_FIXTURE',
            'outline': {
                'unit': 'mm',
                'closed': True,
                'points': [[0, 0], [100, 0], [100, 150], [0, 150]],
            },
        }
    ],
}


async def run(args):
    if not args.execute:
        raise ValueError('Explicit --execute required')
    recipe = (
        json.loads(args.recipe_json.read_text(encoding='utf-8')) if args.recipe_json else RECIPE
    )
    expected_patterns = len(recipe['patterns'])
    root = args.output_root.resolve() / ('outline-recipe-' + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    server = create_server(context)
    record = {
        'status': 'running',
        'transport': 'in_process_MCP_protocol',
        'recipe': recipe,
        'profile_id': args.profile_id,
        'recipe_source': str(args.recipe_json) if args.recipe_json else 'built_in_outline',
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

    checkpoint = None
    try:
        with session.writer():
            before = session.inspect().value
            if before['patterns'] or avatars() != 0:
                raise ValueError('Expected empty original scene')
            original = Path(session.original_path)
            record.update(
                before=before, original_path=str(original), original_sha256=sha256_file(original)
            )
            checkpoint = session.checkpoint({'purpose': 'outline_recipe_original'})
            record['checkpoint'] = checkpoint
            persist('checkpoint')
            if not checkpoint['valid']:
                raise ValueError('Original checkpoint invalid')
        async with create_connected_server_and_client_session(
            server, read_timeout_seconds=timedelta(minutes=10)
        ) as client:
            response = await client.call_tool(
                'md_domain_run',
                {
                    'domain': 'recipe',
                    'profile_id': args.profile_id,
                    'payload': {'recipe': recipe},
                    'pid': args.pid,
                },
            )
            if response.isError:
                record['failed_response'] = response.model_dump(mode='json')
                raise ValueError('MCP outline recipe failed')
            result = response.structuredContent or json.loads(response.content[0].text)
            record['raw_response'] = result
            inner = result.get('result') if isinstance(result, dict) else None
            recipe = result if isinstance(result, dict) and 'created' in result else inner
            if not isinstance(recipe, dict) or 'created' not in recipe:
                raise ValueError('Recipe response envelope unrecognized')
            record['recipe_result'] = recipe
            persist('recipe_returned')
            if recipe.get('status') != 'completed' or recipe.get('blockers'):
                raise ValueError('Outline recipe did not complete: ' + str(recipe.get('blockers')))
            created = recipe.get('created') or []
            if len(created) != expected_patterns or any(
                item.get('resolution') != 'resolved' for item in created
            ):
                raise ValueError('Created pattern was not mapped to observed geometry')
            record['created'] = created[0]
        with session.writer():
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
        # A TaskGroup wraps its child failures; record the leaf cause so the journey states why.
        leaf = error
        while getattr(leaf, "exceptions", None):
            leaf = leaf.exceptions[0]
        record.update(
            status='incomplete',
            error=str(leaf),
            error_type=type(leaf).__name__,
            replay_allowed=False,
        )
        persist('stopped')
        if checkpoint is not None:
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
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--output-root', type=Path, required=True)
    parser.add_argument('--profile-id', default='outline_recipe')
    parser.add_argument('--recipe-json', type=Path)
    parser.add_argument('--execute', action='store_true')
    asyncio.run(run(parser.parse_args()))
