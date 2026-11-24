"""Ranked anchors and directional O/E profile differences."""
import numpy as np
import pandas as pd
import pytest

from tests.helpers.library import context, operator_module, table_input

common = operator_module("_common")
stripes = operator_module("site_stripes")
difference = operator_module("site_stripe_difference")


def test_ranked_summits_and_directional_difference(tmp_path):
    sites = pd.DataFrame({
        "chrom": ["chrB", "chrA", "chrA"],
        "start": [100, 300, 100],
        "end": [200, 400, 200],
        "signal": [9, 5, 5],
        "summit": [11, 22, 33],
        "motif": ["-", "-", "+"],
    })
    ctx = context(tmp_path, "out")
    path = common.write_table(ctx, "coordinates.parquet", sites[["chrom", "start", "end"]])
    common.write_table(ctx, "annotations.parquet", sites[["signal", "summit", "motif"]]
                       .rename(columns={"signal": "6", "summit": "9", "motif": "5"}))
    obj = table_input(path, kind="peak_set",
                      derivation={"options": {"columns": {"signal": 6, "summit": 9, "motif": 5}}})
    params = {
        "site_top_n": 2, "site_rank_column": "signal",
        "site_summit_column": "summit", "site_strand_column": "motif",
    }
    anchors = stripes.select_anchors(stripes.read_sites(obj, params), params)
    assert list(anchors.itertuples(index=False, name=None)) == [
        ("chrB", 111, 112, "-"), ("chrA", 133, 134, "+"),
    ]

    samples = []
    for sample, condition, upstream, downstream in [
        ("wt1", "WT", 1, 2), ("wt2", "WT", 3, 4), ("mutant", "mutant", 5, 1),
    ]:
        matrix = np.full((5, 5), np.nan)
        matrix[2, 0] = matrix[0, 2] = upstream
        matrix[2, 4] = matrix[4, 2] = downstream
        profile = stripes.profiles_from(matrix, np.isfinite(matrix).astype(int), 100)
        path = common.write_table(ctx, f"{sample}.parquet", profile.assign(sample=sample, condition=condition))
        samples.append(table_input(path))

    out = difference.run(ctx, {"profiles": samples}, {"reference_condition": "WT"})
    result, _ = common.read_table(out.files["difference"])
    assert result["sample"].unique().tolist() == ["mutant"]
    masked = result.loc[result.distance_bp == 100]
    assert masked.difference.isna().all()
    assert masked.n_reference.eq(0).all()
    valid = result.loc[result.distance_bp == 200].set_index("direction")
    assert valid.difference.to_dict() == {"5prime": 3, "3prime": -2}


def test_long_flank_profiles_keep_both_outermost_cells_and_masked_bins():
    center, bin_size = 300, 10_000
    matrix = np.full((601, 601), np.nan)
    counts = np.zeros(matrix.shape, dtype=int)
    matrix[center, 0], counts[center, 0] = 1.25, 12
    matrix[-1, center], counts[-1, center] = 0.75, 9

    profiles = stripes.profiles_from(matrix, counts, bin_size)
    assert len(profiles) == 600
    ends = profiles.loc[profiles.distance_bp == 3_000_000].set_index("direction")
    assert ends[["value", "n_valid"]].to_dict("index") == {
        "5prime": {"value": 1.25, "n_valid": 12},
        "3prime": {"value": 0.75, "n_valid": 9},
    }
    inner = profiles.loc[profiles.distance_bp == bin_size]
    assert inner.value.isna().all() and inner.n_valid.eq(0).all()


BIN = 10_000


def _reach(values, level=1.0, window=1):
    distance = np.arange(1, len(values) + 1) * BIN
    return stripes.stripe_reach(distance, np.array(values, dtype=float), level, window)


def test_reach_is_the_first_distance_after_the_peak_at_or_below_the_level():
    # a masked first bin, a rise to a peak at 40 kb, then a fall; 80 kb is the first bin at or below 1.0
    values = [np.nan, 1.1, 1.2, 1.4, 1.3, 1.15, 1.02, 0.99, 0.97, 1.05, 0.9]
    assert _reach(values) == (80_000.0, "reached")
    assert _reach(values, level=1.1) == (70_000.0, "reached")
    assert _reach(values, level=1.25) == (60_000.0, "reached")
    # the rise before the peak is never read as a fall: a profile that starts below the level is read from its peak
    assert _reach([0.9, 0.95, 1.3, 1.2, 0.8]) == (50_000.0, "reached")


def test_reach_smooths_scatter_with_the_declared_window_and_keeps_its_edges_honest():
    plateau = [np.nan] + [1.3] * 9 + [1.3, 0.9, 1.3] + [0.8] * 15       # one low bin (120 kb) inside a plateau
    assert _reach(plateau, window=1) == (120_000.0, "reached")           # the raw bins follow the scatter
    assert _reach(plateau, window=5) == (140_000.0, "reached")           # a five-bin mean does not: it first reaches 1.0 at 140 kb
    # a profile that never falls is censored at its last supported distance (the window leaves 2 bins unsupported at the end)
    rising = [np.nan] + [1.2] * 28 + [1.2]
    assert _reach(rising, window=5) == (280_000.0, "censored")
    assert _reach(rising, window=1) == (300_000.0, "censored")


def test_reach_makes_no_distance_when_there_is_nothing_to_fall_from_or_nothing_finite():
    distance, flag = _reach([0.9, 0.95, 1.0, 0.8])
    assert np.isnan(distance) and flag == "not_above_level"
    distance, flag = _reach([np.nan, np.nan, np.nan])
    assert np.isnan(distance) and flag == "no_finite_profile"
    distance, flag = _reach([1.4, np.nan, 1.3, 1.2], window=3)       # no complete window
    assert np.isnan(distance) and flag == "no_finite_profile"


def test_reach_columns_are_read_per_direction_and_leave_the_profile_rows_alone():
    center = 6
    matrix = np.full((2 * center + 1, 2 * center + 1), np.nan)
    counts = np.ones(matrix.shape, dtype=int)
    for k, (up, down) in enumerate(zip([1.5, 1.4, 1.2, 0.9, 0.8, 0.7], [1.5, 1.5, 1.4, 1.3, 1.2, 1.1]), start=1):
        matrix[center, center - k], matrix[center + k, center] = up, down
    plain = stripes.profiles_from(matrix, counts, BIN)
    result = stripes.with_reach(plain, 1.0, 1)
    assert list(result.columns) == [*plain.columns, "reach_bp", "reach_flag"]
    assert result[list(plain.columns)].equals(plain)
    by_direction = result.groupby("direction")[["reach_bp", "reach_flag"]].agg(lambda x: x.unique().tolist())
    assert by_direction.loc["5prime", "reach_bp"] == [40_000.0] and by_direction.loc["5prime", "reach_flag"] == ["reached"]
    assert by_direction.loc["3prime", "reach_bp"] == [60_000.0] and by_direction.loc["3prime", "reach_flag"] == ["censored"]
    # the level is a parameter: the same profiles at a higher level read the upstream stripe shorter
    assert stripes.with_reach(plain, 1.3, 1).groupby("direction").reach_bp.first()["5prime"] == 30_000.0


def test_reach_parameters_are_refused_when_they_cannot_define_a_reading():
    stripes.check_reach_params(1.0, 5)
    for level, window in [(0.0, 5), (-1.0, 5), (float("nan"), 5), (1.0, 4), (1.0, 0)]:
        with pytest.raises(ValueError, match="site_reach"):
            stripes.check_reach_params(level, window)


def test_the_reference_difference_does_not_carry_the_reach_columns(tmp_path):
    ctx = context(tmp_path, "out")
    samples = []
    for sample, condition, values in [("wt", "WT", [1.0, 1.2, 1.1]), ("mut", "mutant", [1.0, 1.5, 1.2])]:
        matrix = np.full((7, 7), np.nan)
        for k, v in enumerate(values, start=1):
            matrix[3, 3 - k], matrix[3 + k, 3] = v, v
        profile = stripes.with_reach(stripes.profiles_from(matrix, np.ones(matrix.shape, dtype=int), BIN), 1.0, 1)
        path = common.write_table(ctx, f"{sample}.parquet", profile.assign(sample=sample, condition=condition))
        samples.append(table_input(path))
    out = difference.run(ctx, {"profiles": samples}, {"reference_condition": "WT"})
    result, _ = common.read_table(out.files["difference"])
    assert list(result.columns) == ["direction", "distance_bp", "value", "n_valid", "sample", "condition",
                                    "reference_value", "n_reference", "reference_condition", "difference"]
