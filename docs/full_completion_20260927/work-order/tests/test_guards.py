"""Synthetic helper-unit tests ONLY. These are not MD/product acceptance evidence."""
from __future__ import annotations
import copy, hashlib, hmac, json, os
from pathlib import Path
import sys, tempfile, unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import completion_guard as g
import progress as p

TEST_KEY=b'helper-test-only-never-valid-for-product-key-000000'
NOW=1800000000.0
NONCE='synthetic-test-only-nonce-not-production-00001'

class Fixture:
    def __init__(self,root):
        self.root=Path(root)
        self.contract={'contract_id':'TEST-NOT-A-PRODUCT','baseline_commit':'a'*40,
                       'approval_policy':{'max_attestation_lifetime_seconds':900}}
        self.lock={'required':[{'id':'R1','mandatory':True,'allowed_origins':['md_native'],'required_roles':['case_assertion']}],
                   'baseline_tools':['tool1'],'baseline_profiles':['profile1'],'baseline_required_domains':['domain1']}
        self.scope={'contract_id':self.contract['contract_id'],'baseline_commit':'a'*40,'scope_frozen_before_execution':True,
                    'additive_requirements':[],'tools':['tool1'],'profiles':['profile1'],'domains':['domain1'],
                    'suite_nodeids':['test_original.py::test_x'],'preapproved_native_skip_map':{},
                    'verifier_code_sha256':'3'*64,'lock_relevant_source_sha256':'4'*64}
        ref=self.file('receipt.json',b'{"synthetic_test_data":true}')
        wheel=self.file('candidate.whl',b'test-wheel-not-real')
        plugin=self.file('plugin.zip',b'test-bundle-not-real')
        candidate={'source_commit':'a'*40,'source_tree_sha256':'1'*64,'execution_inputs_sha256':'2'*64,
                   'runtime_sha256':'5'*64,'wheel_sha256':wheel['sha256'],'plugin_sha256':plugin['sha256'],'lockfile_sha256':'6'*64}
        cid=g.digest(candidate)
        self.sub={'schema_version':1,'contract_id':self.contract['contract_id'],'contract_sha256':g.digest(self.contract),
                  'controller_scope_sha256':g.digest(self.scope),'candidate':candidate,'candidate_id':cid,
                  'requirements':[{'id':'R1','mandatory':True,'status':'PASS','evidence_ids':['e1']}],
                  'evidence':[{'id':'e1','origin':'md_native','candidate_id':cid,'executed':True,'status':'PASS',
                    'requirements':['R1'],'roles':['case_assertion'],'files':[ref],'run_id':'synthetic-test',
                    'execution_environment':'real_host','request_ids':['test-request1'],'native_signature_check_ref':'receipt.json'}],
                  'axes':{k:True for k in g.AXES},'unresolved_candidate_requests':[],'unresolved_required_defects':[],
                  'required_not_run':[],'omitted_requirements':[],'waivers':[],'unresolved_controller_violations':[],
                  'coverage':{'tools':['tool1'],'profiles':['profile1'],'domains':['domain1']},
                  'suite':{'returncode':0,'selected_nodeids':['test_original.py::test_x'],
                    'outcomes':{'test_original.py::test_x':'passed'},'collection':ref,'junit':ref,'execution_receipt':ref},
                  'lock_stress':{'sample_indices':list(range(100)),'passed':100,'failed':0,'discarded':[],
                    'relevant_source_sha256':'4'*64,'receipt':ref},
                  'transport':{'sample_indices':list(range(30)),'passed':30,'failed':0,'discarded':[],'candidate_id':cid,'receipt':ref},
                  'scope_changes':{'main':False,'default':False,'user_documents':False,'remote_push':False},
                  'release_artifacts':{'wheel':wheel,'plugin_bundle':plugin,'patch':ref,'candidate_zip':ref,
                                       'install_runbook':ref,'rollback_runbook':ref}}
    def file(self,name,raw):
        target=self.root/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
        return {'path':name,'sha256':hashlib.sha256(raw).hexdigest(),'size':len(raw)}
    def evaluate(self,sub=None):
        return g.evaluate_submission(self.sub if sub is None else sub,self.contract,self.lock,self.scope,self.root)
    def attest(self,result=None):
        r=result or self.evaluate()
        payload={'purpose':'verified-full-product-release','verdict':'PASS','contract_id':self.contract['contract_id'],
                 'contract_sha256':g.digest(self.contract),'controller_scope_sha256':g.digest(self.scope),
                 'candidate_id':r['candidate_id'],'submission_sha256':r['submission_sha256'],
                 'evidence_manifest_sha256':r['evidence_manifest_sha256'],'nonce':NONCE,
                 'validation_mode':'raw-native-signatures-and-semantic-measurements',
                 'verifier_code_sha256':self.scope['verifier_code_sha256'],'verified_requirement_ids':r['requirement_ids'],
                 'issued_at':NOW-10,'expires_at':NOW+100,'independent_verifier':True,'self_issued':False}
        return {'payload':payload,'mac':hmac.new(TEST_KEY,g.canonical(payload),hashlib.sha256).hexdigest()}

class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.f=Fixture(self.tmp.name)
    def bad(self,fn):
        value=copy.deepcopy(self.f.sub);fn(value)
        with self.assertRaises((g.Rejected,TypeError,KeyError,ValueError)):self.f.evaluate(value)
    def test_structure_is_never_product_approval(self):
        r=self.f.evaluate();self.assertFalse(r['product_ready']);self.assertNotIn('goal_status',r)
    def test_no_attestation_keeps_product_false(self):
        r=g.gate(self.f.sub,self.f.contract,self.f.lock,self.f.scope,self.f.root)
        self.assertFalse(r['product_ready'])
    def test_synthetic_attestation_positive_only_under_synthetic_test_key(self):
        r=g.gate(self.f.sub,self.f.contract,self.f.lock,self.f.scope,self.f.root,attestation=self.f.attest(),nonce=NONCE,key=TEST_KEY,now=NOW)
        self.assertEqual(r['goal_status'],'COMPLETE');self.assertTrue(r['product_ready'])
    def test_unknown_key_rejected(self):
        with self.assertRaises(g.Rejected):g.verify_attestation(self.f.attest(),result=self.f.evaluate(),contract=self.f.contract,scope=self.f.scope,nonce=NONCE,key=b'x'*32,now=NOW)
    def test_self_approval_field_rejected(self):self.bad(lambda s:s.update(product_ready=True))
    def test_truthy_axes_rejected(self):self.bad(lambda s:s['axes'].update(native='true'))
    def test_integer_axes_rejected(self):self.bad(lambda s:s['axes'].update(native=1))
    def test_executed_string_rejected(self):self.bad(lambda s:s['evidence'][0].update(executed='false'))
    def test_executed_false_rejected(self):self.bad(lambda s:s['evidence'][0].update(executed=False))
    def test_required_false_rejected(self):self.bad(lambda s:s['requirements'][0].update(mandatory=False))
    def test_required_one_rejected(self):self.bad(lambda s:s['requirements'][0].update(mandatory=1))
    def test_missing_requirement_rejected(self):self.bad(lambda s:s.update(requirements=[]))
    def test_duplicate_requirement_rejected(self):self.bad(lambda s:s['requirements'].append(copy.deepcopy(s['requirements'][0])))
    def test_required_not_run_rejected(self):self.bad(lambda s:s['requirements'][0].update(status='NOT_RUN'))
    def test_required_blocked_rejected(self):self.bad(lambda s:s['requirements'][0].update(status='BLOCKED'))
    def test_required_waived_rejected(self):self.bad(lambda s:s['requirements'][0].update(status='WAIVED'))
    def test_required_xfail_rejected(self):self.bad(lambda s:s['requirements'][0].update(status='XFAIL'))
    def test_duplicate_evidence_rejected(self):self.bad(lambda s:s['evidence'].append(copy.deepcopy(s['evidence'][0])))
    def test_unrelated_evidence_rejected(self):self.bad(lambda s:s['evidence'][0].update(requirements=['unrelated']))
    def test_wrong_role_rejected(self):self.bad(lambda s:s['evidence'][0].update(roles=['file_exists']))
    def test_offline_for_native_rejected(self):self.bad(lambda s:s['evidence'][0].update(origin='offline'))
    def test_synthetic_host_rejected(self):self.bad(lambda s:s['evidence'][0].update(execution_environment='scripted'))
    def test_no_native_signature_rejected(self):self.bad(lambda s:s['evidence'][0].update(native_signature_check_ref=None))
    def test_duplicate_native_ids_rejected(self):self.bad(lambda s:s['evidence'][0].update(request_ids=['a','a']))
    def test_stale_candidate_rejected(self):self.bad(lambda s:s['evidence'][0].update(candidate_id='9'*64))
    def test_raw_evidence_missing_rejected(self):
        (self.f.root/'receipt.json').unlink()
        with self.assertRaises(g.Rejected):self.f.evaluate()
    def test_raw_evidence_tamper_rejected(self):
        (self.f.root/'receipt.json').write_bytes(b'changed')
        with self.assertRaises(g.Rejected):self.f.evaluate()
    def test_path_escape_rejected(self):self.bad(lambda s:s['evidence'][0]['files'][0].update(path='../receipt.json'))
    def test_absolute_path_rejected(self):self.bad(lambda s:s['evidence'][0]['files'][0].update(path='/tmp/receipt.json'))
    def test_windows_path_rejected(self):self.bad(lambda s:s['evidence'][0]['files'][0].update(path='C:/receipt.json'))
    def test_symlink_rejected(self):
        link=self.f.root/'alias';link.symlink_to(self.f.root/'receipt.json')
        ref=dict(self.f.sub['evidence'][0]['files'][0],path='alias')
        with self.assertRaises(g.Rejected):g.check_ref(self.f.root,ref)
    def test_size_boolean_rejected(self):self.bad(lambda s:s['evidence'][0]['files'][0].update(size=True))
    def test_open_mutation_rejected(self):self.bad(lambda s:s.update(unresolved_candidate_requests=['original-unknown']))
    def test_open_required_defect_rejected(self):self.bad(lambda s:s.update(unresolved_required_defects=['RH-02']))
    def test_waiver_list_rejected(self):self.bad(lambda s:s.update(waivers=['no-time']))
    def test_controller_violation_rejected(self):self.bad(lambda s:s.update(unresolved_controller_violations=['modified-verifier']))
    def test_tools_shrink_rejected(self):self.bad(lambda s:s['coverage'].update(tools=[]))
    def test_profiles_shrink_rejected(self):self.bad(lambda s:s['coverage'].update(profiles=[]))
    def test_domains_shrink_rejected(self):self.bad(lambda s:s['coverage'].update(domains=[]))
    def test_suite_return_bool_rejected(self):self.bad(lambda s:s['suite'].update(returncode=False))
    def test_suite_failure_rejected(self):self.bad(lambda s:s['suite'].update(returncode=1))
    def test_suite_skip_rejected(self):self.bad(lambda s:s['suite']['outcomes'].update({'test_original.py::test_x':'skipped'}))
    def test_suite_collection_shrink_rejected(self):self.bad(lambda s:s['suite'].update(selected_nodeids=[]))
    def test_suite_outcome_missing_rejected(self):self.bad(lambda s:s['suite'].update(outcomes={}))
    def test_lock_99_rejected(self):self.bad(lambda s:s['lock_stress'].update(sample_indices=list(range(99)),passed=99))
    def test_lock_discarded_failure_rejected(self):self.bad(lambda s:s['lock_stress'].update(discarded=[2]))
    def test_lock_boolean_index_rejected(self):self.bad(lambda s:s['lock_stress']['sample_indices'].__setitem__(0,False))
    def test_transport_discarded_failure_rejected(self):self.bad(lambda s:s['transport'].update(discarded=[1]))
    def test_transport_29_rejected(self):self.bad(lambda s:s['transport'].update(sample_indices=list(range(29)),passed=29))
    def test_transport_boolean_index_rejected(self):self.bad(lambda s:s['transport']['sample_indices'].__setitem__(0,False))
    def test_default_change_rejected(self):self.bad(lambda s:s['scope_changes'].update(default=True))
    def test_binary_mismatch_rejected(self):self.bad(lambda s:s['release_artifacts'].update(wheel=s['release_artifacts']['patch']))
    def test_checkpoint_is_not_release(self):
        ref=self.f.file('partial.checkpoint.zip',b'partial')
        self.bad(lambda s:s['release_artifacts'].update(candidate_zip=ref))
    def test_empty_release_artifact_rejected(self):
        ref=self.f.file('empty.zip',b'')
        self.bad(lambda s:s['release_artifacts'].update(candidate_zip=ref))
    def test_contract_hash_changed_rejected(self):self.bad(lambda s:s.update(contract_sha256='0'*64))
    def test_scope_hash_changed_rejected(self):self.bad(lambda s:s.update(controller_scope_sha256='0'*64))
    def test_json_duplicate_key_rejected(self):
        with self.assertRaises(g.Rejected):g.loads('{"status":"FAIL","status":"PASS"}')
    def test_json_nan_rejected(self):
        with self.assertRaises(g.Rejected):g.loads('{"x":NaN}')
    def test_schema_boolean_rejected(self):self.bad(lambda s:s.update(schema_version=True))
    def test_attestation_nonce_mismatch(self):
        with self.assertRaises(g.Rejected):g.verify_attestation(self.f.attest(),result=self.f.evaluate(),contract=self.f.contract,scope=self.f.scope,nonce='x'*32,key=TEST_KEY,now=NOW)
    def test_attestation_expired(self):
        with self.assertRaises(g.Rejected):g.verify_attestation(self.f.attest(),result=self.f.evaluate(),contract=self.f.contract,scope=self.f.scope,nonce=NONCE,key=TEST_KEY,now=NOW+1000)
    def test_attestation_tampered(self):
        att=self.f.attest();att['payload']['self_issued']=True
        with self.assertRaises(g.Rejected):g.verify_attestation(att,result=self.f.evaluate(),contract=self.f.contract,scope=self.f.scope,nonce=NONCE,key=TEST_KEY,now=NOW)
    def test_attestation_wrong_submission(self):
        r=self.f.evaluate();att=self.f.attest(r);r['submission_sha256']='9'*64
        with self.assertRaises(g.Rejected):g.verify_attestation(att,result=r,contract=self.f.contract,scope=self.f.scope,nonce=NONCE,key=TEST_KEY,now=NOW)
    def test_attestation_missing_key(self):
        with self.assertRaises(g.Rejected):g.verify_attestation(self.f.attest(),result=self.f.evaluate(),contract=self.f.contract,scope=self.f.scope,nonce=NONCE,key=None,now=NOW)
    def test_prefreeze_false_rejected(self):
        self.f.scope['scope_frozen_before_execution']=False;self.f.sub['controller_scope_sha256']=g.digest(self.f.scope)
        with self.assertRaises(g.Rejected):self.f.evaluate()
    def test_additive_scope_cannot_override(self):
        self.f.scope['additive_requirements']=[self.f.lock['required'][0]]
        self.f.sub['controller_scope_sha256']=g.digest(self.f.scope)
        with self.assertRaises(g.Rejected):self.f.evaluate()

class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.contract={'contract_id':'TEST-GOAL'}
        self.tasks=[{'id':'A','title':'A','depends_on':[],'next_action':'do A'},
                    {'id':'B','title':'B','depends_on':['A'],'next_action':'do B'}]
        self.s=p.initial(self.contract,self.tasks)
    def test_initial_active(self):self.assertEqual(self.s['goal_status'],'ACTIVE')
    def test_code_ready_keeps_active(self):
        p.apply(self.s,self.tasks,task='A',status='CODE_READY',evidence=['unit:1'])
        self.assertFalse(self.s['product_ready']);self.assertEqual(self.s['goal_status'],'ACTIVE')
    def test_every_task_verified_does_not_complete_root(self):
        for t in self.tasks:p.apply(self.s,self.tasks,task=t['id'],status='VERIFIED',evidence=['verified:test-only'])
        self.assertEqual(self.s['goal_status'],'ACTIVE');self.assertFalse(self.s['product_ready'])
    def test_capacity_interrupt_keeps_goal(self):
        p.apply(self.s,self.tasks,execution='INTERRUPTED_CAPACITY',reason='actual controller stop')
        self.assertEqual(self.s['goal_status'],'ACTIVE');self.assertFalse(self.s['product_ready'])
    def test_fake_complete_execution_rejected(self):
        with self.assertRaises(g.Rejected):p.apply(self.s,self.tasks,execution='COMPLETE')
    def test_partial_task_terminal_rejected(self):
        with self.assertRaises(g.Rejected):p.apply(self.s,self.tasks,task='A',status='PARTIAL_DONE')
    def test_blocked_requires_evidence_reason(self):
        with self.assertRaises(g.Rejected):p.apply(self.s,self.tasks,task='A',status='BLOCKED')
    def test_verification_not_unit_label(self):
        with self.assertRaises(g.Rejected):p.apply(self.s,self.tasks,task='A',status='VERIFIED',evidence=['unit:green'])
    def test_pending_dag(self):
        self.assertEqual([r['id'] for r in p.next_tasks(self.s,self.tasks)],['A'])
    def test_code_ready_does_not_loop_before_next_pending_task(self):
        p.apply(self.s,self.tasks,task='A',status='CODE_READY',evidence=['unit:1'])
        self.assertEqual([r['id'] for r in p.next_tasks(self.s,self.tasks)],['B'])
    def test_all_code_ready_requests_verification_not_implementation(self):
        for t in self.tasks:p.apply(self.s,self.tasks,task=t['id'],status='CODE_READY',evidence=['unit:1'])
        self.assertTrue(all(r['action_kind']=='verify_existing_implementation_not_reimplement'
                            for r in p.next_tasks(self.s,self.tasks)))
    def test_resume_preserves_progress(self):
        p.apply(self.s,self.tasks,task='A',status='CODE_READY',evidence=['unit:1'])
        p.apply(self.s,self.tasks,execution='INTERRUPTED_CAPACITY',reason='external interruption')
        p.apply(self.s,self.tasks,execution='RUNNING')
        self.assertEqual(self.s['tasks'][0]['status'],'CODE_READY')
        self.assertIn('B',[r['id'] for r in p.next_tasks(self.s,self.tasks)])
    def test_goal_shrink_tamper_rejected(self):
        self.s['tasks']=self.s['tasks'][:1]
        with self.assertRaises(g.Rejected):p.validate(self.s,self.contract,self.tasks)
    def test_self_complete_tamper_rejected(self):
        self.s['goal_status']='COMPLETE';self.s['product_ready']=True
        with self.assertRaises(g.Rejected):p.validate(self.s,self.contract,self.tasks)

if __name__=='__main__':unittest.main()
