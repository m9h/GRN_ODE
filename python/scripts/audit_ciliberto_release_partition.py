"""Audit preserved original control partitions with the unchanged numerical code.

The work selection only schedules archive audits. Every result retains the
complete 256-partition, 7,334-branch, 74-case scope. No integration is performed.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import archive_release_chunks as transport
from scripts import audit_ciliberto_full_cases as full
from scripts import collect_ciliberto_later_controls as collector
from scripts import preserve_ciliberto_archives as courier

read, digest, require, write = transport.read, transport.digest, transport.require, transport.write_new
FROZEN_SOURCE = '012f6dbb7d0734876bda9e349149bf658c5504b9'
INPUTS = ROOT / 'results/catalog-breaking-ciliberto-release-audit-20261129'
PLAN_SHA = '9c6c53415b6b57c735b904676e3330d1be94e093ab2b3e7d477c58b7cd9833f5'
ALLOWED_ADDITIONS = {'python/scripts/audit_ciliberto_release_partition.py',
                     'python/tests/test_ciliberto_release_partition.py'}


def check_source():
    """The new scheduler cannot change existing science, environments or inputs."""
    changed = subprocess.check_output(['git', 'diff', '--name-only', FROZEN_SOURCE, '--', 'python'],
                                      cwd=ROOT, text=True).splitlines()
    require(all(name in ALLOWED_ADDITIONS or name.startswith(
        'python/results/catalog-breaking-ciliberto-release-audit-20261129/') for name in changed),
        'Frozen numerical sources, environment or original inputs changed')
    return {'frozen_numerical_source_revision': FROZEN_SOURCE,
            'audit_source_revision': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
            'orchestrator_sha256': digest(Path(__file__)),
            'frozen_module_sha256': {Path(m.__file__).name: digest(Path(m.__file__))
                                    for m in (transport, full, collector, courier)}}


def validate_expansion(plan, receipts):
    """The new capture retains every receipt used by already accepted audits."""
    require(plan['parent_audit'] == {
        'source_revision': '5bb3238975c6c64c0d8e756c4f1dfb2b57d8a749',
        'plan_sha256': 'a4c47b64266c2e0cf3d828cc9ed373cbfba2ccad44e117393e4d83fedd754ff1',
        'archive_index_sha256': '8b65b67777c2042ab20fd7b6037e2a41b88ce9df1bfb050eeebc0f0305238209',
        'available_archives': 200}, 'Original accepted audit identity differs')
    for name, key in [('plan', 'plan_sha256'), ('archive-index', 'archive_index_sha256')]:
        require(digest(INPUTS/f'accepted-{name}.json') == plan['parent_audit'][key],
                'Accepted audit inputs changed')
    previous = read(INPUTS/'accepted-plan.json')
    previous_receipts = read(INPUTS/'accepted-archive-index.json')['controls']
    require(len(previous['available_original_partitions']) == len(previous_receipts) == 200,
            'Previous receipt inventory differs')
    before = {row['index'] for row in previous['available_original_partitions']}
    required = set(range(256)) - {0, 43, 194, 200, 201}
    require(plan['additional_partitions'] == sorted(required - before),
            'Only previously unscheduled receipt partitions may be dispatched')
    require(plan['transport_evidence'][:-1] == previous['transport_evidence'],
            'Historical transport evidence changed')
    current = {row['index']:row for row in plan['available_original_partitions']}
    require(set(current) == required and len(plan['available_original_partitions']) == 251,
            'Full receipt inventory required')
    require(all(current.get(row['index']) == row for row in previous['available_original_partitions'])
            and all(receipts['controls'].get(key) == value for key,value in previous_receipts.items()),
            'A previously accepted archive or receipt was omitted or replaced')
    for key in ('frozen_numerical_source_revision','archive_plan_sha256','required_original_partitions',
                'required_later_control_branches','required_full_case_branches','required_cases'):
        require(plan[key] == previous[key], 'Original scientific scope changed')


def bound_inventory():
    source = check_source()
    require(digest(INPUTS / 'plan.json') == PLAN_SHA, 'Pinned audit transport plan changed')
    plan = read(INPUTS / 'plan.json')
    require(plan['frozen_numerical_source_revision'] == FROZEN_SOURCE
            and plan['archive_plan_sha256'] == courier.PLAN_SHA,
            'Frozen archive source changed')
    require(digest(INPUTS / 'archive-index.json') == plan['archive_index_sha256'], 'Archive receipt index changed')
    require((plan['required_original_partitions'], plan['required_later_control_branches'],
             plan['required_full_case_branches'], plan['required_cases']) == (256, 6859, 7334, 74),
            'The complete original scientific scope remains required')
    archive_plan = courier.load_plan()
    context, first_plan = full.load_context()
    scope = full.scope(context, first_plan)
    run, jobs, artifacts = (read(courier.INPUTS / 'api' / (n + '.json')) for n in ('run', 'jobs', 'artifacts'))
    require(jobs['total_count'] == len(jobs['jobs']) == len({j['id'] for j in jobs['jobs']}) == 257
            and artifacts['total_count'] == len(artifacts['artifacts']) == 255,
            'Full original job and artifact capture required')
    selection = collector.bind_selection(context[0], run, jobs)
    require(selection == read(courier.INPUTS / 'selection.json'), 'Full original selection differs')
    receipts = read(INPUTS / 'archive-index.json')
    validate_expansion(plan, receipts)
    available = plan['available_original_partitions']
    require(len(available) == len({r['index'] for r in available}) == 251
            and set(receipts) == {'controls'} and len(receipts['controls']) == 251,
            'Available receipt inventory differs')
    for item in available:
        original = archive_plan['selected'][item['index']]['artifact']
        require(original is not None and original['id'] == item['artifact_id']
                and original['digest'] == item['archive_sha256']
                and original['size_in_bytes'] == item['archive_bytes'], 'Original archive binding differs')
        receipt = receipts['controls'][str(original['id'])]
        require(receipt['artifact_id'] == original['id'] and receipt['archive_sha256'] == original['digest']
                and receipt['archive_bytes'] == original['size_in_bytes'] and receipt['fresh_download_verified'] is True
                and receipt['release_tag'] == archive_plan['selected'][item['index']]['release_tag'],
                'Preserved receipt does not describe the original archive')
        row = selection['selected'][item['index']]
        job = next(j for j in jobs['jobs'] if j['id'] == row['job_id'])
        collector.validate_job(row, run, job)
        collector.validate_artifact(row, run, job, original)
    return plan, archive_plan, context, scope, selection, run, jobs, source


def choose(indices, available):
    require(isinstance(indices, list) and indices and all(type(i) is int for i in indices)
            and len(set(indices)) == len(indices) and set(indices) <= set(available),
            'Choose unique available original archive indices; this cannot reduce scientific scope')
    return sorted(indices)


def verify_selected(provider, row, run, artifact, context, runner_sha, validation, output):
    """Use precisely the same ZIP and numerical validators as the full auditor."""
    require(not output.exists(), 'Use a fresh numerical audit output directory')
    output.mkdir(parents=True)
    with provider('controls', row, run, artifact) as (archive, evidence, preservation):
        transport.check_file(archive, artifact['size_in_bytes'], artifact['digest'].removeprefix('sha256:'))
        files = collector.verify_zip(archive, evidence)
        result = collector.verify_partition(evidence, row, context, runner_sha, validation)
        require([b['record_id'] for b in result['branches']] == [b['record_id'] for b in row['branches']],
                'The entire selected original partition must be audited')
        report = {**row, **result, 'artifact_id': artifact['id'], 'archive_sha256': artifact['digest'],
                  'evidence_sha256': files, 'archive_preservation': preservation}
        write(output / 'partition-audit.json', report)
    return report


def audit(index, bundle, output, scratch):
    require(not output.exists() and not output.is_symlink() and not scratch.is_symlink(), 'Use fresh safe output paths')
    require(not output.resolve().is_relative_to(scratch.resolve())
            and not scratch.resolve().is_relative_to(output.resolve())
            and not output.resolve().is_relative_to(bundle.resolve()), 'Evidence and temporary paths must be separate')
    plan, archive_plan, context, scope, selection, run, jobs, source = bound_inventory()
    choose([index], [r['index'] for r in plan['available_original_partitions']])
    row = selection['selected'][index]
    artifact = archive_plan['selected'][index]['artifact']
    validation = collector.producer.inputs.validate(bundle, collector.producer.MANIFEST_SHA)
    runner_sha = hashlib.sha256(subprocess.check_output(['git', 'show', collector.RUN['head_sha'] +
        ':python/scripts/run_ciliberto_later_controls.py'], cwd=ROOT)).hexdigest()
    provider = transport.ReleaseArchiveProvider(INPUTS / 'archive-index.json', scratch)
    report = verify_selected(provider, row, run, artifact, context, runner_sha, validation, output)
    write(output / 'scope.json', scope)
    write(output / 'input-validation.json', validation)
    write(output / 'source-proof.json', source)
    branches = report['branches']
    terminal = [b for b in branches if b['complete_diagnostic']]
    pairs = [c for b in branches for c in b.get('independent_audit', {}).get('comparisons', {}).values()]
    partial = [c for b in branches for c in b.get('comparisons', {}).values()]
    summary = {'checked_at': datetime.now(timezone.utc).isoformat(), 'model_id': scope['model_id'],
        'partition': index, **source, 'plan_sha256': PLAN_SHA, 'archive_index_sha256': plan['archive_index_sha256'],
        'source_selection_sha256': digest(courier.INPUTS / 'selection.json'),
        'original_artifact': artifact, 'original_job_id': row['job_id'],
        'archive_preservation': report['archive_preservation'],
        'partition_audit_sha256': digest(output / 'partition-audit.json'),
        'scope_sha256': digest(output / 'scope.json'), 'input_validation_sha256': digest(output / 'input-validation.json'),
        'full_partitions': 256, 'required_stage_branches': 6859, 'required_full_branches': 7334, 'required_cases': 74,
        'selected_branches': len(branches), 'verified_arrays': sum(b['verified_arrays'] for b in branches),
        'terminal_diagnostics': len(terminal), 'terminal_status_counts': dict(Counter(b['status'] for b in terminal)),
        'unfinished_status_counts': dict(Counter(b['status'] for b in branches if not b['complete_diagnostic'])),
        'terminal_comparisons': len(pairs), 'passing_terminal_comparisons': sum(c['passed'] for c in pairs),
        'partial_comparisons': len(partial), 'passing_partial_comparisons': sum(c['passed'] for c in partial),
        'complete_selected_diagnostics': report['complete_selected_diagnostics'],
        'fresh_release_download_audited': True, 'temporary_cache_cleaned': True,
        'numerical_integrations_performed': 0, 'case_recovery_claimed': False, 'whole_model_pass_claimed': False}
    require(check_source() == source, 'Audit source changed during verification')
    write(output / 'audit-summary.json', summary)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['check', 'matrix', 'audit'])
    parser.add_argument('--partitions', default='[147]')
    parser.add_argument('--partition', type=int)
    parser.add_argument('--inputs', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--scratch', type=Path)
    args = parser.parse_args()
    if args.operation in ('check', 'matrix'):
        plan, _, _, scope, _, _, _, source = bound_inventory()
        if args.operation == 'check':
            print(json.dumps({'available_archives': len(plan['available_original_partitions']),
                'full_partitions': 256, 'full_branches': len(scope['branches']), 'required_cases': 74,
                'numerical_integrations_performed': 0, **source}))
        else:
            indices = choose(json.loads(args.partitions), plan['additional_partitions'])
            matrix = {'include': [{'index': i} for i in indices]}
            print(json.dumps(matrix))
            if 'GITHUB_OUTPUT' in os.environ:
                with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
                    stream.write('matrix=' + json.dumps(matrix, separators=(',', ':')) + '\n')
    else:
        require(args.partition is not None and all(p is not None for p in (args.inputs, args.output, args.scratch)),
                'Declare partition, original inputs, output and temporary scratch')
        output_existed = args.output.exists()
        try:
            print(json.dumps(audit(args.partition, args.inputs, args.output, args.scratch)))
        except Exception as error:
            # A new directory can retain the error; an existing caller-owned output
            # is never overwritten. Numerical failures remain in successful audits.
            if not output_existed and args.output.is_dir() and not args.output.is_symlink() and not (args.output / 'audit-summary.json').exists():
                failure = args.output / 'audit-error.json'
                if not failure.exists():
                    write(failure, {'error': type(error).__name__ + ': ' + str(error), 'numerical_integrations_performed': 0})
            raise
