"""Recovered-probe admission through real signed v4 originals, no native proof."""

import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_ipc_v4 import SECRET, Harness, scripted_result

from marvd_mcp.atomic import sha256_file
from marvd_mcp.broker.store import JobStore
from marvd_mcp.shared.codec import NativeCodec, loads
from marvd_mcp.shared.protocol import signed
from marvd_mcp.workflows.fixture_stages import require_final_probes

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import incident_execution
import incident_recovery as cli
from native_driver_support import latest_attempt, write_attempt

SCENE = {
    'kind': 'workflow',
    'capability_id': 'workflow.scene_info',
    'workflow': 'scene_info',
    'module': None,
    'function': None,
    'args': [],
    'kwargs': {},
}


def original_reads(tmp_path):
    h = Harness(tmp_path)
    store = JobStore(Path(h.authority))
    entries = []

    def sdk(request_id, budget):
        with h.port.claim(request_id) as claimed:
            entries.append(request_id)
            h.port.write_receipt(
                claimed,
                {
                    **scripted_result(request_id),
                    'effect_state': 'none',
                    'postcondition_state': 'not_applicable',
                    'result': NativeCodec().encode({'pattern_count': 0, 'fabric_count': 1}),
                },
            )

    h.client.trigger = sdk
    jobs, requests = [], []
    for _ in range(5):
        job = store.submit(
            'domain.read',
            {
                'deployment': str(tmp_path / 'deployment.json'),
                'pid': h.identity.pid,
                'workflows': ['scene_info'],
                'max_calls': 1,
            },
        )
        store.claim_next()
        request = signed({**h.request(), 'operation': deepcopy(SCENE)}, SECRET)
        result = h.publish(
            request, fence_fields={'job_id': job['job_id'], 'step_id': 'workflow.scene_info'}
        )
        store.transition(job['job_id'], 'completed', result=result)
        jobs.append(store.status(job['job_id']))
        requests.append(request['request_id'])
    bridge = SimpleNamespace(
        root=tmp_path,
        database=h.database,
        secret=SECRET,
        config_sha256='c' * 64,
        verify_authority_root=lambda: Path(h.authority),
        _incident_context={'instance': h.identity.to_dict()},
    )
    launch = {
        'candidate_id': 'original-candidate',
        'pid': h.identity.pid,
        'creation_time': h.identity.process_created_at,
        'md_exe_sha256': h.identity.executable_identity,
    }
    return SimpleNamespace(
        h=h,
        store=store,
        bridge=bridge,
        launch=launch,
        jobs=jobs,
        requests=requests,
        entries=entries,
        root=tmp_path / 'run',
    )


def recover(tmp_path, monkeypatch, campaign=3):
    case = original_reads(tmp_path)
    monkeypatch.setattr(
        incident_execution.subprocess,
        'check_output',
        lambda *a, **k: str(tmp_path / 'test-git-common'),
    )
    control = incident_execution.ActionLedger(
        tmp_path,
        defect_id='probe-recovery-test',
        hypothesis='Recovered original five reads remain admissible without replay',
    )
    action = 'run:campaign-' + str(campaign)
    control.reserve(action, {'transport_campaigns': 1})
    for number, job in enumerate(case.jobs, 1):
        child = action + ':read-' + str(number)
        control.reserve_job(child, {'read_submissions': 1}, job['job_id'], job['request'])
    write_attempt(case.root, 'run', 'launch', case.launch)
    write_attempt(
        case.root, 'run', 'install', {'deployment_path': str(tmp_path / 'deployment.json')}
    )
    case.args = SimpleNamespace(run_root=case.root, run_id='run', campaign=campaign)
    case.control = control
    result = {
        'campaign': campaign,
        'jobs': case.jobs,
        'passed': all(job['state'] == 'completed' for job in case.jobs),
    }
    case.recovered = cli.record_probe_evidence(case.args, control, result, recovered=True)
    return case


def replace_reference(case, campaign):
    # Corrupt only a newly authored test projection. Original signed native rows
    # remain intact, and production write_attempt still hashes each artifact.
    path = write_attempt(
        case.root, 'run', 'campaign-' + str(case.args.campaign) + '-reobserved', campaign
    )
    write_attempt(
        case.root,
        'run',
        'final-probes',
        {
            'candidate_id': case.launch['candidate_id'],
            'campaign_action': campaign['campaign_action'],
            'campaign': case.args.campaign,
            'campaign_ref': {
                'path': path.relative_to(case.root).as_posix(),
                'sha256': sha256_file(path),
            },
        },
    )


@pytest.mark.parametrize('campaign', [3, 4])
def test_recovered_original_five_admit_without_legacy_campaign3(tmp_path, monkeypatch, campaign):
    case = recover(tmp_path, monkeypatch, campaign)
    assert not (case.root / 'stages/campaign-3/latest.json').exists()
    final = loads(latest_attempt(case.root, 'run', 'final-probes').read_bytes())
    recovered_path = case.root / final['campaign_ref']['path']
    assert sha256_file(recovered_path) == final['campaign_ref']['sha256']
    recovered = loads(recovered_path.read_bytes())
    assert recovered['candidate_id'] == case.launch['candidate_id']
    assert [j['job_id'] for j in recovered['jobs']] == [j['job_id'] for j in case.jobs]
    before = list(case.entries)
    require_final_probes(case.root, case.bridge, case.launch)
    assert case.entries == before and len(before) == 5
    assert [case.store.status(j['job_id']) for j in case.jobs] == case.jobs


@pytest.mark.parametrize(
    'changed,reason',
    [
        ('candidate', 'INCIDENT_FINAL_FIVE_REQUIRED'),
        ('duplicate', 'INCIDENT_DISTINCT_SAME_INSTANCE_PROBES_REQUIRED'),
        ('missing_job', 'INCIDENT_PROBE_JOB_BINDING_CHANGED'),
    ],
)
def test_recovered_projection_cannot_replace_original_identity_or_distinct_jobs(
    tmp_path, monkeypatch, changed, reason
):
    case = recover(tmp_path, monkeypatch)
    record = deepcopy(case.recovered)
    if changed == 'candidate':
        record['candidate_id'] = 'another-candidate'
    elif changed == 'duplicate':
        record['jobs'][1] = deepcopy(record['jobs'][0])
        record['original_jobs'][1] = {
            **record['original_jobs'][0],
            'action': 'run:campaign-3:read-2',
        }
    else:
        missing = str(uuid4())
        record['jobs'][0]['job_id'] = missing
        record['original_jobs'][0]['job_id'] = missing
    replace_reference(case, record)
    before = list(case.entries)
    with pytest.raises(ValueError, match=reason):
        require_final_probes(case.root, case.bridge, case.launch)
    assert case.entries == before


def test_recovered_job_with_two_original_commands_is_not_one_probe(tmp_path, monkeypatch):
    case = recover(tmp_path, monkeypatch)
    extra = signed({**case.h.request(), 'operation': deepcopy(SCENE)}, SECRET)
    case.h.publish(extra, fence_fields={'job_id': case.jobs[0]['job_id']})
    before = list(case.entries)
    with pytest.raises(ValueError, match='INCIDENT_PROBE_FANOUT'):
        require_final_probes(case.root, case.bridge, case.launch)
    assert case.entries == before


def test_recovered_reference_does_not_bypass_original_receipt_signature(tmp_path, monkeypatch):
    case = recover(tmp_path, monkeypatch)
    rid = case.requests[0]
    receipt = deepcopy(case.h.execution.receipt(rid)['receipt'])
    receipt['signature'] = '0' * 64
    from marvd_mcp.shared.codec import canonical_bytes

    with case.h.database.transaction() as db:
        db.execute(
            'UPDATE receipts_v4 SET receipt_json=? WHERE request_id=?',
            (canonical_bytes(receipt).decode(), rid),
        )
    before = list(case.entries)
    with pytest.raises(ValueError):
        require_final_probes(case.root, case.bridge, case.launch)
    assert case.entries == before


def test_missing_recovered_receipt_does_not_fall_back_to_legacy_success(tmp_path, monkeypatch):
    case = recover(tmp_path, monkeypatch)
    write_attempt(case.root, 'run', 'campaign-3', case.recovered)
    final = loads(latest_attempt(case.root, 'run', 'final-probes').read_bytes())
    (case.root / final['campaign_ref']['path']).unlink()
    before = list(case.entries)
    with pytest.raises((OSError, ValueError)):
        require_final_probes(case.root, case.bridge, case.launch)
    assert case.entries == before


def test_producer_refuses_missing_original_read_binding(tmp_path, monkeypatch):
    case = recover(tmp_path, monkeypatch)
    before = (case.root / 'stages/final-probes/latest.json').read_bytes()
    wrong = deepcopy(case.jobs)
    wrong[0]['job_id'] = str(uuid4())
    with pytest.raises(ValueError, match='ORIGINAL_CAMPAIGN_JOB_BINDING_CHANGED'):
        cli.record_probe_evidence(
            case.args, case.control, {'campaign': 3, 'jobs': wrong, 'passed': True}, recovered=True
        )
    assert (case.root / 'stages/final-probes/latest.json').read_bytes() == before
