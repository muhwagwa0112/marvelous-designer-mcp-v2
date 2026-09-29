"""Restore owned fixture after artifact validation fails, without re-exporting."""

import argparse
import sqlite3
from pathlib import Path

from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.scene.restoration import _ROW_DERIVED
from marvd_mcp.shared.codec import canonical_bytes, loads
from marvd_mcp.shared.protocol import validate_receipt, validate_request


def run(args):
    record = loads(args.journey.read_bytes())
    output = args.output
    if output.exists() or record['status'] != 'incomplete' or not record['samples']:
        raise ValueError('Unrecovered incomplete export observation required')
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    bridge = context.bridge
    db = sqlite3.connect((bridge.root / 'state-v3.sqlite3').as_uri() + '?mode=ro', uri=True)
    try:
        if db.execute('SELECT COUNT(*) FROM writers').fetchone()[0]:
            raise ValueError('Unresolved writer')
        rows = db.execute(
            'SELECT payload,receipt,state FROM requests ORDER BY updated_at DESC'
        ).fetchall()
    finally:
        db.close()
    receipts, found = [], False
    for raw_request, raw_receipt, state in rows:
        request = validate_request(loads(bytes(raw_request)), bridge.secret)
        if state != 'responded' or raw_receipt is None:
            raise ValueError('Unresolved native request')
        receipt = loads(bytes(raw_receipt))
        validate_receipt(receipt, request, bridge.secret)
        result = receipt['operation_result']
        if result['api_outcome'] != 'success' or result['effect_state'] in {'unknown', 'partial'}:
            raise ValueError('Native operation not settled')
        receipts.append({'request': request, 'receipt': receipt})
        if request['request_id'] == record['fixture_import']['request_id']:
            found = True
            break
        binding = bridge.bindings[request['operation']['capability_id']]
        if set(binding['effects']) - {'scene_read', 'file_write'}:
            raise ValueError('Unexpected later scene mutation')
    if not found:
        raise ValueError('Owned fixture import not authenticated')
    report = {
        'status': 'recovering',
        'original_failure_preserved': True,
        'native_replayed': False,
        'historical_receipts': receipts,
    }
    output.write_bytes(canonical_bytes(report))
    session = bridge.session(args.pid)

    def avatars():
        value = session.call(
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
        report.setdefault('avatar_receipts', []).append(value)
        return returned(value)

    def native_rows(snapshot, kind):
        return [{k: v for k, v in row.items() if k not in _ROW_DERIVED} for row in snapshot[kind]]

    with session.writer():
        current = session.inspect().value
        expected = record['fixture_snapshot']
        if (
            current['instance'] != expected['instance']
            or current['runtime_fingerprint'] != expected['runtime_fingerprint']
            or Path(session.original_path).resolve()
            != Path(expected['document_observation']['active_path']).resolve()
            or any(
                native_rows(current, kind) != native_rows(expected, kind)
                for kind in ('patterns', 'fabrics')
            )
            or avatars() != args.expected_avatars
            or sha256_file(Path(record['original_path'])) != record['original_sha256']
        ):
            raise ValueError('Owned source changed; restore refused')
        report['restore'] = session.restore(record['original_checkpoint'])
        report['final'] = session.inspect().value
        report['final_avatar_count'] = avatars()
        if (
            not report['restore']['valid']
            or report['final']['patterns']
            or report['final_avatar_count'] != 0
            or sha256_file(Path(record['original_path'])) != record['original_sha256']
        ):
            raise ValueError('Original restoration failed')
        report.update(status='restored', original_file_preserved=True)
        output.write_bytes(canonical_bytes(report))
        print(str(output))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deployment', type=Path, required=True)
    parser.add_argument('--journey', type=Path, required=True)
    parser.add_argument('--expected-avatars', type=int, choices=(0, 1), required=True)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    run(parser.parse_args())
