# Rohwer shared untreated control

All 123 selected cases in BIOMD0000000038 require a simulation without
stimulation or intervention through model time 2,210. Each trajectory
requires 221,001 samples. The sham through time 1,410 ends too early to
serve as this control.

The [first continuation](https://github.com/m9h/GRN_ODE/actions/runs/48952353894)
of partition 362 tried five histories. It increased the number of verified
trajectories from 27 to 45. The shared control was ninth and never ran.
The [queue](queue.json) records the state at selection time, including the
run, job, source revision, archive digest and checksum of every member.

| State in that archive | Histories | Verified trajectories |
|---|---:|---:|
| Finished | 10 | 40 |
| Interrupted | 2 | 5 |
| Untouched | 9 | 0 |

The second continuation starts with the shared control, then resumes the two
partial histories and keeps the other eight untouched histories in order.
There are 39 outstanding trajectories in this partition. Each history requires
RoadRunner and SciPy at the original and refined settings. The time limit can
leave requests unfinished. No case passes on the strength of a submission.

## Replaying the evidence

Use the full Git history, Python 3.12.13 as in the
[workflow](../../../.github/workflows/rohwer-later-continuation.yml) and the
unchanged [scientific inputs](https://github.com/m9h/GRN_ODE/releases/tag/kinetics-rohwer-full-controls-20261118).
From the Python directory, these checks require no integration.

```sh
uv sync --locked --extra test --extra jaxkineticmodel
uv run --locked --extra test --extra jaxkineticmodel python -m pytest -q tests/test_rohwer_second.py
uv run --locked --extra test --extra jaxkineticmodel python scripts/continue_rohwer_later.py \
  artifact --inputs "$INPUTS" --index 362
```

The artifact command should print `16621347451`. The workflow restores
that ZIP and rechecks the first continuation before using any results.
For a saved second-generation output, use the matching producer checkout
and a fresh path for the audit report.

```sh
uv run --locked --extra test --extra jaxkineticmodel python scripts/continue_rohwer_later.py \
  audit --inputs "$INPUTS" --index 362 --output "$EXTRACTED_OUTPUT" --audit-output "$REPORT"
```

The audit reconstructs the previous archive from retained trajectories and
the metadata in `ancestry/` and `lineage/`. It rechecks each outcome with
the original numerical code. For the full-case audit, keep the previous
descriptor until the new job finishes and its ZIP is available. Then replace
only the partition 362 descriptor. The collector verifies the run, source,
job and archive. All 512 partitions and 11,674 histories remain in scope.
