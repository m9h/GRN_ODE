# Recover five Marhl jobs that failed before integration

Five original precision jobs failed while querying GitHub job metadata, before
the numerical worker started or an output directory was created. They left no
artifact. This recovery runs those five missing tasks with the original
equations, input protocols, observation grids, arithmetic settings and frozen
environment. It does not replace a recorded numerical disagreement.

| Task | Original run | Original job |
|---|---|---|
| 82 | 44608641889 | 135867883183 |
| 83 | 44608641889 | 135867883140 |
| 84 | 44608641889 | 135867883265 |
| 87 | 44608641889 | 135867885094 |
| 815 | 44625203552 | 136355820314 |

The original logs end in `marhl_cloud.execute` calling `binding`, followed by a
failed `gh api` subprocess. The frozen source calls this before `output.mkdir`
and `work.run_task`. The original wrapper did not retain the subprocess stderr,
so the underlying HTTP or network cause is unknown. Smaller metadata pages and
bounded retries improve recovery behavior; they are not proof of the old
failure's cause.

## Complete experiment and preserved evidence

The experiment still requires **1,520 numerical tasks, 380 branches and twelve
selected cases**. The complete selection retains every other task, including
earlier checkpoint continuations and the separate sixteen-task cancelled-job
recovery. The original producer remains
`a3778b8cbb8bfdc16a9ddd4bbe84dd213fdf1022`.

`binding.json`, SHA-256
`418f87a2f95c6481eb40e5cdd5dd0bbcf33e4ac50f87d431a66e11ee944b1d12`,
pins thirteen input files: the full selection, five-task plan, complete run/job/
artifact snapshots for both parent runs, and all five original job logs. Before
integration, the wrapper rechecks the exact failed parent and absence of its
artifact. It rejects a changed source, run attempt, live parent, or existing
output. Source checks cover the original numerical implementation and runtime
requirements as well as the new orchestration and its fixed evidence.

The new adapter is separate from `marhl_missing_output.py`, which continues to
validate the old cancelled-job recovery. New selection entries explicitly carry
`recovery_kind: failed_output` and their original failed-parent binding.
Collection preserves both kinds of recovery and their checkpoint ancestry.

## Execution and failure capture

Read-only metadata requests use at most three attempts, a sixty-second timeout
per attempt, and one- and two-second delays. The final error is retained.
Pagination checks a stable total and unique IDs; incomplete or malformed
inventories fail validation. A failure before job binding writes only an
`execution.json` diagnostic, with `job_id: null`, the pinned parent evidence,
and `numerical_integration_started: false`. The collector rejects numerical
payloads attached to that unbound failure. Existing evidence is never replaced.

The Linux workflow uses Ubuntu 24.04, Python 3.12.13 and uv with the unchanged
`environments/marhl-full-precision-requirements.txt`. Its validation job checks
the original inventory, both recovery adapters, transport, checkpoint prefixes,
and case mathematics before computation is allowed. Cold recovery always
selects all five tasks. The numerical worker retains its four-hour cooperative
budget and five-hour hard limit. A later checkpoint continuation must use the
same recovery source and exact parent run; completed trajectories are reused.

## Reproduction

From `python/`:

```sh
uv venv .venv-marhl --python 3.12.13
uv pip install --python .venv-marhl/bin/python -r environments/marhl-full-precision-requirements.txt
.venv-marhl/bin/python -B scripts/run_marhl_failed_output.py check
.venv-marhl/bin/python -B scripts/collect_marhl_precision.py check
```

After the matching Linux gate passes and the five actual recovery jobs exist,
capture complete run/job/artifact snapshots in the collector's
`RUN/attempt-N/{run,jobs,artifacts}.json` layout. Bind the full selection with
the exact published recovery commit:

```sh
.venv-marhl/bin/python -B scripts/run_marhl_failed_output.py bind \
  --selection existing-full-selection.json --snapshots api \
  --run-id RECOVERY_RUN --revision RECOVERY_COMMIT --output new-full-selection.json
.venv-marhl/bin/python -B scripts/collect_marhl_precision.py audit \
  --selection new-full-selection.json --snapshots api \
  --archives archives --output full-case-audit
```

Keep every original ZIP and predecessor snapshot. For a later checkpoint
continuation, specify the same `--resume-run PARENT_RUN` and
`--task-indices '[82,83]'` in the binding command and workflow inputs. A failed
preparation diagnostic is not a numerical checkpoint.

## Validation on 29 November 2026

The focused local suites passed **113 distinct tests**: 99 recovery, collection
and case tests, plus fourteen transport and failure-capture tests. Two workflow
checks were repeated after the final workflow edit. These checks include
synthetic execution and checkpoint continuation, input tampering, live-parent
rejection, existing-output rejection, old/new recovery coexistence, bounded
metadata retries, and rejection of numerical data in an unbound failure.

A fresh offline replay of the existing evidence completed successfully through
the updated collector. Its compact proof is
[`compatibility-verification.json`](compatibility-verification.json): all 1,520
task judgments match the previous collector apart from local paths; all 35
completed branch reports are byte-identical; all twelve case results and
numerical/scoring sources are unchanged. It reverified 315 completed arrays
and performed no new integration.

This is recovery readiness and compatibility evidence. It adds no trajectory,
case recovery or whole-model pass. The complete twelve-case audit remains open.
