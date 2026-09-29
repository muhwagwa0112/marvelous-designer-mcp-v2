"""Consumer-only complete history classification after an authenticated fixture prefix.

No recovery defaults changed; a host revocation is never a native receipt or a PASS.
"""

import hashlib
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from marvd_mcp.broker.checkpoint_authority import pin, require
from marvd_mcp.broker.no_entry_settlement import _authenticated_stored
from marvd_mcp.shared.codec import digest, loads, verify
from marvd_mcp.shared.command_v4 import parse_command
from marvd_mcp.shared.fence import InstanceGuard
from marvd_mcp.shared.protocol import strict_uuid, timestamp


@dataclass(frozen=True)
class ContinuationHistory:
    commands: tuple
    producer_receipts: tuple
    native_suffix: tuple
    host_controls: tuple
    native_rows: tuple = ()
    next_native_admission_required: bool = True


def _read_control(ref, secret):
    path = Path(ref['path'])
    raw = path.read_bytes()
    require(
        not path.is_symlink()
        and len(raw) == ref['size']
        and hashlib.sha256(raw).hexdigest() == ref['sha256'],
        'CONTINUATION_CONTROL_REFERENCE_CHANGED',
    )
    value = loads(raw)
    require(
        verify(value, secret)
        and value.get('kind')
        in {
            'guarded_host_expired_plan_read_cancellation',
            'guarded_host_expired_fixture_read_cancellation',
        },
        'CONTINUATION_CONTROL_SIGNATURE_OR_KIND',
    )
    return value


def _revoked(db, jobs, client, row, wire, control, baseline, installation, bindings):
    parsed = parse_command(
        wire,
        client.secret,
        instance=client.paths.instance,
        authority_root=client.authority_root,
        authorize_entry=False,
        accepted_versions=client.accepted_versions,
    )
    f = parsed.fence
    rid = parsed.request_id
    identity = client.paths.instance
    fixture_control = control['kind'] == 'guarded_host_expired_fixture_read_cancellation'
    workflow = 'scene_info' if fixture_control else 'list_fabrics'
    op = wire['operation']
    cap = 'workflow.' + workflow
    b = bindings.get(cap, {})
    require(
        op
        == {
            'kind': 'workflow',
            'capability_id': cap,
            'module': None,
            'function': None,
            'workflow': workflow,
            'args': [],
            'kwargs': {},
        }
        and b.get('effects') == ['scene_read']
        and b.get('return_rule') == 'GetterValue'
        and b.get('paths') == []
        and b.get('required_postconditions') == []
        and not b.get('invalidates_topology')
        and wire['contract_sha256'] == b.get('contract_sha256'),
        'CONTINUATION_ONLY_EXPIRED_PLAN_FABRIC_READ',
    )
    require(
        control['request_id'] == rid
        and control['job_id'] == f.job_id
        and control['permit_id'] == f.permit_id
        and control['original_command_sha256'] == parsed.command_sha256
        and control['raw_command_sha256'] == hashlib.sha256(bytes(row['raw_bytes'])).hexdigest(),
        'CONTINUATION_CONTROL_COMMAND_SCOPE',
    )
    scope = {
        'request_id': rid,
        'command_sha256': parsed.command_sha256,
        'instance_process_key': identity.key,
        'plugin_nonce': identity.plugin_session_nonce,
        'broker_id': f.broker_instance_id,
        'epoch': f.epoch,
        'job_id': f.job_id,
        'step_id': f.step_id,
        'permit_id': f.permit_id,
        'document_id': wire['document_id'],
        'document_generation': f.document_generation,
        'policy_hash': f.policy_grant_sha256,
    }
    require(all(row[k] == v for k, v in scope.items()), 'CONTINUATION_COMMAND_STORE_SCOPE')
    permit = db.execute('SELECT * FROM permits_v4 WHERE request_id=?', (rid,)).fetchone()
    expected = {
        k: v
        for k, v in scope.items()
        if k
        in {
            'request_id',
            'permit_id',
            'command_sha256',
            'broker_id',
            'epoch',
            'job_id',
            'step_id',
            'document_generation',
        }
    }
    expected.update(physical_instance_key=identity.key, grant_hash=f.policy_grant_sha256)
    require(
        permit is not None
        and all(permit[k] == v for k, v in expected.items())
        and row['state'] == 'revoked'
        and row['receipt_hash'] is None
        and row['native_return_kind'] is None
        and permit['state'] == 'revoked'
        and permit['entered_at'] is None,
        'CONTINUATION_NOT_UNENTERED_REVOCATION',
    )
    deadline = timestamp(wire['deadline_at'])
    events = [
        dict(e)
        for e in db.execute(
            'SELECT * FROM execution_events_v4 WHERE request_id=? ORDER BY seq', (rid,)
        )
    ]
    kinds = [e['kind'] for e in events]
    require(
        kinds in (['issued', 'permit_revoked'], ['issued', 'unknown', 'permit_revoked'])
        and loads(events[-1]['detail_json'])
        == {
            'reason_code': 'AUTHORIZED_EXPIRED_FIXTURE_READ_CANCEL'
            if fixture_control
            else 'AUTHORIZED_EXPIRED_PLAN_READ_CANCEL'
        }
        and events == control['events_after']
        and events[:-1] == control['original_events'],
        'CONTINUATION_REVOCATION_EVENT_CHANGED',
    )
    require(
        deadline == permit['expires_at'] == control['deadline']
        and deadline <= events[-1]['at'] <= control['recorded_at'] <= time.time()
        and control['result'] == {'revoked': True, 'reason_code': None}
        and control['after_command_state'] == control['after_permit_state'] == 'revoked',
        'CONTINUATION_REVOCATION_NOT_EXPIRED_CAS',
    )
    require(
        not client.paths.file('markers', rid).exists()
        and not client.paths.file('receipts', rid).exists()
        and db.execute('SELECT COUNT(*) FROM receipts_v4 WHERE request_id=?', (rid,)).fetchone()[0]
        == 0,
        'CONTINUATION_REVOKED_NATIVE_EVIDENCE_PRESENT',
    )
    job = jobs.execute('SELECT * FROM jobs WHERE id=?', (f.job_id,)).fetchone()
    if fixture_control:
        require(
            job is not None
            and job['kind'] == 'qualification.fixture'
            and job['state'] == 'unknown',
            'SAVED_FIXTURE_JOB_REQUIRED',
        )
        request = loads(job['request_json'])
        require(
            request == control['request']
            and digest(request) == control['request_digest']
            and request['deployment'] == installation['deployment_path']
            and request['pid'] == identity.pid
            and request['owned_fixture_ref'] == baseline['result']['fixture']['fixture_ref']
            and request['payload']['action'] == 'reopen'
            and request['payload']['path'] == control['imported_artifact']['path']
            and control['instance'] == identity.to_dict()
            and control['config_sha256'] == wire['config_sha256']
            and control['original_source_commit'] == baseline['source_commit']
            and control['source_sha256'] == baseline['result']['fixture']['artifact']['sha256'],
            'SAVED_FIXTURE_CONTROL_SCOPE',
        )
        before = control['permit_before']
        require(
            digest(before) == control['permit_before_sha256']
            and before['state'] == 'issued'
            and before['entered_at'] is None
            and all(before[k] == v for k, v in expected.items()),
            'SAVED_FIXTURE_PRIOR_PERMIT_CHANGED',
        )
        imported = db.execute(
            'SELECT * FROM commands_v4 WHERE request_id=?', (control['import_request_id'],)
        ).fetchone()
        require(
            imported is not None and imported['job_id'] == f.job_id, 'SAVED_FIXTURE_IMPORT_MISSING'
        )
        receipt, sha = _authenticated_stored(db, client, imported)
        command = loads(bytes(imported['raw_bytes']))
        require(
            command['operation']['capability_id'] == 'api.import_api.ImportZprjW'
            and command['operation']['args'][0] == request['payload']['path']
            and imported['command_sha256'] == control['import_command_sha256']
            and sha == control['import_receipt_ref']['sha256']
            and receipt['effect_state'] == 'applied'
            and receipt['postcondition_state'] == 'passed'
            and receipt['api_outcome'] == 'success',
            'SAVED_FIXTURE_IMPORT_CHANGED',
        )
        artifact = control['imported_artifact']
        require(
            hashlib.sha256(Path(artifact['path']).read_bytes()).hexdigest() == artifact['sha256'],
            'SAVED_ARTIFACT_CHANGED',
        )
        return {
            'request_id': rid,
            'classification': 'host_revoked_unentered_read',
            'native_receipt': None,
            'native_pass': False,
            'job_id': f.job_id,
            'job_state_preserved': job['state'],
            'import_request_id': control['import_request_id'],
            'artifact': artifact,
            'prior_control_sha256': control['prior_control_sha256'],
        }
    require(
        job is not None and job['kind'] == 'domain.plan' and job['state'] in {'failed', 'unknown'},
        'CONTINUATION_FAILED_PLAN_JOB_REQUIRED',
    )
    request = loads(job['request_json'])
    result = loads(job['result_json'])
    require(
        request['deployment'] == installation['deployment_path']
        and request['pid'] == identity.pid
        and request['owned_fixture_ref'] == baseline['result']['fixture']['fixture_ref']
        and result['plan_id'] == control['plan_id'],
        'CONTINUATION_JOB_PLAN_SCOPE',
    )
    plan_path = (
        Path(client.execution.database.path).parent
        / 'plans'
        / (strict_uuid(control['plan_id']) + '.json')
    )
    raw_plan = plan_path.read_bytes()
    plan = loads(raw_plan)
    require(
        verify(plan, client.secret)
        and plan['id'] == control['plan_id']
        and plan['kind'] == 'sealed_live_plan',
        'CONTINUATION_PLAN_SIGNATURE',
    )
    approval = plan['approval_scope']
    snapshot = plan['snapshot']
    require(
        approval['instance'] == identity.to_dict()
        and snapshot['instance'] == identity.to_dict()
        and approval['config_sha256'] == wire['config_sha256']
        and approval['document_id'] == wire['document_id'] == snapshot['document_id']
        and approval['output_path'] == request['output_path']
        and digest(approval) == plan['approval_sha256']
        and approval['plan_sha256'] == plan['intent']['plan_sha256'],
        'CONTINUATION_PLAN_SCOPE',
    )
    artifact = baseline['result']['fixture']['artifact']
    require(
        control['source_sha256'] == artifact['sha256']
        and Path(snapshot['document_observation']['active_path']).resolve()
        == Path(artifact['path']).resolve(),
        'CONTINUATION_SOURCE_SCOPE',
    )
    # This is the signed historical pre-rollback file digest, NOT the current plan digest.
    old_sha = control['plan_sha256']
    require(
        type(old_sha) is str
        and len(old_sha) == 64
        and all(c in '0123456789abcdef' for c in old_sha),
        'CONTINUATION_HISTORICAL_PLAN_HASH_INVALID',
    )
    return {
        'request_id': rid,
        'classification': 'host_revoked_unentered_read',
        'native_receipt': None,
        'native_pass': False,
        'job_id': f.job_id,
        'job_state_preserved': job['state'],
        'plan_id': plan['id'],
        'plan_status': plan['status'],
        'historical_plan_sha256': old_sha,
        'current_signed_plan_sha256': hashlib.sha256(raw_plan).hexdigest(),
        'source_sha256': control['source_sha256'],
    }


def classify_continuation_history(
    *,
    client,
    baseline,
    installation,
    host_control_refs=(),
    _terminal_context=None,
    _terminal_session=None,
):
    """Read-only snapshot under the existing physical guard; no cancellation or admission."""
    from marvd_mcp.shared.bootstrap import verify_bundle
    from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config, read_secret

    cfg = load_bridge_config(installation['sidecar_path'])
    require(read_secret(cfg) == client.secret, 'CONTINUATION_SECRET_SCOPE')
    config_sha = compute_config_digest(cfg)
    verify_bundle(installation['bundle_root'], installation['bundle_id'])
    bindings = loads((Path(installation['bundle_root']) / 'native_bindings.json').read_bytes())
    allowed = set()
    if _terminal_context is not None:
        from .terminal_inspection import _TerminalHistory

        require(type(_terminal_context) is _TerminalHistory, 'SAVED_TYPED_TERMINAL_REQUIRED')
        allowed = set(_terminal_context.job_ids)
    controls = {}
    refs = {}
    for ref in host_control_refs:
        value = _read_control(ref, client.secret)
        rid = value['request_id']
        require(rid not in controls, 'CONTINUATION_DUPLICATE_CONTROL')
        controls[rid] = value
        refs[rid] = dict(ref)
    guard = InstanceGuard.for_instance(client.paths.instance.to_dict(), timeout_ms=0)
    admission = guard.acquire()
    require(admission.acquired, 'CONTINUATION_GUARD_BUSY')
    try:
        require(not admission.abandoned, 'CONTINUATION_ABANDONED_GUARD')
        with (
            sqlite3.connect(
                Path(client.execution.database.path).resolve().as_uri() + '?mode=ro', uri=True
            ) as db,
            sqlite3.connect(
                Path(client.authority_root, 'jobs.sqlite3').resolve().as_uri() + '?mode=ro',
                uri=True,
            ) as jobs,
        ):
            db.row_factory = jobs.row_factory = sqlite3.Row
            db.execute('BEGIN')
            jobs.execute('BEGIN')
            for table in ('requests', 'actions', 'journal'):
                require(
                    db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0,
                    'CONTINUATION_LEGACY_OR_WRITER_PRESENT',
                )
            writers = db.execute('SELECT * FROM writers').fetchall()
            if writers:
                from .ownership import validate_policy_grant

                require(
                    allowed
                    and _terminal_session is not None
                    and _terminal_session.instance == client.paths.instance,
                    'SAVED_FOREIGN_WRITER',
                )
                active = _terminal_session.bridge._owner.get()
                context = _terminal_session.bridge.job_context or {}
                require(
                    active is not None
                    and active[0] == client.paths.instance
                    and context.get('job_id') in allowed
                    and len(writers) == 1
                    and writers[0]['instance_key'] == client.paths.instance.key
                    and writers[0]['owner_token'] == active[1]
                    and writers[0]['session_id'] == _terminal_session.bridge.session_id
                    and loads(bytes(writers[0]['identity'])) == client.paths.instance.to_dict()
                    and writers[0]['recovery_required'] == 0
                    and writers[0]['lease_until'] > time.time(),
                    'SAVED_FOREIGN_WRITER',
                )
                validate_policy_grant(context['policy_grant'], mutation=False)
                current = jobs.execute(
                    'SELECT state,kind,request_json FROM jobs WHERE id=?', (context['job_id'],)
                ).fetchone()
                owner = jobs.execute(
                    'SELECT workflow_job_id FROM ownership WHERE instance_key=?',
                    (client.paths.instance.key,),
                ).fetchone()
                require(
                    current is not None
                    and current['state'] == 'running'
                    and current['kind'] == 'domain.read'
                    and loads(current['request_json']).get('payload')
                    == {'inspection': 'terminal_owned_close'}
                    and owner is not None
                    and owner['workflow_job_id'] == context['job_id'],
                    'SAVED_TERMINAL_WRITER_JOB_MISMATCH',
                )
            pending = jobs.execute(
                "SELECT id,kind,request_json FROM jobs WHERE state IN ('queued','running')"
            ).fetchall()
            require(
                all(
                    r['id'] in allowed
                    and r['kind'] == 'domain.read'
                    and loads(r['request_json']).get('payload')
                    == {'inspection': 'terminal_owned_close'}
                    for r in pending
                ),
                'CONTINUATION_JOB_PENDING',
            )
            owners = jobs.execute('SELECT * FROM ownership').fetchall()
            require(
                owners
                and all(
                    r['instance_key'] == client.paths.instance.key
                    and r['native_state'] == 'idle'
                    and (r['workflow_job_id'] is None or r['workflow_job_id'] in allowed)
                    for r in owners
                ),
                'CONTINUATION_OWNER_UNSETTLED_OR_FOREIGN',
            )
            commands = db.execute('SELECT * FROM commands_v4 ORDER BY rowid').fetchall()
            prefix = baseline['native_receipts']
            require(len(commands) >= len(prefix), 'CONTINUATION_PREFIX_MISSING')
            ordered = []
            native = []
            host = []
            seen = set()
            native_rows = []
            for position, row in enumerate(commands):
                rid = row['request_id']
                wire = loads(bytes(row['raw_bytes']))
                op = wire['operation']
                binding = bindings.get(op['capability_id'], {})
                require(
                    row['instance_process_key'] == client.paths.instance.key
                    and row['plugin_nonce'] == client.paths.instance.plugin_session_nonce
                    and client.paths.file('commands', rid).read_bytes() == bytes(row['raw_bytes']),
                    'CONTINUATION_QUEUE_SCOPE',
                )
                require(
                    wire['config_sha256'] == config_sha
                    and wire['contract_sha256'] == binding.get('contract_sha256')
                    and all(
                        op[k] == binding.get(k) for k in ('kind', 'module', 'function', 'workflow')
                    ),
                    'CONTINUATION_CONTRACT_SCOPE',
                )
                if row['state'] == 'revoked':
                    require(
                        position >= len(prefix) and rid in controls,
                        'CONTINUATION_DECLARED_CONTROL_REQUIRED',
                    )
                    item = _revoked(
                        db, jobs, client, row, wire, controls[rid], baseline, installation, bindings
                    )
                    require(
                        controls[rid]['receipt_count'] == position - len(host),
                        'CONTINUATION_CANCELLATION_PREFIX_COUNT',
                    )
                    item['control_ref'] = refs[rid]
                    host.append(item)
                    ordered.append(item)
                    seen.add(rid)
                else:
                    receipt, sha = _authenticated_stored(db, client, row)
                    require(
                        hashlib.sha256(client.paths.file('receipts', rid).read_bytes()).hexdigest()
                        == sha,
                        'CONTINUATION_RECEIPT_FILE_CHANGED',
                    )
                    native_rows.append(
                        {
                            'command': wire,
                            'receipt': receipt,
                            'receipt_sha256': sha,
                            'policy_hash': row['policy_hash'],
                            'created_at': row['created_at'],
                        }
                    )
                    entry = pin(native_rows[-1])
                    if position < len(prefix):
                        require(entry == prefix[position], 'CONTINUATION_PREFIX_CHANGED')
                    else:
                        job = jobs.execute(
                            'SELECT state,request_json FROM jobs WHERE id=?', (receipt['job_id'],)
                        ).fetchone()
                        require(
                            job is not None
                            and (
                                job['state'] in {'completed', 'failed', 'unknown', 'cancelled'}
                                or receipt['job_id'] in allowed
                            ),
                            'CONTINUATION_SUFFIX_JOB_UNSETTLED',
                        )
                        request = loads(job['request_json'])
                        require(
                            request.get('deployment') == installation['deployment_path']
                            and request.get('pid') == client.paths.instance.pid
                            and request.get(
                                'owned_fixture_ref', baseline['result']['fixture']['fixture_ref']
                            )
                            == baseline['result']['fixture']['fixture_ref'],
                            'CONTINUATION_SUFFIX_JOB_SCOPE',
                        )
                        require(
                            receipt['native_entry_state'] == 'returned'
                            and receipt['return_kind'] == 'synchronous'
                            and receipt['transport_state'] == 'responded'
                            and receipt['api_outcome'] in {'success', 'failed'}
                            and receipt['effect_state'] in {'none', 'applied', 'partial'}
                            and receipt['postcondition_state']
                            in {'passed', 'failed', 'not_applicable'},
                            'CONTINUATION_UNCERTAIN_NATIVE_SUFFIX',
                        )
                        native.append(
                            {
                                **entry,
                                'classification': 'authenticated_native_return',
                                'job_id': receipt['job_id'],
                                'api_outcome': receipt['api_outcome'],
                                'effect_state': receipt['effect_state'],
                                'postcondition_state': receipt['postcondition_state'],
                            }
                        )
                    ordered.append({**entry, 'classification': 'authenticated_native_return'})
            require(seen == set(controls), 'CONTINUATION_UNUSED_OR_FOREIGN_CONTROL')
            for item in host:
                if 'prior_control_sha256' in item:
                    require(
                        any(
                            r['sha256'] == item['prior_control_sha256']
                            for rid, r in refs.items()
                            if controls[rid]['kind']
                            == 'guarded_host_expired_plan_read_cancellation'
                        ),
                        'SAVED_PRIOR_CONTROL_REQUIRED',
                    )
            ids = {r['request_id'] for r in commands}
            native_ids = ids - seen
            for table in ('permits_v4', 'execution_events_v4'):
                require(
                    {r[0] for r in db.execute('SELECT request_id FROM ' + table)} == ids,
                    'CONTINUATION_ORPHAN_STATE',
                )
            require(
                {r[0] for r in db.execute('SELECT request_id FROM receipts_v4')} == native_ids
                and {p.stem for p in client.paths.commands.glob('*.json')} == ids
                and {
                    p.name.removesuffix('.v4.json') for p in client.paths.receipts.glob('*.v4.json')
                }
                == native_ids,
                'CONTINUATION_ORPHAN_QUEUE',
            )
            require(
                all(
                    p.parent.parent.parent.name == client.paths.instance.key
                    for p in client.paths.root.glob('*/v4/commands/*.json')
                ),
                'CONTINUATION_FOREIGN_QUEUE',
            )
            return ContinuationHistory(
                tuple(ordered), tuple(prefix), tuple(native), tuple(host), tuple(native_rows)
            )
    finally:
        guard.release()
