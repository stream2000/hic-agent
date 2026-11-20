"""bin_signal (a bedGraph signal averaged onto Hi-C bins) against a per-base brute force, and class_comparison (two
classes on one value) against scipy: point values, uncovered bins and chromosomes, missing values, refusals."""
import numpy as np
import pandas as pd
import pytest
from scipy import stats

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module


def signal_files(where, frame, split=True):
    """A signal track as the importer stores it: coordinates, the value in annotations.parquet beside it."""
    where.mkdir(parents=True, exist_ok=True)
    if split:
        frame[['chrom', 'start', 'end']].to_parquet(where / 'coordinates.parquet')
        frame[['value']].to_parquet(where / 'annotations.parquet')
    else:
        frame.to_parquet(where / 'coordinates.parquet')
    return where / 'coordinates.parquet'


def bin_signal(tmp_path, bins, signals, signal_facts=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    bins.to_parquet(tmp_path / 'track.parquet')
    tracks = [StepInput('pc1-a', 'pc1_track', tmp_path / 'track.parquet', None,
                        {'sample': 'A', 'condition': 'Ctl', 'reference': {'assembly': 'asmA'}, 'binning': {'bin_size': 100}})]
    sigs = [StepInput(f'sig-{i}', 'signal_track', signal_files(tmp_path / f'sig{i}', frame, split=i % 2 == 0), None,
                      {'sample': name, 'condition': 'Ctl', 'assembly': 'asmA', 'coordinate_system': '0-based-half-open',
                       **(signal_facts or {})}) for i, (name, frame) in enumerate(signals)]
    out = operator_module('bin_signal').run(StepContext(tmp_path / 'staging', tmp_path, 1, {}, 'test'),
                                            {'tracks': tracks, 'signals': sigs}, {})
    return pd.read_parquet(out.files['bins'])


def brute(bins, signal):
    """The mean over covered bases, base by base."""
    rows = []
    for b in bins.itertuples():
        vals = []
        for s in signal[signal.chrom.eq(b.chrom)].itertuples():
            if np.isfinite(s.value):
                vals += [s.value] * max(0, min(b.end, s.end) - max(b.start, s.start))
        rows.append((np.mean(vals) if vals else np.nan, len(vals)))
    return np.array([r[0] for r in rows]), np.array([r[1] for r in rows])


def test_bin_means_equal_the_per_base_mean_and_uncovered_bins_have_no_value(tmp_path):
    bins = pd.DataFrame({'chrom': ['c1'] * 5 + ['c2'] * 2, 'start': [0, 100, 200, 300, 400, 0, 100],
                         'end': [100, 200, 300, 400, 500, 100, 200], 'E1': [.5, -.2, .1, np.nan, -.7, .3, .4]})
    signal = pd.DataFrame({'chrom': ['c1'] * 6 + ['c3'], 'start': [10, 60, 150, 260, 270, 440, 0],
                           'end': [50, 130, 160, 270, 330, 460, 100], 'value': [2., 4., 1., np.nan, 3., 0., 9.]})
    rng = np.random.default_rng(3)
    dense = pd.DataFrame({'chrom': 'c1', 'start': np.arange(0, 500, 7)}).assign(end=lambda f: (f.start + 7).clip(upper=500),
                                                                                value=rng.normal(size=72))
    got = bin_signal(tmp_path, bins, [('S1', signal), ('S2', dense)])
    for name, frame in (('S1', signal), ('S2', dense)):
        part = got[got.signal.eq(name)].reset_index(drop=True)
        value, covered = brute(bins, frame)
        np.testing.assert_allclose(part.value.to_numpy(float), value, rtol=1e-12, equal_nan=True)
        assert part.covered_bp.tolist() == covered.tolist()
        np.testing.assert_array_equal(part.e1.to_numpy(float), bins.E1.to_numpy(float))
    s1 = got[got.signal.eq('S1')].reset_index(drop=True)
    # bin 300-400 covered only by 300-330; a chromosome without signal (c2) and signal on a chromosome without bins (c3)
    assert s1.loc[3, 'covered_bp'] == 30 and s1.loc[5:, 'value'].isna().all() and (s1.loc[5:, 'covered_bp'] == 0).all()
    assert set(got.columns) >= {'sample', 'condition', 'signal_sample', 'signal_condition'} and set(got['sample']) == {'A'}


def test_bin_signal_refuses_overlapping_intervals_shared_names_and_infinite_values(tmp_path):
    bins = pd.DataFrame({'chrom': ['c1'], 'start': [0], 'end': [100], 'E1': [.1]})
    ok = pd.DataFrame({'chrom': ['c1'], 'start': [0], 'end': [50], 'value': [1.]})
    with pytest.raises(ValueError, match='overlapping'):
        bin_signal(tmp_path / 'overlap', bins, [('S', pd.DataFrame({'chrom': ['c1', 'c1'], 'start': [0, 40], 'end': [50, 90], 'value': [1., 2.]}))])
    with pytest.raises(ValueError, match='share a name'):
        bin_signal(tmp_path / 'names', bins, [('S', ok), ('S', ok)])
    with pytest.raises(ValueError, match='infinite'):
        bin_signal(tmp_path / 'inf', bins, [('S', ok.assign(value=np.inf))])


def test_a_signal_on_another_assembly_or_chromosome_spelling_is_refused_not_returned_empty(tmp_path):
    bins = pd.DataFrame({'chrom': ['chr1', 'chr1'], 'start': [0, 100], 'end': [100, 200], 'E1': [.1, -.2]})
    ok = pd.DataFrame({'chrom': ['chr1'], 'start': [0], 'end': [150], 'value': [1.]})
    assert bin_signal(tmp_path / 'same', bins, [('S', ok)]).value.notna().all()
    with pytest.raises(ValueError, match='assembly asmB.*on asmA'):
        bin_signal(tmp_path / 'assembly', bins, [('S', ok)], {'assembly': 'asmB'})
    with pytest.raises(ValueError, match='no interval on any chromosome.*signal: 1;.*map: chr1'):
        bin_signal(tmp_path / 'spelling', bins, [('S', ok.assign(chrom='1'))])
    with pytest.raises(ValueError, match='half-open'):
        bin_signal(tmp_path / 'system', bins, [('S', ok)], {'coordinate_system': '1-based'})


PARAMS = dict(value_column='value', value_name='signal', class_column='e1', class_sign=True, classes=[], by=['signal'],
              result_key='test')


def class_comparison(tmp_path, frame, **params):
    tmp_path.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(tmp_path / 't.parquet')
    out = operator_module('class_comparison').run(StepContext(tmp_path / 'staging', tmp_path, 1, {}, 'test'),
                                                  {'table': [StepInput('met', 'metric_table', tmp_path / 't.parquet', None, {})]},
                                                  dict(PARAMS, **params))
    return pd.read_parquet(out.files['comparison'])


def test_class_comparison_equals_scipy_and_says_when_a_class_is_empty(tmp_path):
    rng = np.random.default_rng(5)
    e1 = rng.normal(size=80)
    frame = pd.DataFrame({'signal': 'S', 'e1': e1, 'value': np.round(e1 + rng.normal(size=80), 1)})   # rounded: ties
    frame.loc[[2, 9], 'value'] = np.nan
    frame = pd.concat([frame, pd.DataFrame({'signal': 'T', 'e1': [.2, .4, np.nan], 'value': [1., 2., 3.]})])
    got = class_comparison(tmp_path / 'sign', frame).set_index('signal')
    s = frame[frame.signal.eq('S')]
    a, b = s.value[(s.e1 > 0) & s.value.notna()], s.value[(s.e1 < 0) & s.value.notna()]
    u = stats.mannwhitneyu(a, b, alternative='two-sided')
    row = got.loc['S']
    assert (row.class_a, row.class_b, row.n_a, row.n_b, row.n_missing, row.n_unclassified) == ('e1 > 0', 'e1 < 0', len(a), len(b), 2, 0)
    np.testing.assert_allclose([row.U, row.p, row.auc, row.median_difference, row.mean_difference],
                               [u.statistic, u.pvalue, u.statistic / (len(a) * len(b)), a.median() - b.median(), a.mean() - b.mean()],
                               rtol=1e-12)
    assert np.isnan(got.loc['T', 'p']) and got.loc['T', 'n_b'] == 0 and 'no object' in got.loc['T', 'not_evaluable']
    assert got.loc['T', 'n_unclassified'] == 1   # the bin without E1 is in neither class and counted
    # named classes of a label column
    labelled = s.assign(klass=np.where(s.e1 > 0, 'A', 'B'))
    named = class_comparison(tmp_path / 'named', labelled, class_column='klass', class_sign=False, classes=['A', 'B']).iloc[0]
    np.testing.assert_allclose(named.U, u.statistic)
    with pytest.raises(ValueError, match='two classes'):
        class_comparison(tmp_path / 'bad', labelled, class_column='klass', class_sign=False, classes=['A'])
