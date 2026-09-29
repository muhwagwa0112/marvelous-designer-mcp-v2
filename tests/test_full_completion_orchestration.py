"""Fixed-contract orchestration regressions; offline ports, real durable stores.

No test in this module constitutes real child/MD execution or release approval.
"""

import json
import sqlite3
import sys
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_ipc_v4 import SECRET
from test_no_entry_settlement import RefusalHarness

from marvd_mcp.atomic import sha256_file
from marvd_mcp.broker.request_settlement import settle_request
from marvd_mcp.broker.store import JobStore
from marvd_mcp.shared.codec import digest, loads, verify
from marvd_mcp.shared.protocol import signed

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import incident_execution
import incident_recovery
import incident_submitter
from native_driver_support import latest_attempt, write_attempt

from scripts.closeout_release import release, release_local

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    # Only git's subprocess discovery is scripted, not ledger operations or SQLite.
    common = tmp_path / 'git-common'

    def git(argv, **kwargs):
        assert argv == ['git', 'rev-parse', '--path-format=absolute', '--git-common-dir']
        return str(common) + '\n'

    monkeypatch.setattr(incident_execution.subprocess, 'check_output', git)
    return incident_execution.ActionLedger(
        tmp_path,
        defect_id='C03-R2',
        hypothesis='Original job identity survives observer restart without resubmission',
    )


def request():
    return {
        'domain': 'qualification',
        'payload': {
            'action': 'resume_stages',
            'fixture_execution_id': str(uuid4()),
            'previous_stage_ref': {'path': 'saved.json', 'sha256': 'a' * 64},
        },
    }


def test_reserve_job_is_durable_and_duplicate_job_rolls_back_whole_reservation(ledger):
    original = request()
    job_id = str(uuid4())
    ledger.reserve_job('run:resume', {'fixture_resume_jobs': 1}, job_id, original)
    # An independent SQLite connection sees both rows after the method returns.
    with sqlite3.connect(ledger.path) as db:
        assert db.execute('SELECT id FROM actions').fetchall() == [('run:resume',)]
        row = db.execute(
            'SELECT job_id,request_sha256,request_json,fixture_execution_id FROM action_jobs'
        ).fetchone()
    assert row[0] == job_id and row[1] == digest(original)
    assert json.loads(row[2]) == original
    assert row[3] == original['payload']['fixture_execution_id']
    with pytest.raises(sqlite3.IntegrityError):
        ledger.reserve_job('run:other', {'fixture_resume_jobs': 1}, job_id, original)
    assert ledger.action('run:other') is None and ledger.job('run:other') is None
    with pytest.raises(ValueError, match='NO_REPLAY'):
        ledger.reserve_job('run:resume', {'fixture_resume_jobs': 1}, str(uuid4()), original)
    assert ledger.job('run:resume')['job_id'] == job_id


def test_recorded_epoch_caps_report_signals_without_blocking_new_actions(ledger):
    """Recorded caps are failure-diagnosis signals, never a development gate."""
    first = ledger.reserve('run:repair-1', {'repair_cycles': 1})
    second = ledger.reserve('run:repair-2', {'repair_cycles': 1})
    over = ledger.reserve('run:repair-3', {'repair_cycles': 1})
    assert first['budget_limit_signals'] == second['budget_limit_signals'] == {}
    assert over['budget_limit_signals'] == {'repair_cycles': {'recorded_limit': 2, 'would_use': 3}}
    assert ledger.action('run:repair-3') is not None
    assert ledger.status()['used']['repair_cycles'] == 3  # History preserved, never reset.


def test_repeated_job_observer_reads_same_real_store_without_submit(tmp_path, ledger):
    store = JobStore(tmp_path / 'broker')
    job_id, body = str(uuid4()), request()
    ledger.reserve_job('run:resume', {'fixture_resume_jobs': 1}, job_id, body)
    store.submit('qualification.fixture', body, job_id=job_id)
    store.claim_next()
    store.transition(job_id, 'unknown', result={'reason_code': 'RECEIPT_PENDING'})
    old_job, old_events = deepcopy(store.status(job_id)), deepcopy(store.events(job_id))

    class BrokerPort:
        def __init__(self):
            self.observed = []

        def status(self, identifier):
            self.observed.append(identifier)
            return JobStore(store.root).status(identifier)

        def request(self, *args, **kwargs):
            pytest.fail('An observer must not submit any replacement job')

    port = BrokerPort()
    for _ in range(2):
        assert incident_recovery.observe_job(port, ledger.job('run:resume')['job_id']) == old_job
    assert port.observed == [job_id, job_id]
    assert store.status(job_id) == old_job and store.events(job_id) == old_events
    with store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0] == 1


def test_signed_settlement_links_original_request_without_rewriting_uncertain(tmp_path, ledger):
    h = RefusalHarness(tmp_path / 'native-port')
    original, _, _ = h.reject()
    h.fail_job()  # External no-entry settlement requires a terminal original job.
    ledger.reserve_job('run:resume', {'fixture_resume_jobs': 1}, h.job_id, request())
    incident_recovery.record_job_requests(
        ledger, 'run:resume', SimpleNamespace(root=tmp_path / 'native-port'), h.job_id
    )
    ledger.finish('run:resume', 'uncertain', 'original receipt not yet reconciled')
    old = deepcopy(ledger.action('run:resume'))
    receipt = deepcopy(h.execution.receipt(original['request_id']))
    proof = settle_request(
        dispatcher=h.client, ownership=h.ownership, request_id=original['request_id']
    )
    ledger.link_settlement('run:resume', proof)
    after = ledger.action('run:resume')
    assert after['outcome'] == old['outcome'] == 'uncertain'
    assert after['result_note'] == old['result_note']
    assert after['request_ids'] == after['settled_request_ids'] == [original['request_id']]
    assert after['settlement_resolved'] is True
    assert h.execution.receipt(original['request_id']) == receipt
    with ledger.connect() as db:
        stored = db.execute('SELECT proof_sha256,proof FROM settlements').fetchall()
    assert len(stored) == 1 and stored[0]['proof_sha256'] == digest(proof)
    assert json.loads(stored[0]['proof']) == proof
    with pytest.raises(ValueError, match='IMMUTABLE'):
        ledger.finish('run:resume', 'completed')
    with pytest.raises(ValueError, match='MISMATCH'):
        ledger.link_settlement('run:resume', {**proof, 'request_id': str(uuid4())})


def test_fast_child_exit_records_exit_and_uses_signed_original_no_resubmit(tmp_path, monkeypatch):
    authority, run_root = tmp_path / 'authority', tmp_path / 'run'
    bridge = SimpleNamespace(
        verify_authority_root=lambda: authority,
        secret=SECRET,
        deployment_path=tmp_path / 'deployment.json',
        _incident_service={'identity': 'offline'},
        server_bundle_sha256='b' * 64,
    )
    job_id, calls = str(uuid4()), []
    child_pid = 654321

    def popen(argv, **kwargs):
        calls.append(argv)
        intent_path = Path(argv[argv.index('--intent') + 1])
        intent = loads(intent_path.read_bytes())
        assert verify(intent, SECRET) and intent['job_id'] == job_id
        proof = signed(
            {
                'kind': 'owned_fixture_submitter_observation',
                'job_id': job_id,
                'intent_sha256': sha256_file(intent_path),
                'process': {'pid': child_pid},
                'parent_pid': 123,
                'submitted_at_epoch': 1.0,
            },
            SECRET,
        )
        path = write_attempt(run_root, 'run', 'independent-fixture-submit', {'child_proof': proof})
        return SimpleNamespace(
            pid=child_pid,
            returncode=0,
            communicate=lambda timeout: (json.dumps({'job_id': job_id, 'receipt': str(path)}), ''),
        )

    def observe(pid):
        if pid == child_pid:
            raise ProcessLookupError('child already exited')
        return {'pid': pid}

    monkeypatch.setattr(incident_submitter.subprocess, 'Popen', popen)
    monkeypatch.setattr('marvd_mcp.shared.bootstrap.observe_process_identity', observe)
    options = dict(
        bridge=bridge,
        request=request(),
        job_id=job_id,
        run_root=run_root,
        run_id='run',
        python=Path(sys.executable),
    )
    result = incident_submitter.submit_detached(**options)
    exit_record = loads(latest_attempt(run_root, 'run', 'independent-submitter-exit').read_bytes())
    assert exit_record['job_id'] == job_id and exit_record['returncode'] == 0
    assert exit_record['identity_observation_error'] == 'ProcessLookupError'
    assert verify(result['child_proof'], SECRET)
    assert result['child_proof']['job_id'] == job_id
    with pytest.raises(ValueError, match='NO_RESUBMIT'):
        incident_submitter.submit_detached(**options)
    assert len(calls) == 1


@pytest.mark.parametrize('observation', [None, 'original-controller-tracking-id'])
def test_release_persists_intent_before_dispatch_and_observes_original_id(tmp_path, observation):
    submission = tmp_path / 'submission.json'
    submission.write_text('{"evidence": []}', encoding='utf-8')
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    args = SimpleNamespace(
        submission=submission, evidence_root=evidence, output_root=tmp_path / 'out'
    )
    dispatched, observed, authorized = [], [], []

    class ControllerPort:
        def dispatch_release(self, original):
            intents = list((args.output_root / 'release-intents').glob('*.json'))
            assert len(intents) == 1
            durable = json.loads(intents[0].read_text(encoding='utf-8'))
            assert durable['request'] == asdict(original)
            assert original.submission_sha256 == sha256_file(submission)
            dispatched.append(original)
            raise ConnectionError('accepted remotely; acknowledgement lost')

        def observe_release(self, original):
            observed.append(original)
            assert original == dispatched[0]
            return observation

    port = ControllerPort()

    def authorize(controller, original):
        assert controller is port
        authorized.append(original)
        return True  # Scripted external host port, not product/native attestation.

    assert release(args, controller=port, authorize_controller=authorize) == 4
    intent = next((args.output_root / 'release-intents').glob('*.json'))
    before = intent.read_bytes()
    assert release(args, controller=port, authorize_controller=authorize) == 3
    assert len(dispatched) == len(observed) == 1
    assert authorized == [dispatched[0], dispatched[0]]
    assert intent.read_bytes() == before
    receipt = json.loads(
        (args.output_root / ('release-dispatch-' + dispatched[0].request_id + '.json')).read_text(
            encoding='utf-8'
        )
    )
    assert receipt['request_id'] == dispatched[0].request_id
    assert receipt['product_ready'] is False and receipt['goal_status'] == 'ACTIVE'


def test_release_action_defaults_to_local_delivery_without_external_service(tmp_path):
    """The retired policy made every local release wait for an external controller."""
    from scripts.final_closeout import main

    submission = tmp_path / 'submission.json'
    submission.write_text('{"evidence": []}', encoding='utf-8')
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    out = tmp_path / 'out'
    argv = [
        'release',
        '--output-root',
        str(out),
        '--submission',
        str(submission),
        '--evidence-root',
        str(evidence),
    ]
    assert main(argv) == 2  # Delivery recorded; product readiness is still false.
    receipt = json.loads(next(out.glob('release-local-*.json')).read_text(encoding='utf-8'))
    assert receipt['artifact_kind'] == 'local_delivery'
    assert receipt['execution_status'] == 'LOCAL_DELIVERY_RECORDED_NOT_READY'
    assert receipt['remote_publish_authorized'] is False
    assert receipt['delivery']['submission_sha256'] == sha256_file(submission)
    assert receipt['gate_reasons'] == ['LOCAL_PACKAGE_REPORT_MISSING']
    assert main([*argv, '--external-dispatch']) == 3
    dispatch = json.loads(next(out.glob('release-dispatch-*.json')).read_text(encoding='utf-8'))
    assert dispatch['reason'] == 'EXTERNAL_CONTROLLER_NOT_CONNECTED'


def _bound_package(tmp_path, *, candidate='cand-A', submitted='cand-A'):
    import hashlib

    out = tmp_path / 'out'
    (out / 'portable-evidence').mkdir(parents=True)
    artifact = out / 'portable-evidence' / 'suite.xml'
    artifact.write_bytes(b'<testsuite/>')
    index = {
        'candidate_id': candidate,
        'files': [
            {
                'path': 'suite.xml',
                'size': artifact.stat().st_size,
                'sha256': hashlib.sha256(artifact.read_bytes()).hexdigest(),
            }
        ],
    }
    (out / 'EVIDENCE_INDEX.json').write_text(json.dumps(index), encoding='utf-8')
    (out / 'RUNTIME_MANIFEST.json').write_text(
        json.dumps({'candidate_id': 'cand-A'}), encoding='utf-8'
    )
    report = out / 'FINAL_REPORT.json'
    report.write_text(
        json.dumps(
            {
                'artifact_kind': 'checkpoint',
                'product_ready': True,
                'axes': {'product_ready': True},
                'gate': {'product_ready': True, 'reasons': ['CHECKPOINT_NOT_RELEASE']},
                'evidence_index': {
                    'path': 'EVIDENCE_INDEX.json',
                    'sha256': sha256_file(out / 'EVIDENCE_INDEX.json'),
                },
            }
        ),
        encoding='utf-8',
    )
    submission = tmp_path / 'submission.json'
    submission.write_text(json.dumps({'candidate_id': submitted, 'evidence': []}), encoding='utf-8')
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    return (
        SimpleNamespace(submission=submission, evidence_root=evidence, output_root=out),
        report,
        artifact,
    )


def _derive(ready):
    def gate(report):
        report.update(product_ready=ready)
        report['axes']['product_ready'] = ready

    return gate


def test_local_delivery_readiness_comes_from_the_bound_local_package_report(tmp_path, monkeypatch):
    monkeypatch.setattr('scripts.closeout_package.checkpoint_gate', _derive(True))
    args, report, _ = _bound_package(tmp_path)
    assert release_local(args) == 0
    receipt = json.loads(
        next(args.output_root.glob('release-local-*.json')).read_text(encoding='utf-8')
    )
    assert receipt['product_ready'] is True and receipt['goal_status'] == 'ACTIVE'
    assert receipt['local_package_report']['sha256'] == sha256_file(report)
    assert receipt['package_binding']['reasons'] == []
    claim = tmp_path / 'claim.json'
    claim.write_text('{"product_ready": true}', encoding='utf-8')
    assert (
        release_local(
            SimpleNamespace(
                submission=claim, evidence_root=args.evidence_root, output_root=args.output_root
            )
        )
        == 4
    )


@pytest.mark.parametrize(
    'case,reason',
    [
        ('report_other_candidate', 'REPORT_CANDIDATE_NOT_THIS_OUTPUT_ROOT'),
        ('submission_other_candidate', 'SUBMISSION_CANDIDATE_MISMATCH'),
        ('artifact_bytes_changed', 'EVIDENCE_BYTES_CHANGED'),
        ('ready_by_hand', 'READY_NOT_DERIVED_FROM_REPORTED_CASES'),
        ('index_swapped', 'EVIDENCE_INDEX_NOT_THE_REPORTED_ONE'),
    ],
)
def test_local_delivery_refuses_an_unbound_package(tmp_path, monkeypatch, case, reason):
    """R05: A/B candidates, other evidence, changed bytes or a hand-set READY never
    deliver READY.
    """
    monkeypatch.setattr(
        'scripts.closeout_package.checkpoint_gate', _derive(case != 'ready_by_hand')
    )
    args, report, artifact = _bound_package(
        tmp_path,
        candidate='cand-B' if case == 'report_other_candidate' else 'cand-A',
        submitted='cand-B' if case == 'submission_other_candidate' else 'cand-A',
    )
    if case == 'artifact_bytes_changed':
        artifact.write_bytes(b'<testsuite failures="1"/>')
    if case == 'index_swapped':
        (args.output_root / 'EVIDENCE_INDEX.json').write_text(
            json.dumps({'candidate_id': 'cand-A', 'files': []}), encoding='utf-8'
        )
    assert release_local(args) == 2
    receipt = json.loads(
        next(args.output_root.glob('release-local-*.json')).read_text(encoding='utf-8')
    )
    assert receipt['product_ready'] is False
    assert any(item.startswith(reason) for item in receipt['package_binding']['reasons'])
