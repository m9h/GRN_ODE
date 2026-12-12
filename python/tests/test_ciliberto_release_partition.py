"""Compare the archive worker against the existing validators, without integration."""
from contextlib import nullcontext
from copy import deepcopy
import hashlib
import subprocess

import numpy as np
import pytest

from scripts import audit_ciliberto_release_partition as worker
from test_ciliberto_full_case_audit import stage_fixture
from test_ciliberto_later_controls import context, synthetic, save
from test_ciliberto_later_collection import branch, interrupt
from test_ciliberto_release_chunks import FakeGitHub


def test_expanded_real_capture_preserves_all_old_receipts_and_full_scientific_scope():
    plan = worker.read(worker.INPUTS/'plan.json')
    receipts = worker.read(worker.INPUTS/'archive-index.json')
    worker.validate_expansion(plan,receipts)
    assert len(plan['available_original_partitions']) == len(receipts['controls']) == 251
    assert (plan['required_original_partitions'],plan['required_full_case_branches'],plan['required_cases']) == (256,7334,74)
    previous = worker.read(worker.INPUTS/'accepted-plan.json')
    before = {r['index'] for r in previous['available_original_partitions']}
    after = {r['index'] for r in plan['available_original_partitions']}
    assert len(after-before) == 51 and before < after
    assert after == set(range(256)) - {0, 43, 194, 200, 201}
    assert worker.choose(sorted(after-before), plan['additional_partitions']) == sorted(after-before)
    for i in before:
        with pytest.raises(ValueError):
            worker.choose([i], plan['additional_partitions'])


@pytest.mark.parametrize('change', ['duplicate', 'replace', 'truncate', 'historical'])
def test_schedule_is_exactly_the_unscheduled_receipts(change):
    plan = worker.read(worker.INPUTS/'plan.json')
    receipts = worker.read(worker.INPUTS/'archive-index.json')
    if change == 'duplicate':
        plan['additional_partitions'].append(147)
    elif change == 'replace':
        plan['additional_partitions'][0] = 68
    elif change == 'truncate':
        plan['additional_partitions'].pop()
    else:
        plan['transport_evidence'].pop(0)
    with pytest.raises(ValueError):
        worker.validate_expansion(plan, receipts)


@pytest.mark.parametrize('change',['omitted_archive','replaced_receipt','old_source','scope'])
def test_expansion_cannot_replace_accepted_evidence_or_shrink_the_original_goal(change):
    plan = deepcopy(worker.read(worker.INPUTS/'plan.json'))
    receipts = deepcopy(worker.read(worker.INPUTS/'archive-index.json'))
    if change == 'omitted_archive':plan['available_original_partitions'].pop(0)
    elif change == 'replaced_receipt':
        key = next(iter(worker.read(worker.INPUTS/'accepted-archive-index.json')['controls']))
        receipts['controls'][key]['archive_bytes'] += 1
    elif change == 'old_source':plan['parent_audit']['source_revision']='0'*40
    else:plan['required_cases']=73
    with pytest.raises(ValueError):worker.validate_expansion(plan,receipts)


@pytest.mark.parametrize('indices', [[], [True], [1, 1], [-1], [256], [43], [0], [1.0], '1'])
def test_transport_selection_rejects_missing_originals_and_invalid_indices(indices):
    available = [i for i in range(1, 68) if i != 43]
    with pytest.raises(ValueError):
        worker.choose(indices, available)


@pytest.mark.parametrize('path', ['python/grn_memory/catalog_validation.py', 'python/uv.lock',
                                 'python/scripts/collect_ciliberto_later_controls.py'])
def test_existing_science_or_environment_edits_are_rejected(monkeypatch, path):
    monkeypatch.setattr(worker.subprocess, 'check_output', lambda *a, **k: path + '\n')
    with pytest.raises(ValueError, match='Frozen numerical sources'):
        worker.check_source()


@pytest.mark.parametrize('kind', ['agreement', 'mismatch', 'interrupted'])
def test_cloud_worker_matches_existing_partition_audit_including_negative_results(branch, context, tmp_path, kind):
    directory, branch_row, _ = branch
    if kind == 'interrupted':
        interrupt(branch, context)
    elif kind == 'mismatch':
        record = worker.read(directory / (branch_row['record_id'] + '.json'))
        report = worker.read(directory / 'report.json')
        path = directory / record['traces']['scipy']['file']
        with np.load(path, allow_pickle=False) as data:
            times, values, names = data['times'].copy(), data['values'].copy(), data['observables'].copy()
        values[:, 0] *= 2
        np.savez_compressed(path, times=times, values=values, observables=names)
        record['traces']['scipy']['sha256'] = worker.digest(path)
        save(directory, report, record, context, recompute=True)
    paths, validation, _, _, cache = stage_fixture(branch, context, tmp_path)
    selection = worker.read(paths['selection'])
    artifact = worker.read(paths['snapshots'] / 'artifacts.json')['artifacts'][0]
    row = next(r for r in selection['selected'] if r['artifact_name'] == artifact['name'])
    run = worker.read(paths['snapshots'] / 'run.json')
    runner_sha = hashlib.sha256(subprocess.check_output(['git', 'show', worker.collector.RUN['head_sha'] +
        ':python/scripts/run_ciliberto_later_controls.py'], cwd=worker.ROOT)).hexdigest()
    expected = worker.collector.verify_partition(cache / 'evidence', row, context, runner_sha, validation)
    api = FakeGitHub()
    receipt = worker.transport.publish(cache / 'download.zip', artifact, 'archive-test', tmp_path / 'publication', api=api)
    index = tmp_path / 'archive-index.json'
    worker.write(index, {'controls': {str(artifact['id']): receipt}})
    scratch = tmp_path / 'scratch'
    provider = worker.transport.ReleaseArchiveProvider(index, scratch, api=api, max_bytes=1024**3)
    result = worker.verify_selected(provider, row, run, artifact, context, runner_sha, validation, tmp_path / 'worker')
    assert {key: result[key] for key in expected} == expected
    assert len(result['branches']) == len(row['branches'])
    assert all(b['status'] == 'not_started' for b in result['branches'] if b['record_id'] != branch_row['record_id'])
    actual = next(b for b in result['branches'] if b['record_id'] == branch_row['record_id'])
    assert actual['status'] == {'agreement': 'confirmed', 'mismatch': 'mismatch', 'interrupted': 'interrupted'}[kind]
    assert actual['verified_arrays'] == (3 if kind == 'interrupted' else 4)
    assert not result['complete_selected_diagnostics']
    assert not list(scratch.iterdir()) and (cache / 'download.zip').exists()
    assert (tmp_path / 'worker/partition-audit.json').exists()


def test_existing_output_is_not_modified(tmp_path):
    output = tmp_path / 'old'
    output.mkdir()
    original = output / 'original.json'
    original.write_text('original evidence\n')
    with pytest.raises(ValueError, match='fresh'):
        worker.verify_selected(None, {}, {}, {}, None, None, None, output)
    assert list(output.iterdir()) == [original] and original.read_text() == 'original evidence\n'


def test_wrong_reconstructed_original_is_rejected_before_numerical_audit(tmp_path):
    archive, evidence = tmp_path / 'download.zip', tmp_path / 'evidence'
    archive.write_bytes(b'wrong original bytes')
    evidence.mkdir()
    provider = lambda *a: nullcontext((archive, evidence, {}))
    artifact = {'size_in_bytes': archive.stat().st_size, 'digest': 'sha256:' + '0' * 64}
    with pytest.raises(ValueError):
        worker.verify_selected(provider, {}, {}, artifact, None, None, None, tmp_path / 'output')
    assert not (tmp_path / 'output/partition-audit.json').exists()
    assert archive.read_bytes() == b'wrong original bytes'
