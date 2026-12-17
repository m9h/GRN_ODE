"""Run one exact restoration or attach a checked job matrix to the full selection."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from grn_memory import marhl_direct as direct
from grn_memory.marhl_precision import require, read, write_json


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=['check', 'select', 'compute', 'bind'])
    p.add_argument('--task-indices')
    p.add_argument('--resume-run', type=int)
    p.add_argument('--task', type=int)
    p.add_argument('--output', type=Path)
    p.add_argument('--selection', type=Path)
    p.add_argument('--snapshots', type=Path)
    p.add_argument('--revision')
    p.add_argument('--attempt', type=int, default=1)
    p.add_argument('--run-id', type=int)
    args = p.parse_args()
    if args.command == 'check':
        print(len(direct.context()), 'eligible verified checkpoints')
        return 0
    if args.command == 'select':
        print('tasks='+json.dumps(direct.select_tasks(args.task_indices, args.resume_run)))
        return 0
    require(args.output and not args.output.exists(), 'New output required')
    if args.command == 'compute':
        status = direct.execute(direct.transport.GitHub(direct.col.REPOSITORY),
            int(os.environ['GITHUB_RUN_ID']), int(os.environ['GITHUB_RUN_ATTEMPT']),
            os.environ['GITHUB_SHA'], args.task, args.output, args.resume_run)
        print(args.task, status)
        return 0 if status == 'completed' else 2
    require(args.run_id and args.revision and args.snapshots and args.selection, 'Complete binding inputs required')
    result = direct.rebind(read(args.selection), args.snapshots, args.run_id, args.attempt, args.revision,
                           json.loads(args.task_indices), args.resume_run)
    write_json(args.output, result)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
