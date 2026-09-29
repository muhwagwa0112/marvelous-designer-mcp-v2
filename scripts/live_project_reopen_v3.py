"""Reopen an exported ZPRJ in MD and compare its content with the source snapshot.

Identity comparison is by pattern UUID plus geometry area, and by fabric name;
fabric indices are known to renumber, so they are never used as identity.
"""

import argparse
from pathlib import Path
from uuid import uuid4

from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.shared.codec import canonical_bytes, loads


def _rows(snapshot):
    fabric_names = {row['index']: row.get('name') for row in snapshot['fabrics']}
    patterns = []
    for row in snapshot['patterns']:
        information = row.get('information') or {}
        patterns.append(
            {
                'name': row.get('name'),
                'uuid': information.get('uuid'),
                'area': row.get('area'),
                'fabric_name': fabric_names.get(row.get('fabric_index')),
            }
        )
    return {
        'patterns': patterns,
        'fabric_names': sorted(name for name in fabric_names.values() if name),
    }


def _compare(expected, actual, area_tolerance=1e-3):
    problems = []
    want = {row['uuid']: row for row in expected['patterns'] if row['uuid']}
    got = {row['uuid']: row for row in actual['patterns'] if row['uuid']}
    if len(want) != len(expected['patterns']) or len(got) != len(actual['patterns']):
        problems.append('pattern UUID missing or duplicated')
    if set(want) != set(got):
        problems.append(
            {
                'reason': 'pattern_uuid_set_mismatch',
                'missing': sorted(set(want) - set(got)),
                'unexpected': sorted(set(got) - set(want)),
            }
        )
    for identifier in sorted(set(want) & set(got)):
        left, right = want[identifier], got[identifier]
        if left['name'] != right['name']:
            problems.append(
                {
                    'reason': 'pattern_name_mismatch',
                    'uuid': identifier,
                    'expected': left['name'],
                    'actual': right['name'],
                }
            )
        if (
            left['area'] is None
            or right['area'] is None
            or abs(float(left['area']) - float(right['area'])) > area_tolerance
        ):
            problems.append(
                {
                    'reason': 'pattern_area_mismatch',
                    'uuid': identifier,
                    'expected': left['area'],
                    'actual': right['area'],
                }
            )
        if left['fabric_name'] != right['fabric_name']:
            problems.append(
                {
                    'reason': 'pattern_fabric_name_mismatch',
                    'uuid': identifier,
                    'expected': left['fabric_name'],
                    'actual': right['fabric_name'],
                }
            )
    missing_fabrics = sorted(set(expected['fabric_names']) - set(actual['fabric_names']))
    if missing_fabrics:
        problems.append(
            {
                'reason': 'fabric_name_missing',
                'missing': missing_fabrics,
                'actual': actual['fabric_names'],
            }
        )
    return problems


def run(args):
    if not args.execute or sha256_file(args.project) != args.project_sha256:
        raise ValueError('Explicit execution and unchanged exported project required')
    source = loads(args.source_journey.read_bytes())
    expected = _rows(source['fixture_snapshot'])
    root = args.output_root.resolve() / ('project-reopen-' + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {
        'status': 'running',
        'kind': 'actual_MD_exported_project_reopen',
        'expected': expected,
        'comparison_scope': 'pattern_uuid_name_area_and_fabric_name',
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
            checkpoint = session.checkpoint({'purpose': 'project_reopen_original'})
            record['checkpoint'] = checkpoint
            persist('checkpoint')
            if not checkpoint['valid']:
                raise ValueError('Original checkpoint invalid')
            opened = session.call(
                compile_open_project(str(args.project.resolve())),
                internal_restore=True,
                observed_preconditions=(
                    'project_load_semantics_explicit',
                    'checkpoint_valid',
                    'import_zprj_codec_registered',
                ),
            )
            record['project_open'] = opened
            returned(opened)
            session._accept_native_project_path(opened)
            reopen = session.inspect().value
            record['reopened'] = reopen
            actual = _rows(reopen)
            record['actual'] = actual
            record['problems'] = _compare(expected, actual)
            persist('reopened')
            if record['problems']:
                raise ValueError('Exported project does not match its source snapshot')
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
            record.update(status='reopened_verified_and_restored', original_file_preserved=True)
            persist('reopened_verified_and_restored')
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
        context.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deployment', type=Path, required=True)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--project-sha256', required=True)
    parser.add_argument('--source-journey', type=Path, required=True)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--output-root', type=Path, required=True)
    parser.add_argument('--execute', action='store_true')
    run(parser.parse_args())
