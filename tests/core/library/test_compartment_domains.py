"""C-LIB-1 compartment family, the fixed domains: reference classes, the integer >70% rule, signal and O/E per domain
(against hand computations), change against the reference members, and the readouts' distribution tests (scipy)."""
import cooler
import numpy as np
import pandas as pd
import pytest
from scipy import stats

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import context, operator_module, shipped

VIEW = [['chrTest', 0, 100, 'chrTest']]


def bins(values, starts=None, ends=None):
    n = len(values)
    return pd.DataFrame({'chrom': 'chrTest', 'start': starts if starts is not None else np.arange(n) * 10,
                         'end': ends if ends is not None else (np.arange(n) + 1) * 10, 'E1': values})


def test_reference_classes_are_quartiles_of_all_finite_e1_and_bins_without_e1_are_strong_b():
    classify = operator_module('compartment_reference_classes').classify
    frame = bins([-4, -2, -2, 0, 0, 2, 2, 4, np.nan, np.inf])
    result, cuts = classify(frame, VIEW)
    assert cuts.loc[0, ['q25', 'q50', 'q75']].tolist() == [-2, 0, 2]
    # no finite E1: StrongB by default (as the image's classifier), `unclassified` when asked
    assert result['class'].tolist() == ['StrongB', 'StrongB', 'StrongB', 'WeakB', 'WeakB', 'WeakA', 'WeakA', 'StrongA', 'StrongB', 'StrongB']
    strict, _ = classify(frame, VIEW, missing='unclassified')
    assert strict['class'].tolist()[-2:] == ['unclassified', 'unclassified']
    with pytest.raises(ValueError, match='missing_class'):
        classify(frame, VIEW, missing='A')
    # a shifted distribution: the classes follow the quantiles, not the sign
    assert classify(frame.assign(E1=frame.E1 + 10), VIEW)[0]['class'].tolist() == result['class'].tolist()


def test_a_domain_is_strong_or_weak_only_above_seventy_percent_in_integer_bases():
    annotate = operator_module('compartment_domain_annotation').annotate
    coverage = operator_module('compartment_domain_coverage').coverage

    def table(rows):   # (domain_bp, StrongA, WeakA, WeakB, StrongB) in bp
        frame = pd.DataFrame(rows, columns=['domain_bp', 'StrongA_bp', 'WeakA_bp', 'WeakB_bp', 'StrongB_bp'])
        for c in ('StrongA', 'WeakA', 'WeakB', 'StrongB'):
            frame[c + '_fraction'] = frame[c + '_bp'] / frame.domain_bp
        return frame
    # 5/60 + 37/60 is exactly 70% (in floats 0.7000000000000001 > 0.7): it must not qualify
    assert 5 / 60 + 37 / 60 > 0.7
    c = table([(60, 5, 37, 18, 0), (60, 5, 38, 17, 0), (20, 2, 4, 11, 3), (20, 0, 0, 1, 19)])
    assert annotate(c).annotation.tolist() == ['Perturbated', 'WeakA', 'Perturbated', 'StrongB']
    assert annotate(c, 0.69).annotation.tolist()[0] == 'WeakA'
    with pytest.raises(ValueError, match='integer base'):
        annotate(c.drop(columns=['StrongA_bp']))
    # the coverage of a domain by the classes of the bins it overlaps, in bases, duplicates counted once
    b = bins([1] * 6, [0, 0, 10, 30, 70, 90], [30, 30, 30, 70, 90, 95])
    b.loc[5, 'E1'] = np.nan
    b['class'] = ['StrongA', 'StrongA', 'StrongA', 'WeakA', 'WeakB', 'unclassified']
    domains = pd.DataFrame({'chrom': ['chrTest'] * 3, 'start': [0, 0, 70], 'end': [100, 100, 110]})
    cov = coverage(domains, b, VIEW)
    a = annotate(cov)
    assert len(a) == 2                                                    # the duplicate domain is one
    assert a.loc[0, ['StrongA_fraction', 'WeakA_fraction', 'WeakB_fraction']].tolist() == [0.3, 0.4, 0.2]   # 30 + 40 = exactly 70%
    assert a.loc[0, 'annotation'] == 'ambiguous' and a.loc[0, ['missing_pc1_bp', 'outside_reference_bp']].tolist() == [5, 5]
    assert a.loc[1, ['outside_reference_bp', 'contact_status']].tolist() == [15, 'outside_or_crosses_view']
    with pytest.raises(ValueError, match='conflicting'):
        coverage(domains, b.assign(**{'class': ['StrongA', 'StrongA', 'StrongB', 'WeakA', 'WeakB', 'unclassified']}), VIEW)


def test_domain_signal_and_reference_e1_are_weighted_by_overlapped_bases():
    signal = operator_module('compartment_domain_signal').measure_signal
    coverage = operator_module('compartment_domain_coverage').coverage
    d = pd.DataFrame({'feature_id': ['a', 'b'], 'chrom': 'chrTest', 'start': [0, 100], 'end': [100, 130]})
    track = pd.DataFrame({'chrom': 'chrTest', 'start': [0, 0, 20, 60, 100], 'end': [20, 20, 60, 80, 130], 'value': [2, 2, 5, np.nan, 0]})
    result = signal(d, track)
    assert result.loc[0, 'value'] == 4                                    # (20 * 2 + 40 * 5) / 60: a duplicate does not double support
    assert result.loc[0, ['n_valid', 'covered_bp', 'missing_signal_bp', 'uncovered_bp']].tolist() == [60, 80, 20, 20]
    assert result.loc[1, 'value'] == 0 and result.loc[1, 'n_valid'] == 30
    with pytest.raises(ValueError, match='overlapping'):
        signal(d, track.assign(value=[2, 3, 5, np.nan, 0]))
    b = bins([1, 3, np.nan, -2])
    b['class'] = ['StrongA', 'StrongA', 'unclassified', 'StrongB']
    got = coverage(pd.DataFrame({'chrom': ['chrTest'], 'start': [5], 'end': [35]}), b, [['chrTest', 0, 40, 'chrTest']]).iloc[0]
    assert got.reference_e1_mean == pytest.approx((5 * 1 + 10 * 3 - 5 * 2) / 20) and got.reference_e1_bp == 20


def test_a_change_is_read_against_the_reference_members_of_that_domain_only():
    changes_module, readouts = operator_module('compartment_domain_changes'), operator_module('compartment_domain_readouts')
    a = pd.DataFrame({'feature_id': ['a', 'b'], 'annotation': ['StrongA', 'WeakB'], 'reference_e1_mean': [0.8, -0.1],
                      'chrom': 'chrTest', 'start': [0, 10], 'end': [10, 20]})
    samples = pd.DataFrame({'sample': ['r1', 'r2', 't1', 't2'], 'condition': ['Before', 'Before', 'After', 'After']})
    values = pd.DataFrame({'feature_id': ['a', 'b'] * 4, 'sample': np.repeat(samples['sample'], 2),
                           'value': [2, 1, 4, np.nan, 5, 1, 7, 1], 'n_valid': 1, 'n_total': 1, 'metric': 'contact'})
    grid = changes_module.changes(a, values, samples, 'Before')
    got = changes_module.per_condition(grid, samples, 'Before').set_index(['feature_id', 'condition'])
    after = got.loc[('a', 'After')]
    assert after[['annotation', 'reference_e1_mean', 'n', 'value', 'reference_value', 'difference', 'log2_ratio']].tolist() == [
        'StrongA', 0.8, 2, 6, 3, 3, 1]
    assert after[['member_min', 'member_max', 'reference_min', 'reference_max', 'reference_range_width', 'effect_over_range']].tolist() == [5, 7, 2, 4, 2, 1.5]
    assert after.reference_range_position == 'above' and got.loc[('a', 'Before'), 'reference_range_position'] == 'within'
    missing = got.loc[('b', 'After')]                                    # a reference member missing at b: no range, no position
    assert missing.value == 1 and np.isnan(missing.difference) and missing.reference_range_reason == 'missing_reference_range'
    # readouts use the domains every sample measured (a domain missing in one sample leaves all of them)
    one = pd.DataFrame({'feature_id': ['a', 'b'], 'annotation': 'StrongA', 'chrom': 'chrTest', 'start': [0, 10], 'end': [10, 20]})
    v = pd.DataFrame({'feature_id': ['a', 'b'] * 3, 'sample': np.repeat(['chip-a', 'chip-b', 'chip-c'], 2), 'value': [2, 10, 4, 20, 6, np.nan],
                      'n_valid': 1, 'n_total': 1, 'metric': 'signal'})
    s3 = pd.DataFrame({'sample': ['chip-a', 'chip-b', 'chip-c'], 'condition': ['Before', 'Before', 'After']})
    summary = readouts.summarise(changes_module.changes(one, v, s3, 'Before')).query("annotation == 'StrongA'")
    assert summary.value.tolist() == [2, 4, 6] and summary.n_common.tolist() == [1, 1, 1]
    # a pooled map among the members would change the fixed reference: refused; no baseline keeps the measurements
    pool = pd.DataFrame([dict(sample='pool', condition='R', members=['r1', 'r2'], source_samples=[], pooled=True)])
    plain = pd.DataFrame({'sample': ['r1', 'r2', 'x'], 'condition': ['R', 'R', 'Q'], 'members': [[], [], []], 'source_samples': [[], [], []], 'pooled': False})
    vals = pd.DataFrame({'feature_id': 'a', 'sample': plain['sample'], 'value': [1., 3., 5.], 'n_valid': 1, 'n_total': 1, 'metric': 'contact'})
    atomic = changes_module.changes(one.iloc[:1], vals, plain, 'R')
    assert atomic.loc[atomic['sample'].eq('x'), ['reference_value', 'difference']].values.tolist() == [[2., 3.]]
    with pytest.raises(ValueError, match='exclude_samples'):
        changes_module.changes(one.iloc[:1], pd.concat([vals, vals.iloc[:1].assign(sample='pool', value=3.)]), pd.concat([plain, pool]), 'R')
    bare = changes_module.changes(one, pd.DataFrame({'feature_id': ['a', 'b'] * 2, 'sample': np.repeat(['x', 'y'], 2), 'value': [1., 2., 3., 4.],
                                                     'n_valid': 1, 'n_total': 1, 'metric': 'signal'}), pd.DataFrame({'sample': ['x', 'y'], 'condition': ['X', 'Y']}), '')
    assert sorted(bare.value) == [1, 2, 3, 4] and bare.difference.isna().all()


def test_domain_distribution_and_adjacent_class_tests_are_scipy_on_each_samples_finite_domains():
    readouts = operator_module('compartment_domain_readouts')
    rng = np.random.default_rng(3)
    rows = [dict(sample=sample, condition=sample, annotation=label, feature_id=f'{label}{i}', value=v, metric='m')
            for sample, shift in (('s1', 0.0), ('s2', 1.0)) for k, label in enumerate(['StrongA', 'WeakA', 'WeakB', 'StrongB'])
            for i, v in enumerate(rng.normal(10 - 2 * k + shift, 1, 12))]
    grid = pd.DataFrame(rows)
    grid.loc[(grid['sample'] == 's2') & (grid.feature_id == 'StrongA0'), 'value'] = np.nan
    row = readouts.distribution(grid).query("sample == 's2' and annotation == 'StrongA'").iloc[0]
    x = grid[(grid['sample'] == 's2') & (grid.annotation == 'StrongA')].value.dropna()
    assert (row.n_domains, row.n) == (12, 11) and row['mean'] == pytest.approx(x.mean()) and row['median'] == pytest.approx(x.median())
    tests = readouts.adjacent_tests(grid)
    assert set(zip(tests.class_a, tests.class_b)) == {('StrongA', 'WeakA'), ('WeakA', 'WeakB'), ('WeakB', 'StrongB')}
    t = tests[(tests['sample'] == 's2') & (tests.class_a == 'StrongA')].iloc[0]
    u, p = stats.mannwhitneyu(x, grid[(grid['sample'] == 's2') & (grid.annotation == 'WeakA')].value)
    assert (t.U, t.p_value) == pytest.approx((u, p)) and (t.n_a, t.n_b) == (11, 12)
    assert readouts.adjacent_tests(grid, 'less').alternative.eq('less').all()
    assert readouts.adjacent_tests(grid[~grid.annotation.eq('StrongB')]).query("class_b == 'StrongB'").not_evaluable.ne('').all()


def test_domain_oe_is_the_mean_of_pixel_over_diagonal_expected(tmp_path):
    lib = shipped()
    n = 6
    count = np.arange(1, n * n + 1).reshape(n, n)
    count = np.triu(count) + np.triu(count, 1).T
    i, j = np.triu_indices(n)
    path = tmp_path / 'matrix.cool'
    cooler.create_cooler(str(path), bins([0] * n).drop(columns='E1').assign(weight=1.0), pd.DataFrame({'bin1_id': i, 'bin2_id': j, 'count': count[i, j]}))
    exp = pd.DataFrame({'region1': 'chrTest', 'region2': 'chrTest', 'dist': range(n), 'n_valid': [n - k for k in range(n)],
                        'balanced.avg': [np.diag(count, k).mean() for k in range(n)]})
    ctx = context(tmp_path, 'out')
    common = operator_module('_common')
    expected = common.write_table(ctx, 'expected.parquet', exp, {'view_regions': [['chrTest', 0, 60, 'chrTest']], 'weight_column': 'weight', 'ignore_diags': 1,
                                                                   'bin_size': 10, 'view': 'chrom', 'smoothed': False})
    domains = tmp_path / 'domains.parquet'
    pd.DataFrame({'chrom': ['chrTest'], 'start': [10], 'end': [50], 'region': ['chrTest']}).to_parquet(domains)
    out = lib.operators['measure_domains'].run(ctx, {
        'matrix': [StepInput('m', 'matrix', path, None, {'sample': 'one', 'condition': 'Renamed', 'replicate': 1})],
        'expected': [StepInput('e', 'expected_table', expected, None, {})],
        'domains': [StepInput('d', 'domain_set', domains, None, {})]}, {'window': None, 'result_key': 'test', 'depth_seed': None})
    by_hand = np.mean([count[x, y] / np.diag(count, y - x).mean() for x in range(1, 5) for y in range(x + 1, 5)])
    assert pd.read_parquet(out.files['values']).value.iloc[0] == pytest.approx(by_hand)
