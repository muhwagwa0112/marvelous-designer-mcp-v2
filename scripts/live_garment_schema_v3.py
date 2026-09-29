"""Observe a hash-owned garment or avatar import, then restore the original."""

import argparse
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.atomic import sha256_file
from marvd_mcp.avatar_import_profile import avatar_import_binding
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.garment_import_probe import garment_import_binding
from marvd_mcp.scene.snapshots import snapshot_hash
from marvd_mcp.shared.codec import CodecError, NativeCodec, canonical_bytes


async def inspect_via_mcp(context, pid):
    from mcp.shared.memory import create_connected_server_and_client_session

    from marvd_mcp.server import create_server

    server = create_server(context)
    try:
        async with create_connected_server_and_client_session(
            server, read_timeout_seconds=timedelta(minutes=5)
        ) as client:
            response = await client.call_tool('md_simulation_inspect', {'pid': pid})
            if response.isError:
                raise ValueError('MCP simulation inspection failed: ' + str(response.content))
            return response.structuredContent or json.loads(response.content[0].text)
    finally:
        server.close()


def run(args):
    if not args.execute or sha256_file(args.fixture) != args.fixture_sha256:
        raise ValueError('Explicit execution and unchanged owned garment required')
    if args.pattern_fixture and (
        not args.avatar or sha256_file(args.pattern_fixture) != args.pattern_fixture_sha256
    ):
        raise ValueError('Pattern fixture requires avatar mode and exact source hash')
    root = args.output_root.resolve() / ('garment-schema-' + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        'kind': 'native_avatar_import' if args.avatar else 'native_garment_stitch_schema',
        'status': 'running',
        'sewing_verified': False,
        'placement_verified': False,
    }

    def save(phase):
        record['phase'] = phase
        try:
            encoded = canonical_bytes(record)
        except CodecError as error:
            (root / (phase + '-serialization-failure.json')).write_bytes(
                canonical_bytes(
                    {
                        'error_type': type(error).__name__,
                        'error': str(error),
                        'record_native_codec': NativeCodec().encode(record),
                        'status': 'serialization_failed',
                    }
                )
            )
            raise
        (root / 'journey.json').write_bytes(encoded)
        print(phase, str(root), flush=True)

    def read(function, values, module='pattern_api'):
        receipt = session.call(
            {
                'kind': 'api',
                'capability_id': 'api.' + module + '.' + function,
                'module': module,
                'function': function,
                'workflow': None,
                'args': values,
                'kwargs': {},
            },
            observed_preconditions=('scene_observed', 'target_resolved'),
        )
        record.setdefault('readbacks', []).append(receipt)
        return returned(receipt)

    try:
        with session.writer():
            before = session.inspect().value
            if before['patterns'] or read('GetAvatarCount', [], 'export_api') != 0:
                raise ValueError('Original scene must be empty')
            original = Path(session.original_path)
            record.update(
                before=before, original_path=str(original), original_sha256=sha256_file(original)
            )
            checkpoint = session.checkpoint({'purpose': 'owned_garment_schema_observation'})
            record['checkpoint'] = checkpoint
            save('checkpoint')
            if not checkpoint['valid']:
                raise ValueError('Original checkpoint invalid')
            pattern_before_avatar = []
            if args.pattern_fixture:
                loaded = session.call(
                    compile_open_project(str(args.pattern_fixture.resolve())),
                    internal_restore=True,
                    observed_preconditions=(
                        'project_load_semantics_explicit',
                        'checkpoint_valid',
                        'import_zprj_codec_registered',
                    ),
                )
                record['pattern_fixture_import'] = loaded
                returned(loaded)
                session._accept_native_project_path(loaded)
                fixture_snapshot = session.inspect().value
                pattern_before_avatar = fixture_snapshot['patterns']
                if len(pattern_before_avatar) != 2 or read('GetAvatarCount', [], 'export_api') != 0:
                    raise ValueError('Expected owned two-pattern/avatar-empty fixture')
                record['patterns_before_avatar'] = pattern_before_avatar
            factory = avatar_import_binding if args.avatar else garment_import_binding
            _, options = factory(session._runtime_snapshot, profile_id='schema-options')
            function = 'ImportAvatar' if args.avatar else 'ImportZpac'
            imported = session.call(
                {
                    'kind': 'api',
                    'capability_id': 'api.import_api.' + function,
                    'module': 'import_api',
                    'function': function,
                    'workflow': None,
                    'args': [str(args.fixture.resolve()), options],
                    'kwargs': {},
                },
                observed_preconditions=(
                    'owned_fixture_checkpoint',
                    'empty_scene_observed',
                    'checkpoint_valid',
                    'empty_avatar_scene_observed',
                ),
                timeout=120,
            )
            record['import'] = imported
            save('import_returned')
            returned(imported)
            post = NativeCodec().decode(imported['result'])['postcondition']
            record['native_import_observation'] = post
            expected = session.inspect().value
            record['garment_snapshot'] = expected
            if args.inspect_simulation:
                record['simulation_inputs'] = asyncio.run(inspect_via_mcp(context, args.pid))
                record['observation_transport'] = 'in_process_MCP_protocol'
                save('simulation_inputs_observed')
            if args.avatar:
                record['avatar_count'] = read('GetAvatarCount', [], 'export_api')
                if record['avatar_count'] != 1 or expected['patterns'] != pattern_before_avatar:
                    raise ValueError('Avatar import presence mismatch')
            else:
                count = read('GetSeamlinePairGroupCount', [])
                record['seam_group_count'] = count
                record['stitch_properties'] = read('GetAllStitchProperty', [])
                # Bound follow-up inventory; raw all-stitch response is retained in full.
                record['group_names'] = [
                    read('GetSeamlinePairGroupName', [i]) for i in range(min(count, 8))
                ]
                record['memberships'] = {
                    str(row['index']): read('GetSeamlinePairGroupListInPattern', [row['index']])
                    for row in expected['patterns'][:8]
                }
            save('schema_observed')
            if snapshot_hash(session.inspect().value) != snapshot_hash(expected):
                raise ValueError('Scene changed during observation; restore refused')
            if args.pattern_fixture:
                record['combined_fixture_save'] = session.save_copy(
                    str(root / 'avatar-pattern-fixture.zprj')
                )
                if not record['combined_fixture_save']['valid']:
                    raise ValueError('Combined fixture save failed')
                save('combined_fixture_saved')
            record['restore'] = session.restore(checkpoint)
            record['final'] = session.inspect().value
            record['final_avatar_count'] = read('GetAvatarCount', [], 'export_api')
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


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deployment', type=Path, required=True)
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--fixture-sha256', required=True)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--output-root', type=Path, required=True)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--avatar', action='store_true')
    parser.add_argument('--inspect-simulation', action='store_true')
    parser.add_argument('--pattern-fixture', type=Path)
    parser.add_argument('--pattern-fixture-sha256')
    run(parser.parse_args())
