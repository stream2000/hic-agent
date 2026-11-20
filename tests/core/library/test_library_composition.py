"""C-LIB-6 library composition and sample QC on small synthetic coolers and tables: distance-band shares and the batch structure they
show against the conditions, registered alignment statistics in four report formats and the batch layout, the replicate pooling rule,
per-chromosome consistency statistics, and external weights that keep the standard diagonal mask."""
import itertools
import math
import shutil

import cooler
import h5py
import numpy as np
import pandas as pd
import pytest
import yaml

from assets.operators._common import read_table, write_table
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import ROOT, SET, SYNTH, SYNTH1, context as fresh, defaults as _defaults, operator_module, shipped

LAYERED = shipped()
matrix_qc, batch_check = LAYERED.operators['matrix_qc'], LAYERED.operators['library_batch_check']


def defaults(name, **changes):
    return _defaults(LAYERED, name, **changes)


def small_cooler(path, pixels, binsize=10_000, bins_per_chrom=(300, 100)):
    """Two chromosomes (3 Mb and 1 Mb at 10 kb); pixels (chrom index, bin i, bin j, count) or trans (a, bin i, b, bin j, count)."""
    names = ['chr1', 'chr2']
    bins = pd.DataFrame([dict(chrom=names[c], start=i * binsize, end=(i + 1) * binsize) for c, n in enumerate(bins_per_chrom) for i in range(n)])
    offset, rows = [0, bins_per_chrom[0]], []
    for p in pixels:
        if len(p) == 4:
            c, i, j, n = p
            rows.append((offset[c] + i, offset[c] + j, n))
        else:
            a, i, b, j, n = p
            rows.append((offset[a] + i, offset[b] + j, n))
    cooler.create_cooler(str(path), bins, pd.DataFrame(rows, columns=['bin1_id', 'bin2_id', 'count']).sort_values(['bin1_id', 'bin2_id']), ordered=True)
    return path


def qc_rows(tmp_path, pixels, **params):
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = small_cooler(tmp_path / 'm.cool', pixels)
    out = matrix_qc.run(fresh(tmp_path, 'qc'), {'matrix': [StepInput('matrix', 'matrix', path, None, {'sample': 'S1', 'condition': 'C'})]}, defaults('matrix_qc', **params))
    table = read_table(out.files['metrics'])[0]
    return table[table.metric.str.startswith('cis_share_')].set_index('metric'), table


def test_distance_band_shares_are_counted_from_the_pixels_by_the_bin_starts(tmp_path):
    pixels = [(0, 5, 5, 10),      # diagonal: distance 0 -> below 20 kb
              (0, 5, 6, 10),      # 10 kb -> below 20 kb
              (0, 5, 7, 20),      # 20 kb -> 20 kb to 100 kb (the edge belongs to the band above)
              (0, 5, 14, 30),     # 90 kb
              (0, 5, 15, 40),     # 100 kb -> 100 kb to 1 Mb
              (0, 0, 120, 50),    # 1.2 Mb -> 1 Mb to 10 Mb
              (1, 2, 50, 20),     # 480 kb on chr2
              (0, 3, 1, 4, 7)]    # trans: not counted in the cis bands
    shares, table = qc_rows(tmp_path / 'a', pixels)
    assert shares.loc['cis_share_lt_20kb', 'numerator'] == 20 and shares.loc['cis_share_20kb_100kb', 'numerator'] == 50
    assert shares.loc['cis_share_100kb_1mb', 'numerator'] == 60 and shares.loc['cis_share_1mb_10mb', 'numerator'] == 50 and shares.loc['cis_share_ge_10mb', 'numerator'] == 0
    assert (shares.denominator == 180).all() and shares.value.sum() == pytest.approx(1.0) and shares.loc['cis_share_lt_20kb', 'value'] == pytest.approx(20 / 180)
    assert table.set_index('metric').loc['cis_fraction', 'value'] == pytest.approx(180 / 187) and shares.bin_size.unique().tolist() == [10000]
    few = [(0, 5, 5, 10), (0, 5, 40, 30), (1, 2, 30, 20)]
    assert (qc_rows(tmp_path / 'b', few)[0].denominator == 60).all()
    only, _ = qc_rows(tmp_path / 'c', few, chroms=['2'])                      # chromosomes asked for, spelled without chr
    assert (only.denominator == 20).all() and only.loc['cis_share_100kb_1mb', 'numerator'] == 20
    with pytest.raises(ValueError, match='not in the matrix'):
        qc_rows(tmp_path / 'd', few, chroms=['chrZ'])
    off, offtable = qc_rows(tmp_path / 'e', [(0, 5, 5, 10)], distance_edges=[])
    assert off.empty and 'cis_fraction' in set(offtable.metric)


# ---- library_batch_check -------------------------------------------------------------------------------------------

def metrics_object(tmp_path, sample, condition, composition, depth=2_000_000):
    folder = tmp_path / sample
    folder.mkdir(exist_ok=True, parents=True)
    names = ['lt_20kb', '20kb_100kb', '100kb_1mb', '1mb_10mb', 'ge_10mb']
    rows = [dict(sample=sample, condition=condition, bin_size=10000, weight='weight', chrom='ALL', metric=f'cis_share_{n}', value=v, numerator=int(v * depth),
                 denominator=depth, definition='') for n, v in zip(names, composition)]
    rows.append(dict(sample=sample, condition=condition, bin_size=10000, weight='weight', chrom='ALL', metric='cis_fraction', value=0.8,
                     numerator=int(0.8 * depth), denominator=depth, definition=''))
    path = folder / 'qc_metrics.parquet'
    pd.DataFrame(rows).to_parquet(path)
    return StepInput('metrics', 'matrix_qc_metrics', path, None, {'sample': sample, 'condition': condition})


HIGH_SHORT = [0.30, 0.20, 0.25, 0.20, 0.05]
LOW_SHORT = [0.12, 0.28, 0.30, 0.24, 0.06]


def nudged(base, k):
    return [v + 0.002 * k * (1 if i % 2 else -1) for i, v in enumerate(base)]


def checked(tmp_path, name, layout, **params):
    depth = params.pop('depth', 2_000_000)
    objs = [metrics_object(tmp_path / name, s, c, comp, depth) for s, c, comp in layout]
    out = batch_check.run(fresh(tmp_path, name), {'metrics': objs}, defaults('library_batch_check', **params))
    table = read_table(out.files['batches'])[0]
    return table[table.level == 'dataset'].iloc[0], table[table.level == 'sample'].set_index('sample')


def test_library_groups_are_flagged_only_when_a_condition_is_split_across_them_and_a_difference_inside_the_counting_noise_is_no_group(tmp_path):
    row, samples = checked(tmp_path, 'follow', [('A1', 'A', nudged(HIGH_SHORT, 0)), ('A2', 'A', nudged(HIGH_SHORT, 1)),
                                                ('B1', 'B', nudged(LOW_SHORT, 0)), ('B2', 'B', nudged(LOW_SHORT, 1))])
    assert row.status == 'groups_follow_conditions' and row.n_groups == 2 and row.min_across > row.max_within
    assert samples.loc['A1', 'library_group'] == samples.loc['A2', 'library_group'] != samples.loc['B1', 'library_group']
    # A3 was made like B's libraries: A's replicates differ more than A differs from B
    row, samples = checked(tmp_path, 'split', [('A1', 'A', nudged(HIGH_SHORT, 0)), ('A2', 'A', nudged(HIGH_SHORT, 1)), ('A3', 'A', nudged(LOW_SHORT, 2)),
                                               ('B1', 'B', nudged(LOW_SHORT, 0)), ('B2', 'B', nudged(LOW_SHORT, 1))])
    assert row.status == 'possible_batch_structure' and samples.loc['A3', 'library_group'] == samples.loc['B1', 'library_group'] != samples.loc['A1', 'library_group']
    assert row.max_replicate > row.min_across
    # a group holding several conditions (two treatments made alike) is described, not flagged, unless asked
    merged = [('C1', 'C', nudged(HIGH_SHORT, 0)), ('C2', 'C', nudged(HIGH_SHORT, 1)), ('T1', 'T', nudged(LOW_SHORT, 0)), ('T2', 'T', nudged(LOW_SHORT, 1)),
              ('W1', 'W', nudged(LOW_SHORT, 2))]
    row, _ = checked(tmp_path, 'merged', merged)
    assert row.status == 'groups_follow_conditions' and 'T, W' in row.detail and row.groups.startswith('L1: C1, C2 | L2: T1, T2, W1')
    assert checked(tmp_path, 'flag', merged, flag_merged=True)[0].status == 'possible_batch_structure'
    # no clean gap, ordinary variation, a difference inside the binomial noise of 1 000 contacts, fewer than three samples
    steps = [[0.30 - 0.01 * k, 0.20 + 0.01 * k, 0.25, 0.20, 0.05] for k in range(5)]
    row, samples = checked(tmp_path, 'gap', [(f'S{k}', 'A' if k < 3 else 'B', v) for k, v in enumerate(steps)])
    assert row.status == 'no_clean_groups' and samples.library_group.eq('').all()
    rng = np.random.default_rng(3)
    row, samples = checked(tmp_path, 'ordinary', [(f'S{k}', 'ABC'[k % 3], list(np.array(HIGH_SHORT) + rng.normal(0, 0.02, 5))) for k in range(10)])
    assert row.status == 'no_clean_groups' and samples.library_group.eq('').all()
    close = [v + (0.02 if i == 0 else -0.02 if i == 1 else 0) for i, v in enumerate(HIGH_SHORT)]
    assert checked(tmp_path, 'noise', [('A1', 'A', nudged(HIGH_SHORT, 0)), ('A2', 'A', nudged(HIGH_SHORT, 0)), ('B1', 'B', close)], depth=1000)[0].status == 'no_clean_groups'
    assert checked(tmp_path, 'few', [('A1', 'A', HIGH_SHORT), ('B1', 'B', LOW_SHORT)])[0].status == 'too_few_samples'
    # a group of treated conditions without the control is described (for the note), only when the control is elsewhere
    shared = [('C1', 'C', nudged(HIGH_SHORT, 0)), ('C2', 'C', nudged(HIGH_SHORT, 1)), ('T1', 'T', nudged(LOW_SHORT, 0)), ('W1', 'W', nudged(LOW_SHORT, 1)), ('X1', 'X', nudged(LOW_SHORT, 2))]
    row, _ = checked(tmp_path, 'note', shared, reference_condition='C')
    assert row.status == 'groups_follow_conditions' and row.note_groups == 'L2: T, W, X' and row.note_reference_group == 'L1' and row.note_features.startswith('cis_share_lt_20kb L2 0.1')
    for name, layout, params in [('with_control', shared, {'reference_condition': 'T'}), ('no_control', shared, {}), ('absent', shared, {'reference_condition': 'Z'}),
                                 ('no_groups', [(f'S{k}', 'ABC'[k % 3], steps[k]) for k in range(5)], {'reference_condition': 'A'})]:
        row, _ = checked(tmp_path, name, layout, **params)
        assert row.note_groups == '' and row.note_reference_group == '', name


# ---- registered alignment statistics and batches ---------------------------------------------------------------------

PAIRTOOLS = ('total\t1000\ntotal_unmapped\t100\ntotal_single_sided_mapped\t100\ntotal_mapped\t800\ntotal_dups\t80\n'
             'total_nodups\t720\ncis\t600\ntrans\t120\npair_types/UU\t700\ncis_1kb+\t500\ncis_20kb+\t400\nsummary/frac_cis\t0.8333\nchrom_freq/chr1/chr1\t300\n')
CUSTARDPY = ('Total Read Pairs                              1,000  100%\nUnmapped Read Pairs                           100   10%\n'
             'Mapped Read Pairs                             800   80%\nPCR Dup Read Pairs                            80    8%\n'
             'No-Dup Read Pairs                             720   72%\nNo-Dup Cis Read Pairs                         600   83.33%\n'
             'No-Dup Trans Read Pairs                       120   16.67%\nNo-Dup Cis Read Pairs >= 20kb                 400   55.56%\n')
JUICER = ('Experiment description: ${about}; Juicer version 1.6\nSequenced Read Pairs:  1,000\n Normal Paired: 600 (60.00%)\n Chimeric Paired: 200 (20.00%)\n'
          ' Unmapped: 100 (10.00%)\nAlignable (Normal+Chimeric Paired): 800 (80.00%)\nUnique Reads: 720 (72.00%)\nPCR Duplicates: 70 (7.00%)\n'
          'Optical Duplicates: 10 (1.00%)\nHi-C Contacts: 720 (72.00% / 90.00%)\n Ligation Motif Present: 300 (30.00% / 37.50%)\n'
          'Inter-chromosomal: 120 (12.00% / 15.00%)\nIntra-chromosomal: 600 (60.00% / 75.00%)\nShort Range (<20Kb): 200 (20.00% / 25.00%)\n'
          'Long Range (>20Kb): 400 (40.00% / 50.00%)\n')
MPAIRSTAT = 'Total_pairs_processed\t1000\t100.0\nUnmapped_pairs\t100\t10.0\nUnique_paired_alignments\t800\t80.0\nReported_pairs\t800\t80.0\n'
MERGESTAT = 'valid_interaction\t800\nvalid_interaction_rmdup\t720\ntrans_interaction\t120\ncis_interaction\t600\ncis_shortRange\t200\ncis_longRange\t400\n'


def library_run(root, samples):
    """library_stats on matrices whose facts are {sample: (condition, alignment_stats records, batch)}."""
    root.mkdir(parents=True, exist_ok=True)
    ctx = StepContext(root / 'out', root, 1, {}, 'test')
    ctx.staging.mkdir(parents=True)
    inputs = []
    for name, (condition, stats, batch) in samples.items():
        facts = {'sample': name, 'condition': condition}
        if stats:
            facts['alignment_stats'] = stats
        if batch is not None:
            facts['batch'] = batch
        inputs.append(StepInput(name, 'matrix', root / f'{name}.cool', None, facts))
    out = LAYERED.operators['library_stats'].run(ctx, {'matrices': inputs}, {})
    return read_table(out.files['library'])[0], read_table(out.files['design'])[0]


def report(root, name, text):
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text)
    return [{'path': str(root / name)}]


def test_every_alignment_statistics_format_gives_the_same_metrics_and_the_batch_layout_says_confounded_partial_or_crossed(tmp_path):
    samples = {'P': ('C', report(tmp_path, 'pairtools.stats.txt', PAIRTOOLS), None), 'G': ('C', report(tmp_path, 'mapping_stats.txt', CUSTARDPY), None),
               'J': ('T', report(tmp_path, 'inter.txt', JUICER), None),
               'H': ('T', report(tmp_path, 's.mpairstat', MPAIRSTAT) + report(tmp_path, 's.mergestat', MERGESTAT), None)}     # HiC-Pro: two files read in order
    library, design = library_run(tmp_path / 'fmt', samples)
    value = library.set_index(['sample', 'metric']).value
    assert dict(library.groupby('sample').format.first()) == {'P': 'pairtools', 'G': 'custardpy', 'J': 'juicer', 'H': 'hicpro'}
    for s in 'PGJH':
        assert value[s, 'total_pairs'] == 1000 and value[s, 'mapped_fraction'] == pytest.approx(0.8) and value[s, 'valid_pairs'] == 720
        assert value[s, 'cis_fraction'] == pytest.approx(600 / 720) and value[s, 'long_range_fraction'] == pytest.approx(400 / 600)
        assert value[s, 'long_short_ratio'] == pytest.approx(2.0)
    assert value['P', 'duplicate_fraction'] == value['G', 'duplicate_fraction'] == value['J', 'duplicate_fraction'] == 0.1       # over mapped pairs
    assert value['H', 'duplicate_fraction'] == pytest.approx(80 / 800)                                                               # HiC-Pro: over valid pairs
    row = library.set_index(['sample', 'metric']).loc[('J', 'duplicate_fraction')]
    assert (row.numerator, row.denominator) == (80, 800) and design.status.tolist() == ['no_batch']           # statistics but no batch: nothing is guessed
    with pytest.raises(ValueError, match='not a recognised alignment statistics report'):
        library_run(tmp_path / 'bad', {'S': ('C', report(tmp_path, 'notes.txt', 'nothing here\n'), None)})

    def layout(name, batches):
        design = library_run(tmp_path / name, {s: (s.split('_')[0], None, b) for s, b in batches.items()})[1]
        return design.loc[design.level.eq('dataset')].iloc[0], design.loc[design.level.eq('pair')].set_index(['condition_a', 'condition_b']).status.to_dict()
    head, pairs = layout('a', {'C_1': 'r1', 'C_2': 'r1', 'T_1': 'r2', 'T_2': 'r2'})         # each condition on its own run: cannot be told apart
    assert head.status == 'confounded' and pairs[('C', 'T')] == 'no_shared_batch' and head.layout == 'r1: C | r2: T'
    head, pairs = layout('b', {'C_1': 'r1', 'T_1': 'r1', 'C_2': 'r2', 'T_2': 'r2'})         # replicate 1 of both on one run, 2 on another: crossed
    assert head.status == 'crossed' and pairs[('C', 'T')] == 'shared_in_every_batch'
    head, pairs = layout('c', {'C_1': 'r1', 'C_2': 'r1', 'T_1': ['r1', 'r2'], 'T_2': 'r1', 'W_1': 'r3', 'W_2': 'r3'})
    assert head.status == 'partial' and pairs[('C', 'W')] == 'no_shared_batch' and pairs[('C', 'T')] == 'some_shared_batch' and pairs[('T', 'C')] == pairs[('C', 'T')]
    head, _ = layout('d', {'C_1': 'r1', 'C_2': None, 'T_1': 'r2'})                           # a sample without a batch is listed, not placed
    assert head.samples_without_batch == 'C_2' and head.n_samples == 2


# ---- replicate pooling rule and per-chromosome consistency ----------------------------------------------------------------

def scc_table(root, name, conditions, values):
    rows = [dict(branch='main', sample_a=s, sample_b=s, chrom='ALL', scc=1.0) for s in conditions]
    for (a, b), v in values.items():
        rows += [dict(branch='main', sample_a=a, sample_b=b, chrom='ALL', scc=v), dict(branch='main', sample_a=b, sample_b=a, chrom='ALL', scc=v)]
    root.mkdir(parents=True, exist_ok=True)
    ctx = StepContext(root / name, root, 1, {}, 'test')
    meta = {'sample_metadata': {s: {'sample': s, 'condition': c} for s, c in conditions.items()}}
    return StepInput(name, 'scc_matrix', write_table(ctx, 'similarity.parquet', pd.DataFrame(rows), meta), None, meta)


def merge_judged(tmp_path, conditions, values):
    ctx = StepContext(tmp_path / 'out', tmp_path, 1, {}, 'test')
    ctx.staging.mkdir(parents=True)
    table = read_table(LAYERED.operators['replicate_merge_check'].run(ctx, {'scc': [scc_table(tmp_path, 'scc', conditions, values)]}, {}).files['check'])[0]
    return table.loc[table.level.eq('sample')].set_index('sample').status.to_dict(), table.loc[table.level.eq('condition')].set_index('condition').status.to_dict()


def agreement_of(tmp_path, values, bins=1):
    rows = [dict(analysis='x', low_bp=b, high_bp=b + 1, sample_a=a, condition_a=values[a][0], sample_b=c, condition_b=values[c][0], value_a=values[a][1],
                 value_b=values[c][1], difference=abs(np.log2(values[c][1] / values[a][1]))) for b in range(bins) for a, c in itertools.combinations(sorted(values), 2)]
    tmp_path.mkdir(parents=True, exist_ok=True)
    ctx = StepContext(tmp_path / 'in', tmp_path, 1, {}, 'test')
    pairs = StepInput('pairs', 'metric_table', write_table(ctx, 'pairs.parquet', pd.DataFrame(rows), {}), None, {'value': 'x'})
    out = StepContext(tmp_path / 'out', tmp_path, 1, {}, 'test')
    out.staging.mkdir(parents=True)
    table = read_table(LAYERED.operators['replicate_agreement'].run(out, {'pairs': [pairs]}, {'result_key': ''}).files['agreement'])[0]
    status = lambda level, by: table.loc[table.level.eq(level)].set_index(by).status.to_dict()
    return status('sample', 'sample'), status('condition', 'condition')


def test_the_pooling_rule_calls_an_outlier_only_when_a_replicate_is_farther_from_its_partner_than_from_another_condition_and_chromosomes_are_read_by_a_sign_test(tmp_path):
    conditions = {'C_R1': 'C', 'C_R2': 'C', 'T_R1': 'T', 'T_R2': 'T', 'W_R1': 'W'}
    base = {pair: 0.80 for pair in itertools.combinations(conditions, 2)}
    # replicate pairs equally alike; C_R1 and T_R1 closer to each other: neither an outlier, but not poolable outright (a symmetric label swap)
    samples, groups = merge_judged(tmp_path / 'a', conditions, {**base, ('C_R1', 'C_R2'): 0.95, ('T_R1', 'T_R2'): 0.95, ('C_R1', 'T_R1'): 0.96})
    assert samples == {'C_R1': 'closer_to_other', 'C_R2': 'consistent', 'T_R1': 'closer_to_other', 'T_R2': 'consistent', 'W_R1': 'no_replicate'}
    assert groups == {'C': 'not_distinct', 'T': 'not_distinct', 'W': 'single_sample'}
    samples, groups = merge_judged(tmp_path / 'b', conditions, {**base, ('C_R1', 'C_R2'): 0.95, ('T_R1', 'T_R2'): 0.70, ('T_R2', 'C_R2'): 0.85})
    assert samples['T_R2'] == samples['T_R1'] == 'outlier' and samples['C_R2'] == 'consistent' and groups['T'] == 'review' and groups['C'] == 'poolable'
    # the same rule on a distance (compartment strength): one treated replicate (0.8) nearer the controls than to its partner (0.5)
    samples, groups = agreement_of(tmp_path / 'c', {'C1': ('C', 1.0), 'C2': ('C', 1.02), 'T1': ('T', 0.8), 'T2': ('T', 0.5)})
    assert samples == {'C1': 'consistent', 'C2': 'consistent', 'T1': 'outlier', 'T2': 'consistent'} and groups == {'C': 'poolable', 'T': 'review'}
    _, groups = agreement_of(tmp_path / 'd', {'C1': ('C', 1.0), 'C2': ('C', 1.01), 'T1': ('T', 1.005), 'T2': ('T', 1.015), 'W1': ('W', 1.5), 'W2': ('W', 1.56)}, bins=2)
    assert groups == {'C': 'not_distinct', 'T': 'not_distinct', 'W': 'poolable'}            # unchanged by treatment: C and T interleave, W is apart
    assert agreement_of(tmp_path / 'e', {'C1': ('C', 1.0), 'C2': ('C', 1.2)})[1] == {'C': 'not_evaluable'}
    # per-chromosome consistency: the two-sided sign test and per-chromosome tables that use each chromosome alone
    import importlib.util
    spec = importlib.util.spec_from_file_location('science_under_test', SET / 'tools' / 'science.py')
    science = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(science)
    assert science.sign_test(6, 6) == 2 / 64 and science.sign_test(5, 5) == 2 / 32 and science.sign_test(0, 6) == science.sign_test(6, 6)
    assert science.sign_test(10, 20) == 1.0 and math.isnan(science.sign_test(0, 0))
    rows = [dict(sample='S', condition='C', region=chrom, distance_bp=d, n_total=100, n_valid=100, raw_sum=scale * 1000.0 / (1 + d / 10_000))
            for chrom, scale in (('19', 1.0), ('20', 2.0)) for d in range(0, 2_000_001, 10_000)]
    curve = pd.DataFrame(rows)
    curve['cis_total'] = curve.groupby('region').raw_sum.transform('sum')
    bins = pd.DataFrame(operator_module('decay_bin_values').chrom_bins(curve, 10))
    a, b = (bins[bins.chrom == c].set_index('logbin').probability for c in ('19', '20'))
    assert (abs(a - b) < 1e-12).all() and len(a) > 5                          # chromosome 20 is chromosome 19 scaled by 2: each is normalised by its own total
    part = curve[curve.region == '19']
    frac = operator_module('decay_band_fraction').band_fractions(part, [[100_000, 1_000_000]])[0]['fraction']
    assert abs(frac - part[(part.distance_bp >= 100_000) & (part.distance_bp <= 1_000_000)].raw_sum.sum() / part.raw_sum.sum()) < 1e-12


# ---- external weights ------------------------------------------------------------------------------------------------

def test_external_weights_without_cooler_balancing_metadata_keep_the_standard_diagonal_mask(tmp_path):
    path = tmp_path / 'external.mcool'
    shutil.copyfile(SYNTH / 'ctrl_rep1.mcool', path)
    internal = '/resolutions/100000'
    with h5py.File(path, 'r+') as h:
        h[internal + '/bins/weight'].attrs['ignore_diags'] = 2
    obj = StepInput('external', 'matrix', path, internal, {'sample': 'external', 'condition': 'control', 'reference': {
        'assembly': 'synth1', 'chroms': [['chrA', 20000000], ['chrB', 16000000]]}})
    references = {'synth1': {'gc': {100000: str(SYNTH1 / 'gc.100000.parquet')}}}

    def run(name, label):
        op = LAYERED.operators[name]
        ctx = StepContext(tmp_path / label, tmp_path, 1, references, 'test')
        ctx.staging.mkdir()
        return op.run(ctx, {'matrix': [obj]}, {k: v['default'] for k, v in op.spec['params'].items() if 'default' in v})
    declared = {name: run(name, name + '-declared') for name in ('contact_decay', 'compartment_call')}
    with h5py.File(path, 'r+') as h:
        del h[internal + '/bins/weight'].attrs['ignore_diags']
    external = {name: run(name, name + '-external') for name in declared}
    for name, slot, columns in [('contact_decay', 'expected', ['balanced.avg', 'count.sum']), ('compartment_call', 'track', ['E1', 'E2', 'E3'])]:
        a, b = (pd.read_parquet(result[name].files[slot]) for result in (declared, external))
        np.testing.assert_allclose(a[columns], b[columns], equal_nan=True)
        assert external[name].stats['settings']['diagonal mask source']             # the source of the mask is recorded with the result
    expected = pd.read_parquet(external['contact_decay'].files['expected'])
    assert expected.loc[expected.dist.lt(2), 'balanced.avg'].isna().all() and expected.loc[expected.dist.ge(2), 'balanced.avg'].notna().any()
