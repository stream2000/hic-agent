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


def test_a_chromosome_with_every_bin_masked_is_left_out_of_the_decay_mean(tmp_path):
    """A small chromosome whose balancing kept no bin (chr16, chr30-32 of galGal5 at 100 kb) has raw contacts but no
    weighted ones: its P(s) is 0 / 0. contact_decay leaves it out of the mean over chromosomes and names it, and the
    curve of the other chromosomes is the curve without it."""
    import cooler
    import numpy as np

    counts = lambda i, j, bins: 1_000_000 / (j - i).clip(min=1)
    alone = write_cooler(tmp_path / 'alone.cool', {'chrA': 60}, counts, internal=False)
    both = write_cooler(tmp_path / 'both.cool', {'chrA': 60, 'chrB': 7}, counts, internal=False)
    with cooler.Cooler(str(both)).open('r+') as handle:
        weight = handle['bins/weight'][:]
        weight[60:] = np.nan
        handle['bins/weight'][:] = weight
    lib = shipped()
    params = defaults(lib, 'contact_decay')
    runs = {name: lib.operators['contact_decay'].run(
        context(tmp_path, name), {'matrix': [matrix_input(path, internal=False)]}, params)
        for name, path in (('alone', alone), ('both', both))}
    assert runs['both'].stats['chroms_without_valid_contacts'] == ['chrB']
    assert runs['alone'].stats['chroms_without_valid_contacts'] == []
    assert 'chrB' in runs['both'].stats['data_notes'][0] and not runs['alone'].stats['data_notes']
    pd.testing.assert_frame_equal(pd.read_parquet(runs['both'].files['logbins']),
                                  pd.read_parquet(runs['alone'].files['logbins']))
