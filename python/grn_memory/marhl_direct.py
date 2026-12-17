"""Resume archived original Marhl checkpoints using exact GitHub object IDs."""
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time

from . import marhl_cloud as cloud, marhl_collection as col, marhl_failed_output as transport
from . import marhl_precision as work
from .marhl_precision import digest, read, require, write_json

KIND = 'direct_checkpoint'
WORKFLOW = transport.WORKFLOW
RECOVERY_FIELDS = {'recovery_kind', 'recovery_revision'}
DIRECTORY = work.ROOT/'results/marhl-direct-20261216'
MANIFEST = '3800bbc85b33177348619a73efb44de922205c73428b11a5a987ee4327838572'
TERMINAL = 'ae16be1787996f4fd9366fd66661980a0fb857fe4f93fea922e5fd749e54db27'


@lru_cache(None)
def context():
    plan, _ = col.context()
    require(digest(DIRECTORY/'parents.json') == MANIFEST and digest(DIRECTORY/'terminal.json') == TERMINAL,
            'Frozen checkpoint inventory changed')
    data = read(DIRECTORY/'parents.json')
    rows = {int(i): v for i, v in data['eligible'].items()}
    require(len(rows) == 266 and all(i == v['parent']['index'] and
            i in plan['batches'][v['parent']['batch']] for i, v in rows.items()), 'Parent identity differs')
    return rows


def source_files():
    names = ['python/grn_memory/marhl_'+x+'.py' for x in ('direct', 'collection', 'failed_output')]
    names += [WORKFLOW, 'python/scripts/run_marhl_direct.py', 'python/scripts/prepare_marhl_direct.py']
    names += ['python/results/marhl-direct-20261216/'+n for n in ('parents.json', 'terminal.json')]
    return {**cloud.source_files(), **{name: digest(work.ROOT.parent/name) for name in names}}


@lru_cache(None)
def source_at_revision(revision):
    require(bool(re.fullmatch('[a-f0-9]{40}', revision)), 'Exact recovery revision required')
    hashes = {name: hashlib.sha256(subprocess.check_output(
        ['git', 'show', revision+':'+name], cwd=work.ROOT)).hexdigest() for name in source_files()}
    require(all(hashes[k] == v for k, v in cloud.source_files().items()) and
            hashes['python/results/marhl-direct-20261216/parents.json'] == MANIFEST and
            hashes['python/results/marhl-direct-20261216/terminal.json'] == TERMINAL,
            'Original numerical sources or parent binding changed')
    return hashes


def select_tasks(raw, parent_run):
    indices = json.loads(raw)
    require(type(parent_run) is int and parent_run > 0 and isinstance(indices, list)
            and 1 <= len(indices) <= 20 and all(type(i) is int and i in context() for i in indices)
            and len(set(indices)) == len(indices), 'Select 1 to 20 distinct verified checkpoints')
    require(all(context()[i]['parent']['run_id'] == parent_run for i in indices),
            'Wrong parent for selected checkpoint')
    return sorted(indices)


class Parent:
    """Expose only the job and archive fixed by the prior complete API inventory."""
    def __init__(self, github, entry):
        self.client, self.repository = github, github.repository
        self.entry = entry
        self.row = entry['parent']

    def api(self, endpoint):
        row = self.row
        require(endpoint == f"actions/runs/{row['run_id']}", 'Unexpected parent endpoint')
        run = self.client.api(endpoint)
        require(run['run_attempt'] == row['run_attempt'] and run['id'] == row['run_id']
                and run['head_sha'] == col.PRODUCER and run['path'] == cloud.WORKFLOW
                and run['event'] == 'workflow_dispatch' and run['status'] == 'completed',
                'Parent run changed or is still live')
        return run

    def rows(self, endpoint, field):
        row = self.row
        stem = f"actions/runs/{row['run_id']}"
        if field == 'jobs':
            require(endpoint == stem+f"/attempts/{row['run_attempt']}/jobs", 'Wrong attempt')
            job = self.client.api(f"actions/jobs/{row['job_id']}")
            require(job['id'] == row['job_id'] and job['name'] == cloud.job_name(row['index'])
                    and job['run_id'] == row['run_id'] and job['run_attempt'] == row['run_attempt']
                    and job['head_sha'] == col.PRODUCER and job['status'] == 'completed'
                    and job['conclusion'] == 'failure', 'Original job changed')
            return [job]
        require(field == 'artifacts' and endpoint == stem+'/artifacts', 'Unexpected archive request')
        item = self.client.api(f"actions/artifacts/{self.entry['artifact']}")
        require(item['id'] == self.entry['artifact'] and item['name'] == row['artifact_name']
                and item['digest'] == self.entry['archive_sha256'] and not item['expired']
                and item['workflow_run']['id'] == row['run_id']
                and item['workflow_run']['head_sha'] == col.PRODUCER, 'Original archive changed')
        return [item]

    def download(self, artifact_id, output):
        require(artifact_id == self.entry['artifact'], 'Unbound archive')
        self.client.download(artifact_id, output)


def validate_row(row, entries):
    i = row['index']
    require(i in entries and row.get('previous') == entries[i]['parent'] and
            row.get('recovery_kind') == KIND and bool(re.fullmatch('[0-9a-f]{40}', row['recovery_revision'])),
            'Continuation must preserve its exact checkpoint ancestry')


def identity(row, files):
    return dict(schema=1, repository=col.REPOSITORY, run_id=row['run_id'], run_attempt=row['run_attempt'],
                job_id=row['job_id'], head_sha=row['recovery_revision'], workflow_path=WORKFLOW,
                task_index=row['index'], batch=row['batch'], task_count=1520, plan_sha256=col.PLAN_SHA,
                inventory_sha256=work.INVENTORY_SHA256, evidence_directory='evidence',
                recovery_kind=KIND, recovery_binding_sha256=MANIFEST,
                requested_parent_run=row['previous']['run_id'], max_seconds=14400.,
                source_provenance=dict(source_revision=row['recovery_revision'], file_sha256=files,
                                       implementation_files_differing_from_revision=[]),
                case_recovery_claimed=False, full_model_coverage_claimed=False)


def verify_execution(execution, row, plan):
    validate_row(row, context())
    expected = identity(row, source_at_revision(row['recovery_revision']))
    require(plan['task_count'] == 1520 and all(execution.get(k) == v for k, v in expected.items()),
            'Continuation execution identity differs')


def child(index, run, jobs):
    parent = context()[index]['parent']
    return dict(col.task_binding(index, parent['batch'], run, jobs), previous=parent,
                recovery_kind=KIND, recovery_revision=run['head_sha'])


def execute(github, run_id, attempt, revision, index, output, parent_run):
    require(github.repository == col.REPOSITORY and run_id != parent_run, 'Unexpected execution')
    select_tasks(json.dumps([index]), parent_run)
    require(source_files() == source_at_revision(revision) and subprocess.check_output(
        ['git', 'rev-parse', 'HEAD'], cwd=work.ROOT, text=True).strip() == revision, 'Worker source differs')
    for n in range(3):
        try:
            run, job = transport.binding(github, run_id, index, revision, terminal=False)
            break
        except ValueError as error:
            if n == 2 or str(error) != 'Recovery task state differs':
                raise
            time.sleep(n+1)
    require(run['run_attempt'] == attempt, 'Attempt differs')
    entry = context()[index]
    record = identity(child(index, run, [job]), source_files())
    output = Path(output)
    output.mkdir(parents=True)
    dest = output/'evidence'
    record.update(started_at=work.now(), status='restoring')
    write_json(output/'execution.json', record)
    try:
        cloud.restore(Parent(github, entry), parent_run, index, col.PRODUCER, dest)
        require(digest(dest/'checkpoint.npz') == entry['checkpoint_sha256']
                and read(dest/'report.json')['status'] == 'checkpointed', 'Saved state changed')
    except Exception as error:
        record.update(status='restore_failed', finished_at=work.now(), error=f'{type(error).__name__}: {error}')
        write_json(output/'execution.json', record)
        raise
    record['status'] = 'running'
    write_json(output/'execution.json', record)
    result = work.run_task(cloud.PLAN, cloud.INVENTORY, index, dest, resume=True, max_seconds=14400.)
    record.update(status=result['status'], finished_at=work.now(), report_sha256=digest(dest/'report.json'))
    write_json(output/'execution.json', record)
    return record['status']


def rebind(selection, root, run_id, attempt, revision, indices, parent_run):
    plan, _ = col.context()
    col.validate_selection(selection, plan)
    indices = select_tasks(json.dumps(indices), parent_run)
    run, jobs, _, _ = col.snapshot(root, run_id, attempt, revision, KIND)
    require(len(jobs) == len(indices)+1 and {j['name'] for j in jobs} ==
            {'marhl-full-precision', *(cloud.job_name(i) for i in indices)}, 'Unexpected job matrix')
    updated = deepcopy(selection)
    for i in indices:
        row = child(i, run, jobs)
        require(row['previous'] == selection['selected'][i], 'Refusing to displace a different computation')
        old = row['previous']
        _, parents, artifacts, _ = col.snapshot(root, parent_run, old['run_attempt'])
        job, = [j for j in parents if j['name'] == cloud.job_name(i)]
        artifact, = [a for a in artifacts if a['name'] == old['artifact_name']]
        require(job['id'] == old['job_id'] and job['status'] == 'completed' and
                artifact['id'] == context()[i]['artifact'] and artifact['digest'] ==
                context()[i]['archive_sha256'], 'Original parent snapshot differs')
        updated['selected'][i] = row
    return col.validate_selection(updated, plan)
