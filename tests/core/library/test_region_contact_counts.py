import cooler
import numpy as np
import pandas as pd
import pytest

from tests.helpers.library import context, matrix_input, operator_module, table_input, write_cooler


PIXELS = {(0, 2): 11, (0, 5): 23, (1, 1): 29, (1, 2): 7, (2, 2): 3,
          (2, 3): 5, (2, 4): 13, (2, 5): 17, (3, 5): 19, (5, 5): 31}


@pytest.mark.parametrize(
    "membership, first, second",
    [("midpoint", (3, 25, 28, 158), (3, 25, 28, 316)),
     ("any_overlap", (44, 13, 47, 158), (44, 13, 47, 316))],
)
def test_region_counts_use_unique_raw_pairs_and_average_per_sample_rates(tmp_path, membership, first, second):
    samples = []
    for name, extra in [("rep1", 0), ("rep2", 158)]:
        path = tmp_path / f"{name}.cool"
        write_cooler(path, {"left": 1, "mid": 4, "right": 1, "void": 1},
                     lambda ii, jj, _: [PIXELS.get((i, j), 0) + (extra if (i, j) == (5, 5) else 0)
                                        for i, j in zip(ii, jj)], resolution=10, internal=False)
        with cooler.Cooler(str(path)).open("r+") as handle:
            handle["bins/weight"][:] = np.nan
        samples.append(matrix_input(path, name, resolution=10, internal=False))

    result = operator_module("region_contact_counts").run(
        context(tmp_path, "out"), {"matrices": samples, "region_sets": []},
        {"contact_regions": ["mid:9-24", "void:0-1"], "domain_windows": [], "domain_inside_fraction": 0.5,
         "region_membership": membership},
    )
    rows = pd.read_parquet(result.files["samples"])
    columns = ["internal", "external_cis", "external_trans", "total"]
    assert list(rows.loc[rows.start.eq(9), columns].itertuples(index=False, name=None)) == [first, second]
    assert rows.loc[rows.chrom.eq("void"), "internal_over_external"].isna().all()
    means = pd.read_parquet(result.files["conditions"]).set_index("start")
    assert means.loc[9, "internal_per_million"] == pytest.approx(
        0.5 * (first[0] / first[-1] + second[0] / second[-1]) * 1_000_000)
    assert means.loc[9, "internal_over_external"] == pytest.approx(first[0] / (first[1] + first[2]))
    assert means.loc[9, "n_samples"] == 2
    assert means.loc[0, "n_ratios"] == 0


# ---- domain_windows: the called domains that lie at least half inside a window are counted beside it (stage 2.3b-f) ----

def synthetic_domains(tmp_path, spans):
    ctx = context(tmp_path, "domains")
    frame = pd.DataFrame({"set_id": None, "feature_id": [str(i) for i in range(len(spans))],
                          "chrom": [c for c, _, _ in spans], "start": [s for _, s, _ in spans],
                          "end": [e for _, _, e in spans]})
    return table_input(operator_module("_common").write_table(ctx, "domains.parquet", frame), kind="domain_set")


def run_domain_windows(tmp_path, spans, windows, regions=()):
    path = tmp_path / "s.cool"
    write_cooler(path, {"mid": 10}, lambda ii, jj, _: [1 + (i + j) % 3 for i, j in zip(ii, jj)], resolution=10, internal=False)
    with cooler.Cooler(str(path)).open("r+") as handle:
        handle["bins/weight"][:] = np.nan
    sample = matrix_input(path, "rep1", resolution=10, internal=False)
    domains = synthetic_domains(tmp_path, spans) if spans is not None else None
    result = operator_module("region_contact_counts").run(
        context(tmp_path, "out"), {"matrices": [sample], "region_sets": [domains] if domains else []},
        {"contact_regions": list(regions), "domain_windows": windows, "domain_inside_fraction": 0.5,
         "region_membership": "midpoint"})
    return (pd.read_parquet(result.files[name]) for name in ("samples", "conditions", "domain_windows"))


def test_two_domains_inside_a_window_get_their_own_rows_beside_the_window_row(tmp_path):
    samples, conditions, listed = run_domain_windows(
        tmp_path, [("mid", 0, 30), ("mid", 30, 80), ("mid", 80, 100)], ["mid:0-60"])
    assert list(zip(samples.start, samples.end, samples.region_source)) == [
        (0, 60, "window"), (0, 30, "called_domain"), (30, 80, "called_domain")]
    assert list(zip(conditions.start, conditions.end, conditions.region_source)) == list(zip(samples.start, samples.end, samples.region_source))
    assert list(listed.counted) == [True, True] and list(listed.domain_length) == [30, 50]
    assert listed.fraction_of_domain_in_window.tolist() == pytest.approx([1.0, 0.6])
    assert listed.fraction_of_window_covered.tolist() == pytest.approx([0.5, 0.5])


def test_a_domain_that_is_mostly_outside_is_listed_but_not_counted_and_no_domains_leaves_the_window_alone(tmp_path):
    samples, _, listed = run_domain_windows(tmp_path, [("mid", 0, 30), ("mid", 30, 100)], ["mid:0-60"])
    assert list(samples.region_source) == ["window", "called_domain"] and list(listed.counted) == [True, False]
    samples, _, listed = run_domain_windows(tmp_path, None, ["mid:0-60"], regions=["mid:20-40"])
    assert list(samples.region_source) == ["window", "window"] and sorted(samples.start) == [0, 20] and listed.empty


def test_the_window_row_is_the_row_contact_regions_gives_with_a_region_source_added(tmp_path):
    plain, _, _ = run_domain_windows(tmp_path, None, [], regions=["mid:0-60"])
    named, _, _ = run_domain_windows(tmp_path, [("mid", 0, 30)], ["mid:0-60"])
    columns = [c for c in plain.columns if c != "region_source"]
    assert plain[columns].equals(named.loc[named.region_source.eq("window"), columns].reset_index(drop=True))


# ---- region_windows: the same regions one bin wider and one bin narrower, beside the regions as given (4B-C3, L43) ----

def two_chromosome_sample(tmp_path):
    path = tmp_path / "w.cool"
    write_cooler(path, {"left": 1, "mid": 4, "right": 1, "void": 1},
                 lambda ii, jj, _: [PIXELS.get((i, j), 0) for i, j in zip(ii, jj)], resolution=10, internal=False)
    with cooler.Cooler(str(path)).open("r+") as handle:
        handle["bins/weight"][:] = np.nan
    return matrix_input(path, "rep1", resolution=10, internal=False)


def test_region_windows_count_the_regions_one_bin_wider_and_narrower_and_leave_the_primary_tables_as_they_were(tmp_path):
    sample = two_chromosome_sample(tmp_path)
    params = {"contact_regions": ["mid:9-24", "mid:0-40"], "domain_windows": [], "domain_inside_fraction": 0.5,
              "region_membership": "midpoint"}
    run = lambda name, **extra: operator_module("region_contact_counts").run(
        context(tmp_path, name), {"matrices": [sample], "region_sets": []}, {**params, **extra})
    plain, beside = run("plain"), run("beside", region_windows=["midpoint", "plus1", "minus1"])
    # the primary tables are the same with and without the shifted reading; without it nothing is delivered for it
    for name in ("samples", "conditions"):
        pd.testing.assert_frame_equal(pd.read_parquet(plain.files[name]), pd.read_parquet(beside.files[name]))
    assert plain.files["samples_shifted"].suffix == ".parquet" and not plain.files["samples_shifted"].with_suffix(".tsv").exists()
    assert "shifted" not in str(plain.files["samples_shifted"].parent.name)

    shifted = pd.read_parquet(beside.files["samples_shifted"]).set_index(["start", "region_window"])
    columns = ["internal", "external_cis", "external_trans", "total"]
    # counted by hand from PIXELS: mid:9-24 holds the one bin 10-20 by its midpoint (3, 25, 28); one bin wider it holds
    # 0-10, 10-20 and 20-30 (44, 13, 47); one bin narrower nothing is left, which reads as missing, not as zero
    assert shifted.loc[(9, "plus1"), columns].tolist() == [44, 13, 47, 158]
    assert shifted.loc[(9, "plus1"), ["used_start", "used_end"]].tolist() == [0, 34]
    assert shifted.loc[(9, "minus1"), columns].isna().all() and shifted.loc[(9, "minus1"), "internal_over_external"] != shifted.loc[(9, "minus1"), "internal_over_external"]
    # mid:0-40 is the whole chromosome: it cannot grow (57, 0, 47), and one bin narrower it holds 10-30 (8, 20, 47)
    assert shifted.loc[(0, "plus1"), columns].tolist() == [57, 0, 47, 158]
    assert shifted.loc[(0, "minus1"), columns].tolist() == [8, 20, 47, 158]
    assert shifted.loc[(0, "minus1"), "internal_over_external"] == pytest.approx(8 / 67)
    assert set(pd.read_parquet(beside.files["samples_shifted"]).edge_shift_bins) == {1, -1}
    conditions = pd.read_parquet(beside.files["conditions_shifted"])
    assert len(conditions) == 4 and set(conditions.n_samples) == {1}

    with pytest.raises(ValueError, match="region_windows names"):
        run("bad", region_windows=["midpoint", "plus2"])
