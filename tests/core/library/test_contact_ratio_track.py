"""A common bin grid with both contact-ratio definitions and an independent calculation."""
import cooler
import numpy as np
import pandas as pd
import pytest

from tests.helpers.library import operator_module


def test_contact_ratios_use_eligible_zero_pixels_and_distal_scope(tmp_path):
    bins = pd.DataFrame({
        "chrom": ["chrA"] * 4 + ["chrB"],
        "start": [0, 10, 20, 30, 0],
        "end": [10, 20, 30, 40, 10],
        "weight": [1.0, 1.0, 1.0, np.nan, 1.0],
    })
    pixels = pd.DataFrame([
        (0, 0, 9), (0, 1, 2), (0, 2, 8), (0, 3, 4), (0, 4, 3),
        (1, 3, 2), (2, 3, 3)
    ], columns=["bin1_id", "bin2_id", "count"])
    path = tmp_path / "counts.cool"
    cooler.create_cooler(str(path), bins, pixels, ordered=True)
    with cooler.Cooler(str(path)).open("r+") as group:
        group["bins/weight"].attrs["ignore_diags"] = 1
    matrix = cooler.Cooler(str(path))
    coords = matrix.bins().fetch("chrA")
    baseline = coords[["chrom", "start", "end"]].assign(compartment=["A", "A", "B", "B"])
    op = operator_module("contact_ratio_track")

    ab = op.ab_track(matrix, "chrA", coords, baseline, {"weight": "weight", "ab_min_distance_bp": 1})
    # lag 1 contains [2, 0] over two valid pairs: its mean is 1. Lag 2 is 8 over one valid pair.
    labels = baseline.assign(chrom="A")
    pd.testing.assert_frame_equal(op.ab_track(matrix, "chrA", coords, labels, {"weight": "weight", "ab_min_distance_bp": 1}), ab)
    with pytest.raises(ValueError, match=r"chrA.*chrB"):
        op.ab_track(matrix, "chrA", coords, baseline.assign(chrom="chrB"), {"weight": "weight", "ab_min_distance_bp": 1})
    assert ab.loc[0, "ratio"] == 1.0
    assert ab.loc[1, "mean_oe_b"] == 0.0
    assert np.isnan(ab.loc[1, "ratio"])
    assert np.isnan(ab.loc[3, "ratio"])
    summary = op.ab_summary(ab).set_index("compartment")
    assert summary.loc["A", "n_valid"] == 1
    assert summary.loc["A", "mean_abs_ratio"] == 1.0

    params = dict(local_distance_bp=None, oci_max_count=None, oci_center_chrom=False, oci_smoothing_bp=0)
    genome = op.local_distal_track(matrix, "chrA", coords, dict(params, oci_distal_scope="genome"))
    cis = op.local_distal_track(matrix, "chrA", coords, dict(params, oci_distal_scope="cis", local_distance_bp=20))
    assert genome.loc[0, "ratio"] == 23 / 3
    assert cis.loc[0, "ratio"] == 11 / 12
    capped = op.local_distal_track(matrix, "chrA", coords, dict(params, oci_distal_scope="genome", oci_max_count=25))
    assert np.isnan(capped.loc[0, "ratio"])
    assert np.isnan(capped.loc[1, "ratio"])  # cis-only coverage gives no genome-scope denominator
    # Chandra 2015 OCI (SeqMonk cis/trans quantitation): 100 * distal / (local + distal), high is distal; a window
    # with no distal contacts is 0, not missing.
    percent = dict(params, oci_value="distal_percent")
    genome_pct = op.local_distal_track(matrix, "chrA", coords, dict(percent, oci_distal_scope="genome"))
    cis_pct = op.local_distal_track(matrix, "chrA", coords, dict(percent, oci_distal_scope="cis", local_distance_bp=20))
    assert genome_pct.loc[0, "ratio"] == pytest.approx(100 * 3 / 26)
    assert genome_pct.loc[1, "ratio"] == 0.0
    assert cis_pct.loc[0, "ratio"] == pytest.approx(100 * 12 / 23)
    with pytest.raises(ValueError, match="oci_value"):
        op.local_distal_track(matrix, "chrA", coords, dict(params, oci_distal_scope="genome", oci_value="log"))
    with pytest.raises(ValueError, match="requires positive local_distance_bp"):
        op.local_distal_track(matrix, "chrA", coords, dict(params, oci_distal_scope="cis"))
