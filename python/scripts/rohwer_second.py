"""Authenticate the second continuation of the long untreated Rohwer control.

Keep the first continuation's terminal results and all its arrays in place.
Rebuild its exact directory view during collection so its original auditors
can check both generations without trusting any later completion claims.
"""
from pathlib import Path
import os
import shutil
import tempfile

from scripts import rohwer_terminal_parents as inputs
from scripts.run_rohwer_later_controls import digest, read, require

FIRST_REVISION = '15615d568702e2ef34a4fa05c63e0fd1ca5d5bda'
PARTITION = 362
QUEUE = Path(__file__).resolve().parents[1]/'results/rohwer-untreated-20261218/queue.json'
QUEUE_SHA = '02d163983c24e9efb14e3d14e3772c2fb68e92bf59aaaf540f5486e234b923ac'


def queue():
    require(not QUEUE.is_symlink() and digest(QUEUE) == QUEUE_SHA, 'Second parent binding differs')
    return read(QUEUE)


def attach(context):
    """Replace only the partition's source. The original scientific plan stays intact."""
    q = queue()
    index = q['partition']
    part = inputs.selected_part(context, index)
    inventory = context['scientific'][1]
    baseline = inventory['full_untreated_control']
    order = q['work_order']
    fixed = part['fixed_branch_ids']
    require(index == PARTITION and baseline == q['full_untreated_control'] == order[0]
            and len(inventory['cases']) == q['cases'] == 123
            and len(inventory['branches']) == q['required_histories'] == 11674
            and q['revision'] == inputs.LEGACY, 'Wrong control or reduced scope')
    require(len(q['preserve_terminal']) == 10 and len(q['partial']) == 2
            and order[1:3] == q['partial'] and len(order) == 11
            and len(fixed) == 21 and set(q['preserve_terminal'] + order) == set(fixed)
            and q['evidence_sha256']['execution.json'] == q['execution_sha256']
            and sum(k.endswith('.npz') for k in q['evidence_sha256']) == q['verified_arrays'] == 45,
            'Unfinished or terminal history omitted')
    parts = list(context['requirements']['partitions'])
    parts[index] = dict(part, parent_run_id=q['parent_run'], parent_job_id=q['parent_job'],
        parent_artifact_id=q['artifact'], parent_archive_sha256=q['sha256'],
        parent_execution_sha256=q['execution_sha256'], parent_evidence_sha256=q['evidence_sha256'],
        parent_verified_arrays=q['verified_arrays'], preserve_terminal_branch_ids=q['preserve_terminal'],
        resume_partial_branch_ids=q['partial'], unattempted_branch_ids=[order[0], *order[3:]])
    return dict(context, requirements=dict(context['requirements'], partitions=parts),
                second_order=order, binding_sha256=QUEUE_SHA)


def check_parent(evidence, context, audit):
    q = queue()
    execution = read(evidence/'execution.json')
    require(execution['run_id'] == str(q['parent_run']) and execution['run_attempt'] == '1'
            and execution['source_revision'] == q['revision'], 'First continuation identity changed')
    old = inputs.by_revision(q['revision'])
    require(old['plan'] == context['plan'], 'First continuation used a different plan')
    old.update(scientific=context['scientific'], input_validation=context['input_validation'])
    checked = audit(evidence, PARTITION, old, revision=q['revision'])
    rows = checked['branches']
    require(checked['execution_sha256'] == q['execution_sha256']
            and checked['verified_arrays'] == q['verified_arrays']
            and not checked['unverified_checkpoint_files'] and not any(b.get('unverified_arrays') for b in rows)
            and [b['record_id'] for b in rows if b['complete_diagnostic']] == q['preserve_terminal']
            and [b['record_id'] for b in rows if b['status'] == 'interrupted'] == q['partial']
            and {b['record_id'] for b in rows if b['status'] == 'not_started'}
                == set(q['work_order']) - set(q['partial']), 'First continuation outcomes differ')
    return {b['record_id']: b for b in rows}


def restore(archive, evidence, context, audit):
    q = queue()
    require(archive.is_file() and not archive.is_symlink() and 'sha256:' + digest(archive) == q['sha256'],
            'Use the exact first continuation ZIP')
    files = inputs.original.verify_zip(archive, evidence, extract=True)
    require(files == q['evidence_sha256'], 'First continuation archive contents differ')
    check_parent(evidence, context, audit)


def replay_parent(output, context, audit):
    """Reassemble the earlier metadata alongside the unchanged original arrays."""
    part = inputs.selected_part(context, PARTITION)
    files = part['parent_evidence_sha256']
    ancestry = output/'ancestry'
    require({p.relative_to(ancestry).as_posix() for p in ancestry.rglob('*') if p.is_file()}
            == {k.removeprefix('lineage/') for k in files if k.startswith('lineage/')},
            'First continuation lineage inventory changed')
    with tempfile.TemporaryDirectory(prefix='rohwer-first-continuation-') as temp:
        view = Path(temp)
        for key, expected in files.items():
            folder = key.split('/')[0]
            if folder == 'lineage':
                path = ancestry/key.removeprefix('lineage/')
            elif key == 'execution.json' or (folder in part['resume_partial_branch_ids'] and not key.endswith('.npz')):
                path = output/'lineage'/key
            else:
                path = output/key
            require(path.is_file() and not path.is_symlink() and digest(path) == expected,
                    'First continuation evidence changed: ' + key)
            target = view/key
            target.parent.mkdir(exist_ok=True, parents=True)
            try:
                os.link(path, target)
            except OSError:
                shutil.copyfile(path, target)
        return check_parent(view, context, audit)
