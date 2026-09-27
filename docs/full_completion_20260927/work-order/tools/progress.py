"""Persistent unfinished work handoff; never grants product completion.

Use one supervisor-owned state directory across worktrees/sessions. A terminal product
certificate can only come from completion_guard with a protected verifier attestation.
"""
from __future__ import annotations
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import hashlib

from completion_guard import ROOT, canonical, digest, read_json, require, Rejected

STATES = {'PENDING','IN_PROGRESS','CODE_READY','VERIFIED','BLOCKED'}
EXECUTIONS = {'RUNNING','INTERRUPTED_CAPACITY','WAIT_EXTERNAL','HOLD_UNCERTAIN'}

@contextmanager
def locked(root):
    root.mkdir(parents=True,exist_ok=True)
    lock=root/'progress.lock'
    fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    try:
        os.write(fd,str(os.getpid()).encode());os.close(fd);yield
    finally:
        lock.unlink(missing_ok=True)

def atomic(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.progress-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:f.write(canonical(value));f.flush();os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)

def initial(contract,tasks):
    return {'schema_version':1,'goal_id':contract['contract_id'],'contract_sha256':digest(contract),
        'goal_status':'ACTIVE','product_ready':False,'execution_status':'RUNNING',
        'tasks':[{ 'id':t['id'],'status':'PENDING','evidence_ids':[], 'blocker':None} for t in tasks],
        'events':[],'revision':0}

def validate(state,contract,tasks):
    require(state.get('goal_id')==contract['contract_id'] and state.get('contract_sha256')==digest(contract),'GOAL_IDENTITY_CHANGED')
    require(state.get('goal_status')=='ACTIVE' and state.get('product_ready') is False,'LOCAL_STATE_CANNOT_COMPLETE')
    require(state.get('execution_status') in EXECUTIONS,'EXECUTION_STATE_INVALID')
    rows=state.get('tasks',[])
    require(len(rows)==len(tasks) and {r['id'] for r in rows}=={t['id'] for t in tasks},'TASK_DENOMINATOR_CHANGED')
    require(all(r.get('status') in STATES for r in rows),'TASK_STATE_INVALID')
    return state

def next_tasks(state,tasks):
    byid={r['id']:r for r in state['tasks']}; implementation=[]; verification=[]
    for t in tasks:
        row=byid[t['id']]
        if row['status'] in {'VERIFIED','BLOCKED'}:continue
        if not all(byid[d]['status'] in {'CODE_READY','VERIFIED'} for d in t['depends_on']):continue
        item={'id':t['id'],'title':t['title'],'instruction':t['next_action'],'status':row['status']}
        if row['status']=='CODE_READY':
            item['action_kind']='verify_existing_implementation_not_reimplement'
            verification.append(item)
        else:
            item['action_kind']='continue_implementation'
            implementation.append(item)
    # Do not repeat the first CODE_READY task while downstream work is actionable.
    return implementation if implementation else verification

def apply(state,tasks,*,task=None,status=None,evidence=(),blocker=None,execution=None,reason=None):
    require(state['goal_status']=='ACTIVE' and state['product_ready'] is False,'LOCAL_STATE_CANNOT_COMPLETE')
    if task is not None:
        require(status in STATES,'TASK_STATE_INVALID')
        found=[r for r in state['tasks'] if r['id']==task];require(len(found)==1,'UNKNOWN_TASK')
        row=found[0]
        if status in {'CODE_READY','VERIFIED'}:require(bool(evidence),'EVIDENCE_REQUIRED')
        if status=='VERIFIED':require(all(e.startswith('verified:') for e in evidence),'LOCAL_TEST_IS_NOT_VERIFIED_TASK')
        if status=='BLOCKED':require(type(blocker) is str and blocker.strip(),'BLOCKER_EVIDENCE_REQUIRED')
        row.update(status=status,evidence_ids=list(evidence),blocker=blocker)
    if execution is not None:
        require(execution in EXECUTIONS,'EXECUTION_STATE_INVALID')
        if execution!='RUNNING':require(type(reason) is str and reason.strip(),'INTERRUPTION_REASON_REQUIRED')
        state['execution_status']=execution
    state['revision']+=1
    state['events'].append({'seq':state['revision'],'at':datetime.now(timezone.utc).isoformat(),
        'task':task,'status':status,'execution':execution,'reason':reason,'previous_event_sha256':digest(state['events'][-1]) if state['events'] else None})
    # Even every task status being verified cannot self-issue release authority.
    state['goal_status']='ACTIVE';state['product_ready']=False
    return state

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--state-root',type=Path,required=True)
    p.add_argument('--expected-contract-sha256',required=True)
    sub=p.add_subparsers(dest='cmd',required=True)
    for name in ['init','status','next']:sub.add_parser(name)
    s=sub.add_parser('record');s.add_argument('--task',required=True);s.add_argument('--status',choices=sorted(STATES),required=True)
    s.add_argument('--evidence',action='append',default=[]);s.add_argument('--blocker')
    s=sub.add_parser('interrupt');s.add_argument('--execution',choices=sorted(EXECUTIONS-{'RUNNING'}),required=True);s.add_argument('--reason',required=True)
    sub.add_parser('resume')
    a=p.parse_args(argv)
    try:
        contract=read_json(ROOT/'data/ROOT_CONTRACT.json');tasks=read_json(ROOT/'data/TASKS.json')['tasks']
        require(digest(contract)==a.expected_contract_sha256,'CONTRACT_PIN_MISMATCH')
        path=a.state_root/'GOAL_PROGRESS.json'
        with locked(a.state_root):
            if a.cmd=='init':
                state=validate(read_json(path),contract,tasks) if path.exists() else initial(contract,tasks)
            else:
                state=validate(read_json(path),contract,tasks)
                if a.cmd=='record':apply(state,tasks,task=a.task,status=a.status,evidence=a.evidence,blocker=a.blocker)
                elif a.cmd=='interrupt':apply(state,tasks,execution=a.execution,reason=a.reason)
                elif a.cmd=='resume':apply(state,tasks,execution='RUNNING')
            if a.cmd not in {'status','next'}:atomic(path,state)
        out=next_tasks(state,tasks) if a.cmd=='next' else state
        print(json.dumps(out,ensure_ascii=False,indent=2));return 0
    except (OSError,ValueError,KeyError,TypeError) as e:
        print(json.dumps({'goal_status':'ACTIVE','product_ready':False,'error':str(e)},ensure_ascii=False));return 2

if __name__=='__main__':sys.exit(main())
