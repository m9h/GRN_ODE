"""Schedule the original unfinished Fuss requests without changing their mathematics.

Native requests run in fixed groups of at most 32; each Radau request gets a
separate job. All 5,236 original requests remain in the immutable inventory.
"""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from grn_memory import scipy_case_partitions as partitions
from grn_memory.breaking_audit import require
from grn_memory.catalog_memory import write_json as _write_json
from grn_memory.catalog_runner import fingerprint
from grn_memory.native_protocols import ResetTrain
from grn_memory.scipy_breaking_recovery import digest, labels_for
from scripts import diagnose_scipy_breaking_controls as original
from scripts.diagnose_scipy_breaking import load_saved

INPUTS = ROOT/'results/catalog-breaking-fuss-full-case-plan-20261116'
BINDINGS = ROOT/'results/catalog-breaking-fuss-request-scheduling-20261129'
BINDING_SHA = '17411ed01a592629d5293ffb1c1b79439c6f6fd77c7965aa224fa35a37348c10'
PRODUCER = '1e09feb192eed1c7be6e59f5771518e49906f026'
WORKFLOW = '.github/workflows/scipy-case-controls.yml'
REPOSITORY = 'm9h/GRN_ODE'
SCOPE = {'partitions':32, 'branches':1309, 'trajectories':5236, 'cases':18}
LABELS = ['copasi', 'copasi_refined', 'scipy', 'scipy_refined']
read = original.read
now = lambda: datetime.now(timezone.utc).isoformat()


def write_json(path,value):
    """An interrupted metadata write must retain the previous complete report."""
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix=path.name+'.',suffix='.tmp',dir=path.parent)
    os.close(fd);temporary=Path(name)
    try:
        _write_json(temporary,value)
        temporary.replace(path)
    finally:
        if temporary.exists():temporary.unlink()


def partition_metadata(plan, inventory, index):
    experiment = deepcopy(plan['experiment'])
    value = {'experiment':experiment, 'experiment_fingerprint':fingerprint(experiment),
             'shard_index':index, 'selected_branch_ids':partitions.selected_branches(inventory,32,index)}
    value['fingerprint'] = fingerprint(value)
    require(value['fingerprint'] == plan['partition_fingerprints'][str(index)], 'Original partition identity differs')
    return value


def derive_tasks(parent, inventory):
    """Derive the entire request inventory from the original audited partitions."""
    require(parent['all_selected_jobs_terminal'] and not parent['collection_errors'], 'Original jobs are not fully collected')
    rows = parent['partitions']
    require(sorted(p['shard_index'] for p in rows)==list(range(32)), 'Every original partition is required')
    tasks = []
    order = partitions.branch_order(inventory)
    ordinal = {bid:i for i,bid in enumerate(order)}
    seen = set()
    for part in rows:
        require(part['producer_revision']==PRODUCER, 'Original producer differs')
        index = part['shard_index']
        wanted = partitions.selected_branches(inventory,32,index)
        require(part['expected_branches']==len(wanted), 'Original branch scope differs')
        timing = {r['record_id']:r['integrations'] for r in part['integration_timings']}
        require(len(timing)==len(part['integration_timings']) and set(timing)<=set(wanted), 'Original timing records differ')
        hashes = part['evidence_sha256']
        complete = 0
        for bid in wanted:
            require(bid not in seen, 'Duplicate branch'); seen.add(bid)
            outcomes = timing.get(bid,{})
            require(set(outcomes)<=set(LABELS), 'Unexpected original integration label')
            record_sha = hashes.get(bid+'.json')
            require(bool(record_sha)==(bid in timing), 'Original record/timing inventory differs')
            for label_index,label in enumerate(LABELS):
                outcome = outcomes.get(label)
                state, trace = 'unstarted', None
                if outcome is not None:
                    require(type(outcome['completed']) is bool, 'Invalid original completion flag')
                    if outcome['completed']:
                        name = bid+'-'+label+'.npz'
                        require(name in hashes, 'Completed original array is missing')
                        trace = {'file':name, 'sha256':hashes[name]}
                        state = 'completed'; complete += 1
                    else:
                        state = 'failed' if outcome.get('error') else 'interrupted'
                tasks.append({'index':ordinal[bid]*4+label_index, 'branch_id':bid, 'label':label,
                    'original_partition':index, 'state':state, 'source_record_sha256':record_sha,
                    'complete_array':trace})
        require(complete==part['verified_complete_arrays'], 'Original completed-array count differs')
    tasks.sort(key=lambda row:row['index'])
    require([r['index'] for r in tasks]==list(range(5236)) and seen==set(inventory['branches']), 'Full request union differs')
    return tasks


def derive_jobs(tasks):
    native = [t['index'] for t in tasks if t['state']!='completed' and not t['label'].startswith('scipy')]
    scipy = [t['index'] for t in tasks if t['state']!='completed' and t['label'].startswith('scipy')]
    jobs = []
    for start in range(0,len(native),32):
        jobs.append({'index':len(jobs), 'kind':'native', 'tasks':native[start:start+32]})
    for index in scipy:
        jobs.append({'index':len(jobs), 'kind':'scipy', 'tasks':[index]})
    return jobs


def context(*, live_environment=False):
    require(not (BINDINGS/'binding.json').is_symlink() and digest(BINDINGS/'binding.json')==BINDING_SHA,
            'Pinned request binding differs')
    binding = read(BINDINGS/'binding.json')
    require(binding['schema']==1 and binding['full_scope']==SCOPE
            and set(binding['files'])=={'parent-collection.json','request-plan.json'}, 'Binding scope differs')
    for name,sha in binding['files'].items():
        require(not (BINDINGS/name).is_symlink() and digest(BINDINGS/name)==sha, 'Pinned scheduling input differs: '+name)
    plan, parent = read(BINDINGS/'request-plan.json'), read(BINDINGS/'parent-collection.json')
    require(plan['schema']==1 and plan['original_producer']==PRODUCER and plan['full_scope']==SCOPE
            and plan['parent_collection_sha256']==digest(BINDINGS/'parent-collection.json'), 'Original experiment binding differs')
    execution, inventory, model, info, grid = partitions.load_experiment(INPUTS)
    require(digest(INPUTS/'execution-plan.json')==plan['execution_plan_sha256']
            and inventory['model_id']=='BIOMD0000000069' and len(inventory['cases'])==18
            and inventory['expected_branches']==1309 and execution['shard_count']==32,
            'Complete original experiment required')
    require(plan['experiment']['requests']==execution['requests'] and plan['experiment']['reference_engine']=='copasi',
            'Original numerical requests differ')
    require(set(plan['partition_fingerprints'])=={str(i) for i in range(32)}, 'Original partition fingerprints missing')
    first = partition_metadata(plan,inventory,0)
    partitions.validate_metadata(first,INPUTS/'execution-plan.json',execution,inventory,grid,
                                 live_environment=live_environment)
    for index in range(1,32): partition_metadata(plan,inventory,index)
    partitions.verify_repository_sources(PRODUCER,plan['experiment']['implementation_sha256'])
    require(plan['tasks']==derive_tasks(parent,inventory), 'Full task inventory differs from retained evidence')
    counts = Counter(t['state'] for t in plan['tasks'])
    require(counts=={'completed':1785,'interrupted':29,'unstarted':3422}
            and plan['preserved_complete_arrays']==1785 and plan['required_new_tasks']==3451,
            'Preserved or unfinished request counts differ')
    require(plan['jobs']==derive_jobs(plan['tasks']) and plan['job_count']==1801
            and plan['native_batch_size']==32 and plan['pilot_job_indices']==[0,54], 'Complete job schedule differs')
    return {'plan':plan,'parent':parent,'execution_plan':execution,'inventory':inventory,
            'model':model,'info':info,'grid':grid}


def select_jobs(ctx, requested):
    indices = json.loads(requested)
    require(isinstance(indices,list) and 1<=len(indices)<=256 and len(set(indices))==len(indices)
            and all(type(i) is int and 0<=i<len(ctx['plan']['jobs']) for i in indices), 'Invalid bounded job selection')
    return sorted(indices)


def task_identity(task,spec,meta):
    return {'schema':1,'binding_sha256':BINDING_SHA,'task_index':task['index'],
            'record_id':task['branch_id'],'label':task['label'],'original_partition':task['original_partition'],
            'fingerprint':meta['fingerprint'],'specification':spec,'original_state':task['state'],
            'source_record_sha256':task['source_record_sha256'],
            'case_recovery_claimed':False,'full_model_coverage_claimed':False}


def integrate_request(task,spec,meta,grid,model,info,output):
    """Call the unchanged native/Radau functions with the original complete grid."""
    require(task['state'] in ('unstarted','interrupted'), 'Do not rerun a completed or failed numerical request')
    output = Path(output)
    require(not output.exists() and not output.is_symlink(), 'Use a new request output')
    output.mkdir(parents=True)
    label, bid = task['label'], task['branch_id']
    require(label in labels_for(meta.get('reference_engine','roadrunner')), 'Unexpected integration label')
    request = meta['requests'][label]
    times = grid[grid<=spec['stop']]
    trains = [ResetTrain(**t) for t in spec['reset_trains']]
    outcome = {'request':request,'completed':False}
    record = {**task_identity(task,spec,meta),'integration':outcome,'trace':None,
              'status':'running','started_at':now()}
    report = output/'task.json'
    array = output/(bid+'-'+label+'.npz')
    write_json(report,record)
    began = time.monotonic()
    def progress(row):
        if row['completed_segments']%500==0:
            write_json(report,record)
            print(json.dumps({'task':task['index'],'segments':row['completed_segments'],
                              'last_interval':row['last_interval']}),flush=True)
    try:
        if label.startswith('scipy'):
            trace = original.scipy_protocol_trajectory(model,times,trains,**request,evidence=outcome,progress=progress)
            outcome['observables'] = list(trace.columns[1:])
        else:
            engine = meta.get('reference_engine','roadrunner')
            trace = original.protocol_trajectory(model,times,trains,engine,**request)
            outcome.update(completed=True,sample_count=len(times),observables=list(trace.columns[1:]),native_engine=engine)
        require(np.array_equal(trace.time.to_numpy(),times),'Observation times differ')
        temporary = array.with_name(array.stem+'.pending.npz')
        np.savez_compressed(temporary,times=times,values=trace.iloc[:,1:].to_numpy(),
                            observables=np.asarray(list(trace.columns[1:])))
        temporary.replace(array)
        saved = {'file':array.name,'sha256':digest(array)}
        load_saved(array,saved,times,info['observables'],outcome,label,request,trains,info['sha256'])
        record.update(trace=saved,status='completed')
    except Exception as error:
        outcome.update(completed=False,error=f'{type(error).__name__}: {error}')
        record['status'] = 'failed'
        if array.exists(): record['rejected_trace']={'file':array.name,'sha256':digest(array)}
    outcome['seconds'] = time.monotonic()-began
    record['finished_at'] = now()
    write_json(report,record)
    return record


def verify_task(task,spec,meta,grid,info,directory,*,terminal_job):
    directory = Path(directory)
    record = read(directory/'task.json')
    require(all(record.get(k)==v for k,v in task_identity(task,spec,meta).items()), 'Request output identity differs')
    label = task['label']; outcome = record['integration']; request = meta['requests'][label]
    require(outcome['request']==request and type(outcome['completed']) is bool, 'Request outcome differs')
    require(record['status'] in ('running','completed','failed'), 'Unknown request state')
    times = grid[grid<=spec['stop']]; trains = [ResetTrain(**t) for t in spec['reset_trains']]
    if record['status']=='completed':
        require(outcome['completed'] and isinstance(record['trace'],dict), 'Completed request lacks a full array')
        require(record['trace']['file']==task['branch_id']+'-'+label+'.npz', 'Unexpected trajectory path')
        if not label.startswith('scipy'):
            require(outcome.get('native_engine')==meta.get('reference_engine','roadrunner'), 'Native engine differs')
        trace = load_saved(directory/record['trace']['file'],record['trace'],times,info['observables'],
                           outcome,label,request,trains,info['sha256'])
        return record,trace
    require(outcome['completed'] is False and record['trace'] is None, 'Incomplete request contains a claimed full array')
    if record['status']=='failed': require(bool(outcome.get('error')), 'Failure diagnostic is missing')
    else: require(terminal_job, 'Live request is not terminal evidence')
    if 'rejected_trace' in record:
        rejected=record['rejected_trace']
        require(rejected['file']==task['branch_id']+'-'+label+'.npz'
                and digest(directory/rejected['file'])==rejected['sha256'],'Rejected payload differs')
    return record,None


def source_files(ctx):
    files = {'python/'+name:sha for name,sha in ctx['plan']['experiment']['implementation_sha256'].items()
             if not name.startswith('jaxkineticmodel/')}
    files.update({'python/'+str((INPUTS/name).relative_to(ROOT)):digest(INPUTS/name)
                  for name in (*partitions.SOURCE_FILES,'execution-plan.json')})
    own = [Path(__file__).relative_to(ROOT.parent).as_posix(),
           'python/scripts/collect_fuss_requests.py',WORKFLOW]
    own += ['python/'+str((BINDINGS/name).relative_to(ROOT)) for name in
            ('binding.json',*read(BINDINGS/'binding.json')['files'])]
    files.update({name:digest(ROOT.parent/name) for name in own})
    return files


def verify_source(ctx,revision):
    import hashlib
    require(bool(re.fullmatch('[0-9a-f]{40}',revision)), 'Exact runner revision required')
    require(subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()==revision,'Runner checkout differs')
    files=source_files(ctx)
    for name,expected in files.items():
        require(digest(ROOT.parent/name)==expected and hashlib.sha256(subprocess.check_output(
            ['git','show',revision+':'+name],cwd=ROOT)).hexdigest()==expected,'Runner source differs: '+name)
    return {'revision':revision,'file_sha256':files}


class GitHub:
    def api(self,endpoint):
        for attempt in range(3):
            try:
                result=subprocess.run(['gh','api',f'repos/{REPOSITORY}/{endpoint}'],capture_output=True,text=True,timeout=60)
                if result.returncode==0:return json.loads(result.stdout)
                reason=(result.stderr or f'gh exited {result.returncode}')[-2000:]
            except subprocess.TimeoutExpired:reason='Metadata request exceeded 60 seconds'
            if attempt<2:time.sleep(attempt+1)
        raise RuntimeError(f'Metadata request failed after three attempts: {endpoint}: {reason}')
    def jobs(self,run,attempt):
        result=[];page=1;total=None
        while True:
            data=self.api(f'actions/runs/{run}/attempts/{attempt}/jobs?per_page=25&page={page}')
            total=data['total_count'] if total is None else total
            require(type(total) is int and total>=0 and data['total_count']==total,'Job inventory changed')
            result.extend(data['jobs'])
            require(len(result)<=total and len({j['id'] for j in result})==len(result),'Duplicate job inventory')
            if len(result)==total:return result
            require(bool(data['jobs']),'Incomplete job inventory');page+=1


def bind_job(api,ctx,index,run_id,attempt,revision):
    run=api.api(f'actions/runs/{run_id}')
    require(run['id']==run_id and run['run_attempt']==attempt and run['head_sha']==revision
            and run['path']==WORKFLOW and run['event']=='workflow_dispatch','Runner workflow identity differs')
    jobs=api.jobs(run_id,attempt)
    gates=[j for j in jobs if j['name']=='validation']
    require(len(gates)==1 and gates[0]['run_id']==run_id and gates[0]['head_sha']==revision and gates[0]['run_attempt']==attempt
            and gates[0]['status']=='completed' and gates[0]['conclusion']=='success','Matching Linux gate must pass')
    matches=[j for j in jobs if j['name']==f'fuss-request-job-{index}']
    require(len(matches)==1,'Actual unique request job required')
    job=matches[0]
    require(job['run_id']==run_id and job['run_attempt']==attempt and job['head_sha']==revision
            and job['status']=='in_progress','Actual request job is not running')
    needed={ctx['plan']['tasks'][i]['original_partition'] for i in ctx['plan']['jobs'][index]['tasks']}
    parents=[p for p in ctx['parent']['partitions'] if p['shard_index'] in needed]
    captures={}
    for old_run in sorted({p['run_id'] for p in parents}):
        old=api.api(f'actions/runs/{old_run}')
        require(old['id']==old_run and old['status']=='completed' and old['head_sha']==PRODUCER
                and old['run_attempt']==1 and old['path']==WORKFLOW and old['event']=='workflow_dispatch',
                'Original parent run changed or is active')
        old_jobs=api.jobs(old_run,1)
        for parent in [p for p in parents if p['run_id']==old_run]:
            selected=[j for j in old_jobs if j['id']==parent['job_id']]
            require(len(selected)==1 and selected[0]['status']=='completed' and selected[0]['head_sha']==PRODUCER
                    and selected[0]['run_id']==old_run and selected[0]['run_attempt']==parent['run_attempt']
                    and selected[0]['name']==f'scipy-case-partition-{parent["shard_index"]}'
                    and selected[0]['conclusion']==parent['job_conclusion'],
                    'Original parent job is not terminal')
        captures[str(old_run)]={'run':old,'jobs':old_jobs}
    return run,job,{'matching_gate':gates[0],'original_parents':captures}


def run_job(index,output,api=None):
    ctx=context(); api=GitHub() if api is None else api
    require(type(index) is int and 0<=index<len(ctx['plan']['jobs']),'Invalid request job')
    run_id,attempt,revision=int(os.environ['GITHUB_RUN_ID']),int(os.environ['GITHUB_RUN_ATTEMPT']),os.environ['GITHUB_SHA']
    proof=verify_source(ctx,revision)
    output=Path(output);require(not output.exists() and not output.is_symlink(),'Use a new job output')
    output.mkdir(parents=True)
    descriptor=ctx['plan']['jobs'][index]
    execution={'schema':1,'repository':REPOSITORY,'run_id':run_id,'run_attempt':attempt,'head_sha':revision,
        'workflow_path':WORKFLOW,'job_index':index,'job_id':None,'job_descriptor':descriptor,
        'binding_sha256':BINDING_SHA,'full_scope':SCOPE,'source_proof':proof,'status':'preparing',
        'started_at':now(),'numerical_integration_started':False,'tasks':[],
        'case_recovery_claimed':False,'full_model_coverage_claimed':False}
    write_json(output/'execution.json',execution)
    try:
        run,job,evidence=bind_job(api,ctx,index,run_id,attempt,revision)
        # This exact environment check precedes every production integration.
        ctx=context(live_environment=True)
        execution.update(job_id=job['id'],run_evidence=run,binding_evidence=evidence,status='running')
        deadline=time.monotonic()+19200.
        for task_index in descriptor['tasks']:
            if time.monotonic()>=deadline:
                execution['status']='checkpointed';break
            task=ctx['plan']['tasks'][task_index]
            meta=partition_metadata(ctx['plan'],ctx['inventory'],task['original_partition'])
            branch_meta={**meta['experiment'],'fingerprint':meta['fingerprint']}
            execution.update(active_task=task_index,numerical_integration_started=True)
            write_json(output/'execution.json',execution)
            directory=output/'tasks'/str(task_index)
            record=integrate_request(task,ctx['inventory']['branches'][task['branch_id']],branch_meta,
                                     ctx['grid'],ctx['model'],ctx['info'],directory)
            execution['tasks'].append({'index':task_index,'status':record['status'],
                                       'report_sha256':digest(directory/'task.json')})
            write_json(output/'execution.json',execution)
        else:
            execution['status']='completed' if all(t['status']=='completed' for t in execution['tasks']) else 'failed'
        execution.pop('active_task',None)
    except Exception as error:
        execution.update(status='failed' if execution['numerical_integration_started'] else 'preparation_failed',
                         error=f'{type(error).__name__}: {error}')
        raise
    finally:
        execution['finished_at']=now();write_json(output/'execution.json',execution)
    return execution


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation',choices=['check','select','compute'])
    parser.add_argument('--job-indices',default='[0,54]')
    parser.add_argument('--job',type=int)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if args.operation=='compute':
        require(args.job is not None and args.output is not None,'Job and output required')
        result=run_job(args.job,args.output)
        print(json.dumps({'job':args.job,'status':result['status'],'case_recovery_claimed':False}))
        return 0 if result['status']=='completed' else 2
    ctx=context()
    if args.operation=='select': print('indices='+json.dumps(select_jobs(ctx,args.job_indices)))
    else: print(json.dumps({'full_scope':SCOPE,'preserved_arrays':1785,'remaining_requests':3451,
                           'scheduled_jobs':1801,'numerical_integrations_performed':0}))
    return 0


if __name__=='__main__': sys.exit(main())
