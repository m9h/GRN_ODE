"""Extend the first continuation inventory with the 279 formerly pending jobs.

The evidence is a delta against the pinned original capture. The two numerical
batches, model, grids and 512 original selections remain unchanged.
"""
import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import gzip
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import rohwer_later_continuation_inputs as initial
from scripts.rohwer_later_continuation_inputs import capture, original, selected_part, verify_parent, RESUMABLE
from scripts.run_rohwer_later_controls import digest, read, require, write

DATA = ROOT/'results/catalog-breaking-rohwer-terminal-parents-20261212'
BINDING_SHA = '068d5d494d3396ca35ce081c4ad67c867615f1b8fad7fa7ae64e01b361b9bd9c'
LEGACY = '762d8812b516c10e90892a230a0baee3423988b6'
SHAM = 'e6f3b1f1abf6931cfc28d96dc93a35de44816d183640a52defb6c9bf8dbb2d95'
SNAPSHOTS = [f'batch-{b}/{name}' for b in range(2) for name in ('run', 'jobs', 'artifacts')]


def encode_parent(p, selection):
    """Retain the entire original file inventory and all branch outcomes."""
    require(all(p[k] == selection[k] for k in selection if k != 'branches'),
            'Collected job identity differs')
    rows = p['branches']
    require([{k: b[k] for k in ('record_id', 'sample_count', 'origin')} for b in rows]
            == selection['branches'], 'Original branch inventory differs')
    require(not p['unverified_checkpoint_files'] and not any(b.get('unverified_arrays') for b in rows),
            'Unverified evidence cannot seed a continuation')
    states = []
    for b in rows:
        state, n = b['status'], b['verified_arrays']
        require(state in {'confirmed', 'mismatch', 'incomplete', 'not_started'} | initial.RESUMABLE
                and b['complete_diagnostic'] == (state in {'confirmed', 'mismatch', 'incomplete'})
                and type(n) is int and 0 <= n <= 4, 'Unknown or inconsistent branch status')
        require((state != 'not_started' or n == 0) and
                (state not in ('confirmed', 'mismatch') or n == 4), 'Wrong array count')
        states.append([state, n])
    return dict(index=p['index'], artifact_id=p['artifact_id'], archive_sha256=p['archive_sha256'],
                evidence_sha256=p['evidence_sha256'], execution_sha256=p['execution_sha256'], states=states)


def parent_row(item, row, artifact):
    bids = [b['record_id'] for b in row['branches']]
    require(item['index'] == row['index'] and item['artifact_id'] == artifact['id'] and
            item['archive_sha256'] == artifact['digest'], 'Wrong parent archive')
    hashes = item['evidence_sha256']
    require(hashes['execution.json'] == item['execution_sha256'], 'Wrong parent execution')
    terminal, partial, waiting, outcomes = [], [], [], Counter()
    arrays = 0
    for bid, (status, n) in zip(bids, item['states'], strict=True):
        require(type(n) is int and 0 <= n <= 4, 'Invalid array count')
        arrays += n
        if status in ('confirmed', 'mismatch', 'incomplete'):
            require(status == 'incomplete' or n == 4, 'Missing terminal arrays')
            terminal.append(bid)
            outcomes[status] += 1
        elif status in initial.RESUMABLE:
            partial.append(bid)
        else:
            require(status == 'not_started' and n == 0, 'Unexpected unfinished outcome')
            waiting.append(bid)
    require(sum(path.endswith('.npz') for path in hashes) == arrays, 'Trajectory count differs')
    return dict(index=row['index'], batch_index=row['batch_index'], fixed_branch_ids=bids,
                parent_state='eligible_for_continuation' if partial or waiting else 'complete',
                parent_run_id=row['run_id'], parent_job_id=row['job_id'], parent_artifact_id=artifact['id'],
                parent_archive_sha256=artifact['digest'], parent_evidence_sha256=hashes,
                parent_execution_sha256=item['execution_sha256'], parent_verified_arrays=arrays,
                preserve_terminal_branch_ids=terminal, resume_partial_branch_ids=partial,
                unattempted_branch_ids=waiting, terminal_status_counts=dict(outcomes))


def verify_pages(ctx, snapshots):
    runs = [page['run'] for page in snapshots]
    require(original.bind_selection(ctx['plan'], runs, [p['jobs'] for p in snapshots]) == ctx['selection'],
            'Terminal job mapping differs')
    artifacts = {}
    for batch, page in enumerate(snapshots):
        jobs = {j['id']: j for j in page['jobs']['jobs']}
        require(page['run']['status'] == 'completed' and all(j['status'] == 'completed' for j in jobs.values()),
                'Original producers must be terminal')
        rows = ctx['selection']['selected'][batch*256:(batch+1)*256]
        by_name = {a['name']: a for a in page['artifacts']['artifacts']}
        require(len(by_name) == page['artifacts']['total_count'] == len(page['artifacts']['artifacts']) and
                set(by_name) == {row['artifact_name'] for row in rows if row['index'] != 23},
                'Incomplete or duplicate artifact inventory')
        for row in rows:
            if row['index'] == 23:
                capture.validate_missing(row, page['run'], page['jobs'], page['artifacts'])
                continue
            artifact = by_name[row['artifact_name']]
            original.validate_artifact(row, page['run'], jobs[row['job_id']], artifact)
            artifacts[row['index']] = artifact
    require(len({a['id'] for a in artifacts.values()}) == 511, 'Repeated artifact')
    return artifacts


def build(collection, snapshots, output):
    """Rebuild the deterministic delta from the verified offline collection."""
    ctx = initial.check_bindings()
    data = read(collection)
    require(not data['collection_errors'] and not data['pending_indices'] and
            data['missing_artifacts'] == [{'index': 23, 'reason': 'no_artifact'}] and
            data['plan_sha256'] == original.PLAN_SHA, 'Incomplete collection')
    hashes = data['preserved_api_snapshots']['sha256']
    require(hashes['selection'] == digest(capture.INPUTS/'original-selection.json'),
            'Changed original selection')
    raw = {key: (snapshots/(key+'.json')) for key in SNAPSHOTS}
    require(all(digest(path) == hashes[k] for k, path in raw.items()), 'Wrong terminal API bytes')
    pages = [{name: read(raw[f'batch-{b}/{name}']) for name in ('run','jobs','artifacts')}
             for b in range(2)]
    artifacts = verify_pages(ctx, pages)
    records = {p['index']: p for p in data['partitions']}
    require(len(records) == len(data['partitions']) == 511 and records.keys() == artifacts.keys(),
            'Every original output required exactly once')
    delta = []
    for i, p in sorted(records.items()):
        row = ctx['selection']['selected'][i]
        item = encode_parent(p, row)
        part = parent_row(item, row, artifacts[i])
        if i in ctx['requirements']['pending_indices']:
            delta.append(item)
        else:
            require(part == ctx['requirements']['partitions'][i], f'Earlier parent {i} changed')
    output.mkdir(parents=True, exist_ok=False)
    files = {}
    for key, path in raw.items():
        name = key+'.json.gz'
        dst = output/name
        dst.parent.mkdir(exist_ok=True)
        dst.write_bytes(gzip.compress(path.read_bytes(), mtime=0))
        files[name] = digest(dst)
    name = 'parents.json.gz'
    payload = json.dumps(delta, sort_keys=True, separators=(',', ':')).encode()
    (output/name).write_bytes(gzip.compress(payload, mtime=0))
    files[name] = digest(output/name)
    write(output/'binding.json', dict(files=files, previous=initial.BINDING_SHA,
          plan_sha256=original.PLAN_SHA, collection_sha256=digest(collection), captured_at=data['checked_at'],
          original_snapshots_sha256=hashes, selection_size=512, additions=len(delta)))
    print(digest(output/'binding.json'))


def extend(ctx, binding, pages, delta):
    artifacts = verify_pages(ctx, pages)
    req = deepcopy(ctx['requirements'])
    parts = req['partitions']
    require([item['index'] for item in delta] == req['pending_indices'],
            'Each previously pending job is required once, in order')
    for item in delta:
        i = item['index']
        parts[i] = parent_row(item, ctx['selection']['selected'][i], artifacts[i])
    for i, artifact in artifacts.items():
        require(parts[i]['parent_artifact_id'] == artifact['id'] and
                parts[i]['parent_archive_sha256'] == artifact['digest'], 'Original artifact identity changed')
    req.update(pending_indices=[], complete_indices=[p['index'] for p in parts if p['parent_state']=='complete'],
               continue_indices=[p['index'] for p in parts if p['parent_state']=='eligible_for_continuation'],
               parent_arrays=sum(p.get('parent_verified_arrays', 0) for p in parts),
               terminal_diagnostics=sum(len(p.get('preserve_terminal_branch_ids', [])) for p in parts),
               resumable_diagnostics=sum(len(p.get('resume_partial_branch_ids', [])) for p in parts),
               unstarted_diagnostics=sum(len(p.get('unattempted_branch_ids', [])) for p in parts),
               source_collection_sha256=binding['collection_sha256'], captured_at=binding['captured_at'])
    require(req['complete_indices'] == [5, 121, 420] and req['missing_indices'] == [23]
            and len(req['continue_indices']) == 508 and req['parent_arrays'] == 13753
            and (req['terminal_diagnostics'], req['resumable_diagnostics'],
                 req['unstarted_diagnostics']) == (3137, 508, 7257),
            'Incomplete terminal parent inventory')
    require(SHAM in parts[129]['unattempted_branch_ids'], 'Expected the shared sham in partition 129')
    return dict(ctx, requirements=req, snapshots=pages, binding=binding, binding_sha256=BINDING_SHA)


def check_bindings():
    require(digest(DATA/'binding.json') == BINDING_SHA, 'Terminal binding differs')
    binding = read(DATA/'binding.json')
    require(binding['previous'] == initial.BINDING_SHA and binding['plan_sha256'] == original.PLAN_SHA
            and binding['selection_size'] == 512 and binding['additions'] == 279 and
            set(binding['files']) == {'parents.json.gz', *(k+'.json.gz' for k in SNAPSHOTS)},
            'Unexpected terminal source or file set')
    def payload(name):
        path = DATA/name
        require(path.resolve() == path and digest(path) == binding['files'][name], 'Changed payload: '+name)
        data = gzip.decompress(path.read_bytes())
        if name != 'parents.json.gz':
            require(sha256(data).hexdigest() == binding['original_snapshots_sha256'][name[:-8]],
                    'Snapshot differs from audited bytes')
        return json.loads(data)
    pages = [{name: payload(f'batch-{b}/{name}.json.gz') for name in ('run', 'jobs', 'artifacts')}
             for b in range(2)]
    return extend(initial.check_bindings(), binding, pages, payload('parents.json.gz'))


def by_revision(revision):
    if revision == LEGACY:
        return dict(initial.check_bindings(), binding_sha256=initial.BINDING_SHA)
    return check_bindings()


def work_order(part, context):
    order = part['unattempted_branch_ids'] + part['resume_partial_branch_ids']
    # The 1,410-time-unit sham is required in all 123 first trials. Keep
    # every other branch in the original order and preserve prior runs.
    if context.get('binding_sha256') == BINDING_SHA and part['index'] == 129 and SHAM in order:
        return [SHAM] + [bid for bid in order if bid != SHAM]
    return order


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('collection', type=Path)
    parser.add_argument('snapshots', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    build(args.collection, args.snapshots, args.output)
