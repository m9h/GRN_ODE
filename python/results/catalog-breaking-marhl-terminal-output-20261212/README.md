# Recover missing Marhl outputs after all six original runs ended

The six original batches contain 1,520 trajectories across 380 branches and
12 selected cases. Of 1,102 tasks still pending in the preceding snapshot,
695 had new archives and 407 had no saved output. The 695 archives were
collected separately and excluded from this recovery.

The 407 missing jobs have two distinct histories.

- GitHub cancelled 54 before assigning a runner. Their job records have no steps.
- Another 353 failed before numerical integration. The logs show 351 failed
  GitHub metadata requests and two cases where the active job did not yet
  appear as running. Each also records that the upload path was empty.

The input directory preserves the complete earlier selection, six original
run, job and artifact inventories, and relevant error lines plus SHA-256
hashes of all 353 full decoded logs. The local evidence collection retains
the original decoded logs. The binding fixes all inputs and the exact missing
indices. The validator derives this selection again, checks earlier task
ancestry and ignores all tasks with a saved archive or previous recovery.

The unchanged numerical producer is
`a3778b8cbb8bfdc16a9ddd4bbe84dd213fdf1022`. The previous five-task recovery
and sixteen cancelled-task recovery remain readable under their original
source identities. The new adapter reuses the existing worker and checkpoint
restoration logic. Before integration it verifies the current run, its Linux
validation job, the original job identity and continued absence of the original
output. A stale current-job status triggers at most two additional metadata
checks. It cannot bypass the required running status.

## Verification and collection

From the Python directory, use the environment described by the pinned
Marhl requirements and the collection workflow. The following checks perform
no numerical integration.

```sh
uv run --no-sync python -B scripts/run_marhl_failed_output.py check --terminal-inventory
uv run --no-sync python -B -m pytest -q tests/test_marhl_terminal_output.py tests/test_marhl_failed_output.py tests/test_marhl_failed_transport.py
```

The workflow accepts an explicit JSON array of at most 256 missing indices.
Split the 407 tasks into disjoint batches. Record each accepted run and its
actual job matrix. For a continuation, supply the exact parent run and only
the indices with verified partial checkpoints. Use the same published revision
for that continuation.

Use the following form with the actual selection, API snapshots, source,
run and indices. Each successive binding must start from the latest combined
selection, including any other continuations. Add the exact parent run with
`--resume-run` when binding a checkpoint continuation.

```sh
uv run --no-sync python -B scripts/run_marhl_failed_output.py bind --terminal-inventory \
  --selection previous-selection.json --snapshots api --output new-selection.json \
  --run-id "$RECOVERY_RUN" --revision "$RECOVERY_REVISION" --task-indices "$TASK_INDICES"
uv run --no-sync python -B scripts/collect_marhl_precision.py audit \
  --selection new-selection.json --snapshots api --archives archives --output new-audit
```

The collector requires the full original selection and previous archive chain.
Checkpointed, missing and incomplete tasks cannot supply a complete trajectory.
Only a complete branch can enter the independent comparisons. The original
case scorer must still evaluate all twelve cases.
