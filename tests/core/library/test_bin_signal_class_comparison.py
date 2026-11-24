"""Covered-base signal means and class comparisons against independent per-base and SciPy calculations."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from hicagent.importing import plan_import
from hicagent.mcp_server import plan_page
from hicagent.schema import StepContext, StepInput
from tests.helpers.engine import toy_workspace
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


def test_unnamed_bedgraph_bins_use_the_set_name_or_object_id(tmp_path):
    bins = pd.DataFrame({'chrom': ['c1'], 'start': [0], 'end': [100], 'E1': [.1]})
    path = tmp_path / 'signal.bedGraph'
    path.write_text('c1\t0\t50\t2.0\n')
    _, coords, annotations = plan_import(path, {}, {'header': False}, 'signal_bedgraph')
    signal = coords.assign(value=annotations.value)
    for facts, expected in [({'external_set': 'toy_mark'}, 'toy_mark'), ({}, 'sig-0')]:
        table = bin_signal(tmp_path / expected, bins, [(None, signal)], facts)
        assert table.signal.tolist() == [expected]
        assert table.signal_sample.isna().all()


def test_bin_signal_refuses_overlapping_intervals_shared_names_and_infinite_values(tmp_path):
    bins = pd.DataFrame({'chrom': ['c1'], 'start': [0], 'end': [100], 'E1': [.1]})
    ok = pd.DataFrame({'chrom': ['c1'], 'start': [0], 'end': [50], 'value': [1.]})
    with pytest.raises(ValueError, match='overlapping'):
        bin_signal(tmp_path / 'overlap', bins, [('S', pd.DataFrame({'chrom': ['c1', 'c1'], 'start': [0, 40], 'end': [50, 90], 'value': [1., 2.]}))])
    with pytest.raises(ValueError, match='share the name'):
        bin_signal(tmp_path / 'names', bins, [('S', ok), ('S', ok)])
    with pytest.raises(ValueError, match='infinite'):
        bin_signal(tmp_path / 'inf', bins, [('S', ok.assign(value=np.inf))])


def test_tracks_sharing_a_sample_are_named_by_their_set_and_distinct_names_are_kept(tmp_path):
    # Q15 (coverage wave 11-21): five marks declared with sample GM12878 and no signal_name stopped bin_signal
    bins = pd.DataFrame({'chrom': ['c1'], 'start': [0], 'end': [100], 'E1': [.1]})
    ok = pd.DataFrame({'chrom': ['c1'], 'start': [0], 'end': [50], 'value': [1.]})
    kept = bin_signal(tmp_path / 'kept', bins, [('S', ok), ('T', ok.assign(value=2.))], {'external_set': 'one'})
    assert kept.signal.tolist() == ['S', 'T']                                   # distinct own names: as before
    operator = operator_module('bin_signal')
    sigs = [StepInput(f'sig-{i}', 'signal_track', signal_files(tmp_path / 'sets' / str(i), ok.assign(value=v)), None,
                      {'sample': 'GM', 'condition': 'Ctl', 'assembly': 'asmA', 'coordinate_system': '0-based-half-open',
                       'external_set': name}) for i, (name, v) in enumerate([('mark_a', 1.), ('mark_b', 3.)])]
    bins.to_parquet(tmp_path / 'track.parquet')
    track = StepInput('pc1-a', 'pc1_track', tmp_path / 'track.parquet', None,
                      {'sample': 'A', 'condition': 'Ctl', 'reference': {'assembly': 'asmA'}, 'binning': {'bin_size': 100}})
    ctx = StepContext(tmp_path / 'staging', tmp_path, 1, {}, 'test')
    out = pd.read_parquet(operator.run(ctx, {'tracks': [track], 'signals': sigs}, {}).files['bins'])
    assert dict(zip(out.signal, out.value)) == {'mark_a': 1., 'mark_b': 3.} and set(out.signal_sample) == {'GM'}
    intervals = StepInput('iv', 'domain_set', signal_files(tmp_path / 'iv', bins[['chrom', 'start', 'end']].assign(name='A1'), split=False),
                          None, {'assembly': 'asmA'})
    by_interval = pd.read_parquet(operator.run(StepContext(tmp_path / 'staging2', tmp_path, 1, {}, 'test'),
                                               {'intervals': [intervals], 'signals': sigs},
                                               {'interval_class_column': 'name', 'chroms': []}).files['bins'])
    assert dict(zip(by_interval.signal, by_interval.value)) == {'mark_a': 1., 'mark_b': 3.}
    same = [StepInput(s.object_id, s.type, s.path, None, {**s.facts, 'external_set': 'mark_a'}) for s in sigs]
    with pytest.raises(ValueError, match='signal_name'):
        operator.run(ctx, {'tracks': [track], 'signals': same}, {})


def test_signal_resolves_chromosome_aliases_and_refuses_a_disjoint_grid(tmp_path):
    bins = pd.DataFrame({'chrom': ['chr1', 'chr1'], 'start': [0, 100], 'end': [100, 200], 'E1': [.1, -.2]})
    ok = pd.DataFrame({'chrom': ['chr1'], 'start': [0], 'end': [150], 'value': [1.]})
    assert bin_signal(tmp_path / 'same', bins, [('S', ok)]).value.notna().all()
    with pytest.raises(ValueError, match='assembly asmB.*on asmA'):
        bin_signal(tmp_path / 'assembly', bins, [('S', ok)], {'assembly': 'asmB'})
    aliased = bin_signal(tmp_path / 'spelling', bins, [('S', ok.assign(chrom='1'))])
    assert aliased.value.tolist() == [1., 1.] and aliased.chrom.tolist() == ['chr1', 'chr1']
    with pytest.raises(ValueError, match=r'chr2.*chr1'):
        bin_signal(tmp_path / 'wrong_chrom', bins, [('S', ok.assign(chrom='chr2'))])
    with pytest.raises(ValueError, match='finite signal'):
        bin_signal(tmp_path / 'disjoint', bins, [('S', ok.assign(start=200, end=250))])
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


def test_composed_interval_signal_uses_each_class_and_matching_reference_tracks(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = toy_workspace(tmp_path)
    labels = tmp_path / 'classes.tsv'
    labels.write_text('chrA\t0\t10\tA1\nchrA\t10\t20\tB1\nchrA\t20\t30\tB2\n'
                      'chrA\t30\t40\tB1\nchrA\t40\t50\tB2\nchrA\t50\t60\tNA\nchrA\t60\t70\tA1\n')
    decl = dict(assembly='synth1', coordinate_system='0-based-half-open', cell='toy', source='toy', role='signal')
    external = {'classes': dict(path=str(labels), adapter='boundary_table', type='boundary_set',
                                declare={**decl, 'role': 'classes', 'condition': 'Control'})}
    for sample, condition, factor in [('ref1', 'Control', 1), ('ref2', 'Control', 3), ('query', 'Treatment', 4)]:
        path = tmp_path / f'{sample}.bedGraph'
        path.write_text(''.join(f'chrA\t{i * 10}\t{i * 10 + 10}\t{factor * value}\n'
                                for i, value in enumerate([1, 2, 3, 0, 3, 10])))
        external[sample] = dict(path=str(path), adapter='signal_bedgraph', type='signal_track',
                                declare={**decl, 'sample': sample, 'condition': condition, 'signal_name': 'mark',
                                         'signal_unit': 'count', 'signal_normalization': 'raw'})
    result = ws.compose(measures=['signal_by_compartment'], external_sets=external,
                        params=dict(signal_class_sets=['classes'], signal_sets=['ref1', 'ref2', 'query'], chroms=['chrA']))
    assert result['status'] == 'completed', result.get('errors') or result.get('failed_steps')
    path = next(Path(result['delivery_directory']).rglob('signal_by_interval_class.tsv'))
    table = pd.read_csv(path, sep='\t').set_index(['sample', 'class_a'])
    query = table.loc['query']
    assert set(query.index) == {'A1', 'B1', 'B2'}
    np.testing.assert_allclose(query.median_ratio, [2, 2, 2])
    row = query.loc['B2']
    signal = [4, 8, 12, 0, 12]
    rho = stats.spearmanr([0, 0, 1, 0, 1], signal)
    rank_sum = stats.mannwhitneyu([12, 12], [4, 8, 0])
    assert (row.n_a, row.n_b, row.n_unclassified, row.n_missing) == (2, 3, 1, 1)
    np.testing.assert_allclose([row.spearman_rho, row.spearman_p, row.U, row.p],
                               [rho.statistic, rho.pvalue, rank_sum.statistic, rank_sum.pvalue])
    # the card leads with the class table this recipe computed, not the A/B or switch tables of the other recipes
    root = Path(result['delivery_directory'])
    card = next(root.rglob('cards.md')).read_text()
    section = card.split('== signal_by_compartment', 1)[1]
    assert 'signal_by_compartment.tsv was not delivered' not in card
    assert 'signal_by_switch_class.tsv was not delivered' not in card
    first = next(line for line in section.splitlines()[1:] if line.startswith('- '))
    assert 'auc (class above all other labelled intervals)' in first and 'class median' in first

    single_reference = dict(signal_class_sets=['classes'], signal_sets=['ref1'], chroms=['chrA'])
    plan = ws.compose(measures=['signal_by_compartment'], external_sets=external, params=single_reference,
                      plan_only=True)
    assert plan['status'] == 'completed', plan.get('errors')
    baseline = next(p for p in plan['how']['params'] if p['name'] == 'signal_class_baseline')
    assert (baseline['value'], baseline['from']) == ('reference_all', 'data')
    assert 'no signal track outside the reference condition' in plan_page(plan)
    result = ws.run_plan(plan['plan_id'])
    assert result['status'] == 'completed', result.get('errors') or result.get('failed_steps')
    path = Path(result['delivery_folder']) / 'class_comparison' / 'signal_by_interval_class.tsv'
    single = pd.read_csv(path, sep='\t').set_index('class_a')
    np.testing.assert_allclose(single.loc[['A1', 'B1', 'B2'], 'median_ratio'], [0.4, 0.4, 1.2])
    card = (Path(result['delivery_directory']) / result['delivery_folder'] / 'cards.md').read_text()
    assert 'Ratio of the class median signal to the reference median' in card

    refused = ws.compose(measures=['signal_by_compartment'], external_sets=external,
                         params=dict(single_reference, signal_class_baseline='reference_class'), plan_only=True)
    assert refused['status'] == 'needs_input'
    assert any(error['where'] == 'params.signal_class_baseline' and 'reference_all' in error.get('hint', '')
               for error in refused['errors'])

    # An explicit null opts out even when a single condition could supply a baseline.
    opt_out = ws.compose(measures=['signal_by_compartment'], external_sets=external,
                         params=dict(single_reference, signal_sets=['query'], signal_class_baseline='reference_all',
                                     signal_reference_condition=None),
                         plan_only=True)
    assert opt_out['status'] == 'completed', opt_out.get('errors')
    reference = next(p for p in opt_out['how']['params'] if p['name'] == 'signal_reference_condition')
    assert (reference['value'], reference['from']) == (None, 'caller')

    # With no signal reference or shared reference, infer from the selected track.
    inferred = ws.compose(measures=['signal_by_compartment'], external_sets=external,
                          params=dict(single_reference, signal_sets=['query'], signal_class_baseline='reference_all',
                                      reference_condition=None),
                          plan_only=True)
    assert inferred['status'] == 'completed', inferred.get('errors')
    reference = next(p for p in inferred['how']['params'] if p['name'] == 'signal_reference_condition')
    assert (reference['value'], reference['from']) == ('Treatment', 'data')
    result = ws.run_plan(inferred['plan_id'])
    assert result['status'] == 'completed', result.get('errors') or result.get('failed_steps')
    path = Path(result['delivery_folder']) / 'class_comparison' / 'signal_by_interval_class.tsv'
    single = pd.read_csv(path, sep='\t').set_index('class_a')
    assert set(single.reference_condition) == {'Treatment'}
    np.testing.assert_allclose(single.reference_median, 10)
    np.testing.assert_allclose(single.loc[['A1', 'B1', 'B2'], 'median_ratio'], [0.4, 0.4, 1.2])
    receipt = pd.read_csv(path.with_name('parameters.tsv'), sep='\t')
    receipt = receipt[~receipt.step.str.contains('genome_median')].set_index('param')      # the genome-median step beside has its own rows
    assert receipt.loc['reference_condition', 'value'] == 'Treatment'
