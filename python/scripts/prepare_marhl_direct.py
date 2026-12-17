"""Recompute the eligible original producer checkpoint inventory, without integration."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from grn_memory import marhl_collection as col, marhl_cloud as cloud
from grn_memory.marhl_precision import digest, read, require

COLLECTION = 'c9d1bf7e1a5283687d97042c29831a598d1a40fa700e971b68d1d17efaf1ae1d'
SELECTION = 'ed20444decda8e1a6499bb98f5da29fdb4eb58581ed8aed14599907d45244248'


def prepare(root):
    require(digest(root/'collection.json') == COLLECTION and digest(root/'selection.json') == SELECTION,
            'Use the complete published 973-trajectory audit')
    data = read(root/'collection.json')
    plan, inventory = col.context()
    rows = col.validate_selection(read(root/'selection.json'), plan)['selected']
    require(not data['verification_errors'] and data['selection_sha256'] == SELECTION, 'Bad collection')
    latest = read(cloud.ROOT/'results/marhl-direct-20261216/terminal.json')
    eligible, failed, api = {}, {}, {}
    for row, task in zip(rows, data['tasks'], strict=True):
        i = row['index']
        require(task['index'] == i and task['job_id'] == row['job_id'], 'Mismatched selection')
        if 'recovery_revision' in row:
            continue  # Separate missing-output workflows own these parents.
        if task['status'] == 'preparation_failed':
            require(i == 1379 and task['execution_status'] == 'restore_failed' and
                    set(task['extracted_file_sha256']) == {'execution.json'} and not task['checkpoint'],
                    'Inspect any new failed restoration')
            failed[i] = dict(job=row['job_id'], archive_sha256=task['archive_sha256'])
            row = row['previous']
        elif task['status'] != 'checkpointed':
            continue
        run_id = row['run_id']
        if run_id not in api:
            api[run_id] = col.snapshot(root/'api', run_id, row['run_attempt'])
        run, jobs, artifacts, _ = api[run_id]
        job, = [j for j in jobs if j['name'] == cloud.job_name(i)]
        art, = [a for a in artifacts if a['name'] == row['artifact_name']]
        current = latest[str(run_id)]
        require(all(current[k] == run[k] for k in ('id', 'path', 'run_attempt', 'head_sha', 'event')),
                'Newer run is not the same original attempt')
        require(current['status'] == job['status'] == 'completed' and job['id'] == row['job_id']
                and job['conclusion'] == 'failure', 'Invalid original checkpoint job')
        col.validate_artifact(art, run, job, row)
        folder = root/'artifacts'/str(art['id'])
        require('sha256:'+digest(folder/'download.zip') == art['digest'], 'Original ZIP changed')
        result = col.verify_task(folder/'payload', row, plan, inventory)
        cp = result['checkpoint']
        require(result['status'] == 'checkpointed' and cp['portable_payload_verified'] and
                not cp['completed'] and cp['saved_samples'] > 0, 'Not a verified partial checkpoint')
        eligible[i] = dict(parent=row, artifact=art['id'], archive_sha256=art['digest'],
                           checkpoint_sha256=cp['sha256'], saved_samples=cp['saved_samples'])
    require(len(eligible) == 266 and set(failed) == {1379}, 'Unexpected original recovery inventory')
    return dict(selection=SELECTION, collection=COLLECTION, failed_restores=failed, eligible=eligible)


if __name__ == '__main__':
    print(json.dumps(prepare(Path(sys.argv[1])), sort_keys=True, indent=2))
