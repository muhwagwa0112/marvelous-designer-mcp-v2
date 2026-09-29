"""Diagnostic: run OutlinePatternObserver on a known fixture pattern and on a fresh one."""

import argparse
import traceback
from pathlib import Path
from uuid import uuid4

from marvd_mcp.adapters.pattern import PatternSpec, compile_pattern
from marvd_mcp.adapters.project import compile_open_project
from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.geometry import contour_from_points
from marvd_mcp.geometry.outline_observer import OutlinePatternObserver
from marvd_mcp.shared.codec import canonical_bytes, digest


def run(args):
    if not args.execute or sha256_file(args.fixture) != args.fixture_sha256:
        raise ValueError('Explicit execution and unchanged owned fixture required')
    root = args.output_root.resolve() / ('outline-probe-' + str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    session = context.bridge.session(args.pid)
    record = {'status': 'running', 'observations': []}
    observer = OutlinePatternObserver()

    def persist(phase):
        record['phase'] = phase
        (root / 'journey.json').write_bytes(canonical_bytes(record))
        print(phase, str(root), flush=True)

    def observe(index, label):
        snapshot = session.inspect()
        entry = {'label': label, 'pattern_index': index}
        try:
            observed = observer.observe_pattern(session, snapshot, index)
            entry.update(
                ok=True,
                path_count=len(observed.paths),
                paths=[
                    {
                        'child_index': path.child_index,
                        'closed': path.closed,
                        'winding': path.winding,
                        'edges': [
                            {
                                'segment_index': e.segment_index,
                                'length_mm': e.length_mm,
                                'start': [e.points_mm[0].x, e.points_mm[0].y],
                                'end': [e.points_mm[-1].x, e.points_mm[-1].y],
                            }
                            for e in path.edges
                        ],
                    }
                    for path in observed.paths
                ],
            )
        except BaseException as error:
            entry.update(
                ok=False,
                error_type=type(error).__name__,
                error=str(error),
                traceback=traceback.format_exc()[-1500:],
            )
        record['observations'].append(entry)
        persist('observe:' + label)
        return entry

    checkpoint = None
    try:
        with session.writer():
            before = session.inspect().value
            if before['patterns']:
                raise ValueError('Expected empty original scene')
            original = Path(session.original_path)
            record.update(
                before=before, original_path=str(original), original_sha256=sha256_file(original)
            )
            checkpoint = session.checkpoint({'purpose': 'outline_probe_original'})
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
            if snapshot['patterns_count'] != 2:
                raise ValueError('Expected owned two-pattern fixture')
            record['fixture_snapshot'] = snapshot
            observe(0, 'fixture_pattern_0')
            # Fresh pattern through the same documented call the recipe uses.
            outline = contour_from_points(
                [(0, 0), (100, 0), (100, 150), (0, 150)], unit='mm', closed=True
            )
            compiled = compile_pattern(
                PatternSpec('front', 'MCP_OUTLINE_PROBE', outline), native_unit='mm'
            )
            created = session.call(
                compiled.creation_operation(),
                timeout=120,
                observed_preconditions=('owned_fixture_checkpoint', 'checkpoint_valid'),
            )
            record['creation'] = created
            index = returned(created)
            # The rename needs the same reviewed target guard the production route uses.
            current = session.inspect().value
            rows = [row for row in current['patterns'] if row['index'] == index]
            if len(rows) != 1:
                raise ValueError('Fresh pattern row not observed')
            renamed = session.call(
                {
                    'kind': 'api',
                    'capability_id': 'api.pattern_api.SetPatternPieceName',
                    'module': 'pattern_api',
                    'function': 'SetPatternPieceName',
                    'workflow': None,
                    'args': [index, compiled.name],
                    'kwargs': {},
                },
                timeout=120,
                observed_preconditions=('target_resolved',),
                target_preconditions=session.target_guard(rows[0], current),
            )
            record['rename'] = renamed
            returned(renamed)
            record['created_index'] = index
            try:
                raw = returned(
                    session.call(
                        {
                            'kind': 'api',
                            'capability_id': 'api.pattern_api.GetPatternInputInformation',
                            'module': 'pattern_api',
                            'function': 'GetPatternInputInformation',
                            'workflow': None,
                            'args': [index],
                            'kwargs': {},
                        },
                        observed_preconditions=('scene_observed', 'target_resolved'),
                    )
                )
                record['created_input_information'] = raw
                record['created_input_sha256'] = digest(raw)
            except BaseException as read_error:
                record['created_input_error'] = (
                    type(read_error).__name__ + ': ' + str(read_error)[:160]
                )
            observe(index, 'fresh_pattern')
        with session.writer():
            record['restore'] = session.restore(checkpoint)
            record['final'] = session.inspect().value
            if (
                not record['restore']['valid']
                or record['final']['patterns']
                or sha256_file(original) != record['original_sha256']
            ):
                raise ValueError('Original restoration failed')
            record.update(status='observed_and_restored', original_file_preserved=True)
            persist('observed_and_restored')
    except BaseException as error:
        record.update(status='incomplete', error=str(error), error_type=type(error).__name__)
        persist('stopped')
        if checkpoint is not None:
            with session.writer():
                try:
                    record['failure_restore'] = session.restore(checkpoint)
                    record['final'] = session.inspect().value
                except Exception as restore_error:
                    record['failure_restore_error'] = type(restore_error).__name__
            persist('stopped')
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
    run(parser.parse_args())
