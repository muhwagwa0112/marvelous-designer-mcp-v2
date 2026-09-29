"""Measure the explicit native project-open path on the live host (WP04, AC-027).

Checkpoints the owned empty original, opens an owned ZPRJ through compile_open_project - the
explicit native api.import_api.ImportZprjW call carrying a typed ImportZPRJOption, never a modal
ImportFile fallback - reads the opened target back from the native scene observers, then restores
the original and proves both the empty scene and the original file hash came back.
"""

import argparse
from pathlib import Path
from uuid import uuid4

from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.shared.codec import canonical_bytes

PRECONDITIONS = (
    'project_load_semantics_explicit',
    'checkpoint_valid',
    'import_zprj_codec_registered',
)


def _target_rows(snapshot):
    fabric_names = {row['index']: row.get('name') for row in snapshot['fabrics']}
    return {
        'patterns_count': len(snapshot['patterns']),
        'fabrics_count': len(snapshot['fabrics']),
        'patterns': [
            {
                'name': row.get('name'),
                'uuid': (row.get('information') or {}).get('uuid'),
                'area': row.get('area'),
                'fabric_name': fabric_names.get(row.get('fabric_index')),
            }
            for row in snapshot['patterns']
        ],
        'fabric_names': sorted(name for name in fabric_names.values() if name),
        'active_path': (snapshot.get('document_observation') or {}).get('active_path'),
    }


def run(args):
    if not args.execute or sha256_file(args.project) != args.project_sha256:
        raise ValueError('Explicit execution and unchanged opened project required')
    root = args.output_root.resolve() / ('project-open-' + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        'status': 'running',
        'kind': 'native_project_open',
        'project': str(args.project.resolve()),
        'project_sha256': args.project_sha256,
    }
    checkpoint = None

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
            checkpoint = session.checkpoint({'purpose': 'project_open_original'})
            record['checkpoint'] = checkpoint
            persist('checkpoint')
            if not checkpoint['valid']:
                raise ValueError('Original checkpoint invalid')
            # The open is the production compiler's explicit native request; the guard kwargs and
            # the native option object are built by the runtime, not by this probe.
            record['request'] = {
                'capability_id': 'api.import_api.ImportZprjW',
                'operation': compile_open_project(str(args.project.resolve())),
            }
            opened = session.call(
                compile_open_project(str(args.project.resolve())),
                internal_restore=True,
                observed_preconditions=PRECONDITIONS,
            )
            record['open_result'] = opened
            returned(opened)
            session._accept_native_project_path(opened)
            target = session.inspect().value
            record['target'] = _target_rows(target)
            record['target_avatar_count'] = avatars()
            persist('opened')
            if not record['target']['patterns_count'] or record['target_avatar_count'] < 1:
                raise ValueError('Opened target did not report the fixture content')
            if Path(record['target']['active_path'] or '') != args.project.resolve():
                raise ValueError('Opened target path does not match the requested project')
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
            record.update(status='opened_verified_and_restored', original_file_preserved=True)
            persist('opened_verified_and_restored')
    except BaseException as error:
        record.update(
            status='incomplete',
            error=str(error),
            error_type=type(error).__name__,
            replay_allowed=False,
        )
        persist('stopped')
        if checkpoint:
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
        context.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deployment', type=Path, required=True)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--project-sha256', required=True)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--output-root', type=Path, required=True)
    parser.add_argument('--execute', action='store_true')
    run(parser.parse_args())
