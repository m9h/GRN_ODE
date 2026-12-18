"""Exercise second-generation ancestry with fixture arrays and no integrations."""
from copy import deepcopy

import pytest

from scripts import continue_rohwer_later as runner
from scripts import collect_rohwer_later_continuation as collector
from scripts import rohwer_second as second
from test_continue_rohwer_later import prepared
from test_rohwer_later_controls import context, synthetic
from test_rohwer_later_collection import branch
from test_rohwer_later_continuation_collection import api, captured, make_api, descriptor, uploaded


def test_actual_partition_and_unique_queue(captured):
    q = second.queue()
    ctx = dict(captured, scientific=(None, dict(full_untreated_control=q['full_untreated_control'],
               cases=range(123), branches=range(11674))))
    selected = second.attach(ctx)
    assert runner.inputs.selected_part(ctx, 362)['parent_verified_arrays'] == 27
    part = runner.inputs.selected_part(selected, 362)
    assert part['parent_verified_arrays'] == 45
    assert part['parent_artifact_id'] == 16621347451
    assert selected['second_order'][0] == q['full_untreated_control']
    assert sorted(selected['second_order'] + part['preserve_terminal_branch_ids']) == sorted(part['fixed_branch_ids'])
    assert all(p is ctx['requirements']['partitions'][i]
               for i,p in enumerate(selected['requirements']['partitions']) if i != 362)
    with pytest.raises(ValueError):
        second.attach(dict(ctx, scientific=(None, dict(ctx['scientific'][1],full_untreated_control='other'))))


def test_previously_bound_runs_do_not_acquire_later_parent(api):
    for revision in (runner.inputs.LEGACY, second.FIRST_REVISION, 'a'*40):
        binding = collector.bind(*make_api([362],revision))
        row = binding['selected'][362]
        assert len(binding['selected']) == 512 and binding['required_full_branches'] == 11674
        assert row['previous']['run_id'] == 44420020715
        if revision == 'a'*40:
            assert row['continuation_parent']['parent_run'] == 48952353894
            assert row['continuation_parent']['queue_sha256'] == second.QUEUE_SHA
        else:
            assert 'continuation_parent' not in row


def test_old_archive_not_accepted(tmp_path):
    old = tmp_path/'wrong.zip'
    old.write_bytes(b'older parent')
    with pytest.raises(ValueError,match='exact first continuation'):
        second.restore(old, tmp_path/'view', {}, runner.audit)
    assert not (tmp_path/'view').exists()


@pytest.mark.parametrize('available',[True,False])
def test_only_replace_first_generation_when_terminal_output_exists(tmp_path, api, captured, available):
    selected = make_api([362])
    files = None
    if available:
        _, artifact = uploaded(selected,362)
        files = {'total_count':1,'artifacts':[artifact]}
    bound = collector.Continuation(descriptor(tmp_path,selected,files))
    if available:
        bound.validate_original(captured['selection'], captured['snapshots'])
    else:
        with pytest.raises(ValueError, match='Keep the earlier continuation'):
            bound.validate_original(captured['selection'], captured['snapshots'])


@pytest.mark.parametrize('fault', ['generation','order','lineage','ancestry','extra','array','parent','record'])
def test_reconstructed_earlier_evidence_is_immutable(branch, context, tmp_path, monkeypatch, fault):
    original, first, part, old, _ = prepared(branch,context,tmp_path,partial=True)
    idx = part['index']
    monkeypatch.setattr(second, 'PARTITION', idx)
    def recheck(view, ctx, audit):
        result = audit(view,idx,original,run=first)
        return {v['record_id']: v for v in result['branches']}
    monkeypatch.setattr(second,'check_parent',recheck)
    new = deepcopy(original['requirements'])
    new['partitions'][idx].update(parent_run_id=first['id'],parent_artifact_id=456,
        parent_evidence_sha256={p.relative_to(old).as_posix():runner.digest(p) for p in old.rglob('*') if p.is_file()})
    order = part['resume_partial_branch_ids'] + part['unattempted_branch_ids']
    ctx = dict(original,requirements=new,second_order=order,binding_sha256=second.QUEUE_SHA)
    run = dict(first,id=first['id']+1)
    output = tmp_path/'second'
    execution = runner.initialize(old,output,idx,ctx,run)
    assert execution['generation'] == 2 and execution['work_order'] == order
    assert runner.audit(output,idx,ctx,run=run)['verified_arrays'] == 3
    if fault == 'generation':
        execution['generation'] = 1
    elif fault == 'order':
        execution['work_order'] = order[1:]
    elif fault == 'parent':
        execution['parent_artifact_id'] = 123
    elif fault == 'extra':
        (output/'ancestry/extra').write_text('untracked')
    elif fault == 'array':
        next(output.rglob('*.npz')).write_bytes(b'changed')
    elif fault == 'record':
        (output/order[0]/(order[0]+'.json')).write_text('{}')
    else:
        (output/fault/'execution.json').write_text('{}')
    runner.write(output/'execution.json',execution)
    with pytest.raises(ValueError):
        runner.audit(output,idx,ctx,run=run)
