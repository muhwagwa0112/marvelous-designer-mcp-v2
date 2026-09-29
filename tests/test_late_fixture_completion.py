"""Signed sandbox stores only; no installed or live MD context is opened."""

import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import test_fixture_checkpoint_recovery

from marvd_mcp.broker import checkpoint_authority as authority
from marvd_mcp.shared.codec import canonical_bytes, digest
from scripts import native_driver_late_fixture as late
from scripts.native_driver_support import latest_attempt, write_attempt

# Shared pytest fixtures, registered in this module under their own names.
sample = test_fixture_checkpoint_recovery.sample


@pytest.fixture
def complete(tmp_path, monkeypatch):
    from test_md2026_geometry import responses

    from marvd_mcp import bundle
    from marvd_mcp.adapters.md2026_geometry import parse_observed_geometry
    from marvd_mcp.broker.worker import record_created_fixture
    from marvd_mcp.workflows.fixture_observation import dimensions_from_geometry

    config = {
        'native_unit': 'mm',
        'patterns': [
            {'id': str(uuid4()), 'name': n, 'width_mm': 10, 'height_mm': 20, 'fabric_index': i}
            for i, n in enumerate(['A', 'B'])
        ],
        'fabrics': [{'index': i, 'name': n} for i, n in enumerate(['FA', 'FB', 'FC'])],
    }
    install = bundle.install_plugin_bundle

    def patched(*a, **kw):
        for cap in [
            'api.pattern_api.GetPatternInputInformation',
            'api.pattern_api.GetPatternLineInfo',
            'workflow.save_project',
        ]:
            bits = cap.split('.')
            api = bits[0] == 'api'
            b = {
                'profile_id': 'final-candidate',
                'kind': bits[0],
                'module': bits[1] if api else None,
                'function': bits[2] if api else None,
                'workflow': None if api else bits[1],
                'return_rule': 'GetterValue',
                'effects': ['scene_read'] if api else ['file_write'],
                'paths': [],
                'required_postconditions': [],
                'runtime_fingerprint': 'test',
            }
            b['contract_sha256'] = digest(b)
            kw['native_bindings'][cap] = b
        kw['domain_profiles'] = {'qualification': {'candidate': config}}
        return install(*a, **kw)

    monkeypatch.setattr(bundle, 'install_plugin_bundle', patched)
    s = sample.__wrapped__(tmp_path, monkeypatch, SimpleNamespace(param={'owned_output': True}))
    h = s.h
    policy = s.bridge.job_context['policy_grant']
    staging = policy['allowed_output_roots'][0]
    target = Path(staging) / 'cdwo-owned.zprj'
    request = {
        'deployment': str(tmp_path / 'deployment.json'),
        'pid': h.identity.pid,
        'domain': 'qualification',
        'profile_id': 'candidate',
        'owned_fixture_ref': 'F-A',
        'payload': {
            'action': 'create',
            'fixture_ref': 'cdwo-owned',
            'filename': target.name,
            'staging_root': staging,
            'fabric_assets': [str(s.catalog['entries'][0]['path'])],
        },
    }
    with h.store.connect() as db:
        db.execute('UPDATE jobs SET request_json=? WHERE id=?', (json.dumps(request), h.job_id))
    reg = authority.register_fixture_checkpoint(s.session, s.cp)
    s.run = tmp_path / 'run'
    s.run.mkdir()
    s.run_id = 'same-run'
    s.sealed = tmp_path / 'sealed.json'
    s.sealed.write_text('{}')
    s.sealed_value = {
        'candidate_id': 'a' * 64,
        'source_commit': 'b' * 40,
        'execution_inputs_sha256': 'c' * 64,
        'source_content_manifest_sha256': 'd' * 64,
    }
    monkeypatch.setattr(late, 'sealed_runtime_identity', lambda *a, **kw: s.sealed_value.copy())
    s.install = {
        **s.bridge.deployment,
        'authority_root': str(h.store.root),
        'state_root': str(s.bridge.root),
        'deployment_path': request['deployment'],
    }
    refs = []
    for name, v in [
        ('install', s.install),
        (
            'launch',
            {
                'status': 'owned',
                'candidate_id': 'a' * 64,
                'pid': h.identity.pid,
                'creation_time': h.identity.process_created_at,
                'md_exe_sha256': h.identity.executable_identity,
            },
        ),
        ('prepare', {}),
    ]:
        p = write_attempt(s.run, s.run_id, name, v)
        refs.append(
            {
                **late.file_ref(p),
                'path': p.relative_to(s.run).as_posix(),
                'run_id': s.run_id,
                'stage': name,
            }
        )
    s.install = json.loads(latest_attempt(s.run, s.run_id, 'install').read_bytes())
    s.timeout = write_attempt(
        s.run,
        s.run_id,
        'fixture',
        {
            'status': 'stopped',
            'reason_code': 'OWNED_FIXTURE_NOT_COMPLETED',
            'fixture': {},
            'request': request,
            'job': {'job_id': h.job_id},
            'settled': {'job_id': h.job_id, 'state': 'running'},
            'dependencies': refs,
        },
    )
    s.timeout_bytes = s.timeout.read_bytes()
    target.write_bytes(b'actual scripted fixture')
    artifact = late.file_ref(target)
    s.send(
        'workflow.save_project',
        str(target),
        effect='applied',
        post='passed',
        artifacts=[
            {
                'path': artifact['path'],
                'sha256': artifact['sha256'],
                'verification_level': 'presence',
            }
        ],
    )
    s.send('api.import_api.ImportZprjW', True, [str(target)], effect='applied', post='passed')
    fabrics = [{'index': i, 'name': n} for i, n in enumerate(['FA', 'FB', 'FC'])]
    s.send('workflow.list_fabrics', fabrics)
    directory = Path(staging) / 'fullcatalog'
    directory.mkdir()
    entries = []
    for f in fabrics:
        p = directory / (str(f['index']) + '.zfab')
        p.write_bytes(('fabric' + f['name']).encode())
        info = {'rollWidth': 44.0, 'styleChipList': []}
        ir = s.send('api.fabric_api.GetFabricInfo', info, [f['index']])
        er = s.send(
            'api.fabric_api.ExportZFabW',
            str(p),
            [str(p), f['index']],
            effect='applied',
            post='passed',
            artifacts=[
                {
                    'path': str(p),
                    'sha256': late.file_ref(p)['sha256'],
                    'verification_level': 'presence',
                }
            ],
        )
        entries.append(
            {
                **f,
                'path': str(p),
                'sha256': late.file_ref(p)['sha256'],
                'information': info,
                'properties': info,
                'information_receipt': ir,
                'export_receipt': er,
            }
        )
    catalog = {
        'schema_version': 1,
        'complete': True,
        'directory': str(directory),
        'entries': entries,
    }
    (directory / 'capture.json').write_bytes(canonical_bytes(catalog))
    patterns = [
        {'index': i, 'name': n, 'fabric_index': i, 'area': 200.0} for i, n in enumerate(['A', 'B'])
    ]
    runtime = {
        'md_build': 'test',
        'python_abi': 'test',
        'plugin_hash': 'test',
        'modules': {},
        'option_types': [],
    }
    s.send('workflow.list_patterns', patterns)
    s.send('workflow.list_fabrics', fabrics)
    unit = {'unit': 'mm', 'meters_per_native_unit': 0.001}
    monkeypatch.setattr('marvd_mcp.geometry_probe.observed_pattern_unit', lambda *a: unit)
    rbpatterns = []
    for p in patterns:
        inp, lines = responses()
        inp['Pattern InputInformation'][0]['Pattern name'] = p['name']
        lines.update(patternIndex=p['index'], patternName=p['name'])
        receipts = [
            s.send('api.pattern_api.' + fn, val, [p['index']])
            for fn, val in [
                ('GetPatternInputInformation', inp),
                ('GetPatternLineInfo', lines),
                ('GetPatternInputInformation', inp),
            ]
        ]
        dims = dimensions_from_geometry(
            {
                'geometry': parse_observed_geometry(
                    inp, lines, pattern_index=p['index'], expected_name=p['name']
                ),
                'unit_binding': unit,
                'native_receipts': receipts,
            }
        )
        rbpatterns.append({**p, 'dimensions': dims})
    from marvd_mcp.contracts import runtime_fingerprint

    rb = {
        'document_id': s.session.document_id,
        'instance': h.identity.to_dict(),
        'document_observation': {'document_generation': 1},
        'runtime_fingerprint': runtime_fingerprint(runtime),
        'patterns': rbpatterns,
        'fabrics': fabrics,
        'pattern_count': 2,
        'fabric_count': 3,
        'assigned_fabric_indices': [0, 1],
        'unassigned_fabric_indices': [2],
    }
    f = {
        'action': 'create',
        'fixture_ref': 'cdwo-owned',
        'staging_root': staging,
        'target': str(target),
        'artifact': artifact,
        'checkpoint': s.cp,
        'checkpoint_registration': reg,
        'fabric_checkpoint': catalog,
        'fabric_assets': [],
        'reopen': {
            'valid': True,
            'sha256': artifact['sha256'],
            'grant_id': str(uuid4()),
            'document_transition': {'generation': 1},
        },
        'source_sha256_after_reopen': artifact['sha256'],
        'readback': rb,
        'restored_reopen_observation': rb,
        'checks': {'actual': True},
    }
    result = {'status': 'ok', 'postcondition_state': 'passed', 'failed_checks': [], 'fixture': f}
    result['fixture_registration'] = record_created_fixture(
        kind='qualification.fixture',
        request=request,
        result=result,
        root=h.store.root,
        policy=policy,
        job_id=h.job_id,
    )
    h.store.transition(h.job_id, 'completed', result=result)
    return s


def reconcile(s):
    return late.reconcile_late_fixture(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        run_root=s.run,
        run_id=s.run_id,
        sealed_runtime=s.sealed,
        source_root=Path(__file__).resolve().parents[1],
    )


def test_completed_signed_job_creates_explicit_continuation_preserving_timeout(complete):
    s = complete
    before = s.h.store.status(s.h.job_id)
    result = reconcile(s)
    loaded = late.load_fixture_continuation(
        path=result['continuation_ref']['path'],
        run_root=s.run,
        run_id=s.run_id,
        installation=s.install,
    )
    assert (
        loaded['fixture']['fabric_checkpoint']['complete']
        and loaded['original_stage_passed'] is False
    )
    assert (
        s.timeout.read_bytes() == s.timeout_bytes
        and latest_attempt(s.run, s.run_id, 'fixture') == s.timeout
    )
    assert s.h.store.status(s.h.job_id) == before


@pytest.mark.parametrize(
    'bad,reason',
    [
        ('running', 'COMPLETED_JOB'),
        ('candidate', 'CANDIDATE'),
        ('job', 'COMPLETED_JOB'),
        ('checkpoint', 'CHECKPOINT'),
        ('signature', 'SIGNATURE'),
        ('asset', 'ASSET_CHANGED'),
    ],
)
def test_late_completion_rejects_scope_or_evidence_change(complete, bad, reason):
    s = complete
    if bad == 'running':
        s.h.store.transition(s.h.job_id, 'running')
    elif bad == 'candidate':
        s.sealed_value['candidate_id'] = 'f' * 64
    elif bad == 'job':
        with s.h.store.connect() as db:
            db.execute("UPDATE jobs SET request_json='{}' WHERE id=?", (s.h.job_id,))
    elif bad == 'checkpoint':
        Path(s.cp['path']).write_bytes(b'changed checkpoint')
    elif bad == 'signature':
        history = authority.authenticated_history(s.h.client)
        s.h.mutate_receipt(
            history[-1]['receipt']['request_id'],
            lambda r: r.update(signature='0' * 64),
            resign=False,
        )
    else:
        job = s.h.store.status(s.h.job_id)
        Path(job['result']['fixture']['fabric_checkpoint']['entries'][0]['path']).write_bytes(
            b'changed asset'
        )
    with pytest.raises(ValueError, match=reason):
        reconcile(s)
    assert (
        s.timeout.read_bytes() == s.timeout_bytes
        and not (s.run / 'stages' / 'fixture-continuation').exists()
    )


@pytest.mark.parametrize('bad', ['foreign_session', 'drift', 'unsigned'])
def test_cached_runtime_refuses_foreign_drift_or_unsigned(complete, bad):
    s = complete
    history = authority.authenticated_history(s.h.client)
    row = next(
        r
        for r in history
        if r['command']['operation']['capability_id'] == 'workflow.runtime_manifest'
    )
    rid = row['receipt']['request_id']
    if bad == 'unsigned':
        s.h.mutate_receipt(rid, lambda r: r.update(signature='0' * 64), resign=False)
    elif bad == 'drift':
        from marvd_mcp.shared.codec import NativeCodec

        runtime = {
            'md_build': 'different',
            'python_abi': 'test',
            'plugin_hash': 'test',
            'modules': {},
            'option_types': [],
        }
        s.h.mutate_receipt(
            rid, lambda r: r['operation_result'].update(result=NativeCodec().encode(runtime))
        )
    else:
        # Another session's fully signed command and correspondingly signed receipt still
        # cannot supply this fixture session's cached runtime.
        from marvd_mcp.shared.protocol import signed

        command = {**row['command'], 'session_id': str(uuid4())}
        command = signed(command, s.secret)
        from marvd_mcp.shared.command_v4 import command_sha256

        raw = canonical_bytes(command)
        sha = command_sha256(command)
        s.h.client.paths.file('commands', rid).write_bytes(raw)
        with s.h.database.connection() as db:
            db.execute(
                'UPDATE commands_v4 SET raw_bytes=?,command_sha256=? WHERE request_id=?',
                (raw, sha, rid),
            )
            db.execute('UPDATE permits_v4 SET command_sha256=? WHERE request_id=?', (sha, rid))
        s.h.mutate_receipt(rid, lambda r: r.update(command_sha256=sha))
        with s.h.database.connection() as db:
            db.execute('UPDATE receipts_v4 SET command_sha256=? WHERE request_id=?', (sha, rid))
    # These mutations change the registration-pinned runtime bytes: the earliest
    # denial is the registration pin, not the deeper cached-runtime scope predicate.
    expected = (
        '^LATE_FIXTURE_CHECKPOINT_REGISTRATION_CHANGED$'
        if bad in {'foreign_session', 'drift'}
        else 'RUNTIME_SCOPE_MISMATCH|RUNTIME_MISMATCH|SIGNATURE'
    )
    with pytest.raises(ValueError, match=expected):
        reconcile(s)
    assert (
        s.timeout.read_bytes() == s.timeout_bytes
        and not (s.run / 'stages' / 'fixture-continuation').exists()
    )
