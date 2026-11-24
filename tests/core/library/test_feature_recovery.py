"""4b E3 feature_recovery (Rao 2017 recovery): the recovery fraction, the score and the tails against a hand computation on a
synthetic table, depth scaling of counts and not of ratios, the features that cannot be ranked, the group medians and the
selection statistic named, the group set a spatial null can move, and the refusals."""
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepInput
from tests.helpers.library import context, defaults, operator_module, shipped

CONDS = {'ctrl': ['c1', 'c2'], 'aux': ['a1', 'a2'], 'w40': ['w40a', 'w40b'], 'w60': ['w60a', 'w60b']}
SIZES = {'chr1': 8_000_000}


def table(n=40, seed=3, metric='intra_domain_oe'):
    """Features f0..f(n-1): baseline 2, depleted 1 (loss 1), recovery at 40 and 60 min planted per feature; two samples per
    condition whose readings average to the planted value."""
    rng = np.random.default_rng(seed)
    r40 = rng.uniform(0.0, 0.6, n)
    r60 = np.clip(r40 + rng.uniform(0.0, 0.4, n), 0, 1.2)
    truth = pd.DataFrame({'feature_id': [f'f{i}' for i in range(n)], 'ctrl': 2.0, 'aux': 1.0,
                          'w40': 1.0 + r40, 'w60': 1.0 + r60, 'r40': r40, 'r60': r60})
    rows = []
    for cond, samples in CONDS.items():
        for k, s in enumerate(samples):
            wiggle = (-1) ** k * 0.05
            rows.append(pd.DataFrame({'feature_id': truth.feature_id, 'sample': s, 'condition': cond, 'metric': metric,
                                      'value': truth[cond] + wiggle, 'n_valid': 10, 'n_total': 10}))
    return pd.concat(rows, ignore_index=True), truth


def anchors(n=40):
    start = np.arange(n) * 100_000
    return pd.DataFrame({'feature_id': [f'f{i}' for i in range(n)], 'sample': 'c1', 'chrom1': 'chr1', 'start1': start,
                         'end1': start + 80_000})


def run(tmp_path, values, matrices=None, with_anchors=True, **changes):
    tmp_path.mkdir(parents=True, exist_ok=True)
    values.to_parquet(tmp_path / 'values.parquet')
    if with_anchors:
        anchors(values.feature_id.nunique()).to_parquet(tmp_path / 'anchors.parquet')
    ctx = context(tmp_path, 'rec', references={'synth1': {'chromsizes_lengths': SIZES}})
    base = dict(reference_condition='ctrl', treated_condition='aux', recovery_conditions=['w40', 'w60'])
    inputs = {'values': [StepInput('fvl-1', 'feature_values', tmp_path / 'values.parquet', None,
                                   {'reference': {'assembly': 'synth1', 'chroms': [[c, n] for c, n in SIZES.items()]}})],
              'matrices': matrices or []}
    out = operator_module('feature_recovery').run(ctx, inputs, defaults(shipped(), 'feature_recovery', **{**base, **changes}))
    return {name: pd.read_parquet(path) for name, path in out.files.items()}, out


def test_recovery_score_and_tails_match_a_hand_computation(tmp_path):
    values, truth = table()
    got, _ = run(tmp_path, values)
    scores = got['scores'].set_index('feature_id')
    score = (truth.r40 - truth.r40.median()) + (truth.r60 - truth.r60.median())
    np.testing.assert_allclose(scores.loc[truth.feature_id, 'score'].to_numpy(), score.to_numpy(), atol=1e-12)
    low, high = np.quantile(score, [0.05, 0.95])
    expect = np.where(score > high, 'fast', np.where(score < low, 'slow', 'middle'))
    assert (scores.loc[truth.feature_id, 'group'].to_numpy() == expect).all()
    recovery = got['recovery'].query("condition == 'w40'").set_index('feature_id').loc[truth.feature_id]
    np.testing.assert_allclose(recovery.recovery.to_numpy(), truth.r40.to_numpy(), atol=1e-12)
    groups = got['groups'].set_index('group')
    assert groups.loc['fast', 'n'] == (expect == 'fast').sum() and groups.loc['slow', 'n'] == (expect == 'slow').sum()
    assert groups.loc['all', 'n'] == 40 and groups.loc['fast', 'tail_fraction'] == 0.05
    np.testing.assert_allclose([groups.loc['fast', 'score_low'], groups.loc['fast', 'score_high']], [low, high])


def test_the_group_medians_and_the_selecting_statistic_are_written(tmp_path):
    values, truth = table()
    got, _ = run(tmp_path, values, rank_conditions=['w60'], tail_fraction=0.1)
    groups = got['groups'].set_index('group')
    score = truth.r60 - truth.r60.median()
    fast = truth[score > np.quantile(score, 0.9)]
    medians = got['medians'].query("group == 'fast'")
    one = lambda **kw: medians.query(' and '.join(f"{k} == {v!r}" for k, v in kw.items())).iloc[0]['median']
    assert one(quantity='baseline') == pytest.approx(2.0) and one(quantity='depleted') == pytest.approx(1.0)
    assert one(quantity='loss') == pytest.approx(1.0)
    assert one(quantity='recovery', condition='w60') == pytest.approx(fast.r60.median())
    assert one(quantity='recovery', condition='w40') == pytest.approx(fast.r40.median())
    text = groups.loc['fast', 'selected_by']
    for word in ('score', 'w60', 'median', '0.9 quantile', 'intra_domain_oe'):
        assert word in text
    assert 'w40' not in groups.loc['fast', 'rank_conditions']


def test_features_with_no_loss_or_a_missing_reading_are_counted_and_not_ranked(tmp_path):
    values, truth = table()
    values.loc[values.feature_id.eq('f0') & values.condition.eq('aux'), 'value'] = 2.0     # no loss
    values = values[~(values.feature_id.eq('f1') & values.condition.eq('w40'))]               # a missing reading
    got, _ = run(tmp_path, values)
    scores = got['scores'].set_index('feature_id')
    assert scores.loc['f0', 'group'] == '' and 'no loss' in scores.loc['f0', 'not_evaluable']
    assert scores.loc['f1', 'group'] == '' and 'missing' in scores.loc['f1', 'not_evaluable']
    groups = got['groups'].set_index('group')
    assert (groups.loc['all', 'n'], groups.loc['all', 'n_no_loss'], groups.loc['all', 'n_missing']) == (38, 1, 1)


def make_matrix(tmp_path, name, total):
    from tests.helpers.library import matrix_input, write_cooler
    write_cooler(tmp_path / f'{name}.cool', {'chr1': 4}, lambda i, j, bins: np.where(i == j, total / 4, 0.0), internal=False)
    return matrix_input(tmp_path / f'{name}.cool', sample=name, condition=None, internal=False)


def test_counts_are_scaled_to_the_shallowest_sample_and_ratios_are_not(tmp_path):
    n = 30
    truth_c = {'ctrl': 1000.0, 'aux': 400.0, 'w40': 700.0, 'w60': 900.0}
    rows = [pd.DataFrame({'feature_id': [f'f{i}' for i in range(n)], 'sample': s, 'condition': c, 'metric': 'contacts',
                          'value': truth_c[c] * depth * (1 + 0.01 * np.arange(n)), 'n_valid': 1, 'n_total': 1})
            for (c, s), depth in zip([('ctrl', 'c1'), ('aux', 'a1'), ('w40', 'w40a'), ('w60', 'w60a')], [4, 4, 1, 2])]
    values = pd.concat(rows, ignore_index=True)
    totals = {'c1': 4000, 'a1': 4000, 'w40a': 1000, 'w60a': 2000}
    matrices = [make_matrix(tmp_path, s, t) for s, t in totals.items()]
    conds = dict(recovery_conditions=['w40', 'w60'])
    scaled, out = run(tmp_path / 'counts', values, matrices, value_kind='counts', **conds)
    # every sample is put on the depth of the shallowest (1000 contacts): the recovery is that of the underlying counts
    rec = scaled['recovery'].query("condition == 'w40'")
    np.testing.assert_allclose(rec.recovery, (700 - 400) / (1000 - 400), atol=1e-9)
    assert scaled['depth'].depth_ratio.iloc[0] == pytest.approx(4.0) and out.stats['depth_ratio'] == pytest.approx(4.0)
    assert set(scaled['depth'].scaled) == {True} and scaled['depth'].set_index('sample').loc['w40a', 'scale_factor'] == 1.0
    assert scaled['depth'].set_index('sample').loc['c1', 'scale_factor'] == pytest.approx(0.25)
    # the same numbers read as ratios are not scaled: the depth ratio is still reported
    plain, _ = run(tmp_path / 'ratio', values, matrices, **conds)
    raw = plain['recovery'].query("condition == 'w40'")
    np.testing.assert_allclose(raw.recovery, (700 - 1600) / (4000 - 1600) * np.ones(n), atol=1e-9)
    assert plain['depth'].depth_ratio.iloc[0] == pytest.approx(4.0) and not plain['depth'].scaled.any()
    # counts with the default scaling and no matrix is a refusal, not a silent skip
    with pytest.raises(ValueError, match='contact total'):
        run(tmp_path / 'nomatrix', values, None, value_kind='counts', **conds)
    run(tmp_path / 'none', values, None, value_kind='counts', depth_scaling='none', **conds)


def test_the_group_set_carries_the_intervals_of_the_groups_for_a_null(tmp_path):
    values, _ = table()
    got, out = run(tmp_path, values)
    gset = got['groups_set']
    assert set(gset.group) == {'fast', 'slow', 'middle'} and len(gset) == 40
    row = gset.set_index('feature_id').loc['f3']
    assert (row.chrom, row.start, row.end) == ('chr1', 300_000, 380_000)
    assert out.facts['groups_set']['reference']['assembly'] == 'synth1'
    none, _ = run(tmp_path / 'nocoords', values, with_anchors=False)
    assert len(none['groups_set']) == 0 and none['scores'].chrom.isna().all()


def test_too_few_features_say_so_and_a_wrong_condition_is_refused(tmp_path):
    values, _ = table(n=2)
    got, _ = run(tmp_path / 'few', values)
    groups = got['groups'].set_index('group')
    assert '3 features needed' in groups.loc['fast', 'not_evaluable'] and groups.loc['fast', 'n'] == 0
    values, _ = table()
    with pytest.raises(ValueError, match='no reading'):
        run(tmp_path / 'cond', values, recovery_conditions=['w40', 'w90'])
    with pytest.raises(ValueError, match='rank_conditions'):
        run(tmp_path / 'rank', values, rank_conditions=['ctrl'])
    with pytest.raises(ValueError, match='tail_fraction'):
        run(tmp_path / 'tail', values, tail_fraction=0.6)
    two = pd.concat([values, values.assign(metric='other')])
    with pytest.raises(ValueError, match='metric'):
        run(tmp_path / 'metric', two)
    assert run(tmp_path / 'named', two, metric='other')[0]['groups'].set_index('group').loc['all', 'n'] == 40
