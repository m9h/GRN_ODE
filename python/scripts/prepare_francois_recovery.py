"""Recover the exact control inventory for every failed François case."""
import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from grn_memory import francois_native_capture as native
from grn_memory.breaking_audit import audit_branch, audit_case, require
from grn_memory.catalog_breaking import candidate_plans
from grn_memory.catalog_runner import fingerprint
from grn_memory.scipy_breaking_recovery import common_eligibility, potential_trials, trial_specifications
from scripts.prepare_francois_native_capture import AUDIT_SHA, STATUS_SHA, MID, digest, records


def read(path):
    return json.loads(path.read_bytes())


def check_partition(bundle, part, config, reference, plans, info):
    path = bundle/"archives"/f"artifact-{part['artifact_id']}.zip"
    require(path.is_file() and not path.is_symlink() and path.stat().st_size == part["archive_bytes"]
            and "sha256:"+digest(path) == part["archive_sha256"], "Wrong original ZIP")
    with zipfile.ZipFile(path) as archive:
        require(len(archive.namelist()) == len(set(archive.namelist())), "Duplicate archive entry")
        report = json.loads(archive.read(MID+".json"))
        require(report["network"] == 25 and report["biomodel_id"] == MID and
                report["engines"] == ["roadrunner", "copasi"] and report["model_sha256"] == info["sha256"]
                and report["configuration"] == config and report["expected_cases"] == len(plans)
                and config["candidate_plan_sha256"] == fingerprint(plans)
                and report["reference_file_sha256"] == digest(ROOT/"results/catalog-repeated"/(MID+".json"))
                and report["reference_fingerprint"] == reference["fingerprint"], "Model or plan changed")
        require(all(digest(ROOT/"grn_memory"/name) == expected
                    for name, expected in report["implementation_sha256"].items()), "Source drift")
        return report, records(archive, report, "branches"), records(archive, report, "cases")


def collect(bundle, config, reference, plans, info):
    require(digest(bundle/"expected-audit.json") == AUDIT_SHA and
            digest(bundle/"expected-status.json") == STATUS_SHA, "Wrong historical inventory")
    audit = read(bundle/"expected-audit.json")
    parts = read(bundle/"expected-status.json")["verified_artifacts"]
    require(sorted(p["shard_index"] for p in parts) == list(range(16)), "Missing partition")
    histories, seen, unknown = defaultdict(list), {}, []
    for part in sorted(parts, key=lambda p: p["shard_index"]):
        report, branches, cases = check_partition(bundle, part, config, reference, plans, info)
        shard = part["shard_index"]
        for bid, row in branches.items():
            passed = audit_branch(row, report, info["observables"])
            require(passed == row["passed"], "Incorrect original trajectory classification")
            outcome = "confirmed" if passed else "mismatch" if "windows" in row else "incomplete"
            if outcome == "incomplete":
                require(row["solver_attempts"]["roadrunner"][-1]["status"] == "completed"
                        and row["solver_attempts"]["copasi"][-1]["status"] == "error"
                        and row["error"].startswith("ValueError: Unexpected output shape "),
                        "Unexpected solver failure")
            histories[bid].append(dict(partition=shard, outcome=outcome, record_hash=fingerprint(row)))
        for row in cases.values():
            name = row["case_key"]
            require(name not in seen and name in plans, "Duplicate or unknown case")
            summary, used, unresolved = audit_case(row, plans[name], branches, report, reference)
            require(dict(summary, shard_index=shard) == audit["case_summaries"][name],
                    "Original case did not reproduce")
            seen[name] = dict(shard=shard, status=summary["status"], observed=sorted(used),
                              evaluated_trials=list(row["trials"]), unresolved=sorted(unresolved))
            unknown.extend((name, trial) for trial in unresolved)
    require(seen.keys() == plans.keys() and len(seen) == 118 and
            Counter(v["status"] for v in seen.values()) == {"passed": 80, "mismatch": 38}
            and sorted(unknown) == sorted((x["case"], x["trial"]) for x in
                                          audit["unresolved_conditional_decisions"]), "Case coverage changed")
    require(sum(map(len, histories.values())) == 4121 and len(histories) == 3820, "Branch coverage changed")
    return histories, seen


def classify(occurrences):
    if not occurrences:
        return "unobserved"
    outcomes = {v["outcome"] for v in occurrences}
    require(len(outcomes) == 1, "Conflicting outcomes for shared control")
    return outcomes.pop()


def build(bundle):
    capture, _, info, grid, reference = native.context()
    plans = candidate_plans(reference)
    config = next(iter(capture["source_reports"].values()))["report"]["configuration"]
    histories, seen = collect(bundle, config, reference, plans, info)
    baseline = capture["baseline_branch_id"]
    specs = {baseline: capture["branches"][baseline]["specification"]}
    selected, observed = {}, {baseline}
    for name, prior in sorted(seen.items()):
        if prior["status"] == "passed":
            continue
        plan = plans[name]
        eligible = common_eligibility(plan)
        trials = {}
        for key, breakers in potential_trials(plan, reference).items():
            roles = {}
            for role, spec in trial_specifications(plan, breakers, reference, config).items():
                bid = fingerprint(spec)
                require(specs.setdefault(bid, spec) == spec, "Branch hash collision")
                roles[role] = bid
            require(len(roles) == 8, "Missing trial control")
            trials[key] = dict(breakers=breakers, branches=roles)
        actual = {b for key in prior["evaluated_trials"] for b in trials[key]["branches"].values()}
        require(actual == set(prior["observed"]), "Original trial mapping changed")
        observed.update(actual)
        selected[name] = dict(original_plan=plan, shared_source_eligibility=eligible,
                              potential_trials=trials)
    branches = {}
    for bid, spec in sorted(specs.items()):
        require(fingerprint(spec) == bid, "Wrong branch identity")
        previous = histories.get(bid, [])
        branches[bid] = dict(specification=spec, original_outcome=classify(previous),
                             occurrences=previous, samples=int((grid <= spec["stop"]).sum()))
    counts = Counter(v["original_outcome"] for v in branches.values())
    require(counts == {"confirmed": 1228, "mismatch": 249, "incomplete": 16, "unobserved": 88}
            and set(specs) & set(histories) == observed, "Unexpected control coverage")
    failed = {bid for bid, rows in histories.items() if classify(rows) != "confirmed"}
    require(failed <= branches.keys() and len(failed) == 265, "Original failure omitted")
    require(all(branches[b]["specification"] == row["specification"]
                for b, row in capture["branches"].items()), "Native capture scope changed")
    require({b for b, row in branches.items() if row["original_outcome"] == "incomplete"} ==
            set(capture["original_incomplete_branch_ids"]), "Wrong missing trajectories")
    return dict(schema=1, model_id=MID, model_sha256=info["sha256"], full_untreated_control=baseline,
                acceptance=native.ACCEPTANCE, native_plan_sha256=native.PLAN_SHA,
                original_audit_sha256=AUDIT_SHA, original_status_sha256=STATUS_SHA,
                source_cases=seen, selected_cases=selected, branches=branches, counts=dict(counts),
                historical_summary_only=True, integrations_performed=0, case_recovery_claimed=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    inventory = build(args.bundle)
    # Keep response ordering from the original calibrated candidate plans.
    data = json.dumps(inventory, separators=(",", ":"), allow_nan=False).encode()
    with args.output.open("xb") as f:
        f.write(gzip.compress(data, mtime=0))
    print(inventory["counts"], hashlib.sha256(data).hexdigest())
