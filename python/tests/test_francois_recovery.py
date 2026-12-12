"""Evidence and synthetic I/O checks. No solver runs."""
from collections import Counter
import gzip
import json

import numpy as np
import pandas as pd
import pytest

from scripts import francois_radau_pilot as p


def test_all_required_branches():
    _, _, grid, selected = p.context()
    assert set(selected) == {0, 17}
    assert len(grid) == 221001
    d = json.loads(gzip.decompress((p.EVIDENCE / 'inventory.json.gz').read_bytes()))
    assert Counter(c["status"] for c in d["source_cases"].values()) == {"passed": 80, "mismatch": 38}
    assert set(d["selected_cases"]) == {k for k, c in d["source_cases"].items() if c["status"] == "mismatch"}
    used = {d["full_untreated_control"]}
    assert selected[0][0] in used
    for c in d["selected_cases"].values():
        histories = {bid for t in c["potential_trials"].values() for bid in t["branches"].values()}
        assert len(histories) in (44, 52)
        used.update(histories)
    assert used == set(d["branches"])
    assert d["counts"] == {"confirmed": 1228, "unobserved": 88, "mismatch": 249, "incomplete": 16}
    assert d["case_recovery_claimed"] is False


def test_recorded_prefixes():
    rows = p.native.read(p.EVIDENCE / "prefixes.json")["histories"]
    short = [r for r in rows if r["excluded_rows"]]
    assert len(short) == 16
    assert sum(r["matched_samples"] for r in short) == 3002226
    assert sum(r["failed_observations"] for r in short) == 1881
    for r in short:
        assert r["failures_by_observable"]["A"] == r["failed_observations"] > 0
        assert r["first_failure"] < r["matched_until"] < r["terminal_time"]


def test_terminal_row_is_excluded_only_for_truncated_output():
    ref = np.zeros((4, 1))
    times = np.arange(4.)
    short = p.prefix(times, ref, np.array([0., 1., 1.7]), np.array([[0.], [1.], [2.]]), ["A"], False)
    assert short["matched_samples"] == 2 and short["failed_observations"] == 1
    assert short["first_failure"] == 1.
    full = p.prefix(times, ref, times, np.array([[0.], [0.], [0.], [1.]]), ["A"], True)
    assert full["excluded_rows"] == 0 and full["first_failure"] == 3.


@pytest.mark.parametrize("times", [[0., 0.9, 1.5], [0., 1., 2.], [0., 1., 0.9], [0., 1., np.nan]])
def test_bad_prefix(times):
    with pytest.raises(ValueError):
        p.prefix(np.arange(4.), np.zeros((4, 1)), np.array(times), np.zeros((3, 1)), ["A"], False)


def test_production_roundtrip(tmp_path, monkeypatch):
    times = np.arange(3.)
    ctx = (None, dict(sha256="model", observables=["A"]), times, {0: ("base", [])})
    out = tmp_path / "pilot"
    args = (out, 0, "scipy", 42, "revision", ctx)

    def synthetic(path, grid, trains, evidence, progress, **request):
        evidence.update(**request, completed=True, sample_count=3, model_sha256="model",
                        backend="scipy.solve_ivp", rhs_backend="Jaxkineticmodel", jacobian="jax.jacfwd",
                        x64=True, absolute_time_preserved=True, expected_resets=0, performed_resets=0,
                        expected_train_reset_counts=[], train_reset_counts=[], expected_segments=1,
                        completed_segments=1, last_interval=[0., 2.])
        progress(evidence)
        return pd.DataFrame({"time": grid, "A": grid + 1})

    monkeypatch.setattr(p, "scipy_protocol_trajectory", synthetic)
    p.produce(*args)
    assert p.load_task(*args)["A"].tolist() == [1., 2., 3.]
    with pytest.raises(ValueError):
        p.load_task(out, 0, "scipy", 42, "wrong", ctx)
    with (out / "trace.npz").open("ab") as f:
        f.write(b"changed")
    with pytest.raises(ValueError):
        p.load_task(*args)

    def failure(*a, **kw):
        raise RuntimeError("intentional")

    monkeypatch.setattr(p, "scipy_protocol_trajectory", failure)
    with pytest.raises(RuntimeError, match="intentional"):
        p.produce(tmp_path / "failure", *args[1:])
    assert p.native.read(tmp_path / "failure/task.json")["status"] == "failed"
