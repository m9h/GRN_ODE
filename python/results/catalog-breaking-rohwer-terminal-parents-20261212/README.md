# Rohwer controls after the original jobs ended

The 123 cases in model 35 share two controls with different endpoints.
Every case needs an untreated history through time 2,210 (partition 362)
and a sham through time 1,410 (partition 129). Different endpoints have
different sampling grids. We keep both histories. The scheduler puts the
shared sham first when continuing partition 129. No other ordering changes.

## Which results can be reused?

The [November inventory](../catalog-breaking-rohwer-later-continuation-20261126/)
had 232 archives. The last 279 original jobs have now returned archives too.
Of these, 121 and 420 are complete and 277 have unfinished work. Across the
original 512 partitions, three are complete (5, 121, 420), 508 have work
that can resume and partition 23 has its own missing-output recovery.
The 508 include earlier continuation selections. Check prior submissions
before scheduling anything.

The 511 original archives contain 13,753 verified trajectories. Their 10,902
histories comprise 3,137 terminal diagnostics (including disagreements and
failures), 508 resumable histories and 7,257 untouched histories. The other
22 histories belong to partition 23. These numbers exclude later recoveries
and the 750 first-stage histories. Never add them to a combined audit.

An offline restore of partition 129 verified 30 trajectories, seven complete
histories and a partial history. The remaining 58 requests cover that
partial history and 14 untouched histories. Restoring an archive runs no
integrations and establishes no new memory result.

## Verify from the python directory

Use the locked environment and the full git history. The first command
checks archived identities and inventory. The test suite uses fixtures.
Neither command starts a production simulation.

```sh
uv run --locked --extra test --extra jaxkineticmodel python -c "from scripts.rohwer_terminal_parents import check_bindings; print(len(check_bindings()['requirements']['continue_indices']))"
uv run --locked --extra test --extra jaxkineticmodel python -m pytest -q tests/test_rohwer_terminal_parents.py tests/test_rohwer_later_continuation_collection.py tests/test_continue_rohwer_later.py
```

The manifest pins six compressed API snapshots, the incremental archive
inventory, the previous manifest, and the original collection digest.
To regenerate from a retained full collector status and its matching raw
API directory, run the following with an unused output directory.

```sh
uv run --locked --extra test --extra jaxkineticmodel python scripts/rohwer_terminal_parents.py /path/to/collection/status.json /path/to/api /path/to/new-directory
```

The manifest alone cannot revalidate a numerical trajectory. That requires
the original ZIP and [pinned inputs](https://github.com/m9h/GRN_ODE/releases/tag/kinetics-rohwer-full-controls-20261118).
The [workflow](../../../.github/workflows/rohwer-later-continuation.yml)
checks the complete file inventory and arrays before continuing. Retrieval
from Actions depends on artifact retention. Archive the originals for replay.
The collector verifies old runs against their original source revision and
new runs against the updated manifest. No solver code, tolerance, branch
membership or evaluation criterion changed. Full case replay is still required.
