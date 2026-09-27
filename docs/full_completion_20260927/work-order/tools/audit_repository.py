"""Read-only baseline/authority audit. No tests, MD, install, push or repo writes."""
from __future__ import annotations
import argparse,hashlib,json,subprocess,sys
from pathlib import Path
from completion_guard import ROOT,read_json,require

def git(repo,*args):
    r=subprocess.run(['git','-C',str(repo),*args],capture_output=True,timeout=30)
    require(r.returncode==0,'GIT_READ_FAILED:'+args[0]);return r.stdout

def inspect(repo):
    c=read_json(ROOT/'data/ROOT_CONTRACT.json');baseline=c['baseline_commit']
    git(repo,'cat-file','-e',baseline+'^{commit}')
    ancestry=subprocess.run(['git','-C',str(repo),'merge-base','--is-ancestor',baseline,'HEAD'],capture_output=True,timeout=30)
    require(ancestry.returncode==0,'BASELINE_NOT_ANCESTOR_NO_RESET_ALLOWED')
    pins=[]
    for row in c['protected_git_sources']:
        raw=git(repo,'show',baseline+':'+row['path'])
        sha=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\x00'+raw).hexdigest()
        require(sha==row['blob'],'BASELINE_AUTHORITY_BLOB_MISMATCH:'+row['path'])
        p=repo/row['path'];current=p.read_bytes() if p.is_file() else None
        pins.append({'path':row['path'],'baseline_blob':sha,'working_bytes_equal':current==raw})
    dirty=git(repo,'status','--porcelain=v1').decode('utf-8','replace').splitlines()
    return {'audited_head':git(repo,'rev-parse','HEAD').decode().strip(),'baseline':baseline,
            'authority_files':pins,'dirty_paths':dirty,'read_only':True,'product_ready':False,
            'note':'authority changed=false is not a native/product pass. Preserve all user edits; do not reset.'}

def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);a=p.parse_args()
    try:print(json.dumps(inspect(a.repo),ensure_ascii=False,indent=2));return 0
    except (OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired) as e:
        print(json.dumps({'product_ready':False,'error':str(e)},ensure_ascii=False));return 2
if __name__=='__main__':sys.exit(main())
