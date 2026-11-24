"""Every strict interior local maximum of the P(s) log-log derivative carries a reliability (L08): its prominence, the noise of
the slope (the median absolute deviation of its first differences over the search range) and `reliable` (prominence >= 3 x noise).
The selected peak (peaks.tsv) is the one it always was. Synthetic data only."""
import cooler
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module

module = operator_module('decay_derivative_peak')
common = operator_module('_common')
BIN, N = 10000, 1000


def curve(slopes, start=1e5):
    """A derivative frame on a log-spaced distance grid, one bin per value of `slopes`."""
    return pd.DataFrame({'distance_bp': start * 10 ** (np.arange(len(slopes)) / 10), 'slope': slopes})


def bump(n, centre, width, height):
    return height * np.exp(-0.5 * ((np.arange(n) - centre) / width) ** 2)


def test_a_planted_shoulder_is_reliable_and_small_wiggles_beside_it_are_not():
    rng = np.random.default_rng(3)
    n = 50
    slope = -1.2 + bump(n, 30, 2.5, 0.5) + np.where(np.arange(n) % 2, 0.004, -0.004) * rng.random(n)
    frame = curve(slope)
    found = module.local_maxima(frame, frame.distance_bp.min(), frame.distance_bp.max(), 3.0)
    big = found.loc[found.prominence.idxmax()]
    assert bool(big.reliable) and bool(big.selected) and big.reliable_rank == 1
    assert abs(np.log10(big.peak_bp / frame.distance_bp.iloc[30])) < 0.05
    small = found.loc[~found.reliable]
    assert len(small) >= 1 and not small.selected.any() and small.reliable_rank.isna().all()
    assert (found.noise == found.noise.iloc[0]).all() and found.noise.iloc[0] > 0           # one noise number per sample
    assert np.allclose(found.prominence_over_noise, found.prominence / found.noise) and (found.reliable == (found.prominence_over_noise >= 3.0)).all()


def test_a_curve_with_scatter_and_no_feature_has_no_reliable_maximum():
    """A level slope with only scatter, here two incommensurate tones of one size (a fixed stand-in for noise, so the test does not
    depend on a seed): every wiggle stands about one scatter step above its valleys, which is what the first differences measure,
    so none reaches three times the noise. Independent white noise is not decided by this rule: by chance its largest wiggles
    do reach three times the median first difference (about 9 curves of 10 of 40 bins have one), so the rule separates a
    feature from scatter of this kind, not from any noise; the factor is a parameter (reliability_factor) for that reason."""
    k = np.arange(40)
    frame = curve(-0.8 + 0.01 * np.sin(2 * np.pi * k / 2.7) + 0.01 * np.sin(2 * np.pi * k / 4.1 + 1))
    found = module.local_maxima(frame, frame.distance_bp.min(), frame.distance_bp.max(), 3.0)
    assert len(found) >= 10 and not found.reliable.any() and found.reliable_rank.isna().all()


def test_the_reliability_factor_moves_only_the_flag_and_a_curve_with_no_interior_maximum_has_no_rows():
    slope = -1.2 + bump(40, 20, 2.0, 0.3) + np.where(np.arange(40) % 2, 0.01, -0.01)
    frame = curve(slope)
    lo, hi = frame.distance_bp.min(), frame.distance_bp.max()
    strict, loose = module.local_maxima(frame, lo, hi, 50.0), module.local_maxima(frame, lo, hi, 0.5)
    assert not strict.reliable.any() and loose.reliable.sum() >= strict.reliable.sum()
    pd.testing.assert_frame_equal(strict.drop(columns=['reliable', 'reliable_rank']), loose.drop(columns=['reliable', 'reliable_rank']))
    falling = curve(-np.arange(20) / 20)
    assert module.local_maxima(falling, 1e5, 1e8, 3.0).empty


def matrix_of(tmp_path, shoulder):
    """One balanced chromosome whose P(s) is a power law, with (shoulder) a bump of contacts near 1 Mb as loops make."""
    bins = pd.DataFrame({'chrom': 'chrA', 'start': np.arange(N) * BIN, 'end': (np.arange(N) + 1) * BIN})
    ii, jj = np.triu_indices(N)
    d = (jj - ii) * BIN + BIN / 2
    ps = (d / 1e5) ** -1.1
    if shoulder:
        ps = ps * (1 + 1.5 * np.exp(-0.5 * (np.log10(d / 1e6) / 0.15) ** 2))
    path = tmp_path / 's1.cool'
    cooler.create_cooler(str(path), bins, pd.DataFrame({'bin1_id': ii, 'bin2_id': jj, 'count': np.round(ps * 1e6)}))
    with cooler.Cooler(str(path)).open('r+') as h:
        h['bins'].create_dataset('weight', data=np.ones(N))
        h['bins/weight'].attrs['ignore_diags'] = 2
    return StepInput('s1', 'matrix', path, None, {'sample': 's1', 'condition': 'C'})


def run(tmp_path, shoulder):
    ctx = StepContext(tmp_path / 'out', tmp_path, 1, {}, 'test')
    ctx.staging.mkdir(parents=True)
    params = dict(chroms=[], weight='weight', bins_per_decade=10, ignore_diags=2, derivative_smoothing_sigma=1.3, distance_range=None,
                  peak_range=None, peak_mode='local', normalize_at_bp=None)
    result = module.run(ctx, {'matrix': [matrix_of(tmp_path, shoulder)]}, params)
    return {name: common.read_table(path)[0] for name, path in result.files.items()}


def test_the_operator_delivers_the_maxima_beside_a_selected_peak_it_does_not_move(tmp_path):
    out = run(tmp_path / 'shoulder', True)
    maxima, peaks = out['maxima'], out['peaks']
    assert list(maxima.columns) == ['sample', 'condition', *module.MAXIMA_COLUMNS]
    selected = maxima.loc[maxima.selected]
    assert len(selected) == 1 and selected.peak_bp.iloc[0] == pytest.approx(peaks.peak_bp.iloc[0])        # the peaks table is as it was
    assert selected.peak_slope.iloc[0] == pytest.approx(peaks.peak_slope.iloc[0])
    assert bool(selected.reliable.iloc[0]) and 5e5 < selected.peak_bp.iloc[0] < 2e6
    plain = run(tmp_path / 'plain', False)['maxima']
    assert not plain.reliable.any()                                                   # a power law has no feature to be reliable


# ---- 4b DECAY: the selected peak goes through the reliability (Q05 c, L08) ----------------------------------------------------

DM = operator_module('derivative_maxima')
# A slope curve with two interior maxima, by hand. y = [0, .1, 0, -.5, -.6, -.2, -.7, -.8, -.9]:
#   first differences  [.1, -.1, -.5, -.1, .4, -.5, -.1, -.1]; their median is -.1; the absolute deviations are
#   [.2, 0, .4, 0, .5, .4, 0, 0] with median (0 + .2) / 2 = .1: the noise of the slope is .1, so 3 x noise = .3.
#   index 1 (value .1): nothing higher anywhere, so its bases are the left end (0) and the right minimum (-.9); the higher base is 0
#     and its prominence is .1 - 0 = .1: below .3, NOT reliable, and it is the HIGHEST maximum;
#   index 5 (value -.2): the higher point is index 1; the valley between is -.6 on the left and -.9 to the right end; the higher
#     base is -.6, so its prominence is -.2 - (-.6) = .4: above .3, reliable, and the second highest.
HAND = np.array([0.0, 0.1, 0.0, -0.5, -0.6, -0.2, -0.7, -0.8, -0.9])
HAND_X = 1e5 * 10 ** (np.arange(len(HAND)) / 10)


def hand_table(**kw):
    return DM.maxima_table(HAND_X, HAND, lambda k: (HAND_X[k], HAND[k]), **kw)


def test_the_hand_computed_prominences_and_noise():
    table = hand_table()
    assert list(table.observed_bp.round()) == [round(HAND_X[1]), round(HAND_X[5])]
    assert DM.noise_of(HAND) == pytest.approx(0.1)
    assert np.allclose(table.prominence, [0.1, 0.4]) and np.allclose(table.noise, 0.1)
    assert list(table.reliable) == [False, True] and list(table.reliable_rank.astype('float')) [1] == 1


def test_the_highest_maximum_is_selected_only_when_asked_and_the_reliable_one_otherwise():
    assert list(hand_table(select='highest').selected) == [True, False]                  # the rule before 4b DECAY
    assert list(hand_table(select='reliable').selected) == [False, True]                 # Q05: the reliable maximum is the headline
    assert list(hand_table().selected) == [True, False]                                  # a caller that says nothing keeps its old rule
    assert list(hand_table(select='reliable_only').selected) == [False, True]


def test_when_no_maximum_is_reliable_the_highest_is_selected_and_says_so_or_nothing_is_selected():
    strict = hand_table(select='reliable', factor=5.0)                                  # 5 x .1 = .5 > .4 > .1: none reliable
    assert not strict.reliable.any() and list(strict.selected) == [True, False]          # the highest, written with reliable False
    none = hand_table(select='reliable_only', factor=5.0)
    assert not none.selected.any()


def test_the_operator_headline_is_the_reliable_maximum_and_peak_selection_highest_restores_the_old_one():
    frame = pd.DataFrame({'distance_bp': HAND_X, 'slope': HAND})
    lo, hi = HAND_X[0], HAND_X[-1]
    bp, _, n, why = module.local_maximum(frame, lo, hi)
    assert why == '' and n == 9 and abs(np.log10(bp / HAND_X[5])) < 0.05                 # the reliable shoulder at index 5
    old, *_ = module.local_maximum(frame, lo, hi, select='highest')
    assert abs(np.log10(old / HAND_X[1])) < 0.05                                         # the earlier headline, the unreliable bump
    none, _, _, _ = module.local_maximum(frame, lo, hi, factor=5.0)
    assert abs(np.log10(none / HAND_X[1])) < 0.05                                        # none reliable: the highest, flagged in the table
    found = module.local_maxima(frame, lo, hi, 5.0)
    assert found.selected.sum() == 1 and not found.loc[found.selected, 'reliable'].iloc[0]


def test_peaks_tsv_says_how_reliable_the_selected_peak_is_and_by_which_rule(tmp_path):
    out = run(tmp_path / 'shoulder', True)
    peaks, maxima = out['peaks'].iloc[0], out['maxima']
    chosen = maxima.loc[maxima.selected].iloc[0]
    assert peaks.selected_reliability == 'reliable' and bool(peaks.reliable) and peaks.selected_by == 'the highest reliable local maximum'
    assert peaks.prominence == pytest.approx(chosen.prominence) and peaks.prominence_over_noise == pytest.approx(chosen.prominence_over_noise)
    assert peaks.peak_bp == pytest.approx(chosen.peak_bp)


def run_with(tmp_path, shoulder, **extra):
    ctx = StepContext(tmp_path / 'out', tmp_path, 1, {}, 'test')
    ctx.staging.mkdir(parents=True)
    params = dict(chroms=[], weight='weight', bins_per_decade=10, ignore_diags=2, derivative_smoothing_sigma=1.3, distance_range=None,
                  peak_range=None, peak_mode='local', normalize_at_bp=None)
    params.update(extra)
    result = module.run(ctx, {'matrix': [matrix_of(tmp_path, shoulder)]}, params)
    return {name: common.read_table(path)[0] for name, path in result.files.items()}


def test_an_unreliable_headline_is_written_not_reliable_and_never_dropped(tmp_path):
    out = run_with(tmp_path / 'strict', True, reliability_factor=1e6)                   # nothing can be reliable
    peaks, maxima = out['peaks'].iloc[0], out['maxima']
    assert not maxima.reliable.any() and maxima.selected.sum() == 1
    assert peaks.selected_reliability == 'not_reliable' and not bool(peaks.reliable)
    assert peaks.selected_by == 'the highest local maximum: none is reliable' and np.isfinite(peaks.peak_bp)
    old = run_with(tmp_path / 'old', True, peak_selection='highest')['peaks'].iloc[0]
    assert old.selected_by == 'the highest local maximum (peak_selection highest)' and old.peak_bp == pytest.approx(peaks.peak_bp)
    plain = run_with(tmp_path / 'plain', False)
    assert plain['peaks'].iloc[0].selected_reliability in ('reliable', 'not_reliable', 'no_peak')
    with pytest.raises(ValueError, match='peak_selection'):
        run_with(tmp_path / 'bad', True, peak_selection='nearest')


def test_the_global_mode_keeps_its_literal_rule_and_an_end_of_the_window_is_not_a_reliable_maximum(tmp_path):
    out = run_with(tmp_path / 'g', True, peak_mode='global', peak_range=[1e5, 3e5])        # the slope falls through this window
    peaks, maxima = out['peaks'].iloc[0], out['maxima']
    assert peaks.selected_by == 'the highest local maximum (peak_mode global)' and np.isfinite(peaks.peak_bp)
    assert not maxima.selected.any()                                                       # the reported bin is an end, no interior maximum
    assert peaks.selected_reliability == 'not_reliable' and not bool(peaks.reliable)
    assert peaks.min_n == 1
