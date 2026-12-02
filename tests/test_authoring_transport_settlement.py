"""Signed non-publication is transport evidence; queue absence is never such proof."""

from types import SimpleNamespace

import pytest
from test_authoring_runtime import SECRET, LocalAuthority, signed

from marvd_mcp.atomic import atomic_write_json
from marvd_mcp.broker import authoring
from marvd_mcp.security import sign_mapping


def marker(envelope):
    return signed(
        {
            'request_id': envelope['request_id'],
            'request_signature': envelope['signature'],
            'phase': 'not_submitted',
        }
    )


def test_original_transport_marker_has_strict_schema_signature_and_exact_request_binding(
    tmp_path, monkeypatch
):
    authority = LocalAuthority(tmp_path, monkeypatch)
    prepared = authority.prepare()
    original = marker(prepared.envelope)
    context = {
        **authority.context,
        'confirmed_prefix': [{'id': 'prior', 'ok': True}],
        'carry': {'prior': 4},
    }
    projected = authoring.authenticated_transport_settlement(
        prepared.envelope, original, context, secret=SECRET
    )
    assert projected['status'] == 'precondition_failed' and projected['native_started'] is False
    assert projected['effect_state'] == 'none' and projected['postcondition_state'] == 'not_checked'
    assert (
        projected['confirmed_prefix'] == context['confirmed_prefix']
        and projected['carry'] == context['carry']
    )
    assert projected['next_index'] == context['slice_start']
    assert projected['result']['transport_receipt'] == original
    assert 'native_receipt' not in projected['result']
    for change in (
        {'phase': 'publishing'},
        {'request_signature': 'b' * 64},
        {'native_started': False},
    ):
        altered = {**original, **change}
        altered['signature'] = sign_mapping(altered, SECRET)
        with pytest.raises(ValueError):
            authoring.authenticated_transport_settlement(
                prepared.envelope, altered, context, secret=SECRET
            )
    forged = {**original, 'signature': '0' * 64}
    with pytest.raises(ValueError, match='SIGNATURE_INVALID'):
        authoring.authenticated_transport_settlement(
            prepared.envelope, forged, context, secret=SECRET
        )


def test_publication_failure_settles_transport_receipt_without_native_call_or_replay(
    tmp_path, monkeypatch
):
    authority = LocalAuthority(tmp_path, monkeypatch, begin_attempt=False)
    authority.job.update(_store=authority.store, cancel=lambda: False)
    runtime = SimpleNamespace(dispatcher_factory=lambda pid: authority.client, close=lambda: None)
    monkeypatch.setattr(authoring, 'create_authoring_runtime', lambda job: runtime)
    monkeypatch.setattr(authoring, 'resolve_authoring_policy', lambda *args, **kwargs: None)
    import marvd_mcp.ipc as ipc

    real_replace = ipc.os.replace

    def fail_visibility(source, target):
        if str(target).startswith(str(authority.client.requests_dir)) and str(target).endswith(
            '.json'
        ):
            raise PermissionError('synthetic no-publication fault')
        return real_replace(source, target)

    monkeypatch.setattr(ipc.os, 'replace', fail_visibility)
    outcome = authoring.run_authoring_job(authority.job)
    assert outcome['state'] == 'failed'
    result = authority.store.status(authority.parent)['result']
    assert result['native_started'] is False and result['effect_state'] == 'none'
    assert (
        result['transport_receipt']['phase'] == 'not_submitted' and 'native_receipt' not in result
    )
    assert not authority.triggers and authority.store.pending_dispatches() == []
    with authority.store.connect() as connection:
        raw = connection.execute(
            'SELECT receipt_json,settlement_json FROM authoring_dispatches'
        ).fetchone()
    import json

    assert json.loads(raw[0]) == result['transport_receipt']
    assert json.loads(raw[1])['next_index'] == 0
    assert authority.store.claim_next() is None


def test_reconcile_adopts_only_signed_marker_and_preserves_unknown_when_missing(
    tmp_path, monkeypatch
):
    authority = LocalAuthority(tmp_path, monkeypatch)
    prepared, dispatch = authority.published()
    authority.store.transition(authority.parent, 'unknown', result={'status': 'unknown_outcome'})
    atomic_write_json(
        authority.client.history_dir / f'{prepared.request_id}.json', prepared.envelope
    )
    monkeypatch.setattr(authoring, '_trusted_root', lambda root: authority.runtime)
    monkeypatch.setattr(authoring, '_secret', lambda root: SECRET)
    monkeypatch.setattr(
        authoring,
        'observe_authoring',
        lambda *args, **kwargs: pytest.fail('read-only reconcile must not resume'),
    )
    from marvd_mcp.ipc import DispatcherClient

    monkeypatch.setattr(DispatcherClient, 'observer', lambda *args, **kwargs: authority.client)
    assert authoring.reconcile_pending(authority.store) == []
    assert authority.store.status(authority.parent)['state'] == 'unknown'
    atomic_write_json(
        authority.client.publication_dir / f'{prepared.request_id}.json',
        {**marker(prepared.envelope), 'signature': '0' * 64},
    )
    assert authoring.reconcile_pending(authority.store) == []
    assert authority.store.status(authority.parent)['state'] == 'unknown'
    original = marker(prepared.envelope)
    atomic_write_json(authority.client.publication_dir / f'{prepared.request_id}.json', original)
    reconciled = authoring.reconcile_pending(authority.store)
    assert reconciled[0]['state'] == 'failed'
    stored = authority.store.inspect_attempt(authority.attempt['id'])['dispatches'][0]
    assert stored['receipt'] == original and stored['settlement']['native_started'] is False
    assert not authority.triggers and authority.store.claim_next() is None


def test_unproven_false_return_cannot_settle_or_claim_no_native_entry(tmp_path, monkeypatch):
    authority = LocalAuthority(tmp_path, monkeypatch, begin_attempt=False)
    authority.job.update(_store=authority.store, cancel=lambda: False)
    runtime = SimpleNamespace(dispatcher_factory=lambda pid: authority.client, close=lambda: None)
    monkeypatch.setattr(authoring, 'create_authoring_runtime', lambda job: runtime)
    monkeypatch.setattr(authoring, 'resolve_authoring_policy', lambda *args, **kwargs: None)
    monkeypatch.setattr(
        authority.client,
        'submit_prepared',
        lambda *args, **kwargs: {
            'status': 'precondition_failed',
            'transport_state': 'not_submitted',
            'native_started': False,
            'effect_state': 'none',
        },
    )
    authoring.run_authoring_job(authority.job)
    stored = authority.store.status(authority.parent)
    assert stored['state'] == 'unknown' and stored['result']['status'] == 'unknown_outcome'
    assert (
        stored['result']['effect_state'] == 'unknown' and stored['result']['native_started'] is None
    )
    assert authority.store.pending_dispatches() and not authority.triggers
