"""C01 CLI dispatch only: original facade doubles and ledger-call recording.

No DB/CAS, authenticated settlement, live ownership or native assurance is claimed.
This does not reset any lifecycle epoch or touch an operational action budget.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import incident_original
import incident_recovery as cli

REQUEST_ID = 'd244bf66-5d4e-4afd-892f-67ec89d52b7c'


def argv(tmp_path, spelling):
    return [
        spelling,
        '--repo',
        str(tmp_path / 'repo'),
        '--run-root',
        str(tmp_path / 'observer-run'),
        '--package-root',
        str(tmp_path / 'package'),
        '--source-run-id',
        'original-source-run',
        '--source-registry',
        str(tmp_path / 'source-registry.json'),
        '--request-id',
        REQUEST_ID,
    ]


def forbidden(*args, **kwargs):
    pytest.fail('Original request routing must not acquire live context or use the wrong facade')


@pytest.mark.parametrize('spelling', ['settle', 'settle-original'])
def test_settle_spellings_route_original_facade_before_live_context(
    tmp_path, monkeypatch, spelling
):
    # No deployment/live installation is provided: original-source inputs suffice.
    args = cli.parser().parse_args(argv(tmp_path, spelling) + ['--original-action', 'old:action'])
    events = []
    answer = {'classification': 'ISSUED_REVOKED', 'request_id': REQUEST_ID}

    class LedgerCalls:
        def reserve(self, action, charges):
            events.append(('reserve', action, charges))

        def link_settlement(self, action, result):
            events.append(('link', action, result))

        def finish(self, action, outcome):
            events.append(('finish', action, outcome))

        def status(self):
            pytest.fail('Original settlement must not enter live campaign admission')

    def settle(original_args):
        assert original_args is args
        assert original_args.source_run_id == 'original-source-run'
        assert original_args.source_registry == tmp_path / 'source-registry.json'
        assert original_args.request_id == REQUEST_ID
        events.append(('settle', REQUEST_ID))
        return answer

    monkeypatch.setattr(cli, 'control_for', lambda unused: LedgerCalls())
    monkeypatch.setattr(cli, 'owned_context', forbidden)
    monkeypatch.setattr(incident_original, 'inspect_original', forbidden)
    monkeypatch.setattr(incident_original, 'settle_original', settle)
    assert cli.run(args) == answer
    assert [event[0] for event in events] == ['reserve', 'settle', 'link', 'finish']
    action = events[0][1]
    assert events[0][2] == {'live_settlement_attempts': 1}
    assert events[2] == ('link', 'old:action', answer)
    assert events[3] == ('finish', action, 'completed')


def test_inspect_original_never_settles_or_acquires_ledger(tmp_path, monkeypatch):
    args = cli.parser().parse_args(argv(tmp_path, 'inspect-original'))
    seen = []
    answer = {'classification': 'ISSUED_REVOCABLE', 'request_id': REQUEST_ID}

    def inspect(original_args):
        assert original_args is args
        seen.append(original_args.request_id)
        return answer

    monkeypatch.setattr(cli, 'control_for', forbidden)
    monkeypatch.setattr(cli, 'owned_context', forbidden)
    monkeypatch.setattr(incident_original, 'settle_original', forbidden)
    monkeypatch.setattr(incident_original, 'inspect_original', inspect)
    assert cli.run(args) == answer
    assert seen == [REQUEST_ID]


@pytest.mark.parametrize('spelling', ['settle', 'settle-original', 'inspect-original'])
@pytest.mark.parametrize('missing', ['--source-run-id', '--source-registry', '--request-id'])
def test_original_commands_require_explicit_original_identity(tmp_path, spelling, missing):
    complete = argv(tmp_path, spelling)
    # First require the complete original-only form to parse; a legacy deployment
    # requirement must not produce a false-positive rejection for a missing field.
    cli.parser().parse_args(complete)
    incomplete = list(complete)
    offset = incomplete.index(missing)
    del incomplete[offset : offset + 2]
    with pytest.raises(SystemExit) as error:
        cli.parser().parse_args(incomplete)
    assert error.value.code == 2
