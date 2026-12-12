"""Recover absent outputs from the six terminal original Marhl runs.

The original numerical producer stays fixed. Job provenance and missing-output
admission are specific to this capture. Execution and checkpoint restoration use
the same machinery as the earlier five-task recovery.
"""
from functools import lru_cache, partial
import hashlib
import json
import re
import subprocess

from . import marhl_collection as collection, marhl_cloud as cloud
from . import marhl_failed_output as prior, marhl_missing_output as cancelled
from .marhl_precision import digest, read, require

KIND = 'terminal_output'
ROOT = prior.ROOT
WORKFLOW = prior.WORKFLOW
BINDINGS = ROOT/'results/catalog-breaking-marhl-terminal-output-20261212'
BINDING_SHA = 'd48047989120d5644b477be76eb479ea2a4b099514cef627f68c40569c8efc0b'
RECOVERY_FIELDS = prior.RECOVERY_FIELDS
GitHub = prior.GitHub
validate_row = partial(prior.validate_row, kind=KIND)
verify_execution = partial(prior.verify_execution, kind=KIND)
restore = partial(prior.restore, kind=KIND)
execute = partial(prior.execute, kind=KIND)
capture_preparation_failure = partial(prior.capture_preparation_failure, kind=KIND)
rebind = partial(prior.rebind, kind=KIND)


def pinned_parent(row):
    return collection.snapshot(BINDINGS/'parents', row['run_id'], row['run_attempt'])


def validate_missing_parent(run, job, artifacts, row):
    require(run['status'] == 'completed', 'Original run is still live')
    if job['conclusion'] == 'cancelled':
        cancelled.validate_missing_parent(run, job, artifacts, row)
    else:
        prior.validate_missing_parent(run, job, artifacts, row)


def check_log(record, row):
    require(record['job_id'] == row['job_id'] and re.fullmatch('[0-9a-f]{64}', record['log_sha256']),
            'Original log identity differs')
    lines = record['failure_lines']
    require(any('run, job = binding(github, run_id, index, terminal=False)' in line for line in lines)
            and any(('subprocess.CalledProcessError:' in line and 'gh' in line
                     and 'api' in line and str(row['run_id']) in line)
                    or line.endswith('ValueError: Current task job must be running') for line in lines)
            and any('No files were found with the provided path' in line for line in lines)
            and record['integration_call_in_traceback'] is False,
            'No verified pre-integration metadata failure')


def load_capture():
    require(digest(collection.regular(BINDINGS/'binding.json')) == BINDING_SHA,
            'Pinned terminal inventory changed')
    binding = read(BINDINGS/'binding.json')
    require(binding['original_producer'] == collection.PRODUCER
            and binding['full_task_count'] == 1520 and len(binding['runs']) == 6,
            'Frozen scope or original runs changed')
    for name, sha in binding['files'].items():
        require(digest(collection.regular(BINDINGS/name)) == sha, 'Pinned terminal input changed: '+name)
    return binding


@lru_cache(maxsize=1)
def context():
    binding = load_capture()
    plan, inventory = collection.context()
    selection = collection.validate_selection(read(BINDINGS/'selection.json'), plan)
    logs = read(BINDINGS/'failure-evidence.json')
    rows, failed, unstarted = {}, set(), set()
    for batch, rid in enumerate(binding['runs']):
        run, jobs, artifacts, _ = collection.snapshot(BINDINGS/'parents', rid, 1)
        indices = plan['batches'][batch]
        require(run['status'] == 'completed' and len(jobs) == len(indices)+1
                and {j['name'] for j in jobs} == {'marhl-full-precision', *(cloud.job_name(i) for i in indices)}
                and all(j['status'] == 'completed' for j in jobs), 'Original matrix incomplete')
        names = {a['name'] for a in artifacts}
        by_id = {job['id']: job for job in jobs}
        for i in indices:
            original = collection.task_binding(i, batch, run, jobs)
            selected = selection['selected'][i]
            if selected != original:
                # Old continuations and recoveries already own these tasks.
                ancestor = selected
                while 'previous' in ancestor:
                    ancestor = ancestor['previous']
                require(ancestor.get('missing_output_parent', ancestor) == original,
                        'Earlier recovery or continuation lost its original binding')
                continue
            if original['artifact_name'] in names:
                continue
            job = by_id[original['job_id']]
            validate_missing_parent(run, job, artifacts, original)
            if job['conclusion'] == 'cancelled':
                unstarted.add(i)
            else:
                check_log(logs[str(i)], original)
                failed.add(i)
            rows[i] = original
    require(sorted(rows) == binding['indices'] and len(rows) == 407 and len(unstarted) == 54
            and len(failed) == 353 and set(logs) == {str(i) for i in failed},
            'Missing-output coverage or failure evidence differs')
    return {'plan': plan, 'inventory': inventory, 'binding': binding, 'rows': rows}


def select_tasks(requested='', parent_run=None):
    require(parent_run is None or type(parent_run) is int and parent_run > 0, 'Positive checkpoint parent required')
    require(isinstance(requested, str) and requested.strip(), 'Explicit terminal task selection required')
    indices = json.loads(requested)
    rows = context()['rows']
    require(isinstance(indices, list) and 1 <= len(indices) <= 256
            and all(type(i) is int and i in rows for i in indices)
            and len(set(indices)) == len(indices), 'Invalid or duplicate terminal task selection')
    return sorted(indices)


def source_files():
    files = cloud.source_files()
    names = ['python/grn_memory/marhl_'+name+'.py' for name in
             ('terminal_output', 'collection', 'failed_output', 'missing_output')]
    names += ['python/scripts/run_marhl_failed_output.py', WORKFLOW]
    names += ['python/'+(BINDINGS/name).relative_to(ROOT).as_posix()
              for name in ['binding.json', *read(BINDINGS/'binding.json')['files']]]
    files.update({name: digest(ROOT.parent/name) for name in names})
    return files


@lru_cache(None)
def source_at_revision(revision):
    require(bool(re.fullmatch(r'[0-9a-f]{40}', revision)), 'Exact recovery revision required')
    files = {name: hashlib.sha256(subprocess.check_output(['git', 'show', revision+':'+name],
             cwd=ROOT.parent)).hexdigest() for name in source_files()}
    require(all(files[name] == sha for name, sha in cloud.source_files().items()),
            'Frozen numerical producer changed')
    return files


def verify_current_source(revision):
    require(subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT.parent, text=True).strip() == revision
            and source_files() == source_at_revision(revision), 'Terminal recovery source differs')
