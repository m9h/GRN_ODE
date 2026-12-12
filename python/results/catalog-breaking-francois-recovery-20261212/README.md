# François mixed feedback loop, BioModel BIOMD0000000539

Can a longer run alone rescue the archived trajectories? All 16 interrupted
COPASI outputs already disagree with RoadRunner before the interruption.
Appending a tail would preserve those disagreements. The data do not predict
what a fresh calculation with different numerical settings would do.

## What was checked on 12 December 2026

* The [original inventory](https://github.com/m9h/GRN_ODE/releases/tag/kinetics-francois-inventory-20261125)
  contains 118 intervention cases. Replaying the conditional search and its
  scores left 80 passing and 38 unresolved. The compressed JSON maps every
  potential trial in the 38 to its controls and includes the untreated baseline.
  Of 1,581 distinct histories, 1,228 agreed on the original summary test,
  249 disagreed, 16 were incomplete and 88 were never visited. Those 88 cover
  alternative branches that could be required if an earlier decision changes.
  Summary agreement does not establish agreement at every time point.
* [Native captures](https://github.com/m9h/GRN_ODE/releases/tag/kinetics-francois-native-capture-20261128)
  cover 41 histories for six unresolved decisions. Rechecking 25 complete pairs
  reproduced 17 agreements and eight disagreements. For each short COPASI
  output we discarded only the last off-grid sample and matched the earlier
  times to within 1e-9 without interpolation. Across 3,002,226 matched times
  and six observables, 1,881 values failed, all for species A. Each of the
  16 incomplete histories failed at least once.
* The comparison uses |x−y| / (1e−7 + 2e−5 max(|x|,|y|)) at each time and
  observable. Values above one fail. [Per-history results](prefixes.json)
  retain the first failure, worst discrepancy, and last matching grid time.
  No failed case was promoted.

## Reproduce the offline analysis

Extract francois-inventory-20261125.tar.gz from the inventory release. Follow
REPRODUCE.md from the native release in a separate checkout at
f93c067b30cf4b9820950699cedb668dece9437e to create fresh-audit. Set INV to
the extracted francois-inventory directory and NATIVE to the native release
directory containing recorded-collection.json, fresh-audit and the ZIPs.
From this revision's python directory use new output paths.

```sh
uv sync --locked --python 3.12.13 --extra test --extra delay --extra jaxkineticmodel
.venv/bin/python scripts/prepare_francois_recovery.py "$INV" inventory.json.gz
.venv/bin/python scripts/check_francois_prefix.py "$NATIVE" prefixes.json
.venv/bin/python -m pytest -q tests/test_francois_recovery.py
```

Compare decompressed inventory bytes and prefixes.json with this directory.
The pilot checks their SHA-256 digests. Neither replay integrates the model.

## Limited independent check

The manual workflow on kinetics-francois-recovery-inventory selects the
untreated control (0) and the truncated history with the largest observed
scaled error (17). This deliberate selection after inspection cannot estimate
a failure rate. For each it requests SciPy Radau with Jaxkineticmodel and
64-bit JAX derivatives at relative/absolute tolerances of 1e−11/1e−13 and
1e−12/1e−14. The two precision settings share an implementation. The original
reset schedule and 221,001 samples through model time 2210 are retained.

With a completed first attempt, set RUN and SHA to the run ID and head commit.
From python, download into a fresh directory and compare full trajectories
and incomplete COPASI prefixes separately.

```sh
gh run download "$RUN" --repo m9h/GRN_ODE --dir pilot-download
.venv/bin/python scripts/francois_radau_pilot.py audit --archives "$NATIVE" \
  --folder pilot-download --run-id "$RUN" --revision "$SHA"
```

A missing output blocks this audit. Even exact agreement on both selected
histories would leave the remaining controls and case decisions to validate.
