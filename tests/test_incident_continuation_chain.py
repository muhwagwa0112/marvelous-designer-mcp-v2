"""R2 continuation contract; real isolated ledger, no native settlement authority.

Settlement rows below are synthetic cooperative-ledger inputs, not signed proof.
No operational epoch/budget is accessed or reset.
"""

import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import incident_execution
import incident_recovery as cli

ROOT_ACTION = 'run:fixture-resume'
CHARGES = {'fixture_resume_jobs': 1}


@pytest.fixture
def case(tmp_path, monkeypatch):
    common = tmp_path / 'isolated-git-common'

    def git(argv, **kwargs):
        assert argv == ['git', 'rev-parse', '--path-format=absolute', '--git-common-dir']
        return str(common)

    monkeypatch.setattr(incident_execution.subprocess, 'check_output', git)
    control = incident_execution.ActionLedger(
        tmp_path,
        defect_id='R2-test-only',
        hypothesis='Continuations follow the latest linked job without replay',
    )
    body = {
        'deployment': str(tmp_path / 'deployment.json'),
        'domain': 'qualification',
        'payload': {
            'action': 'resume_stages',
            'fixture_execution_id': str(uuid4()),
            'previous_stage_ref': {'path': 'saved.json', 'sha256': 'a' * 64},
        },
    }
    job = str(uuid4())
    control.reserve_job(ROOT_ACTION, CHARGES, job, body)
    return SimpleNamespace(control=control, body=body, job=job, root=tmp_path)


def settle(control, action):
    control.finish(action, 'uncertain', 'synthetic original outcome')
    rid = str(uuid4())
    control.record_requests(action, [rid])
    control.link_settlement(
        action, {'classification': 'ISSUED_REVOKED', 'request_id': rid, 'test_only': True}
    )


def child(case, action, predecessor=ROOT_ACTION, prior_job=None, body=None):
    return case.control.reserve_job(
        action,
        CHARGES,
        str(uuid4()),
        body or case.body,
        predecessor_action=predecessor,
        predecessor_job_id=prior_job or case.control.job(predecessor)['job_id'],
    )


def test_latest_follows_two_settled_links_and_preserves_old_uncertain(case):
    c = case.control
    assert c.latest_job_action('absent-root') == 'absent-root'
    assert c.latest_job_action(ROOT_ACTION) == ROOT_ACTION
    settle(c, ROOT_ACTION)
    original = deepcopy(c.action(ROOT_ACTION))
    first = ROOT_ACTION + ':after-first'
    child(case, first)
    assert c.latest_job_action(ROOT_ACTION) == first
    settle(c, first)
    second = ROOT_ACTION + ':after-second'
    child(case, second, predecessor=first)
    assert c.latest_job_action(ROOT_ACTION) == second
    assert c.job(ROOT_ACTION)['job_id'] == case.job
    assert c.action(ROOT_ACTION) == original


@pytest.mark.parametrize(
    'fault', ['prior_job', 'execution', 'deployment', 'no_requests', 'one_unsettled']
)
def test_invalid_continuation_rolls_back_reservation_and_charges(case, fault):
    c = case.control
    if fault == 'no_requests':
        c.finish(ROOT_ACTION, 'uncertain')
    else:
        settle(c, ROOT_ACTION)
    if fault == 'one_unsettled':
        c.record_requests(ROOT_ACTION, [str(uuid4())])
    body = deepcopy(case.body)
    prior = case.job
    if fault == 'prior_job':
        prior = str(uuid4())
    elif fault == 'execution':
        body['payload']['fixture_execution_id'] = str(uuid4())
    elif fault == 'deployment':
        body['deployment'] = str(case.root / 'different-deployment.json')
    before = deepcopy(c.status())
    action = ROOT_ACTION + ':after-invalid'
    with pytest.raises(ValueError):
        child(case, action, prior_job=prior, body=body)
    assert c.action(action) is None and c.job(action) is None
    assert c.status() == before


def test_one_child_wins_atomic_reservation_race(case):
    c = case.control
    settle(c, ROOT_ACTION)
    barrier = Barrier(2)
    actions = [ROOT_ACTION + ':after-a', ROOT_ACTION + ':after-b']

    def reserve(action):
        barrier.wait(timeout=5)
        try:
            child(case, action)
        except (ValueError, sqlite3.IntegrityError):
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        accepted = list(pool.map(reserve, actions))
    assert sorted(accepted) == [False, True]
    winner = actions[accepted.index(True)]
    loser = actions[accepted.index(False)]
    assert c.latest_job_action(ROOT_ACTION) == winner
    assert c.job(loser) is None and c.action(loser) is None
    assert c.status()['used']['fixture_resume_jobs'] == 2


def test_new_parent_reference_cannot_bypass_existing_unsettled_child(case):
    c = case.control
    settle(c, ROOT_ACTION)
    first = ROOT_ACTION + ':after-first'
    child(case, first)
    different_parent = deepcopy(case.body)
    different_parent['payload']['previous_stage_ref'] = {
        'path': 'restored.json',
        'sha256': 'b' * 64,
    }
    before = deepcopy(c.status())
    with pytest.raises(ValueError):
        child(case, ROOT_ACTION + ':after-bypass', body=different_parent)
    assert c.status() == before
    assert c.latest_job_action(ROOT_ACTION) == first


def test_legacy_unlinked_descendant_requires_resolution_not_silent_root_reuse(case):
    # Simulate the old reserve+bind schema; do not fabricate a predecessor link.
    legacy = ROOT_ACTION + ':after-legacy'
    case.control.reserve(legacy, CHARGES)
    case.control.bind_job(legacy, str(uuid4()), case.body)
    before = deepcopy(case.control.status())
    with pytest.raises(ValueError):
        case.control.latest_job_action(ROOT_ACTION)
    assert case.control.status() == before


@pytest.mark.parametrize('state', ['queued', 'running', 'completed', 'failed', 'unknown'])
def test_cli_observes_latest_child_before_live_context_even_with_new_parent(
    case, monkeypatch, state
):
    c = case.control
    settle(c, ROOT_ACTION)
    latest = ROOT_ACTION + ':after-first'
    child(case, latest)
    args = SimpleNamespace(
        command='fixture-resume',
        run_id='run',
        run_root=case.root,
        stage_ref=case.root / 'new-parent-that-must-not-be-read.json',
    )
    seen = []
    row = {'job_id': c.job(latest)['job_id'], 'state': state}

    def stored_observation(unused, control, action):
        assert control is c
        seen.append(action)
        assert action == latest, 'Do not fall back to the settled root job'
        return {'job': row, 'binding': c.job(action), 'action': c.action(action)}

    monkeypatch.setattr(cli, 'control_for', lambda unused: c)
    monkeypatch.setattr(cli, 'existing_job_observation', stored_observation)
    monkeypatch.setattr(
        cli,
        'owned_context',
        lambda unused: pytest.fail('Latest child must block live continuation'),
    )
    before = deepcopy(c.status())
    result = cli.run(args)
    assert result['job'] == row and seen == [latest]
    assert c.status() == before


@pytest.mark.parametrize('prior_uncertain', [False, True])
def test_probe_recovers_bound_reads_before_campaign_order_gate(case, monkeypatch, prior_uncertain):
    c = case.control
    campaign = 'run:campaign-1'
    c.reserve(campaign, {'transport_campaigns': 1, 'transport_probe_requests': 1})
    read_action = campaign + ':read-1'
    job = str(uuid4())
    c.reserve_job(
        read_action,
        {'read_submissions': 1},
        job,
        {'deployment': case.body['deployment'], 'workflows': ['scene_info'], 'max_calls': 1},
    )
    rid = str(uuid4())
    c.record_requests(read_action, [rid])
    if prior_uncertain:
        c.finish(campaign, 'uncertain', 'original campaign failure')
        c.finish(read_action, 'uncertain', 'original read failure')
    args = SimpleNamespace(command='probe', campaign=1, run_id='run', run_root=case.root)
    seen = []
    row = {'job_id': job, 'state': 'unknown', 'result': {'reason_code': 'ORIGINAL_PENDING'}}

    def observation(unused, control, action):
        seen.append(action)
        assert action == read_action
        return {'job': row, 'binding': control.job(action), 'action': control.action(action)}

    monkeypatch.setattr(cli, 'control_for', lambda unused: c)
    monkeypatch.setattr(cli, 'existing_job_observation', observation)
    monkeypatch.setattr(
        cli,
        'owned_context',
        lambda unused: pytest.fail('No new live read during campaign recovery'),
    )
    before = deepcopy(c.status())
    direct = cli.observe_existing_campaign(args, c)
    assert direct is not None and seen == [read_action]
    assert direct['jobs'] == [row]
    assert direct['passed'] is False
    assert c.action(campaign)['request_ids'] == [rid]
    assert c.action(campaign)['outcome'] == c.action(read_action)['outcome'] == 'uncertain'
    if prior_uncertain:
        assert c.action(campaign)['result_note'] == 'original campaign failure'
        assert c.action(read_action)['result_note'] == 'original read failure'
    after_recovery = deepcopy(c.status())
    seen.clear()
    routed = cli.run(args)
    assert routed == direct and seen == [read_action]
    assert c.status() == after_recovery
    assert c.status()['used'] == before['used']
    assert c.job(read_action)['job_id'] == job


def test_campaign_recovery_never_fills_missing_original_reads(case, monkeypatch):
    c = case.control
    args = SimpleNamespace(command='probe', campaign=3, run_id='run', run_root=case.root)
    assert cli.observe_existing_campaign(args, c) is None
    campaign = 'run:campaign-3'
    c.reserve(campaign, {'transport_campaigns': 1, 'transport_probe_requests': 5})
    first = campaign + ':read-1'
    job = str(uuid4())
    c.reserve_job(
        first, {'read_submissions': 1}, job, {'workflows': ['scene_info'], 'max_calls': 1}
    )
    seen = []

    def observation(unused, control, action):
        seen.append(action)
        if action != first:
            return None
        return {
            'job': {'job_id': job, 'state': 'completed'},
            'binding': c.job(first),
            'action': c.action(first),
        }

    monkeypatch.setattr(cli, 'existing_job_observation', observation)
    before_used = deepcopy(c.status()['used'])
    result = cli.observe_existing_campaign(args, c)
    expected = [campaign + ':read-' + str(i) for i in range(1, 6)]
    assert seen == expected
    assert result['jobs'] == [{'job_id': job, 'state': 'completed'}]
    assert result['missing_original_bindings'] == expected[1:]
    assert result['passed'] is False
    assert all(c.job(action) is None for action in expected[1:])
    assert c.status()['used'] == before_used
