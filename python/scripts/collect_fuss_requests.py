"""Collect fixed Fuss request jobs and assemble complete original case inputs.

No integration or dispatch occurs here. A terminal job can be collected while
other jobs in its workflow remain queued. Unsubmitted, missing and interrupted
requests remain incomplete; only the original complete-case auditor can make
a selected-case claim. This first-generation collector rejects duplicate jobs
and reruns. A later continuation must explicitly retain their completed tasks.
"""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from grn_memory.breaking_audit import require
from grn_memory.catalog_validation import comparison
from grn_memory.native_protocols import ResetTrain
from grn_memory.scipy_breaking_recovery import ACCEPTANCE
from scripts import fuss_request_runner as worker
from scripts import audit_scipy_case_partitions as auditor

read, write_json, digest = worker.read, worker.write_json, worker.digest


def selection_header(revision):
    return {'schema': 1, 'repository': worker.REPOSITORY,
            'binding_sha256': worker.BINDING_SHA, 'full_scope': worker.SCOPE,
            'source_revision': revision, 'submissions': []}


def validate_selection(ctx, selection, proof):
    expected = selection_header(proof['revision'])
    require(all(selection.get(k) == v for k, v in expected.items() if k != 'submissions'),
            'Collection source or full scope differs')
    require(isinstance(selection['submissions'], list), 'Explicit submissions required')
    jobs, runs, actual_ids = set(), set(), set()
    for submission in selection['submissions']:
        require(type(submission['run_id']) is int and submission['run_id'] > 0
                and type(submission['run_attempt']) is int and submission['run_attempt'] == 1,
                'First-attempt submission required; reruns need explicit continuation ancestry')
        require(submission['run_id'] not in runs, 'Duplicate submitted run')
        runs.add(submission['run_id'])
        indices = worker.select_jobs(ctx, json.dumps(submission['job_indices']))
        require(submission['job_indices'] == indices and not jobs.intersection(indices),
                'Duplicate or reordered job selection; completed outputs must be reused')
        require(set(submission['job_ids']) == {str(i) for i in indices}, 'Actual job binding missing')
        ids = list(submission['job_ids'].values())
        require(all(type(i) is int and i > 0 for i in ids) and len(set(ids)) == len(ids)
                and not actual_ids.intersection(ids), 'Duplicate or invalid actual job ID')
        jobs.update(indices); actual_ids.update(ids)
    return jobs


def validate_run(submission, run, jobs, revision):
    require(run['id'] == submission['run_id'] and run['run_attempt'] == submission['run_attempt']
            and run['head_sha'] == revision and run['path'] == worker.WORKFLOW
            and run['event'] == 'workflow_dispatch', 'Workflow identity differs')
    require(len({j['id'] for j in jobs}) == len(jobs), 'Duplicate API job')
    for job in jobs:
        require(job['run_id'] == run['id'] and job['run_attempt'] == submission['run_attempt']
                and job['head_sha'] == revision, 'Actual job source or attempt differs')
    gates = [j for j in jobs if j['name'] == 'validation']
    require(len(gates) == 1 and gates[0]['status'] == 'completed'
            and gates[0]['conclusion'] == 'success', 'Matching Linux gate must pass')
    actual = {j['name']: j for j in jobs if j['name'] != 'validation'}
    require(len(actual) == len(jobs)-1 and set(actual) == {
        f'fuss-request-job-{i}' for i in submission['job_indices']}, 'Actual matrix differs from declared selection')
    for index in submission['job_indices']:
        require(actual[f'fuss-request-job-{index}']['id'] == submission['job_ids'][str(index)],
                'Selected actual job changed')
    return gates[0]


def bind_submission(ctx, api, run_id, indices, revision):
    """Bind one accepted run once its actual matrix exists; never dispatch it."""
    indices = worker.select_jobs(ctx, json.dumps(indices))
    run = api.api(f'actions/runs/{run_id}')
    jobs = api.jobs(run_id, 1)
    named = {j['name']: j['id'] for j in jobs}
    require(all(f'fuss-request-job-{i}' in named for i in indices), 'Actual matrix not available yet')
    result = {'run_id': run_id, 'run_attempt': 1, 'job_indices': indices,
              'job_ids': {str(i): named[f'fuss-request-job-{i}'] for i in indices}}
    validate_run(result, run, jobs, revision)
    return result


def validate_artifact(artifact, run, job, index):
    require(job['status'] == 'completed' and job['completed_at'] and job['started_at'],
            'Only a terminal selected job can supply an artifact')
    require(artifact['name'] == f'fuss-requests-job-{index}-attempt-{job["run_attempt"]}'
            and artifact['expired'] is False and artifact['workflow_run']['id'] == run['id']
            and artifact['workflow_run']['head_sha'] == run['head_sha'], 'Artifact identity differs')
    require(type(artifact['id']) is int and artifact['id'] > 0
            and type(artifact['size_in_bytes']) is int and artifact['size_in_bytes'] > 0
            and re.fullmatch(r'sha256:[0-9a-f]{64}', artifact.get('digest', '')),
            'Original archive size and SHA-256 required')
    stamps = [datetime.fromisoformat(s) for s in
              (job['started_at'], artifact['created_at'], job['completed_at'])]
    require(all(s.tzinfo is not None for s in stamps) and stamps[0] <= stamps[1] <= stamps[2],
            'Artifact is outside the bound job attempt')


def allowed_files(ctx, index):
    names = {'execution.json'}
    for task_index in ctx['plan']['jobs'][index]['tasks']:
        task = ctx['plan']['tasks'][task_index]
        prefix = f'tasks/{task_index}/'
        names.update((prefix+'task.json', prefix+task['branch_id']+'-'+task['label']+'.npz'))
    return names


def inspect_archive(archive, allowed):
    """Validate members before extraction, including normalized aliases and types."""
    files, names = set(), set()
    directories = {str(p) for name in allowed for p in PurePosixPath(name).parents if str(p) != '.'}
    with zipfile.ZipFile(archive) as stream:
        for entry in stream.infolist():
            name = entry.filename.rstrip('/') if entry.is_dir() else entry.filename
            path = PurePosixPath(name)
            mode = stat.S_IFMT(entry.external_attr >> 16)
            require(name and '\\' not in name and not path.is_absolute() and '..' not in path.parts
                    and str(path) == name and name not in names
                    and mode in (0, stat.S_IFREG, stat.S_IFDIR)
                    and not (entry.flag_bits & 1), 'Unsafe, duplicate or nonregular artifact member')
            require((name in directories and mode != stat.S_IFREG) if entry.is_dir()
                    else (name in allowed and mode != stat.S_IFDIR), 'Unexpected artifact member: '+name)
            names.add(name)
            if not entry.is_dir(): files.add(name)
    require('execution.json' in files, 'Execution report missing')
    return files


def extract_verified(archive, artifact, output, allowed):
    """Retain the original ZIP and bind every extracted byte to it on every call."""
    archive, output = Path(archive), Path(output)
    require(not archive.is_symlink() and archive.is_file()
            and archive.stat().st_size == artifact['size_in_bytes']
            and 'sha256:'+digest(archive) == artifact['digest'], 'Original ZIP bytes differ')
    names = inspect_archive(archive, allowed)
    require(not output.is_symlink(), 'Symlink evidence root')
    if not output.exists():
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='fuss-extract-', dir=output.parent) as temporary:
            staging = Path(temporary)/'evidence'
            with zipfile.ZipFile(archive) as stream: stream.extractall(staging)
            staging.rename(output)
    entries = list(output.rglob('*'))
    require(all(not p.is_symlink() and (p.is_file() or p.is_dir()) for p in entries), 'Nonregular extracted evidence')
    require({str(p.relative_to(output)) for p in entries if p.is_file()} == names,
            'Extracted file inventory differs')
    hashes = {}
    with zipfile.ZipFile(archive) as stream:
        for name in sorted(names):
            sha = hashlib.sha256()
            with stream.open(name) as source:
                for chunk in iter(lambda: source.read(1024*1024), b''): sha.update(chunk)
            require(digest(output/name) == sha.hexdigest(), 'Extracted artifact bytes differ')
            hashes[name] = sha.hexdigest()
    return hashes


def validate_execution_binding(ctx, execution, run, job, gate, index, proof):
    expected = {'schema': 1, 'repository': worker.REPOSITORY, 'run_id': run['id'],
                'run_attempt': job['run_attempt'], 'head_sha': run['head_sha'],
                'workflow_path': worker.WORKFLOW, 'job_index': index,
                'job_descriptor': ctx['plan']['jobs'][index], 'binding_sha256': worker.BINDING_SHA,
                'full_scope': worker.SCOPE, 'source_proof': proof,
                'case_recovery_claimed': False, 'full_model_coverage_claimed': False}
    require(all(execution.get(k) == v for k,v in expected.items()), 'Execution source or request identity differs')
    require(type(execution['numerical_integration_started']) is bool, 'Invalid integration-start flag')
    require(execution['status'] in ('preparing', 'preparation_failed', 'running', 'checkpointed', 'completed', 'failed'),
            'Unknown execution state')
    if execution['job_id'] is None:
        require(execution['numerical_integration_started'] is False
                and execution['status'] in ('preparing', 'preparation_failed'), 'Unbound numerical payload')
        return
    require(execution['job_id'] == job['id'], 'Execution actual job differs')
    saved_run = execution['run_evidence']
    require(all(saved_run[k] == run[k] for k in ('id','run_attempt','head_sha','path','event')),
            'Captured execution run differs')
    binding = execution['binding_evidence']
    require(all(binding['matching_gate'][k] == gate[k] for k in
                ('id','run_id','run_attempt','head_sha','name','status','conclusion')), 'Captured gate differs')
    needed = {ctx['plan']['tasks'][i]['original_partition'] for i in ctx['plan']['jobs'][index]['tasks']}
    parents = [p for p in ctx['parent']['partitions'] if p['shard_index'] in needed]
    require(set(binding['original_parents']) == {str(p['run_id']) for p in parents}, 'Original parent capture missing')
    for parent in parents:
        captured = binding['original_parents'][str(parent['run_id'])]
        old = captured['run']
        require(old['id'] == parent['run_id'] and old['head_sha'] == worker.PRODUCER
                and old['run_attempt'] == parent['run_attempt'] == 1 and old['status'] == 'completed'
                and old['path'] == worker.WORKFLOW and old['event'] == 'workflow_dispatch', 'Original parent run differs')
        matches = [j for j in captured['jobs'] if j['id'] == parent['job_id']]
        require(len(matches) == 1, 'Original parent job missing or duplicated')
        old_job = matches[0]
        require(old_job['run_id'] == old['id'] and old_job['run_attempt'] == 1
                and old_job['head_sha'] == worker.PRODUCER and old_job['status'] == 'completed'
                and old_job['conclusion'] == parent['job_conclusion']
                and old_job['name'] == f'scipy-case-partition-{parent["shard_index"]}', 'Original parent job differs')


def branch_metadata(ctx, task):
    meta = worker.partition_metadata(ctx['plan'], ctx['inventory'], task['original_partition'])
    return {**meta['experiment'], 'fingerprint': meta['fingerprint']}


def verify_output(ctx, directory, hashes, run, job, gate, index, proof):
    directory = Path(directory)
    execution = read(directory/'execution.json')
    validate_execution_binding(ctx, execution, run, job, gate, index, proof)
    wanted = ctx['plan']['jobs'][index]['tasks']
    reports = execution['tasks']
    require(isinstance(reports, list) and [r['index'] for r in reports] == wanted[:len(reports)],
            'Reported requests are not the fixed job prefix')
    active = execution.get('active_task')
    possibilities = ([wanted[len(reports)]] if len(reports) < len(wanted) else [])
    if reports: possibilities.append(reports[-1]['index'])
    require(active is None or type(active) is int and active in possibilities, 'Unexpected active request')
    reported = {r['index']: r for r in reports}
    actual = {int(name.split('/')[1]) for name in hashes if name.startswith('tasks/')}
    permitted = set(reported) | ({active} if active is not None else set())
    require(actual <= permitted and set(reported) <= actual, 'Unreported or missing task payload')
    if not execution['numerical_integration_started']:
        require(not actual and not reports and active is None and set(hashes) == {'execution.json'},
                'Preparation diagnostic contains numerical payload')
    else: require(execution['job_id'] == job['id'], 'Unbound numerical payload')
    outcomes = []
    for task_index in wanted:
        task = ctx['plan']['tasks'][task_index]
        prefix = f'tasks/{task_index}/'
        if prefix+'task.json' not in hashes:
            require(not any(name.startswith(prefix) for name in hashes), 'Array without task report')
            outcomes.append({'index': task_index, 'status': 'unstarted'}); continue
        record, trace = worker.verify_task(task, ctx['inventory']['branches'][task['branch_id']],
            branch_metadata(ctx, task), ctx['grid'], ctx['info'], directory/prefix, terminal_job=True)
        if record['status'] != 'running':
            spec = ctx['inventory']['branches'][task['branch_id']]
            auditor.check_outcome(record['integration'],task['label'],
                branch_metadata(ctx,task)['requests'][task['label']],ctx['grid'][ctx['grid']<=spec['stop']],
                ctx['info']['observables'],[ResetTrain(**t) for t in spec['reset_trains']],ctx['info']['sha256'])
        if task_index in reported:
            require(reported[task_index] == {'index': task_index, 'status': record['status'],
                    'report_sha256': hashes[prefix+'task.json']}, 'Reported task status or digest differs')
        elif record['status'] not in ('running','completed','failed'):
            raise ValueError('Unknown active task state')
        status = 'interrupted' if record['status'] == 'running' else record['status']
        require(status != 'completed' or trace is not None, 'Complete request lacks verified trajectory')
        row = {'index': task_index, 'status': status, 'directory': str(directory/prefix),
               'report_sha256': hashes[prefix+'task.json']}
        array = prefix+task['branch_id']+'-'+task['label']+'.npz'
        if array in hashes and not record.get('trace') and not record.get('rejected_trace'):
            # A hard kill can occur after the atomic NPZ rename but before task.json.
            require(status == 'interrupted', 'Unclaimed array on final request')
            row['unclaimed_array_sha256'] = hashes[array]
        if record.get('trace'): row['trace'] = record['trace']
        outcomes.append(row)
    statuses = [r['status'] for r in outcomes]
    if execution['status'] == 'completed':
        require(len(reports) == len(wanted) and all(s == 'completed' for s in statuses) and active is None,
                'Completed execution has unfinished tasks')
    return {'job_index': index, 'job_id': job['id'], 'run_id': run['id'], 'run_attempt': job['run_attempt'],
            'head_sha': run['head_sha'], 'job_conclusion': job['conclusion'],
            'execution_status': execution['status'], 'tasks': outcomes,
            'verified_complete_arrays': statuses.count('completed'),
            'case_recovery_claimed': False, 'full_model_coverage_claimed': False}


class GitHub(worker.GitHub):
    def artifacts(self, run_id):
        rows, total, page = [], None, 1
        while True:
            data = self.api(f'actions/runs/{run_id}/artifacts?per_page=100&page={page}')
            total = data['total_count'] if total is None else total
            require(type(total) is int and total >= 0 and data['total_count'] == total, 'Artifact inventory changed')
            rows.extend(data['artifacts'])
            require(len(rows) <= total and len({a['id'] for a in rows}) == len(rows), 'Duplicate artifact inventory')
            if len(rows) == total: return rows
            require(bool(data['artifacts']), 'Incomplete artifact inventory'); page += 1

    def download(self, artifact_id, path):
        with path.open('xb') as stream:
            subprocess.run(['gh','api','--allow-escape-sequences',
                f'repos/{worker.REPOSITORY}/actions/artifacts/{artifact_id}/zip'],
                stdout=stream, stderr=subprocess.PIPE, check=True)


def collect(ctx, selection, proof, api, output, archive_root):
    """New snapshots reuse only hash-verified original archives; no blind retry."""
    selected = validate_selection(ctx, selection, proof)
    output, archive_root = Path(output), Path(archive_root)
    require(not output.exists() and not output.is_symlink(), 'Use a new collection snapshot')
    output.mkdir(parents=True); archive_root.mkdir(parents=True, exist_ok=True)
    write_json(output/'selection.json', selection)
    collected, pending, missing, errors = [], [], [], []
    for submission in selection['submissions']:
        rid = submission['run_id']
        run, jobs, artifacts = api.api(f'actions/runs/{rid}'), api.jobs(rid,1), api.artifacts(rid)
        snapshots = output/'api'/str(rid)
        for name, value in [('run',run),('jobs',jobs),('artifacts',artifacts)]: write_json(snapshots/(name+'.json'),value)
        gate = validate_run(submission, run, jobs, proof['revision'])
        by_id = {j['id']: j for j in jobs}
        for index in submission['job_indices']:
            job = by_id[submission['job_ids'][str(index)]]
            if job['status'] != 'completed': pending.append(index); continue
            matches = [a for a in artifacts if a['name'] == f'fuss-requests-job-{index}-attempt-1']
            if not matches: missing.append(index); continue
            try:
                require(len(matches) == 1, 'Ambiguous artifact')
                artifact = matches[0]; validate_artifact(artifact, run, job, index)
                archive = archive_root/f'artifact-{artifact["id"]}.zip'
                if not archive.exists():
                    with tempfile.TemporaryDirectory(prefix='fuss-download-', dir=archive_root) as temporary:
                        temporary_zip = Path(temporary)/'download.zip'
                        api.download(artifact['id'], temporary_zip)
                        require(temporary_zip.stat().st_size == artifact['size_in_bytes']
                                and 'sha256:'+digest(temporary_zip) == artifact['digest'], 'Downloaded ZIP differs')
                        temporary_zip.rename(archive)
                directory = output/'evidence'/f'artifact-{artifact["id"]}'
                hashes = extract_verified(archive, artifact, directory, allowed_files(ctx,index))
                result = verify_output(ctx,directory,hashes,run,job,gate,index,proof)
                result.update(archive=str(archive), archive_sha256=artifact['digest'],
                    archive_bytes=artifact['size_in_bytes'], artifact_id=artifact['id'], evidence_sha256=hashes)
                collected.append(result)
                write_json(output/'verified'/f'job-{index}.json', result)
            except (ValueError, KeyError, OSError, zipfile.BadZipFile) as error:
                errors.append({'job_index':index, 'error':f'{type(error).__name__}: {error}'})
    unsubmitted = sorted(set(range(len(ctx['plan']['jobs']))) - selected)
    states = Counter(t['status'] for row in collected for t in row['tasks'])
    ready = not (unsubmitted or pending or missing or errors) and sum(states.values()) == ctx['plan']['required_new_tasks'] \
        and set(states) <= {'completed','failed'}
    result = {'schema':1, 'checked_at':worker.now(), 'binding_sha256':worker.BINDING_SHA,
              'full_scope':worker.SCOPE, 'source_proof':proof, 'selection_sha256':digest(output/'selection.json'),
              'original_complete_arrays_bound':ctx['plan']['preserved_complete_arrays'],
              'new_task_states':dict(states), 'ready_for_complete_case_assembly':ready,
              'unsubmitted_jobs':unsubmitted, 'pending_jobs':pending, 'missing_artifacts':missing,
              'verification_errors':errors, 'jobs':collected,
              'original_arrays_reaudited':False, 'case_recovery_claimed':False,
              'full_model_coverage_claimed':False, 'numerical_integrations_performed':0, 'workflows_dispatched':0}
    write_json(output/'collection.json', result)
    return result


def link_verified(source, destination, sha):
    source, destination = Path(source), Path(destination)
    require(not source.is_symlink() and digest(source) == sha, 'Retained source bytes differ')
    require(not destination.exists() and not destination.is_symlink(), 'Assembly output already exists')
    try: os.link(source,destination)
    except OSError: shutil.copyfile(source,destination)
    require(digest(destination) == sha, 'Assembled bytes differ')


def assemble_branch(ctx, bid, meta, original_directory, new_tasks, output):
    """Merge verified final requests, preserving original records and histories."""
    spec, info, grid = ctx['inventory']['branches'][bid], ctx['info'], ctx['grid']
    tasks = [t for t in ctx['plan']['tasks'] if t['branch_id'] == bid]
    require({t['label'] for t in tasks} == set(worker.LABELS) and len(tasks) == 4, 'Full branch request union required')
    prior, provenance = None, {'original_record':None, 'requests':{}}
    shas = {t['source_record_sha256'] for t in tasks}
    require(len(shas) == 1, 'Original branch record identities differ')
    sha = next(iter(shas))
    if sha is not None:
        path = Path(original_directory)/(bid+'.json')
        require(not path.is_symlink() and digest(path) == sha, 'Original branch record changed')
        prior = read(path)
        require(prior['record_id'] == bid and prior['specification'] == spec
                and prior['fingerprint'] == meta['fingerprint'] and prior['case_recovery_claimed'] is False,
                'Original branch identity differs')
        provenance['original_record'] = {'path':str(path),'sha256':sha}
    record = {'record_id':bid, 'specification':spec, 'fingerprint':meta['fingerprint'],
              'integrations':{}, 'traces':{}, 'comparisons':{}, 'case_recovery_claimed':False}
    if prior and prior.get('previous_incomplete_attempts'):
        record['previous_incomplete_attempts'] = deepcopy(prior['previous_incomplete_attempts'])
    traces = {}; times = grid[grid <= spec['stop']]; trains = [ResetTrain(**t) for t in spec['reset_trains']]
    for task in tasks:
        label = task['label']
        if task['state'] == 'completed':
            require(prior is not None and task['index'] not in new_tasks, 'Completed original request must be reused')
            outcome, saved = prior['integrations'][label], prior['traces'][label]
            require(saved == task['complete_array'] and outcome['completed'] is True, 'Original full array identity differs')
            if not label.startswith('scipy'): require(outcome['native_engine'] == 'copasi', 'Original native engine differs')
            directory = Path(original_directory)
            trace = worker.load_saved(directory/saved['file'],saved,times,info['observables'],outcome,label,
                                       meta['experiment']['requests'][label],trains,info['sha256'])
            provenance['requests'][label] = {'kind':'original','record_sha256':sha,'trace':saved}
        else:
            require(task['index'] in new_tasks, 'Missing or unsubmitted request cannot be assembled')
            row = new_tasks[task['index']]
            require(row['status'] in ('completed','failed'), 'Interrupted request cannot complete an experiment')
            directory = Path(row['directory'])
            require(digest(directory/'task.json') == row['report_sha256'], 'Collected request changed')
            report, trace = worker.verify_task(task,spec,{**meta['experiment'],'fingerprint':meta['fingerprint']},
                                               grid,info,directory,terminal_job=True)
            require(report['status'] == row['status'], 'Collected outcome changed')
            outcome, saved = report['integration'], report['trace']
            provenance['requests'][label] = {'kind':'request_job','task_index':task['index'],
                'directory':str(directory),'report_sha256':row['report_sha256']}
            if prior and label in prior['integrations']:
                record.setdefault('previous_incomplete_attempts',{}).setdefault(label,[]).append(
                    deepcopy(prior['integrations'][label]))
        record['integrations'][label] = deepcopy(outcome)
        if trace is not None:
            link_verified(directory/saved['file'],output/saved['file'],saved['sha256'])
            record['traces'][label] = deepcopy(saved); traces[label] = trace
    record['comparisons'] = {a+'_vs_'+b:comparison(traces[a],traces[b],**ACCEPTANCE)
        for i,a in enumerate(worker.LABELS) for b in worker.LABELS[i+1:] if a in traces and b in traces}
    record['status'] = ('incomplete' if len(record['comparisons']) != 6 else
                       'confirmed' if all(c['passed'] for c in record['comparisons'].values()) else 'mismatch')
    write_json(output/(bid+'.json'),record)
    return {'record_id':bid,'file':bid+'.json','sha256':digest(output/(bid+'.json')),'status':record['status']}, provenance


def assemble(ctx, collection, output):
    """Called only on a freshly collected, source-verified complete task union."""
    require(collection['ready_for_complete_case_assembly'] is True, 'Complete request collection required')
    require(not any(collection[k] for k in ('unsubmitted_jobs','pending_jobs','missing_artifacts','verification_errors')),
            'Unfinished collection cannot be assembled')
    rows = [t for job in collection['jobs'] for t in job['tasks']]
    new_tasks = {t['index']:t for t in rows}
    require(len(new_tasks) == len(rows) == ctx['plan']['required_new_tasks']
            and set(new_tasks) == {t['index'] for t in ctx['plan']['tasks'] if t['state'] != 'completed'}
            and all(t['status'] in ('completed','failed') for t in rows), 'Full final request union required')
    output = Path(output)
    require(not output.exists() and not output.is_symlink(), 'Use a new assembly output')
    output.mkdir(parents=True)
    provenance, directories = {}, []
    for parent in sorted(ctx['parent']['partitions'],key=lambda p:p['shard_index']):
        index = parent['shard_index']; directory = output/f'partition-{index}'; directory.mkdir()
        original = Path(parent['directory'])
        require(digest(original/'report.json') == parent['report_sha256'], 'Original partition report changed')
        meta = worker.partition_metadata(ctx['plan'],ctx['inventory'],index)
        require(read(original/'report.json')['metadata'] == meta, 'Original partition metadata differs')
        for name in (*worker.partitions.SOURCE_FILES,'execution-plan.json'):
            require(digest(original/name) == digest(worker.INPUTS/name), 'Original input bytes changed')
            link_verified(worker.INPUTS/name,directory/name,digest(worker.INPUTS/name))
        write_json(directory/'inventory.json',ctx['inventory'])
        entries = []
        for bid in meta['selected_branch_ids']:
            entry, source = assemble_branch(ctx,bid,meta,original,new_tasks,directory)
            entries.append(entry); provenance[bid] = source
        report = {'metadata':meta,'producer_revision':collection['source_proof']['revision'],
            'original_numerical_producer':worker.PRODUCER,'assembly_only':True,'numerical_integrations_performed':0,
            'status':'completed','complete_selected_inventory':True,'branches':entries,
            'confirmed_branches':sum(e['status']=='confirmed' for e in entries),
            'case_recovery_claimed':False,'full_model_coverage_claimed':False}
        write_json(directory/'report.json',report); directories.append(directory)
    write_json(output/'assembly-provenance.json',{'binding_sha256':worker.BINDING_SHA,
        'source_proof':collection['source_proof'],'original_collection_sha256':digest(worker.BINDINGS/'parent-collection.json'),
        'collected_jobs':collection['jobs'],'branches':provenance,'numerical_integrations_performed':0})
    result = auditor.audit(directories)
    write_json(output/'case-audit.json',result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation',choices=['bind','collect'])
    parser.add_argument('--selection',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--archives',type=Path)
    parser.add_argument('--assemble',action='store_true')
    args = parser.parse_args()
    ctx = worker.context()
    revision = subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    proof = worker.verify_source(ctx,revision); api = GitHub()
    selection = read(args.selection)
    if args.operation == 'bind':
        require(not args.output.exists(), 'Use a new bound selection')
        require(selection['source_revision'] == revision, 'Requested source revision differs')
        bound = selection_header(revision)
        for row in selection['submissions']:
            bound['submissions'].append(bind_submission(ctx,api,row['run_id'],row['job_indices'],revision))
        validate_selection(ctx,bound,proof); write_json(args.output,bound)
        return 0
    require(args.archives is not None,'Original archive directory required')
    result = collect(ctx,selection,proof,api,args.output,args.archives)
    if args.assemble and result['ready_for_complete_case_assembly']:
        audit = assemble(ctx,result,args.output/'assembly')
        print(json.dumps({'selected_cases':audit['selected_cases'],'recovered_selected_cases':audit['recovered_selected_cases']}))
    print(json.dumps({k:result[k] for k in ('new_task_states','ready_for_complete_case_assembly','verification_errors')}))
    return 2 if result['verification_errors'] else 0


if __name__ == '__main__': sys.exit(main())
