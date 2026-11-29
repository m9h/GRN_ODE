"""Failure capture, bounded metadata reads, and old/new recovery coexistence."""
from copy import deepcopy
import json
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from grn_memory import marhl_failed_output as r, marhl_collection as c, marhl_precision as work
from scripts import run_marhl_failed_output as cli
from test_marhl_collection import api
from test_marhl_precision import fake
from test_marhl_failed_output import recovery_api, add_run, set_job, publish, GitHub, INDICES, REVISION


def test_metadata_retry_is_bounded_and_keeps_the_request_read_only(monkeypatch):
    calls, delays = [], []
    def command(argv, **kwargs):
        calls.append((argv, kwargs))
        if len(calls) < 3:
            return SimpleNamespace(returncode=1, stdout='', stderr='HTTP 502: upstream unavailable')
        return SimpleNamespace(returncode=0, stdout='{"id": 7}', stderr='')
    monkeypatch.setattr(r.subprocess, 'run', command)
    monkeypatch.setattr(r.time, 'sleep', delays.append)
    assert r.GitHub('m9h/GRN_ODE').api('actions/runs/7') == {'id':7}
    assert delays == [1,2] and len(calls) == 3
    assert all(argv == ['gh','api','repos/m9h/GRN_ODE/actions/runs/7'] and options['timeout'] == 60
               for argv,options in calls)


@pytest.mark.parametrize('timeout', [False,True])
def test_metadata_exhaustion_preserves_the_final_error(monkeypatch, timeout):
    calls = []
    def command(argv, **kwargs):
        calls.append(argv)
        if timeout:
            raise subprocess.TimeoutExpired(argv, 60)
        return SimpleNamespace(returncode=1, stdout='', stderr='HTTP 503: retained reason')
    monkeypatch.setattr(r.subprocess, 'run', command)
    monkeypatch.setattr(r.time, 'sleep', lambda delay: None)
    with pytest.raises(RuntimeError, match='exceeded 60 seconds' if timeout else 'HTTP 503: retained reason'):
        r.GitHub('m9h/GRN_ODE').api('actions/runs/7')
    assert len(calls) == 3


def test_successful_but_malformed_metadata_is_rejected_without_retry(monkeypatch):
    calls = []
    def command(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stdout='not JSON', stderr='')
    monkeypatch.setattr(r.subprocess, 'run', command)
    with pytest.raises(json.JSONDecodeError):
        r.GitHub('m9h/GRN_ODE').api('actions/runs/7')
    assert len(calls) == 1


@pytest.mark.parametrize('invalid', [None, 'duplicate', 'changed_total', 'empty_page'])
def test_small_pages_preserve_the_complete_unique_inventory(monkeypatch, invalid):
    client = r.GitHub('m9h/GRN_ODE')
    pages = [{'total_count':51, 'jobs':[{'id':i} for i in range(start,stop)]}
             for start,stop in [(1,26),(26,51),(51,52)]]
    if invalid == 'duplicate': pages[1]['jobs'][0]['id'] = 1
    elif invalid == 'changed_total': pages[1]['total_count'] = 52
    elif invalid == 'empty_page': pages[1]['jobs'] = []
    calls = []
    def fetch(endpoint):
        calls.append(endpoint)
        return pages[len(calls)-1]
    monkeypatch.setattr(client, 'api', fetch)
    if invalid:
        with pytest.raises(ValueError): client.rows('actions/runs/7/jobs', 'jobs')
    else:
        assert client.rows('actions/runs/7/jobs', 'jobs') == [{'id':i} for i in range(1,52)]
        assert calls == [f'actions/runs/7/jobs?per_page=25&page={i}' for i in range(1,4)]


def test_empty_complete_artifact_inventory_is_allowed(monkeypatch):
    client = r.GitHub('m9h/GRN_ODE')
    monkeypatch.setattr(client, 'api', lambda endpoint: {'total_count':0,'artifacts':[]})
    assert client.rows('actions/runs/7/artifacts', 'artifacts') == []


@pytest.mark.parametrize('inject_array', [False,True])
def test_prebinding_failure_is_collected_as_failure_without_any_integration(
        recovery_api, fake, tmp_path, monkeypatch, inject_array):
    root, original, ctx = recovery_api
    selected = r.rebind(original, 2000, 1, INDICES, root, REVISION)
    set_job(root, 2000, 82, 'in_progress')
    archives, output = tmp_path/'archives', tmp_path/'failed'
    class Unavailable(GitHub):
        def api(self, endpoint):
            raise RuntimeError('Retained API unavailable error')
    monkeypatch.setattr(r, 'GitHub', lambda repository: Unavailable(root, archives))
    for key,value in {'GITHUB_RUN_ID':'2000', 'GITHUB_RUN_ATTEMPT':'1','GITHUB_SHA':REVISION}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(sys, 'argv', ['run_marhl_failed_output.py','compute','--task','82','--output',str(output)])
    with pytest.raises(RuntimeError, match='Retained API unavailable'):
        cli.main()
    execution = work.read(output/'execution.json')
    assert not fake and execution['job_id'] is None
    assert execution['status'] == 'preparation_failed' and execution['numerical_integration_started'] is False
    assert execution['parent_evidence_kind'] == 'pinned_capture'
    assert not (output/'evidence').exists()
    if inject_array:
        (output/'evidence').mkdir()
        (output/'evidence/trajectory.npz').write_bytes(b'unverified numerical payload')
    publish(root, archives, output, 2000, 82)
    jobs_path = root/'2000/attempt-1/jobs.json'
    jobs = work.read(jobs_path)
    next(job for job in jobs['jobs'] if job['name'] == r.cloud.job_name(82))['conclusion'] = 'failure'
    work.write_json(jobs_path, jobs)
    path = tmp_path/'selection.json'; work.write_json(path, selected)
    result = c.collect(path, root, archives, tmp_path/'collection')
    assert result['required_tasks'] == 1520 and result['complete_arrays'] == 0
    assert not result['case_recovery_claimed'] and not result['full_model_coverage_claimed']
    if inject_array:
        assert result['verification_errors'] and result['tasks'][82]['status'] == 'verification_error'
    else:
        assert not result['verification_errors'] and result['tasks'][82]['status'] == 'preparation_failed'
        assert 'Retained API unavailable' in result['tasks'][82]['error']
        assert result['tasks'][82]['failed_parent_job_preserved'] == ctx['rows'][82]['job_id']


def test_unknown_recovery_kind_is_rejected(recovery_api):
    root, original, ctx = recovery_api
    selected = r.rebind(original, 2000, 1, INDICES, root, REVISION)
    selected['selected'][82]['recovery_kind'] = 'unknown'
    with pytest.raises(ValueError, match='Unknown recovery kind'):
        c.validate_selection(selected, ctx['plan'])


def test_real_cancelled_recoveries_remain_unchanged_when_five_failed_parents_are_bound(tmp_path, monkeypatch):
    original = work.read(r.BINDINGS/'selection.json')
    assert any('recovery_revision' in row for row in original['selected'])
    snapshots = tmp_path/'api'
    shutil.copytree(r.BINDINGS/'parents', snapshots)
    add_run(snapshots, 2000, INDICES)
    monkeypatch.setattr(r, 'source_at_revision', lambda revision: r.source_files() if revision == REVISION else {})
    selected = r.rebind(original, 2000, 1, INDICES, snapshots, REVISION)
    assert len(selected['selected']) == 1520
    for old,new in zip(original['selected'], selected['selected'], strict=True):
        if old['index'] in INDICES:
            assert new['recovery_kind'] == 'failed_output' and new['missing_output_parent'] == old
        else:
            assert new == old


def test_preparation_failure_capture_never_overwrites_existing_evidence(recovery_api, tmp_path):
    output = tmp_path/'already_present'
    output.mkdir(); (output/'keep').write_bytes(b'original evidence')
    with pytest.raises(ValueError, match='Do not overwrite'):
        r.capture_preparation_failure(2000,1,REVISION,82,output,RuntimeError('API unavailable'))
    assert (output/'keep').read_bytes() == b'original evidence'
