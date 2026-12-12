"""Replay all 41 native outputs. Compare only observed, matching sample times."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from grn_memory import francois_native_capture as capture
from grn_memory.breaking_audit import require

REVISION = "f93c067b30cf4b9820950699cedb668dece9437e"
COLLECTION_SHA = "1bc006738d49a07cef6365e8cceb95501e395d64794f9c08ea6c1a6e09e6adc2"


def prefix(times, left, raw_times, right, names, complete):
    """Discard only a documented terminal off-grid row. Never search for a better match."""
    n = len(raw_times)
    require(left.shape == (len(times), len(names)) and right.shape == (n, len(names)),
            "Wrong array shape")
    require(1 < n <= len(times) and np.isfinite(times).all() and np.isfinite(raw_times).all()
            and np.all(np.diff(times) > 0) and np.all(np.diff(raw_times) > 0),
            "Invalid time axis")
    require(np.isfinite(left).all() and np.isfinite(right).all(), "Invalid value")
    if complete:
        require(n == len(times), "Short completed array")
    else:
        require(n < len(times) and times[n-2]+1e-9 < raw_times[-1] < times[n-1]-1e-9,
                "Expected one terminal off-grid sample")
        n -= 1
    require(np.allclose(raw_times[:n], times[:n], rtol=0, atol=1e-9), "Clock mismatch")
    x, y = left[:n], right[:n]
    err = abs(x-y)/(capture.ACCEPTANCE["atol"] +
                    capture.ACCEPTANCE["rtol"]*np.maximum(abs(x), abs(y)))
    require(np.isfinite(err).all(), "Invalid error")
    failed = err > 1
    bad = np.flatnonzero(failed.any(axis=1))
    i, j = np.unravel_index(np.argmax(err), err.shape)
    return dict(matched_samples=n, matched_until=float(times[n-1]),
                terminal_time=float(raw_times[-1]), excluded_rows=len(raw_times)-n,
                failed_sample_times=len(bad), first_failure=float(times[bad[0]]) if len(bad) else None,
                last_failure=float(times[bad[-1]]) if len(bad) else None,
                failed_observations=int(failed.sum()),
                failures_by_observable={s: int(failed[:, k].sum()) for k, s in enumerate(names)},
                max_scaled_error=float(err[i, j]), worst_time=float(times[i]), worst_observable=names[j])


def replay(root):
    path = root/"recorded-collection.json"
    require(capture.digest(path) == COLLECTION_SHA, "Wrong capture manifest")
    source = capture.read(path)
    ctx = capture.context()
    plan, _, info, grid, _ = ctx
    require(source["source_revision"] == REVISION and source["plan_sha256"] == capture.PLAN_SHA
            and [t["index"] for t in source["audited_branches"]] == list(range(41)),
            "Wrong capture selection")
    results = []
    for row in source["audited_branches"]:
        index = row["index"]
        directory = root/"fresh-audit"/f"branch-{index}"
        require(directory.resolve() == directory and directory.is_dir(), "Unsafe capture directory")
        for name, expected in row["evidence_sha256"].items():
            target = directory/name
            require(target.resolve() == target and target.is_file() and capture.digest(target) == expected,
                    "Changed original payload")
        audit = capture.audit_result(directory, index, ctx=ctx, expected_revision=REVISION)
        require(all(audit[k] == row[k] for k in ("status", "record_id", "verified_complete_arrays",
                                                 "comparison", "native_copasi")), "Changed native outcome")
        complete = audit["native_copasi"]["completed"]
        with np.load(directory/"roadrunner.npz", allow_pickle=False) as rr, \
                np.load(directory/"copasi-raw.npz", allow_pickle=False) as raw:
            columns, values = raw["columns"].tolist(), raw["values"]
            names = info["observables"]
            require(columns[0] == "Time" and all(columns.count(f"[{s}]") == 1 for s in names)
                    and rr["observables"].tolist() == names, "Incorrect raw observable mapping")
            rhs = values[:, [columns.index(f"[{s}]") for s in names]]
            require(np.allclose(grid, rr["times"], rtol=0, atol=1e-9), "Wrong reference clock")
            check = prefix(rr["times"], rr["values"], values[:, 0], rhs, names, complete)
        if complete:
            comp = row["comparison"]
            require(check["max_scaled_error"] == comp["max_scaled_error"] and
                    (check["failed_sample_times"] == 0) == comp["passed"], "Full replay differs")
        results.append(dict(record_id=row["record_id"], index=index, status=row["status"], **check))
    short = [r for r in results if r["excluded_rows"]]
    require(len(short) == 16 and {r["record_id"] for r in short} ==
            set(plan["original_incomplete_branch_ids"]), "Original incomplete branch set differs")
    return dict(model_id=capture.MID, source_revision=REVISION, manifest_sha256=COLLECTION_SHA,
                plan_sha256=capture.PLAN_SHA, acceptance=capture.ACCEPTANCE, histories=results,
                original_status_counts=dict(Counter(r["status"] for r in results)),
                truncated=len(short), truncated_with_prior_disagreement=sum(
                    bool(r["failed_sample_times"]) for r in short),
                matched_samples_in_truncated=sum(r["matched_samples"] for r in short),
                integrations_performed=0, recovered_cases_claimed=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native_release", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = replay(args.native_release.resolve())
    with args.output.open("x") as out:
        json.dump(result, out, indent=2, sort_keys=True, allow_nan=False)
        out.write("\n")
    print(result["original_status_counts"], result["truncated_with_prior_disagreement"])
