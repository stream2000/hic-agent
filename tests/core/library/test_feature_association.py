"""C-LIB-1 feature_association: correlations of two per-object quantities against scipy: point values and p, joins,
strata, residuals with partial degrees of freedom, bootstrap by seed, and why a number is not given."""
import numpy as np
import pandas as pd
import pytest
from scipy import stats

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module


def objects(n=60, seed=1):
    rng = np.random.default_rng(seed)
    level = rng.normal(size=n)
    frame = pd.DataFrame({'feature_id': [f'o{i}' for i in range(n)], 'level': level,
                          'klass': np.where(level > 0.5, 'high', np.where(level < -0.5, 'low', 'mid')),
                          'change': -0.8 * level + rng.normal(scale=0.5, size=n)})
    frame.loc[3, 'change'] = frame.loc[5, 'change']   # a tie
    return frame


PARAMS = dict(x_column='level', y_column='change', x_name='', y_name='', keys=['feature_id'], by=[],
              reference_condition=None, strata=None, strata_sign=False, residual_strata=None,
              residual_covariate=None, bootstrap_reps=200, bootstrap_seed=714, interval_tail=0.025, result_key='test')


def run(tmp_path, x, y=None, **params):
    tmp_path.mkdir(parents=True, exist_ok=True)
    x.to_parquet(tmp_path / 'x.parquet')
    other = tmp_path / 'x.parquet'
    if y is not None:
        y.to_parquet(tmp_path / 'y.parquet')
        other = tmp_path / 'y.parquet'
    ctx = StepContext(tmp_path / 'staging', tmp_path, 1, {}, 'test')
    out = operator_module('feature_association').run(ctx, {'x': [StepInput('met-x', 'metric_table', tmp_path / 'x.parquet', None, {})],
                                                          'y': [StepInput('met-y', 'metric_table', other, None, {})]}, dict(PARAMS, **params))
    run.stats = out.stats
    return pd.read_parquet(out.files['associations'])


def test_correlations_and_p_values_equal_scipy_across_joins_and_strata(tmp_path):
    frame = objects()
    frame.loc[[0, 7], 'change'] = np.nan
    got = run(tmp_path / 'point', frame).iloc[0]
    ok = frame.dropna(subset=['change'])
    np.testing.assert_allclose([got.spearman, got.pearson], [stats.spearmanr(ok.level, ok.change)[0], stats.pearsonr(ok.level, ok.change)[0]], atol=1e-12)
    np.testing.assert_allclose([got.spearman_p, got.pearson_p], [stats.spearmanr(ok.level, ok.change)[1], stats.pearsonr(ok.level, ok.change)[1]], rtol=1e-9, atol=1e-300)
    assert (got.n, got.n_missing, got.scope) == (58, 2, 'all') and got.spearman_low < got.spearman < got.spearman_high
    # two tables join on key and condition; the reference condition is left out; objects missing on one side are counted
    base = objects(40)
    x = pd.concat([base.assign(condition='Ref'), base.assign(condition='T', change=base.change * 2)])
    y = x[['feature_id', 'condition']].assign(other=np.r_[np.zeros(40), base.level * 3 + 1])
    y = y[~((y.condition == 'T') & y.feature_id.isin(['o1', 'o2']))]
    joined = run(tmp_path / 'join', x, y, x_column='change', y_column='other', by=['condition'], reference_condition='Ref').iloc[0]
    t = x[x.condition.eq('T')].merge(y, on=['feature_id', 'condition'])
    assert (joined.condition, joined.n, joined.n_missing) == ('T', len(t), 2)
    np.testing.assert_allclose(joined.spearman, stats.spearmanr(t.change, t.other)[0], atol=1e-12)
    # strata by sign and by value are each their own correlation
    big = objects(80)
    by_sign = run(tmp_path / 'sign', big, strata='level', strata_sign=True).set_index('stratum')
    for label, part in (('level > 0', big[big.level > 0]), ('level < 0', big[big.level < 0])):
        assert by_sign.loc[label, 'n'] == len(part)
        np.testing.assert_allclose(by_sign.loc[label, ['spearman', 'pearson']].astype(float),
                                   [stats.spearmanr(part.level, part.change)[0], stats.pearsonr(part.level, part.change)[0]], atol=1e-12)
    mid = big[big.klass.eq('mid')]
    np.testing.assert_allclose(run(tmp_path / 'value', big, strata='klass').set_index('stratum').loc['mid', 'spearman'],
                               stats.spearmanr(mid.level, mid.change)[0], atol=1e-12)


def test_residual_correlations_are_those_of_hand_residuals_with_partial_degrees_of_freedom(tmp_path):
    frame = objects(70)
    frame['size'] = np.arange(70) * 0.1 + frame.change * 0.3
    got = run(tmp_path, frame, residual_strata='klass', residual_covariate='size').set_index('scope')
    rx = frame.level - frame.groupby('klass')['level'].transform('mean')
    ry = frame.change - frame.groupby('klass')['change'].transform('mean')
    row = got.loc['residual_strata']
    assert (row.stratum, row.n, row.n_controls) == ('klass', 70, 2)
    np.testing.assert_allclose([row.spearman, row.pearson], [stats.spearmanr(rx, ry)[0], stats.pearsonr(rx, ry)[0]], atol=1e-12)
    t = row.pearson * np.sqrt((70 - 2 - 2) / (1 - row.pearson ** 2))
    np.testing.assert_allclose(row.pearson_p, 2 * stats.t.sf(abs(t), 70 - 4), rtol=1e-9)
    line = lambda a: a - np.polyval(np.polyfit(frame['size'], a, 1), frame['size'])
    cov = got.loc['residual_covariate']
    assert (cov.stratum, cov.n_controls) == ('size', 1)
    np.testing.assert_allclose([cov.pearson, cov.spearman], [stats.pearsonr(line(frame.level), line(frame.change))[0],
                                                             stats.spearmanr(line(frame.level), line(frame.change))[0]], atol=1e-10)


def test_bootstrap_interval_is_reproducible_by_seed_and_a_degenerate_input_says_why(tmp_path):
    frame = objects()
    a = run(tmp_path / 'a', frame, strata='klass', residual_strata='klass')
    pd.testing.assert_frame_equal(a, run(tmp_path / 'b', frame, strata='klass', residual_strata='klass'))
    c = run(tmp_path / 'c', frame, strata='klass', residual_strata='klass', bootstrap_seed=1)
    cols = ['spearman_low', 'spearman_high', 'pearson_low', 'pearson_high']
    assert not np.allclose(a[cols].to_numpy(float), c[cols].to_numpy(float))
    np.testing.assert_array_equal(a.spearman.to_numpy(), c.spearman.to_numpy())   # the seed moves only the interval
    off = run(tmp_path / 'off', frame, bootstrap_reps=0).iloc[0]
    assert np.isnan(off.spearman_low) and off.bootstrap_valid == 0 and np.isfinite(off.spearman)
    idx = np.random.default_rng(714).integers(0, len(frame), size=(200, len(frame)))      # percentile interval of resampled objects
    rho = [stats.spearmanr(frame.level.to_numpy()[i], frame.change.to_numpy()[i])[0] for i in idx]
    np.testing.assert_allclose(a.iloc[0][['spearman_low', 'spearman_high']].astype(float), np.quantile(rho, [0.025, 0.975]), atol=1e-12)
    # a constant column or too few objects give no number and say why
    flat = pd.DataFrame({'feature_id': list('abcdef'), 'level': [1, 2, 3, 4, 5, 6.], 'change': [1.0] * 6, 'klass': ['p', 'p', 'q', 'q', 'q', 'r']})
    got = run(tmp_path / 'flat', flat).iloc[0]
    assert np.isnan(got.spearman) and 'constant' in got.not_evaluable
    few = run(tmp_path / 'few', flat.assign(change=[3, 1, 2, 5, 4, 6.]), strata='klass').set_index('stratum')
    assert np.isnan(few.loc['p', 'spearman']) and 'too few objects (2)' in few.loc['p', 'not_evaluable'] and np.isfinite(few.loc['q', 'spearman'])


def test_quantile_contrast_counts_ties_and_dispatches_the_response_test():
    contrast = operator_module('feature_association').quantile_contrast
    frame = pd.DataFrame({'_x': [0, 1, 2, 2, 3, 4, 5, 6, 6, 8, 9, np.nan],
                          '_y': [0, 1, 0, 1, 0, 0, 1, 1, 0, 1, 1, 13]})
    params = dict(PARAMS, quantile_contrast_cut=0.2)
    binary = contrast(frame, [], params).iloc[0]
    odds, p = stats.fisher_exact([[2, 0], [1, 1]], alternative='two-sided')
    assert (binary.n_top, binary.n_bottom, binary.n_middle, binary.n_missing) == (2, 2, 7, 1)
    assert (binary.fraction_top, binary.fraction_bottom, binary.odds_ratio, binary.p) == (1, 0.5, odds, p)
    numeric = contrast(frame.assign(_y=np.arange(len(frame)) * 1.5), [], params).iloc[0]
    u, p = stats.mannwhitneyu([13.5, 15], [0, 1.5], alternative='two-sided')
    assert (numeric.U, numeric.auc, numeric.p, numeric.mean_top, numeric.median_bottom) == (u, u/4, p, 14.25, 0.75)


def test_coordinate_join_aligns_chromosome_names_and_refuses_disjoint_bins(tmp_path):
    starts = np.arange(4) * 100
    x = pd.DataFrame({'chrom': 'chr1', 'start': starts, 'end': starts + 100, 'level': [1., 2., 3., 4.]})
    y = x.iloc[:3].drop(columns='level').assign(chrom='1', change=[9., 5., 2.])
    row = run(tmp_path / 'partial', x, y, keys=['chrom', 'start', 'end']).iloc[0]
    assert row.n == 3 and row.n_missing == 1 and row.spearman == -1
    assert run.stats['fraction_covered'] == .75
    with pytest.raises(ValueError, match=r'chr1.*1'):
        run(tmp_path / 'disjoint', x, y.assign(start=y.start + 500, end=y.end + 500),
            keys=['chrom', 'start', 'end'])
