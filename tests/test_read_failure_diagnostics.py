"""Actual read-error projection into persisted plans/jobs; no native/UI actions."""
import json
from types import SimpleNamespace, MethodType
from uuid import uuid4

import pytest

from test_broker_plan_job import wired, plan_job
from marvd_mcp.native_runtime import NativeSession
from marvd_mcp.broker import JobStore
from marvd_mcp.broker.worker import JobWorker, classify_job_result, read_failure_reason
from marvd_mcp.workflows.runner import WorkflowRunner
from marvd_mcp.shared.codec import NativeCodec
from marvd_mcp.read_failure_diagnostics import read_failure_diagnostic, failure_fields, worker_reply


def failed_result(request_id):
    return {'request_id':request_id,'reason_code':'REQUEST_UNCERTAIN','api_outcome':'unknown',
        'transport_state':'uncertain','effect_state':'unknown','postcondition_state':'unavailable',
        'result':{'secret':'PAYLOAD-SECRET'},'raw_config':'CONFIG-SECRET'}


def wake(request_id):
    return {'request_id':request_id,'attempts':2,'reason_code':'UI_WORKER_TIMEOUT','trigger_attempted':True,
        'window_evidence':{'title':'PRIVATE-TITLE'},'ui_worker_diagnostic':{
            'stages':['dependency_import','menu_roots'],
            'frames':[{'file':'C:/private-account/ui_worker.py','line':128,'function':'roots'}],
            'raw_stderr':'SECRET-STDERR','locals':{'token':'TOKEN-SECRET'}}}


def install_read(backend):
    request_id=str(uuid4())
    backend.wake_evidence=wake(request_id)
    backend.operation=NativeSession.operation
    backend.call=lambda operation:failed_result(request_id)
    backend.read=MethodType(NativeSession.read,backend)
    return request_id


def test_read_reason_type_and_unknown_classification_unchanged():
    session=SimpleNamespace(); request_id=install_read(session)
    with pytest.raises(ValueError) as caught: session.read('list_fabrics')
    error=caught.value
    assert type(error) is ValueError and str(error)=='REQUEST_UNCERTAIN'
    assert read_failure_reason(error)==read_failure_reason(ValueError('REQUEST_UNCERTAIN'))
    assert classify_job_result(None,exception=error,mutation=True)==classify_job_result(
        None,exception=ValueError('REQUEST_UNCERTAIN'),mutation=True)
    diagnostic=failure_fields(error)['host_failure_diagnostic']
    assert diagnostic['request_id']==request_id and diagnostic['sdk_entry']=='unknown'
    assert diagnostic['wake']['reason_code']=='UI_WORKER_TIMEOUT'
    assert diagnostic['wake']['ui_worker_diagnostic']['frames']==[{'file':'ui_worker.py','line':128,'function':'roots'}]
    assert not diagnostic['authoritative']


def test_direct_native_return_failure_keeps_original_request_and_wake():
    from marvd_mcp.fabric_checkpoint import returned
    request_id = str(uuid4())
    result = {**failed_result(request_id), 'transport_meta': {'wake': wake(request_id)}}
    with pytest.raises(ValueError, match='FABRIC_CHECKPOINT_NATIVE_OUTCOME_UNSETTLED') as caught:
        returned(result)
    diagnostic = failure_fields(caught.value)['host_failure_diagnostic']
    assert diagnostic['request_id'] == request_id
    assert diagnostic['wake']['reason_code'] == 'UI_WORKER_TIMEOUT'
    assert diagnostic['reported_result_axes']['effect_state'] == 'unknown'
    assert 'PAYLOAD-SECRET' not in json.dumps(diagnostic)


def test_partial_plan_persists_read_diagnostic_into_job_after_session_closes(tmp_path,wired,grant_mutation):
    backend,bridge,runtime=wired
    request_id=install_read(backend)
    backend.inspect_fabric=lambda ref:backend.read('list_fabrics')
    store=JobStore(tmp_path/'broker')
    job=store.submit('domain.plan',grant_mutation(store,plan_job()['request']))
    result=JobWorker(store).run_once()
    assert result['state']=='failed' and result['result']['effect_state']=='partial'
    assert result['result']['reason_code']=='REQUEST_UNCERTAIN'
    assert len(result['result']['completed_steps'])==1 and backend.state['patterns'][0]['name']=='Bodice'
    assert runtime.closed
    backend.wake_evidence=None
    persisted=store.status(job['job_id'])['result']
    assert persisted['host_failure_diagnostic']['request_id']==request_id
    plan=WorkflowRunner(backend,bridge.root/'plans',bridge.secret).get(persisted['plan_id'])
    assert plan['host_failure_diagnostic']==persisted['host_failure_diagnostic']
    assert plan['reason_code']=='REQUEST_UNCERTAIN' and plan['status']=='failed'


def test_read_batch_persists_unknown_without_extra_calls(tmp_path,wired):
    backend,_,runtime=wired; request_id=install_read(backend)
    store=JobStore(tmp_path/'broker')
    job=store.submit('domain.read',{'deployment':'D:/fixture/deployment.json','pid':1,
        'workflows':['list_fabrics','list_patterns']})
    settled=JobWorker(store).run_once()
    assert settled['state']=='unknown'
    result=store.status(job['job_id'])['result']
    assert result['reason_code']=='READ_STOPPED_AFTER_TRANSPORT_FAILURE' and result['calls']==1
    assert result['field_errors']['list_fabrics']['host_failure_diagnostic']['request_id']==request_id
    assert runtime.closed


def test_uncaught_read_exception_persists_worker_diagnostic(tmp_path):
    session=SimpleNamespace(); request_id=install_read(session)
    store=JobStore(tmp_path/'broker'); job=store.submit('domain.read',{})
    settled=JobWorker(store,runner=lambda job:session.read('list_fabrics')).run_once()
    assert settled['state']=='unknown' and settled['result']['error']=='ValueError'
    assert settled['result']['error_message']=='REQUEST_UNCERTAIN'
    assert store.status(job['job_id'])['result']['host_failure_diagnostic']['request_id']==request_id


def test_redaction_bounding_and_stale_request_refusal():
    request_id=str(uuid4()); source=wake(request_id)
    source['worker_replies']=[{**source,'attempt':999,'ui_worker_diagnostic':{
        'frames':source['ui_worker_diagnostic']['frames']*10000,'stages':['menu_roots']*10000,
        'config':'SECRET-CONFIG'}}]*10000
    diagnostic=read_failure_diagnostic(failed_result(request_id),source)
    raw=json.dumps(diagnostic)
    assert len(raw)<256000 and len(diagnostic['wake']['worker_replies'])==16
    assert all(len(r['ui_worker_diagnostic']['frames'])<=32 for r in diagnostic['wake']['worker_replies'])
    assert not any(s in raw for s in ['SECRET','private-account','PRIVATE-TITLE','PAYLOAD','CONFIG'])
    assert 'wake' not in read_failure_diagnostic(failed_result(str(uuid4())),source)


def test_success_and_diagnostic_failure_do_not_change_read_behavior(monkeypatch):
    value={'ok':[1,2]}
    session=SimpleNamespace(call=lambda op:{'api_outcome':'success','result':NativeCodec().encode(value)},
        operation=NativeSession.operation)
    assert NativeSession.read(session,'list_fabrics')==value
    assert not hasattr(session,'host_failure_diagnostic')
    install_read(session)
    def broken(*args): raise RuntimeError('diagnostic broken')
    monkeypatch.setattr('marvd_mcp.read_failure_diagnostics.attach_read_failure',broken)
    with pytest.raises(ValueError,match='^REQUEST_UNCERTAIN$'): session.read('list_fabrics')
    assert failure_fields(ValueError('plain'))=={}


def test_v4_trigger_retains_sanitized_worker_reply_without_retry_change(monkeypatch):
    request_id=str(uuid4()); reply=wake(request_id)
    monkeypatch.setattr('marvd_mcp.shared.bootstrap.retire_expired_bootstrap_intent',lambda *a,**k:None)
    calls=[]
    ui=SimpleNamespace(timeout=None,invoke_dispatcher=lambda rid:calls.append(rid) or reply)
    session=SimpleNamespace(bridge=SimpleNamespace(deployment={'sidecar_path':'unused'},secret=b'test'),
        instance=SimpleNamespace(pid=1),ui=ui,wake_evidence=None)
    NativeSession._v4_trigger(session,request_id,8)
    assert calls==[request_id] and session.wake_evidence['attempts']==1
    assert session.wake_evidence['worker_replies'][0]['reason_code']=='UI_WORKER_TIMEOUT'
    assert session.wake_evidence['worker_replies'][0]['ui_worker_diagnostic']['stack_observed']


def test_v4_trigger_redelivers_once_when_the_click_delivered_no_entry_input(monkeypatch):
    """A click that opened no menu cannot have triggered the entry: it is re-delivered once."""
    request_id=str(uuid4())
    monkeypatch.setattr('marvd_mcp.shared.bootstrap.retire_expired_bootstrap_intent',lambda *a,**k:None)
    sleeps=[]
    replies=[{'request_id':request_id,'reason_code':'UI_TARGET_NOT_FOUND','trigger_attempted':False,
              'ui_worker_diagnostic':{'stages':['plugin_menu_input','menu_popup_absent']}},
             {'request_id':request_id,'reason_code':None,'trigger_attempted':True}]
    calls=[]
    ui=SimpleNamespace(timeout=None,
        invoke_dispatcher=lambda rid:calls.append(rid) or replies[min(len(calls)-1,len(replies)-1)])
    session=SimpleNamespace(bridge=SimpleNamespace(deployment={'sidecar_path':'unused'},secret=b'test'),
        instance=SimpleNamespace(pid=1),ui=ui,wake_evidence=None)
    monkeypatch.setattr('marvd_mcp.native_runtime.time.sleep',lambda delay:sleeps.append(delay))
    NativeSession._v4_trigger(session,request_id,8)
    assert calls==[request_id,request_id] and session.wake_evidence['attempts']==2
    assert sleeps==[0.75]
    assert session.wake_evidence['reason_code'] is None
    assert session.wake_evidence['worker_replies'][0]['reason_code']=='UI_TARGET_NOT_FOUND'
