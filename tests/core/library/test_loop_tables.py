"""C-LIB-5 loop family on hand-made tables (loop-change-recovery inside structure-change): deduplication and pair retention with
the detector and resolution mix, the one noise rule and classes without a bound, registered loops through one reader, the
verdict rule for single samples and declared pairs, the checks on a list read from outside, the loop size P(s) shows,
anchor-peak grouping, and the distance-decay family. Synthetic tables; the operators are called directly."""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from tests.helpers.library import context, defaults, operator_module, shipped

LIB = shipped()
BEDPE = ['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2']
BIN = 10000
RETENTION = dict(match_tolerance_bins=1, bin_size=BIN, depth_seed=None, result_key='')


def loops(*starts, width=BIN):
    return pd.DataFrame([('chr1', a, a + width, 'chr1', b, b + width) for a, b in starts], columns=BEDPE)


def obj(tmp_path, name, frame, kind='loop_set', **facts):
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / f'{name}.parquet'
    frame.to_parquet(path)
    return SimpleNamespace(path=path, facts=facts, object_id=name, type=kind)


def ctx(tmp_path):
    return SimpleNamespace(staging=tmp_path / 'staging', nproc=1)


# ---- fixed positions and pair retention ---------------------------------------------------------------------

def test_fixed_loops_keep_each_loop_once_and_pair_retention_counts_what_each_sample_keeps_with_its_detector_and_resolution_mix(tmp_path):
    fixed = operator_module('fixed_loops')
    # 0 and 1 are one loop within one bin; 2 is within one bin of 1 but not of the kept 0 -> kept; 3 is far
    kept = fixed.dedup(loops((100000, 500000), (110000, 500000), (120000, 510000), (300000, 900000)), BIN)
    assert list(kept.start1) == [100000, 120000, 300000]
    run = operator_module('loop_pair_retention').run
    calls = [obj(tmp_path, 'a1', loops((100000, 500000), (300000, 900000)), sample='A1', condition='A'),
             obj(tmp_path, 'a2', loops((110000, 500000), (300000, 900000)), sample='A2', condition='A'),
             obj(tmp_path, 'b1', loops((100000, 500000)), sample='B1', condition='B'),
             obj(tmp_path, 'b2', loops(), sample='B2', condition='B')]
    out = run(ctx(tmp_path), {'calls': calls}, RETENTION)
    pairs = pd.read_parquet(out.files['pairs']).set_index(['sample_a', 'sample_b'])
    assert pairs.loc[('A1', 'A2'), 'frac_retained_in_b'] == 1.0 and pairs.loc[('A1', 'B1'), 'frac_retained_in_b'] == 0.5
    assert pairs.loc[('A1', 'B2'), 'frac_retained_in_b'] == 0.0                            # an empty B retains none: a real 0
    assert np.isnan(pairs.loc[('B2', 'A1'), 'frac_retained_in_b']) and 'B2' in pairs.loc[('B2', 'A1'), 'not_evaluable']
    summary = pd.read_parquet(out.files['summary'])
    count = summary.loc[summary.metric.eq('loop_count')].set_index('sample').value
    assert count['A1'] == 2 and count['B2'] == 0                                           # calling ran and found none: a real 0
    length = summary.loc[summary.metric.eq('loop_length_median_bp')].set_index('sample')
    assert np.isnan(length.loc['B2', 'value']) and length.loc['B2', 'not_evaluable'] != ''
    status = pd.read_parquet(out.files['status'])
    assert list(status.loc[status.sample_a.eq('A1') & status.sample_b.eq('B1'), 'retained']) == [True, False]
    # the same median length, but B has a few much longer loops: the upper tail shows what the median does not
    a = loops(*[(100000 * i, 100000 * i + 300000) for i in range(1, 11)])
    b = loops(*[(100000 * i, 100000 * i + 300000) for i in range(1, 8)], *[(100000 * i, 100000 * i + 2000000) for i in range(1, 4)])
    value = pd.read_parquet(run(ctx(tmp_path / 'l'), {'calls': [obj(tmp_path, 'la', a, sample='A1', condition='A'),
                                                               obj(tmp_path, 'lb', b, sample='B1', condition='B')]}, RETENTION).files['summary']
                            ).pivot(index='sample', columns='metric', values='value')
    assert value.loc['A1', 'loop_length_median_bp'] == value.loc['B1', 'loop_length_median_bp'] == 300000
    assert value.loc['B1', 'loop_length_q90_bp'] == np.quantile(np.r_[[300000] * 7, [2000000] * 3], 0.9) > 1000000
    # a sample's count names its detector and resolutions (registered HiCCUPS calls vs cooltools dots), through the deduplication
    registered = dict(detector='HiCCUPS', resolution=[5000, 10000, 25000], derivation=dict(method='registered loop calls'))
    called = dict(derivation=dict(method='cooltools.dots', bin_size=20000))
    deduped = []
    for k, (name, facts) in enumerate((('A1', registered), ('A2', called))):
        one = obj(tmp_path, f'set{k}', loops((100000, 500000)), sample=name, condition='A', **facts)
        done = fixed.run(ctx(tmp_path / f'f{k}'), {'sets': [one]}, dict(RETENTION, result_key='calls'))
        deduped.append(SimpleNamespace(path=done.files['loops'], facts=done.facts['loops'], object_id=f'c{k}', type='loop_set'))
    source = pd.read_parquet(run(ctx(tmp_path / 'src'), {'calls': deduped}, RETENTION).files['summary'])
    source = source.loc[source.metric.eq('loop_count')].set_index('sample').loop_source
    assert source['A1'] == 'HiCCUPS, 5/10/25 kb' and source['A2'] == 'cooltools dots, 20 kb'
    # each sample's resolution mix (merged HiCCUPS lists of 5/10/25 kb) is delivered; the merged count alone does not tell the samples apart
    def mixed(sample, condition, mix):
        rows, at = [], 1_000_000
        for width, n in mix.items():
            for _ in range(n):
                rows.append(('chr1', at, at + width, 'chr1', at + 500_000, at + 500_000 + width))
                at += 1_000_000
        return obj(tmp_path, f'mix-{sample}', pd.DataFrame(rows, columns=BEDPE), sample=sample, condition=condition, loop_source='HiCCUPS')
    out = run(ctx(tmp_path / 'mix'), {'calls': [mixed('C1', 'C', {5000: 2, 10000: 4, 25000: 4}), mixed('T1', 'T', {5000: 1, 25000: 9})]}, RETENTION)
    table = pd.read_parquet(out.files['resolution']).set_index(['sample', 'resolution_bp'])
    assert table.loc[('C1', 5000), 'n_loops'] == 2 and table.loc[('C1', 25000), 'share'] == 0.4
    assert table.loc[('T1', 25000), 'share'] == 0.9 and table.loc[('T1', 25000), 'n_total'] == 10 and ('T1', 10000) not in table.index
    count = pd.read_parquet(out.files['summary'])
    assert count.loc[count.metric.eq('loop_count')].set_index('sample').value.to_dict() == {'C1': 10.0, 'T1': 10.0}


# ---- classes against replicate noise ------------------------------------------------------------------------

def values_table(per_sample):
    return pd.DataFrame([dict(feature_id=f'f{i}', region_id='chr1', sample=s, condition=s[:-1], metric='center_oe', value=v)
                         for s, vals in per_sample.items() for i, v in enumerate(vals)])


def test_the_noise_rule_classes_positions_loops_and_pairs_and_without_a_bound_nothing_is_classed_not_zero(tmp_path):
    noise = operator_module('replicate_noise')
    values = {'R1': np.array([0., 1, 2, np.nan]), 'R2': np.array([0.5, 1, 1, 3])}
    evaluable = np.array([True, True, True, False])
    assert noise.noise_cutoff(values, ['R1', 'R2'], evaluable, 1.0) == 1.0                   # |0-0.5|, 0, |2-1|; the NaN one left out
    assert np.isnan(noise.noise_cutoff(values, ['R1'], evaluable, 0.95))
    delta = np.array([-2., 0.5, 2, 9])
    assert noise.classify(delta, evaluable, 1.0).tolist() == ['weakened', 'within_noise', 'strengthened', 'not_evaluable']
    counts = noise.class_counts(delta, evaluable, 1.0, beyond=True)
    assert (counts['n_weakened'], counts['n_within_noise'], counts['n_strengthened'], counts['n_not_weakened']) == (1, 1, 1, 2)
    assert counts['frac_beyond'] == 2 / 3
    pair_classes = operator_module('pair_classes').run
    params = dict(reference_condition='R', metric='center_oe', log2=True, noise_quantile=0.95, depth_seed=None, result_key='')
    # one replicate on each side: all four across pairs weaken every position
    n, rng = 100, np.random.default_rng(0)
    base = 2 ** rng.normal(1, 0.1, n)
    table = values_table({'R1': base, 'R2': base * 2 ** rng.normal(0, 0.05, n), 'T1': base / 2, 'T2': base / 2 * 2 ** rng.normal(0, 0.05, n)})
    out = pair_classes(ctx(tmp_path / 'a'), {'values': [obj(tmp_path, 'v', table, 'feature_values')]}, params)
    pairs = pd.read_parquet(out.files['pairs'])
    across = pairs.loc[pairs.pair.eq('across')]
    assert len(across) == 4 and (across.frac_weakened == 1).all()
    assert pd.read_parquet(out.files['reading']).reading.tolist() == ['weakened_beyond_replicates']
    consistent = pd.read_parquet(out.files['consistent']).iloc[0]
    assert (consistent.condition, consistent.n_across_pairs, consistent.n_evaluable) == ('T', 4, n)
    assert (consistent.n_weakened_every_pair, consistent.n_strengthened_every_pair, consistent.n_other) == (n, 0, 0)
    # one reference replicate: no spread, so no class is claimed; the change is still described by direction, bound 0
    base = np.linspace(1, 2, 20)
    table = values_table({'R1': base, 'T1': base / 2, 'T2': np.r_[base[:5] * 2, base[5:] / 2]})
    out = pair_classes(ctx(tmp_path / 'b'), {'values': [obj(tmp_path, 'v2', table, 'feature_values')]}, params)
    pairs = pd.read_parquet(out.files['pairs'])
    assert pairs[['n_weakened', 'frac_weakened', 'n_within_noise', 'frac_beyond']].isna().all().all()
    assert set(pd.read_parquet(out.files['positions'])['class']) == {'no_noise_bound'}
    assert pd.read_parquet(out.files['reading']).reading.tolist() == ['no_replicates']
    t2 = pairs.loc[pairs.sample_b.eq('T2')].iloc[0]
    assert (t2.n_increased, t2.n_decreased, t2.direction_bound) == (5, 15, 0.0) and t2.delta_median == -1.0
    coords = pd.DataFrame({'chrom': 'chr1', 'start': [0, 10000, 20000], 'end': [10000, 20000, 30000]})
    own = {s: coords.assign(**{'is': v, 'evaluable': True}).set_index(['chrom', 'start', 'end'])
           for s, v in (('C1', [-1.0, -1.0, -1.0]), ('T1', [-0.5, -0.5, -0.5]), ('T2', [-0.4, -0.6, -0.5]))}
    rows, summary, cutoff = operator_module('compare_positions').compare(coords, {'C': ['C1'], 'T': ['T1', 'T2']}, own, 'C', 0.95)
    assert np.isnan(cutoff) and set(rows['class']) == {'no_noise_bound'}
    assert next(r for r in summary if r['condition'] == 'T' and r['sample'] == '')['median_delta_depth'] == -0.5


# ---- registered loops ----------------------------------------------------------------------------------------

JUICER = ('#chr1\tx1\tx2\tchr2\ty1\ty2\tcolor\n# juicer_tools version 1.22\n'
          '21\t100000\t105000\t21\t300000\t305000\t0,255,255\n'
          '21\t100000\t105000\t22\t300000\t305000\t0,255,255\n'
          '22\t500000\t510000\t22\t900000\t910000\t0,255,255\n')


def registered_matrix(path, text=JUICER, name='S1', **feature):
    path.write_text(text)
    return SimpleNamespace(object_id=name, type='matrix', facts=dict(
        sample=name, condition='C', features={'loop': {'path': str(path), 'algorithm': 'HiCCUPS', **feature}},
        reference={'chroms': [['chr21', 46709983], ['chr22', 50818468]]}))


def test_registered_loops_are_one_loop_set_with_their_detector_whichever_verb_reads_them(tmp_path):
    matrix = registered_matrix(tmp_path / 'merged_loops.bedpe')
    out = operator_module('registered_loop_set').run(ctx(tmp_path / 'a'), {'matrix': [matrix]}, dict(chroms=['chr21']))
    frame = pd.read_parquet(out.files['loops'])      # a named Juicer header, chromosomes without the chr prefix, one trans loop out
    assert frame[BEDPE].values.tolist() == [['chr21', 100000, 105000, 'chr21', 300000, 305000]]
    assert out.facts['loops']['detector'] == 'HiCCUPS' and out.facts['loops']['sample'] == 'S1'
    detector_of = operator_module('loop_detector').detector_of
    assert detector_of(out.facts['loops']) == 'HiCCUPS' and detector_of({'derivation': {'method': 'cooltools.dots'}}) == 'cooltools dots'
    assert detector_of({'derivation': {'external': True}, 'source': 'Rao 2017, cooltools dots at 10 kb'}).startswith('external set')
    # the registered-features reader, the loop set, the interval relations and the feature counts see the same loops
    shared, _, n_in_file = operator_module('_custardpy').registered_features(matrix, 'loop')
    assert n_in_file == 3 and shared.chrom1.tolist() == ['chr21', 'chr22']
    everything = operator_module('registered_loop_set').run(ctx(tmp_path / 'b'), {'matrix': [matrix]}, dict(chroms=[]))
    assert pd.read_parquet(everything.files['loops'])[BEDPE].equals(shared[BEDPE])
    assert operator_module('interval_relations').loop_table(matrix)[BEDPE].equals(shared[BEDPE])
    slots = {k: [] for k in ('boundaries', 'loops', 'domains', 'tads', 'peaks', 'relations')}
    count = lambda m, where: pd.read_parquet(operator_module('feature_summary').run(
        ctx(tmp_path / where), {**slots, 'matrices': m}, dict(label='registered', feature_kinds=['loop'], chroms=[], group_by=[], bins_per_decade=10)
    ).files['summary'])
    table = count([matrix], 'c1')
    assert table.loc[table.metric.eq('loop_count'), 'value'].tolist() == [len(shared)]
    # a registry that holds the resolution as a list, a number or nothing is counted all the same
    two_loops = JUICER.split('21\t100000\t105000\t22')[0] + '22\t500000\t510000\t22\t900000\t910000\t0,255,255\n'
    matrices = [registered_matrix(tmp_path / f'r{i}.bedpe', two_loops, f'S{i}', resolution=res)
                for i, res in enumerate(([5000, 10000, 25000], 10000, None))]
    table = count(matrices, 'c2')
    found = table.loc[table.metric.eq('loop_count')].set_index('sample')
    assert found['value'].tolist() == [2, 2, 2] and found.annotation_resolution_bp.tolist()[:2] == ['5000/10000/25000', '10000']


# ---- the verdict for single samples and declared pairs -------------------------------------------------------

def pair_rows(rows):
    return pd.DataFrame(rows, columns=['sample_a', 'condition_a', 'sample_b', 'condition_b', 'difference'])


def test_a_side_with_one_sample_is_weak_evidence_or_no_replicates_and_declared_pairs_judge_each_sample_against_its_own_control(tmp_path):
    contrast = operator_module('pair_contrast').contrast
    # one control and one treated sample: no threshold, the across value is given, no_replicates
    row, = contrast(pair_rows([('C1', 'C', 'T1', 'T', 0.8)]), 'difference', 'C', 'distance', False, 'both')
    assert row['verdict'] == 'no_replicates' and row['across_min'] == 0.8 and np.isnan(row['margin'])
    # replicates present but a value missing is still not evaluable
    missing = pair_rows([('C1', 'C', 'C2', 'C', np.nan), ('T1', 'T', 'T2', 'T', 0.1), ('C1', 'C', 'T1', 'T', 0.8)])
    assert contrast(missing, 'difference', 'C', 'distance', False, 'both')[0]['verdict'] == 'not_evaluable'
    assert operator_module('recovery_status').status('no_replicates', 'beyond_replicate_variation') == 'no_replicates'
    # a control without any across value (crossed insulation never measures it) is still no_replicates
    assert contrast(pair_rows([('C1', 'C', 'T1', 'T', np.nan)]), 'difference', 'C', 'distance', True, 'reference')[0]['verdict'] == 'no_replicates'
    # one control, two treated: judged against the treated pair, the control's own spread unseen -> a verdict with weak evidence
    row, = contrast(pair_rows([('T1', 'T', 'T2', 'T', .05), ('C1', 'C', 'T1', 'T', .3), ('C1', 'C', 'T2', 'T', .4)]),
                    'difference', 'C', 'distance', False, 'both')
    assert row['verdict'] == 'beyond_replicate_variation' and row['margin'] == pytest.approx(.25) and row['evidence'].startswith('weak')
    # judged against the control replicates alone (crossed insulation), a one-sample condition is weak evidence too
    table = pair_rows([('C1', 'C', 'C2', 'C', .05), ('C1', 'C', 'C3', 'C', .06), ('C2', 'C', 'C3', 'C', .07), ('U1', 'U', 'U2', 'U', .9),
                       ('C1', 'C', 'T1', 'T', .3), ('C2', 'C', 'T1', 'T', .35), ('C3', 'C', 'T1', 'T', .32),
                       ('C1', 'C', 'U1', 'U', .3), ('C2', 'C', 'U1', 'U', .3), ('C1', 'C', 'U2', 'U', .3),
                       ('C2', 'C', 'U2', 'U', .3), ('C3', 'C', 'U1', 'U', .3), ('C3', 'C', 'U2', 'U', .3)])
    rows = {r['condition']: r for r in contrast(table, 'difference', 'C', 'distance', True, 'reference')}
    assert rows['T']['verdict'] == rows['U']['verdict'] == 'beyond_replicate_variation'
    assert rows['T']['evidence'].startswith('weak') and rows['U']['evidence'] == ''
    rows = {r['condition']: r for r in contrast(table.drop(columns=['sample_a', 'sample_b']), 'difference', 'C', 'distance', True, 'reference')}
    assert rows['T']['evidence'].startswith('weak') and rows['U']['evidence'] == ''     # no sample columns: a condition without a within row is the single one
    # a course over single samples says no_replicates, with the numbers
    steps = operator_module('trajectory_steps').run(
        ctx(tmp_path / 'course'), {'pairs': [obj(tmp_path, 'p', pair_rows([('A1', 'A', 'B1', 'B', 0.5), ('B1', 'B', 'C1', 'C', 0.2), ('A1', 'A', 'C1', 'C', 0.4)])
                                               .assign(value_a=1.0, value_b=1.5), 'metric_table')]}, dict(order=['A', 'B', 'C'], depth_seed=None, result_key=''))
    assert set(pd.read_parquet(steps.files['steps']).verdict) == {'no_replicates'}
    assert pd.read_parquet(steps.files['summary']).course.tolist() == ['no_replicates']
    # declared pairs: each treated sample is judged against its own control, so a batch difference in the cross-batch pairs cannot hide the change
    pairs = pair_rows([('C1', 'C', 'C2', 'C', .2), ('T1', 'T', 'T2', 'T', .2), ('C1', 'C', 'T1', 'T', .5),
                       ('C2', 'C', 'T2', 'T', .5), ('C1', 'C', 'T2', 'T', .1), ('C2', 'C', 'T1', 'T', .1)])
    plain, = contrast(pairs, 'difference', 'C', 'distance', False, 'both')
    assert plain['verdict'] == 'within_replicate_variation' and plain['paired'] == ''
    row, = contrast(pairs, 'difference', 'C', 'distance', False, 'both', pairs={'T1': 'C1', 'T2': ['C2']})
    assert row['verdict'] == 'beyond_replicate_variation' and row['paired'] == 'paired' and row['n_across'] == 2
    assert row['margin'] == pytest.approx(.3) and row['pairs'] == 'C1->T1; C2->T2'
    assert row['unpaired_verdict'] == 'within_replicate_variation' and row['unpaired_margin'] == pytest.approx(-.1)
    part, = contrast(pairs, 'difference', 'C', 'distance', False, 'both', pairs={'T1': 'C1'})      # a pair for only one sample: every pair is judged, the row says which has none
    assert part['verdict'] == 'within_replicate_variation' and part['paired'].startswith('unpaired') and 'T2' in part['paired']
    signed = pairs.assign(value_a=[1, 1, 1, 1, 1, 1], value_b=[1, 1, .5, .4, .9, .9])
    row, = contrast(signed, 'difference', 'C', 'distance', False, 'both', pairs={'T1': 'C1', 'T2': 'C2'})
    assert row['paired_direction'] == 'all down' and row['paired_change'] == 'T1 -0.5; T2 -0.6' and row['paired_log2_ratio'] == 'T1 -1; T2 -1.32'
    medians = signed.rename(columns={'value_a': 'level_median_depth', 'value_b': 'median_depth_b'}).assign(a_measured=True)   # the crossed-insulation names count the same
    row, = contrast(medians, 'difference', 'C', 'distance', False, 'both', pairs={'T1': 'C1', 'T2': 'C2'})
    assert row['paired_change'] == 'T1 -0.5; T2 -0.6'
    row, = contrast(medians.assign(a_measured=False), 'difference', 'C', 'distance', False, 'both', pairs={'T1': 'C1', 'T2': 'C2'})
    assert row['paired_change'] == '' and row['paired_direction'] == ''        # sample_a only names the caller: a level of other samples is not donor-matched
    row, = contrast(pairs.drop(columns=['sample_a', 'sample_b']), 'difference', 'C', 'distance', False, 'both', pairs={'T1': 'C1', 'T2': 'C2'})
    assert row['paired'].startswith('unpaired')                                                   # said, not ignored


# ---- a list read from outside and the loop size P(s) shows ---------------------------------------------------------

LONG = (45575000, 64900000)       # a 19 Mb call


def listed(widths, spans, extra=()):
    rows = []
    for k, (w, span) in enumerate(zip(widths, spans)):
        a = 1_000_000 + k * 3_000_000
        rows.append(('chr1', a, a + w, 'chr1', a + span, a + span + w))
    return pd.DataFrame(rows + list(extra), columns=BEDPE)


def test_a_loop_list_read_from_outside_is_checked_for_mixed_resolutions_and_loops_beyond_the_range_and_nothing_is_removed(tmp_path):
    check = operator_module('loop_list_check')

    def run(name, lists):
        done = context(tmp_path, name)
        sets = [obj(done.staging, n, frame, facts=None, **facts) for n, frame, facts in lists]
        out = check.run(done, {'sets': sets}, dict(bin_size=10000, max_distance=2_000_000, match_tolerance_bins=1))
        return pd.read_parquet(out.files['checks']), pd.read_parquet(out.files['flagged'])
    long_loop = [('chr1', LONG[0], LONG[0] + 25000, 'chr1', LONG[1], LONG[1] + 25000)]
    c1 = listed([5000] * 6 + [25000] * 2, [200000] * 6 + [600000] * 2, long_loop)       # mostly 5 kb calls
    t1 = listed([5000] * 2 + [25000] * 6, [200000] * 2 + [600000] * 6, long_loop)       # mostly 25 kb calls; both carry the 19 Mb call
    checks, flagged = run('mixed', [('C1', c1, {'sample': 'C1', 'condition': 'C'}), ('T1', t1, {'sample': 'T1', 'condition': 'T'})])
    said = checks.loc[checks.line.astype(bool)].set_index('check').line
    assert sorted(said.index) == ['every_sample', 'long', 'resolutions']                  # each kind of finding once, every list's detail in the table
    assert len(checks.loc[checks.check.eq('resolutions') & checks.list.ne('')]) == 2
    assert set(flagged.check) == {'long', 'every_sample'} and len(c1) == 9                # the loops are named; the lists are untouched
    clean, nothing = run('clean', [('C1', listed([10000] * 5, [300000] * 5), {'sample': 'C1'}), ('T1', listed([10000] * 4, [250000] * 4), {'sample': 'T1'})])
    assert clean.empty and nothing.empty
    some, _ = run('some', [('C1', listed([10000] * 3, [300000] * 3, [('chr1', LONG[0], LONG[0] + 10000, 'chr1', LONG[1], LONG[1] + 10000)]), {'sample': 'C1'}),
                           ('T1', listed([10000] * 3, [300000] * 3), {'sample': 'T1'})])
    assert set(some.check) == {'long'}                                                    # a long loop in only some samples is not an every-sample finding


def test_the_loop_size_from_p_s_is_the_highest_interior_maximum_of_the_log_log_slope_and_none_at_an_end():
    peak = operator_module('loop_size_from_decay').peak

    def local(mids, slopes):          # combined local slope rows: one per pair of adjacent log bins
        edges = np.sqrt(np.asarray(mids[:-1]) * np.asarray(mids[1:]))
        lo = np.concatenate([[mids[0] ** 2 / edges[0]], edges])
        return pd.DataFrame(dict(low_bp=lo, high_bp=np.asarray(mids) ** 2 / lo, slope=slopes))
    mids = list(np.logspace(4, 7, 31))
    shoulder = [-1.5 + 0.8 * np.exp(-((np.log10(m) - 5.3) ** 2) / 0.05) for m in mids]    # a shoulder near 200 kb
    bp, slope, n, why = peak(local(mids, shoulder), 30000, 3000000)
    assert why == '' and 150000 < bp < 260000 and slope > -0.8 and n >= 3
    bp, _, _, why = peak(local(mids, [-0.5 - 0.1 * i for i in range(len(mids))]), 30000, 3000000)   # no shoulder: the highest is at the low end
    assert np.isnan(bp) and why != ''


# ---- anchor peaks ------------------------------------------------------------------------------------------

def peaks(tmp_path, name, starts, width=1000, **facts):
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / f'{name}.parquet'
    pd.DataFrame(dict(chrom='1', start=starts, end=[s + width for s in starts])).to_parquet(path)
    return SimpleNamespace(path=path, facts=facts, object_id=name, type='peak_set')


def combined(tmp_path, objs):
    out = operator_module('combine_peaks').run(ctx(tmp_path), {'peaks': objs}, dict(rule='reproducible', min_peak_overlap_fraction=0.5))
    return pd.read_parquet(out.files['combined']), out


def split_inputs(tmp_path, n_loops, has_peak_anchor, definitions=('NIPBL',), n_right=(312,), n_input=(312,), flag_condition='external annotation'):
    table = pd.DataFrame([('1', 100000 * (i + 1), 100000 * (i + 1) + BIN, '1', 100000 * (i + 1) + 500000, 100000 * (i + 1) + 500000 + BIN)
                          for i in range(n_loops)], columns=BEDPE)
    positions = obj(tmp_path, 'loops', table)
    rows = [dict(analysis='loop_anchors', chrom='1', start=0, end=1, sample=None, condition='C', right_sample=None, right_condition=flag_condition,
                 right_definition=d, flank_bp=BIN, feature_id=f'{i}:{a}', has_relation=(i in has_peak_anchor and a == 1), distance_bp=np.nan,
                 n_right=nr, n_right_input=ni)
            for d, nr, ni in zip(definitions, n_right, n_input) for i in range(n_loops) for a in (1, 2)]
    flags = obj(tmp_path, 'flags', pd.DataFrame(rows), 'interval_flags')
    ids = list(operator_module('measure_features').feature_ids(table[BEDPE]))
    values = pd.DataFrame([dict(feature_id=ids[i], sample=s, condition=c, metric='center_oe', value=2.0 + (0.1 * i if s == 'T' else 0))
                           for i in range(n_loops) for s, c in (('A1', 'C'), ('A2', 'C'), ('T', 'T'))])
    return dict(positions=[positions], flags=[flags], values=[obj(tmp_path, 'values', values, 'feature_values')])


def split(tmp_path, inputs, **extra):
    params = dict(right_condition='C', right_definition='', reference_condition='C', metric='center_oe', log2=True, n_draws=5, seed=0,
                  depth_seed=None, result_key='loop_strength_anchor') | extra
    return operator_module('split_by_flags').run(ctx(tmp_path), inputs, params)


def test_anchor_peaks_are_combined_per_factor_flanked_by_each_anchors_width_and_split_by_the_peak_set_that_was_read(tmp_path, monkeypatch):
    """The regression: every loop was put in 'no peak at either end' silently, because unrelated peak sets of one condition were
    combined as replicates, the flank was 0, and the condition of the registered peaks was not the control's."""
    rep = lambda name, starts, factor, r: peaks(tmp_path, name, starts, factor=factor, replicate=r, condition='Untreated')
    # two unrelated lists registered as one condition without replicates are not combined: each keeps all its peaks
    nipbl = peaks(tmp_path, 'nipbl', [100000, 300000, 500000], factor='NIPBL', condition='external annotation')
    se = peaks(tmp_path, 'se', [500000, 800000], width=30000, role='super-enhancer annotation', condition='external annotation')
    frame, out = combined(tmp_path / 'a', [nipbl, se])
    assert frame.groupby(['condition', 'definition'], sort=False).size().to_dict() == {
        ('external annotation', 'NIPBL'): 3, ('external annotation', 'super-enhancer annotation'): 2}
    groups = {g['definition']: g for g in out.facts['combined']['groups']}
    assert groups['NIPBL']['n_input'] == 3 and groups['NIPBL']['n_peaks'] == 3
    # replicates of one factor are combined (only the shared peak stays), another factor is not mixed in; one factor keeps the rule name
    objs = [rep('c1', [100000, 300000], 'CTCF', 1), rep('c2', [100200, 700000], 'CTCF', 2), rep('r1', [900000], 'RAD21', 1), rep('r2', [900100], 'RAD21', 2)]
    frame, _ = combined(tmp_path / 'b', objs)
    by = {d: part for d, part in frame.groupby('definition', sort=False)}
    assert sorted(by) == ['CTCF: reproducible', 'RAD21: reproducible'] and list(by['CTCF: reproducible'].start) == [100000] and len(by['RAD21: reproducible']) == 1
    assert set(combined(tmp_path / 'c', objs[:2])[0].definition) == {'reproducible'}
    # the same replicate number twice is not replicates; one peak set keeps the rule name
    twice, _ = combined(tmp_path / 'd', [peaks(tmp_path, 'x', [100000], factor='X', replicate=1, condition='C'),
                                         peaks(tmp_path, 'y', [900000], factor='X', replicate=1, condition='C')])
    assert len(twice) == 2 and twice.definition.nunique() == 2
    alone, _ = combined(tmp_path / 'e', [peaks(tmp_path, 'z', [100000, 200000], condition='external annotation')])
    assert set(alone.definition) == {'reproducible'} and len(alone) == 2
    # two registered peak sets of one condition are told apart by replicate (as combine_peaks names them); a sample's own set keeps its sample
    right_sets = operator_module('overlap_intervals').right_sets
    one = pd.DataFrame(dict(chrom=['chr1'], start=[0], end=[100]))
    assert [next(right_sets(obj(tmp_path, f'p{r}', one, 'peak_set', condition='C', replicate=r)))[:2] for r in (1, 2)] == [('C', 'replicate1'), ('C', 'replicate2')]
    assert next(right_sets(obj(tmp_path, 's', one, 'peak_set', sample='C1', condition='C', replicate=1)))[:2] == ('C', '')
    # the flank is in bins of each anchor's own width, and the peak counts are delivered
    module = operator_module('overlap_intervals')
    monkeypatch.setattr(module, 'chromsizes', lambda ctx, obj, frame=None: pd.Series({'1': 10_000_000}))
    anchors = pd.DataFrame([('1', s, s + w) for s, w in [(1_000_000, 10000), (2_000_000, 25000)]], columns=['chrom', 'start', 'end'])
    left = obj(tmp_path, 'anchors', anchors, 'boundary_set', reference={'assembly': 'x'}, condition='C', sample=None)
    # a peak 12 kb right of the first anchor (1 bin of 10 kb reaches it) and one 45 kb after the second (1 bin of ITS 25 kb width reaches it)
    table, _ = combined(tmp_path / 'f', [peaks(tmp_path, 'pk', [1_012_000, 2_045_000], condition='C')])
    right = obj(tmp_path, 'combined', table, 'peak_set', condition='C', groups=[dict(condition='C', definition='reproducible', n_input=7, n_peaks=2)])
    params = dict(relation='overlap', flank_bins=1, flank_bp=0, min_overlap_bp=1, evaluable_only=False, result_key='t')
    done = module.run(ctx(tmp_path / 'g'), {'left': [left], 'right': [right]}, params)
    flags = pd.read_parquet(done.files['flags'])
    assert list(flags.has_relation) == [True, True] and set(flags.n_right) == {2} and set(flags.n_right_input) == {7}
    assert not pd.read_parquet(module.run(ctx(tmp_path / 'h'), {'left': [left], 'right': [right]}, dict(params, flank_bins=0)).files['flags']).has_relation.any()
    # the split names the peak set it read and the ones it did not; naming another reads that one; an unknown name is an error
    inputs = split_inputs(tmp_path / 'i', 6, {0, 1}, definitions=('NIPBL', 'super-enhancers'), n_right=(312, 46), n_input=(312, 46))
    support = pd.read_parquet(split(tmp_path / 'i', inputs).files['support'])
    assert set(support.right_definition) == {'NIPBL'} and set(support.definitions_not_used) == {'super-enhancers'}
    assert set(support.n_right) == {312} and set(support.flank_bp) == {BIN} and set(support.n_anchors) == {12} and set(support.n_anchors_with_peak) == {2}
    assert support.set_index('group').n_positions.to_dict() == {'both': 0, 'one': 2, 'none': 4}
    other = pd.read_parquet(split(tmp_path / 'i', inputs, right_definition='super-enhancers').files['support'])
    assert set(other.right_definition) == {'super-enhancers'} and set(other.n_right) == {46}
    with pytest.raises(ValueError, match='not one of the right sets'):
        split(tmp_path / 'i', inputs, right_definition='nothing')
    # peaks that declare no condition of the samples are read for every condition; those of another sample condition are an error, not an empty answer
    support = pd.read_parquet(split(tmp_path / 'j', split_inputs(tmp_path / 'j', 6, {0, 1, 2})).files['support']).set_index('group')
    assert support.n_positions.to_dict() == {'both': 0, 'one': 3, 'none': 3} and set(support.right_condition) == {'external annotation'}
    assert support.right_condition_note.iloc[0] != ''
    with pytest.raises(ValueError, match="no peak set has condition 'C'"):
        split(tmp_path / 'k', split_inputs(tmp_path / 'k', 6, {0}, flag_condition='T'))
    own = pd.read_parquet(split(tmp_path / 'l', split_inputs(tmp_path / 'l', 6, {0, 1}, flag_condition='C')).files['support'])
    assert set(own.right_condition_note) == {''} and set(own.right_condition) == {'C'}
    # a group holding every loop: all in 'none'
    every = pd.read_parquet(split(tmp_path / 'm', split_inputs(tmp_path / 'm', 4, set())).files['support']).set_index('group')
    assert every.n_positions.to_dict() == {'both': 0, 'one': 0, 'none': 4}


# ---- distance decay ---------------------------------------------------------------------------------------

def decay_input(path, name, kind, frame, **facts):
    frame.to_parquet(path)
    return SimpleNamespace(path=path, facts=facts, object_id=name, type=kind)


def test_decay_shares_bins_and_ratios_are_read_against_the_control_mean_and_the_declared_pair(tmp_path):
    # P(s) share: the band is summed over chromosomes against their cis totals, ends included
    rows = [dict(sample='C_1', condition='C', region=chrom, distance_bp=d, n_total=10, n_valid=10, raw_sum=c, balanced_sum=0.0, raw_mean=0.0,
                 balanced_mean=0.0, cis_total=sum(counts.values()), probability=c / sum(counts.values()) / 10)
            for chrom, counts in {'chr1': {0: 50, 100000: 30, 500000: 15, 2000000: 5}, 'chr2': {0: 20, 100000: 10, 500000: 10, 2000000: 10}}.items()
            for d, c in counts.items()]
    curve = decay_input(tmp_path / 'a.parquet', 'C_1', 'decay_curve', pd.DataFrame(rows), sample='C_1', condition='C')
    out = LIB.operators['decay_band_fraction'].run(context(tmp_path, 's'), {'curves': [curve]},
                                                  {'slope_ranges': [[100000, 1000000], [1000000, 10000000]], 'depth_seed': None})
    table = pd.read_parquet(out.files['fractions']).set_index('low_bp')
    assert np.isclose(table.loc[100000, 'fraction'], 65 / 150) and table.loc[100000, 'n_distances'] == 2      # (30 + 15 + 10 + 10) / (100 + 50)
    assert np.isclose(table.loc[1000000, 'fraction'], 15 / 150)
    # the bins kept lie in the ratio range, and ratios go to the control mean and to the declared pair
    values = {'C_1': ('C', 1.0), 'C_2': ('C', 3.0), 'T_1': ('T', 4.0), 'T_2': ('T', 8.0)}
    objs = [decay_input(tmp_path / f'{s}.parquet', s, 'decay_sample_bins', pd.DataFrame(
        [dict(sample=s, logbin=k, low_bp=10 ** (k / 10), high_bp=10 ** ((k + 1) / 10), probability=v) for k in (40, 50, 60, 71)]),
        sample=s, condition=c) for s, (c, v) in values.items()]
    kept = LIB.operators['decay_bin_values'].run(context(tmp_path, 's1'), {'logbins': objs}, {'ratio_range': [100000, 10000000], 'depth_seed': None})
    bins = pd.read_parquet(kept.files['values'])
    assert sorted(bins.logbin.unique()) == [50, 60] and set(bins.branch) == {'main'}       # bins 40 (11 kb) and 71 (14 Mb) are outside
    ratio = LIB.operators['decay_ratio'].run(context(tmp_path, 's2'), {'values': [decay_input(tmp_path / 'v.parquet', 'v', 'metric_table', bins)]},
                                            {'reference_condition': 'C', 'pairs': {'T_1': 'C_1', 'T_2': ['C_2']}})
    r = pd.read_parquet(ratio.files['ratios'])
    one = r.loc[r.logbin.eq(50)]
    cond = one.loc[one.condition.eq('T') & one['sample'].eq('')].set_index('against').log2_ratio
    assert np.isclose(cond['control_mean'], np.log2(6.0 / 2.0)) and np.isclose(cond['paired'], (np.log2(4.0) + np.log2(8.0 / 3.0)) / 2)
    t1 = one.loc[one['sample'].eq('T_1')].set_index('against').log2_ratio
    assert np.isclose(t1['control_mean'], np.log2(2.0)) and np.isclose(t1['paired:C_1'], 2.0)
    # declared pairs may name another condition's sample; a missing mate is reported, never quietly dropped
    table = pd.DataFrame([dict(branch='main', logbin=50, low_bp=100000, high_bp=200000, sample=s, condition=c, probability=v)
                          for s, c, v in [('C1', 'C', 1.), ('D1', 'D', 2.), ('T1', 'T', 8.)]])
    out = LIB.operators['decay_ratio'].run(context(tmp_path, 's3'), {'values': [decay_input(tmp_path / 'w.parquet', 'w', 'metric_table', table)]},
                                          {'reference_condition': 'C', 'pairs': {'T1': 'D1', 'D1': ['C1', 'absent']}})
    ratios = pd.read_parquet(out.files['ratios'])
    assert ratios.loc[ratios['sample'].eq('T1') & ratios.against.eq('paired:D1'), 'log2_ratio'].item() == 2.
    missing = ratios.loc[ratios['sample'].eq('D1') & ratios.against.eq('paired:C1/absent')].iloc[0]
    assert np.isnan(missing.log2_ratio) and 'absent' in missing.not_evaluable and out.facts['ratios']['unused_pairs']


def test_a_text_domain_table_with_unprefixed_chromosome_names_is_counted(tmp_path):
    """Arrowhead writes its domains as a text table; on a .hic whose chromosomes are 1..22, X (Rao 2017 hg19) the names
    read back as numbers, and bioframe refused the frame (coverage wave, Arrowhead with -k KR on chr21)."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / 'domains.tsv'
    pd.DataFrame([('21', 100000, 300000), ('21', 500000, 900000)], columns=['chrom', 'start', 'end']).to_csv(path, sep='\t', index=False)
    domains = SimpleNamespace(path=path, facts={'sample': 'S1', 'condition': 'C'}, object_id='d1', type='tad_set')
    slots = {k: [] for k in ('boundaries', 'loops', 'domains', 'peaks', 'relations', 'matrices')}
    out = operator_module('feature_summary').run(ctx(tmp_path / 'c'), {**slots, 'tads': [domains]},
                                                 dict(label='called', feature_kinds=[], chroms=['21'], group_by=[], bins_per_decade=10))
    table = pd.read_parquet(out.files['summary'])
    assert table.loc[table.metric.eq('tad_count'), 'value'].tolist() == [2]


def test_anchor_network_counts_shared_bins_and_transitive_components():
    from tests.helpers.library import operator_module

    graph = operator_module('loop_anchor_networks')
    loops = pd.DataFrame([
        ('chrA', 0, 10, 'chrA', 100, 110),
        ('chrA', 100, 110, 'chrA', 200, 210),
        ('chrA', 210, 220, 'chrA', 300, 310),
        ('chrB', 200, 210, 'chrB', 300, 310),
    ], columns=graph.BEDPE)
    exact = graph.graph_tables(loops, resolution=10, tolerance=0)
    assert exact['anchors'].degree.tolist() == [1, 2, 1, 1, 1, 1, 1]
    assert exact['loops'].component_size.tolist() == [3, 3, 2, 2]
    assert exact['distribution'].values.tolist() == [[2, 2], [3, 1]]
    merged = graph.graph_tables(loops, resolution=10, tolerance=10)
    assert merged['loops'].component_size.tolist() == [4, 4, 4, 2]
    assert merged['components'].n_loops.tolist() == [3, 1]
    assert merged['summary'].largest_component.item() == 4
