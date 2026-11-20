"""Planted power law for the shipped P(s) band slope."""
from math import log, sqrt

import pandas as pd
import pytest

from tests.helpers.library import context, defaults, matrix_input, shipped, table_input, write_cooler


def test_decay_band_slope_recovers_inverse_distance(tmp_path):
    """Recover the exponent -1 from pixels with unit weights and counts round(1e6 / d).

    At 10 kb resolution the fitted decade is 25–250 diagonals. Its ten fixed
    cooltools log bins run from [25, 31] to [200, 250] (integer bounds inclusive).
    All have endpoint ratio b/a <= 1.26 and exceed the pixel and count minima.
    For any pixel weights in a bin, 1 <= mean(d) * mean(1/d) <= (a+b)^2/(4ab).
    This bounds the log error from averaging counts before taking the log.
    Rounding each count adds at most 1/8000 relative error (counts >= 4000).
    Thus the interval of possible log residuals has width less than 0.014.
    Subtract its midpoint. For ten log distances spanning at least log(200/31),
    Cauchy–Schwarz bounds the least-squares slope error by
    0.007 * sqrt(2 * 10) / log(200/31), under 0.017.
    """
    resolution = 10_000
    band = [25 * resolution, 250 * resolution]
    path = write_cooler(
        tmp_path / 'power_law.cool', {'chrA': 320},
        lambda i, j, bins: 1_000_000 / (j - i).clip(min=1),
        resolution=resolution, internal=False,
    )
    lib = shipped()
    matrix = matrix_input(path, resolution=resolution, internal=False)
    decay = lib.operators['contact_decay'].run(
        context(tmp_path, 'decay'), {'matrix': [matrix]},
        defaults(lib, 'contact_decay', slope_ranges=[band]),
    )
    slopes = table_input(decay.files['slopes'], kind='decay_slopes')
    bands = lib.operators['decay_band_slopes'].run(
        context(tmp_path, 'bands'), {'slopes': [slopes]}, {},
    )
    delivered = pd.read_parquet(bands.files['slopes']).set_index(['low_bp', 'high_bp'])
    tolerance = 0.007 * sqrt(2 * 10) / log(200 / 31)
    assert delivered.loc[tuple(band), 'slope'] == pytest.approx(-1.0, abs=tolerance)
