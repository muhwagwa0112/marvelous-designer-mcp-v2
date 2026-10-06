"""Real parsers, two DBs and CAS; only SDK/wakeup is scripted."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from test_ipc_v4 import SECRET
from test_no_entry_settlement import RefusalHarness

from marvd_mcp.broker.request_settlement import REASON, inspect_request, settle_request
from marvd_mcp.shared.protocol import signed


def issued(tmp_path):
    h = RefusalHarness(tmp_path)
    request = h.request()
    request['operation'] = {
        'kind': 'workflow',
        'capability_id': 'workflow.scene_info',
        'workflow': 'scene_info',
        'module': None,
        'function': None,
        'args': [],
        'kwargs': {},
    }
    request = signed(request, SECRET)
    h.client.trigger = lambda *a: None
    h.publish(request, timeout=0.1, fence_fields={'job_id': h.job_id})
    h.store.transition(h.job_id, 'unknown', result={'original': 'unknown'})
    return h, request['request_id']


def settle(h, rid, **options):
    workflow = options.pop('workflow', 'scene_info')
    return settle_request(
        dispatcher=h.client,
        ownership=h.ownership,
        request_id=rid,
        allow_revoke_issued=True,
        binding={'effects': ['scene_read'], 'workflow': workflow, 'contract_sha256': 'd' * 64},
        config_sha256='c' * 64,
        **options,
    )


def read_workflow(tmp_path, workflow):
    """A never-entered read-only workflow request other than the original scene_info probe."""
    h = RefusalHarness(tmp_path)
    request = h.request()
    request['operation'] = {
        'kind': 'workflow',
        'capability_id': 'workflow.' + workflow,
        'workflow': workflow,
        'module': None,
        'function': None,
        'args': [],
        'kwargs': {'details': True},
    }
    request = signed(request, SECRET)
    h.client.trigger = lambda *a: None
    h.publish(request, timeout=0.1, fence_fields={'job_id': h.job_id})
    h.store.transition(h.job_id, 'unknown', result={'original': 'unknown'})
    return h, request['request_id']


def test_another_sealed_read_workflow_can_be_revoked_before_entry(tmp_path):
    h, rid = read_workflow(tmp_path, 'list_patterns')
    result = settle(h, rid, workflow='list_patterns')
    assert result['classification'] == 'ISSUED_REVOKED' and result['future_entry_blocked']
    assert result['native_calls'] == result['ui_wakes'] == 0


@pytest.mark.parametrize('change', [None, 'function', 'effects', 'contract_sha256'])
def test_api_getter_revocation_requires_exact_sealed_read_binding(tmp_path, change):
    h = RefusalHarness(tmp_path)
    request = h.request()
    request['operation'] = {
        'kind': 'api',
        'capability_id': 'api.pattern_api.GetPatternLineInfo',
        'workflow': None,
        'module': 'pattern_api',
        'function': 'GetPatternLineInfo',
        'args': [1],
        'kwargs': {},
    }
    request = signed(request, SECRET)
    h.client.trigger = lambda *a: None
    h.publish(request, timeout=0.1, fence_fields={'job_id': h.job_id})
    h.store.transition(h.job_id, 'unknown', result={'original': 'unknown'})
    binding = {
        'kind': 'api',
        'module': 'pattern_api',
        'function': 'GetPatternLineInfo',
        'workflow': None,
        'effects': ['scene_read'],
        'contract_sha256': 'd' * 64,
    }
    if change:
        binding[change] = {
            'function': 'SetPatternPieceName',
            'effects': ['scene_read', 'scene_write'],
            'contract_sha256': 'e' * 64,
        }[change]
        with pytest.raises(
            ValueError, match='EXACT_READ_REQUIRED|AUTHENTICATED_READ_BINDING_REQUIRED'
        ):
            settle_request(
                dispatcher=h.client,
                ownership=h.ownership,
                request_id=request['request_id'],
                allow_revoke_issued=True,
                binding=binding,
                config_sha256='c' * 64,
            )
        assert h.execution.command(request['request_id'])['state'] == 'issued'
    else:
        result = settle_request(
            dispatcher=h.client,
            ownership=h.ownership,
            request_id=request['request_id'],
            allow_revoke_issued=True,
            binding=binding,
            config_sha256='c' * 64,
        )
        assert result['classification'] == 'ISSUED_REVOKED' and result['future_entry_blocked']
        assert result['native_calls'] == result['ui_wakes'] == 0
    assert h.store.status(h.job_id)['result'] == {'original': 'unknown'}
    assert h.native_calls == []


def test_a_mutating_issued_request_is_still_not_revocable(tmp_path):
    h = RefusalHarness(tmp_path)
    request = signed(h.request(), SECRET)
    h.client.trigger = lambda *a: None
    h.publish(request, timeout=0.1, fence_fields={'job_id': h.job_id})
    h.store.transition(h.job_id, 'unknown', result={'original': 'unknown'})
    with pytest.raises(ValueError, match='EXACT_READ_REQUIRED'):
        settle(h, request['request_id'], workflow='list_patterns')
    other, rid = read_workflow(tmp_path / 'second', 'list_patterns')
    with pytest.raises(ValueError, match='AUTHENTICATED_READ_BINDING_REQUIRED'):
        settle_request(
            dispatcher=other.client,
            ownership=other.ownership,
            request_id=rid,
            allow_revoke_issued=True,
            binding={
                'effects': ['pattern_mutation'],
                'workflow': 'list_patterns',
                'contract_sha256': 'd' * 64,
            },
            config_sha256='c' * 64,
        )


def test_revoke_preserves_job_and_trust_and_projection_is_idempotent(tmp_path):
    h, rid = issued(tmp_path)
    before = h.store.status(h.job_id)
    owner = h.ownership.state(h.identity.key)
    result = settle(h, rid)
    assert result['classification'] == 'ISSUED_REVOKED' and result['future_entry_blocked']
    assert (
        not result['native_receipt_generated'] and result['native_calls'] == result['ui_wakes'] == 0
    )
    events = h.store.events(h.job_id)
    assert settle(h, rid) == result and h.store.events(h.job_id) == events
    after = h.store.status(h.job_id)
    # Event count and version are per-event counters; everything else is unchanged.
    counters = {'events', 'version'}
    assert {k: v for k, v in after.items() if k not in counters} == {
        k: v for k, v in before.items() if k not in counters
    }
    assert after['events'] == before['events'] + 1 and h.ownership.state(h.identity.key) == owner
    # The version follows the newest event, which the single projection event advanced.
    assert after['version'] == events[-1]['seq'] > before['version']


def test_projection_crash_resumes_only_projection(tmp_path, monkeypatch):
    import marvd_mcp.broker.request_settlement as module

    h, rid = issued(tmp_path)
    original = module._project
    monkeypatch.setattr(
        module, '_project', lambda *a: (_ for _ in ()).throw(OSError('offline fault'))
    )
    with pytest.raises(OSError):
        settle(h, rid)
    assert h.execution.command(rid)['state'] == 'revoked'
    monkeypatch.setattr(module, '_project', original)
    assert settle(h, rid)['classification'] == 'ISSUED_REVOKED'
    assert h.native_calls == []


def test_missing_and_tampered_original_never_establish_no_entry(tmp_path):
    h, rid = issued(tmp_path)
    path = h.paths.file('commands', rid)
    path.write_bytes(b'{}')
    result = settle(h, rid)
    assert result['classification'] == 'CONFLICT_OR_INVALID'
    assert h.execution.permit(rid)['state'] == 'issued'
    path.unlink()
    assert settle(h, rid)['classification'] == 'MISSING_OR_UNVERIFIABLE'


def test_signed_no_entry_uses_existing_reconciler(tmp_path):
    h = RefusalHarness(tmp_path)
    request, _, _ = h.reject(old_projection=True)
    h.fail_job()
    result = settle_request(
        dispatcher=h.client, ownership=h.ownership, request_id=request['request_id']
    )
    assert result['classification'] == 'SIGNED_NO_SDK_ENTRY'
    assert h.ownership.state(h.identity.key)['native_state'] == 'idle'
    assert h.store.status(h.job_id)['state'] == 'failed'


def test_real_entry_revoke_cas_has_one_winner(tmp_path):
    h, rid = issued(tmp_path)
    command = h.execution.command(rid)
    barrier = Barrier(2)

    def raw_enter():
        return h.execution.enter_native(
            request_id=rid,
            command_sha256=command['command_sha256'],
            permit_id=command['permit_id'],
            instance_process_key=h.identity.key,
            plugin_nonce=h.identity.plugin_session_nonce,
            broker_id=h.broker_id,
            epoch=1,
            job_id=h.job_id,
            step_id=command['step_id'],
            document_generation=3,
            grant_hash='e' * 64,
        )

    def race(call, axis):
        barrier.wait()
        try:
            return call()
        except sqlite3.OperationalError as error:
            # The production DB intentionally has a zero busy timeout. A busy
            # transaction is a losing admission, not a second CAS success.
            assert error.sqlite_errorcode in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_BUSY_RECOVERY}
            return {axis: False, 'reason_code': 'SQLITE_BUSY'}

    def enter():
        return race(raw_enter, 'entered')

    def revoke():
        return race(lambda: h.execution.revoke_issued(rid, reason_code=REASON), 'revoked')

    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = pool.submit(enter), pool.submit(revoke)
        entered, revoked = one.result(), two.result()
    assert int(entered['entered']) + int(revoked['revoked']) == 1
    result = inspect_request(dispatcher=h.client, ownership=h.ownership, request_id=rid)
    assert result['classification'] in {'ENTERED_UNRESOLVED', 'ISSUED_REVOKED'}
    assert h.native_calls == []


def test_unrelated_revocation_provenance_cannot_be_adopted(tmp_path):
    h, rid = issued(tmp_path)
    h.execution.revoke_issued(rid, reason_code='OTHER')
    assert settle(h, rid)['classification'] == 'CONFLICT_OR_INVALID'
