"""No model integration. Exercise direct parent reads and the frozen collector."""
from copy import deepcopy
import json
from pathlib import Path
import pytest
from grn_memory import marhl_direct as direct, marhl_collection as col, marhl_cloud as cloud

RUN = 44657261295
INDEX = 1379
CHILD = 50000000000
REVISION = 'c'*40


class Objects:
    repository = col.REPOSITORY

    def __init__(self):
        entry = direct.context()[INDEX]
        self.calls = []
        self.data = {
            'actions/runs/44657261295': dict(id=RUN, run_attempt=1, event='workflow_dispatch',
                head_sha=col.PRODUCER, path=cloud.WORKFLOW, status='completed'),
            'actions/jobs/136398542702': dict(id=136398542702, run_id=RUN, run_attempt=1,
                head_sha=col.PRODUCER, status='completed', conclusion='failure', name=cloud.job_name(INDEX)),
            'actions/artifacts/15391410384': dict(id=15391410384, expired=False,
                name=cloud.artifact_name(INDEX, 1), digest=entry['archive_sha256'],
                workflow_run=dict(id=RUN, head_sha=col.PRODUCER)),
        }

    def api(self, endpoint):
        self.calls.append(endpoint)
        return self.data[endpoint]


def parent(client):
    return direct.Parent(client, direct.context()[INDEX])


def test_frozen_checkpoint_and_three_direct_reads():
    assert len(direct.context()) == 266
    assert direct.select_tasks('[1379]', RUN) == [INDEX]
    assert direct.context()[INDEX]['saved_samples'] == 218009
    client = Objects()
    reader = parent(client)
    run, job = cloud.binding(reader, RUN, INDEX, terminal=True)
    assert job['id'] == 136398542702 and run['id'] == RUN
    archive, = reader.rows(f'actions/runs/{RUN}/artifacts', 'artifacts')
    assert archive['id'] == 15391410384 and client.calls == list(client.data)


@pytest.mark.parametrize('bad', [[], [True], [835], [1379, 1379], [1520], [1379.0], None])
def test_select_rejects_non_checkpoint_or_duplicate(bad):
    with pytest.raises(ValueError):
        direct.select_tasks(json.dumps(bad), RUN)


def test_parent_must_match_every_requested_checkpoint():
    ids = [i for i, v in direct.context().items() if v['parent']['run_id'] == RUN]
    assert len(ids) >= 21
    with pytest.raises(ValueError):
        direct.select_tasks('[1379]', RUN+1)
    with pytest.raises(ValueError):
        direct.select_tasks(json.dumps(ids[:21]), RUN)


@pytest.mark.parametrize('part,field,value', [
    (0, 'status', 'in_progress'), (0, 'head_sha', REVISION), (0, 'run_attempt', 2),
    (1, 'run_id', RUN+1), (1, 'id', 123), (1, 'status', 'queued'), (1, 'run_attempt', 2),
    (1, 'name', 'other'), (1, 'conclusion', 'success'), (2, 'id', 22),
    (2, 'expired', True), (2, 'name', 'other'), (2, 'digest', 'sha256:'+'0'*64),
    (2, 'workflow_run', dict(id=RUN, head_sha=REVISION))])
def test_changed_identity_stops_before_download(part, field, value):
    client = Objects()
    list(client.data.values())[part][field] = value
    reader = parent(client)
    with pytest.raises(ValueError):
        cloud.binding(reader, RUN, INDEX, terminal=True)
        reader.rows(f'actions/runs/{RUN}/artifacts', 'artifacts')


def test_preserve_real_lineage_and_check_source(monkeypatch):
    plan, _ = col.context()
    row = direct.child(INDEX, dict(id=CHILD, head_sha=REVISION, run_attempt=1),
                       [dict(id=111, name=cloud.job_name(INDEX))])
    monkeypatch.setattr(direct, 'source_at_revision', lambda revision: {'example': revision})
    execution = direct.identity(row, {'example': REVISION})
    direct.verify_execution(execution, row, plan)
    for key in ('source_provenance', 'task_index', 'requested_parent_run', 'job_id', 'recovery_binding_sha256'):
        with pytest.raises(ValueError):
            direct.verify_execution({**execution, key: None}, row, plan)
    changed = deepcopy(row)
    changed['previous']['job_id'] += 1
    with pytest.raises(ValueError):
        direct.validate_row(changed, direct.context())


def test_failed_restore_never_calls_solver(tmp_path, monkeypatch):
    client = Objects()
    revision = direct.subprocess.check_output(['git','rev-parse','HEAD'], text=True).strip()
    monkeypatch.setattr(direct, 'source_at_revision', lambda rev: direct.source_files())
    monkeypatch.setattr(direct.transport, 'binding', lambda *a, **kw: (
        dict(id=CHILD, run_attempt=1, head_sha=revision), dict(name=cloud.job_name(INDEX), id=11)))
    monkeypatch.setattr(direct.work, 'run_task', lambda *a, **kw: pytest.fail('Integration before verification'))
    client.data['actions/artifacts/15391410384']['expired'] = True
    output = tmp_path/'task'
    with pytest.raises(ValueError, match='archive changed'):
        direct.execute(client, CHILD, 1, revision, INDEX, output, RUN)
    record = direct.read(output/'execution.json')
    assert record['status'] == 'restore_failed' and not (output/'evidence').exists()
    assert record['requested_parent_run'] == RUN
