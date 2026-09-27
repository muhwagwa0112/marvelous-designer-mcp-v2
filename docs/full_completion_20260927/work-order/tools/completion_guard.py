"""Deny incomplete release claims; native truth requires a protected independent verifier.

This program does not run MD or certify semantics from hashes. An independent controller
must validate raw native receipts/measurements first and MAC the exact submission.
The developer must not have access to the controller's key or writable validator.
Python 3.11+, standard library only. No repo import, network, or subprocess execution.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
ORIGINS = {'offline', 'windows_host', 'md_native', 'mcp_stdio', 'consumer', 'controller'}
AXES = {'implementation', 'offline', 'native', 'surface', 'evidence', 'installation', 'delivery'}
MAX_JSON = 32 * 1024 * 1024

class Rejected(ValueError):
    pass

def require(condition: bool, code: str) -> None:
    if not condition:
        raise Rejected(code)

def _pairs(rows):
    out = {}
    for key, value in rows:
        require(key not in out, 'DUPLICATE_JSON_KEY:' + key)
        out[key] = value
    return out

def loads(raw: bytes | str) -> Any:
    require(len(raw) <= MAX_JSON, 'JSON_TOO_LARGE')
    def invalid(value):
        raise Rejected('NONFINITE_JSON:' + value)
    return json.loads(raw, object_pairs_hook=_pairs, parse_constant=invalid)

def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False).encode('utf-8')

def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()

def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()

def read_json(path: Path):
    require(path.is_file() and not path.is_symlink(), 'JSON_FILE_REQUIRED:' + path.name)
    require(path.stat().st_size <= MAX_JSON, 'JSON_TOO_LARGE')
    return loads(path.read_bytes())

def check_ref(root: Path, ref: Any) -> Path:
    require(type(ref) is dict and set(ref) == {'path', 'sha256', 'size'}, 'BAD_FILE_REF')
    rel = ref['path']
    require(type(rel) is str and rel and '\\' not in rel and ':' not in rel,
            'NON_PORTABLE_PATH')
    parts = PurePosixPath(rel).parts
    require(not rel.startswith('/') and '..' not in parts and '.' not in parts
            and PurePosixPath(rel).as_posix() == rel, 'PATH_ESCAPE_OR_ALIAS')
    require(type(ref['sha256']) is str and HEX64.fullmatch(ref['sha256']) is not None,
            'BAD_FILE_DIGEST')
    require(type(ref['size']) is int and ref['size'] >= 0, 'BAD_FILE_SIZE')
    base = root.resolve()
    target = base
    for part in parts:
        target = target / part
        require(not target.is_symlink(), 'SYMLINK_FORBIDDEN')
        # Reject Windows junction/reparse components when available.
        if target.exists():
            flags = getattr(target.lstat(), 'st_file_attributes', 0)
            require(not flags & 0x400, 'REPARSE_POINT_FORBIDDEN')
    require(target.resolve().is_relative_to(base), 'PATH_ESCAPE')
    require(target.is_file(), 'EVIDENCE_FILE_MISSING:' + rel)
    require(target.stat().st_size == ref['size'], 'EVIDENCE_SIZE_MISMATCH:' + rel)
    require(file_sha(target) == ref['sha256'], 'EVIDENCE_HASH_MISMATCH:' + rel)
    return target

def index(rows: Any, *, label: str) -> dict[str, dict]:
    require(type(rows) is list, 'LIST_REQUIRED:' + label)
    out = {}
    for row in rows:
        require(type(row) is dict and type(row.get('id')) is str and row['id'],
                'BAD_ROW:' + label)
        require(row['id'] not in out, 'DUPLICATE_ID:' + label + ':' + row['id'])
        out[row['id']] = row
    return out

def fixed_scope(contract: dict, requirement_lock: dict, controller_scope: dict) -> dict:
    require(type(controller_scope) is dict, 'CONTROLLER_SCOPE_REQUIRED')
    require(controller_scope.get('contract_id') == contract['contract_id'], 'SCOPE_CONTRACT_MISMATCH')
    require(controller_scope.get('baseline_commit') == contract['baseline_commit'], 'SCOPE_BASELINE_MISMATCH')
    require(controller_scope.get('scope_frozen_before_execution') is True, 'SCOPE_NOT_PREFROZEN')
    for field in ('verifier_code_sha256','lock_relevant_source_sha256'):
        require(type(controller_scope.get(field)) is str and HEX64.fullmatch(controller_scope[field]), 'SCOPE_DIGEST_REQUIRED:' + field)
    base = index(requirement_lock['required'], label='contract requirements')
    extra = index(controller_scope.get('additive_requirements', []), label='added requirements')
    require(not base.keys() & extra.keys(), 'SCOPE_OVERRIDE_FORBIDDEN')
    for r in extra.values():
        require(r.get('mandatory') is True and r.get('allowed_origins')
                and set(r['allowed_origins']) <= ORIGINS and r.get('required_roles'),
                'INVALID_ADDITIVE_REQUIREMENT')
    return {**base, **extra}

def evaluate_submission(sub: dict, contract: dict, requirement_lock: dict,
                        scope: dict, root: Path) -> dict:
    """Structural/evidence closure gate, NOT native-semantic certification."""
    require(type(sub) is dict and sub.get('schema_version') == 1, 'SCHEMA_REQUIRED')
    require(type(sub['schema_version']) is int, 'SCHEMA_BOOL_INVALID')
    require(sub.get('contract_id') == contract['contract_id'], 'CONTRACT_ID_MISMATCH')
    require(sub.get('contract_sha256') == digest(contract), 'CONTRACT_HASH_MISMATCH')
    require(sub.get('controller_scope_sha256') == digest(scope), 'SCOPE_HASH_MISMATCH')
    # A submission is a candidate claim, never a self-issued terminal certificate.
    require('product_ready' not in sub and 'goal_complete' not in sub and 'approval' not in sub,
            'SELF_APPROVAL_FIELD_FORBIDDEN')
    candidate = sub.get('candidate')
    require(type(candidate) is dict, 'CANDIDATE_REQUIRED')
    fields = {'source_commit', 'source_tree_sha256', 'execution_inputs_sha256', 'runtime_sha256',
              'wheel_sha256', 'plugin_sha256', 'lockfile_sha256'}
    require(set(candidate) == fields, 'CANDIDATE_FIELDS_INVALID')
    require(type(candidate['source_commit']) is str and HEX40.fullmatch(candidate['source_commit']),
            'SOURCE_COMMIT_INVALID')
    for k in fields - {'source_commit'}:
        require(type(candidate[k]) is str and HEX64.fullmatch(candidate[k]), 'CANDIDATE_DIGEST_INVALID:' + k)
    cid = digest(candidate)
    require(sub.get('candidate_id') == cid, 'CANDIDATE_ID_MISMATCH')
    expected = fixed_scope(contract, requirement_lock, scope)
    results = index(sub.get('requirements'), label='requirement results')
    require(set(results) == set(expected), 'REQUIREMENT_SET_MISMATCH')
    evidence = index(sub.get('evidence'), label='evidence')
    require(bool(evidence), 'EVIDENCE_EMPTY')
    file_records = []
    for eid, ev in evidence.items():
        require(ev.get('origin') in ORIGINS, 'EVIDENCE_ORIGIN_INVALID:' + eid)
        require(ev.get('candidate_id') == cid, 'STALE_CANDIDATE_EVIDENCE:' + eid)
        require(type(ev.get('executed')) is bool and ev['executed'] is True, 'NOT_EXECUTED:' + eid)
        require(ev.get('status') == 'PASS', 'NONPASS_EVIDENCE:' + eid)
        require(type(ev.get('requirements')) is list and ev['requirements']
                and len(set(ev['requirements'])) == len(ev['requirements'])
                and set(ev['requirements']) <= set(expected), 'EVIDENCE_REQUIREMENT_SCOPE:' + eid)
        require(type(ev.get('roles')) is list and ev['roles'] and all(type(x) is str and x for x in ev['roles']),
                'EVIDENCE_ROLES_REQUIRED:' + eid)
        refs = ev.get('files')
        require(type(refs) is list and refs, 'RAW_EVIDENCE_FILES_REQUIRED:' + eid)
        for ref in refs:
            check_ref(root, ref)
            file_records.append({'evidence_id': eid, **ref})
        require(type(ev.get('run_id')) is str and ev['run_id'], 'RUN_ID_REQUIRED:' + eid)
        if ev['origin'] in {'md_native', 'mcp_stdio', 'consumer', 'windows_host'}:
            require(ev.get('execution_environment') == 'real_host', 'SYNTHETIC_HOST_FORBIDDEN:' + eid)
        if ev['origin'] == 'md_native':
            require(type(ev.get('request_ids')) is list and ev['request_ids']
                    and len(set(ev['request_ids'])) == len(ev['request_ids']), 'NATIVE_REQUESTS_REQUIRED:' + eid)
            require(type(ev.get('native_signature_check_ref')) is str
                    and ev['native_signature_check_ref'] in [r['path'] for r in refs],
                    'NATIVE_SIGNATURE_VALIDATION_MISSING:' + eid)
        if ev['origin'] == 'consumer':
            require(ev.get('artifact_origin') == 'md_export' and ev.get('producer_evidence_id') in evidence,
                    'SYNTHETIC_EXPORT_FORBIDDEN:' + eid)
            producer = evidence[ev['producer_evidence_id']]
            require(producer.get('origin') == 'md_native', 'NATIVE_EXPORT_PRODUCER_REQUIRED:' + eid)
    for rid, rule in expected.items():
        row = results[rid]
        require(row.get('status') == 'PASS', 'REQUIRED_NOT_PASS:' + rid)
        require(row.get('mandatory') is True, 'REQUIRED_FLAG_DOWNGRADE:' + rid)
        ids = row.get('evidence_ids')
        require(type(ids) is list and ids and len(set(ids)) == len(ids), 'REQUIREMENT_EVIDENCE_REQUIRED:' + rid)
        roles = set()
        for eid in ids:
            require(eid in evidence, 'UNKNOWN_EVIDENCE:' + str(eid))
            ev = evidence[eid]
            require(rid in ev['requirements'], 'UNRELATED_EVIDENCE:' + rid)
            require(ev['origin'] in rule['allowed_origins'], 'WRONG_EVIDENCE_LEVEL:' + rid)
            roles.update(ev['roles'])
        require(set(rule['required_roles']) <= roles, 'MISSING_EVIDENCE_ROLE:' + rid)
    axes = sub.get('axes')
    require(type(axes) is dict and set(axes) == AXES
            and all(type(v) is bool and v is True for v in axes.values()), 'AXIS_INCOMPLETE_OR_TRUTHY')
    for key in ['unresolved_candidate_requests', 'unresolved_required_defects', 'required_not_run',
                'omitted_requirements', 'waivers', 'unresolved_controller_violations']:
        require(type(sub.get(key)) is list and sub[key] == [], 'OPEN_OBLIGATION:' + key)
    coverage = sub.get('coverage')
    require(type(coverage) is dict, 'COVERAGE_REQUIRED')
    for key, baseline in [('tools', requirement_lock['baseline_tools']),
                          ('profiles', requirement_lock['baseline_profiles']),
                          ('domains', requirement_lock['baseline_required_domains'])]:
        values = coverage.get(key)
        require(type(values) is list and len(values) == len(set(values)) and set(baseline) <= set(values),
                'COVERAGE_DENOMINATOR_SHRINK:' + key)
        require(set(values) == set(scope.get(key, [])), 'COVERAGE_NOT_CONTROLLER_SCOPE:' + key)
    suite = sub.get('suite')
    require(type(suite) is dict and type(suite.get('returncode')) is int and suite['returncode'] == 0,
            'FULL_SUITE_FAILED_OR_NOT_RUN')
    selected = suite.get('selected_nodeids')
    require(type(selected) is list and selected and len(set(selected)) == len(selected), 'SUITE_SELECTION_INVALID')
    require(set(selected) == set(scope.get('suite_nodeids', [])), 'SUITE_SELECTION_CHANGED')
    outcomes = suite.get('outcomes')
    require(type(outcomes) is dict and set(outcomes) == set(selected), 'SUITE_OUTCOMES_INCOMPLETE')
    skip_map = scope.get('preapproved_native_skip_map', {})
    for node, state in outcomes.items():
        if state == 'passed':
            continue
        require(state == 'skipped' and node in skip_map, 'SUITE_NONPASS:' + node)
        replacements = skip_map[node]
        require(type(replacements) is list and replacements, 'SKIP_REPLACEMENT_MISSING')
        for rid in replacements:
            require(rid in results and any(evidence[eid]['origin'] == 'md_native'
                    for eid in results[rid]['evidence_ids']), 'SKIP_WITHOUT_NATIVE_REPLACEMENT')
    for k in ['collection', 'junit', 'execution_receipt']:
        check_ref(root, suite.get(k))
    stress = sub.get('lock_stress')
    require(type(stress) is dict and type(stress.get('sample_indices')) is list
            and all(type(i) is int for i in stress['sample_indices']) and stress.get('sample_indices') == list(range(100))
            and type(stress.get('passed')) is int and stress['passed'] == 100
            and type(stress.get('failed')) is int and stress['failed'] == 0
            and stress.get('discarded') == [] and stress.get('relevant_source_sha256') == scope.get('lock_relevant_source_sha256'),
            'LOCK_STRESS_INCOMPLETE_OR_CHERRY_PICKED')
    check_ref(root, stress.get('receipt'))
    transport = sub.get('transport')
    require(type(transport) is dict and type(transport.get('sample_indices')) is list
            and all(type(i) is int for i in transport['sample_indices']) and transport.get('sample_indices') == list(range(30))
            and type(transport.get('passed')) is int and transport['passed'] == 30
            and type(transport.get('failed')) is int and transport['failed'] == 0
            and transport.get('discarded') == [] and transport.get('candidate_id') == cid,
            'TRANSPORT_CAMPAIGN_INCOMPLETE')
    check_ref(root, transport.get('receipt'))
    controls = sub.get('scope_changes')
    require(type(controls) is dict and set(controls) == {'main', 'default', 'user_documents', 'remote_push'}
            and all(v is False for v in controls.values()), 'UNAUTHORIZED_EXTERNAL_CHANGE')
    artifacts = sub.get('release_artifacts')
    require(type(artifacts) is dict and {'wheel','plugin_bundle','patch','candidate_zip','install_runbook','rollback_runbook'} <= set(artifacts),
            'FINAL_ARTIFACTS_INCOMPLETE')
    for k, ref in artifacts.items():
        check_ref(root, ref)
        require(ref['size'] > 0, 'EMPTY_RELEASE_ARTIFACT')
        require(not ref['path'].lower().endswith('.checkpoint.zip'), 'CHECKPOINT_NOT_RELEASE')
    require(artifacts['wheel']['sha256'] == candidate['wheel_sha256']
            and artifacts['plugin_bundle']['sha256'] == candidate['plugin_sha256'], 'DELIVERED_BINARY_MISMATCH')
    return {'structural_state':'ELIGIBLE_FOR_INDEPENDENT_VERIFICATION', 'product_ready':False,
            'candidate_id':cid, 'requirement_ids':sorted(expected),
            'submission_sha256':digest(sub), 'evidence_manifest_sha256':digest(sorted(file_records,key=lambda r:(r['evidence_id'],r['path'])))}

def verify_attestation(att: dict, *, result: dict, contract: dict, scope: dict,
                       nonce: str, key: bytes, now: float) -> None:
    require(type(att) is dict and set(att) == {'payload','mac'}, 'ATTESTATION_INVALID')
    require(type(key) is bytes and len(key) >= 32, 'CONTROLLER_KEY_REQUIRED')
    require(type(nonce) is str and len(nonce) >= 32, 'CONTROLLER_NONCE_REQUIRED')
    p = att['payload']
    require(type(p) is dict and type(att['mac']) is str and HEX64.fullmatch(att['mac']), 'ATTESTATION_INVALID')
    calculated = hmac.new(key, canonical(p), hashlib.sha256).hexdigest()
    require(hmac.compare_digest(calculated, att['mac']), 'ATTESTATION_MAC_INVALID')
    checks = {'purpose':'verified-full-product-release','verdict':'PASS', 'contract_id':contract['contract_id'],
              'contract_sha256':digest(contract),'controller_scope_sha256':digest(scope),
              'candidate_id':result['candidate_id'],'submission_sha256':result['submission_sha256'],
              'evidence_manifest_sha256':result['evidence_manifest_sha256'],'nonce':nonce,
              'validation_mode':'raw-native-signatures-and-semantic-measurements',
              'verifier_code_sha256':scope.get('verifier_code_sha256')}
    require(type(checks['verifier_code_sha256']) is str and HEX64.fullmatch(checks['verifier_code_sha256']),
            'PINNED_VERIFIER_REQUIRED')
    for k,v in checks.items():require(p.get(k) == v, 'ATTESTATION_SCOPE:' + k)
    require(p.get('verified_requirement_ids') == result['requirement_ids'], 'ATTESTED_SCOPE_INCOMPLETE')
    issued, expiry = p.get('issued_at'), p.get('expires_at')
    require(type(issued) in {int,float} and type(expiry) in {int,float}
            and math.isfinite(issued) and math.isfinite(expiry)
            and issued <= now <= expiry and 0 < expiry-issued <= contract['approval_policy']['max_attestation_lifetime_seconds'],
            'ATTESTATION_EXPIRED_OR_INVALID_TIME')
    require(p.get('independent_verifier') is True and p.get('self_issued') is False,
            'SELF_ATTESTATION_FORBIDDEN')

def gate(sub, contract, requirements, scope, root, *, attestation=None, nonce=None, key=None, now=None):
    result = evaluate_submission(sub, contract, requirements, scope, root)
    if attestation is None:
        return result
    verify_attestation(attestation, result=result, contract=contract, scope=scope,
                       nonce=nonce, key=key, now=time.time() if now is None else now)
    return {**result, 'goal_status':'COMPLETE', 'product_ready':True,
            'attestation_sha256':digest(attestation), 'basis':'independently_verified_all_required'}

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--submission',type=Path,required=True)
    parser.add_argument('--evidence-root',type=Path,required=True)
    parser.add_argument('--controller-scope',type=Path,required=True)
    parser.add_argument('--expected-contract-sha256',required=True)
    parser.add_argument('--expected-scope-sha256',required=True)
    parser.add_argument('--attestation',type=Path)
    parser.add_argument('--controller-key-file',type=Path)
    parser.add_argument('--controller-nonce')
    a=parser.parse_args(argv)
    try:
        contract=read_json(ROOT/'data/ROOT_CONTRACT.json')
        reqpath=ROOT/'data/REQUIREMENTS_LOCK.json'
        require(file_sha(reqpath)==contract['requirements_sha256'],'REQUIREMENTS_LOCK_TAMPERED')
        require(digest(contract)==a.expected_contract_sha256,'CONTRACT_NOT_TRUSTED_PIN')
        scope=read_json(a.controller_scope)
        require(digest(scope)==a.expected_scope_sha256,'CONTROLLER_SCOPE_NOT_TRUSTED_PIN')
        result=gate(read_json(a.submission),contract,read_json(reqpath),scope,a.evidence_root,
            attestation=read_json(a.attestation) if a.attestation else None,
            nonce=a.controller_nonce,key=a.controller_key_file.read_bytes() if a.controller_key_file else None)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if result['product_ready'] is True else 3
    except (Rejected,KeyError,TypeError,ValueError,OSError) as e:
        print(json.dumps({'goal_status':'ACTIVE','product_ready':False,'gate':'REJECTED',
                          'reason':str(e),'error_type':type(e).__name__},ensure_ascii=False))
        return 2

if __name__=='__main__':sys.exit(main())
