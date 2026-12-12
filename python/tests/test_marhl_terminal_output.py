"""Synthetic recovery and real terminal-inventory checks, without ODE integration."""
from copy import deepcopy
import json

import pytest

from grn_memory import marhl_terminal_output as terminal, marhl_collection as collection
from grn_memory import marhl_precision as work
from test_marhl_failed_output import (GitHub, REVISION, recovery_api, set_job, publish,
                                      add_run, api, fake)


def test_real_terminal_capture_excludes_all_previous_recoveries_and_output_jobs():
    ctx = terminal.context()
    rows = ctx['rows']
    assert len(rows) == 407 and len(ctx['plan']['branches']) == 380
    assert len(ctx['inventory']['cases']) == 12
    assert not set(rows).intersection({82, 83, 84, 87, 815})
    selection = work.read(terminal.BINDINGS/'selection.json')
    assert all(rows[i] == selection['selected'][i] for i in rows)
    assert all(i not in rows for i, row in enumerate(selection['selected'])
               if 'previous' in row or 'recovery_revision' in row)


@pytest.mark.parametrize('bad', ['', '[]', '[82]', '[true]', '[1520]', '{}', 'null'])
def test_cold_recovery_cannot_expand_to_unrequested_tasks(bad):
    with pytest.raises(ValueError):
        terminal.select_tasks(bad)


def test_duplicate_and_oversized_matrices_rejected():
    ids = sorted(terminal.context()['rows'])
    for group in [[ids[0]]*2, ids[:257]]:
        with pytest.raises(ValueError):
            terminal.select_tasks(json.dumps(group))
    assert terminal.select_tasks(json.dumps(ids[:256])) == ids[:256]


@pytest.mark.parametrize('field', ['job_id', 'log_sha256', 'failure_lines', 'integration_call_in_traceback'])
def test_preparation_diagnosis_requires_bound_evidence(field):
    logs = work.read(terminal.BINDINGS/'failure-evidence.json')
    key, record = next(iter(logs.items()))
    bad = deepcopy(record)
    bad[field] = dict(job_id=1, log_sha256='bad', failure_lines=[], integration_call_in_traceback=True)[field]
    with pytest.raises(ValueError):
        terminal.check_log(bad, terminal.context()['rows'][int(key)])


@pytest.fixture
def terminal_api(recovery_api, monkeypatch):
    root, original, ctx = recovery_api
    for index in (82, 83):
        row = ctx['rows'][index]
        folder = root/str(row['run_id'])/'attempt-1'
        run = work.read(folder/'run.json')
        run['status'] = 'completed'
        work.write_json(folder/'run.json', run)
        if index == 83:
            jobs = work.read(folder/'jobs.json')
            job = next(j for j in jobs['jobs'] if j['id'] == row['job_id'])
            job.update(conclusion='cancelled', runner_id=0, steps=[])
            work.write_json(folder/'jobs.json', jobs)
    monkeypatch.setattr(terminal, 'context', lambda: ctx)
    monkeypatch.setattr(terminal, 'verify_current_source', lambda revision: work.require(revision == REVISION, 'Source'))
    monkeypatch.setattr(terminal, 'source_at_revision', lambda revision: terminal.source_files() if revision == REVISION else {})
    return root, original, ctx


@pytest.mark.parametrize('index,history_key', [(82,'failed_parent_job_preserved'), (83,'cancelled_parent_job_preserved')])
def test_each_parent_kind_round_trips_without_changing_other_tasks(terminal_api, fake, tmp_path, index, history_key):
    root, original, ctx = terminal_api
    add_run(root, 3000, [index], 'in_progress')
    fixed = terminal.rebind(original, 3000, 1, [index], root, REVISION)
    assert all(a == b for i, (a,b) in enumerate(zip(original['selected'], fixed['selected'], strict=True)) if i != index)
    assert fixed['selected'][index]['recovery_kind'] == terminal.KIND
    out, archives = tmp_path/'worker', tmp_path/'archives'
    result = terminal.execute(GitHub(root, archives), 3000, 1, REVISION, index, out)
    assert result['status'] == 'completed' and len(fake) == 1
    publish(root, archives, out, 3000, index)
    work.write_json(tmp_path/'selected.json', fixed)
    checked = collection.collect(tmp_path/'selected.json', root, archives, tmp_path/'checked')
    assert checked['verification_errors'] == []
    assert checked['tasks'][index][history_key] == ctx['rows'][index]['job_id']
    assert checked['complete_arrays'] == 1 and checked['required_tasks'] == 1520
    with pytest.raises(ValueError, match='already replaced'):
        terminal.rebind(fixed, 3000, 1, [index], root, REVISION)


def test_preexisting_output_blocks_cold_replacement(terminal_api, fake, tmp_path):
    root, original, ctx = terminal_api
    add_run(root, 3000, [82], 'in_progress')
    parent = ctx['rows'][82]
    work.write_json(root/str(parent['run_id'])/'attempt-1/artifacts.json',
                    {'total_count': 1, 'artifacts': [{'name': parent['artifact_name']}]})
    with pytest.raises(ValueError, match='output exists'):
        terminal.execute(GitHub(root, tmp_path/'archives'), 3000, 1, REVISION, 82, tmp_path/'worker')
    assert not fake


@pytest.mark.parametrize('transient', [True, False])
def test_stale_active_job_state_rechecked_before_integration(terminal_api, fake, tmp_path, monkeypatch, transient):
    root, _, _ = terminal_api
    add_run(root, 3000, [82], 'queued')
    sleeps = []
    def pause(seconds):
        sleeps.append(seconds)
        if transient:
            set_job(root, 3000, 82, 'in_progress')
    monkeypatch.setattr(terminal.prior.time, 'sleep', pause)
    args = GitHub(root, tmp_path/'archives'), 3000, 1, REVISION, 82, tmp_path/'worker'
    if transient:
        assert terminal.execute(*args)['status'] == 'completed'
        assert len(fake) == 1 and sleeps == [1]
    else:
        with pytest.raises(ValueError, match='task state'):
            terminal.execute(*args)
        assert not fake and sleeps == [1, 2]
