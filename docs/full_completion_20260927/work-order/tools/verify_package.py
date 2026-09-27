"""Verify package bytes and locked requirement identity; this is NOT product acceptance."""
from pathlib import Path
import argparse,json,hashlib,sys
from completion_guard import ROOT, read_json, require, check_ref, digest

def verify(root,expected=None):
    manifest=read_json(root/'MANIFEST.json')
    if expected:require(hashlib.sha256((root/'MANIFEST.json').read_bytes()).hexdigest()==expected,'MANIFEST_PIN_MISMATCH')
    paths=[r['path'] for r in manifest['files']]
    require(len(paths)==len(set(paths)),'DUPLICATE_MANIFEST_PATH')
    observed={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc'}
    require(observed==set(paths)|{'MANIFEST.json'},'FILESET_CHANGED')
    for r in manifest['files']:check_ref(root,r)
    contract=read_json(root/'data/ROOT_CONTRACT.json')
    require(hashlib.sha256((root/'data/REQUIREMENTS_LOCK.json').read_bytes()).hexdigest()==contract['requirements_sha256'],'REQUIREMENT_LOCK_CHANGED')
    return {'package_integrity':True,'files_checked':len(paths),'contract_sha256':digest(contract),'product_ready':False}

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=ROOT);p.add_argument('--expected-manifest-sha256');a=p.parse_args()
    try:print(json.dumps(verify(a.root,a.expected_manifest_sha256),ensure_ascii=False,indent=2));return 0
    except (ValueError,OSError,KeyError,TypeError) as e:print(json.dumps({'package_integrity':False,'product_ready':False,'error':str(e)},ensure_ascii=False));return 2
if __name__=='__main__':sys.exit(main())
