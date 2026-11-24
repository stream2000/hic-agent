"""Per-chromosome entropy follows the 4DNvestigator correlation spectrum."""
import cooler
import numpy as np
import pandas as pd
import pytest
from scipy.special import entr

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module


def test_entropy_is_the_normalized_pearson_spectrum_of_trimmed_log_oe(tmp_path):
    counts = np.array([
        [15, 8, 2, 3, 2, 0],
        [8, 16, 5, 0, 1, 0],
        [2, 5, 17, 6, 2, 0],
        [3, 0, 6, 14, 8, 0],
        [2, 1, 2, 8, 18, 0],
        [0, 0, 0, 0, 0, 0],
    ], dtype=float)
    bins = pd.DataFrame({
        "chrom": ["chrA"] * 6 + ["chrB"] * 3,
        "start": np.r_[np.arange(6), np.arange(3)] * 100,
        "end": np.r_[np.arange(1, 7), np.arange(1, 4)] * 100,
        "weight": [1, 2, 1, .5, 1, np.nan, 1, 1, 1],
    })
    i, j = np.nonzero(np.triu(counts))
    path = tmp_path / "map.cool"
    cooler.create_cooler(str(path), bins, pd.DataFrame({"bin1_id": i, "bin2_id": j, "count": counts[i, j].astype(int)}))
    obj = StepInput("map", "matrix", path, None, {"sample": "S1", "condition": "control"})
    ctx = StepContext(tmp_path / "staging", tmp_path, 1, {}, "test")
    result = operator_module("contact_von_neumann_entropy").run(ctx, {"matrix": [obj]}, {
        "chroms": [], "weight": "weight", "trim_min_diagonal": 2,
        "trim_min_fraction": .1, "eigenvalue_floor": 1e-6,
    })
    table = pd.read_parquet(result.files["entropy"]).set_index("chrom")

    weights = bins.weight.to_numpy()[:5]
    balanced = counts[:5, :5] * np.outer(weights, weights)
    expected = [balanced.diagonal(offset).mean() for offset in range(5)]
    oe = balanced / np.asarray(expected)[abs(np.subtract.outer(np.arange(5), np.arange(5)))]
    z = np.log2(np.where(oe > 0, oe, oe[oe > 0].min()))
    correlation = np.corrcoef(z)
    spectrum = np.linalg.svd(correlation, compute_uv=False) / np.trace(correlation)
    assert table.loc["chrA", "n_trimmed_bins"] == 5
    assert table.loc["chrA", "entropy"] == pytest.approx(entr(spectrum[spectrum > 1e-6]).sum(), abs=1e-12)
    assert table.loc["chrB", "n_trimmed_bins"] == 0
    assert np.isnan(table.loc["chrB", "entropy"])
