# Schedule every unfinished Fuss trajectory

The original conditional-response experiment requires 1,309 branches, four
solver requests per branch, and eighteen selected case replays. Its 32 original
jobs process branches sequentially. A slow Radau integration can exhaust a job's
time allowance while later native requests have not yet started. Completed
arrays survive; an unfinished Radau integration cannot restore its internal
solver state from those array checkpoints.

This scheduling layer preserves the full **5,236-request** experiment. Its
immutable inventory identifies 1,785 completed arrays, 29 interrupted requests,
and 3,422 unstarted requests. It schedules only the 3,451 unfinished requests:

| Request family | Remaining requests | Scheduling |
|---|---:|---|
| COPASI and refined COPASI | 1,704 | 54 fixed groups of at most 32 |
| Radau and refined Radau | 1,747 | One request per job |

There are 1,801 jobs in the complete schedule. The default `[0,54]` selects a
native group and a Radau request for a future real-output pilot. It is an
execution selection; every job retains the full experiment scope. Completing
the pilot cannot establish case recovery or whole-model coverage.

## Mathematical and provenance constraints

The original producer is `1e09feb192eed1c7be6e59f5771518e49906f026`. All original
scientific source files remain unchanged. The new code lives in `scripts/` so
it does not change the original metadata's inventory of `grn_memory` modules.
The original equations, SBML model, reset trains, full observation grid, native
and Radau tolerance pairs, comparison criteria and case-scoring functions remain
fixed. The runner calls the original `protocol_trajectory` and
`scipy_protocol_trajectory` functions directly and checks the saved arrays with
the original `load_saved` validator.

`binding.json`, SHA-256
`17411ed01a592629d5293ffb1c1b79439c6f6fd77c7965aa224fa35a37348c10`,
pins the original complete collection and the request plan. The complete
5,236-entry task inventory is rederived from all 32 original partition records;
the job schedule must cover every unfinished request exactly once and exclude
every completed array. Original record and array hashes remain associated with
their original run, job, partition and artifact identities. The full prior
collection remains retained; this scheduling layer does not replace it.

Production requires the original Linux x86_64, Python 3.12.13 environment and
the unchanged uv lockfile. The runtime metadata must match before integration
starts. Each worker also checks its exact published source, the successful
matching validation job, its actual running job identity, and the terminal
original parent jobs. Metadata replacement is atomic, preserving the last complete
report if a later write is interrupted. Preparation errors are recorded separately from numerical
attempts. Original failed numerical requests and completed arrays are not
silently rerun.

The execution allowance remains 19,200 seconds between requests, a 19,800-second
command timeout, and a six-hour job limit. Separating Radau requests avoids
spending the same allowance on preceding requests. Individual integrations may
still exceed that limit; no completion-time guarantee is made.

## Implementation status

The immutable schedule, worker, exact runtime/source admission checks, and
per-request full-array verifier are implemented. The focused local gate passes
**153 tests** across the new worker and the existing numerical, partition,
continuation and collection suites. Synthetic parity tests compare every new
request with the original branch runner, including final-sample disagreement,
solver exceptions and incorrect observation grids. Synthetic data are never
reported as biochemical results.

**Cloud-output collection and complete-case assembly are still required.**
They must bind actual workflow artifacts, preserve all original completed arrays
and interrupted histories, recompute the four-request branch comparisons, and
run the unchanged complete eighteen-case audit. The workflow has not been
dispatched, its Linux gate has not yet run, and no new simulation is claimed.
Do not start a production batch until its artifact collection is reviewable and
validated. This is a partial implementation of the complete recovery workflow.

## Local verification

From `python/`, in the existing frozen environment:

```sh
uv run --locked --extra test --extra jaxkineticmodel --extra delay \
  python -B scripts/fuss_request_runner.py check
uv run --locked --extra test --extra jaxkineticmodel --extra delay \
  python -B -m pytest -q \
  tests/test_fuss_request_runner.py tests/test_scipy_breaking_controls.py \
  tests/test_scipy_case_resume.py tests/test_scipy_case_partitions.py \
  tests/test_scipy_breaking_case_audit.py tests/test_scipy_case_collection.py
```

The offline `check` permits a different audit platform while verifying recorded
runtime metadata and the unchanged scientific sources. Production explicitly
uses `context(live_environment=True)`; there is no CLI option to bypass it.
Original ZIPs, raw outputs, failure records and completed array bytes must remain
available for the subsequent complete collection and case replay.
