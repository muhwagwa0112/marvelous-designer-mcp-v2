"""Restore an owned avatar after host-side result serialization failed, without replay."""

import argparse
import sqlite3
from pathlib import Path

from marvd_mcp.atomic import sha256_file
from marvd_mcp.bootstrap import create_v3_runtime
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.shared.codec import canonical_bytes, digest, loads
from marvd_mcp.shared.protocol import validate_receipt, validate_request


def run(args):
    previous = loads(args.journey.read_bytes())
    output = args.output
    if (
        output.exists()
        or previous.get('phase') != 'import_returned'
        or previous.get('kind') != 'native_avatar_import'
    ):
        raise ValueError('Expected unrecovered owned avatar serialization failure')
    context = create_v3_runtime(args.deployment, allow_local_edits=True, allow_local_restore=True)
    bridge = context.bridge
    db = sqlite3.connect((bridge.root / 'state-v3.sqlite3').as_uri() + '?mode=ro', uri=True)
    try:
        if db.execute('SELECT COUNT(*) FROM writers').fetchone()[0]:
            raise ValueError(
                'Native writer unresolved; serialization-only recovery is not applicable'
            )
        rows = db.execute(
            'SELECT payload,receipt,state FROM requests ORDER BY updated_at DESC'
        ).fetchall()
    finally:
        db.close()
    saved, authenticated = {}, []
    found = False
    for payload, receipt_bytes, state in rows:
        request = validate_request(loads(bytes(payload)), bridge.secret)
        if state != 'responded' or receipt_bytes is None:
            raise ValueError('Native request unresolved')
        receipt = loads(bytes(receipt_bytes))
        validate_receipt(receipt, request, bridge.secret)
        result = receipt['operation_result']
        authenticated.append({'request': request, 'receipt': receipt})
        if request['request_id'] == previous['import']['request_id']:
            if digest(result) != digest(previous['import']):
                raise ValueError('Import receipt differs from saved journey')
            found = True
            break
        capability = request['operation']['capability_id']
        binding = bridge.bindings.get(capability)
        if (
            binding is None
            or set(binding['effects']) != {'scene_read'}
            or result['effect_state'] != 'none'
            or result['api_outcome'] != 'success'
        ):
            raise ValueError('Unexpected subsequent mutation or failed read')
        saved.setdefault(capability, result)
    if not found:
        raise ValueError('Authenticated original import missing')
    report = {
        'status': 'recovering',
        'original_journey_unchanged': True,
        'native_replayed': False,
        'historical_receipts': authenticated,
        'failure': 'host JSON rejected decoded quality tuple',
    }
    output.write_bytes(canonical_bytes(report))
    session = bridge.session(args.pid)

    def read(module, function, args=()):
        response = session.call(
            {
                'kind': 'api',
                'capability_id': 'api.' + module + '.' + function,
                'module': module,
                'function': function,
                'workflow': None,
                'args': list(args),
                'kwargs': {},
            },
            observed_preconditions=('scene_observed',),
        )
        report.setdefault('fresh_receipts', []).append(response)
        return returned(response)

    with session.writer():
        current = session.inspect().value
        checkpoint = previous['checkpoint']
        if (
            current['instance'] != checkpoint['instance']
            or current['patterns']
            or Path(session.original_path).resolve() != Path(checkpoint['path']).resolve()
            or sha256_file(Path(previous['original_path'])) != previous['original_sha256']
        ):
            raise ValueError('Owned avatar scene or original file changed')
        for module, function, args in [
            ('export_api', 'GetAvatarCount', []),
            ('export_api', 'GetAvatarNameList', []),
            ('utility_api', 'GetAvatarProperties', [0]),
        ]:
            capability = 'api.' + module + '.' + function
            if read(module, function, args) != returned(saved[capability]):
                raise ValueError('Avatar differs from last authenticated observation')
        report['restore'] = session.restore(checkpoint)
        report['final'] = session.inspect().value
        report['final_avatar_count'] = read('export_api', 'GetAvatarCount')
        if (
            not report['restore']['valid']
            or report['final']['patterns']
            or report['final_avatar_count'] != 0
            or sha256_file(Path(previous['original_path'])) != previous['original_sha256']
        ):
            raise ValueError('Original restoration failed')
        report.update(status='restored', original_file_preserved=True)
        output.write_bytes(canonical_bytes(report))
        print(str(output))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deployment', type=Path, required=True)
    parser.add_argument('--journey', type=Path, required=True)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    run(parser.parse_args())
