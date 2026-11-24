"""insulation_differential (per-position differential insulation, a test per bin and Benjamini-Hochberg over the tested bins)
against hand arithmetic on tiny synthetic tracks: the Welch and the paired t statistic, p and q of every bin, planted
changes in both directions, the unpaired fallback, the below-minimum row, bins that cannot be tested, the join with the
control boundaries, and the class check that every track-valued family is listed (J)."""
import numpy as np
import pandas as pd
import pytest
import yaml
from scipy import stats

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module, shipped

W = 300
BIN = 100
N_BINS = 8
REFERENCES = {'asmA': {'chromsizes_lengths': {'c1': BIN * N_BINS}}}


def track(tmp_path, sample, condition, depth):
    """A track of one chromosome (8 bins); depth is the insulation depth of each bin (the score is its negative)."""
    frame = pd.DataFrame({'chrom': 'c1', 'start': np.arange(N_BINS) * BIN, 'end': (np.arange(N_BINS) + 1) * BIN})
    frame[f'log2_insulation_score_{W}'] = -np.asarray(depth, float)
    path = tmp_path / f'{sample}.parquet'
    frame.to_parquet(path)
    return StepInput(f'ins-{sample}', 'insulation_track', path, None,
                     {'sample': sample, 'condition': condition, 'replicate': 1, 'reference': {'assembly': 'asmA'}})


def boundaries(tmp_path, bins):
    """The control boundaries' values table: the bins (by index) of the one chromosome."""
    path = tmp_path / 'values.parquet'
    pd.DataFrame({'chrom': 'c1', 'start': [b * BIN for b in bins], 'end': [(b + 1) * BIN for b in bins]}).to_parquet(path)
    return StepInput('vals-1', 'boundary_values', path, None, {'sample': 'A1'})


def run(tmp_path, samples, bins=(), **params):
    """samples: {name: (condition, 8 depths)}; returns (positions, summary)."""
    tracks = [track(tmp_path, s, c, d) for s, (c, d) in samples.items()]
    ctx = StepContext(tmp_path / 'staging', tmp_path, 1, REFERENCES, 'test')
    out = operator_module('insulation_differential').run(
        ctx, {'tracks': tracks, 'values': [boundaries(tmp_path, bins)]},
        {'window': W, 'reference_condition': 'Ctl', 'fdr': 0.05, 'support_fraction': None, 'depth_seed': None, **params})
    return pd.read_parquet(out.files['positions']), pd.read_parquet(out.files['summary'])


def bh(p):
    """Benjamini-Hochberg by hand: sort, scale by m / rank, running minimum from the largest."""
    order = sorted(range(len(p)), key=lambda i: p[i])
    m, q, running = len(p), [0.0] * len(p), 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        running = min(running, p[i] * m / rank)
        q[i] = running
    return q


def test_the_bh_correction_matches_the_textbook_example_and_leaves_missing_values_out():
    module = operator_module('insulation_differential')
    got = module.benjamini_hochberg([0.01, 0.04, 0.03, 0.005])
    assert np.allclose(got, [0.02, 0.04, 0.04, 0.02]) and np.allclose(got, bh([0.01, 0.04, 0.03, 0.005]))
    # a missing p takes no part: m is the number of tested values
    with_gap = module.benjamini_hochberg([0.01, np.nan, 0.04, 0.03, 0.005])
    assert np.isnan(with_gap[1]) and np.allclose(with_gap[[0, 2, 3, 4]], [0.02, 0.04, 0.04, 0.02])
    assert np.allclose(module.benjamini_hochberg([0.9, 0.8]), [0.9, 0.9])      # the correction never goes above 1 or below p


SAMPLES = {   # depths per bin; bin 0 is the hand-worked one, bin 1 a flat one, bin 7 a planted weaker boundary
    'A1': ('Ctl', [1, 5, 5.0, 5, 5, 5, 5, 5.0]),
    'A2': ('Ctl', [3, 5.2, 5.1, 4.9, 5.1, 5.0, 4.8, 5.1]),
    'B1': ('Trt', [5, 5.1, 5.0, 5.2, 5.0, 4.9, 5.1, 3.0]),
    'B2': ('Trt', [7, 4.9, 5.2, 5.0, 4.9, 5.1, 5.0, 3.2]),
    'B3': ('Trt', [9, 5.0, 4.9, 4.8, 5.1, 5.2, 5.0, 2.9]),
}


def test_the_welch_statistic_p_and_q_of_every_bin_are_the_hand_values(tmp_path):
    positions, summary = run(tmp_path, SAMPLES)
    assert len(positions) == N_BINS and set(positions.test) == {'welch_t'} and set(positions.branch) == {'main'}
    first = positions.iloc[0]
    # control depths 1 and 3 (mean 2, variance 2), treated 5, 7, 9 (mean 7, variance 4): se^2 = 2/2 + 4/3
    se2 = 2 / 2 + 4 / 3
    assert first.delta == pytest.approx(5.0) and first.t == pytest.approx(5 / np.sqrt(se2))
    df = se2 ** 2 / ((2 / 2) ** 2 / 1 + (4 / 3) ** 2 / 2)
    assert first.df == pytest.approx(df) and first.p == pytest.approx(2 * stats.t.sf(first.t, df))
    assert (first.n_ref, first.n_cond, first.mean_ref, first.mean_cond) == (2, 3, 2.0, 7.0)
    # every bin against scipy's Welch test, and the q values against the hand BH
    expected = [stats.ttest_ind([SAMPLES[s][1][i] for s in ('B1', 'B2', 'B3')], [SAMPLES[s][1][i] for s in ('A1', 'A2')],
                                equal_var=False) for i in range(N_BINS)]
    assert np.allclose(positions.t, [e.statistic for e in expected]) and np.allclose(positions.p, [e.pvalue for e in expected])
    assert np.allclose(positions.q, bh(list(positions.p)))
    row = summary.iloc[0]
    assert (row.n_tested, row.n_not_tested, row.bh_scope, row.q_threshold) == (N_BINS, 0, 'genome_wide', 0.05)


def test_planted_changes_in_both_directions_are_the_only_positions_called_and_the_counts_say_so(tmp_path):
    rng = np.random.default_rng(3)
    depth = lambda shift: 5 + 0.05 * rng.standard_normal(N_BINS) + shift
    shifts = np.zeros(N_BINS)
    shifts[2], shifts[6] = +2.0, -2.0
    samples = {**{s: ('Ctl', depth(0)) for s in ('A1', 'A2', 'A3')}, **{s: ('Trt', depth(shifts)) for s in ('B1', 'B2', 'B3')}}
    positions, summary = run(tmp_path, samples, bins=[2, 3])
    called = positions[positions.direction.ne('')]
    assert called.start.tolist() == [200, 600] and called.direction.tolist() == ['stronger', 'weaker']
    assert (called.delta.to_numpy() * [1, -1] > 1.9).all() and (called.q < 0.05).all()
    row = summary.iloc[0]
    assert (row.n_significant, row.n_stronger, row.n_weaker) == (2, 1, 1)
    # the join: bins 2 and 3 are control boundaries; bin 2 is called and bin 3 is not
    assert positions[positions.in_control_boundary].control_boundary_id.tolist() == ['c1:200-300', 'c1:300-400']
    assert (row.n_tested_in_control_boundary, row.n_significant_in_control_boundary) == (2, 1)
    assert positions[~positions.in_control_boundary].control_boundary_id.eq('').all()


def test_a_paired_design_is_tested_paired_and_the_form_is_named(tmp_path):
    batch = np.array([0.0, 3.0, 6.0])        # a large batch offset shared by the two members of a pair
    base = np.linspace(4.0, 5.0, N_BINS)
    wobble = np.array([[0.05, -0.03, 0.02], [-0.04, 0.01, 0.03]])
    samples, pairs = {}, {}
    for k in range(3):
        samples[f'A{k + 1}'] = ('Ctl', base + batch[k] + 0.0 * np.arange(N_BINS))
        samples[f'B{k + 1}'] = ('Trt', base + batch[k] + 1.0 + (-1) ** k * 0.1 * (1 + np.arange(N_BINS) % 2))
        pairs[f'B{k + 1}'] = f'A{k + 1}'
    unpaired, _ = run(tmp_path, samples)
    paired_pos, summary = run(tmp_path, samples, pairs=pairs, pair_by='registry')
    assert set(unpaired.test) == {'welch_t'} and set(paired_pos.test) == {'paired_t'}
    d = np.array([samples[f'B{k + 1}'][1] - samples[f'A{k + 1}'][1] for k in range(3)])       # (3, bins)
    expected = stats.ttest_rel(np.array([samples[f'B{k + 1}'][1] for k in range(3)]),
                               np.array([samples[f'A{k + 1}'][1] for k in range(3)]))
    assert np.allclose(paired_pos.delta, d.mean(0)) and np.allclose(paired_pos.t, expected.statistic)
    assert np.allclose(paired_pos.p, expected.pvalue) and (paired_pos.df == 2).all() and (paired_pos.n_cond == 3).all()
    # the batch offset swamps the unpaired variance, so only the paired form calls the shift
    assert unpaired.direction.eq('').all() and paired_pos.direction.eq('stronger').all()
    assert summary.iloc[0].test == 'paired_t' and summary.iloc[0].pair_by == 'registry'


def test_pairs_that_share_a_control_or_leave_a_sample_out_fall_back_to_the_unpaired_form_and_say_so(tmp_path):
    samples = {s: v for s, v in SAMPLES.items()}
    for shared in ({'B1': 'A1', 'B2': 'A1', 'B3': 'A2'}, {'B1': 'A1', 'B2': 'A2'}):
        positions, summary = run(tmp_path, samples, pairs=shared)
        assert set(positions.test) == {'welch_t'} and 'unpaired form is used' in summary.iloc[0].note


def test_fewer_than_two_replicates_is_a_row_with_the_minimum_and_no_positions(tmp_path):
    """One treated sample against two controls: not testable; a second condition with two replicates still is."""
    samples = {**{s: SAMPLES[s] for s in ('A1', 'A2')}, 'B1': SAMPLES['B1'],
               'C1': ('Dox', SAMPLES['B2'][1]), 'C2': ('Dox', SAMPLES['B3'][1])}
    positions, summary = run(tmp_path, samples)
    short = summary[summary.condition.eq('Trt')].iloc[0]
    assert (short.n, short.min_n) == (1, 2)
    assert '2 replicates per condition needed' in short.not_evaluable and '1 given' in short.not_evaluable
    assert pd.isna(short.n_tested) and 'Trt' not in set(positions.condition)
    tested = summary[summary.condition.eq('Dox')].iloc[0]
    assert tested.n_tested == N_BINS and pd.isna(tested.min_n)
    # one control replicate: every condition is short, the table has no position rows
    one_control = {'A1': SAMPLES['A1'], 'B1': SAMPLES['B1'], 'B2': SAMPLES['B2']}
    positions, summary = run(tmp_path, one_control)
    assert len(positions) == 0 and summary.iloc[0].n == 1 and summary.iloc[0].not_evaluable.endswith('1 given')


def test_a_bin_with_too_few_scores_is_not_tested_keeps_its_row_and_takes_no_part_in_the_correction(tmp_path):
    samples = {s: (c, list(d)) for s, (c, d) in SAMPLES.items()}
    for s in ('B1', 'B2'):
        samples[s][1][4] = np.nan                       # one treated score left at bin 4
    samples['A1'][1][5] = samples['A2'][1][5] = 5.0     # no variation anywhere at bin 5 on the control side ...
    for s in ('B1', 'B2', 'B3'):
        samples[s][1][5] = 5.0                          # ... and none on the treated side
    positions, summary = run(tmp_path, samples)
    by_bin = positions.set_index('start')
    assert pd.isna(by_bin.loc[400, 'q']) and 'fewer than 2 evaluable samples' in by_bin.loc[400, 'not_evaluable']
    assert by_bin.loc[400, 'n_cond'] == 1 and by_bin.loc[400, 'direction'] == ''
    assert pd.isna(by_bin.loc[500, 'p']) and 'no variation' in by_bin.loc[500, 'not_evaluable']
    tested = positions.dropna(subset=['p'])
    assert len(tested) == N_BINS - 2 and np.allclose(tested.q, bh(list(tested.p)))
    row = summary.iloc[0]
    assert (row.n_positions, row.n_tested, row.n_not_tested) == (N_BINS, N_BINS - 2, 2)


def test_each_compared_condition_is_corrected_on_its_own_tests(tmp_path):
    samples = {**SAMPLES, 'C1': ('Dox', SAMPLES['B3'][1]), 'C2': ('Dox', SAMPLES['B1'][1])}
    positions, summary = run(tmp_path, samples)
    assert set(summary.condition) == {'Trt', 'Dox'}
    for _, part in positions.groupby('condition'):
        assert np.allclose(part.q, bh(list(part.p)))


def test_the_depth_seed_is_written_when_the_step_runs_on_a_depth_branch(tmp_path):
    positions, summary = run(tmp_path, SAMPLES, depth_seed=2)
    assert set(positions.branch) == {'depth'} and set(positions.depth_seed) == {2} and set(summary.window_bp) == {W}


# The class check (J): "a track-valued measure has no per-position differential test". Every track type an operator
# declares is listed here with the measure that tests it per position, or with the reason none exists yet. Insulation is
# built; the others are open rows for the plan's section 7. A new track type fails the test until it is decided.
PER_POSITION_DIFFERENTIAL = {
    'insulation_track': ('insulation_differential', None),
    'custard_insulation_track': (None, 'the CustardPy multi-scale insulation score, read at fixed boundaries and classed by a fixed '
                                       'threshold (T_ins 0.13); the per-position test of insulation_differential is the same test '
                                       'on another score and would need the CustardPy track per replicate: open'),
    'pc1_track': (None, 'compartment E1 / PC1 per bin across replicates: a per-bin test needs an E1 per replicate with a '
                        'common sign (orientation_agreement); no measure tests it per bin, the switch is read per bin pair of samples '
                        '(compartment_compare): open'),
    'di_track': (None, 'the directionality index per bin, an intermediate of the DI-HMM caller (domains, not a quantity read '
                       'across replicates): not a member'),
    'signal_track': (None, 'processed ChIP / signal intervals: a count model (csaw / edgeR on the reads) is the practice, outside '
                           'the contact-map library: open'),
}


def test_every_track_valued_family_is_listed_with_its_per_position_differential_reading_or_the_reason_it_has_none():
    library = shipped()
    kinds = {kind for kind in library.types if kind.endswith('_track')}
    assert kinds == set(PER_POSITION_DIFFERENTIAL), (
        'decide a per-position differential reading, or write the reason, for each track type of the library: '
        f'{sorted(kinds ^ set(PER_POSITION_DIFFERENTIAL))}')
    for kind, (measure, reason) in PER_POSITION_DIFFERENTIAL.items():
        if measure:
            assert not reason, kind
            spec = yaml.safe_load((library.root / 'measures' / f'{measure}.yaml').read_text())
            steps = yaml.safe_load((library.root / 'fragments' / spec['fragment'] / 'fragment.yaml').read_text())['steps']
            reads = {inp['type'] for step in steps if 'operator' in step
                     for inp in library.operators[step['operator']].spec['inputs'].values()}
            assert kind in reads, f'{measure} does not read {kind}'
        else:
            assert reason and len(reason) > 40, kind
