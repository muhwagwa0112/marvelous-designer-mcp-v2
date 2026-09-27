"""Preserve current owned interrupted-state files before restoring the original checkpoint.

This certifies retained SDK artifacts/observables, NOT original material equality or hidden fidelity.
"""
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4,UUID
import hashlib,json,time,zipfile
from .checkpoint_authority import require,pin,persist_envelope,checkpoint_row,validate_catalog
from .registered_prefix_recovery import prepare_registered_prefix_recovery,prefix_history
from .registered_recovery_evidence import native_snapshot,scene_equal,read_registered_ref,observation_from_history
from .registered_recovery import _verify_restore_receipts
from ..fabric_checkpoint import FabricCatalogCheckpoint,returned,material_properties,operation
from ..scene.restoration import compare_restored_snapshot
from ..shared.codec import digest
from ..shared.fence import InstanceGuard

PURPOSE='preserve_interrupted_owned_fixture_then_restore_original'


def _ref(path):
    path=Path(path).resolve();raw=path.read_bytes()
    return {'path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'size':len(raw)}


def _unchanged(refs):
    for ref in refs:require(_ref(ref['path'])==ref,'PRESERVATION_PROTECTED_BYTES_CHANGED')


def _source_refs(ownership,proof):
    from ..workorder.policy import load_fixture_manifest,fixture_directory,FIXTURE_MANIFEST_FILE
    from ..policy.fixture_refs import manifest_digest
    policy=proof['policy'];manifest=load_fixture_manifest(ownership.store.root,policy['fixture_ref'])
    require(manifest and manifest_digest(manifest)==policy['fixture_manifest_sha256'],'PRESERVATION_SOURCE_MANIFEST_CHANGED')
    source=Path(manifest['canonical_path']);require(_ref(source)['sha256']==manifest['sha256'],'PRESERVATION_SOURCE_CHANGED')
    refs=[_ref(source),_ref(fixture_directory(ownership.store.root,policy['fixture_ref'])/FIXTURE_MANIFEST_FILE)]
    for name,sha in (manifest.get('files') or {}).items():
        path=(Path(manifest['staging_root'])/name).resolve()
        require(path.is_relative_to(Path(manifest['staging_root']).resolve()) and _ref(path)['sha256']==sha,'PRESERVATION_SOURCE_CHANGED')
        refs.append(_ref(path))
    cp=proof['checkpoint'];refs.extend([_ref(cp['path']),_ref(Path(cp['fabric_catalog']['directory'])/'capture.json')])
    refs.extend(_ref(e['path']) for e in cp['fabric_catalog']['entries'])
    return refs


def _same_current(session,proof,snapshot,scene,info,*,backup_path=None):
    anchor=proof['material_observation_comparison']
    require(session.document_id==proof['checkpoint']['document_id'] and session.document_generation==proof['generation'],
            'PRESERVATION_DOCUMENT_CHANGED')
    expected=native_snapshot(anchor['snapshot']);mapping={r['index']:r['index'] for r in expected['fabrics']}
    require(compare_restored_snapshot(expected,native_snapshot(snapshot),mapping)['matches'],'PRESERVATION_OBSERVED_SCOPE_CHANGED')
    require(material_properties(returned(info))==anchor['material_projection'],'PRESERVATION_CURRENT_PROJECTION_CHANGED')
    if backup_path is None:require(scene_equal(scene,anchor['scene']),'PRESERVATION_SCENE_CHANGED')
    else:
        strip=lambda v:{k:x for k,x in v.items() if k not in {'project_path','project_name'}}
        require(Path(scene['project_path']).resolve()==Path(backup_path).resolve() and scene['project_name']==Path(backup_path).stem
            and strip(scene)==strip(anchor['scene']),'PRESERVATION_SAVE_ALIAS_CHANGED_SCOPE')


def _structures(backup):
    from ..artifacts.zprj import inspect_zprj
    from ..artifacts.paths import InspectionLimits,relative_name
    limits=InspectionLimits();project=inspect_zprj(Path(backup['path']),limits)
    require(project.structure=='passed' and project.reference_state!='failed','PRESERVATION_PROJECT_STRUCTURE_OR_CLOSURE_FAILED')
    catalogs=[]
    for entry in backup['fabric_catalog']['entries']:
        path=Path(entry['path']);require(path.stat().st_size<=limits.max_file_bytes,'PRESERVATION_ARCHIVE_LIMIT')
        with zipfile.ZipFile(path) as archive:
            members=archive.infolist();names=[relative_name(i.filename.rstrip('/')) for i in members]
            require(members and len(members)<=limits.max_files and len(set(n.casefold() for n in names))==len(names)
                and all(not i.flag_bits&1 and i.file_size<=limits.max_file_bytes for i in members)
                and sum(i.file_size for i in members)<=limits.max_total_bytes,'PRESERVATION_ARCHIVE_LIMIT_OR_LAYOUT')
            require(archive.testzip() is None,'PRESERVATION_ZFAB_CRC_FAILED')
        catalogs.append({'path':str(path),'structure':'passed','scope':'bounded_zip_member_crc_only','semantics':'unqualified'})
    project_record=asdict(project);project_record['references']=list(project.references)
    return {'project':project_record,'catalogs':catalogs,'hidden_properties_verified':False,'external_texture_closure_verified':False}


def _backup_proof(session,client,proof,job_id,backup,history,protected,existed):
    require(backup.get('valid') is True and backup.get('reopen_verified') is False,'PRESERVATION_CHECKPOINT_UNCERTAIN')
    path=Path(backup['path']).resolve();UUID(path.stem)
    require(path.parent==session.bridge.root/'checkpoints' and str(path) not in existed
        and path!=Path(proof['checkpoint']['path']).resolve(),'PRESERVATION_NEW_CHECKPOINT_REQUIRED')
    catalog=backup['fabric_catalog'];require(Path(catalog['directory']).resolve()==session.bridge.output_roots[0]/'checkpoint-fabrics'/path.stem,
        'PRESERVATION_NEW_CATALOG_SCOPE')
    require(all(str(Path(e['path']).resolve()) not in existed for e in catalog['entries']),'PRESERVATION_OVERWRITE_FORBIDDEN')
    FabricCatalogCheckpoint(session).validate(catalog)
    row,saved,sha=checkpoint_row(history,backup['result']['request_id'])
    require(saved==path and sha==backup['sha256'] and backup['document_id']==proof['checkpoint']['document_id']
        and backup['instance']==session.instance.to_dict(),'PRESERVATION_CHECKPOINT_BINDING_CHANGED')
    validate_catalog(catalog,history,row,durable=False)
    require(catalog['entries'][0]['properties']==proof['material_observation_comparison']['material_projection'],
            'PRESERVATION_CAPTURE_PROJECTION_CHANGED')
    before=proof['original_receipts'];require([pin(r) for r in history[:len(before)]]==before,'PRESERVATION_ORIGINAL_HISTORY_CHANGED')
    rows=history[len(before):];saves=[];exports=[]
    for item in rows:
        r=item['receipt'];op=item['command']['operation'];b=session.bridge.bindings.get(op['capability_id'],{})
        require(r['job_id']==job_id and r['document_id']==proof['checkpoint']['document_id'] and r['document_generation']==proof['generation']
            and r['config_sha256']==session.bridge.config_sha256 and r['contract_sha256']==b.get('contract_sha256')
            and all(op[k]==b.get(k) for k in ('kind','module','function','workflow'))
            and r['native_entry_state']=='returned' and r['return_kind']=='synchronous' and r['transport_state']=='responded' and r['api_outcome']=='success'
            and r['operation_result']['native_started'] is True,'PRESERVATION_NATIVE_SCOPE_OR_OUTCOME_CHANGED')
        cap=op['capability_id']
        if cap=='workflow.checkpoint':saves.append(item);require(item is row or pin(item)==pin(row),'PRESERVATION_EXTRA_SAVE')
        elif cap=='api.fabric_api.ExportZFabW':
            require(r['effect_state']=='applied' and r['postcondition_state']=='passed','PRESERVATION_EXPORT_UNVERIFIED')
            exports.append(item)
        else:require(cap in {'workflow.runtime_manifest','workflow.scene_info','workflow.list_patterns','workflow.list_fabrics','api.fabric_api.GetFabricInfo'}
            and b['effects']==['scene_read'] and r['effect_state']=='none' and r['postcondition_state']=='not_applicable','PRESERVATION_UNEXPECTED_MUTATION')
    require(len(saves)==1 and {r['receipt']['request_id'] for r in exports}=={e['export_receipt']['request_id'] for e in catalog['entries']},
            'PRESERVATION_EXPORT_SET_CHANGED')
    observed,_=observation_from_history(history[:history.index(row)],session.instance,proof['checkpoint']['document_id'])
    mapping={r['index']:r['index'] for r in backup['snapshot']['fabrics']}
    require(compare_restored_snapshot(native_snapshot(backup['snapshot']),observed,mapping)['matches'],'PRESERVATION_BACKUP_SNAPSHOT_UNAUTHENTICATED')
    require(compare_restored_snapshot(native_snapshot(proof['material_observation_comparison']['snapshot']),native_snapshot(backup['snapshot']),mapping)['matches'],
            'PRESERVATION_BACKUP_SCOPE_DRIFT')
    refs=[_ref(path),_ref(Path(catalog['directory'])/'capture.json'),*[_ref(e['path']) for e in catalog['entries']]]
    structure=_structures(backup);_unchanged(refs);_unchanged(protected)
    return {'complete':True,'backup':backup,'artifact_refs':refs,'structure':structure,'native_receipts':[pin(r) for r in rows],
        'reopen_verified':False,'scope':'SDK_saved_project_plus_entire_catalog_bytes_and_observed_scope',
        'current_material_original_match':False,'current_material_untampered_claimed':False}


def prepare_preserving_prefix_recovery(*,session,client,ownership,registration_ref,host_control_ref,observation_ref):
    proof=prepare_registered_prefix_recovery(session=session,client=client,ownership=ownership,registration_ref=registration_ref,
        host_control_ref=host_control_ref,observation_ref=observation_ref)
    require(proof['material_observation_comparison']['scope_comparison']['matches'],'PRESERVATION_FOREIGN_OR_DRIFTED_SCOPE')
    require(proof['material_observation_comparison']['checkpoint_material_comparison']['equal'] is False,'PRESERVATION_DIFFERENT_MATERIAL_BRANCH_REQUIRED')
    return {'purpose':PURPOSE,'proof':proof,'protected_refs':_source_refs(ownership,proof),'backup_required_before_import':True,
        'material_original_match':False,'restore_authorized':False}


def _inventory(session):
    return {str(p.resolve()) for p in (session.bridge.root/'checkpoints').glob('*.zprj')} | {
        str(p.resolve()) for p in (session.bridge.output_roots[0]/'checkpoint-fabrics').glob('*/*') if p.is_file()}


def preserve_and_restore_registered_prefix(*,session,client,ownership,registration_ref,host_control_ref,observation_ref):
    from ..native_runtime import NativeSession
    from .worker import issue_job_restore_grant
    require(isinstance(session,NativeSession) and session.bridge.job_context is None,'PRESERVATION_ORIGINAL_IDLE_SESSION_REQUIRED')
    guard=InstanceGuard.for_instance(session.instance.to_dict(),timeout_ms=0);acquired=guard.acquire()
    require(acquired.acquired,'PRESERVATION_GUARD_BUSY')
    stack=ExitStack();started=False;job_id=None;backup_ref=None;grant_before=session.bridge.restore_grant;existed=_inventory(session)
    try:
        require(not acquired.abandoned,'PRESERVATION_ABANDONED_GUARD')
        prepared=prepare_preserving_prefix_recovery(session=session,client=client,ownership=ownership,registration_ref=registration_ref,
            host_control_ref=host_control_ref,observation_ref=observation_ref)
        proof=prepared['proof'];protected=prepared['protected_refs'];stack.enter_context(session.writer())
        job_id=str(uuid4());now=time.time()
        with ownership.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            require(db.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0]==0,'PRESERVATION_OTHER_JOB_ACTIVE')
            require(not any(json.loads(r[0]).get('registration_ref')==registration_ref for r in db.execute("SELECT detail_json FROM ownership_events WHERE kind='registered_checkpoint_recovery_started'")),
                'REGISTERED_RECOVERY_ALREADY_ATTEMPTED')
            db.execute("INSERT INTO jobs(id,kind,request_json,state,created_at,updated_at) VALUES(?,?,?,'running',?,?)",
                (job_id,'recovery.preserved_registered_fixture',json.dumps({'purpose':PURPOSE,'registration_ref':registration_ref,'observation_ref':observation_ref}),now,now))
            require(db.execute("UPDATE ownership SET workflow_job_id=? WHERE instance_key=? AND native_state='idle' AND workflow_job_id IS NULL",
                (job_id,session.instance.key)).rowcount==1,'PRESERVATION_OWNER_CHANGED')
            ownership._event(db,session.instance.key,'registered_checkpoint_recovery_started',{'registration_ref':registration_ref,'job_id':job_id,'purpose':PURPOSE})
            db.execute('COMMIT')
        started=True;context={'job_id':job_id,'policy_grant':proof['policy'],'broker_instance_id':client.broker_id,'broker_epoch':client.epoch}
        stack.enter_context(session.bridge.job(context));guard.release()
        current=session.inspect().value;scene=session.read('scene_info');info=session.call(operation('GetFabricInfo',[0]))
        _same_current(session,proof,current,scene,info)
        backup=session.checkpoint({'purpose':PURPOSE,'registration_ref':registration_ref})
        return_ref=persist_envelope(ownership.store.root/'preserved-prefix-recovery','preservation_checkpoint_return',{'job_id':job_id,'backup':backup},client.secret)
        require(backup.get('valid') is True,'PRESERVATION_CHECKPOINT_UNCERTAIN')
        post=session.inspect().value;post_scene=session.read('scene_info');post_info=session.call(operation('GetFabricInfo',[0]))
        _same_current(session,proof,post,post_scene,post_info,backup_path=backup['path'])
        history=prefix_history(client,proof)
        preservation=_backup_proof(session,client,proof,job_id,backup,history,protected,existed)
        backup_ref=persist_envelope(ownership.store.root/'preserved-prefix-recovery','interrupted_fixture_preserved',
            {'job_id':job_id,'return_ref':return_ref,'preservation':preservation,'post_save_scene':post_scene,
             'post_save_snapshot':post,'source_proof':proof,'protected_refs':protected},client.secret)
        # Rehash both independent preserved files and original inputs immediately before authority.
        _unchanged(preservation['artifact_refs']);_unchanged(protected);FabricCatalogCheckpoint(session).validate(proof['checkpoint']['fabric_catalog'])
        restore_proof={**proof,'original_receipts':[pin(r) for r in history]}
        record={'checkpoint':proof['checkpoint'],'snapshot':post,'approval_scope':session.approval_scope({'plan_sha256':digest(proof['checkpoint']),'output_path':None},post)}
        session.bridge.restore_grant=issue_job_restore_grant(record,binding=context,bridge=session.bridge)
        authority=persist_envelope(ownership.store.root/'preserved-prefix-recovery','preserved_original_restore_authority',
            {'job_id':job_id,'preservation_ref':backup_ref,'restore_proof':restore_proof,'grant':session.bridge.restore_grant},client.secret)
        session.authorize_restore(record)
        _unchanged(preservation['artifact_refs']);_unchanged(protected)
        restored=session.restore(proof['checkpoint'])
        restore_return=persist_envelope(ownership.store.root/'preserved-prefix-recovery','preserved_original_restore_return',{'job_id':job_id,'authority_ref':authority,'restore':restored},client.secret)
        require(restored.get('valid') is True and restored.get('fabric_catalog',{}).get('status')=='completed','PRESERVATION_ORIGINAL_RESTORE_UNVERIFIED')
        after=session.inspect().value;after_scene=session.read('scene_info');history=prefix_history(client,proof)
        verified=_verify_restore_receipts(session,client,restore_proof,job_id,restored,after,after_scene,history)
        _unchanged(preservation['artifact_refs']);_unchanged(protected)
        result={'status':'original_observables_restored_interrupted_artifacts_preserved','purpose':PURPOSE,
            'preservation_ref':backup_ref,'preservation_artifact_refs':preservation['artifact_refs'],'authority_ref':authority,
            'restore_return_ref':restore_return,'restore_verification':verified,'original_material_comparison':proof['material_observation_comparison']['checkpoint_material_comparison'],
            'original_job_id':proof['original_job_id'],'original_job_unchanged':True,'document_trust_unchanged':True,
            'material_untampered_claimed':False,'backup_reopen_verified':False}
        result['verification_ref']=persist_envelope(ownership.store.root/'preserved-prefix-recovery','preserved_prefix_recovery_verified',result,client.secret)
        ownership.store.transition(job_id,'completed',result=result)
        return result
    except Exception as error:
        if started:
            diagnostic={'job_id':job_id,'reason_code':str(error),'preservation_ref':backup_ref,
                'residual_file_candidates':sorted(_inventory(session)-existed),'residual_candidates_are_not_verified_preservation':True,
                'wake_evidence':getattr(session,'wake_evidence',None),'no_retry':True,'original_job_unchanged':True}
            ref=persist_envelope(ownership.store.root/'preserved-prefix-recovery','preserved_prefix_recovery_failed',diagnostic,client.secret)
            ownership.store.transition(job_id,'unknown',result={'reason_code':str(error),'diagnostic_ref':ref,'preservation_ref':backup_ref})
        raise
    finally:
        if guard.held:guard.release()
        session.bridge.restore_grant=grant_before;stack.close()
        if started:ownership.release_workflow(session.instance.key,job_id)
