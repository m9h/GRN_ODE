"""Check archived input identities and scheduling without integrating any ODEs."""
from copy import deepcopy
import gzip
import json

import pytest

from scripts import rohwer_terminal_parents as parents
from scripts import collect_rohwer_later_continuation as collector


@pytest.fixture(scope='module')
def ctx():
    return parents.check_bindings()


def test_preserves_early_selection_and_eligibility(ctx):
    old = parents.by_revision(parents.LEGACY)
    assert old['binding_sha256'] == parents.initial.BINDING_SHA != ctx['binding_sha256']
    assert ctx['selection'] == old['selection']
    before, after = old['requirements'], ctx['requirements']
    assert len(before['continue_indices']) == 231
    assert set(after['continue_indices']) == set(range(512)) - {5, 23, 121, 420}
    assert set(after['continue_indices']) - set(before['continue_indices']) == (
        set(before['pending_indices']) - {121, 420})
    for i, part in enumerate(before['partitions']):
        if i not in before['pending_indices']:
            assert part == after['partitions'][i]
    with pytest.raises(ValueError):
        collector.selected_indices([129], old)


def test_sham_first_without_repeating_or_omitting_history(ctx):
    for i in ctx['requirements']['continue_indices']:
        part = parents.selected_part(ctx, i)
        queued = part['unattempted_branch_ids'] + part['resume_partial_branch_ids']
        order = parents.work_order(part, ctx)
        assert sorted(order + part['preserve_terminal_branch_ids']) == sorted(part['fixed_branch_ids'])
        if i == 129:
            assert part['parent_verified_arrays'] == 30 and len(order) == 15
            assert order == [parents.SHAM] + [bid for bid in queued if bid != parents.SHAM]
        else:
            assert order == queued


@pytest.mark.parametrize('fault', ['duplicate_job', 'artifact_digest', 'omission', 'parent_state', 'count'])
def test_bad_evidence_is_rejected(ctx, fault):
    old = parents.initial.check_bindings()
    pages = deepcopy(ctx['snapshots'])
    delta = json.loads(gzip.decompress((parents.DATA/'parents.json.gz').read_bytes()))
    if fault == 'duplicate_job':
        jobs = pages[0]['jobs']['jobs']
        jobs[1] = jobs[0]
    elif fault == 'artifact_digest':
        delta[0]['archive_sha256'] = 'sha256:'+'0'*64
    elif fault == 'omission':
        delta.pop()
    elif fault == 'parent_state':
        delta[0]['states'][0] = ['invalid', 0]
    else:
        delta[0]['states'][0][1] = 5
    with pytest.raises(ValueError):
        parents.extend(old, ctx['binding'], pages, delta)


def test_reject_modified_manifest(tmp_path, monkeypatch):
    (tmp_path/'binding.json').write_bytes((parents.DATA/'binding.json').read_bytes()+b' ')
    monkeypatch.setattr(parents, 'DATA', tmp_path)
    with pytest.raises(ValueError, match='Terminal binding'):
        parents.check_bindings()
