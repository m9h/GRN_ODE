# Continuing original Marhl calcium trajectories

The [16 December case audit](https://github.com/m9h/sf-cogsci-ingressing-minds/blob/701531e14f858ca42e190d71f8ca6889558bcde3/docs/evidence/marhl-continuations-20261216.json)
verified 973 of 1,520 trajectories. Two attempts to resume task 1379 stopped
before integration while requesting page one of the parent run's 241 jobs.
The archived failures identify the request but do not establish the server's
reason for the failure. The original checkpoint contains 218,009 of 221,001
requested samples. It is the remaining trajectory for CaER down, CaM down.

## Which states can be restored?

The preparation script checks the complete collection, its original selection
and each eligible job against the saved API inventory. The newer run statuses
in [terminal.json](terminal.json) confirm that all 13 parent runs ended on the
same attempt and source. The [manifest](parents.json) retains 265 interrupted
original producer jobs and the still-valid original parent for task 1379.
The other 26 checkpoints belong to the separate missing-output workflows.
The 255 tasks with no output need fresh computation.

During a continuation the runner requests the specific parent run, job and
artifact by ID. It checks them against the frozen inventory, including the
attempt, task name, source, archive and checkpoint hashes. The unmodified
[original restorer](https://github.com/m9h/GRN_ODE/blob/a3778b8cbb8bfdc16a9ddd4bbe84dd213fdf1022/python/grn_memory/marhl_cloud.py)
checks the ZIP and the exact Linux runtime and state before the numerical
worker may continue. The new wrapper records its own revision separately.
The collector compares the entire saved prefix to the parent after the run.
The equation code, input model, grid, resets, precisions, tolerances and
case scoring rules are unchanged.

## Recreate the input manifest

Run from the Python directory in the locked Marhl audit environment. The
original collection directory includes selection.json, collection.json, API
snapshots and archived payloads. Large raw archives are retained separately.

```sh
uv run --no-sync python -B scripts/prepare_marhl_direct.py "$COLLECTION" > /tmp/marhl-parents.json
cmp /tmp/marhl-parents.json results/marhl-direct-20261216/parents.json
uv run --no-sync python -B scripts/run_marhl_direct.py check
uv run --no-sync python -B -m pytest -q tests/test_marhl_direct.py
```

A dispatch specifies one terminal parent run and 1 to 20 unique original
indices from it. Check for a pending or newer continuation before submitting
any task. The selection below only validates eligibility.

```sh
uv run --no-sync python -B scripts/run_marhl_direct.py select --resume-run 44657261295 --task-indices '[1379]'
```

## Bind and audit

Use the latest combined selection. For 1379 only, retain both failed
restorations in the audit record and select their original parent as the
restart point. Neither failed child supplied a checkpoint or a trajectory.
The binding refuses to displace any row that differs from its frozen parent.

```sh
uv run --no-sync python -B scripts/run_marhl_direct.py bind \
  --selection "$PARENT_SELECTION" --snapshots "$API" --run-id "$CHILD_RUN" \
  --revision "$CHILD_SHA" --resume-run "$PARENT_RUN" --task-indices "$INDICES" \
  --output next-selection.json
uv run --no-sync python -B scripts/collect_marhl_precision.py audit \
  --selection next-selection.json --snapshots "$API" --archives "$ARCHIVES" --output new-audit
```

A validated checkpoint is partial evidence. A complete case requires all
four trajectories per history, agreement throughout the time grid, matched
controls and both conditional searches. This inventory alone adds no passes.
