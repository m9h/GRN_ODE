"""Full real scheduling scope and synthetic parity with the frozen branch runner."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import shutil

import numpy as np
import pytest

from scripts import fuss_request_runner as runner
from scripts import diagnose_scipy_breaking_controls as original
from test_scipy_breaking_controls import synthetic, use_copasi


@pytest.fixture(scope='module')
def full():
    return runner.context()


def test_full_schedule_preserves_every_request_and_completed_array(full):
    plan=full['plan']; tasks=plan['tasks']; jobs=plan['jobs']
    assert len(tasks)==5236 and len(full['inventory']['branches'])==1309
    assert len(full['inventory']['cases'])==18 and plan['full_scope']==runner.SCOPE
    assert Counter(t['state'] for t in tasks)=={'completed':1785,'interrupted':29,'unstarted':3422}
    selected=[i for job in jobs for i in job['tasks']]
    assert len(selected)==len(set(selected))==3451
    assert set(selected)=={t['index'] for t in tasks if t['state']!='completed'}
    assert len(jobs)==1801 and len([j for j in jobs if j['kind']=='native'])==54
    assert all(len(j['tasks'])==1 for j in jobs if j['kind']=='scipy')
    assert all(1<=len(j['tasks'])<=32 for j in jobs if j['kind']=='native')
    assert plan['pilot_job_indices']==[0,54]
    assert all(tasks[i]['complete_array'] is None for i in selected)


@pytest.mark.parametrize('value',['[]','[0,0]','[-1]','[1801]','[true]','[0.0]','{}',json.dumps(list(range(257)))])
def test_invalid_dispatch_selection_is_rejected(full,value):
    with pytest.raises(ValueError):runner.select_jobs(full,value)


def test_selection_only_schedules_jobs_without_reducing_the_scientific_scope(full):
    assert runner.select_jobs(full,'[54,0]')==[0,54]
    assert len(full['plan']['tasks'])==5236 and full['plan']['full_scope']==runner.SCOPE


@pytest.mark.parametrize('change',['missing_partition','missing_array','producer','record','duplicate_timing'])
def test_parent_evidence_must_account_for_the_complete_original_inventory(full,change):
    parent=deepcopy(full['parent']); part=parent['partitions'][0]
    if change=='missing_partition':parent['partitions'].pop()
    elif change=='producer':part['producer_revision']='0'*40
    elif change=='duplicate_timing':part['integration_timings'].append(deepcopy(part['integration_timings'][0]))
    else:
        bid=part['integration_timings'][0]['record_id']
        name=bid+'.json' if change=='record' else bid+'-copasi.npz'
        del part['evidence_sha256'][name]
    with pytest.raises(ValueError):runner.derive_tasks(parent,full['inventory'])


@pytest.mark.parametrize('name',['binding.json','request-plan.json','parent-collection.json'])
def test_pinned_input_tampering_is_rejected_before_execution(tmp_path,monkeypatch,name):
    target=tmp_path/'inputs';shutil.copytree(runner.BINDINGS,target)
    path=target/name;path.write_bytes(path.read_bytes()+b' ')
    monkeypatch.setattr(runner,'BINDINGS',target)
    with pytest.raises(ValueError,match='Pinned'):runner.context()


def synthetic_task(label,index=0,state='unstarted'):
    return {'index':index,'branch_id':'synthetic','label':label,'original_partition':0,
            'state':state,'source_record_sha256':None,'complete_array':None}


@pytest.mark.parametrize('scenario',['agree','last_sample_mismatch','solver_failure','wrong_grid'])
def test_each_independent_request_reproduces_the_original_branch_computation(tmp_path,synthetic,monkeypatch,scenario):
    use_copasi(synthetic)
    meta,grid,spec,info,scipy=synthetic
    old_native=original.protocol_trajectory
    calls=[]
    def native(path,times,trains,engine,**request):
        calls.append(('native',str(path),times.tolist(),trains,engine,request))
        return old_native(path,times,trains,engine,**request)
    def reference(path,times,trains,**kwargs):
        calls.append(('scipy',str(path),times.tolist(),trains,{k:v for k,v in kwargs.items() if k not in ('evidence','progress')}))
        if scenario=='solver_failure':raise RuntimeError('synthetic solver failure')
        trace=scipy(path,times,trains,**kwargs)
        if scenario=='last_sample_mismatch' and kwargs['rtol']==meta['requests']['scipy_refined']['rtol']:
            trace.loc[len(trace)-1,'x']=2.
        if scenario=='wrong_grid':trace.loc[len(trace)-1,'time']+=1.
        return trace
    monkeypatch.setattr(original,'protocol_trajectory',native)
    monkeypatch.setattr(original,'scipy_protocol_trajectory',reference)
    old=tmp_path/'original';old.mkdir()
    original.compute_branch('synthetic',spec,old,meta,grid,Path('fixture.xml'),info)
    reference_record=runner.read(old/'synthetic.json')
    first_calls=deepcopy(calls);calls.clear()
    for index,label in enumerate(runner.LABELS):
        task=synthetic_task(label,index)
        output=tmp_path/'requests'/str(index)
        result=runner.integrate_request(task,spec,meta,grid,Path('fixture.xml'),info,output)
        record,trace=runner.verify_task(task,spec,meta,grid,info,output,terminal_job=True)
        expected=reference_record['integrations'][label]
        assert {k:v for k,v in result['integration'].items() if k!='seconds'}=={k:v for k,v in expected.items() if k!='seconds'}
        assert (trace is not None)==expected['completed']
        if trace is not None:
            with np.load(old/reference_record['traces'][label]['file']) as before, np.load(output/result['trace']['file']) as after:
                assert set(before.files)==set(after.files)
                assert all(np.array_equal(before[name],after[name]) for name in before.files)
        else:
            assert result['status']=='failed' and 'error' in result['integration']
    assert calls==first_calls


@pytest.mark.parametrize('state',['completed','failed'])
def test_completed_and_recorded_failed_requests_are_not_silently_rerun(tmp_path,synthetic,state):
    use_copasi(synthetic);meta,grid,spec,info,_=synthetic
    with pytest.raises(ValueError,match='Do not rerun'):
        runner.integrate_request(synthetic_task('scipy',state=state),spec,meta,grid,Path('fixture.xml'),info,tmp_path/'new')
    assert not (tmp_path/'new').exists()


def test_existing_request_output_is_never_overwritten(tmp_path,synthetic):
    use_copasi(synthetic);meta,grid,spec,info,_=synthetic
    output=tmp_path/'existing';output.mkdir();(output/'keep').write_text('retained')
    with pytest.raises(ValueError,match='new request output'):
        runner.integrate_request(synthetic_task('scipy'),spec,meta,grid,Path('fixture.xml'),info,output)
    assert (output/'keep').read_text()=='retained'


@pytest.mark.parametrize('change',['identity','tolerance','grid','array','native_engine','completion'])
def test_collector_rechecks_task_identity_and_full_array(tmp_path,synthetic,change):
    use_copasi(synthetic);meta,grid,spec,info,_=synthetic
    label='copasi' if change=='native_engine' else 'scipy'
    task=synthetic_task(label)
    output=tmp_path/'task'
    record=runner.integrate_request(task,spec,meta,grid,Path('fixture.xml'),info,output)
    if change=='identity':record['task_index']+=1
    elif change=='tolerance':record['integration']['request']=dict(record['integration']['request'],rtol=1e-3)
    elif change=='grid':grid=np.array([0.,2209.])
    elif change=='array':(output/record['trace']['file']).write_bytes(b'corrupt')
    elif change=='native_engine':record['integration']['native_engine']='roadrunner'
    else:record['integration']['completed']=False
    runner.write_json(output/'task.json',record)
    with pytest.raises(ValueError):runner.verify_task(task,spec,meta,grid,info,output,terminal_job=True)


def test_interrupted_request_is_preserved_but_cannot_be_read_as_a_complete_array(tmp_path,synthetic):
    use_copasi(synthetic);meta,grid,spec,info,_=synthetic
    task=synthetic_task('scipy',state='interrupted')
    record={**runner.task_identity(task,spec,meta),'status':'running','trace':None,
            'integration':{'request':meta['requests']['scipy'],'completed':False,'nfev':123}}
    runner.write_json(tmp_path/'task.json',record)
    with pytest.raises(ValueError,match='Live request'):
        runner.verify_task(task,spec,meta,grid,info,tmp_path,terminal_job=False)
    captured,trace=runner.verify_task(task,spec,meta,grid,info,tmp_path,terminal_job=True)
    assert trace is None and captured['integration']['nfev']==123


def test_runtime_mismatch_is_recorded_before_any_integration(full,tmp_path,monkeypatch):
    def context(*,live_environment=False):
        if live_environment:raise ValueError('frozen runtime differs')
        return full
    monkeypatch.setattr(runner,'context',context)
    monkeypatch.setattr(runner,'verify_source',lambda *a:{'synthetic':True})
    monkeypatch.setattr(runner,'bind_job',lambda *a:({}, {'id':123}, {}))
    monkeypatch.setattr(runner,'integrate_request',lambda *a:pytest.fail('Integration must not start'))
    for key,value in {'GITHUB_RUN_ID':'1','GITHUB_RUN_ATTEMPT':'1','GITHUB_SHA':'a'*40}.items():monkeypatch.setenv(key,value)
    output=tmp_path/'job'
    with pytest.raises(ValueError,match='runtime differs'):runner.run_job(0,output,api=object())
    result=runner.read(output/'execution.json')
    assert result['status']=='preparation_failed' and result['numerical_integration_started'] is False
    assert result['job_id'] is None and not (output/'tasks').exists()


@pytest.fixture
def api_fixture(full):
    revision='a'*40
    run={'id':123,'run_attempt':1,'head_sha':revision,'path':runner.WORKFLOW,'event':'workflow_dispatch'}
    jobs=[{'id':1,'name':'validation','run_id':123,'run_attempt':1,'head_sha':revision,'status':'completed','conclusion':'success'},
          {'id':2,'name':'fuss-request-job-0','run_id':123,'run_attempt':1,'head_sha':revision,'status':'in_progress'}]
    runs={123:run}; by_run={123:jobs}
    for parent in full['parent']['partitions']:
        rid=parent['run_id']
        runs[rid]={'id':rid,'run_attempt':1,'head_sha':runner.PRODUCER,'path':runner.WORKFLOW,
                   'event':'workflow_dispatch','status':'completed'}
        by_run.setdefault(rid,[]).append({'id':parent['job_id'],'name':f'scipy-case-partition-{parent["shard_index"]}',
            'run_id':rid,'run_attempt':parent['run_attempt'],'head_sha':runner.PRODUCER,
            'status':'completed','conclusion':parent['job_conclusion']})
    class API:
        def api(self,endpoint):return runs[int(endpoint.split('/')[-1])]
        def jobs(self,run,attempt):assert attempt==1;return by_run[run]
    return API(),runs,by_run,revision


def test_actual_gate_job_and_terminal_parent_identities_are_required(full,api_fixture):
    api,_,_,revision=api_fixture
    run,job,evidence=runner.bind_job(api,full,0,123,1,revision)
    assert run['id']==123 and job['id']==2 and evidence['matching_gate']['conclusion']=='success'
    assert set(map(int,evidence['original_parents']))=={p['run_id'] for p in full['parent']['partitions']
        if p['shard_index'] in {full['plan']['tasks'][i]['original_partition'] for i in full['plan']['jobs'][0]['tasks']}}


@pytest.mark.parametrize('change',['run_source','gate_failed','gate_wrong_run','job_missing','job_live_state','parent_active','parent_attempt','parent_job_identity'])
def test_unbound_or_changed_cloud_state_cannot_start_integration(full,api_fixture,change):
    api,runs,jobs,revision=api_fixture
    needed={full['plan']['tasks'][i]['original_partition'] for i in full['plan']['jobs'][0]['tasks']}
    parent=next(p for p in full['parent']['partitions'] if p['shard_index'] in needed)
    rid=parent['run_id']
    if change=='run_source':runs[123]['head_sha']='b'*40
    elif change=='gate_failed':jobs[123][0]['conclusion']='failure'
    elif change=='gate_wrong_run':jobs[123][0]['run_id']=124
    elif change=='job_missing':jobs[123].pop()
    elif change=='job_live_state':jobs[123][1]['status']='completed'
    elif change=='parent_active':runs[rid]['status']='in_progress'
    elif change=='parent_attempt':runs[rid]['run_attempt']=2
    else:next(j for j in jobs[rid] if j['id']==parent['job_id'])['run_id']=124
    with pytest.raises(ValueError):runner.bind_job(api,full,0,123,1,revision)


@pytest.mark.parametrize('existing',[False,True])
def test_interrupted_metadata_write_never_leaves_a_partial_report(tmp_path,monkeypatch,existing):
    path=tmp_path/'report.json'
    if existing:runner.write_json(path,{'previous':'complete'})
    def interrupted(destination,value):
        destination.write_text('{"unfinished":')
        raise OSError('synthetic interrupted metadata write')
    monkeypatch.setattr(runner,'_write_json',interrupted)
    with pytest.raises(OSError,match='interrupted'):
        runner.write_json(path,{'next':'complete'})
    assert not list(tmp_path.glob('*.tmp'))
    if existing:assert runner.read(path)=={'previous':'complete'}
    else:assert not path.exists()
