"""Synthetic trans masks, row scopes, and optional E1 ordering."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from scipy.stats import zscore
from hicagent import script_entry
from hicagent.compiler import input_refs
from hicagent.catalog import name_page
from hicagent.container import ContainerRun

from tests.helpers.engine import toy_workspace
from tests.helpers.library import operator_module


def test_trans_masks_use_original_axes_and_keep_rows_at_the_cutoff():
    op = operator_module("trans_gaussian_hmm")
    raw = np.array([
        [2, 4, 8, 0],
        [1, 0, 4, 0],
        [0, 8, 0, 0],
        [3, 3, 3, 0],
    ], dtype=np.float32)
    # The zero-only column and the sparse row fail independent masks.
    # The last row has a constant log profile after the mask.
    actual, retained, features, bins = op.preprocess(raw, 0.5, 0.5, 0)
    expected = zscore(np.log(np.array([[2, 4, 8], [1, .5, 4]], dtype=np.float32)).astype(float), axis=1)
    np.testing.assert_array_equal(retained, [True, True, False, False])
    np.testing.assert_allclose(actual, expected)
    np.testing.assert_array_equal(features, [True, True, True, False])
    assert bins == dict(n_bins_chosen=4, n_bins_missing=1, n_bins_other_mask=1, n_bins_retained=2,
                        fraction_retained=0.5)


def test_scope_picks_disjoint_axes_in_numeric_order_and_custom_axes_keep_input_order():
    op = operator_module("trans_gaussian_hmm")
    available = ["chr10", "chr1", "chr3", "chr2", "chrX"]
    params = dict(chroms=[], row_scope="odd_even", focal_chromosome="3")
    assert op.fit_axes(params, available) == [
        ("odd", ["chr1", "chr3"], ["chr2", "chr10"]),
        ("even", ["chr2", "chr10"], ["chr1", "chr3"]),
    ]
    assert op.fit_axes(dict(params, row_scope="single_chromosome"), available) == [
        ("focal", ["chr3"], ["chr1", "chr2", "chr10"]),
    ]
    custom = dict(params, row_chroms=["X", "10"], column_chroms=["1"])
    assert op.fit_axes(custom, available) == [("custom", ["chrX", "chr10"], ["chr1"])]


def test_e1_renumbers_states_by_mean_without_changing_membership():
    op = operator_module("trans_gaussian_hmm")
    bins = pd.DataFrame({"chrom": ["chr1"] * 4, "start": [0, 10, 20, 30], "end": [10, 20, 30, 40]})
    states = np.array([0, 1, 1, 0])
    coordinates = pd.MultiIndex.from_tuples([("1", 0, 10), ("1", 10, 20), ("1", 20, 30)])
    e1 = pd.Series([-2.0, 2.0, 4.0], index=coordinates)
    default, _ = op.label_states(bins, states, 3)
    oriented, summary = op.label_states(bins, states, 3, e1)
    assert default.state.tolist() == ["S1", "S2", "S2", "S1"]
    assert oriented.state.tolist() == ["S2", "S1", "S1", "S2"]
    assert summary.n_bins.tolist() == [2, 2, 0]
    assert summary.side.tolist() == ["A", "B", ""]
    np.testing.assert_allclose(summary.mean_e1, [3, -2, np.nan], equal_nan=True)
    elsewhere = e1.rename(index={"1": "chr2"}, level=0)
    with pytest.raises(ValueError, match=r"chr1.*chr2"):
        op.label_states(bins, states, 3, elsewhere)


def test_cluster_contact_means_ignore_unlabelled_features_and_find_mutual_bests():
    op = operator_module("trans_gaussian_hmm")
    observations = np.array([[0., 2., 6., 99.], [2., 4., 8., 99.], [5., 7., 1., 99.]])
    score = op.contact_preferences(observations, np.array([0, 0, 1]), np.array([0, 0, 1, -1]), k=2)
    np.testing.assert_array_equal(score, [[2., 7.], [6., 1.]])
    pairs, table = op.match_preferences(score)
    assert pairs == {0: 1, 1: 0}
    matched = table.loc[table.assigned]
    assert matched.status.tolist() == ["agree", "agree"]
    np.testing.assert_array_equal(matched[["row_margin", "column_margin"]], [[5, 6], [5, 4]])


def test_assignment_can_disagree_when_both_rows_prefer_the_same_column():
    op = operator_module("trans_gaussian_hmm")
    pairs, table = op.match_preferences(np.array([[4., 1.], [5., 4.]]))
    assert pairs == {0: 0, 1: 1}
    matched = table.loc[table.assigned]
    assert matched.status.tolist() == ["disagree", "disagree"]
    np.testing.assert_array_equal(matched[["row_max", "column_max"]], [[True, False], [False, True]])
    np.testing.assert_array_equal(matched[["row_margin", "column_margin"]], [[3, -1], [-1, 3]])


def test_joint_order_uses_mean_e1_over_bins_from_both_fits():
    op = operator_module("trans_gaussian_hmm")
    odd = pd.DataFrame({"chrom": ["chr1"] * 2, "start": [0, 10], "end": [10, 20]})
    even = pd.DataFrame({"chrom": ["chr2"] * 4, "start": [0, 10, 20, 30], "end": [10, 20, 30, 40]})
    index = pd.MultiIndex.from_tuples([("1", 0, 10), ("1", 10, 20), ("2", 0, 10),
                                      ("2", 10, 20), ("2", 20, 30), ("2", 30, 40)])
    e1 = pd.Series([3., 2., -4., -4., -4., 1.], index=index)
    predictions = [np.array([0, 1]), np.array([1, 1, 1, 0])]
    pairs = {0: 1, 1: 0}
    (odd_labels, even_labels), _ = op.joint_labels([odd, even], predictions, pairs, e1, 2)
    assert odd_labels == {0: "C2", 1: "C1"}
    assert even_labels == {0: "C1", 1: "C2"}
    (odd_no_e1, even_no_e1), _ = op.joint_labels([odd, even], predictions, pairs, None, 2)
    assert odd_no_e1 == {0: "C1", 1: "C2"}
    assert even_no_e1 == {0: "C2", 1: "C1"}


def test_segments_merge_only_adjacent_bins_of_the_same_class_chromosome_fit_and_sample():
    op = operator_module("trans_gaussian_hmm")
    columns = ["chrom", "start", "end", "state", "fit", "sample"]
    bins = pd.DataFrame([
        ("chr1", 0, 10, "C1", "odd", "a"),
        ("chr1", 10, 20, "C1", "odd", "a"),
        ("chr1", 30, 40, "C1", "odd", "a"),
        ("chr1", 40, 50, "C2", "odd", "a"),
        ("chr3", 50, 60, "C2", "odd", "a"),
        ("chr3", 60, 70, "C2", "custom", "a"),
        ("chr3", 70, 80, "C2", "custom", "b"),
    ], columns=columns)
    expected = bins.drop(index=1).reset_index(drop=True).rename(columns={"state": "name"})
    expected.loc[0, "end"] = 20
    pd.testing.assert_frame_equal(op.merge_segments(bins), expected)


def test_fit_convergence_counts_are_per_k_and_winner_is_by_likelihood(monkeypatch):
    op = operator_module("trans_gaussian_hmm")

    class GaussianHMM:
        def __init__(self, n_components, random_state, **settings):
            self.seed = random_state
            # seed 1 reaches the tolerance; seed 0 stops at its iteration cap (which hmmlearn also calls converged)
            self.monitor_ = SimpleNamespace(converged=True, iter=self.seed + 3, n_iter=3, tol=.01,
                                            history=[-10., -10.001] if self.seed == 1 else [-10., -9.])

        def fit(self, observations, lengths):
            pass

        def score(self, observations, lengths):
            return -self.seed

        def predict(self, observations, lengths):
            return np.full(len(observations), self.seed)

    monkeypatch.setitem(sys.modules, "hmmlearn.hmm", SimpleNamespace(GaussianHMM=GaussianHMM))
    params = dict(n_states=2, seeds=[1, 0, 1], covariance_type="diag", n_iter=1000, tol=.01,
                  sweep=["enabled"], sweep_states=[2, 3])
    states, table = op.fit_models(np.array([[1.], [-1.], [2.]]), [3], params)
    np.testing.assert_array_equal(states, [0, 0, 0])
    assert table[["k", "seed", "selected", "converged", "iterations", "n_seeds_converged", "n_seeds"]].values.tolist() == [
        [2, 0, True, False, 3, 1, 2], [2, 1, False, True, 4, 1, 2], [3, 0, False, False, 3, 0, 1],
    ]
    assert table["hit_iteration_cap"].tolist() == [True, False, True]
    # one fit stands for each k when the k are compared: the selected restart at the requested k, the only fit at the others
    assert table["reported"].tolist() == [True, False, True]


def _criterion_table(curve, fit="odd", primary=5):
    """Synthetic fits.tsv rows: one reported row per k, with the same curve for BIC and AIC."""
    return pd.DataFrame([{"sample": "s", "condition": "c", "fit": fit, "k": k, "reported": True, "bic": v, "aic": v + 1.0}
                         for k, v in curve.items()])


def test_model_choice_names_an_interior_minimum():
    op = operator_module("trans_gaussian_hmm")
    table = op.model_choice(_criterion_table({2: 9., 3: 7., 4: 5., 5: 6., 6: 8.}), 5)
    assert list(table.columns) == op.MODEL_CHOICE_COLUMNS
    assert table.criterion.tolist() == ["bic", "aic"]
    row = table.iloc[0]
    assert (row.k_min, row.k_lo, row.k_hi, row.k_imposed, row.at_range_edge, row.status) == (4, 2, 6, 5, False, "interior_minimum")


def test_model_choice_says_still_falling_when_the_minimum_is_an_edge_of_the_range():
    op = operator_module("trans_gaussian_hmm")
    falling = op.model_choice(_criterion_table({2: 9., 3: 8., 4: 7., 5: 6.}), 3)
    assert falling.status.tolist() == ["still_falling_at_k_hi"] * 2
    assert falling.at_range_edge.tolist() == [True, True]
    assert falling.k_min.tolist() == [5, 5] and falling.k_imposed.tolist() == [3, 3]
    rising = op.model_choice(_criterion_table({2: 1., 3: 2., 4: 3.}), 3)
    assert rising.status.tolist() == ["still_falling_at_k_lo"] * 2 and rising.k_min.tolist() == [2, 2]


def test_model_choice_is_one_row_per_fit_and_criterion_and_reads_reported_fits_only():
    op = operator_module("trans_gaussian_hmm")
    odd, even = _criterion_table({2: 3., 3: 2., 4: 5.}, "odd"), _criterion_table({2: 3., 3: 4., 4: 5.}, "even")
    # an unreported restart (a worse seed at the imposed k) never decides the minimum
    extra = _criterion_table({3: -100.}, "odd").assign(reported=False)
    table = op.model_choice(pd.concat([odd, even, extra], ignore_index=True), 3)
    assert table[["fit", "criterion"]].values.tolist() == [["odd", "bic"], ["odd", "aic"], ["even", "bic"], ["even", "aic"]]
    assert table.set_index(["fit", "criterion"]).status.to_dict() == {
        ("odd", "bic"): "interior_minimum", ("odd", "aic"): "interior_minimum",
        ("even", "bic"): "still_falling_at_k_lo", ("even", "aic"): "still_falling_at_k_lo"}


def test_model_choice_without_a_sweep_is_the_imposed_k_alone():
    op = operator_module("trans_gaussian_hmm")
    # a run without the sweep has the restarts of the imposed k only: one reported row
    fits = pd.DataFrame([{"sample": "s", "condition": "c", "fit": "odd", "k": 2, "reported": reported, "bic": bic, "aic": bic + 1}
                         for reported, bic in [(True, 10.), (False, 12.)]])
    table = op.model_choice(fits, 2)
    assert len(table) == 2
    assert table.k_min.tolist() == [2, 2] and table.k_imposed.tolist() == [2, 2]
    assert table.status.tolist() == ["no_sweep"] * 2 and table.at_range_edge.tolist() == [False, False]


def test_model_choice_status_reaches_the_summary_row_as_part_of_its_region_label():
    """The measure's own summary spec, run on a synthetic model_choice table: k_min by sample, fit, criterion and status."""
    from assets.operators import measure_summary as ms
    import yaml
    from tests.helpers.library import SET

    spec = yaml.safe_load((SET / "measures/subcompartment_states.yaml").read_text())["summary"]
    rows = [r for r in spec["rows"] if r["table"] == "subcompartments/model_choice.tsv"]
    assert len(rows) == 1 and rows[0]["value"] == "k_min" and rows[0]["by"] == ["sample", "fit", "criterion", "status"]
    op = operator_module("trans_gaussian_hmm")
    choice = pd.concat([op.model_choice(_criterion_table({2: 9., 3: 8., 4: 7.}, "even"), 3),
                        op.model_choice(_criterion_table({2: 9., 3: 5., 4: 7.}, "odd"), 3)], ignore_index=True)
    levels, _ = ms.summarize({"subcompartments/model_choice.tsv": choice}, {"rows": rows}, measure="subcompartment_states")
    got = levels.loc[levels["quantity"] == "k_min", ["region", "value"]].values.tolist()
    assert sorted(got) == [["even|aic|still_falling_at_k_hi", 4.0], ["even|bic|still_falling_at_k_hi", 4.0],
                           ["odd|aic|interior_minimum", 3.0], ["odd|bic|interior_minimum", 3.0]]


def test_composition_runs_full_depth_fits_and_only_reads_e1_when_requested(tmp_path):
    ws = toy_workspace(tmp_path)
    measure = "subcompartment_states"
    default = ws.compose([measure], plan_only=True, params={"chroms": ["chrA", "chrB"]})
    focal = ws.compose([measure], plan_only=True, preset="rao_focal_subcompartments",
                       params={"chroms": ["chrA", "chrB"], "focal_chromosome": "chrA"})
    paired = ws.compose([measure, "compartment_sign"], plan_only=True, params={"chroms": ["chrA", "chrB"]})
    for plan in (default, focal, paired):
        assert plan["status"] == "completed", plan.get("errors")
    default, focal, paired = (ws.store.read_receipt(plan["run_id"]) for plan in (default, focal, paired))
    # the fit, the A/B side and naming of its classes, and the summary of its bins per state (S3-7); no other step
    assert {step["operator"] for step in default["expanded"]} == {"trans_gaussian_hmm", "subcompartment_mapping", "measure_summary"}
    by_call = {
        name: next(step for step in plan["expanded"] if step["operator"] == "trans_gaussian_hmm")
        for name, plan in [("default", default), ("focal", focal), ("paired", paired)]
    }
    assert by_call["default"]["params"]["missing_cutoff"] == .30
    assert by_call["focal"]["params"]["missing_cutoff"] == .50
    assert by_call["default"]["params"]["row_scope"] == "odd_even"
    assert by_call["focal"]["params"]["row_scope"] == "single_chromosome"
    assert not input_refs(by_call["default"]["in"]["e1"])
    assert input_refs(by_call["paired"]["in"]["e1"])
    # the model-selection sweep is on by default (Rao 2014: two to fourteen states by AIC and BIC); [] leaves it out
    assert by_call["default"]["params"]["sweep"] == ["enabled"]
    off = ws.compose([measure], plan_only=True, params={"chroms": ["chrA", "chrB"], "subcompartment_model_sweep": []})
    assert off["status"] == "completed", off.get("errors")
    assert next(step for step in ws.store.read_receipt(off["run_id"])["expanded"]
                if step["operator"] == "trans_gaussian_hmm")["params"]["sweep"] == []
    assert by_call["default"]["params"]["matching_statistic"] == "mean_zscored_log_contact"

    assert name_page(ws.library(), measure)["ports"]["segments"] == "domain_set"


def test_classes_are_named_only_from_a_reference_registered_with_its_role_for_the_assembly(tmp_path):
    from hicagent.schema import sha256_file
    path = tmp_path / "reference.bed"
    path.write_text("chrA\t0\t100000\tfirst\nchrA\t100000\t200000\tsecond\n")

    def registered(role, assembly="synth1"):
        def change(raw):
            raw["external_sets"] = {"class_reference": {
                "type": "domain_set", "adapter": "peak_bed",
                "file": {"path": str(path), "sha256": sha256_file(path), "size": path.stat().st_size, "mtime_ns": path.stat().st_mtime_ns},
                "declare": {"assembly": assembly, "coordinate_system": "0-based-half-open", "condition": "Control", "cell": "toy",
                            "source": "synthetic", "role": role}}}
        return change

    def selected(name, change):
        ws = toy_workspace(tmp_path / name, change)
        plan = ws.compose(["subcompartment_states"], plan_only=True, params={"chroms": ["chrA", "chrB"]})
        assert plan["status"] == "completed", plan.get("errors")
        receipt = ws.store.read_receipt(plan["run_id"])
        assert any(step["operator"] == "subcompartment_mapping" for step in receipt["expanded"])
        return receipt["plan_inputs"].get("subcompartment_reference") or [], plan

    for name in ("none", "other_role"):
        (tmp_path / name).mkdir()
    # a plan with no reference registered names no class; neither does a registered set of another role (a set declared for
    # another assembly is not taken either: the rule's own test)
    for name, change in [("none", None), ("other_role", registered("signal"))]:
        sets, _ = selected(name, change)
        assert sets == [], name
    (tmp_path / "named").mkdir()
    sets, plan = selected("named", registered("subcompartment_reference"))
    assert sets == ["class_reference"]
    # the default says where it came from: a rule over the registry, not the caller
    assert [p["from"] for p in plan["how"]["params"] if p["name"] == "subcompartment_reference_sets"] == ["data"]


@pytest.mark.parametrize(("consumer", "selector", "operator", "port", "class_column", "quantity", "expected"), [
    ("signal_by_compartment", "signal_class_sets", "bin_signal", "interval_means", "interval_class", "value", 8),
    ("expression_by_compartment", "expression_class_sets", "gene_compartment_class", "genes", "class", "value", 8),
    ("interval_class_enrichment", "enrichment_class_sets", "chromhmm_overlap_enrichment",
     "enrichment", "class", "covered_bases", 50_000),
])
def test_named_consumers_compile_and_run_on_same_run_segments(
        tmp_path, monkeypatch, consumer, selector, operator, port, class_column, quantity, expected):
    def two_samples(raw):
        raw["samples"] = {name: raw["samples"][name] for name in ("C1", "C2")}
        raw["conditions"] = {"Control": {"aliases": []}}

    ws = toy_workspace(tmp_path, two_samples)
    hmm = operator_module("trans_gaussian_hmm")
    # Apply the odd/even geometry to the toy assembly's two lettered chromosomes.
    monkeypatch.setattr(hmm, "fit_axes", lambda *_: [("odd", ["chrA"], ["chrB"]), ("even", ["chrB"], ["chrA"])])

    def contacts(matrix, rows, columns, weight):
        bins = matrix.bins().fetch(rows[0]).iloc[:4][["chrom", "start", "end"]]
        counts = np.array([[8, 8, 1, 1], [8, 8, 1, 1], [1, 1, 8, 8], [1, 1, 8, 8]], dtype=np.float32)
        return counts, bins.reset_index(drop=True)

    class HMM:
        def __init__(self, **kwargs):
            self.monitor_ = SimpleNamespace(history=[-1, -1], tol=.01, iter=2, n_iter=10)

        def fit(self, observations, lengths):
            return self

        def score(self, observations, lengths):
            return -1.

        def predict(self, observations, lengths):
            return np.array([0, 0, 1, 1])

    monkeypatch.setattr(hmm, "contact_matrix", contacts)
    monkeypatch.setitem(sys.modules, "hmmlearn.hmm", SimpleNamespace(GaussianHMM=HMM))

    def launch(command, **kwargs):
        assert Path(command[-2]).name == "trans_gaussian_hmm.py"
        hmm.run(json.loads(Path(command[-1]).read_text()))
        return SimpleNamespace(returncode=0)

    run_script = script_entry.run
    monkeypatch.setattr(script_entry, "run", lambda job, read, write, runner, **kw: run_script(job, read, write, launch, **kw))

    def chromhmm(container, name, fields, **kwargs):
        annotation = next(Path(fields["annotations"]).glob("*.bed")).name
        prefix = Path(fields["prefix"])
        prefix.with_suffix(".txt").write_text(
            f"State (User order)\tGenome %\t{annotation}\nS0\t50\t2\nS1\t50\t0\nBase\t100\t25\n")
        return prefix.with_suffix(".log"), []

    monkeypatch.setattr(ContainerRun, "run", chromhmm)
    declare = dict(assembly="synth1", coordinate_system="0-based-half-open",
                   condition="Control", cell="toy", source="synthetic", role="test")

    def external_set(file, contents, kind, adapter, **facts):
        path = tmp_path / file
        path.write_text(contents)
        return dict(path=str(path), type=kind, adapter=adapter, declare={**declare, **facts})

    param, data = {
        "signal_by_compartment": ("signal_sets", ("track.bedGraph", "chrA\t0\t100000\t8\nchrA\t100000\t200000\t2\n",
                                                  "signal_track", "signal_bedgraph")),
        "expression_by_compartment": ("gene_table_sets", ("genes.tsv", "chrom\tstart\tend\tgene_id\tstrand\tvalue\n"
                                                          "chrA\t100\t200\tplus\t+\t8\nchrA\t100100\t100200\tminus\t-\t2\n",
                                                          "gene_set", "gene_bed")),
        "interval_class_enrichment": ("enrichment_annotation_sets", ("mark.bed", "chrA\t0\t50000\n", "peak_set", "peak_bed")),
    }[consumer]
    external = {"observations": external_set(*data, sample="track", signal_name="mark",
                                             signal_unit="count", signal_normalization="raw")}
    params = {param: ["observations"], "compartment_bin_size": 50_000,
              "subcompartment_n_states": 2, "subcompartment_seeds": [0]}
    # Consumer first also tests that caller order does not affect binding.
    pair = [consumer, "subcompartment_states"]
    plan = ws.compose(pair, params=params, external_sets=external, plan_only=True)
    assert plan["status"] == "completed", plan.get("errors")
    planned = ws.store.read_receipt(plan["run_id"])
    # the enrichment reads the segments named by the mapped name where a class has one (the same rows without a reference)
    segments_port = "class_segments" if consumer == "interval_class_enrichment" else "segments"
    segments = planned["measure_ports"][f"subcompartment_states.{segments_port}"]["refs"]
    readers = [step for step in planned["expanded"] if step["operator"] == operator]
    assert readers and set(segments) <= {ref for step in readers for value in step["in"].values() for ref in input_refs(value)}
    assert not any(step["operator"] == "compartment_call" for step in planned["expanded"])
    result = ws.run_plan(plan["plan_id"])
    assert result["status"] == "completed", result.get("errors") or result.get("failed_steps")
    receipt = ws.store.read_receipt(result["run_id"])
    checks = [row for row in receipt["checks"] if row["check"] == "hmm_fit_quality"]
    assert len(checks) == 2 and {row["result"] for row in checks} == {"pass"}
    output = planned["composed"]["ports"][consumer][port]
    table = pd.concat([pd.read_parquet(ws.store.resolve(row["object_id"]).path) for row in receipt["outputs"]
                       if row["name"] == output or row["name"].startswith(output + ".")], ignore_index=True)
    assert set(table[class_column].dropna()) == {"C1", "C2"}
    assert table.loc[table[class_column].eq("C1"), quantity].max() == expected
    sample_column = "interval_sample" if consumer == "signal_by_compartment" else "sample"
    assert set(table[sample_column]) == {"C1", "C2"}

    external["partition"] = external_set("classes.bed", "chrA\t0\t100000\tfirst\nchrA\t100000\t200000\tsecond\n",
                                         "domain_set", "peak_bed")
    override = ws.compose(pair, params={**params, selector: ["partition"]}, external_sets=external, plan_only=True)
    assert override["status"] == "completed", override.get("errors")
    overridden = ws.store.read_receipt(override["run_id"])
    external_slots = {slot for slot, sets in overridden["plan_inputs"].items() if sets == ["partition"]}
    reads = {ref for step in overridden["expanded"] if step["operator"] == operator
             for value in step["in"].values() for ref in input_refs(value)}
    assert external_slots & reads
    assert not set(segments) & reads


def test_selected_restart_and_filter_accounting_reach_the_checks(tmp_path, monkeypatch):
    from hicagent.checks import run_check
    from tests.helpers.library import defaults, shipped

    class GaussianHMM:
        def __init__(self, random_state, **kwargs):
            self.seed = random_state
            self.monitor_ = SimpleNamespace(
                iter=4, n_iter=4, tol=.01, history=[-10, -9.999] if random_state == 0 else [-10, -9]
            )

        def fit(self, observations, lengths):
            assert lengths == [2]

        def score(self, observations, lengths):
            return [-8., -4.][self.seed]

        def predict(self, observations, lengths):
            return np.array([0, 0])

    op = operator_module("trans_gaussian_hmm")
    lib = shipped()
    monkeypatch.setitem(sys.modules, "hmmlearn", SimpleNamespace(hmm=SimpleNamespace(GaussianHMM=GaussianHMM)))
    monkeypatch.setitem(sys.modules, "hmmlearn.hmm", sys.modules["hmmlearn"].hmm)
    monkeypatch.setattr("cooler.Cooler", lambda _: SimpleNamespace(
        chromnames=["chr1", "chr2"], bins=lambda: SimpleNamespace(columns=["weight"])))
    bins = pd.DataFrame({"chrom": ["chr1"] * 4, "start": [0, 10, 20, 30], "end": [10, 20, 30, 40]})
    raw = np.array([[2, 4, 8, 0], [1, 0, 4, 0], [0, 8, 0, 0], [3, 3, 3, 0]], dtype=np.float32)
    monkeypatch.setattr(op, "contact_matrix", lambda *args: (raw, bins))
    params = defaults(lib, "trans_gaussian_hmm", row_scope="single_chromosome", focal_chromosome="chr1",
                      missing_cutoff=0.5, n_states=1, seeds=[0, 1], n_iter=4)
    job_file = tmp_path / "job-result.json"
    op.run(dict(params=params, output_dir=str(tmp_path), result=str(job_file), inputs={
        "matrix": [dict(path="map.cool", internal=None, facts={"sample": "S", "condition": "C"})],
    }))
    result = json.loads(job_file.read_text())
    stats, = result["stats"]["fit_diagnostics"]
    assert (stats["n_bins_retained"], stats["n_bins_chosen"], stats["fraction_retained"]) == (2, 4, 0.5)
    assert (stats["n_bins_missing"], stats["n_bins_other_mask"]) == (1, 1)
    assert (stats["seed"], stats["converged"], stats["log_likelihood"]) == (1, False, -4.)
    check_spec, = lib.operators["trans_gaussian_hmm"].spec["checks"]
    assert check_spec["after"] is True
    identity = {"facts": {k: {"value": v, "source": "engine"} for k, v in result["facts"]["fits"].items()}}
    store = SimpleNamespace(get={"fits-id": identity}.__getitem__)
    checked = run_check(lib, check_spec["check"], {"fits": ["fits-id"]}, params, store)
    assert checked["result"] == "unchecked" and stats["hit_iteration_cap"] is True
    assert checked["verdicts"][0]["measured"] == stats


def test_a_fit_writes_the_share_of_the_bins_each_chromosome_kept_and_a_short_chromosome_hides_in_the_fit_average():
    """L51 (4b lane D, D6): fraction_retained of a fit averages the chromosomes; chromosome_retention keeps each one."""
    import pandas as pd
    op = operator_module("trans_gaussian_hmm")
    bins = pd.DataFrame({"chrom": ["chr1"] * 4 + ["chr19"] * 2, "start": [0, 1, 2, 3, 0, 1]})
    kept = pd.Series([True, True, True, True, True, False], index=bins.index)
    rows = op.chromosome_retention("S1", "odd", bins, kept)
    assert [(r["chrom"], r["n_bins_chosen"], r["n_bins_retained"], r["fraction_retained"]) for r in rows] == [
        ("chr1", 4, 4, 1.0), ("chr19", 2, 1, 0.5)]
    assert {r["sample"] for r in rows} == {"S1"} and {r["fit"] for r in rows} == {"odd"}
    assert kept.mean() > 0.8 and rows[1]["fraction_retained"] <= 0.5     # the fit-level share (5/6) hides the half-kept chromosome
