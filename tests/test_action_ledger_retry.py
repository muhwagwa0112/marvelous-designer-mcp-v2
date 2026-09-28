"""Setup-attempt retry: a failed reservation is retried as its own new record.

The ledger's immutable history stays append-only; only a setup attempt that failed or never
started may be retried, and it gets a distinct action id instead of replaying the old one.
"""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import incident_execution


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    common = tmp_path / 'isolated-git-common'
    monkeypatch.setattr(incident_execution.subprocess, 'check_output',
                        lambda argv, **kwargs: str(common))
    return incident_execution.ActionLedger(tmp_path, defect_id='R6-test-only',
                                          hypothesis='A failed setup attempt may be retried')


def test_a_failed_attempt_is_retried_under_its_own_id(ledger):
    action = 'run:build'
    first = ledger.reserve(action, {'candidate_builds': 1})
    assert first['action_id'] == action
    ledger.finish(action, 'failed')
    second = ledger.reserve(action, {'candidate_builds': 1})
    assert second['action_id'] == action + '#2'
    ledger.finish(second['action_id'], 'completed')
    third = ledger.reserve(action, {'candidate_builds': 1})
    assert third['action_id'] == action + '#3'


def test_a_completed_action_is_never_replayed(ledger):
    action = 'run:install'
    row = ledger.reserve(action, {'candidate_activations': 1})
    ledger.finish(row['action_id'], 'completed')
    with pytest.raises(ValueError, match='ACTION_ALREADY_RESERVED_NO_REPLAY'):
        ledger.reserve(action, {'candidate_activations': 1})


def test_an_uncertain_attempt_still_requires_settlement(ledger):
    action = 'run:launch'
    row = ledger.reserve(action, {'owned_md_launches': 1})
    ledger.finish(row['action_id'], 'uncertain')
    with pytest.raises(ValueError, match='ACTION_ALREADY_RESERVED_NO_REPLAY'):
        ledger.reserve(action, {'owned_md_launches': 1})
