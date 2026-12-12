"""Independent full-grid Radau checks for a held baseline and one unresolved history."""
import argparse
import gzip
import hashlib
from importlib.metadata import version
from itertools import combinations
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from grn_memory import francois_native_capture as native
from grn_memory.breaking_audit import require
from grn_memory.jax_protocols import supported_model
from grn_memory.scipy_reference import scipy_protocol_trajectory
from scripts.check_francois_prefix import REVISION as ORIGINAL, prefix
from scripts.collect_francois_native_capture import extract
from scripts.diagnose_scipy_breaking import load_saved

EVIDENCE = ROOT / "results/catalog-breaking-francois-recovery-20261212"
INVENTORY = "a9ffce1d924dfa73b6c3f8192b383ec405d9ece1fe124db53c962f51c2179849"
PREFIXES = "a3a3f78c3e107579df045cf055352421c3f6a5cb45c98fab2f1465ec51b6d79d"
NATIVE = {0: (15239346655, "aa4641349d7ea5a419c1de893d5bc835f4f23d9284c104aebeac2c9aa178408b"),
          17: (15249390390, "5f12bd758eb816ea788eb43e72631d428c3018a13e2c5907e15a6fca1ad378f6")}
REQUESTS = {"scipy": dict(method="Radau", rtol=1e-11, atol=1e-13),
            "scipy_refined": dict(method="Radau", rtol=1e-12, atol=1e-14)}
PACKAGES = {"jax": "0.12.0.1", "jaxlib": "0.12.0.1", "jaxkineticmodel": "0.0.1",
            "scipy": "1.18.1", "numpy": "2.5.4"}


def select(histories, baseline):
    failed = [r for r in histories if r["excluded_rows"]]
    require(len(failed) == 16 and len(histories) == 41 and
            {r["index"] for r in histories} == set(range(41)), "Invalid prefix report")
    largest = max(failed, key=lambda r: (r["max_scaled_error"], -r["index"]))
    control, = [r for r in histories if r["record_id"] == baseline]
    require(control["status"] == "confirmed" and control["excluded_rows"] == 0, "Invalid baseline")
    return {control["index"], largest["index"]}


def context():
    plan, path, info, grid, _ = native.context()
    require(supported_model(path)["observables"] == info["observables"], "Unsupported encoding")
    require(native.digest(EVIDENCE/"prefixes.json") == PREFIXES, "Native comparison report changed")
    histories = native.read(EVIDENCE/"prefixes.json")["histories"]
    raw = gzip.decompress((EVIDENCE/"inventory.json.gz").read_bytes())
    require(hashlib.sha256(raw).hexdigest() == INVENTORY, "Recovery inventory changed")
    inventory = json.loads(raw)
    require(select(histories, plan["baseline_branch_id"]) == NATIVE.keys()
            and len(inventory["branches"]) == 1581 and len(inventory["selected_cases"]) == 38,
            "Pilot or full inventory changed")
    selected = {}
    for index in NATIVE:
        bid, row = native.select(plan, index)
        require(inventory["branches"][bid]["specification"] == row["specification"] and
                histories[index]["record_id"] == bid and row["sample_count"] == len(grid)
                and row["specification"]["stop"] == grid[-1], "Pilot scope differs")
        trains = [native.ResetTrain(**t) for t in row["specification"]["reset_trains"]]
        selected[index] = (bid, trains)
    return path, info, grid, selected


def identity(index, label, run_id, revision, ctx):
    path, info, grid, selected = ctx
    require(type(index) is int and index in NATIVE and label in REQUESTS, "Invalid task")
    return dict(index=index, record_id=selected[index][0], solver=label, request=REQUESTS[label],
                run_id=run_id, run_attempt=1, revision=revision, model_sha256=info["sha256"],
                inventory_sha256=INVENTORY, grid_sha256=hashlib.sha256(grid.tobytes()).hexdigest(),
                packages=PACKAGES, recoveries_claimed=False)


def load_task(folder, index, label, run_id, revision, ctx):
    _, info, times, selected = ctx
    record = native.read(folder/"task.json")
    require(record["identity"] == identity(index, label, run_id, revision, ctx)
            and record["status"] == "completed", "Incomplete or unrelated task")
    saved, outcome = record["trace"], record["integration"]
    require(saved["file"] == "trace.npz" and not (folder/"trace.npz").is_symlink()
            and outcome["backend"] == "scipy.solve_ivp" and outcome["rhs_backend"] == "Jaxkineticmodel"
            and outcome["jacobian"] == "jax.jacfwd", "Unexpected trajectory source")
    return load_saved(folder/"trace.npz", saved, times, info["observables"], outcome, label,
                      REQUESTS[label], selected[index][1], info["sha256"])


def produce(output, index, label, run_id, revision, ctx):
    task = identity(index, label, run_id, revision, ctx)
    output.mkdir(parents=True, exist_ok=False)
    path, _, grid, selected = ctx
    integration = dict(completed=False, request=REQUESTS[label])
    record = dict(identity=task, integration=integration, status="started")

    def persist():
        native.write(output/"task.tmp", record)
        (output/"task.tmp").replace(output/"task.json")

    def progress(outcome):
        if outcome["completed_segments"] % 500 == 0:
            persist()

    persist()
    try:
        frame = scipy_protocol_trajectory(path, grid, selected[index][1],
                                          **REQUESTS[label], evidence=integration, progress=progress)
        integration["observables"] = list(frame.columns[1:])
        np.savez_compressed(output/"pending.npz", times=frame.time.to_numpy(),
                            values=frame.iloc[:, 1:].to_numpy(), observables=np.asarray(integration["observables"], dtype=str))
        (output/"pending.npz").replace(output/"trace.npz")
        record["trace"] = dict(file="trace.npz", sha256=native.digest(output/"trace.npz"))
        record["status"] = "completed"
        persist()
        load_task(output, index, label, run_id, revision, ctx)
    except Exception as error:
        record.update(status="failed", error=f"{type(error).__name__}: {error}")
        persist()
        raise


def native_traces(archive, index, ctx):
    require(not archive.is_symlink() and native.digest(archive) == NATIVE[index][1], "Wrong native ZIP")
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)/"native"
        extract(archive, folder)
        audit = native.audit_result(folder, index, expected_revision=ORIGINAL)
        require(audit["record_id"] == ctx[3][index][0], "Wrong native trajectory")
        result = {}
        for label in ("roadrunner", "copasi"):
            if label == "copasi" and not audit["native_copasi"]["completed"]:
                continue
            with np.load(folder/(label+".npz"), allow_pickle=False) as z:
                frame = pd.DataFrame(z["values"], columns=z["observables"].tolist())
                frame.insert(0, "time", z["times"])
                result[label] = frame
        with np.load(folder/"copasi-raw.npz", allow_pickle=False) as z:
            names = z["columns"].tolist()
            data = z["values"]
            raw = data[:, [names.index(f"[{s}]") for s in ctx[1]["observables"]]]
        return result, (data[:, 0], raw)


def compare(traces, raw, names):
    checks = {a+"_vs_"+b: native.comparison(traces[a], traces[b], **native.ACCEPTANCE)
              for a, b in combinations(traces, 2)}
    partial = {}
    if "copasi" not in traces:
        for label in REQUESTS:
            trace = traces[label]
            partial[label] = prefix(trace.time.to_numpy(), trace.iloc[:, 1:].to_numpy(),
                                    *raw, names, False)
    return dict(full_comparisons=checks, partial_copasi_comparisons=partial,
                original_native_pair_complete="copasi" in traces,
                all_available_full_pairs_passed=all(c["passed"] for c in checks.values()),
                case_recovery_claimed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "compute", "audit"])
    parser.add_argument("--index", type=int, choices=list(NATIVE))
    parser.add_argument("--label", choices=list(REQUESTS))
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--archives", type=Path)
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--revision")
    args = parser.parse_args()
    ctx = context()
    if args.action == "audit":
        require(args.run_id and args.revision and args.folder and args.archives, "Need run and input directories")
        report = {}
        for i in NATIVE:
            archive = args.archives/f"artifact-{NATIVE[i][0]}.zip"
            traces, raw = native_traces(archive, i, ctx)
            for label in REQUESTS:
                traces[label] = load_task(args.folder/f"francois-{i}-{label}", i, label,
                                          args.run_id, args.revision, ctx)
            report[i] = compare(traces, raw, ctx[1]["observables"])
        print(json.dumps(dict(run_id=args.run_id, revision=args.revision, branches=report),
                         indent=2, allow_nan=False))
        return
    native.validate_runtime(native.runtime(), native.read(native.PLAN))
    require({k: version(k) for k in PACKAGES} == PACKAGES, "Unexpected JAX or SciPy stack")
    if args.action == "compute":
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        require(os.environ["GITHUB_RUN_ATTEMPT"] == "1" and os.environ["GITHUB_SHA"] == revision,
                "Expected the first attempt on the selected revision")
        produce(args.folder, args.index, args.label, int(os.environ["GITHUB_RUN_ID"]), revision, ctx)


if __name__ == "__main__":
    main()
