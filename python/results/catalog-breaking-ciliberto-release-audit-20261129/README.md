# Numerical audits of preserved Ciliberto outputs

The full computation produces hundreds of gigabytes of original trajectory
archives. This worker reconstructs and audits one preserved archive at a time
on a cloud runner. Its four-way scheduling limit and 16 GiB temporary-storage
budget bound local resource use. It runs no differential-equation integrations.

The expanded receipt inventory covers 251 original partitions, representing
610,714,115,958 original bytes. The receipt audits and independent manifest
checks are recorded in `plan.json`; every receipt is retained verbatim in
`archive-index.json`. These transport checks establish archive availability;
they do not establish numerical agreement. Each worker checks the original ZIP
size and SHA-256, every extracted payload file, and the complete numerical
partition with the existing `collect_ciliberto_later_controls.verify_partition`.
That validator reloads the arrays, applies the original comparisons, and
recomputes response windows. Matching a publisher's success status is insufficient.

The 200 previously scheduled archives are fixed at
`5bb3238975c6c64c0d8e756c4f1dfb2b57d8a749`. The files `accepted-plan.json` and
`accepted-archive-index.json` preserve those inputs. The workflow checks the
exact difference and schedules only the 51 additional partitions. The 51 new
manifests matched independent downloads. Each numerical audit still needs
to reconstruct its archive from the published chunks.

The earlier 66-receipt configuration remains fixed at
`9a72069c47a0b3aef5c59aa2caccc89b919d69e2`. Its exact inputs are retained in
`prior-plan.json` and `prior-archive-index.json`. The expansion rejects changes
to any of those receipts or to the original scientific scope. The second batch of 134
archive audits excluded all 66 submitted under that source.
Existing runs and their results must continue to use their original source.

The equations, environments, sample grids, integration requests, comparison
criteria and case-scoring code remain fixed at
`012f6dbb7d0734876bda9e349149bf658c5504b9`. A source check rejects changes to
existing Python code, environment files or original inputs. Only this new
orchestration, its tests and its scheduling metadata may differ. Tests compare
the worker's results with the original partition validator for agreeing,
disagreeing and interrupted synthetic trajectories, including all unstarted
branches. No synthetic test result is reported as a scientific finding.

The workflow's `partitions` input selects archive audit jobs only. Its default
`[147]` selects one newly available archive. Every job loads
and retains the full scope: **256 original control partitions, 6,859 later
controls, 7,334 total branches and 74 selected cases**. Original partition 43's
missing artifact and its separately audited recovery remain distinct. Original
partitions 0, 194, 200 and 201 also retain their separate preservation records.
Their absence from this receipt batch does not remove them from the audit.

Each job retains `partition-audit.json`, `audit-summary.json`, the full scope,
input validation and source hashes. Failed numerical comparisons and incomplete
integrations remain in successful audit outputs; a successful job means the
available evidence was checked. Corrupt or missing evidence fails the audit.
Only generated reconstruction and extraction files are removed. Published
original archives and previous evidence are retained.

The complete case replay remains required after all evidence is assembled.
This worker never claims case recovery or a whole-model pass. A fixed source
revision, accepted workflow run, actual job and original archive identity must
be bound before collecting a result. Do not resubmit an already accepted job
merely because it is queued or an observation timed out.

```sh
uv run --locked --extra test --extra jaxkineticmodel \
  python scripts/audit_ciliberto_release_partition.py check

uv run --locked --extra test --extra jaxkineticmodel \
  python scripts/audit_ciliberto_release_partition.py audit \
  --partition 147 --inputs /path/to/pinned-original-inputs \
  --output /path/to/new-audit --scratch /path/to/private-scratch
```
