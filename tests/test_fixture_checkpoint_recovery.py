"""Real signed v4 history and durable authority; native/OS seams are scripted offline."""

import contextlib
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_no_entry_settlement import RefusalHarness

from marvd_mcp.broker import checkpoint_authority as authority
from marvd_mcp.broker import fixture_recovery as recovery
from marvd_mcp.broker.ownership import validate_policy_grant
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes, digest, verify
from marvd_mcp.shared.protocol import signed


@pytest.fixture
def sample(tmp_path, monkeypatch, request):
    import test_ipc_v4
    import test_no_entry_settlement

    from marvd_mcp.bundle import install_plugin_bundle
    from marvd_mcp.contracts import runtime_fingerprint
    from marvd_mcp.native_runtime import NativeSession
    from marvd_mcp.scene import collect_snapshot

    secret = b'offline-checkpoint-recovery-key-32'
    monkeypatch.setattr(test_ipc_v4, 'SECRET', secret)
    monkeypatch.setattr(test_no_entry_settlement, 'SECRET', secret)
    h = RefusalHarness(
        tmp_path / 'v3',
        authority=str(tmp_path / 'authority')
        if getattr(request, 'param', {}).get('owned_output')
        else None,
    )
    doc = str(uuid4())
    session_id = str(uuid4())
    output = (
        h.store.root / 'outputs'
        if getattr(request, 'param', {}).get('owned_output')
        else tmp_path / 'output'
    )
    output.mkdir()
    cpdir = h.database.path.parent / 'checkpoints'
    cpdir.mkdir()
    cp_path = cpdir / (str(uuid4()) + '.zprj')
    cp_path.write_bytes(b'original checkpoint')
    catdir = output / 'checkpoint-fabrics' / cp_path.stem
    catdir.mkdir(parents=True)
    fabric = catdir / '0.zfab'
    fabric.write_bytes(b'original default fabric')
    policy = {
        'policy_id': 'owned',
        'job_kind': 'qualification.fixture',
        'profile': 'fixture',
        'mutation': True,
        'fixture_ref': 'F-A',
        'fixture_manifest_sha256': 'a' * 64,
        'document_session_ref': None,
        'allowed_output_roots': [str(output)],
    }
    if getattr(request, 'param', {}).get('source_manifest'):
        from marvd_mcp.policy.fixture_refs import manifest_digest
        from marvd_mcp.workorder.policy import PACKAGE_ID, record_owned_fixture

        source = output / 'source.obj'
        source.write_bytes(b'owned source remains unchanged')
        sha = hashlib.sha256(source.read_bytes()).hexdigest()
        manifest = record_owned_fixture(
            h.store.root,
            'F-A',
            {
                'work_order_id': PACKAGE_ID,
                'owner': 'cdwo',
                'canonical_path': str(source),
                'sha256': sha,
                'staging_root': str(output),
                'files': {'source.obj': sha},
            },
        )
        policy['fixture_manifest_sha256'] = manifest_digest(manifest)
    gh = validate_policy_grant(policy)
    bindings = {}
    for cap in sorted(
        recovery.READS
        | recovery.FILES
        | {
            recovery.REPLACE,
            'api.import_api.ImportZprjW',
            'api.fabric_api.AddFabric',
            'api.fabric_api.SetFabricNameW',
        }
    ):
        bits = cap.split('.')
        api = bits[0] == 'api'
        value = {
            'profile_id': 'final-candidate',
            'kind': 'api' if api else 'workflow',
            'module': bits[1] if api else None,
            'function': bits[2] if api else None,
            'workflow': None if api else bits[1],
            'return_rule': 'GetterValue',
            'effects': ['scene_read']
            if cap in recovery.READS
            else ['scene_read', 'file_write']
            if cap in recovery.FILES
            else ['scene_write'],
            'paths': [],
            'required_postconditions': [],
            'runtime_fingerprint': 'test',
        }
        if cap == recovery.REPLACE:
            value.update(
                signature='ReplaceFabric(arg0: int, arg1: str) -> bool',
                return_rule='BooleanSuccess',
            )
        value['contract_sha256'] = digest(value)
        bindings[cap] = value
    install = install_plugin_bundle(
        tmp_path / 'bundles',
        sidecar_path=tmp_path / 'deployment' / 'bridge-v3.json',
        state_root=h.database.path.parent,
        artifact_roots=[output],
        secret_ref='file:' + str(tmp_path / 'v3' / 'secret-v3.bin'),
        source_root=Path(__file__).resolve().parents[1],
        profile_id='final-candidate',
        profile_version=4,
        authority_root=h.authority,
        native_bindings=bindings,
    )
    (tmp_path / 'v3' / 'secret-v3.bin').write_bytes(secret)
    h.port.config_sha256 = install['config_sha256']
    bridge = SimpleNamespace(
        root=h.database.path.parent,
        database=h.database,
        secret=secret,
        config_sha256=install['config_sha256'],
        deployment=install,
        session_id=session_id,
        bundle_root=Path(install['bundle_root']),
        bindings=bindings,
        output_roots=[output],
        restore_grant=None,
        allow_local_edits=True,
        job_context={
            'job_id': h.job_id,
            'policy_grant': policy,
            'broker_instance_id': h.broker_id,
            'broker_epoch': 1,
        },
        verify_authority_root=lambda: Path(h.authority),
    )

    @contextlib.contextmanager
    def job(value):
        bridge.job_context = value
        try:
            yield
        finally:
            bridge.job_context = None

    bridge.job = job
    session = object.__new__(NativeSession)
    session.bridge = bridge
    session.instance = h.identity
    session.document_id = doc
    session.document_generation = 1
    session.document_bound = True
    monkeypatch.setattr(
        'marvd_mcp.shared.bootstrap.observe_process_identity', lambda pid: h.identity.to_dict()
    )
    monkeypatch.setattr(
        'marvd_mcp.broker.worker.JobWorker._resolve_policy',
        lambda *a: SimpleNamespace(as_dict=lambda: policy),
    )
    with h.store.connect() as db:
        db.execute("UPDATE jobs SET kind='qualification.fixture' WHERE id=?", (h.job_id,))
        db.execute(
            'CREATE TABLE document_sessions(document_id TEXT,generation INTEGER,'
            'instance_process_key TEXT,plugin_nonce TEXT,confirmed INTEGER)'
        )
        db.execute(
            'INSERT INTO document_sessions VALUES(?,?,?,?,1)',
            (
                doc,
                1,
                __import__(
                    'marvd_mcp.shared.fence', fromlist=['physical_instance_key']
                ).physical_instance_key(h.identity),
                h.identity.plugin_session_nonce,
            ),
        )
    runtime = {
        'md_build': 'test',
        'python_abi': 'test',
        'plugin_hash': 'test',
        'modules': {},
        'option_types': [],
    }
    info = {'rollWidth': 44.0, 'styleChipList': []}
    fabrics = [{'index': 0, 'name': 'FABRIC 1'}]
    results = {}

    def send(
        cap,
        value,
        args=None,
        kwargs=None,
        effect='none',
        post='not_applicable',
        artifacts=None,
        job_id=None,
        document_id=None,
        generation=1,
        policy_hash=None,
    ):
        b = bindings[cap]
        op = {k: b[k] for k in ('kind', 'module', 'function', 'workflow')}
        op.update(capability_id=cap, args=args or [], kwargs=kwargs or {})
        req = signed(
            {
                **h.request(),
                'session_id': session_id,
                'document_id': document_id or doc,
                'config_sha256': bridge.config_sha256,
                'contract_sha256': b['contract_sha256'],
                'operation': op,
            },
            secret,
        )

        def trigger(rid, budget):
            with h.port.claim(rid) as claimed:
                h.port.write_receipt(
                    claimed,
                    {
                        'protocol_version': 3,
                        'request_id': rid,
                        'transport_state': 'responded',
                        'api_outcome': 'success',
                        'postcondition_state': post,
                        'effect_state': effect,
                        'native_started': True,
                        'reason_code': None,
                        'result': NativeCodec().encode(value),
                        'evidence_origin': 'md_native',
                        'artifacts': artifacts or [],
                    },
                )

        h.port.contract_sha256 = b['contract_sha256']
        h.client.trigger = trigger
        jid = job_id or h.job_id
        permit = str(uuid4())
        result = h.client.publish(
            req,
            fence_fields={
                'job_id': jid,
                'step_id': cap,
                'permit_id': permit,
                'document_generation': generation,
            },
            policy_hash=policy_hash or gh,
            document_id=document_id or doc,
            document_generation=generation,
            instance_process_key=h.identity.key,
            plugin_nonce=h.identity.plugin_session_nonce,
            job_id=jid,
            step_id=cap,
            permit_id=permit,
            timeout=5,
        )
        results[req['request_id']] = result
        return result

    mode = getattr(request, 'param', {})
    scene = {'project_path': None, 'pattern_count': 0, 'fabric_count': 1}
    if mode.get('saved_alias'):
        scene.update(
            project_name='Untitled_MD',
            project_path=str(tmp_path / 'Untitled_MD.zprj'),
            version=None,
        )
    if mode.get('cold'):
        bad = mode.get('bad')
        ephemeral = str(uuid4())
        cold_doc = {'document_id': ephemeral, 'generation': 0}
        if bad == 'order':
            send('workflow.scene_info', scene, **cold_doc)
            send('workflow.runtime_manifest', runtime, **cold_doc)
        elif bad == 'write_prefix':
            send(
                'api.fabric_api.AddFabric',
                1,
                ['x.zfab'],
                effect='applied',
                post='passed',
                **cold_doc,
            )
            send('workflow.scene_info', scene, **cold_doc)
        else:
            send('workflow.runtime_manifest', runtime, **cold_doc)
            second = (
                {**cold_doc, 'document_id': str(uuid4())} if bad == 'mixed_ephemeral' else cold_doc
            )
            send('workflow.scene_info', scene, **second)
        send('workflow.list_patterns', [])
        send('workflow.list_fabrics', fabrics)
        send(
            'workflow.scene_info',
            {**scene, 'pattern_count': 1} if bad == 'different_scene' else scene,
        )
    else:
        send('workflow.runtime_manifest', runtime)
        send('workflow.list_patterns', [])
        send('workflow.list_fabrics', fabrics)
    ir = send('api.fabric_api.GetFabricInfo', info, [0])
    er = send(
        'api.fabric_api.ExportZFabW',
        str(fabric),
        [str(fabric), 0],
        effect='applied',
        post='passed',
        artifacts=[
            {
                'path': str(fabric),
                'sha256': hashlib.sha256(fabric.read_bytes()).hexdigest(),
                'verification_level': 'presence',
            }
        ],
    )
    catalog = {
        'schema_version': 1,
        'complete': True,
        'directory': str(catdir),
        'entries': [
            {
                'index': 0,
                'name': 'FABRIC 1',
                'path': str(fabric),
                'sha256': hashlib.sha256(fabric.read_bytes()).hexdigest(),
                'information': info,
                'properties': info,
                'information_receipt': ir,
                'export_receipt': er,
            }
        ],
    }
    catpath = catdir / 'capture.json'
    catpath.write_bytes(canonical_bytes(catalog))
    if getattr(request, 'param', {}).get('raw'):
        send('workflow.scene_info', scene)
    cr = send(
        'workflow.checkpoint',
        (
            {'native_return': str(cp_path), 'postcondition': {'active_path': str(cp_path)}}
            if mode.get('saved_alias')
            else str(cp_path)
        ),
        kwargs={'path': str(cp_path)},
        effect='applied',
        post='passed',
        artifacts=[
            {
                'path': str(cp_path),
                'sha256': hashlib.sha256(cp_path.read_bytes()).hexdigest(),
                'verification_level': 'presence',
            }
        ],
    )
    if mode.get('saved_alias'):
        send(
            'workflow.scene_info',
            {**scene, 'project_name': cp_path.stem, 'project_path': str(cp_path)},
        )
    snapshot = collect_snapshot(
        document_id=doc,
        instance=h.identity.to_dict(),
        runtime_fingerprint=runtime_fingerprint(runtime),
        read=lambda name: [] if name == 'list_patterns' else fabrics,
        observed_at='test',
        source=session,
    ).value
    cp = {
        'valid': True,
        'path': str(cp_path),
        'sha256': hashlib.sha256(cp_path.read_bytes()).hexdigest(),
        'instance': h.identity.to_dict(),
        'document_id': doc,
        'snapshot': snapshot,
        'fabric_catalog': catalog,
        'result': cr,
        'effect_state': 'applied',
    }
    monkeypatch.setattr(authority, 'dispatcher_for', lambda session: h.client)

    def mutate():
        if mode.get('cold'):
            for i in range(9):
                scope = (
                    {'document_id': ephemeral, 'generation': 0}
                    if mode.get('bad') == 'reentry' and i == 0
                    else {}
                )
                send('workflow.scene_info', scene, **scope)
        mr = send(recovery.REPLACE, True, [0, str(tmp_path / 'new.zfab')], effect='unknown')
        h.ownership.mark_native_unknown(
            h.identity.key,
            reason_code='NATIVE_OUTCOME_UNKNOWN',
            evidence={'request_id': mr['request_id']},
        )
        h.store.transition(h.job_id, 'unknown', result={'reason_code': 'NATIVE_OUTCOME_UNKNOWN'})
        bridge.job_context = None
        return mr['request_id']

    return SimpleNamespace(
        h=h,
        session=session,
        bridge=bridge,
        cp=cp,
        catpath=catpath,
        catalog=catalog,
        mutate=mutate,
        send=send,
        results=results,
        secret=secret,
        info=info,
        fabrics=fabrics,
    )


def args(s):
    return dict(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        original_job_id=s.h.job_id,
        checkpoint_request_id=s.cp['result']['request_id'],
        catalog_path=s.catpath,
    )


def test_durable_registration_precedes_mutation_and_authenticates_full_checkpoint(sample):
    s = sample
    ref = authority.register_fixture_checkpoint(s.session, s.cp)
    envelope = json.loads(Path(ref['path']).read_bytes())
    assert verify(envelope, s.secret) and envelope['value']['checkpoint'] == s.cp
    assert (
        envelope['value']['document_generation'] == 1
        and len(envelope['value']['original_receipts']) == 6
    )
    s.mutate()
    before = s.h.store.status(s.h.job_id)
    proof = recovery.prepare_fixture_recovery(**args(s), registration=ref)
    assert (
        proof['checkpoint']['sha256'] == s.cp['sha256'] and s.h.store.status(s.h.job_id) == before
    )


@pytest.mark.parametrize(
    'bad',
    [
        'signature',
        'document',
        'generation',
        'inflight',
        'changedasset',
        'othermutation',
        'unsigned_asset_hash',
    ],
)
def test_recovery_rejects_unproven_original_scope(sample, bad):
    s = sample
    rid = s.mutate()
    if bad == 'signature':
        s.h.mutate_receipt(rid, lambda r: r.update(signature='0' * 64), resign=False)
    elif bad in {'document', 'generation'}:
        with s.h.store.connect() as db:
            db.execute(
                'UPDATE document_sessions SET '
                + ('document_id=?' if bad == 'document' else 'generation=?'),
                (str(uuid4()) if bad == 'document' else 2,),
            )
    elif bad == 'inflight':
        with s.h.database.transaction() as db:
            db.execute("UPDATE commands_v4 SET state='entering' WHERE request_id=?", (rid,))
    elif bad == 'changedasset':
        Path(s.catalog['entries'][0]['path']).write_bytes(b'changed')
    elif bad == 'othermutation':
        s.send('api.fabric_api.AddFabric', 1, ['other.zfab'], effect='applied', post='passed')
    else:
        eid = s.catalog['entries'][0]['export_receipt']['request_id']
        s.h.mutate_receipt(
            eid,
            lambda r: (
                r['artifacts'][0].update(sha256=None),
                r['operation_result']['artifacts'][0].update(sha256=None),
            ),
        )
    before = s.h.store.status(s.h.job_id), s.h.ownership.state(s.h.identity.key)
    reasons = {
        'signature': 'SIGNATURE',
        'document': 'RECOVERY_DOCUMENT_GENERATION_CHANGED',
        'generation': 'RECOVERY_DOCUMENT_GENERATION_CHANGED',
        'inflight': 'V4_COMMAND_UNSETTLED',
        'changedasset': 'RECOVERY_FABRIC_ASSET_CHANGED',
        'othermutation': 'RECOVERY_OTHER_MUTATION',
        'unsigned_asset_hash': 'RECOVERY_SIGNED_FABRIC_DIGEST_UNAVAILABLE',
    }
    with pytest.raises(ValueError, match=reasons[bad]):
        recovery.prepare_fixture_recovery(**args(s))
    assert (s.h.store.status(s.h.job_id), s.h.ownership.state(s.h.identity.key)) == before


def test_late_registration_cannot_backfill_authority(sample):
    s = sample
    s.mutate()
    with pytest.raises(ValueError):
        authority.register_fixture_checkpoint(s.session, s.cp)
    assert not (s.h.store.root / 'fixture-checkpoints').exists()


def test_coordinator_uses_typed_grant_real_restore_and_catalog_readback(sample, monkeypatch):
    from contextvars import ContextVar

    from marvd_mcp.contracts import runtime_fingerprint  # noqa: F401 - re-exported
    from marvd_mcp.scene import collect_snapshot  # noqa: F401 - re-exported
    from marvd_mcp.shared.codec import NativeCodec  # noqa: F401 - re-exported

    s = sample
    s.mutate()
    h = s.h
    original = h.store.status(h.job_id)
    original_receipts = {p: p.read_bytes() for p in h.paths.receipts.glob('*.v4.json')}
    s.bridge._owner = ContextVar('owner', default=None)
    s.bridge.transactions = SimpleNamespace(owner=lambda instance: None)
    s.session.recovery_required = False
    calls = []

    def inspect():
        jid = s.bridge.job_context['job_id']
        s.send('workflow.list_patterns', [], job_id=jid)
        s.send('workflow.list_fabrics', s.fabrics, job_id=jid)
        snapshot = dict(s.cp['snapshot'])
        snapshot['document_observation'] = {'document_generation': s.session.document_generation}
        return SimpleNamespace(value=snapshot)

    def call(operation, **kwargs):
        jid = s.bridge.job_context['job_id']
        cap = operation['capability_id']
        calls.append(cap)
        if cap == 'api.import_api.ImportZprjW':
            assert s.session._restore_authorized == s.bridge.restore_grant['grant_id']
            assert verify(s.bridge.restore_grant, s.secret)
            return s.send(cap, True, operation['args'], effect='applied', post='passed', job_id=jid)
        assert cap == 'api.fabric_api.GetFabricInfo'
        return s.send(cap, s.info, [0], job_id=jid)

    s.session.inspect = inspect
    s.session.call = call
    s.session.read = lambda workflow: s.fabrics if workflow == 'list_fabrics' else []
    s.session._accept_native_project_path = lambda result: str(s.cp['path'])

    def transition(*a, **kw):
        s.session.document_generation += 1

    s.session.record_document_transition = transition
    result = recovery.recover_fixture_checkpoint(**args(s))
    assert result['status'] == 'restored' and result['comparison']['matches']
    assert calls == [
        'api.fabric_api.GetFabricInfo',
        'api.import_api.ImportZprjW',
        'api.fabric_api.GetFabricInfo',
    ]
    assert h.store.status(h.job_id) == original
    assert {p: p.read_bytes() for p in original_receipts} == original_receipts
    assert h.ownership.state(h.identity.key)['native_state'] == 'idle'
    assert h.ownership.state(h.identity.key)['document_trust'] == 'recovery_required'
    assert (
        json.loads(Path(result['evidence_ref']['path']).read_bytes())['kind']
        == 'verified_fixture_restoration'
    )
