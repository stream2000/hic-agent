"""Compare the selected measures through the same treatment design as the named question.

In e2e, not core: it runs three included measures and the comparison on the synthetic maps (about 45 s)."""

import pandas as pd
import yaml

from hicagent.depth_rule import SEEDS

from tests.helpers.engine import toy_workspace


def test_factor_include_matches_the_named_effects_for_the_measures_it_reads(tmp_path):
    def second_factor(raw):
        raw["conditions"]["FactorB"] = {"aliases": []}
        raw["samples"]["T2"]["condition"] = "FactorB"

    ws = toy_workspace(tmp_path, second_factor)
    windows = [250000]
    slope_ranges = [[100000, 1000000]]
    factors = ["Control", "Treatment", "FactorB"]
    # same-depth draws are opt-in (D119): the fixed seeds turn them on, so the include, the named question and the
    # composition each deliver both branches and are compared on both
    common = {"chroms": ["chrA"], "condition_order": factors,
              "label_check": [], "batch_check": [], "plots": [], "depth_seeds": SEEDS}
    flow = {
        "name": "toy-factor-subset",
        "parameters": {
            "condition_order": {"type": "list[condition]"},
            "reference_condition": {"type": "condition"},
        },
        "inputs": {
            "boundary_maps": {"type": "matrix", "count": {"min": 2},
                              "select": {"conditions": ["$reference_condition", "$conditions"], "bin_size": 50000}},
        },
        "steps": [
            {"include": {"measure": "boundary_count_change"}, "as": "counts",
             "params": {"windows": windows}, "bind": {"matrices": "boundary_maps"}},
            {"include": {"measure": "decay_slope"}, "as": "slope", "params": {"slope_ranges": slope_ranges}},
            {"include": {"comparison": "treatment_factor_comparison"}, "as": "effects",
             "bind": {"measures": ["counts", "slope"]},
             "params": {"reference_condition": "$reference_condition", "condition_order": "$condition_order"}},
        ],
        "outputs": {"effects": {"type": "metric_table", "from": "effects.effects"}},
    }
    path = tmp_path / "factor-subset.yaml"
    path.write_text(yaml.safe_dump(flow))
    without_depth = ws.run(flow=path, plan_only=True, params={**common, "depth_seeds": []})
    assert without_depth["status"] == "completed", without_depth.get("errors")
    subset = ws.run(flow=path, params={**common, "reference_condition": "Control"})
    assert subset["status"] == "completed", (subset.get("errors"), subset.get("hint"))
    jobs = ws.store.read_receipt(subset["run_id"])["steps"]
    [factor] = [job for job in jobs if job["operator"] == "factor_comparison"]
    assert len(factor["inputs"]["endpoints"]) == 2
    assert not {job["operator"] for job in jobs} & {"loop_pileup", "site_pileup", "saddle", "measure_domains"}

    named = ws.run(query="treatment-factor-comparison",
                   params={**common, "windows": windows, "slope_ranges": slope_ranges,
                           "loop_depth_seeds": [], "compartment_depth_seeds": [], "domain_depth_seeds": [],
                           "registered_positions": ["enabled"], "compartment_axis": "gc",
                           "view": "chrom"})
    assert named["status"] == "completed", (named.get("errors"), named.get("hint"))
    table = "factor_comparison/effects.tsv"
    actual = pd.read_csv(tmp_path / subset["delivery_folder"] / table, sep="\t")
    full = pd.read_csv(tmp_path / named["delivery_folder"] / table, sep="\t")
    quantities = {"boundary_count", "decay_slope"}
    assert set(actual["quantity"].str.split().str[0]) == quantities
    assert set(actual["condition"]) == set(factors[1:])
    assert set(actual["branch"]) == {"main", "depth"}
    expected = full[full["quantity"].str.split().str[0].isin(quantities)]
    order = ["quantity", "condition", "branch"]
    pd.testing.assert_frame_equal(actual.sort_values(order).reset_index(drop=True),
                                  expected.sort_values(order).reset_index(drop=True))

    composed = ws.compose(["boundary_count_change", "decay_slope"], comparison="treatment_factor_comparison",
                          params={**common, "reference_condition": "Control",
                                  "windows": windows, "slope_ranges": slope_ranges})
    assert composed["status"] == "completed", composed.get("errors")
    received = pd.read_csv(tmp_path / composed["delivery_folder"] / table, sep="\t")
    pd.testing.assert_frame_equal(received.sort_values(order).reset_index(drop=True),
                                  expected.sort_values(order).reset_index(drop=True))
    assert not {job["operator"] for job in ws.store.read_receipt(composed["run_id"])["steps"]} & {
        "loop_pileup", "site_pileup", "saddle", "measure_domains"}
