"""Readouts use the existing compartment spectrum and finite insulation scores."""

import cooler
import cooltools
import numpy as np
import pandas as pd
import pytest

from tests.core.library.test_compartment import axis_map, call_compartments
from tests.helpers.library import SYNTH1, context, defaults, matrix_input, shipped


def test_variance_readouts_use_the_eigenvalues_and_finite_track_bins(tmp_path, monkeypatch):
    lib = shipped()
    path = axis_map(tmp_path / "axis.mcool")
    matrix = matrix_input(path, chroms=[["chrA", 20000000]])
    clr = cooler.Cooler(matrix.uri)
    phase = pd.read_parquet(SYNTH1 / "gc.100000.parquet")[["chrom", "start", "end", "GC"]]
    view = pd.DataFrame({"chrom": ["chrA"], "start": [0], "end": [clr.chromsizes["chrA"]], "name": ["chrA"]})
    expected, _ = cooltools.eigs_cis(clr, view_df=view, phasing_track=phase, clip_percentile=99.9,
                                     sort_metric="spearmanr")
    compartments = call_compartments(lib, tmp_path, path, "eigvals", method="cooltools", axis="gc")
    actual = pd.read_parquet(compartments.files["eigvals"])
    assert actual.eigval1[0] == pytest.approx(expected.eigval1[0])
    np.testing.assert_allclose(sorted(actual.loc[0, "eigval1":]), sorted(expected.loc[0, "eigval1":]),
                               rtol=1e-9, atol=1e-9)

    track = pd.DataFrame({
        "chrom": ["chrA"] * 3 + ["chrB"] * 3,
        "start": [0, 100000, 200000] * 2,
        "end": [100000, 200000, 300000] * 2,
        "log2_insulation_score_300000": [0, 2, np.inf, 4, np.nan, -np.inf],
        "log2_insulation_score_500000": [np.nan] * 6,
    })
    monkeypatch.setattr(cooltools, "insulation", lambda *args, **kwargs: track)
    insulation = lib.operators["insulation"].run(
        context(tmp_path, "insulation"),
        {"matrix": [matrix]},
        defaults(lib, "insulation", window=[300000, 500000]),
    )
    summary = pd.read_parquet(insulation.files["variance"]).set_index("window")
    assert summary.loc[300000, "n_finite"] == 3
    assert summary.loc[300000, "variance"] == pytest.approx(8 / 3)
    assert summary.loc[500000, "n_finite"] == 0
    assert np.isnan(summary.loc[500000, "variance"])
