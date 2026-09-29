"""Genuine preserved-prefix result schema -> fresh terminal -> normal close/rollback boundary."""

import hashlib
import time
from pathlib import Path
from uuid import uuid4

import pytest
import test_preserved_prefix_recovery

from marvd_mcp.broker import preserved_prefix_recovery as preserve
from marvd_mcp.broker import terminal_inspection as terminal
from marvd_mcp.broker.ownership import validate_policy_grant
from marvd_mcp.shared.codec import canonical_bytes, loads, sign

# Shared pytest fixtures, registered in this module under their own names.
state = test_preserved_prefix_recovery.state


@pytest.fixture
def restored(state):
    s = state
    s.preserved = preserve.preserve_and_restore_registered_prefix(**s.args)
    original_send = s.send

    def send(*a, **kw):
        kw['policy_hash'] = validate_policy_grant(s.bridge.job_context['policy_grant'])
        return original_send(*a, **kw)

    s.send = send
    s.calls = []
    return s


def verify(s):
    return preserve.verify_preserved_prefix_recovery(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        verification_ref=s.preserved['verification_ref'],
    )


def inspect(s, previous=None):
    return terminal.inspect_preserved_prefix_for_close(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        preserved_prefix_ref=s.preserved['verification_ref'],
        previous_terminal_ref=previous,
    )


def test_actual_preserved_kind_terminal_close_and_backup_retention(restored, monkeypatch):
    from test_terminal_inspection import exercise_terminal_close

    s = restored
    old = s.h.store.status(s.h.job_id)
    refs = s.preserved['preservation_artifact_refs']
    before = [Path(r['path']).read_bytes() for r in refs]
    checked = verify(s)
    assert (
        checked['baseline_kind'] == 'preserved_prefix_recovery'
        and 'restoration_kind' not in checked
    )
    assert (
        checked['original_material_comparison']['equal'] is False
        and not checked['backup_reopen_verified']
    )
    assert (
        not checked['hidden_properties_verified']
        and not checked['external_texture_closure_verified']
    )
    assert not s.calls
    observed = inspect(s)
    assert len(s.calls) == 5
    s.verification_inputs = {'preserved_prefix_ref': s.preserved['verification_ref']}
    s.verification_result = checked
    exercise_terminal_close(s, observed, monkeypatch)
    assert [Path(r['path']).read_bytes() for r in refs] == before
    assert (
        s.h.store.status(s.h.job_id) == old
        and s.h.ownership.state(s.h.identity.key)['document_trust'] == 'unknown'
    )


@pytest.mark.parametrize('bad', ['backup', 'wrong_kind', 'foreign_nonce', 'incomplete_job'])
def test_preserved_close_verifier_refuses_changed_scope_or_artifacts(restored, bad):
    s = restored
    if bad == 'backup':
        ref = next(
            r for r in s.preserved['preservation_artifact_refs'] if r['path'].endswith('.zfab')
        )
        Path(ref['path']).write_bytes(b'tampered')
    elif bad == 'wrong_kind':
        ref = s.preserved['verification_ref']
        path = Path(ref['path'])
        body = loads(path.read_bytes())
        body['kind'] = 'registered_restoration_verified'
        body['signature'] = sign(body, s.secret)
        raw = canonical_bytes(body)
        path.write_bytes(raw)
        s.preserved['verification_ref'] = {
            **ref,
            'sha256': hashlib.sha256(raw).hexdigest(),
            'size': len(raw),
        }
    elif bad == 'foreign_nonce':
        from marvd_mcp.shared.protocol import InstanceIdentity

        s.session.instance = InstanceIdentity(
            **{**s.session.instance.to_dict(), 'plugin_session_nonce': str(uuid4())}
        )
    else:
        body = loads(Path(s.preserved['authority_ref']['path']).read_bytes())
        s.h.store.transition(body['value']['job_id'], 'unknown')
    with pytest.raises(ValueError):
        verify(s)
    assert not s.calls


def test_preserved_terminal_expiry_and_two_group_limit(restored, monkeypatch):
    s = restored
    first = inspect(s)
    now = time.time()
    monkeypatch.setattr(terminal.time, 'time', lambda: now + 61)
    with pytest.raises(ValueError, match='FRESHNESS_EXPIRED'):
        terminal.verify_terminal_inspection(
            session=s.session,
            client=s.h.client,
            ownership=s.h.ownership,
            terminal_ref=first['terminal_ref'],
        )
    monkeypatch.setattr(terminal.time, 'time', lambda: now + 1)
    second = inspect(s, first['terminal_ref'])
    proof = terminal.verify_terminal_inspection(
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        terminal_ref=second['terminal_ref'],
    )
    assert len(proof.history_context.job_ids) == 2
    with pytest.raises(ValueError, match='CHAIN_LIMIT_TWO'):
        inspect(s, second['terminal_ref'])
    assert len(s.calls) == 10


def test_preserved_close_operator_reads_bound_backups_only(restored):
    import sys
    from types import SimpleNamespace

    import marvd_mcp
    from marvd_mcp.native_runtime import NativeSession
    from scripts.close_verified_restored_fixture import build_preserved_prefix_close_guards

    s = restored
    phase = {'name': 'prepare_preserved_close'}
    audit, profile, meta = build_preserved_prefix_close_guards(
        phase=phase,
        session=s.session,
        client=s.h.client,
        ownership=s.h.ownership,
        preserved_prefix_ref=s.preserved['verification_ref'],
        expected_python=sys.executable,
        expected_package_root=Path(marvd_mcp.__file__).parent,
    )
    for ref in meta['verified_input_refs']:
        audit('open', (ref['path'], 'r', 0))
    with pytest.raises(ValueError, match='INPUT_WRITE_FORBIDDEN'):
        audit('open', (meta['verified_input_refs'][0]['path'], 'w', 1))
    with pytest.raises(ValueError, match='UNBOUND_ASSET'):
        audit('open', (str(s.artifact if hasattr(s, 'artifact') else s.source) + '.zfab', 'r', 0))
    with pytest.raises(ValueError, match='WORKER_PHASE'):
        audit('subprocess.Popen', (None, 'x', None, None))
    with pytest.raises(RuntimeError, match='BOOTSTRAP_OR_MUTATION'):
        profile(SimpleNamespace(f_code=NativeSession.restore.__code__), 'call', None)
    phase['name'] = 'terminal_read'
    for op in terminal._operations():
        profile(
            SimpleNamespace(f_code=NativeSession.call.__code__, f_locals={'operation': op}),
            'call',
            None,
        )
    with pytest.raises(RuntimeError, match='UNREVIEWED_OR_EXTRA_SDK'):
        profile(
            SimpleNamespace(
                f_code=NativeSession.call.__code__,
                f_locals={'operation': terminal._operations()[0]},
            ),
            'call',
            None,
        )
