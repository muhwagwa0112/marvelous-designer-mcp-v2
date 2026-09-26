"""Bounded two-group terminal refresh; old completed records remain authenticated history."""
import pytest
from marvd_mcp.broker import terminal_inspection as terminal
from marvd_mcp.broker.client import BrokerClient
from marvd_mcp.native_runtime import NativeBridge
from test_fixture_checkpoint_recovery import sample
from test_fixture_recovery_cancel import pending
from test_recovery_second_cancel import second
from test_fixture_final_raw_phase import final_case
from test_terminal_inspection import ready,produce,inspect,exercise_terminal_close

pytestmark=pytest.mark.parametrize('sample',[{'raw':True,'saved_alias':True}],indirect=True)


def refresh(s,ref):
    return terminal.refresh_terminal_inspection(session=s.session,client=s.h.client,ownership=s.h.ownership,
        verification_inputs=s.verification_inputs,previous_terminal_ref=ref)


def test_expired_first_group_refreshes_once_without_service_and_closes_with_both_groups(ready,monkeypatch):
    s=ready;first=produce(s);before=s.h.store.status(first['job_id'])
    actual_time=terminal.time.time
    monkeypatch.setattr(terminal.time,'time',lambda:actual_time()+61)
    with pytest.raises(ValueError,match='TERMINAL_FRESHNESS_EXPIRED'):inspect(s,first['terminal_ref'])
    monkeypatch.setattr(BrokerClient,'ensure',lambda *a,**kw:pytest.fail('service autostart forbidden'))
    monkeypatch.setattr(NativeBridge,'session',lambda *a,**kw:pytest.fail('bootstrap/session refresh forbidden'))
    second_result=refresh(s,first['terminal_ref'])
    proof=inspect(s,second_result['terminal_ref'])
    assert len(proof.history_context.job_ids)==2 and len(s.terminal_calls)==10
    assert len(proof.restoration['native_receipts'])==len(s.verification_result['native_receipts'])+10
    assert s.h.store.status(first['job_id'])==before
    with pytest.raises(ValueError):inspect(s,first['terminal_ref'])
    with pytest.raises(ValueError,match='TERMINAL_CHAIN_LIMIT_TWO'):refresh(s,second_result['terminal_ref'])
    exercise_terminal_close(s,second_result,monkeypatch)


def test_old_group_signature_drift_blocks_refresh_and_does_not_publish(ready):
    s=ready;first=produce(s)
    with s.h.database.connection() as db:
        rid=db.execute('SELECT request_id FROM commands_v4 WHERE job_id=? ORDER BY rowid LIMIT 1',(first['job_id'],)).fetchone()[0]
    s.h.mutate_receipt(rid,lambda r:r.update(signature='0'*64),resign=False)
    with pytest.raises(ValueError,match='SIGNATURE'):refresh(s,first['terminal_ref'])
    assert len(s.terminal_calls)==5


def test_refresh_failure_never_produces_close_proof(ready):
    s=ready;first=produce(s)
    s.session.call=lambda *a,**kw:(_ for _ in ()).throw(ValueError('REQUEST_UNCERTAIN'))
    with pytest.raises(ValueError,match='REQUEST_UNCERTAIN'):refresh(s,first['terminal_ref'])
    with pytest.raises(ValueError):inspect(s,first['terminal_ref'])


def test_terminal_close_attempt_cannot_be_reused(ready):
    from scripts.close_verified_restored_fixture import _consume_terminal_close_attempt
    s=ready;result=produce(s)
    _consume_terminal_close_attempt(s.h.ownership,s.h.client,result['terminal_ref'],'owned')
    with pytest.raises(ValueError,match='CLOSE_TERMINAL_ALREADY_ATTEMPTED'):
        _consume_terminal_close_attempt(s.h.ownership,s.h.client,result['terminal_ref'],'owned')
