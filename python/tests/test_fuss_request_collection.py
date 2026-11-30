"""Synthetic cloud archives exercise the real numerical readers and branch audit."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import stat
import zipfile

import numpy as np
import pytest

from scripts import collect_fuss_requests as collector
from scripts import fuss_request_runner as worker
from scripts import diagnose_scipy_breaking_controls as original
from scripts import audit_scipy_case_partitions as auditor
from test_scipy_breaking_controls import synthetic, use_copasi


@pytest.fixture
def full():
    return worker.context()


@pytest.fixture
def cloud(tmp_path, synthetic, monkeypatch):
    use_copasi(synthetic)
    meta, grid, spec, info, base_scipy = synthetic
    grid = np.arange(0., 2211., 10.)  # Every original protocol window is populated.
    def scipy(*args, **kwargs):
        trace = base_scipy(*args, **kwargs)
        kwargs['evidence'].update(backend='scipy.solve_ivp', rhs_backend='Jaxkineticmodel', jacobian='jax.jacfwd')
        return trace
    monkeypatch.setattr(original,'scipy_protocol_trajectory',scipy)
    original_dir = tmp_path/'original'; original_dir.mkdir()
    original.compute_branch('synthetic',spec,original_dir,meta,grid,Path('fixture.xml'),info)
    old = worker.read(original_dir/'synthetic.json')
    retained = deepcopy(old['traces']['copasi'])
    old['integrations'] = {'copasi':old['integrations']['copasi'],
        'scipy':{'request':meta['requests']['scipy'],'completed':False,'nfev':123}}
    old['traces'] = {'copasi':retained}; old['status']='running'; old['comparisons']={}
    old['previous_incomplete_attempts']={'scipy':[{'request':meta['requests']['scipy'],'completed':False,'nfev':42}]}
    worker.write_json(original_dir/'synthetic.json',old)
    sha = worker.digest(original_dir/'synthetic.json')
    tasks = [{'index':i,'branch_id':'synthetic','label':label,'original_partition':0,
              'state':'completed' if i==0 else 'interrupted' if i==2 else 'unstarted',
              'source_record_sha256':sha,'complete_array':retained if i==0 else None}
             for i,label in enumerate(worker.LABELS)]
    descriptor={'index':0,'kind':'synthetic','tasks':[1,2,3]}
    parent={'shard_index':0,'run_id':10,'run_attempt':1,'job_id':11,'job_conclusion':'failure'}
    ctx={'plan':{'jobs':[descriptor],'tasks':tasks,'required_new_tasks':3,'preserved_complete_arrays':1},
         'inventory':{'branches':{'synthetic':spec}},'parent':{'partitions':[parent]},'grid':grid,'info':info}
    partition={'experiment':meta,'fingerprint':meta['fingerprint'],'shard_index':0}
    monkeypatch.setattr(worker,'partition_metadata',lambda *a:deepcopy(partition))
    proof={'revision':'a'*40,'file_sha256':{'synthetic':'fixture'}}
    run={'id':100,'run_attempt':1,'head_sha':proof['revision'],'path':worker.WORKFLOW,
         'event':'workflow_dispatch','status':'in_progress'}
    gate={'id':20,'run_id':100,'run_attempt':1,'head_sha':proof['revision'],'name':'validation',
          'status':'completed','conclusion':'success'}
    job={'id':21,'run_id':100,'run_attempt':1,'head_sha':proof['revision'],'name':'fuss-request-job-0',
         'status':'completed','conclusion':'success','started_at':'2026-11-29T00:00:00Z',
         'completed_at':'2026-11-29T01:00:00Z'}
    old_run={'id':10,'run_attempt':1,'head_sha':worker.PRODUCER,'path':worker.WORKFLOW,
             'event':'workflow_dispatch','status':'completed'}
    old_job={'id':11,'run_id':10,'run_attempt':1,'head_sha':worker.PRODUCER,
             'name':'scipy-case-partition-0','status':'completed','conclusion':'failure'}
    directory=tmp_path/'output'; directory.mkdir()
    reports=[]
    for task in tasks[1:]:
        target=directory/'tasks'/str(task['index'])
        result=worker.integrate_request(task,spec,meta,grid,Path('fixture.xml'),info,target)
        reports.append({'index':task['index'],'status':result['status'],'report_sha256':worker.digest(target/'task.json')})
    execution={'schema':1,'repository':worker.REPOSITORY,'run_id':100,'run_attempt':1,
        'head_sha':proof['revision'],'workflow_path':worker.WORKFLOW,'job_index':0,'job_id':21,
        'job_descriptor':descriptor,'binding_sha256':worker.BINDING_SHA,'full_scope':worker.SCOPE,
        'source_proof':proof,'status':'completed','numerical_integration_started':True,'tasks':reports,
        'case_recovery_claimed':False,'full_model_coverage_claimed':False,'run_evidence':run,
        'binding_evidence':{'matching_gate':gate,'original_parents':{'10':{'run':old_run,'jobs':[old_job]}}}}
    worker.write_json(directory/'execution.json',execution)
    selection=collector.selection_header(proof['revision'])
    selection['submissions']=[{'run_id':100,'run_attempt':1,'job_indices':[0],'job_ids':{'0':21}}]
    return {'ctx':ctx,'proof':proof,'run':run,'job':job,'gate':gate,'directory':directory,
            'selection':selection,'partition':partition,'original':original_dir,
            'synthetic':(meta,grid,spec,info,scipy)}


def hashes(directory):
    return {str(p.relative_to(directory)):worker.digest(p) for p in directory.rglob('*') if p.is_file()}


def verify(c):
    return collector.verify_output(c['ctx'],c['directory'],hashes(c['directory']),
                                   c['run'],c['job'],c['gate'],0,c['proof'])


def archive(c,path):
    with zipfile.ZipFile(path,'w') as z:
        for p in c['directory'].rglob('*'):
            if p.is_file():z.write(p,str(p.relative_to(c['directory'])))
    return {'id':123,'name':'fuss-requests-job-0-attempt-1','expired':False,
        'workflow_run':{'id':100,'head_sha':c['proof']['revision']},
        'created_at':'2026-11-29T00:59:00Z','size_in_bytes':path.stat().st_size,
        'digest':'sha256:'+worker.digest(path)}


def test_finished_job_is_usable_while_other_work_in_the_run_is_live(cloud,tmp_path):
    c=cloud; row=c['selection']['submissions'][0]
    collector.validate_selection(c['ctx'],c['selection'],c['proof'])
    assert c['run']['status']=='in_progress'
    assert collector.validate_run(row,c['run'],[c['gate'],c['job']],c['proof']['revision'])==c['gate']
    z=tmp_path/'original.zip'; a=archive(c,z)
    collector.validate_artifact(a,c['run'],c['job'],0)
    out=tmp_path/'extracted'
    h=collector.extract_verified(z,a,out,collector.allowed_files(c['ctx'],0))
    assert h==hashes(c['directory'])
    assert collector.extract_verified(z,a,out,collector.allowed_files(c['ctx'],0))==h
    assert verify(c)['verified_complete_arrays']==3


@pytest.mark.parametrize('change',['duplicate_run','duplicate_job','rerun','wrong_source','missing_job','wrong_scope'])
def test_selection_rejects_ambiguous_submissions_and_scope_changes(cloud,change):
    c=cloud; s=deepcopy(c['selection']);row=s['submissions'][0]
    if change=='duplicate_run':s['submissions'].append(deepcopy(row))
    elif change=='duplicate_job':
        next_row=deepcopy(row);next_row['run_id']=101;next_row['job_ids']['0']=22;s['submissions'].append(next_row)
    elif change=='rerun':row['run_attempt']=2
    elif change=='wrong_source':s['source_revision']='b'*40
    elif change=='missing_job':row['job_ids']={}
    else:s['full_scope']={**s['full_scope'],'cases':1}
    with pytest.raises(ValueError):collector.validate_selection(c['ctx'],s,c['proof'])


@pytest.mark.parametrize('change',['unknown_job','wrong_id','wrong_attempt','gate_failed','gate_missing','wrong_source'])
def test_actual_cloud_matrix_is_checked(cloud,change):
    c=cloud;r=deepcopy(c['run']);jobs=deepcopy([c['gate'],c['job']])
    if change=='unknown_job':jobs.append({**jobs[-1],'id':22,'name':'fuss-request-job-1'})
    elif change=='wrong_id':jobs[-1]['id']=22
    elif change=='wrong_attempt':jobs[-1]['run_attempt']=2
    elif change=='gate_failed':jobs[0]['conclusion']='failure'
    elif change=='gate_missing':jobs.pop(0)
    else:r['head_sha']='b'*40
    with pytest.raises(ValueError):
        collector.validate_run(c['selection']['submissions'][0],r,jobs,c['proof']['revision'])


@pytest.mark.parametrize('change',['live_job','old_timestamp','wrong_name','wrong_source','expired','no_digest'])
def test_archive_must_belong_to_this_terminal_attempt(cloud,tmp_path,change):
    c=cloud;a=archive(c,tmp_path/'a.zip');job=deepcopy(c['job'])
    if change=='live_job':job['status']='in_progress'
    elif change=='old_timestamp':a['created_at']='2026-11-28T23:00:00Z'
    elif change=='wrong_name':a['name']='fuss-requests-job-1-attempt-1'
    elif change=='wrong_source':a['workflow_run']['head_sha']='b'*40
    elif change=='expired':a['expired']=True
    else:a.pop('digest')
    with pytest.raises(ValueError):collector.validate_artifact(a,c['run'],job,0)


@pytest.mark.parametrize('name',['../outside','/outside','tasks//1/task.json','tasks/1/../task.json',
                               'tasks\\1\\task.json','tasks/999/task.json','unexpected.txt'])
def test_unsafe_or_unexpected_zip_entries_are_rejected_before_extraction(cloud,tmp_path,name):
    p=tmp_path/'bad.zip'
    with zipfile.ZipFile(p,'w') as z:
        z.writestr('execution.json','{}');z.writestr(name,'payload')
    with pytest.raises(ValueError):collector.inspect_archive(p,collector.allowed_files(cloud['ctx'],0))


@pytest.mark.parametrize('kind',['symlink','fifo','duplicate'])
def test_nonregular_and_duplicate_zip_members_are_rejected(cloud,tmp_path,kind):
    p=tmp_path/'bad.zip'
    with zipfile.ZipFile(p,'w') as z:
        z.writestr('execution.json','{}')
        entry=zipfile.ZipInfo('tasks/1/task.json')
        entry.external_attr=((stat.S_IFLNK if kind=='symlink' else stat.S_IFIFO)|0o600)<<16
        if kind=='duplicate':
            with pytest.warns(UserWarning):z.writestr('execution.json','{}')
        else:z.writestr(entry,'payload')
    with pytest.raises(ValueError):collector.inspect_archive(p,collector.allowed_files(cloud['ctx'],0))


@pytest.mark.parametrize('change',['archive_bytes','extracted_bytes','extra_extracted_file','extracted_symlink'])
def test_archives_and_reused_extractions_are_reverified(cloud,tmp_path,change):
    c=cloud;p=tmp_path/'a.zip';a=archive(c,p);out=tmp_path/'evidence'
    allowed=collector.allowed_files(c['ctx'],0)
    collector.extract_verified(p,a,out,allowed)
    if change=='archive_bytes':p.write_bytes(p.read_bytes()+b'changed')
    elif change=='extracted_bytes':(out/'execution.json').write_text('{}')
    elif change=='extra_extracted_file':(out/'unexpected').write_text('payload')
    else:(out/'unexpected').symlink_to(out/'execution.json')
    with pytest.raises(ValueError):collector.extract_verified(p,a,out,allowed)


@pytest.mark.parametrize('change',['source_proof','job_id','scope','parent','reported_hash','prefix','active',
                                 'missing_task','preparation_payload','native_engine','backend','last_grid','array_digest'])
def test_unbound_or_changed_payload_cannot_enter_the_collection(cloud,change):
    c=cloud;p=c['directory']/'execution.json';e=worker.read(p)
    if change=='source_proof':e['source_proof']['revision']='b'*40
    elif change=='job_id':e['job_id']=99
    elif change=='scope':e['full_scope']['cases']=1
    elif change=='parent':e['binding_evidence']['original_parents']['10']['run']['status']='in_progress'
    elif change=='reported_hash':e['tasks'][0]['report_sha256']='0'*64
    elif change=='prefix':e['tasks'].reverse()
    elif change=='active':e['active_task']=0
    elif change=='missing_task':shutil.rmtree(c['directory']/'tasks/1')
    elif change=='preparation_payload':
        e.update(job_id=None,status='preparation_failed',numerical_integration_started=False,tasks=[])
    elif change=='last_grid':c['ctx']['grid']=c['ctx']['grid']+1
    else:
        index=2 if change=='backend' else 1
        q=c['directory']/f'tasks/{index}/task.json';r=worker.read(q)
        if change=='native_engine':r['integration']['native_engine']='roadrunner'
        elif change=='backend':r['integration']['backend']='different'
        else:(q.parent/r['trace']['file']).write_bytes(b'changed')
        worker.write_json(q,r);e['tasks'][index-1]['report_sha256']=worker.digest(q)
    worker.write_json(p,e)
    with pytest.raises(ValueError):verify(c)


def test_task_completed_before_execution_index_write_is_recovered(cloud):
    c=cloud;p=c['directory']/'execution.json';e=worker.read(p)
    e.update(status='running',active_task=3,tasks=e['tasks'][:2]);worker.write_json(p,e)
    assert verify(c)['verified_complete_arrays']==3


def test_interrupted_array_rename_is_preserved_without_promoting_it(cloud):
    c=cloud;p=c['directory']/'execution.json';e=worker.read(p)
    e.update(status='running',active_task=3,tasks=e['tasks'][:2]);worker.write_json(p,e)
    q=c['directory']/'tasks/3/task.json';r=worker.read(q)
    r.update(status='running',trace=None);r['integration']['completed']=False;worker.write_json(q,r)
    result=verify(c)
    assert result['verified_complete_arrays']==2
    assert result['tasks'][-1]['status']=='interrupted' and result['tasks'][-1]['unclaimed_array_sha256']
    out=p.parent/'assembled';out.mkdir()
    with pytest.raises(ValueError,match='Interrupted'):
        collector.assemble_branch(c['ctx'],'synthetic',c['partition'],c['original'],
                                  {t['index']:t for t in result['tasks']},out)


def test_preparation_failure_is_diagnostic_only(cloud):
    c=cloud;shutil.rmtree(c['directory']/'tasks')
    p=c['directory']/'execution.json';e=worker.read(p)
    e.update(status='preparation_failed',job_id=None,numerical_integration_started=False,tasks=[])
    worker.write_json(p,e)
    result=verify(c)
    assert result['verified_complete_arrays']==0 and all(t['status']=='unstarted' for t in result['tasks'])


@pytest.mark.parametrize('scenario',['agree','last_sample_mismatch','solver_failure'])
def test_assembled_original_and_new_arrays_reproduce_the_frozen_branch_audit(cloud,tmp_path,monkeypatch,scenario):
    c=cloud;meta,grid,spec,info,scipy=c['synthetic']
    if scenario!='agree':
        def changed(*a,**kw):
            if scenario=='solver_failure':raise RuntimeError('synthetic integration failure')
            trace=scipy(*a,**kw);trace.loc[len(trace)-1,'x']=2.;return trace
        monkeypatch.setattr(original,'scipy_protocol_trajectory',changed)
        target=c['directory']/'tasks/3';shutil.rmtree(target)
        r=worker.integrate_request(c['ctx']['plan']['tasks'][3],spec,meta,grid,Path('fixture.xml'),info,target)
        e=worker.read(c['directory']/'execution.json')
        e['tasks'][-1]={'index':3,'status':r['status'],'report_sha256':worker.digest(target/'task.json')}
        if scenario=='solver_failure':e['status']='failed'
        worker.write_json(c['directory']/'execution.json',e)
    result=verify(c);out=tmp_path/'assembled';out.mkdir()
    original_hashes=hashes(c['original'])
    entry,provenance=collector.assemble_branch(c['ctx'],'synthetic',c['partition'],c['original'],
                                               {t['index']:t for t in result['tasks']},out)
    expected={'agree':'confirmed','last_sample_mismatch':'mismatch','solver_failure':'incomplete'}[scenario]
    assert entry['status']==expected
    branch,proof=auditor.audit_record(out,entry,{'metadata':c['partition']},c['ctx']['inventory'],grid,info)
    assert branch['status']==expected
    assert len(proof['comparisons'])==(3 if scenario=='solver_failure' else 6)
    row=worker.read(out/'synthetic.json')
    assert [a['nfev'] for a in row['previous_incomplete_attempts']['scipy']]==[42,123]
    assert provenance['original_record']['sha256']==worker.digest(c['original']/'synthetic.json')
    assert hashes(c['original'])==original_hashes
    assert row['case_recovery_claimed'] is False and 'reused_from' not in row


class FakeAPI:
    def __init__(self,c,a,z):self.c,self.a,self.z=c,a,z;self.downloads=0
    def api(self,endpoint):return self.c['run']
    def jobs(self,run_id,attempt):return [self.c['gate'],self.c['job']]
    def artifacts(self,run_id):return [self.a]
    def download(self,artifact_id,path):self.downloads+=1;shutil.copyfile(self.z,path)


def test_collect_binds_raw_zip_and_reuses_existing_archive_without_download(cloud,tmp_path):
    c=cloud;z=tmp_path/'raw.zip';a=archive(c,z);api=FakeAPI(c,a,z)
    first=collector.collect(c['ctx'],c['selection'],c['proof'],api,tmp_path/'first',tmp_path/'archives')
    assert first['ready_for_complete_case_assembly'] is True
    assert first['new_task_states']=={'completed':3} and api.downloads==1
    assert first['original_arrays_reaudited'] is False
    second=collector.collect(c['ctx'],c['selection'],c['proof'],api,tmp_path/'second',tmp_path/'archives')
    assert second['ready_for_complete_case_assembly'] is True and api.downloads==1
    assert first['jobs'][0]['archive_sha256']==second['jobs'][0]['archive_sha256']


@pytest.mark.parametrize('state',['pending','missing','interrupted','preparation','bad_archive'])
def test_incomplete_collection_never_becomes_ready_for_case_assembly(cloud,tmp_path,state):
    c=cloud
    if state=='pending':c['job']['status']='queued'
    elif state in ('interrupted','preparation'):
        e=worker.read(c['directory']/'execution.json')
        if state=='interrupted':
            e.update(status='running',active_task=3,tasks=e['tasks'][:2]);shutil.rmtree(c['directory']/'tasks/3')
        else:
            e.update(status='preparation_failed',job_id=None,numerical_integration_started=False,tasks=[])
            shutil.rmtree(c['directory']/'tasks')
        worker.write_json(c['directory']/'execution.json',e)
    z=tmp_path/'raw.zip';a=archive(c,z);api=FakeAPI(c,a,z)
    if state=='missing':api.artifacts=lambda _:[]
    if state=='bad_archive':a['digest']='sha256:'+'0'*64
    result=collector.collect(c['ctx'],c['selection'],c['proof'],api,tmp_path/'capture',tmp_path/'archives')
    assert result['ready_for_complete_case_assembly'] is False
    with pytest.raises(ValueError,match='Complete request collection'):
        collector.assemble(c['ctx'],result,tmp_path/'assembly')
    assert not (tmp_path/'assembly').exists()


def test_no_submissions_preserves_all_1801_jobs_and_full_5236_request_scope(full,tmp_path):
    proof={'revision':'a'*40};selection=collector.selection_header(proof['revision'])
    class NoCalls:
        def __getattr__(self,name):pytest.fail('No run is submitted')
    result=collector.collect(full,selection,proof,NoCalls(),tmp_path/'capture',tmp_path/'archives')
    assert result['unsubmitted_jobs']==list(range(1801))
    assert result['original_complete_arrays_bound']==1785 and result['new_task_states']=={}
    assert result['full_scope']=={'partitions':32,'branches':1309,'trajectories':5236,'cases':18}
    assert result['ready_for_complete_case_assembly'] is False


@pytest.mark.parametrize('change',['original_record','original_array','missing_new_request'])
def test_assembly_rechecks_original_evidence_and_requires_all_new_requests(cloud,tmp_path,change):
    c=cloud;result=verify(c);rows={t['index']:t for t in result['tasks']}
    if change=='original_record':(c['original']/'synthetic.json').write_text('{}')
    elif change=='original_array':(c['original']/'synthetic-copasi.npz').write_bytes(b'changed')
    else:del rows[3]
    out=tmp_path/'assembled';out.mkdir()
    with pytest.raises(ValueError):
        collector.assemble_branch(c['ctx'],'synthetic',c['partition'],c['original'],rows,out)
