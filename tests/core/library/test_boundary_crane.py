"""call_boundaries, threshold crane_delta: Crane et al. 2015 (Methods, TAD Calling (Insulation Square Analysis)). Boundaries
sit at the positive-to-negative zero crossings of the delta vector of the insulation score (the mean over 100 kb to the
left minus the mean over 100 kb to the right), and a boundary whose strength (the delta at the left maximum minus the delta
at the right minimum) is below 0.1 is removed. A synthetic track with valleys at known bins."""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from tests.helpers.library import context, operator_module

BIN = 10000
WINDOW = 50000
FLANK = 10                                  # 100 kb in bins


def valley(n, centre, depth, width=3.0):
    return -depth * np.exp(-((np.arange(n) - centre) / width) ** 2)


def track_of(tmp_path, scores):
    """A threshold-free insulation track: one chromosome per entry of `scores` (a log2 insulation score per bin)."""
    common = operator_module('_common')
    frames = []
    for chrom, score in scores.items():
        bins = pd.DataFrame({'chrom': chrom, 'start': np.arange(len(score)) * BIN})
        bins['end'] = bins.start + BIN
        frames.append(bins.assign(is_bad_bin=~np.isfinite(score), **{
            f'log2_insulation_score_{WINDOW}': score, f'n_valid_pixels_{WINDOW}': 6,
            f'boundary_strength_{WINDOW}': np.where(np.isfinite(score), 0.0, np.nan)}))
    common.write_table(SimpleNamespace(staging=tmp_path), 'track.parquet', pd.concat(frames, ignore_index=True), {})
    return SimpleNamespace(path=tmp_path / 'track.parquet', facts={'sample': 's1', 'condition': 'c', 'window': WINDOW},
                           object_id='t', type='insulation_track')


def call(tmp_path, scores, name='called', **params):
    obj = track_of(tmp_path, scores)
    out = operator_module('call_boundaries').run(context(tmp_path, name), {'track': [obj]},
                                                 {'window': WINDOW, 'threshold': 'crane_delta', 'support_fraction': None, **params})
    return operator_module('_common').read_table(out.files['boundaries'])[0], out


def delta_by_convolution(score, flank):
    """Independent delta vector: mean of the `flank` values before minus the mean of the `flank` values after."""
    delta = np.full(len(score), np.nan)
    for i in range(flank, len(score) - flank):
        delta[i] = score[i - flank:i].mean() - score[i + 1:i + 1 + flank].mean()
    delta[np.abs(delta) < 1e-12] = 0.0                      # the rounding of the sums is not a difference of the flanks
    return delta


def test_boundaries_are_the_positive_to_negative_zero_crossings_and_weak_ones_are_removed(tmp_path):
    n = 220
    score = valley(n, 60, 0.8) + valley(n, 120, 0.8) + valley(n, 180, 0.03)       # two strong valleys, one weak
    called, out = call(tmp_path, {'chrA': score})
    delta = delta_by_convolution(score, FLANK)
    crossings = [i for i in range(n - 1) if delta[i] > 0 >= delta[i + 1]]
    assert crossings == [59, 119, 179]                          # the three valleys, one crossing each
    # a symmetric valley has delta 0 at its centre: the boundary is the bin of the valley
    assert called.start.tolist() == [60 * BIN, 120 * BIN]
    # the strength is the delta at the left maximum minus the delta at the right minimum (computed on the delta vector)
    strength = {i: delta[i - 20:i + 1].max() - delta[i + 1:i + 21].min() for i in (59, 119, 179)}
    assert strength[179] < 0.1 <= min(strength[59], strength[119])
    np.testing.assert_allclose(called.strength.to_numpy(), [strength[59], strength[119]], rtol=1e-9)
    assert called.evaluable.all()
    assert out.stats['settings']['threshold_rule'] == 'crane_delta' and out.stats['cutoff'] == 0.1


def test_the_strength_limit_is_a_parameter_and_a_lower_limit_keeps_the_weak_boundary(tmp_path):
    n = 220
    score = valley(n, 60, 0.8) + valley(n, 180, 0.03)
    kept, _ = call(tmp_path, {'chrA': score}, 'low', crane_min_strength=0.001)
    assert kept.start.tolist() == [60 * BIN, 180 * BIN]
    strict, _ = call(tmp_path, {'chrA': score}, 'strict', crane_min_strength=10.0)
    assert strict.empty


def test_no_delta_inside_the_flank_of_a_chromosome_end_a_bad_bin_or_across_chromosomes(tmp_path):
    n = 220
    near_end = valley(n, 5, 0.9) + valley(n, 215, 0.9)         # their flanks leave the chromosome: no delta, no crossing
    gap = valley(n, 100, 0.9)
    gap[95:106] = np.nan                                       # the valley lies in a bad-bin gap wider than a bin
    called, _ = call(tmp_path, {'chrA': near_end, 'chrB': gap, 'chrC': valley(n, 100, 0.9)})
    assert called.chrom.tolist() == ['chrC'] and called.start.tolist() == [100 * BIN]


def test_the_default_rule_is_untouched_and_a_shared_cutoff_does_not_apply_to_crane_delta(tmp_path):
    n = 220
    score = valley(n, 60, 0.8)
    obj = track_of(tmp_path, {'chrA': score})
    strength = np.zeros(n)
    strength[[10, 60]] = 1.0
    frame = pd.read_parquet(obj.path).assign(**{f'boundary_strength_{WINDOW}': strength})
    frame.to_parquet(obj.path)
    li = operator_module('call_boundaries').run(context(tmp_path, 'li'), {'track': [obj]},
                                                {'window': WINDOW, 'threshold': 0.5, 'support_fraction': None})
    assert operator_module('_common').read_table(li.files['boundaries'])[0].start.tolist() == [10 * BIN, 60 * BIN]
    shared = SimpleNamespace(facts={'cutoff': 0.5, 'source': 'x'}, object_id='c', type='boundary_cutoff')
    with pytest.raises(ValueError, match='shared cutoff'):
        operator_module('call_boundaries').run(context(tmp_path, 'shared'), {'track': [obj], 'cutoff': [shared]},
                                               {'window': WINDOW, 'threshold': 'crane_delta', 'support_fraction': None})
