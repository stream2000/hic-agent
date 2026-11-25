"""The second diagonal read as a local peak of P(s) itself (4b lane DECAY, Q05 c / L08; the reading of Gibcus 2018).

Synthetic expected tables only. The binning and the pooling are checked against hand arithmetic; the planted second diagonal is checked
against the maximum of its own formula, computed on a dense grid, not against the code; a power law with only scatter has no reliable
peak; the P(s) maxima carry the same reliability columns as the derivative's."""
import numpy as np
import pandas as pd
import pytest

from tests.helpers.library import operator_module

ps = operator_module('ps_peak')
BINSIZE = 10_000


def expected(ps_of, dists, n_valid=5000, region='chrA'):
    """A cooltools expected_cis table of one region: balanced.sum and count.sum are P(s) x n_valid, so the pooled P(s) of a bin is the
    mean of ps_of over the diagonals of the bin, weighted by n_valid."""
    value = np.asarray(ps_of, dtype=float) * n_valid
    return pd.DataFrame({'region1': region, 'region2': region, 'dist': dists, 'n_valid': n_valid, 'balanced.sum': value, 'count.sum': value})


def test_the_bin_edges_grow_by_the_ratio_and_are_single_diagonals_while_the_ratio_is_less_than_one_diagonal():
    # floor(2 * 1.12^k) for k = 0..16 is 2, 2, 2, 2, 3, 3, 3, 4, 4, 5, 6, 6, 7, 8, 9, 10, 12: the unique edges are
    assert list(ps.edges(2, 40, 1.12)[:10]) == [2, 3, 4, 5, 6, 7, 8, 9, 10, 12]
    e = ps.edges(2, 4000, 1.12)
    assert (np.diff(e) >= 1).all() and e[-1] > 4000 >= e[-2]
    assert np.all(e[20:-1] / e[19:-2] <= 1.12 + 1.0 / e[19:-2]) and e[-1] / e[-2] <= 1.13     # grows by about the ratio at long distance
    with pytest.raises(ValueError):
        ps.edges(2, 40, 1.0)


def test_pooled_ps_is_the_valid_pair_weighted_mean_of_the_diagonals_of_each_bin():
    """Region A has P = 5 on 100 valid pairs per diagonal, region B P = 7 on 300; a trans row, diagonals 0 and 1 (ignore_diags = 2) and
    a diagonal with no valid pair are not read. Every bin is then (100 x 5 + 300 x 7) / 400 = 6.5, at the valid-pair-weighted diagonal."""
    dists = np.arange(0, 14)
    a, b = expected(np.full(14, 5.0), dists, 100, 'chrA'), expected(np.full(14, 7.0), dists, 300, 'chrB')
    trans = a.assign(region2='chrB', **{'balanced.sum': 1e9})
    zero = expected([9.0], [13], 0, 'chrC')
    table = pd.concat([a, b, trans, zero], ignore_index=True)
    out = ps.binned_ps(table, BINSIZE, ignore_diags=2, ratio=1.12, min_nvalid=1)
    assert np.allclose(out.ps, 6.5)
    assert list(out.low_bp[:3]) == [2 * BINSIZE, 3 * BINSIZE, 4 * BINSIZE] and out.low_bp.iloc[0] == 20_000
    bin10 = out.loc[out.low_bp.eq(10 * BINSIZE)].iloc[0]           # the bin [10, 12): diagonals 10 and 11, 400 valid pairs each
    assert bin10.n_valid == 800 and bin10.distance_bp == pytest.approx(10.5 * BINSIZE) and bin10.high_bp == 12 * BINSIZE
    # min_nvalid = 500 drops every bin of one diagonal (400 valid pairs) and keeps the two-diagonal bin (800)
    kept = ps.binned_ps(table, BINSIZE, 2, 1.12, min_nvalid=500)
    assert list(kept.low_bp[:1]) == [10 * BINSIZE] and (kept.n_valid >= 500).all()


def test_raw_counts_over_possible_pairs_read_the_count_column():
    dists = np.arange(2, 30)
    table = expected(np.full(28, 4.0), dists).assign(**{'balanced.sum': 1.0})        # the balanced column would say 1 / 5000
    assert np.allclose(ps.binned_ps(table, BINSIZE, 2, counts='raw', min_nvalid=1).ps, 4.0)
    assert np.allclose(ps.binned_ps(table, BINSIZE, 2, counts='balanced', min_nvalid=1).ps, 1.0 / 5000)


def second_diagonal(centre_bins, height, width_decades, sigma=0.0, seed=0, n_bins=2000):
    """P(s) = (s / 1 bin)^-1 x (1 + height x gaussian in log10 s around centre_bins) on diagonals 2..n_bins, with log10 scatter sigma."""
    d = np.arange(2, n_bins)
    base = (1.0 / d) * (1 + height * np.exp(-0.5 * (np.log10(d / centre_bins) / width_decades) ** 2))
    noise = np.random.default_rng(seed).normal(0, sigma, len(d)) if sigma else np.zeros(len(d))
    return expected(base * 10 ** noise, d), base


def test_a_planted_second_diagonal_is_found_where_its_own_formula_puts_the_maximum():
    """A bump of height 2 (x3 at its centre) 3 Mb out, 0.1 decade wide, on a 1/s decay, with a little scatter. The maximum of
    P(s) is where d log P / d log s = 0 (a falling baseline moves it a little inside the centre); the dense-grid maximum of the
    formula is the truth, the log-binned curve is read at ratio 1.12 (0.05 decade): the peak is within 0.03 decade of it."""
    table, base = second_diagonal(300, 2.0, 0.10, sigma=0.004, seed=5)
    d = np.logspace(1.5, 3.3, 400001)
    p = (1.0 / d) * (1 + 2.0 * np.exp(-0.5 * (np.log10(d / 300) / 0.10) ** 2))
    inside = np.flatnonzero((p[1:-1] > p[:-2]) & (p[1:-1] > p[2:])) + 1
    assert len(inside) == 1
    truth_bp = d[inside[0]] * BINSIZE
    assert 0.9 * 3e6 < truth_bp < 3e6                                # the falling baseline moves the maximum inside the centre
    curve = ps.binned_ps(table, BINSIZE, 2, 1.12, min_nvalid=1)
    row, maxima = ps.ps_peak(curve, curve.distance_bp.min(), curve.distance_bp.max())
    assert row['not_evaluable'] == '' and abs(np.log10(row['peak_bp'] / truth_bp)) < 0.03
    chosen = maxima.loc[maxima.selected].iloc[0]
    assert bool(chosen.reliable) and chosen.reliable_rank == 1 and chosen.prominence_over_noise >= 3
    assert chosen.prominence > 0.1                                   # the bump stands well above its left valley in log10 P(s)
    assert maxima.selected.sum() == 1 and maxima.loc[maxima.reliable].shape[0] == 1     # the scatter makes no second reliable peak
    assert row['peak_ps'] == pytest.approx(chosen.peak_ps) and row['n'] == len(curve)


def test_scatter_maxima_are_listed_with_their_ratio_and_none_of_them_is_the_second_diagonal():
    """The same decay with no bump and scatter of 0.03 in log10 P(s) on every diagonal (about as large as one 1.12 bin of decay, 0.049,
    so the scatter makes local maxima at short distance; seed 2 makes one that stands 2.5 times its local noise): it is listed with
    its prominence over the noise, it is below 3, so there is no peak and the reason says how many maxima were found. (White scatter
    is not decided by any prominence rule: in 40 such curves, 22 have a maximum and 1 has a reliable one. A bump this size would be
    reliable only if it stood 3 times its noise.)"""
    table, _ = second_diagonal(300, 0.0, 0.10, sigma=0.03, seed=2)
    curve = ps.binned_ps(table, BINSIZE, 2, 1.12, min_nvalid=1)
    row, maxima = ps.ps_peak(curve, curve.distance_bp.min(), curve.distance_bp.max())
    assert len(maxima) >= 1 and not maxima.reliable.any() and not maxima.selected.any() and maxima.reliable_rank.isna().all()
    assert np.isnan(row['peak_bp']) and row['not_evaluable'] == f'no reliable P(s) peak at this depth ({len(maxima)} local maxim' + ('um' if len(maxima) == 1 else 'a') + ' of P(s) found, none with prominence at least 3 times its local noise)'
    assert (maxima.prominence_over_noise < 3).all() and maxima.prominence_over_noise.max() > 2


def test_a_clean_power_law_has_no_maximum_and_says_so():
    d = np.arange(2, 400)
    curve = ps.binned_ps(expected(1.0 / d, d), BINSIZE, 2, 1.12, min_nvalid=1)
    row, maxima = ps.ps_peak(curve, curve.distance_bp.min(), curve.distance_bp.max())
    assert maxima.empty and np.isnan(row['peak_bp']) and row['not_evaluable'] == 'no reliable P(s) peak at this depth (no interior local maximum of P(s) in the search range)'


def test_the_peak_range_limits_the_search_and_a_curve_with_too_few_bins_gives_the_min_n_row():
    table, _ = second_diagonal(300, 2.0, 0.10, sigma=0.004, seed=5)
    curve = ps.binned_ps(table, BINSIZE, 2, 1.12, min_nvalid=1)
    row, maxima = ps.ps_peak(curve, 1e5, 1e6)                          # the second diagonal (about 2.8 Mb) is outside
    assert np.isnan(row['peak_bp']) and not maxima.reliable.any()
    few = curve.iloc[:2]
    row, maxima = ps.ps_peak(few, few.distance_bp.min(), few.distance_bp.max())
    assert np.isnan(row['peak_bp']) and (row['n'], row['min_n']) == (2, 3)
    assert row['not_evaluable'] == '3 log bins needed for a local peak of P(s), 2 given'


def test_the_local_noise_is_the_scatter_beside_a_peak_not_the_peak_itself():
    """White scatter of s = 0.01 in log10 P(s) (a fixed stand-in: +s and -s alternating): the third differences of +-s alternating
    are +-8s, so MAD = 8s and the noise 8s / (0.6745 sqrt 20) = 2.65 s. A planted bump beside it does not raise the noise, because the
    5 core bins around the maximum are left out."""
    k = np.arange(60)
    scatter = 0.01 * np.where(k % 2, 1.0, -1.0)
    assert ps.local_noise(scatter, 30) == pytest.approx(8 * 0.01 / (0.6745 * np.sqrt(20)))
    bump = 0.5 * np.exp(-0.5 * ((k - 30) / 1.5) ** 2)
    assert ps.local_noise(scatter + bump, 30) == pytest.approx(ps.local_noise(scatter, 30), rel=0.05)
    assert ps.local_noise(np.zeros(60), 30) == 0.0                     # a curve with no scatter: no noise, never a division by it


def pooled_with_a_short_chromosome(edge_ps=0.05):
    """Two regions with the same P(s) = 1/d, except that the short one (600 diagonals, 20 chromosomes' worth of pairs) has edge pairs
    of low contact (P x 0.05) in its last 150 diagonals, as the end of a balanced chromosome has. Pooled, the curve dips as the short
    region's edge enters and rises where it stops contributing: a maximum made by the pool, not by any chromosome."""
    d = np.arange(2, 2000)
    long_ = expected(1.0 / d, d, n_valid=(2000 - d), region='long')
    short = d[d < 600]
    p = np.where(short > 450, edge_ps, 1.0) / short
    return pd.concat([long_, expected(p, short, n_valid=(600 - short) * 20, region='short')], ignore_index=True)


def test_a_maximum_on_a_chromosome_step_of_the_pool_is_listed_with_its_share_and_is_never_reliable():
    """By hand at diagonal 450, where the short region's edge starts: valid pairs (600 - 450) x 20 = 3000 of the short region against
    2000 - 450 = 1550 of the long one, so the short region holds 3000 / 4550 = 66 % of the valid pairs there; it has none at 600, so
    the step share of a bin whose neighbourhood reaches from before 450 to past 600 is that share, far above 1 %; neighbourhoods
    that start later hold less (the region's pairs fall as the diagonal nears its end), and 0 once the region is gone."""
    table = pooled_with_a_short_chromosome()
    curve = ps.binned_ps(table, BINSIZE, 2, 1.12, min_nvalid=1)
    lo, hi = curve.distance_bp.min(), curve.distance_bp.max()
    free, _ = ps.ps_maxima(curve, lo, hi, step=2.0)                    # a threshold above any share: the rule is off
    kept, _ = ps.ps_maxima(curve, lo, hi)
    on_step = kept.loc[kept.step_share >= ps.STEP_SHARE]
    assert len(on_step) >= 1 and free.reliable.sum() > kept.reliable.sum() and not on_step.reliable.any()
    assert on_step.observed_bp.between(4.5e6, 7.3e6).all()             # at the end of the short region (600 diagonals = 6 Mb)
    assert on_step.step_share.max() <= 3000 / 4550 + 1e-9 and on_step.step_share.max() > 0.2
    row, _ = ps.ps_peak(curve, lo, hi)
    assert np.isnan(row['peak_bp']) and 'on a chromosome step of the pool' in row['not_evaluable']


def test_a_pool_whose_regions_all_continue_has_no_step_and_a_real_peak_beside_a_step_is_still_found():
    d = np.arange(2, 2000)
    one = expected(1.0 / d, d, n_valid=(2000 - d))
    curve = ps.binned_ps(one, BINSIZE, 2, 1.12, min_nvalid=1)
    assert (curve.step_share == 0).all()
    bumped, _ = second_diagonal(300, 2.0, 0.10, sigma=0.004, seed=5)       # no region ends inside the curve: every share is 0
    curve = ps.binned_ps(bumped, BINSIZE, 2, 1.12, min_nvalid=1)
    row, maxima = ps.ps_peak(curve, curve.distance_bp.min(), curve.distance_bp.max())
    assert (maxima.step_share == 0).all() and row['not_evaluable'] == '' and 2.5e6 < row['peak_bp'] < 3.2e6
