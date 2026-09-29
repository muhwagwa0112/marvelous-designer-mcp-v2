"""Authenticated registered fixture recovery evidence; independent of legacy raw recovery.

Only the two reviewed fixture prefixes ending at ReplaceFabric are supported. The
registered pre-mutation snapshot is the restore target, not the later working scene.
"""

import hashlib
import os
import sqlite3
from copy import deepcopy
from pathlib import Path

from ..contracts import runtime_fingerprint
from ..fabric_checkpoint import FabricCatalogCheckpoint, returned
from ..scene import collect_snapshot
from ..scene.restoration import compare_restored_snapshot
from ..shared.codec import NativeCodec, digest, loads, verify
from .checkpoint_authority import (
    authenticated_history,
    checkpoint_row,
    pin,
    require,
    validate_catalog,
)

READS = {
    'workflow.runtime_manifest',
    'workflow.scene_info',
    'workflow.list_patterns',
    'workflow.list_fabrics',
    'api.fabric_api.GetFabricInfo',
}
REPLACE = 'api.fabric_api.ReplaceFabric'


def read_registered_ref(ref, secret, root, kind):
    path = Path(ref['path']).resolve(strict=True)
    raw = path.read_bytes()
    require(
        path.parent == Path(root).resolve() and not path.is_symlink(),
        'REGISTERED_REFERENCE_ROOT_MISMATCH',
    )
    require(
        len(raw) == ref['size'] and hashlib.sha256(raw).hexdigest() == ref['sha256'],
        'REGISTERED_REFERENCE_CHANGED',
    )
    envelope = loads(raw)
    require(verify(envelope, secret) and envelope['kind'] == kind, 'REGISTERED_SIGNATURE_INVALID')
    return envelope


def scene_equal(left, right):
    def normalized(scene):
        value = dict(scene)
        if isinstance(value.get('project_path'), str):
            value['project_path'] = os.path.normcase(str(Path(value['project_path']).resolve()))
        return value

    return digest(normalized(left)) == digest(normalized(right))


def native_snapshot(value):
    return {k: v for k, v in value.items() if k not in {'document_observation', 'expected_state'}}


def observation_from_history(rows, instance, document_id):
    def latest(cap):
        matching = [r for r in rows if r['command']['operation']['capability_id'] == cap]
        require(matching, 'REGISTERED_OBSERVATION_MISSING:' + cap)
        return returned(matching[-1]['receipt']['operation_result'])

    snapshot = collect_snapshot(
        document_id=document_id,
        instance=instance.to_dict(),
        runtime_fingerprint=runtime_fingerprint(latest('workflow.runtime_manifest')),
        read=lambda name: latest('workflow.' + name),
        observed_at='authenticated_registered_history',
        source=None,
    ).value
    return snapshot, latest('workflow.scene_info')


def _operation(row):
    op = deepcopy(row['command']['operation'])
    op['kwargs'].pop('__marvd_guard_v3', None)
    return op


def _compiled_prefix(session, config, request, tail, checkpoint):
    """Compile reviewed old/new ordering using the installed pure fixture builders.

    No arbitrary sequence of capabilities marked scene_write is admitted. Earlier pattern
    calls must be successful, observed and exactly the declared two creations/names/assignments.
    """
    from ..workflows.fixture import FixtureRunner

    runner = FixtureRunner(session, config)
    writes = [r for r in tail if r['command']['operation']['capability_id'] not in READS]
    require(
        writes and writes[-1]['command']['operation']['capability_id'] == REPLACE,
        'REGISTERED_STOP_NOT_REPLACE',
    )
    default = checkpoint['snapshot']['fabrics'][0]['index']
    created = []
    position = 0
    if writes[0]['command']['operation']['capability_id'] != 'api.fabric_api.ReplaceFabric':
        require(len(writes) == 7, 'REGISTERED_COMPILED_PREFIX_LENGTH')
        for declared in runner.patterns:
            create = writes[position]
            name = writes[position + 1]
            position += 2
            require(
                _operation(create) == runner._creation_operation(declared),
                'REGISTERED_CREATE_OUTSIDE_COMPILED_FIXTURE',
            )
            index = returned(create['receipt']['operation_result'])
            require(
                type(index) is int and index >= 0 and index not in [r['index'] for r in created],
                'REGISTERED_CREATED_INDEX_INVALID',
            )
            require(
                _operation(name)
                == runner._api('pattern_api', 'SetPatternPieceName', [index, declared['name']]),
                'REGISTERED_NAME_OUTSIDE_COMPILED_FIXTURE',
            )
            created.append({'index': index, 'name': declared['name'], 'fabric_index': default})
        for row in created:
            require(
                _operation(writes[position])
                == runner._api('fabric_api', 'AssignFabricToPattern', [default, row['index'], 1]),
                'REGISTERED_ASSIGNMENT_OUTSIDE_COMPILED_FIXTURE',
            )
            position += 1
    else:
        require(len(writes) == 1, 'REGISTERED_OTHER_MUTATION')
    failed = writes[-1]
    op = _operation(failed)
    source = Path(request['payload']['fabric_assets'][0]).resolve(strict=True)
    require(
        op == runner._api('fabric_api', 'ReplaceFabric', [default, str(source)]),
        'REGISTERED_REPLACE_OUTSIDE_COMPILED_FIXTURE',
    )
    for row in tail:
        cap = row['command']['operation']['capability_id']
        if cap in READS:
            require(
                session.bridge.bindings[cap]['effects'] == ['scene_read']
                and row['receipt']['effect_state'] == 'none',
                'REGISTERED_READ_EFFECT_CHANGED',
            )
    for row in writes[:-1]:
        require(
            row['receipt']['api_outcome'] == 'success'
            and row['receipt']['effect_state'] == 'applied'
            and row['receipt']['postcondition_state'] == 'passed',
            'REGISTERED_PRIOR_MUTATION_UNCONFIRMED',
        )
    pattern_reads = [
        r
        for r in tail[: tail.index(failed)]
        if r['command']['operation']['capability_id'] == 'workflow.list_patterns'
    ]
    require(pattern_reads, 'REGISTERED_PRE_REPLACE_PATTERNS_MISSING')
    observed = returned(pattern_reads[-1]['receipt']['operation_result'])
    require(
        sorted(
            [{k: r.get(k) for k in ('index', 'name', 'fabric_index')} for r in observed],
            key=lambda r: r['index'],
        )
        == created,
        'REGISTERED_PRE_REPLACE_PATTERN_SCOPE_CHANGED',
    )
    return failed, source, created


def _creation_identities(request, policy):
    """Source authority and the compiled final driver's output declaration are distinct.

    run_native_host_cases.stage_fixture declares cdwo-owned/cdwo-owned.zprj under
    its prepared source staging root. resolve_execution_policy puts that source
    manifest's staging root first in allowed_output_roots. No output is substituted
    by this recovery API, and a different compiled producer is not implicitly admitted.
    """
    from ..policy.fixture_refs import validate_fixture_ref
    from ..qualification.fixture_layout import require_plain_path

    require(
        request.get('domain') == 'qualification' and request.get('profile_id') == 'candidate',
        'REGISTERED_COMPILED_JOB_REQUIRED',
    )
    source = validate_fixture_ref(request.get('owned_fixture_ref'))
    require(source == policy['fixture_ref'], 'REGISTERED_SOURCE_AUTHORITY_MISMATCH')
    payload = request.get('payload') or {}
    require(
        set(payload) == {'action', 'fixture_ref', 'staging_root', 'filename', 'fabric_assets'}
        and payload['action'] == 'create',
        'REGISTERED_CREATION_PAYLOAD_INVALID',
    )
    output = validate_fixture_ref(payload['fixture_ref'])
    require(
        output == 'cdwo-owned' and payload['filename'] == 'cdwo-owned.zprj',
        'REGISTERED_UNDECLARED_OUTPUT',
    )
    staging = require_plain_path(payload['staging_root']).resolve()
    roots = policy.get('allowed_output_roots') or []
    require(
        roots and staging == require_plain_path(roots[0]).resolve(), 'REGISTERED_FOREIGN_STAGING'
    )
    target = require_plain_path(staging / payload['filename']).resolve()
    require(target.parent == staging, 'REGISTERED_OUTPUT_TARGET_ESCAPE')
    require(
        isinstance(payload['fabric_assets'], list) and payload['fabric_assets'],
        'REGISTERED_CREATION_ASSETS_REQUIRED',
    )
    return {
        'source_fixture_ref': source,
        'output_fixture_ref': output,
        'staging_root': str(staging),
        'filename': payload['filename'],
        'target': str(target),
    }


def authenticate_registered_checkpoint(
    *, session, client, ownership, registration_ref, _prefix=None
):
    from ..shared.bootstrap import observe_process_identity, verify_bundle
    from ..shared.config_codec import compute_config_digest, load_bridge_config, read_secret
    from ..shared.fence import physical_instance_key
    from .ownership import validate_policy_grant
    from .worker import JobWorker

    b = session.bridge
    i = session.instance
    require(
        client.paths.instance == i
        and Path(client.authority_root).resolve() == ownership.store.root.resolve()
        and Path(client.execution.database.path).resolve()
        == (b.root / 'state-v3.sqlite3').resolve(),
        'REGISTERED_ROOT_SCOPE_MISMATCH',
    )
    cfg = load_bridge_config(b.deployment['sidecar_path'])
    require(
        read_secret(cfg) == client.secret == b.secret
        and compute_config_digest(cfg) == b.config_sha256,
        'REGISTERED_CONFIG_CHANGED',
    )
    verify_bundle(b.bundle_root, b.deployment['bundle_id'])
    require(
        loads((b.bundle_root / 'native_bindings.json').read_bytes()) == b.bindings,
        'REGISTERED_BINDINGS_CHANGED',
    )
    observed = observe_process_identity(i.pid)
    require(
        all(
            observed[k] == i.to_dict()[k]
            for k in ('pid', 'process_created_at', 'executable_identity')
        ),
        'REGISTERED_PROCESS_CHANGED',
    )
    envelope = read_registered_ref(
        registration_ref,
        client.secret,
        ownership.store.root / 'fixture-checkpoints',
        'fixture_checkpoint_registered_before_mutation',
    )
    value = envelope['value']
    cp = value['checkpoint']
    ctx = value['job_context']
    job_id = ctx['job_id']
    generation = value['document_generation']
    require(
        value['instance'] == cp['instance'] == i.to_dict()
        and value['config_sha256'] == b.config_sha256
        and value['bundle_id'] == b.deployment['bundle_id']
        and cp['valid'] is True,
        'REGISTERED_CHECKPOINT_SCOPE_CHANGED',
    )
    require(
        cp['snapshot']['document_id'] == cp['document_id']
        and cp['snapshot']['instance'] == i.to_dict()
        and cp['snapshot']['document_observation']['document_generation'] == generation,
        'REGISTERED_SNAPSHOT_SCOPE_CHANGED',
    )
    require(
        cp['snapshot']['patterns'] == [] and len(cp['snapshot']['fabrics']) == 1,
        'REGISTERED_CHECKPOINT_NOT_FIXTURE_ORIGIN',
    )
    if _prefix is not None:
        from .registered_prefix_recovery import _PrefixStop

        require(type(_prefix) is _PrefixStop, 'PREFIX_PRIVATE_PROOF_REQUIRED')
    history = authenticated_history(client) if _prefix is None else _prefix.history
    original_pins = value['original_receipts']
    require(
        original_pins and [pin(r) for r in history[: len(original_pins)]] == original_pins,
        'REGISTERED_PREFIX_CHANGED',
    )
    tail = history[len(original_pins) :]
    require(tail, 'REGISTERED_NO_FAILED_MUTATION')
    require(all(r['created_at'] >= envelope['recorded_at'] for r in tail), 'REGISTERED_TOO_LATE')
    checkpoint, path, sha = checkpoint_row(history, cp['result']['request_id'])
    require(
        Path(cp['path']).resolve() == path
        and cp['sha256'] == sha
        and path.parent == (b.root / 'checkpoints').resolve()
        and pin(checkpoint) in original_pins,
        'REGISTERED_CHECKPOINT_BYTES_CHANGED',
    )
    require(
        any(
            e['kind'] == 'fixture_checkpoint_registered' and e['detail'] == registration_ref
            for e in ownership.store.events(job_id)
        ),
        'REGISTERED_BROKER_EVENT_MISSING',
    )
    job = ownership.store.status(job_id)
    require(
        job['kind'] == 'qualification.fixture' and job['state'] == 'unknown',
        'REGISTERED_ORIGINAL_JOB_REQUIRED',
    )
    request = job['request']
    creation = _creation_identities(request, ctx['policy_grant'])
    policy = JobWorker(ownership.store)._resolve_policy(job_id, job['kind'], request)
    if isinstance(policy, Exception):
        raise policy
    policy = policy.as_dict()
    require(policy == ctx['policy_grant'], 'REGISTERED_POLICY_CHANGED')
    grant_hash = validate_policy_grant(policy, mutation=True)
    profiles = loads((b.bundle_root / 'domain_profiles.json').read_bytes())
    config = profiles['qualification'][request['profile_id']]
    require(
        ctx['broker_instance_id'] == client.broker_id and ctx['broker_epoch'] == client.epoch,
        'REGISTERED_PUBLISHER_CHANGED',
    )
    with ownership.store.connect() as db:
        jobs = db.execute('SELECT id,state FROM jobs').fetchall()
        require(
            all(r['state'] in {'completed', 'failed', 'unknown'} for r in jobs),
            'REGISTERED_OTHER_JOB_ACTIVE',
        )
        observed_job = (
            {_prefix.observation['job_id']}
            if _prefix is not None and _prefix.observation is not None
            else set()
        )
        require(
            {r['id'] for r in jobs} == {r['receipt']['job_id'] for r in history} | observed_job,
            'REGISTERED_UNBOUND_JOB_HISTORY',
        )
        owners = db.execute('SELECT * FROM ownership').fetchall()
        require(
            len(owners) == 1
            and owners[0]['instance_key'] == i.key
            and owners[0]['native_state'] == ('idle' if _prefix is not None else 'unknown')
            and owners[0]['workflow_job_id'] is None
            and owners[0]['broker_instance_id'] == client.broker_id
            and owners[0]['leadership_epoch'] == client.epoch,
            'REGISTERED_OWNER_UNSETTLED',
        )
        require(
            db.execute('SELECT COUNT(*) FROM permits').fetchone()[0] == 0,
            'REGISTERED_LEGACY_PERMITS',
        )
        docs = db.execute(
            'SELECT * FROM document_sessions WHERE document_id=?', (cp['document_id'],)
        ).fetchall()
        require(
            docs
            and all(
                d['generation'] == generation
                and d['instance_process_key'] == physical_instance_key(i)
                and d['plugin_nonce'] == i.plugin_session_nonce
                and d['confirmed'] == 1
                for d in docs
            ),
            'REGISTERED_DOCUMENT_CHANGED',
        )
    with sqlite3.connect(
        Path(client.execution.database.path).resolve().as_uri() + '?mode=ro', uri=True
    ) as db:
        db.row_factory = sqlite3.Row
        require(
            db.execute('SELECT COUNT(*) FROM writers').fetchone()[0] == 0,
            'REGISTERED_WRITER_PRESENT',
        )
        for row in history:
            r = row['receipt']
            op = row['command']['operation']
            binding = b.bindings.get(op['capability_id'], {})
            require(
                r['config_sha256'] == b.config_sha256
                and r['contract_sha256'] == binding.get('contract_sha256')
                and all(
                    op[k] == binding.get(k) for k in ('kind', 'module', 'function', 'workflow')
                ),
                'REGISTERED_CONTRACT_CHANGED',
            )
            require(
                r['native_entry_state'] == 'returned'
                and r['return_kind'] == 'synchronous'
                and r['transport_state'] == 'responded'
                and r['operation_result']['native_started'] is True,
                'REGISTERED_NATIVE_ENTRY_NOT_COMPLETE',
            )
            permit = db.execute(
                'SELECT state,entered_at FROM permits_v4 WHERE request_id=?', (r['request_id'],)
            ).fetchone()
            require(
                permit['state'] == 'entered' and permit['entered_at'] is not None,
                'REGISTERED_ENTRY_PERMIT_NOT_COMPLETED',
            )
            if r['job_id'] == job_id:
                require(row['policy_hash'] == grant_hash, 'REGISTERED_POLICY_HASH_CHANGED')
            if row in tail:
                require(
                    r['job_id'] == job_id
                    and r['document_id'] == cp['document_id']
                    and r['document_generation'] == generation
                    and r['broker_id'] == client.broker_id
                    and r['epoch'] == client.epoch,
                    'REGISTERED_TAIL_SCOPE_CHANGED',
                )
            if row not in tail:
                require(
                    op['capability_id']
                    in READS | {'workflow.checkpoint', 'api.fabric_api.ExportZFabW'}
                    and set(binding['effects']) <= {'scene_read', 'file_write'},
                    'REGISTERED_MUTATION_BEFORE_REGISTRATION',
                )
            if row is not history[-1]:
                require(
                    r['api_outcome'] == 'success'
                    and r['effect_state'] in {'none', 'applied'}
                    and r['postcondition_state'] in {'passed', 'not_applicable'},
                    'REGISTERED_PRIOR_UNKNOWN',
                )
    if _prefix is not None:
        from .registered_prefix_recovery import compile_prefix_proof

        return compile_prefix_proof(
            session,
            client,
            ownership,
            registration_ref,
            envelope,
            history,
            tail,
            cp,
            policy,
            config,
            creation,
            _prefix,
        )
    failed, source, created = _compiled_prefix(session, config, request, tail, cp)
    require(failed is history[-1], 'REGISTERED_FAILURE_NOT_LAST')
    r = failed['receipt']
    binding = b.bindings[REPLACE]
    decoded = NativeCodec().decode(r['operation_result']['result'])
    require(
        binding.get('signature') == 'ReplaceFabric(arg0: int, arg1: str) -> bool'
        and binding['effects'] == ['scene_write']
        and binding['return_rule'] == 'BooleanSuccess'
        and binding['required_postconditions'] == ['fabric_material_properties_changed']
        and r['api_outcome'] == 'success'
        and r['effect_state'] in {'partial', 'unknown'}
        and r['postcondition_state'] in {'failed', 'unknown'}
        and isinstance(decoded, dict)
        and decoded.get('native_return') is True,
        'REGISTERED_STOP_CONTRACT_UNSUPPORTED',
    )
    post = decoded.get('postcondition') or {}
    guard = failed['command']['operation']['kwargs'].get('__marvd_guard_v3') or {}
    require(
        post.get('adapter') == 'fabric_material_properties_changed'
        and post.get('other_fabrics_properties_preserved') is True
        and post.get('non_target_catalog_preserved') is True,
        'REGISTERED_STOP_SCOPE_UNOBSERVED',
    )
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    require(
        source_sha
        == guard.get('fabric_source_sha256')
        == post.get('source_sha256_before')
        == post.get('source_sha256_after'),
        'REGISTERED_REPLACE_SOURCE_CHANGED',
    )
    from ..shared.fabric_readback import validate_source_expectation

    expected = config.get('first_fabric_source')
    require(
        expected is not None and guard.get('fabric_source_expectation') == expected,
        'REGISTERED_SOURCE_EXPECTATION_CHANGED',
    )
    validate_source_expectation(expected, source)
    require(
        guard.get('fabric')
        == {
            'index': cp['snapshot']['fabrics'][0]['index'],
            'name': cp['snapshot']['fabrics'][0]['name'],
        },
        'REGISTERED_REPLACE_TARGET_CHANGED',
    )
    FabricCatalogCheckpoint(session).validate(cp['fabric_catalog'])
    validate_catalog(
        cp['fabric_catalog'], history, checkpoint, durable=False
    )  # signed export digest is mandatory here
    before_rows = history[: history.index(checkpoint)]
    reconstructed, _ = observation_from_history(before_rows, i, cp['document_id'])
    mapping = {e['index']: e['index'] for e in cp['fabric_catalog']['entries']}
    require(
        compare_restored_snapshot(native_snapshot(cp['snapshot']), reconstructed, mapping)[
            'matches'
        ],
        'REGISTERED_SNAPSHOT_NATIVE_MISMATCH',
    )
    current_expected, current_scene = observation_from_history(history[:-1], i, cp['document_id'])
    _, alias_scene = observation_from_history(history[: len(original_pins)], i, cp['document_id'])
    require(
        Path(alias_scene['project_path']).resolve() == path
        and Path(current_scene['project_path']).resolve() == path,
        'REGISTERED_SAVED_ALIAS_CHANGED',
    )
    _, before_scene = observation_from_history(before_rows, i, cp['document_id'])

    def nonidentity(s):
        return {k: v for k, v in s.items() if k not in {'project_name', 'project_path'}}

    require(
        digest(nonidentity(alias_scene)) == digest(nonidentity(before_scene)),
        'REGISTERED_CHECKPOINT_SAVE_CHANGED_SCENE',
    )
    unknown = [
        e
        for e in ownership.events(i.key)
        if e['kind'] == 'native_unknown'
        or e['kind'] == 'native_end'
        and (e['detail'] or {}).get('outcome') == 'unknown'
    ]
    require(
        unknown
        and all(
            (e['detail'] or {}).get('evidence', {}).get('request_id') == r['request_id']
            for e in unknown
        ),
        'REGISTERED_UNKNOWN_SLOT_NOT_BOUND',
    )
    require(
        not any(
            e['kind'] == 'registered_checkpoint_recovery_started'
            and e['detail'].get('registration_ref') == registration_ref
            for e in ownership.events(i.key)
        ),
        'REGISTERED_RECOVERY_ALREADY_ATTEMPTED',
    )
    return {
        'registration_ref': registration_ref,
        'original_job_id': job_id,
        'checkpoint': cp,
        'generation': generation,
        'policy': policy,
        'original_receipts': [pin(r) for r in history],
        'failed_request_id': r['request_id'],
        'failed_receipt': pin(failed),
        'failed_result_preserved': r['operation_result'],
        'current_expected_snapshot': current_expected,
        'current_expected_scene': current_scene,
        'saved_alias_scene': alias_scene,
        'stop_after_properties': post['after'],
        'stop_after_catalog_sha256': post['catalog_sha256_after'],
        'replace_source_ref': {'path': str(source), 'sha256': source_sha},
        'created_patterns': created,
        'compiled_prefix': 'patterns_named_default_assigned_then_replace'
        if created
        else 'replace_first',
        'registration_recorded_at': envelope['recorded_at'],
        'creation_identity': creation,
    }
