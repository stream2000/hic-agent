"""C-LIB-6 replicate-against-replicate verdicts: pair_contrast judges a condition against the reference from a pair table alone
(directional similarity, distance, which pairs are the ruler, seeds and windows, depth ratios beside the verdict, declared and
by-replicate pairing), the pair tables its producers write, split-half noise for a condition with a single sample, and the halves
of one sample. Hand-made pair tables and small coolers."""
from pathlib import Path

import cooler
import numpy as np
import pandas as pd
import pytest

from assets.operators._common import read_table
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import context as fresh, defaults as _defaults, operator_module, shipped

LAYERED = shipped()
pair_contrast, sample_pair_difference = LAYERED.operators['pair_contrast'], LAYERED.operators['sample_pair_difference']
replicate_retention, set_retention = LAYERED.operators['replicate_retention'], LAYERED.operators['set_retention']
PAIR = ['sample_a', 'condition_a', 'sample_b', 'condition_b', 'difference']


def defaults(name, **changes):
    return _defaults(LAYERED, name, **changes)


def pairs_table(root, name, rows, columns=PAIR):
    path = Path(root) / f'{name}.parquet'
    pd.DataFrame(rows, columns=columns).to_parquet(path)
    return StepInput(name, 'metric_table', path, None, {})


def contrast(tmp_path, name, table, **params):
    out = pair_contrast.run(fresh(tmp_path, name), {'pairs': [table]}, defaults('pair_contrast', **params))
    return read_table(out.files['contrast'])[0].set_index('condition')


def test_a_condition_is_judged_against_the_replicate_pairs_that_are_its_ruler_and_every_pair_table_shape_is_read_as_what_it_is(tmp_path):
    # directional similarity (retention): every across pair is below every within pair of both conditions
    cols = ['sample_a', 'condition_a', 'sample_b', 'condition_b', 'frac_retained_in_b']
    rows = [('C1', 'Ctl', 'C2', 'Ctl', .86), ('C2', 'Ctl', 'C1', 'Ctl', .83), ('T1', 'Trt', 'T2', 'Trt', .62), ('T2', 'Trt', 'T1', 'Trt', .55),
            ('C1', 'Ctl', 'T1', 'Trt', .42), ('C1', 'Ctl', 'T2', 'Trt', .41), ('C2', 'Ctl', 'T1', 'Trt', .40), ('C2', 'Ctl', 'T2', 'Trt', .37),
            ('T1', 'Trt', 'C1', 'Ctl', .90),            # the reverse direction is a different quantity, ignored when directional
            ('W1', 'Wsh', 'W2', 'Wsh', .84), ('W2', 'Wsh', 'W1', 'Wsh', .82), ('C1', 'Ctl', 'W1', 'Wsh', .82), ('C2', 'Ctl', 'W2', 'Wsh', .84),
            ('S1', 'Sgl', 'S1', 'Sgl', np.nan), ('C1', 'Ctl', 'S1', 'Sgl', .5)]
    args = dict(value='frac_retained_in_b', direction='similarity', directional=True, reference_condition='Ctl')
    out = contrast(tmp_path, 'sim', pairs_table(tmp_path, 'sim', rows, cols), result_key='boundary_retention', **args)
    trt = out.loc['Trt']
    assert trt.verdict == 'beyond_replicate_variation' and trt.margin == pytest.approx(.13)             # .55 - .42
    assert (trt.n_within_reference, trt.n_within_condition, trt.n_across) == (2, 2, 4)
    assert out.loc['Wsh', 'verdict'] == 'within_replicate_variation' and out.loc['Wsh', 'margin'] == pytest.approx(.82 - .84)
    assert out.loc['Sgl', 'verdict'] == 'not_evaluable'                                                      # no within pair: cannot be judged
    with pytest.raises(ValueError, match='5 across pairs for Trt'):                                         # not directional, the reverse pair would be a fifth across pair
        contrast(tmp_path, 'sim2', pairs_table(tmp_path, 'sim2', rows, cols), value='frac_retained_in_b', direction='similarity',
                 directional=False, reference_condition='Ctl')
    paths = pair_contrast.run(fresh(tmp_path, 'paths'), {'pairs': [pairs_table(tmp_path, 'p', rows, cols)]},
                              defaults('pair_contrast', **args, window=200000, depth_seed=1, result_key='boundary_retention_depth'))
    assert Path(paths.files['contrast']).as_posix().endswith('pair_contrast/boundary_retention_depth/w200000/depth_seed1/contrast.parquet')   # each window and seed its own file
    # distance: the reference's own replicate pair (.025) is lower than the cross pairs, but the treatment's own replicates differ as much (.042)
    cols = ['sample_a', 'condition_a', 'sample_b', 'condition_b', 'label_difference']
    rows = [('C1', 'Ctl', 'C2', 'Ctl', .025), ('T1', 'Trt', 'T2', 'Trt', .042), ('C1', 'Ctl', 'T1', 'Trt', .035), ('C1', 'Ctl', 'T2', 'Trt', .044),
            ('C2', 'Ctl', 'T1', 'Trt', .043), ('C2', 'Ctl', 'T2', 'Trt', .046)]
    dist = contrast(tmp_path, 'dist', pairs_table(tmp_path, 'dist', rows, cols), value='label_difference', direction='distance', reference_condition='Ctl')
    assert dist.loc['Trt', 'verdict'] == 'within_replicate_variation' and dist.loc['Trt', 'margin'] == pytest.approx(.035 - .042)
    tagged = pairs_table(tmp_path, 'tag', [r + ('keep',) for r in rows] + [('T1', 'Trt', 'T2', 'Trt', .5, 'drop')], cols + ['branch'])
    kept = contrast(tmp_path, 'tag', tagged, value='label_difference', direction='distance', reference_condition='Ctl', filter={'branch': 'keep'})
    assert kept.loc['Trt', 'within_condition_max'] == pytest.approx(.042)                                  # a filter keeps only the matching rows
    # within=reference: the treatment's own pair measures other positions (insulation at the reference's positions), so it is left out
    rows = [('C1', 'Ctl', 'C2', 'Ctl', .05), ('T1', 'Trt', 'T2', 'Trt', .30), ('C1', 'Ctl', 'T1', 'Trt', .20), ('C1', 'Ctl', 'T2', 'Trt', .22),
            ('C2', 'Ctl', 'T1', 'Trt', .21), ('C2', 'Ctl', 'T2', 'Trt', .25), ('S1', 'Sgl', 'C1', 'Ctl', .4)]
    table = pairs_table(tmp_path, 'ins', rows)
    both, ref = (contrast(tmp_path, n, table, value='difference', reference_condition='Ctl', **w) for n, w in (('both', {}), ('ref', {'within': 'reference'})))
    assert both.loc['Trt', 'verdict'] == 'within_replicate_variation' and ref.loc['Trt', 'verdict'] == 'beyond_replicate_variation'
    assert ref.loc['Trt', 'margin'] == pytest.approx(.20 - .05) and ref.loc['Trt', 'within'] == 'reference'
    assert both.loc['Sgl', 'verdict'] == ref.loc['Sgl', 'verdict'] == 'beyond_replicate_variation'           # a single sample: the verdict is given, the evidence weak either way
    assert both.loc['Sgl', 'evidence'].startswith('weak') and ref.loc['Sgl', 'evidence'].startswith('weak') and both.loc['Trt', 'evidence'] == '' == ref.loc['Trt', 'evidence']
    # declared pairs naming a sample outside the reference are reported without changing the contrast
    rows = [('C1', 'C', 'C2', 'C', .1), ('T1', 'T', 'T2', 'T', .2), ('C1', 'C', 'T1', 'T', .5), ('C2', 'C', 'T2', 'T', .6), ('D1', 'D', 'T1', 'T', .3)]
    row = contrast(tmp_path, 'outside', pairs_table(tmp_path, 'outside', rows), reference_condition='C', value='difference', pairs={'T1': 'D1', 'T2': 'absent'}).loc['T']
    assert row.n_across == 2 and row.verdict == 'beyond_replicate_variation'
    assert all(name in row.paired for name in ('T1', 'D1', 'T2', 'absent')) and 'reference' in row.paired and 'missing' in row.paired
    # pairs repeated per reference positions (crossed insulation) are one analysis, not a mix; the same pair twice for one position is refused
    cols = PAIR[:4] + ['positions_from', 'abs_delta']
    rows = [('C1', 'Ctl', 'C2', 'Ctl', 'C1;C2', .05)]
    for r in ('C1', 'C2'):
        rows += [(r, 'Ctl', 'T1', 'Trt', r, .2), (r, 'Ctl', 'T2', 'Trt', r, .21), ('T1', 'Trt', 'T2', 'Trt', r, .01)]
    crossed = dict(value='abs_delta', direction='distance', directional=True, within='reference', reference_condition='Ctl')
    out = contrast(tmp_path, 'crossed', pairs_table(tmp_path, 'crossed', rows, cols), **crossed)
    assert out.loc['Trt', 'verdict'] == 'beyond_replicate_variation' and out.loc['Trt', 'n_across'] == 4
    with pytest.raises(ValueError, match='more than once'):
        contrast(tmp_path, 'crossed2', pairs_table(tmp_path, 'crossed2', rows + rows[1:2], cols), **crossed)
    # depth ratios of the ruler and step pairs sit beside the verdict and never change it; the strength's noise reads the control pairs alone with within=reference
    cols = ['sample_a', 'condition_a', 'sample_b', 'condition_b', 'frac_retained_in_b']
    rows = [('C1', 'Ctl', 'C2', 'Ctl', .86), ('C2', 'Ctl', 'C1', 'Ctl', .83), ('T1', 'Trt', 'T2', 'Trt', .52), ('T2', 'Trt', 'T1', 'Trt', .46),
            ('C1', 'Ctl', 'T1', 'Trt', .42), ('C1', 'Ctl', 'T2', 'Trt', .41), ('C2', 'Ctl', 'T1', 'Trt', .40), ('C2', 'Ctl', 'T2', 'Trt', .37)]
    table = pairs_table(tmp_path, 'depth', rows, cols)
    plain = contrast(tmp_path, 'depth-plain', table, **args)
    depths = {'C1': 100, 'C2': 120, 'T1': 80, 'T2': 8}
    both = contrast(tmp_path, 'depth-both', table, sample_depths=depths, **args)
    pd.testing.assert_frame_equal(plain[[c for c in plain if 'depth_ratio' not in c]], both[[c for c in both if 'depth_ratio' not in c]])
    row = both.loc['Trt']
    assert np.isclose(row.ruler_depth_ratio_min, 1.2) and np.isclose(row.ruler_depth_ratio_max, 10)
    assert np.isclose(row.across_depth_ratio_min, 1.25) and np.isclose(row.across_depth_ratio_max, 15)
    only = contrast(tmp_path, 'depth-ref', table, sample_depths=depths, within='reference', **args).loc['Trt']
    assert np.isclose(only.ruler_depth_ratio_max, 1.2) and 'T1' not in only.ruler_depth_ratios
    assert plain.ruler_depth_ratio_min.isna().all() and (plain.ruler_depth_ratios == '').all()
    rows = [('C1', 'Ctl', 'C2', 'Ctl', .83), ('C2', 'Ctl', 'C1', 'Ctl', .82), ('T1', 'Trt', 'T2', 'Trt', .58), ('T2', 'Trt', 'T1', 'Trt', .46),
            ('C1', 'Ctl', 'T1', 'Trt', .42), ('C1', 'Ctl', 'T2', 'Trt', .41), ('C2', 'Ctl', 'T1', 'Trt', .40), ('C2', 'Ctl', 'T2', 'Trt', .37)]
    table = pairs_table(tmp_path, 'noise', rows, cols)
    both = contrast(tmp_path, 'noise-both', table, within='both', **args).loc['Trt']
    ref = contrast(tmp_path, 'noise-ref', table, within='reference', **args).loc['Trt']
    assert np.isclose(both.noise, .83 - .46) and np.isclose(ref.noise, .01) and ref.verdict == 'beyond_replicate_variation' and ref.strength == 'clear'
    # pairing by replicate number (the registry gave none): only those pairs are read, a sample with no mate is named and judged on every pair
    rows = [('C1', 'C', 'C2', 'C', .1), ('T1', 'T', 'T2', 'T', .1), ('C1', 'C', 'T1', 'T', .5), ('C2', 'C', 'T2', 'T', .6),
            ('C1', 'C', 'T2', 'T', .08), ('C2', 'C', 'T1', 'T', .4)]
    table = pairs_table(tmp_path, 'bynumber', rows)
    base = dict(value='difference', reference_condition='C', direction='distance', directional=False, within='both', orientation='reference_to_condition',
                filter={}, window=0, depth_seed=None, result_key='x')

    def judged(name, **params):
        done = pair_contrast.run(fresh(tmp_path, name), {'pairs': [table]}, {**base, **params})
        return pd.read_parquet(done.files['contrast']).iloc[0]
    row = judged('n1', pairs={'T1': ['C1'], 'T2': ['C2']}, pair_by='replicate')
    assert row['n_across'] == 2 and row['verdict'] == 'beyond_replicate_variation' and row['unpaired_verdict'] == 'within_replicate_variation'
    assert row['pair_by'] == 'replicate'
    row = judged('n2', pairs={'T1': ['C1']}, pair_by='replicate')
    assert row['n_across'] == 4 and row['verdict'] == 'within_replicate_variation' and 'T2' in row['paired']
    with pytest.raises(ValueError):
        judged('n3', pairs={'T1': ['C1']}, pair_by='name')


def test_seeds_must_agree_windows_are_judged_apart_and_a_table_that_mixes_analyses_is_refused(tmp_path):
    cols = ['branch', 'depth_seed', 'sample_a', 'condition_a', 'sample_b', 'condition_b', 'label_difference']

    def seed(k, across, within):
        return [('depth', k, 'C1', 'Ctl', 'C2', 'Ctl', .047), ('depth', k, 'T1', 'Trt', 'T2', 'Trt', within),
                ('depth', k, 'C1', 'Ctl', 'T1', 'Trt', across), ('depth', k, 'C2', 'Ctl', 'T2', 'Trt', .064)]
    params = defaults('pair_contrast', value='label_difference', reference_condition='Ctl')
    tables = [pairs_table(tmp_path, f's{k}', seed(k, a, w), cols) for k, a, w in [(0, .049, .051), (1, .060, .044), (2, .057, .048)]]
    out = pair_contrast.run(fresh(tmp_path, 'seeds'), {'pairs': tables}, params)
    frame = read_table(out.files['contrast'])[0]
    seeds = frame.loc[frame.n_seeds.isna()].set_index('depth_seed')
    assert seeds.verdict.to_dict() == {0: 'within_replicate_variation', 1: 'beyond_replicate_variation', 2: 'beyond_replicate_variation'}
    assert seeds.loc[0, 'margin'] == pytest.approx(.049 - .051) and (seeds.branch == 'depth').all()
    combined = frame.loc[frame.n_seeds.notna()].iloc[0]                       # seeds that disagree: uncertain, with the range of the margin
    assert combined.verdict == 'uncertain' and combined.n_seeds == 3 and pd.isna(combined.depth_seed)
    assert combined.margin == pytest.approx(.049 - .051) and combined.margin_max == pytest.approx(.060 - .047) and out.stats == {'n_uncertain': 1}
    tables = [pairs_table(tmp_path, f'b{k}', seed(k, a, .044), cols) for k, a in [(0, .055), (1, .060)]]
    combined = read_table(pair_contrast.run(fresh(tmp_path, 'agree'), {'pairs': tables}, params).files['contrast'])[0].query('n_seeds == n_seeds').iloc[0]
    assert combined.verdict == 'beyond_replicate_variation' and combined.margin == pytest.approx(.055 - .047)      # all beyond: the smallest margin
    windows = [pairs_table(tmp_path, f'w{w}', [(w,) + r[2:] for r in seed(0, .06, .044)], ['window_bp'] + cols[2:]) for w in (200000, 500000)]
    frame = read_table(pair_contrast.run(fresh(tmp_path, 'windows'), {'pairs': windows}, params).files['contrast'])[0]
    assert sorted(frame.window_bp) == [200000, 500000] and frame.n_seeds.isna().all()                          # windows are judged apart, no combined row
    one = [('depth', 0, 'C1', 'Ctl', 'C2', 'Ctl', .04), ('depth', 0, 'T1', 'Trt', 'T2', 'Trt', .05), ('depth', 0, 'C1', 'Ctl', 'T1', 'Trt', .06),
           ('depth', 0, 'C1', 'Ctl', 'T2', 'Trt', .06), ('depth', 0, 'C2', 'Ctl', 'T1', 'Trt', .06), ('depth', 0, 'C2', 'Ctl', 'T2', 'Trt', .06)]
    tables = [pairs_table(tmp_path, 'equal', one, cols), pairs_table(tmp_path, 'full', one, cols)]
    with pytest.raises(ValueError, match='more than once'):                   # full-depth rows that inherited a seed label next to the equal-depth rows
        pair_contrast.run(fresh(tmp_path, 'mixed'), {'pairs': tables}, params)
    with pytest.raises(ValueError, match='across pairs for Trt'):             # both orders of a pair in an undirected table
        pair_contrast.run(fresh(tmp_path, 'extra'), {'pairs': [pairs_table(tmp_path, 'extra', one + [('depth', 0, 'T1', 'Trt', 'C1', 'Ctl', .06)], cols)]}, params)
    seedless = [('depth', None) + r[2:] for r in one] + [r[:1] + (1,) + r[2:] for r in one]
    with pytest.raises(ValueError, match='depth seed and rows without'):
        pair_contrast.run(fresh(tmp_path, 'seedless'), {'pairs': [pairs_table(tmp_path, 'u', seedless, cols)]}, params)
    assert read_table(pair_contrast.run(fresh(tmp_path, 'clean'), {'pairs': [tables[0]]}, params).files['contrast'])[0].verdict.tolist() == ['beyond_replicate_variation']


def boundaries(root, sample, starts, evaluable=None):
    path = Path(root) / f'{sample}.parquet'
    pd.DataFrame({'chrom': 'chr1', 'start': starts, 'end': np.array(starts) + 10000, 'strength': 1.0,
                  'evaluable': evaluable if evaluable is not None else True}).to_parquet(path)
    return StepInput(sample, 'boundary_set', path, None, {'sample': sample, 'condition': sample[:-3], 'derivation': {'cutoff': 0.5}})


def test_the_pair_tables_name_every_ordered_pair_each_tolerance_and_the_reference_sample_and_difference_of_each_pair_of_values(tmp_path):
    sets = [boundaries(tmp_path, 'Ctl_R1', [0, 100000, 200000, 300000]), boundaries(tmp_path, 'Ctl_R2', [10000, 120000, 300000], [True, True, False]),
            boundaries(tmp_path, 'Trt_R1', [0, 190000])]
    params = defaults('replicate_retention', window=50000)
    within = read_table(replicate_retention.run(fresh(tmp_path, 'w'), {'calls': sets}, params).files['pairs'])[0]
    every = read_table(replicate_retention.run(fresh(tmp_path, 'a'), {'calls': sets}, dict(params, pairs='all')).files['pairs'])[0]
    assert len(every) == 6 and {'condition_a', 'condition_b'} <= set(every.columns) and (every.condition == every.condition_b).all()
    every = every.set_index(['sample_a', 'sample_b'])
    for _, row in within.iterrows():                                             # the within-condition rows are the same numbers as the default mode
        assert every.loc[(row.sample_a, row.sample_b), 'frac_retained_in_b'] == row.frac_retained_in_b
    assert every.loc[('Ctl_R1', 'Trt_R1'), ['n_retained_in_b', 'frac_retained_in_b']].tolist() == [2, 0.5]    # 0 exact and 200000 (190000 one bin away)
    assert every.loc[('Ctl_R2', 'Trt_R1'), ['n_called_a', 'n_retained_in_b']].tolist() == [2, 1]              # the non-evaluable 300000 is not one of Ctl_R2's calls
    # a tolerance sweep: every pair is matched at the main tolerance first (not twice) and at each further one, judged per tolerance
    sweep = [boundaries(tmp_path, 'Ctl_R1', [0, 100000, 200000, 300000]), boundaries(tmp_path, 'Ctl_R2', [0, 100000, 200000, 300000]),
             boundaries(tmp_path, 'Trt_R1', [0, 130000, 190000])]
    sp = defaults('replicate_retention', window=50000, pairs='all', tolerance_sweep_bins=[5, 1, 2])
    pairs = read_table(replicate_retention.run(fresh(tmp_path, 't'), {'calls': sweep}, sp).files['pairs'])[0]
    assert list(dict.fromkeys(pairs.tolerance_bp)) == [10000, 50000, 20000] and (pairs.main_tolerance == (pairs.tolerance_bins == 1)).all()
    hit = pairs.set_index(['tolerance_bins', 'sample_a', 'sample_b']).n_retained_in_b
    assert (hit[(1, 'Ctl_R1', 'Trt_R1')], hit[(2, 'Ctl_R1', 'Trt_R1')], hit[(5, 'Ctl_R1', 'Trt_R1')]) == (2, 2, 3)   # 100000 only within 5 bins of 130000
    one = read_table(replicate_retention.run(fresh(tmp_path, 'o'), {'calls': sweep}, dict(sp, tolerance_sweep_bins=[])).files['pairs'])[0]
    assert set(one.tolerance_bp) == {10000} and one.main_tolerance.all()
    path = tmp_path / 'sweep_pairs.parquet'
    pairs.to_parquet(path)
    out = contrast(tmp_path, 'tol', StepInput('p', 'metric_table', path, None, {}), value='frac_retained_in_b', direction='similarity',
                   directional=True, within='reference', reference_condition='Ctl', result_key='boundary_retention')
    assert sorted(out.tolerance_bp) == [10000, 20000, 50000] and set(out.index) == {'Trt'}                       # one verdict per tolerance
    random = pd.DataFrame({'chrom': 'chr1', 'start': [0, 100000], 'end': [10000, 110000], 'draw': [0, 0]})
    random.to_parquet(tmp_path / 'random.parquet')
    ref = StepInput('random', 'boundary_set', tmp_path / 'random.parquet', None, {'sample': 'Ctl_R1'})
    summary = read_table(set_retention.run(fresh(tmp_path, 'r'), {'reference': [ref], 'calls': sweep, 'support': []},
                                           defaults('set_retention', reference_condition='Ctl', tolerance_sweep_bins=[5])).files['summary'])[0]
    assert summary.loc[summary['sample'] == 'Trt_R1'].set_index('tolerance_bp').frac_retained_any.to_dict() == {10000: 0.5, 50000: 1.0}
    # set_retention names its reference sample, and only that column is new
    calls = [boundaries(tmp_path, 'Ctl_R1', [0, 100000]), boundaries(tmp_path, 'Trt_R1', [0, 300000])]
    pd.DataFrame({'chrom': 'chr1', 'start': [0, 100000, 200000], 'end': [10000, 110000, 210000]}).to_parquet(tmp_path / 'ref.parquet')
    got = {}
    for name, facts in [('pooled', {}), ('own', {'sample': 'Ctl_R1'})]:
        done = set_retention.run(fresh(tmp_path, name), {'reference': [StepInput(name, 'boundary_set', tmp_path / 'ref.parquet', None, facts)], 'calls': calls, 'support': []},
                                 defaults('set_retention', reference_condition='Ctl'))
        got[name] = {k: read_table(done.files[k])[0] for k in ('summary', 'features')}
    for kind in ('summary', 'features'):
        own, pooled = got['own'][kind], got['pooled'][kind]
        assert (own.reference_sample == 'Ctl_R1').all() and (pooled.reference_sample == '').all()
        pd.testing.assert_frame_equal(own.drop(columns='reference_sample'), pooled.drop(columns='reference_sample'))
    # sample_pair_difference: a wide summary (condition rows left out, pairs within each seed), a long table, facts-given sample, a filter for several rows per sample
    values = lambda name, frame, facts=None: (frame.to_parquet(tmp_path / f'{name}.parquet'), StepInput(name, 'metric_table', tmp_path / f'{name}.parquet', None, facts or {}))[1]
    wide = pd.DataFrame({'depth_seed': [0] * 5 + [1] * 4, 'condition': ['Ctl', 'Ctl', 'Ctl', 'Trt', 'Trt'] + ['Ctl', 'Ctl', 'Trt', 'Trt'],
                         'sample': ['', 'C1', 'C2', 'T1', 'T2', 'C1', 'C2', 'T1', 'T2'], 'n_called_evaluable': [99, 100, 110, 60, 64, 100, 104, 50, 70]})
    out = sample_pair_difference.run(fresh(tmp_path, 'wide'), {'values': [values('wide', wide)]},
                                     defaults('sample_pair_difference', value='n_called_evaluable', difference='abs_log2_ratio'))
    pairs = read_table(out.files['pairs'])[0]
    assert len(pairs) == 12 and set(pairs.depth_seed) == {0, 1}
    row = pairs.set_index(['depth_seed', 'sample_a', 'sample_b']).loc[(0, 'C1', 'T1')]
    assert row.difference == pytest.approx(abs(np.log2(60 / 100))) and (row.condition_a, row.condition_b) == ('Ctl', 'Trt')
    verdict = pair_contrast.run(fresh(tmp_path, 'judge'), {'pairs': [StepInput('p', 'metric_table', out.files['pairs'], None, {})]},
                                defaults('pair_contrast', value='difference', reference_condition='Ctl'))
    assert read_table(verdict.files['contrast'])[0].query('n_seeds == n_seeds').verdict.tolist() == ['beyond_replicate_variation']   # both seeds beyond
    objects = [values(s, pd.DataFrame({'sample': [s, s], 'condition': [c, c], 'metric': ['compartment_strength', 'n'], 'value': [v, 9]}))
               for s, c, v in [('C1', 'Ctl', 2.0), ('C2', 'Ctl', 2.1), ('T1', 'Trt', 1.5)]]
    long = read_table(sample_pair_difference.run(fresh(tmp_path, 'long'), {'values': objects}, defaults('sample_pair_difference', value='compartment_strength')).files['pairs'])[0]
    assert len(long) == 3 and long.set_index(['sample_a', 'sample_b']).loc[('C1', 'T1'), 'difference'] == pytest.approx(.5)
    counts = pd.DataFrame({'region_id': ['all', 'chr1'], 'metric': ['n_features'] * 2, 'value': [40, 25]})
    objects = [values(f'n{s}', counts.assign(value=counts.value + i), {'sample': s, 'condition': s[0]}) for i, s in enumerate(['A1', 'A2', 'B1'])]
    with pytest.raises(ValueError, match='filter'):
        sample_pair_difference.run(fresh(tmp_path, 'dup'), {'values': objects}, defaults('sample_pair_difference', value='n_features'))
    filtered = read_table(sample_pair_difference.run(fresh(tmp_path, 'filtered'), {'values': objects},
                                                    defaults('sample_pair_difference', value='n_features', filter={'region_id': 'all'})).files['pairs'])[0]
    assert filtered.difference.tolist() == [1, 2, 1] and filtered.condition_b.tolist() == ['A', 'B', 'B']


# ---- single samples: split-half noise ---------------------------------------------------------------------------

def test_a_condition_with_one_sample_is_judged_against_the_distance_between_its_halves_and_that_is_weak_evidence_at_most(tmp_path):
    pc = operator_module('pair_contrast')
    pairs = lambda rows: pd.DataFrame(rows, columns=PAIR)
    one = pairs([('C1', 'C', 'T1', 'T', .3)])
    halves = pc.half_pairs(pairs([('C1~half1', 'C', 'C1~half2', 'C', .05), ('T1~half1', 'T', 'T1~half2', 'T', .07),
                                  ('C1~half1', 'T', 'T1~half2', 'T', .9)]), 'difference')      # a pair of halves of two samples is not a sample's own noise
    assert {c: list(v) for c, v in halves.items()} == {'C': [.05], 'T': [.07]}
    assert pc.contrast(one, 'difference', 'C', 'distance', False, 'both')[0]['verdict'] == 'no_replicates'
    row, = pc.contrast(one, 'difference', 'C', 'distance', False, 'both', halves=halves)
    assert row['margin'] == pytest.approx(.23) and row['evidence'].startswith('weak')
    assert row['verdict'] == 'beyond_split_half_noise' and row['strength'] == 'weak'                # however large the margin, never clear
    far, = pc.contrast(pairs([('C1', 'C', 'T1', 'T', 30.)]), 'difference', 'C', 'distance', False, 'both', halves=halves)
    assert far['verdict'] == 'beyond_split_half_noise' and far['strength'] == 'weak'
    near, = pc.contrast(pairs([('C1', 'C', 'T1', 'T', .06)]), 'difference', 'C', 'distance', False, 'both', halves=halves)
    assert near['verdict'] == 'within_split_half_noise' and near['strength'] != 'clear'
    # a condition with replicates keeps its own pairs; only the single side takes its halves, weak at most, and the row names the side
    row, = pc.contrast(pairs([('C1', 'C', 'C2', 'C', .1), ('C1', 'C', 'T1', 'T', .3), ('C2', 'C', 'T1', 'T', .35)]), 'difference', 'C', 'distance', False, 'both', halves=halves)
    assert row['within_reference_max'] == pytest.approx(.1) and row['within_condition_max'] == pytest.approx(.07)
    assert row['verdict'] == 'beyond_replicate_variation' and row['strength'] == 'weak' and row['split_sides'] == 'T'
    both = pairs([('C1', 'C', 'C2', 'C', .1), ('T1', 'T', 'T2', 'T', .07), ('C1', 'C', 'T1', 'T', .3), ('C2', 'C', 'T1', 'T', .35),
                  ('C1', 'C', 'T2', 'T', .32), ('C2', 'C', 'T2', 'T', .33)])
    row, = pc.contrast(both, 'difference', 'C', 'distance', False, 'both', halves=halves)
    assert row['verdict'] == 'beyond_replicate_variation' and row['strength'] == 'clear' and row['split_sides'] == ''          # real replicates on both sides: clear
    row, = pc.contrast(pairs([('T1', 'T', 'T2', 'T', .1), ('C1', 'C', 'T1', 'T', .4), ('C1', 'C', 'T2', 'T', .5)]), 'difference', 'C', 'distance', True, 'reference', halves=halves)
    assert row['verdict'] == 'beyond_split_half_noise' and row['strength'] == 'weak'                # a single control judged on its halves is split-half noise too
    reps = pairs([('C1', 'C', 'C2', 'C', .1), ('C1', 'C', 'C3', 'C', .12), ('C2', 'C', 'C3', 'C', .14),
                  ('C1', 'C', 'T1', 'T', .3), ('C2', 'C', 'T1', 'T', .35), ('C3', 'C', 'T1', 'T', .31)])
    plain, = pc.contrast(reps, 'difference', 'C', 'distance', False, 'both')
    row, = pc.contrast(reps, 'difference', 'C', 'distance', False, 'both', halves=halves)
    assert row['noise'] == pytest.approx(plain['noise']) == pytest.approx(.04)                       # the half pair does not enter the strength's noise
    assert plain['verdict'] == 'beyond_replicate_variation' and plain['strength'] == 'weak' and plain['single_sides'] == 'T' and plain['split_sides'] == ''
    # without any across pair the halves judge nothing: no_replicates, not not_evaluable
    only_halves = pc.half_pairs(pairs([('C1~half1', 'C', 'C1~half2', 'C', .05)]), 'difference')
    row, = pc.contrast(pairs([('T1', 'T', 'T2', 'T', .1)]), 'difference', 'C', 'distance', True, 'reference', halves=only_halves)
    assert row['verdict'] == 'no_replicates'
    row, = pc.contrast(pairs([('T1', 'T', 'T2', 'T', .1), ('C1', 'C', 'T1', 'T', np.nan), ('C1', 'C', 'T2', 'T', np.nan)]), 'difference', 'C', 'distance', True, 'reference', halves=only_halves)
    assert row['verdict'] == 'no_replicates'
    # the halves join the full-depth group only: the equal-depth seeds take none
    full = one.assign(branch='main')
    seeds = pd.concat([one.assign(branch='depth', depth_seed=s) for s in (0, 1)])
    both_halves = pairs([('C1~half1', 'C', 'C1~half2', 'C', .05), ('T1~half1', 'T', 'T1~half2', 'T', .07)]).assign(branch='main')
    objs = []
    for name, frame in (('full', full), ('seeds', seeds), ('halves', both_halves)):
        frame.to_parquet(tmp_path / f'{name}.parquet')
        objs.append(StepInput(name, 'metric_table', tmp_path / f'{name}.parquet', None, {}))
    result = pc.run(StepContext(tmp_path / 'staging', tmp_path / 'scratch', 1, {}), {'pairs': objs[:2], 'halves': objs[2:]},
                    dict(value='difference', reference_condition='C', direction='distance', directional=False, within='both', orientation='reference_to_condition',
                         pairs={}, filter={}, window=0, depth_seed=None, result_key='x'))
    frame = pd.read_parquet(result.files['contrast'])
    verdict = dict(zip(frame.branch + frame.depth_seed.astype(str), frame.verdict))
    assert verdict['mainnan'] == 'beyond_split_half_noise' and {v for k, v in verdict.items() if k.startswith('depth')} == {'no_replicates'}
    # a recovery class judged on split halves alone is read by the side of each verdict and never clear
    common = dict(branch='main', condition='R', margin=.2, evidence='weak: split halves')
    for name, reference, status, strength in (('ref', 'C', 'within_split_half_noise', 'not_clear'), ('trt', 'T', 'beyond_split_half_noise', 'weak')):
        pd.DataFrame([dict(common, reference_condition=reference, verdict=status, strength=strength)]).to_parquet(tmp_path / f'{name}.parquet')
    slot = lambda name: [StepInput(name, 'metric_table', tmp_path / f'{name}.parquet', None, {})]
    status = operator_module('recovery_status').run(StepContext(tmp_path / 'rs', tmp_path / 'scratch', 1, {}), {'to_reference': slot('ref'), 'to_treated': slot('trt')},
                                                    dict(recovery_condition='R', result_key='', window=0, depth_seed=None))
    row = pd.read_parquet(status.files['status']).iloc[0]
    assert row['status'] == 'back_to_reference' and row['strength'] == 'weak'


@pytest.mark.parametrize(('cis_only', 'trans_only', 'recorded'), [(True, False, True), (False, True, False)])
def test_the_two_halves_of_a_sample_hold_every_contact_once_are_balanced_like_the_source_and_repeat_for_a_seed(
        tmp_path, cis_only, trans_only, recorded):
    chrom_bins = {'chr1': 20, 'chr2': 20, 'chr3': 1 if cis_only else 20}
    bins = pd.DataFrame([(c, i * 50000, (i + 1) * 50000) for c, size in chrom_bins.items() for i in range(size)],
                        columns=['chrom', 'start', 'end'])
    pixels = pd.DataFrame([(i, j, 20 + (i * 7 + j) % 13) for i in range(len(bins)) for j in range(i, len(bins))],
                          columns=['bin1_id', 'bin2_id', 'count'])
    source = tmp_path / 'source.cool'
    cooler.create_cooler(str(source), bins, pixels, ordered=True)
    settings = dict(cis_only=cis_only, trans_only=trans_only, ignore_diags=1, mad_max=5.0, min_nnz=2,
                    min_count=0, tol=1e-5, max_iters=500, rescale_marginals=False)
    clr = cooler.Cooler(str(source))
    cooler.balance_cooler(clr, **settings, store=True)
    with clr.open('r+') as group:
        group['bins']['weight'].attrs.update(settings)
    facts = dict(sample='S1', condition='T', replicate=1, binning={'bin_size': 50000},
                 reference={'assembly': 'synth1', 'chroms': [(c, size * 50000) for c, size in chrom_bins.items()]})
    if recorded:
        facts['weights'] = {'weight': settings}

    def split(root, half, **extra):
        ctx = StepContext(root / f'staging{half}', root / f'scratch{half}', 1, {})
        params = dict(half=half, seed=0, chunksize=50, cis_only=False, trans_only=False, mad_max=5.0, ignore_diags=2, min_nnz=10, min_count=0, tol=1e-5,
                      max_iters=2000, rescale_marginals=True, weight='weight', **extra)
        return operator_module('split_half').run(ctx, {'matrix': [StepInput('mat-S1', 'matrix', source, None, facts)]}, params)
    one, two = split(tmp_path, 1, chroms=list(chrom_bins)), split(tmp_path, 2, chroms=list(chrom_bins))
    pix = lambda r: cooler.Cooler(str(r.files['matrix'])).pixels()[:].set_index(['bin1_id', 'bin2_id'])['count']
    whole = cooler.Cooler(str(source)).pixels()[:].set_index(['bin1_id', 'bin2_id'])['count']
    a, b = pix(one).reindex(whole.index, fill_value=0), pix(two).reindex(whole.index, fill_value=0)
    assert (a + b).astype('int64').equals(whole.astype('int64')) and (a > 0).any() and (b > 0).any() and not a.equals(b)    # complementary, not the same draw
    assert abs(a.sum() - whole.sum() / 2) < 0.05 * whole.sum()
    balanced = cooler.Cooler(str(one.files['matrix']))
    expected, _ = cooler.balance_cooler(balanced, **settings, chunksize=50)
    np.testing.assert_allclose(balanced.bins()[:]['weight'], expected)
    assert pix(split(tmp_path / 'again', 1, chroms=list(chrom_bins))).equals(pix(one))                                  # the same seed and chunk size give the same halves
