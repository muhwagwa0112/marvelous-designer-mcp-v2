"""Read the ordered recording, USD export and stopped Qt observation from one V4 job."""

import sqlite3
from pathlib import Path

from .shared.codec import NativeCodec, digest, loads
from .shared.command_v4 import parse_command, validate_receipt_v4
from .shared.protocol import InstanceIdentity


def read_cadence_sequence(deployment, config, secret, job_id, candidate):
    document = candidate['document']
    instance = InstanceIdentity.from_mapping(document['instance'])
    ids = {
        phase: candidate['signed_' + phase + '_request']['request_id']
        for phase in ('recording', 'export')
    }
    qt = 'workflow.qt_animation_state'
    query = """
        SELECT c.raw_bytes, r.receipt_json, r.receipt_hash, e.seq
          FROM commands_v4 c JOIN receipts_v4 r USING (request_id)
          JOIN execution_events_v4 e ON e.request_id = c.request_id AND e.kind = 'issued'
         WHERE c.job_id = ? AND c.state = 'receipted' AND r.conflicting = 0
           AND c.command_sha256 = r.command_sha256 AND c.receipt_hash = r.receipt_hash
           AND (c.request_id IN (?, ?) OR
                json_extract(CAST(c.raw_bytes AS TEXT), '$.operation.capability_id') = ?)
         ORDER BY e.seq
    """
    path = Path(config['state_root']) / 'state-v3.sqlite3'
    native = {}
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
        for raw, stored, receipt_hash, _ in db.execute(query, (job_id, *ids.values(), qt)):
            request = loads(raw)
            parsed = parse_command(
                request,
                secret,
                instance=instance,
                authority_root=deployment['authority_root'],
                accepted_versions=(4,),
                authorize_entry=False,
            )
            receipt = validate_receipt_v4(
                loads(stored),
                parsed,
                secret=secret,
                physical_instance_key=instance.key,
                plugin_nonce=str(instance.plugin_session_nonce),
            )
            capability = request['operation']['capability_id']
            value = receipt['operation_result']
            if not (
                receipt['job_id'] == job_id
                and digest(receipt) == receipt_hash
                and receipt['config_sha256'] == deployment['config_sha256']
                and receipt['contract_sha256']
                == deployment['native_bindings'][capability]['contract_sha256']
                and receipt['document_id'] == document['document_id']
                and receipt['document_generation'] == document['document_generation']
                and receipt['native_entry_state'] == 'returned'
                and receipt['return_kind'] == 'synchronous'
                and value['native_started'] is True
                and value['evidence_origin'] == 'md_native'
                and value['transport_state'] == 'responded'
                and value['api_outcome'] == 'success'
            ):
                raise ValueError('HOST_CADENCE_V4_RECEIPT_SCOPE_MISMATCH')
            if capability == qt:
                if (
                    'export' in native
                    and request['session_id'] == native['export'][0]['session_id']
                    and value['effect_state'] == 'none'
                    and value['postcondition_state'] in {'passed', 'not_applicable'}
                    and NativeCodec().decode(value['result']) == candidate['qt_after_cache']
                ):
                    return native, parsed.request_id
                continue
            phase = 'export' if 'recording' in native else 'recording'
            if not (
                ids[phase] == parsed.request_id
                and request == candidate['signed_' + phase + '_request']
                and receipt == candidate['signed_' + phase + '_receipt']
            ):
                raise ValueError('HOST_CADENCE_V4_PHASE_MISMATCH')
            native[phase] = (request, value)
    raise ValueError('HOST_CADENCE_SIGNED_STOP_READBACK_REQUIRED')
