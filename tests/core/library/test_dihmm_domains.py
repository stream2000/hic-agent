"""Exercise Dixon state labelling, short runs and interval calling on synthetic bins."""
import numpy as np
import pandas as pd

from tests.helpers.library import operator_module

PARAMS = {"min_run_bins": 2, "min_run_posterior": 0.99, "terminal_run_bins": 3, "n_states": 3}


def test_orders_posterior_winners_and_closes_domains_at_upstream_ends():
    op = operator_module("dihmm_domains")
    # Native states are downstream, upstream, neutral. The first three
    # bins borrow their neighbour's state and the weak singleton is neutral.
    winners = [2] * 3 + [0] * 4 + [1] + [2] * 3 + [1] * 4 + [2] * 4 + [0] * 4
    posterior = np.eye(3)[winners]
    posterior[7] = [0.1, 0.8, 0.1]
    di = np.array([5.0, -7.0, 0.0])[winners]
    starts = np.arange(len(di)) * 10
    bins = pd.DataFrame({"chrom": "chrA", "start": starts, "end": starts + 10})
    states = op.correct_states(di, posterior, np.full(len(di), 10), 10, PARAMS)

    assert states[0] == op.DOWNSTREAM
    assert states[7] == op.NEUTRAL
    assert op.call_domains(bins, states).values.tolist() == [["chrA", 0, 150]]


def test_without_three_occupied_states_or_variable_di_there_are_no_domains():
    op = operator_module("dihmm_domains")
    posterior = np.eye(3)[[1, 1, 2, 2]]
    states = op.correct_states(np.array([-2., -1., 3., 4.]), posterior, np.full(4, 10), 10, PARAMS)
    assert states.tolist() == [op.NEUTRAL] * 4

    track = pd.DataFrame({"chrom": "chrA", "start": [0, 10, 20], "end": [10, 20, 30], "di": [0., 0., 0.]})
    domains, _ = op.call_track(track, 10, PARAMS)
    assert domains.empty


def test_domain_readouts_use_fixed_or_per_sample_dihmm_as_requested(tmp_path):
    from tests.helpers.engine import toy_workspace

    ws = toy_workspace(tmp_path)
    plan = ws.compose(["domain_strength", "domain_rescaled_pileup", "domain_retention_overlap"],
                      params={"dihmm_positions": ["enabled"]}, plan_only=True)
    assert plan["status"] == "completed", plan.get("errors")
    ids = [row["id"] for row in plan["how"]["measure_recipes"]]
    assert {
        "domain_strength[domain_source=dihmm]",
        "domain_rescaled_pileup[domain_source=dihmm]",
        "domain_retention_overlap[domain_source=dihmm,overlap_fraction=0.9]",
    } <= set(ids)
    expanded = ws.store.read_receipt(plan["run_id"])["expanded"]
    steps = {step["operator"] for step in expanded}
    assert {"directionality_index", "dihmm_domains", "domain_pair_retention", "measure_domains", "domain_pileup"} <= steps
    assert "insulation" not in steps
    assert all(step["params"]["ends"] == "cut_window" for step in expanded
               if step["operator"] == "directionality_index")


def test_a_boundary_is_one_position_for_each_gap_between_domains_shorter_than_the_unorganized_limit():
    """Dixon 2012 (Supplementary Information, Domain and Boundary Calling): the regions between the domains are boundaries when
    they are shorter than 400 kb and unorganized chromatin when longer; the position of a boundary is the middle of its region."""
    op = operator_module("dihmm_domains")
    domains = pd.DataFrame({"chrom": ["chrA"] * 4 + ["chrB"] * 2,
                            "start": [0, 120, 200, 1000, 40, 400],
                            "end": [100, 200, 600, 1500, 200, 800]})
    # chrA gaps: 100-120 (boundary at 110), 200-200 (adjacent: the shared position), 600-1000 (400, kept at the limit: 800);
    # chrB: 200-400 (300)
    got = op.gap_boundaries(domains, 400)
    assert got.values.tolist() == [["chrA", 110], ["chrA", 200], ["chrA", 800], ["chrB", 300]]
    # a longer gap is unorganized chromatin: no boundary
    assert op.gap_boundaries(domains, 300).values.tolist() == [["chrA", 110], ["chrA", 200], ["chrB", 300]]
    # one domain, or none, has no gap; a chromosome end is not a boundary
    assert op.gap_boundaries(domains.iloc[:1], 400).empty
    assert op.gap_boundaries(domains.iloc[:0], 400).empty


def test_the_run_delivers_gap_boundaries_or_the_domain_edges_as_asked(tmp_path, monkeypatch):
    import json
    op = operator_module("dihmm_domains")
    # the HMM fit needs hmmlearn (its own image); the boundary step is what is under test, so the calls are given
    called = pd.DataFrame({"chrom": ["chrA"] * 3, "start": [0, 500, 1000], "end": [300, 900, 1400]})
    monkeypatch.setattr(op, "call_track", lambda track, bin_size, params, not_called=None: (called, {"chrA": 1}))
    bins = np.arange(0, 1400, 10)
    path = tmp_path / "track.parquet"
    pd.DataFrame({"chrom": "chrA", "start": bins, "end": bins + 10, "di": 0.0}).to_parquet(path)

    def run(name, **extra):
        out = tmp_path / name
        out.mkdir()
        job = {"inputs": {"track": [{"path": str(path), "object_id": "t",
                                     "facts": {"bin_size": 10, "sample": "s", "condition": "c"}}]},
               "params": extra, "output_dir": str(out), "result": str(out / "r.json")}
        op.run(job)
        files = json.loads((out / "r.json").read_text())["files"]
        return pd.read_parquet(out / files["boundaries"])

    # the default: every distinct start and end, two positions for a gap between two domains
    assert run("edges").start.tolist() == [0, 300, 500, 900, 1000, 1400]
    # one position at the middle of each gap (300-500, 900-1000), none at a chromosome end
    assert run("gaps", boundaries_as="gap_regions", max_gap_bp=400000).start.tolist() == [400, 950]
    # a gap longer than the limit is unorganized chromatin
    assert run("short", boundaries_as="gap_regions", max_gap_bp=150).start.tolist() == [950]
