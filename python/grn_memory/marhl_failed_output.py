"""Recover only the five failed Marhl preparation tasks with verified absent outputs.

Numerical sources, environments, task indices and observation grids are frozen.
This wrapper records missing-output provenance and supports exact later resumes.
"""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time

from . import marhl_collection as collection, marhl_cloud as cloud, marhl_precision as work
from .marhl_precision import digest, read, require, write_json

ROOT = work.ROOT
WORKFLOW = '.github/workflows/marhl-precision-collection.yml'
BINDINGS = ROOT/'results/catalog-breaking-marhl-failed-output-20261129'
BINDING_SHA = '418f87a2f95c6481eb40e5cdd5dd0bbcf33e4ac50f87d431a66e11ee944b1d12'
KIND = 'failed_output'
RECOVERY_FIELDS = {'recovery_revision', 'missing_output_parent', 'recovery_kind'}


class GitHub(cloud.GitHub):
    """Bounded retries for read-only metadata; preserve the final API error."""

    def api(self, endpoint):
        for attempt in range(3):
            try:
                result = subprocess.run(['gh', 'api', f'repos/{self.repository}/{endpoint}'],
                                        capture_output=True, text=True, timeout=60)
                if result.returncode == 0:
                    return json.loads(result.stdout)
                reason = (result.stderr or f'gh exited {result.returncode}').strip()[-2000:]
            except subprocess.TimeoutExpired:
                reason = 'Metadata request exceeded 60 seconds'
            if attempt < 2:
                time.sleep(attempt + 1)
        raise RuntimeError(f'GitHub metadata request failed after three attempts: {endpoint}: {reason}')

    def rows(self, endpoint, field):
        rows, page, total = [], 1, None
        while True:
            data = self.api(endpoint + f'?per_page=25&page={page}')
            require(type(data.get('total_count')) is int and data['total_count'] >= 0
                    and isinstance(data.get(field), list), 'Invalid paginated GitHub inventory')
            total = data['total_count'] if total is None else total
            require(data['total_count'] == total, 'GitHub inventory changed during pagination')
            rows.extend(data[field])
            require(len(rows) <= total and len({row['id'] for row in rows}) == len(rows),
                    'Duplicate or oversized GitHub inventory')
            if len(rows) == total:
                return rows
            require(bool(data[field]), 'Incomplete GitHub inventory')
            page += 1


def validate_missing_parent(run, job, artifacts, row):
    require(run['id'] == row['run_id'] and run['run_attempt'] == row['run_attempt']
            and run['head_sha'] == collection.PRODUCER and run['path'] == cloud.WORKFLOW
            and run['event'] == 'workflow_dispatch', 'Missing-output parent run differs')
    require(job['id'] == row['job_id'] and job['run_id'] == row['run_id']
            and job['run_attempt'] == row['run_attempt'] and job['head_sha'] == collection.PRODUCER
            and job['name'] == cloud.job_name(row['index']) and job['status'] == 'completed'
            and job['conclusion'] == 'failure' and job['completed_at']
            and job['runner_id'] > 0
            and any(step['name'] == 'Verify, restore and compute the full original trajectory'
                    and step['conclusion'] == 'failure' for step in job['steps']),
            'Parent is not the selected failed preparation job')
    require(not any(a['name'] == row['artifact_name'] for a in artifacts),
            'Parent output exists; use verified checkpoint continuation instead')


def pinned_parent(row):
    return collection.snapshot(BINDINGS/'parents', row['run_id'], row['run_attempt'])


def context():
    require(not (BINDINGS/'binding.json').is_symlink() and digest(BINDINGS/'binding.json') == BINDING_SHA,
            'Pinned missing-output binding differs')
    binding = read(BINDINGS/'binding.json')
    require(binding['schema'] == 1 and binding['original_producer'] == collection.PRODUCER
            and binding['full_task_count'] == 1520, 'Recovery source or full scope differs')
    for name, sha in binding['files'].items():
        path = (BINDINGS/name).resolve()
        require(path.is_relative_to(BINDINGS.resolve()) and not (BINDINGS/name).is_symlink()
                and digest(path) == sha, 'Pinned recovery input differs: '+name)
    plan, inventory = collection.context()
    selection = collection.validate_selection(read(BINDINGS/'selection.json'), plan)
    missing = read(BINDINGS/'missing-output-plan.json')
    rows = {r['original_binding']['index']: r['original_binding'] for r in missing['records']}
    require(len(rows) == 5 and sorted(rows) == binding['indices'], 'All five missing-output tasks required')
    for index, row in rows.items():
        require(row == selection['selected'][index], 'Missing-output task selection differs')
        run, jobs, artifacts, _ = pinned_parent(row)
        require(row == collection.task_binding(index, row['batch'], run, jobs), 'Original parent job binding differs')
        validate_missing_parent(run, next(j for j in jobs if j['id'] == row['job_id']), artifacts, row)
        record = next(item for item in missing['records'] if item['original_binding']['index'] == index)
        log = read(BINDINGS/record['job_log'])
        require(log['job_id'] == row['job_id']
                and digest(BINDINGS/record['job_log']) == record['job_log_sha256']
                and 'run, job = binding(github, run_id, index, terminal=False)' in log['log']
                and 'subprocess.CalledProcessError:' in log['log']
                and 'work.run_task(' not in log['log'], 'Pinned preparation-failure log differs')
    return {'plan': plan, 'inventory': inventory, 'rows': rows, 'binding': binding}


def source_files():
    files = cloud.source_files()
    own = ['python/grn_memory/marhl_failed_output.py', 'python/grn_memory/marhl_collection.py',
           'python/scripts/run_marhl_failed_output.py', WORKFLOW]
    own += ['python/'+(BINDINGS/name).relative_to(ROOT).as_posix()
            for name in ['binding.json', *read(BINDINGS/'binding.json')['files']]]
    files.update({name: digest(ROOT.parent/name) for name in own})
    return files


@lru_cache(None)
def source_at_revision(revision):
    require(bool(re.fullmatch('[0-9a-f]{40}', revision)), 'Exact recovery revision required')
    files = {name: hashlib.sha256(subprocess.check_output(['git', 'show', revision+':'+name],
                cwd=ROOT.parent)).hexdigest() for name in source_files()}
    require(all(files[name] == sha for name, sha in cloud.source_files().items()),
            'Recovery revision changes frozen numerical or original cloud sources')
    return files


def verify_current_source(revision):
    require(subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT.parent, text=True).strip() == revision,
            'Recovery checkout differs from the workflow')
    require(source_files() == source_at_revision(revision), 'Uncommitted recovery source differs')


def validate_row(row, ctx=None, *, kind=KIND):
    adapter = collection.recovery_adapter(kind)
    ctx = adapter.context() if ctx is None else ctx
    require(row.get('recovery_kind') == kind, 'Recovery kind differs')
    require(type(row.get('recovery_revision')) is str
            and bool(re.fullmatch('[0-9a-f]{40}', row['recovery_revision'])), 'Invalid recovery source revision')
    require(row['index'] in ctx['rows'] and row['missing_output_parent'] == ctx['rows'][row['index']],
            'Recovery changed its original missing-output parent')
    previous = row.get('previous')
    require(previous is None or previous.get('recovery_revision') == row['recovery_revision']
            and previous.get('missing_output_parent') == row['missing_output_parent']
            and previous.get('recovery_kind') == kind,
            'Recovery checkpoint ancestry differs')


def verify_execution(execution, row, plan, *, kind=KIND):
    adapter = collection.recovery_adapter(kind)
    adapter.validate_row(row)
    revision = row['recovery_revision']
    preparation_failed = execution.get('status') == 'preparation_failed'
    expected = {'schema': 1, 'repository': collection.REPOSITORY, 'run_id': row['run_id'],
        'run_attempt': row['run_attempt'], 'job_id': None if preparation_failed else row['job_id'], 'head_sha': revision,
        'workflow_path': WORKFLOW, 'task_index': row['index'], 'batch': row['batch'],
        'task_count': plan['task_count'], 'plan_sha256': collection.PLAN_SHA,
        'inventory_sha256': work.INVENTORY_SHA256, 'evidence_directory': 'evidence',
        'recovery_binding_sha256': adapter.BINDING_SHA, 'recovery_kind': kind, 'missing_output_parent': row['missing_output_parent'],
        'case_recovery_claimed': False, 'full_model_coverage_claimed': False, 'max_seconds': 14400.}
    require(all(execution.get(k) == v for k, v in expected.items()), 'Recovery execution identity differs')
    require(execution.get('source_provenance') == {'source_revision': revision,
            'file_sha256': adapter.source_at_revision(revision), 'implementation_files_differing_from_revision': []},
            'Recovery source provenance differs')
    evidence = execution['missing_parent_evidence']
    adapter.validate_missing_parent(evidence['run'], evidence['job'], evidence['artifacts'], row['missing_output_parent'])
    if preparation_failed:
        require(isinstance(execution.get('error'), str) and bool(execution['error'])
                and execution.get('numerical_integration_started') is False
                and execution.get('parent_evidence_kind') == 'pinned_capture',
                'Preparation failure must retain its error and explicit lack of integration')


def select_tasks(requested='', parent_run=None):
    import json
    indices = sorted(context()['rows'])
    require(parent_run is None or type(parent_run) is int and parent_run > 0, 'Positive checkpoint parent required')
    if requested.strip():
        require(parent_run is not None, 'Cold recovery always includes all five tasks')
        selected = json.loads(requested)
    else:
        selected = indices
    require(isinstance(selected, list) and selected and len(set(selected)) == len(selected)
            and all(type(i) is int and i in indices for i in selected), 'Invalid recovery task selection')
    return sorted(selected)


def binding(github, run_id, index, revision, terminal):
    run = github.api(f'actions/runs/{run_id}')
    require(run['id'] == run_id and run['path'] == WORKFLOW and run['head_sha'] == revision
            and run['event'] == 'workflow_dispatch' and type(run['run_attempt']) is int
            and run['run_attempt'] > 0, 'Recovery workflow identity differs')
    jobs = github.rows(f"actions/runs/{run_id}/attempts/{run['run_attempt']}/jobs", 'jobs')
    gates = [j for j in jobs if j['name'] == 'marhl-full-precision']
    require(len(gates) == 1 and gates[0]['status'] == 'completed' and gates[0]['conclusion'] == 'success'
            and gates[0]['head_sha'] == revision and gates[0]['run_attempt'] == run['run_attempt'],
            'Matching Linux recovery validation must pass')
    matches = [j for j in jobs if j['name'] == cloud.job_name(index)]
    require(len(matches) == 1, 'Unique actual recovery task required')
    job = matches[0]
    require(job['run_id'] == run_id and job['run_attempt'] == run['run_attempt'] and job['head_sha'] == revision
            and job['status'] == ('completed' if terminal else 'in_progress'), 'Recovery task state differs')
    return run, job


def restore(github, parent_run, index, revision, output, ctx, *, kind=KIND):
    adapter = collection.recovery_adapter(kind)
    output = Path(output)
    require(not output.exists() and not output.is_symlink(), 'Use a new recovery checkpoint directory')
    run, job = binding(github, parent_run, index, revision, True)
    row = {'index': index, 'batch': index//ctx['plan']['batch_size'], 'run_id': parent_run,
           'run_attempt': run['run_attempt'], 'job_id': job['id'],
           'artifact_name': cloud.artifact_name(index, run['run_attempt']),
           'recovery_revision': revision, 'recovery_kind': kind, 'missing_output_parent': ctx['rows'][index]}
    matches = [a for a in github.rows(f'actions/runs/{parent_run}/artifacts', 'artifacts')
               if a['name'] == row['artifact_name']]
    require(len(matches) == 1, 'Unique recovery checkpoint artifact required')
    artifact = matches[0]
    collection.validate_artifact(artifact, run, job, row, revision=revision)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='marhl-recovery-', dir=output.parent) as temporary:
        stage = Path(temporary)
        archive = stage/'download.zip'
        github.download(artifact['id'], archive)
        require(archive.stat().st_size == artifact['size_in_bytes'] and 'sha256:'+digest(archive) == artifact['digest'],
                'Recovery checkpoint archive differs')
        files = cloud.extract(archive, stage/'payload')
        execution = read(stage/'payload/execution.json')
        adapter.verify_execution(execution, row, ctx['plan'])
        source = stage/'payload/evidence'
        validation = cloud.validate_evidence(source, ctx['plan'], ctx['inventory'], index)
        require(execution.get('status') == validation['reported_status'] or 'finished_at' not in execution,
                'Recovery checkpoint final state differs')
        history_path = source/'restore-provenance.json'
        history = read(history_path)['history'] if history_path.exists() else []
        require(isinstance(history, list), 'Invalid recovery checkpoint history')
        provenance = {'restored_at': work.now(), 'repository': github.repository,
            'parent_run_id': parent_run, 'parent_run_attempt': run['run_attempt'], 'parent_job_id': job['id'],
            'parent_job_conclusion': job['conclusion'], 'parent_revision': revision, 'task_index': index,
            'artifact_id': artifact['id'], 'archive_sha256': artifact['digest'], 'archive_bytes': artifact['size_in_bytes'],
            'archived_file_sha256': files, 'validation': validation,
            'api_snapshots': {'run': run, 'job': job, 'artifact': artifact},
            'restore_script_sha256': digest(__file__), 'numerical_integrations_performed': 0}
        write_json(history_path, {'history': [*history, provenance]})
        source.rename(output)
    return provenance


def execute(github, run_id, attempt, revision, index, output, parent_run=None, *, kind=KIND):
    adapter = collection.recovery_adapter(kind)
    adapter.verify_current_source(revision)
    ctx = adapter.context()
    require(index in ctx['rows'] and parent_run != run_id, 'Invalid recovery task or parent')
    for retry in range(3):
        try:
            run, job = binding(github, run_id, index, revision, False)
            break
        except ValueError as error:
            if str(error) != 'Recovery task state differs' or retry == 2:
                raise
            time.sleep(retry + 1)
    require(run['run_attempt'] == attempt, 'Recovery run attempt differs')
    missing = ctx['rows'][index]
    old_run = github.api(f"actions/runs/{missing['run_id']}")
    old_jobs = github.rows(f"actions/runs/{missing['run_id']}/attempts/{missing['run_attempt']}/jobs", 'jobs')
    matches = [j for j in old_jobs if j['id'] == missing['job_id']]
    require(len(matches) == 1, 'Original missing-output job must still be identifiable')
    artifacts = github.rows(f"actions/runs/{missing['run_id']}/artifacts", 'artifacts')
    adapter.validate_missing_parent(old_run, matches[0], artifacts, missing)
    output = Path(output)
    require(not output.exists() and not output.is_symlink(), 'Use a new recovery output')
    output.mkdir(parents=True)
    execution = {'schema': 1, 'repository': github.repository, 'run_id': run_id, 'run_attempt': attempt,
        'job_id': job['id'], 'head_sha': revision, 'workflow_path': WORKFLOW, 'task_index': index,
        'batch': index//ctx['plan']['batch_size'], 'task_count': 1520, 'plan_sha256': collection.PLAN_SHA,
        'inventory_sha256': work.INVENTORY_SHA256, 'evidence_directory': 'evidence',
        'source_provenance': {'source_revision': revision, 'file_sha256': adapter.source_files(),
                              'implementation_files_differing_from_revision': []},
        'recovery_binding_sha256': adapter.BINDING_SHA, 'recovery_kind': kind, 'missing_output_parent': missing,
        'missing_parent_evidence': {'run': old_run, 'job': matches[0], 'artifacts': artifacts},
        'requested_parent_run': parent_run, 'status': 'restoring' if parent_run else 'running',
        'max_seconds': 14400., 'started_at': work.now(), 'case_recovery_claimed': False,
        'full_model_coverage_claimed': False}
    write_json(output/'execution.json', execution)
    if parent_run is not None:
        try:
            adapter.restore(github, parent_run, index, revision, output/'evidence', ctx)
        except Exception as error:
            execution.update(status='restore_failed', error=f'{type(error).__name__}: {error}', finished_at=work.now())
            write_json(output/'execution.json', execution)
            raise
    execution['status'] = 'running'
    write_json(output/'execution.json', execution)
    report = work.run_task(cloud.PLAN, cloud.INVENTORY, index, output/'evidence',
                           resume=parent_run is not None, max_seconds=14400.)
    execution.update(status=report['status'], finished_at=work.now(),
                     report_sha256=digest(output/'evidence/report.json'))
    write_json(output/'execution.json', execution)
    return {'task_index': index, 'status': report['status'], 'execution_sha256': digest(output/'execution.json'),
            'report_sha256': execution['report_sha256'], 'case_recovery_claimed': False}


def capture_preparation_failure(run_id, attempt, revision, index, output, error, parent_run=None, *, kind=KIND):
    """Retain failures that occurred before an actual job identity was available."""
    adapter = collection.recovery_adapter(kind)
    adapter.verify_current_source(revision)
    ctx = adapter.context()
    require(index in ctx['rows'], 'Failure task is outside the pinned recovery')
    output = Path(output)
    require(not output.exists() and not output.is_symlink(), 'Do not overwrite any existing task evidence')
    missing = ctx['rows'][index]
    run, jobs, artifacts, _ = adapter.pinned_parent(missing)
    parent = next(job for job in jobs if job['id'] == missing['job_id'])
    output.mkdir(parents=True)
    execution = {'schema': 1, 'repository': collection.REPOSITORY, 'run_id': run_id,
        'run_attempt': attempt, 'job_id': None, 'head_sha': revision, 'workflow_path': WORKFLOW,
        'task_index': index, 'batch': index//ctx['plan']['batch_size'], 'task_count': 1520,
        'plan_sha256': collection.PLAN_SHA, 'inventory_sha256': work.INVENTORY_SHA256,
        'evidence_directory': 'evidence', 'recovery_binding_sha256': adapter.BINDING_SHA, 'recovery_kind': kind,
        'missing_output_parent': missing, 'missing_parent_evidence': {'run':run, 'job':parent, 'artifacts':artifacts},
        'source_provenance': {'source_revision': revision, 'file_sha256':adapter.source_files(),
                              'implementation_files_differing_from_revision': []},
        'requested_parent_run': parent_run, 'status': 'preparation_failed',
        'max_seconds':14400., 'finished_at':work.now(), 'error':f'{type(error).__name__}: {error}',
        'parent_evidence_kind':'pinned_capture', 'numerical_integration_started':False,
        'case_recovery_claimed':False, 'full_model_coverage_claimed':False}
    write_json(output/'execution.json', execution)
    return execution


def rebind(selection, run_id, attempt, indices, snapshots, revision, parent_run=None, *, kind=KIND):
    adapter = collection.recovery_adapter(kind)
    ctx = adapter.context()
    collection.validate_selection(selection, ctx['plan'])
    require(isinstance(indices, list) and sorted(indices) == adapter.select_tasks(
        json.dumps(indices) if parent_run or kind != KIND else '', parent_run), 'Recovery selection differs')
    run, jobs, _, _ = collection.snapshot(snapshots, run_id, attempt, revision=revision, recovery_kind=kind)
    require(len(jobs) == len(indices)+1 and {j['name'] for j in jobs} ==
            {'marhl-full-precision', *(cloud.job_name(i) for i in indices)}, 'Complete recovery job matrix required')
    from copy import deepcopy
    result = deepcopy(selection)
    for index in indices:
        old = result['selected'][index]
        if parent_run is None:
            require(old == ctx['rows'][index], 'Do not replace a computed or already replaced task')
            prior_run, prior_jobs, artifacts, _ = collection.snapshot(snapshots, old['run_id'], old['run_attempt'])
            adapter.validate_missing_parent(prior_run, next(j for j in prior_jobs if j['id'] == old['job_id']), artifacts, old)
        else:
            adapter.validate_row(old, ctx)
            require(old['run_id'] == parent_run and old['recovery_revision'] == revision, 'Recovery parent selection differs')
            _, parents, _, _ = collection.snapshot(snapshots, parent_run, old['run_attempt'], revision=revision, recovery_kind=kind)
            require(next(j for j in parents if j['id'] == old['job_id'])['status'] == 'completed', 'Do not replace a live recovery')
        row = {**collection.task_binding(index, index//ctx['plan']['batch_size'], run, jobs),
               'recovery_revision': revision, 'recovery_kind': kind, 'missing_output_parent': ctx['rows'][index]}
        if parent_run is not None:
            row['previous'] = old
        result['selected'][index] = row
    return collection.validate_selection(result, ctx['plan'])
