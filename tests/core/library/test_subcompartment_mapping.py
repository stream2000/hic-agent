"""Synthetic partitions: the A or B side of a class from E1, and its name from a reference partition (only when one is given)."""
import numpy as np
import pandas as pd
import pytest

from tests.helpers.library import context, operator_module, table_input


def partition():
    """Six 100 bp bins on one chromosome in two classes: C1 on bins 0-2 (E1 positive), C2 on bins 3-5 (E1 negative)."""
    bins = pd.DataFrame({"sample": "S", "condition": "Control", "chrom": "chr1", "start": np.arange(6) * 100,
                         "end": np.arange(1, 7) * 100, "state": ["C1"] * 3 + ["C2"] * 3, "fit": "odd", "normalization": "weight"})
    e1 = pd.DataFrame({"chrom": "1", "start": bins.start, "end": bins.end, "E1": [1.0, 2.0, 1.5, -1.0, -0.5, -2.0]})
    return bins, e1


def reference():
    """X covers the first 250 bp, Y the last 300 bp and a chromosome the partition lacks, Z a 100 bp stretch across the middle."""
    return pd.DataFrame({"chrom": ["chr1", "chr1", "chr2", "chr1"], "start": [0, 300, 0, 250], "end": [250, 600, 1000, 350],
                         "name": ["X", "Y", "Y", "Z"]})


def track_of(op, e1):
    return e1.assign(key=e1.chrom.map(op._key)).set_index(["key", "start", "end"])["E1"]


def test_a_class_is_on_a_side_only_when_its_mean_e1_and_the_correlation_with_its_membership_agree():
    op = operator_module("subcompartment_mapping")
    bins, e1 = partition()
    side = op.sides(bins, track_of(op, e1))
    assert side.set_index("class")[["side", "side_status", "n_bins", "n_bases", "n_bins_with_e1"]].to_dict("index") == {
        "C1": dict(side="A", side_status="agree", n_bins=3, n_bases=300, n_bins_with_e1=3),
        "C2": dict(side="B", side_status="agree", n_bins=3, n_bases=300, n_bins_with_e1=3)}
    assert side.set_index("class").loc["C1", "mean_e1"] == pytest.approx(1.5)
    assert side.set_index("class").loc["C1", "e1_correlation"] > 0 > side.set_index("class").loc["C2", "e1_correlation"]
    # a class whose mean is positive while its members sit on the low side of the rest is not placed on a side
    flipped = e1.assign(E1=[3.0, -1.0, -1.0, 1.0, 1.0, 1.0])
    mixed = op.sides(bins, track_of(op, flipped)).set_index("class")
    assert mixed.loc["C1", "mean_e1"] > 0 > mixed.loc["C1", "e1_correlation"]
    assert mixed.loc["C1", "side"] == "" and mixed.loc["C1", "side_status"] == "disagree"
    # no E1 track: no side, and the reason says so
    none = op.sides(bins, None)
    assert set(none.side) == {""} and set(none.side_status) == {"no_e1"}


def test_the_name_is_the_greatest_jaccard_overlap_of_bases_inside_the_covered_bins():
    op = operator_module("subcompartment_mapping")
    bins, _ = partition()
    table = op.names(bins, reference()).set_index("class")
    # X: 250 bp, all inside the bins. C1 = 300 bp. Jaccard(C1, X) = 250 / (300 + 250 - 250)
    assert table.loc["C1", "name"] == "X" and table.loc["C1", "jaccard"] == pytest.approx(250 / 300)
    assert table.loc["C1", "overlap_bp"] == 250
    # Y on chr2 is outside the bins and does not count: Y inside the bins is 300 bp, all of C2
    assert table.loc["C2", "name"] == "Y" and table.loc["C2", "jaccard"] == pytest.approx(1.0)
    # the runner-up: Z covers 50 bp of each class, 100 bp inside the bins: 50 / (300 + 100 - 50)
    assert table.loc["C2", "runner_up"] == "Z" and table.loc["C2", "runner_up_jaccard"] == pytest.approx(50 / 350)
    assert set(table.name_status) == {"named"}


def test_without_a_reference_no_class_is_named():
    op = operator_module("subcompartment_mapping")
    bins, _ = partition()
    table = op.names(bins, None)
    assert set(table.name) == {""} and table.jaccard.isna().all() and set(table.name_status) == {"no_reference"}


def test_two_classes_with_one_best_name_are_both_flagged_and_a_class_with_no_overlap_is_not_named():
    op = operator_module("subcompartment_mapping")
    bins, _ = partition()
    both = pd.DataFrame({"chrom": ["chr1"], "start": [0], "end": [600], "name": ["X"]})
    table = op.names(bins, both).set_index("class")
    assert set(table.name) == {"X"} and set(table.name_status) == {"shared_name"}
    far = pd.DataFrame({"chrom": ["chr1"], "start": [900], "end": [1000], "name": ["X"]})
    table = op.names(bins, far)
    assert set(table.name) == {""} and set(table.name_status) == {"no_overlap"}


def test_a_reference_on_no_chromosome_of_the_partition_is_refused_and_chromosome_spellings_are_one():
    op = operator_module("subcompartment_mapping")
    bins, _ = partition()
    elsewhere = pd.DataFrame({"chrom": ["chr7"], "start": [0], "end": [1000], "name": ["X"]})
    with pytest.raises(ValueError, match="shares no chromosome"):
        op.names(bins, elsewhere)
    spelled = reference().assign(chrom=lambda f: f.chrom.str.replace("chr", ""))
    assert op.names(bins, spelled).set_index("class").loc["C1", "name"] == "X"


def test_the_operator_writes_the_mapping_and_segments_named_only_with_a_reference(tmp_path):
    op = operator_module("subcompartment_mapping")
    bins, e1 = partition()
    segments = pd.DataFrame({"chrom": ["chr1", "chr1"], "start": [0, 300], "end": [300, 600], "name": ["C1", "C2"],
                             "fit": "odd", "sample": "S"})
    for name, frame in {"bins": bins, "segments": segments, "e1": e1, "reference": reference()}.items():
        frame.to_parquet(tmp_path / f"{name}.parquet", index=False)
    given = {name: [table_input(tmp_path / f"{name}.parquet", sample="S", condition="Control")]
             for name in ("bins", "segments", "e1", "reference")}
    plain = op.run(context(tmp_path, "plain"), {k: v for k, v in given.items() if k != "reference"}, {})
    mapping = pd.read_csv(plain.files["mapping"].with_suffix(".tsv"), sep="\t", keep_default_na=False)
    assert mapping["class"].tolist() == ["C1", "C2"] and mapping.side.tolist() == ["A", "B"]
    assert mapping.name.tolist() == ["", ""] and mapping.name_status.tolist() == ["no_reference"] * 2
    unnamed = pd.read_csv(plain.files["class_segments"].with_suffix(".tsv"), sep="\t")
    assert unnamed.name.tolist() == ["C1", "C2"] and unnamed["class"].tolist() == ["C1", "C2"]
    named = op.run(context(tmp_path, "named"), given, {})
    mapped = pd.read_csv(named.files["mapping"].with_suffix(".tsv"), sep="\t", keep_default_na=False)
    assert mapped.name.tolist() == ["X", "Y"] and mapped.side.tolist() == ["A", "B"]
    relabelled = pd.read_csv(named.files["class_segments"].with_suffix(".tsv"), sep="\t")
    assert relabelled.name.tolist() == ["X", "Y"] and relabelled["class"].tolist() == ["C1", "C2"]
    assert relabelled[["chrom", "start", "end"]].equals(unnamed[["chrom", "start", "end"]])
