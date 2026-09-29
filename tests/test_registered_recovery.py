"""Registered recovery with real signing/store/restore logic and scripted SDK/OS only."""

import hashlib
import json
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import test_fixture_checkpoint_recovery

from marvd_mcp.broker import checkpoint_authority as authority
from marvd_mcp.broker import registered_recovery as recovery
from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.fabric_checkpoint import returned
from marvd_mcp.scene import collect_snapshot
from marvd_mcp.shared.codec import canonical_bytes, digest

# Shared pytest fixtures, registered in this module under their own names.
sample = test_fixture_checkpoint_recovery.sample


@pytest.fixture
def registered(tmp_path, monkeypatch, request):
    from marvd_mcp import bundle

    source = tmp_path / 'target.zfab'
    source.write_bytes(b'compiled target preset')
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    rich = {'rollWidth': 44.0, 'styleChipList': [{'materialFront': {'roughness': 0.5}}]}
    capture = tmp_path / 'source-capture.json'
    capture.write_bytes(
        canonical_bytes(
            {
                'complete': True,
                'entries': [
                    {
                        'index': 1,
                        'name': 'Source fabric',
                        'sha256': sha,
                        'information': rich,
                        'properties': rich,
                    }
                ],
            }
        )
    )
    raw = capture.read_bytes()
    expectation = {
        'kind': 'historical_capture_expected_input',
        'native_verified': False,
        'asset_path': str(source),
        'asset_sha256': sha,
        'name': 'Source fabric',
        'properties': rich,
        'capture_index': 1,
        'capture_ref': {
            'path': str(capture),
            'sha256': hashlib.sha256(raw).hexdigest(),
            'size': len(raw),
        },
    }
    config = {
        'native_unit': 'mm',
        'patterns': [
            {
                'id': str(uuid4()),
                'name': 'Panel A',
                'width_mm': 100,
                'height_mm': 150,
                'fabric_index': 0,
            },
            {
                'id': str(uuid4()),
                'name': 'Panel B',
                'width_mm': 100,
                'height_mm': 150,
                'fabric_index': 1,
            },
        ],
        'fabrics': [
            {'index': 0, 'name': 'A'},
            {'index': 1, 'name': 'B'},
            {'index': 2, 'name': 'C'},
        ],
        'first_fabric_source': expectation,
        'require_declared_fabric_source': True,
    }
    install = bundle.install_plugin_bundle

    def install_bindings(*a, **kw):
        bindings = kw['native_bindings']
        b = bindings['api.fabric_api.ReplaceFabric']
        b['required_postconditions'] = ['fabric_material_properties_changed']
        b['paths'] = [{'position': 1, 'name': 'arg1', 'direction': 'input'}]
        b['contract_sha256'] = digest({k: v for k, v in b.items() if k != 'contract_sha256'})
        for module, name, rule in [
            ('pattern_api', 'CreatePatternWithPoints', 'NonNegativeIndex'),
            ('pattern_api', 'SetPatternPieceName', 'VoidReadback'),
            ('fabric_api', 'AssignFabricToPattern', 'BooleanSuccess'),
        ]:
            b = {
                'profile_id': 'final-candidate',
                'kind': 'api',
                'module': module,
                'function': name,
                'workflow': None,
                'effects': ['scene_write'],
                'return_rule': rule,
                'paths': [],
                'required_postconditions': ['observed'],
                'runtime_fingerprint': 'test',
            }
            b['contract_sha256'] = digest(b)
            bindings['api.' + module + '.' + name] = b
        kw['domain_profiles'] = {'qualification': {'candidate': config}}
        return install(*a, **kw)

    monkeypatch.setattr(bundle, 'install_plugin_bundle', install_bindings)
    s = sample.__wrapped__(
        tmp_path, monkeypatch, SimpleNamespace(param={'raw': True, 'saved_alias': True})
    )
    s.cp['snapshot']['document_observation'] = {'document_generation': 1}
    payload = {
        'action': 'create',
        'fixture_ref': 'cdwo-owned',
        'staging_root': s.bridge.job_context['policy_grant']['allowed_output_roots'][0],
        'filename': 'cdwo-owned.zprj',
        'fabric_assets': [
            str(source),
            str(tmp_path / 'unused1.zfab'),
            str(tmp_path / 'unused2.zfab'),
        ],
    }
    with s.h.store.connect() as db:
        db.execute(
            'UPDATE jobs SET request_json=? WHERE id=?',
            (
                json.dumps(
                    {
                        'domain': 'qualification',
                        'profile_id': 'candidate',
                        'owned_fixture_ref': 'F-A',
                        'payload': payload,
                    }
                ),
                s.h.job_id,
            ),
        )
    s.registration = authority.register_fixture_checkpoint(s.session, s.cp)
    s.current_patterns = []
    s.current_fabrics = deepcopy(s.fabrics)
    from marvd_mcp.workflows.fixture import FixtureRunner

    runner = FixtureRunner(s.session, config)
    if getattr(request, 'param', False):
        for idx, declared in enumerate(runner.patterns):
            op = runner._creation_operation(declared)
            s.send(
                op['capability_id'],
                idx,
                op['args'],
                kwargs=op['kwargs'],
                effect='applied',
                post='passed',
            )
            s.send(
                'api.pattern_api.SetPatternPieceName',
                None,
                [idx, declared['name']],
                effect='applied',
                post='passed',
            )
            s.current_patterns.append(
                {
                    'index': idx,
                    'name': declared['name'],
                    'fabric_index': 0,
                    'information': {'uuid': str(uuid4()), 'id': idx},
                }
            )
        for row in s.current_patterns:
            s.send(
                'api.fabric_api.AssignFabricToPattern',
                True,
                [0, row['index'], 1],
                effect='applied',
                post='passed',
            )
    s.scene = lambda: {
        'project_name': Path(s.cp['path']).stem,
        'project_path': s.cp['path'],
        'version': None,
        'pattern_count': len(s.current_patterns),
        'fabric_count': 1,
    }
    s.send('workflow.scene_info', s.scene())
    s.send('workflow.list_patterns', s.current_patterns, kwargs={'details': True})
    s.send('workflow.list_fabrics', s.current_fabrics)
    s.send('workflow.scene_info', s.scene())
    if getattr(request, 'param', None) == 'prefix':
        s.source = source
        s.h.store.transition(
            s.h.job_id,
            'unknown',
            result={
                'reason_code': 'REQUEST_UNCERTAIN',
                'diagnostic': 'nonauthoritative UI target not found',
            },
        )
        s.bridge.job_context = None
        return s
    guard = {
        'fabric': {'index': 0, 'name': 'FABRIC 1'},
        'fabric_catalog_sha256': digest(s.fabrics),
        'fabric_source_sha256': sha,
        'fabric_source_expectation': expectation,
        'project_path': s.cp['path'],
    }
    s.current_fabrics = [{'index': 0, 'name': 'Source fabric'}]
    post = {
        'adapter': 'fabric_material_properties_changed',
        'source_sha256_before': sha,
        'source_sha256_after': sha,
        'non_target_catalog_preserved': True,
        'other_fabrics_properties_preserved': True,
        'before': s.info,
        'after': s.info,
        'catalog_sha256_after': digest(s.current_fabrics),
    }
    result = s.send(
        'api.fabric_api.ReplaceFabric',
        {'native_return': True, 'postcondition': post},
        [0, str(source)],
        kwargs={'__marvd_guard_v3': guard},
        effect='partial',
        post='failed',
    )
    s.failed_request = result['request_id']
    s.source = source
    s.h.ownership.mark_native_unknown(
        s.h.identity.key,
        reason_code='NATIVE_OUTCOME_UNKNOWN',
        evidence={'request_id': s.failed_request},
    )
    s.h.store.transition(
        s.h.job_id,
        'unknown',
        result={'reason_code': 'FIXTURE_NATIVE_OUTCOME_UNCONFIRMED', 'effect_state': 'partial'},
    )
    s.bridge.job_context = None
    return s


def args(s):
    return dict(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        registration_ref=s.registration,
    )


@pytest.mark.parametrize('registered', [False, True], indirect=True)
def test_registered_current_and_pattern_first_prefix_authenticate(registered):
    s = registered
    before = s.h.store.status(s.h.job_id), s.h.ownership.state(s.h.identity.key)
    proof = recovery.prepare_registered_fixture_recovery(**args(s))
    assert proof['failed_result_preserved']['effect_state'] == 'partial'
    assert len(proof['created_patterns']) == len(s.current_patterns)
    assert proof['checkpoint']['snapshot']['patterns'] == []
    assert (s.h.store.status(s.h.job_id), s.h.ownership.state(s.h.identity.key)) == before


@pytest.mark.parametrize(
    'bad,reason',
    [
        ('signature', 'SIGNATURE'),
        ('asset', 'SOURCE_CHANGED'),
        ('checkpoint', 'CHECKPOINT_CHANGED'),
        ('writer', 'WRITER_PRESENT'),
        ('async', 'NATIVE_ENTRY_NOT_COMPLETE'),
        ('document', 'DOCUMENT_CHANGED'),
        ('foreign', 'COMPILED_PREFIX'),
    ],
)
def test_registered_scope_refuses_tamper_drift_and_foreign_work(registered, bad, reason):
    s = registered
    if bad == 'signature':
        s.h.mutate_receipt(s.failed_request, lambda r: r.update(signature='0' * 64), resign=False)
    elif bad == 'asset':
        s.source.write_bytes(b'changed')
    elif bad == 'checkpoint':
        Path(s.cp['path']).write_bytes(b'changed')
    elif bad == 'writer':
        s.session.coordinator.claim_instance(s.h.identity, str(uuid4()))
    elif bad == 'document':
        with s.h.store.connect() as db:
            db.execute('UPDATE document_sessions SET generation=2')
    elif bad == 'async':
        s.h.mutate_receipt(s.failed_request, lambda r: r.update(return_kind='starts_async_job'))
    else:
        from test_startup_read_abort import _replace_operation

        command = json.loads(bytes(s.h.execution.command(s.failed_request)['raw_bytes']))
        _replace_operation(
            s,
            s.failed_request,
            {
                **command['operation'],
                'capability_id': 'api.pattern_api.SetPatternPieceName',
                'module': 'pattern_api',
                'function': 'SetPatternPieceName',
                'args': [99, 'user'],
            },
            contract=s.bridge.bindings['api.pattern_api.SetPatternPieceName']['contract_sha256'],
        )
        reason = 'STOP_NOT_REPLACE'
    before = s.h.store.status(s.h.job_id), s.h.ownership.state(s.h.identity.key)
    with pytest.raises(ValueError, match=reason):
        recovery.prepare_registered_fixture_recovery(**args(s))
    assert (s.h.store.status(s.h.job_id), s.h.ownership.state(s.h.identity.key)) == before


def exercise_restore(s, missing=False, invalid=False, *, recover=None):
    h = s.h
    old = h.store.status(h.job_id)
    calls = []
    trust_before = h.ownership.state(h.identity.key)['document_trust']
    s.bridge._owner = ContextVar('owner', default=None)
    s.bridge.transactions = SimpleNamespace(owner=lambda i: None)
    s.session.recovery_required = False
    s.session.wake_evidence = None

    def send(cap, value, args_=None, kwargs=None, effect='none', post='not_applicable'):
        return s.send(
            cap,
            value,
            args_,
            kwargs=kwargs,
            job_id=s.bridge.job_context['job_id'],
            generation=s.session.document_generation,
            effect=effect,
            post=post,
        )

    runtime = {
        'md_build': 'test',
        'python_abi': 'test',
        'plugin_hash': 'test',
        'modules': {},
        'option_types': [],
    }
    inspections = []

    def inspect():
        inspections.append(True)
        send('workflow.runtime_manifest', runtime)
        send('workflow.scene_info', s.scene())
        send('workflow.list_patterns', s.current_patterns, kwargs={'details': True})
        send('workflow.list_fabrics', s.current_fabrics)
        value = collect_snapshot(
            document_id=s.session.document_id,
            instance=s.h.identity.to_dict(),
            runtime_fingerprint=runtime_fingerprint(runtime),
            read=lambda name: s.current_patterns if name == 'list_patterns' else s.current_fabrics,
            observed_at='test',
            source=s.session,
        ).value
        value['document_observation'] = {'document_generation': s.session.document_generation}
        return SimpleNamespace(value=value)

    def call(op, **kw):
        calls.append(op['capability_id'])
        if op['capability_id'] == 'api.import_api.ImportZprjW':
            assert s.session._restore_authorized == s.bridge.restore_grant['grant_id']
            s.current_patterns = []
            s.current_fabrics = [] if missing else deepcopy(s.fabrics)
            return send(
                op['capability_id'],
                {'native_return': True, 'postcondition': {'active_path': s.cp['path']}},
                op['args'],
                kwargs=op['kwargs'],
                effect='applied',
                post='passed',
            )
        if op['capability_id'] == 'api.fabric_api.AddFabric':
            assert op['args'] == [s.catalog['entries'][0]['path']]
            s.current_fabrics = deepcopy(s.fabrics)
            return send(op['capability_id'], 0, op['args'], effect='applied', post='passed')
        assert op['capability_id'] == 'api.fabric_api.GetFabricInfo'
        return send(op['capability_id'], s.info, op['args'])

    s.session.inspect = inspect
    s.session.call = call

    def read(name):
        return returned(
            send('workflow.' + name, s.scene() if name == 'scene_info' else s.current_fabrics)
        )

    s.session.read = read

    def accept(result):
        read('scene_info')
        return s.cp['path']

    s.session._accept_native_project_path = accept

    def transition(*a, **kw):
        s.session.document_generation += 1
        with h.store.connect() as db:
            db.execute(
                'UPDATE document_sessions SET generation=?', (s.session.document_generation,)
            )

    s.session.record_document_transition = transition
    if invalid:
        s.session.restore = lambda cp: {
            'valid': False,
            'result': {'reason_code': 'SCRIPTED_RESTORE_UNCERTAIN'},
        }
        with pytest.raises(ValueError, match='REGISTERED_RESTORE_FAILED_NO_FURTHER_READS'):
            recovery.recover_registered_fixture_checkpoint(**args(s))
        assert len(inspections) == 1 and h.store.status(h.job_id) == old
        records = [
            json.loads(p.read_bytes())
            for p in (h.store.root / 'registered-recovery').glob('*.json')
        ]
        assert any(r['kind'] == 'registered_restore_return' for r in records)
        return
    result = (recover or recovery.recover_registered_fixture_checkpoint)(**args(s))
    assert result['status'] == 'restored_registered_checkpoint' and result['comparison']['matches']
    assert (
        result['raw_reopen_catalog'] == ([] if missing else s.fabrics)
        and calls.count('api.import_api.ImportZprjW') == 1
    )
    assert (
        h.store.status(h.job_id) == old
        and h.ownership.state(h.identity.key)['document_trust'] == trust_before
    )
    verified = recovery.verify_registered_restoration(
        session=s.session,
        client=h.client,
        ownership=h.ownership,
        verification_ref=result['verification_ref'],
    )
    assert (
        verified['status'] == 'verified_registered_restoration'
        and verified['normal_close_authorized'] is False
    )
    return result, verified


@pytest.mark.parametrize('registered', [False, True], indirect=True)
def test_full_normal_restore_and_new_verification_preserve_failed_result(registered):
    exercise_restore(registered)


def test_missing_raw_catalog_requires_real_signed_supplement(registered):
    exercise_restore(registered, missing=True)


def test_unknown_effect_is_preserved_not_promoted(registered):
    s = registered
    s.h.mutate_receipt(
        s.failed_request,
        lambda r: (
            r.update(effect_state='unknown'),
            r['operation_result'].update(effect_state='unknown'),
        ),
    )
    before = s.h.store.status(s.h.job_id)
    proof = recovery.prepare_registered_fixture_recovery(**args(s))
    assert (
        proof['failed_result_preserved']['effect_state'] == 'unknown'
        and s.h.store.status(s.h.job_id) == before
    )


def test_tampered_registration_signature_refuses(registered):
    s = registered
    p = Path(s.registration['path'])
    v = json.loads(p.read_bytes())
    v['signature'] = '0' * 64
    raw = canonical_bytes(v)
    p.write_bytes(raw)
    ref = {**s.registration, 'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw)}
    with pytest.raises(ValueError, match='REGISTERED_SIGNATURE_INVALID'):
        recovery.prepare_registered_fixture_recovery(**{**args(s), 'registration_ref': ref})


def test_executing_slot_cannot_be_settled(registered):
    s = registered
    with s.h.store.connect() as db:
        db.execute("UPDATE ownership SET native_state='executing'")
    with pytest.raises(ValueError, match='REGISTERED_OWNER_UNSETTLED'):
        recovery.prepare_registered_fixture_recovery(**args(s))


def test_invalid_restore_is_preserved_without_followup_native_reads(registered):
    exercise_restore(registered, invalid=True)


@pytest.mark.parametrize(
    'bad,reason',
    [
        ('source', 'REGISTERED_SOURCE_AUTHORITY_MISMATCH'),
        ('output', 'REGISTERED_UNDECLARED_OUTPUT'),
        ('filename', 'REGISTERED_UNDECLARED_OUTPUT'),
        ('staging', 'REGISTERED_FOREIGN_STAGING'),
    ],
)
def test_creation_source_and_declared_output_cannot_be_substituted(registered, bad, reason):
    s = registered
    request = s.h.store.status(s.h.job_id)['request']
    if bad == 'source':
        request['owned_fixture_ref'] = 'another-source'
    elif bad == 'output':
        request['payload']['fixture_ref'] = 'undeclared-output'
    elif bad == 'filename':
        request['payload']['filename'] = 'another.zprj'
    else:
        request['payload']['staging_root'] = str(s.source.parent / 'foreign')
    with s.h.store.connect() as db:
        db.execute('UPDATE jobs SET request_json=? WHERE id=?', (json.dumps(request), s.h.job_id))
    with pytest.raises(ValueError, match=reason):
        recovery.prepare_registered_fixture_recovery(**args(s))


def test_actual_source_output_identity_shape(tmp_path):
    from marvd_mcp.broker.registered_recovery_evidence import _creation_identities

    staging = tmp_path / 'outputs' / 'fixtures' / 'cdwo-source' / 'staging'
    policy = {'fixture_ref': 'cdwo-source', 'allowed_output_roots': [str(staging)]}
    request = {
        'domain': 'qualification',
        'profile_id': 'candidate',
        'owned_fixture_ref': 'cdwo-source',
        'payload': {
            'action': 'create',
            'fixture_ref': 'cdwo-owned',
            'filename': 'cdwo-owned.zprj',
            'staging_root': str(staging),
            'fabric_assets': [str(tmp_path / 'source.zfab')],
        },
    }
    value = _creation_identities(request, policy)
    assert (
        value['source_fixture_ref'] == 'cdwo-source' and value['output_fixture_ref'] == 'cdwo-owned'
    )
    assert value['target'] == str(staging / 'cdwo-owned.zprj')
