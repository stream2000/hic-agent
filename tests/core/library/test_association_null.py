"""association_null (stage 3, S3-8): an observed statistic against its spatial null. Synthetic sets and tracks only: a planted
association gives a small p, no association gives a p that is near uniform (and a strongly autocorrelated pair of tracks does not
give the tiny p a plain permutation would), the observed value is the plain statistic, the floor is 1 / (B + 1), a row's p does not
depend on the other rows, and the refusals are loud."""
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepInput
from tests.helpers.library import context, defaults, operator_module, shipped

SIZES = {'chr1': 8_000_000, 'chr2': 6_000_000}
BIN = 10_000
REF = {'assembly': 'synth1', 'chroms': [[c, n] for c, n in SIZES.items()]}


def module():
    return operator_module('association_null')


def params(**changes):
    return defaults(shipped(), 'association_null', **{'statistic': 'match_fraction', **changes})


def write(tmp_path, name, frame, kind='boundary_set', **facts):
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / f'{name}.parquet'
    frame.to_parquet(path)
    return StepInput(name, kind, path, None, {'reference': REF, **facts})


def run(tmp_path, observed, against, universe=None, **changes):
    ctx = context(tmp_path, 'null' + str(len(list(tmp_path.glob('null*')))), references={'synth1': {'chromsizes_lengths': SIZES}})
    inputs = {'observed': observed, 'against': against, **({'universe': universe} if universe else {})}
    out = module().run(ctx, inputs, params(**changes))
    return pd.read_parquet(out.files['association'])


def calls(rng, n, chrom_weights=(0.57, 0.43)):
    """n bins at distinct, irregularly spaced positions on both chromosomes."""
    rows = []
    for (chrom, size), w in zip(SIZES.items(), chrom_weights):
        k = round(n * w)
        starts = np.sort(rng.choice(size // BIN - 2, k, replace=False)) * BIN
        rows.append(pd.DataFrame({'chrom': chrom, 'start': starts, 'end': starts + BIN, 'strength': 1.0, 'evaluable': True}))
    return pd.concat(rows, ignore_index=True)


def peaks_at(frame, rng, keep, extra):
    """Peaks (1.5 kb wide, inside the bin) at a share `keep` of the bins' positions, plus `extra` peaks anywhere."""
    chosen = frame.loc[rng.random(len(frame)) < keep]
    rows = [pd.DataFrame({'chrom': chosen.chrom, 'start': chosen.start + 4000, 'end': chosen.start + 5500})]
    for chrom, size in SIZES.items():
        at = rng.integers(0, size - 2000, extra)
        rows.append(pd.DataFrame({'chrom': chrom, 'start': at, 'end': at + 1500}))
    return pd.concat(rows, ignore_index=True)


def test_a_planted_association_has_a_small_p_and_the_observed_value_is_the_plain_statistic(tmp_path):
    rng = np.random.default_rng(1)
    own = calls(rng, 300)
    peak = peaks_at(own, rng, 0.6, 40)
    row = run(tmp_path, [write(tmp_path, 'a', own, sample='A', condition='c')], [write(tmp_path, 'p', peak, 'peak_set', condition='c')],
              B=499).iloc[0]
    plain = np.mean([((peak.chrom == c) & (peak.start < e) & (peak.end > s)).any() for c, s, e in zip(own.chrom, own.start, own.end)])
    assert row.observed == pytest.approx(plain)
    assert row.p_above == pytest.approx(1 / 500) and row.p_floor == pytest.approx(2 / 500) and row.p == pytest.approx(2 / 500)
    assert row.fold > 3 and row.null_low < row.null_mean < row.null_high and row.B == 499 and row.seed == 0
    assert (row['sample'], row.against, row.statistic, row.method, row.effect_kind) == ('A', 'c', 'match_fraction', 'circular_shift', 'fold')
    assert row.p_below == pytest.approx(1.0)


def test_no_association_gives_a_p_that_is_near_uniform(tmp_path):
    ps = []
    for seed in range(60):
        rng = np.random.default_rng(100 + seed)
        own = calls(rng, 250)
        peak = peaks_at(own, rng, 0.0, 400)
        ps.append(run(tmp_path / f's{seed}', [write(tmp_path / f's{seed}', 'a', own, sample='A')],
                      [write(tmp_path / f's{seed}', 'p', peak, 'peak_set', condition='c')], B=199, alternative='greater').p.iloc[0])
    ps = np.array(ps)
    # a uniform p has a mean of 0.5, a tenth of it below 0.1 and a tenth above 0.9; a wrong null piles up at one end
    assert 0.35 < ps.mean() < 0.65 and (ps < 0.1).mean() < 0.25 and (ps > 0.9).mean() < 0.25 and ps.min() >= 1 / 200


def test_retention_rule_start_within_matches_the_plain_count_and_a_set_is_never_compared_with_itself(tmp_path):
    rng = np.random.default_rng(3)
    a = calls(rng, 200)
    b = a.copy()
    b['start'] += np.where(rng.random(len(b)) < 0.7, BIN, -25 * BIN)     # 70 % of the calls move one bin, the rest far
    b['start'] = b.start.clip(lower=0)
    b['end'] = b.start + BIN
    sets = [write(tmp_path, 'a', a, sample='A', condition='x'), write(tmp_path, 'b', b, sample='B', condition='y')]
    table = run(tmp_path, sets, sets, B=99, match='start_within', tolerance_bins=1)
    assert sorted(zip(table['sample'], table.against_sample)) == [('A', 'B'), ('B', 'A')]
    ab = table.loc[table['sample'] == 'A'].iloc[0]
    starts = {c: np.sort(g.start.to_numpy()) for c, g in b.groupby('chrom')}
    plain = np.mean([np.abs(starts[c] - s).min() <= BIN for c, s in zip(a.chrom, a.start)])
    assert ab.observed == pytest.approx(plain) and ab.n_observed == len(a) and ab.n_against == len(b)
    assert ab.p_above < 0.05 and ab.fold > 2 and ab.tolerance_bins == 1


def test_a_rows_p_does_not_depend_on_the_other_rows_and_the_run_is_reproducible(tmp_path):
    rng = np.random.default_rng(4)
    a, b, c = calls(rng, 150), calls(rng, 150), calls(rng, 150)
    inputs = [write(tmp_path, n, f, sample=n.upper()) for n, f in (('a', a), ('b', b), ('c', c))]
    full = run(tmp_path, inputs, inputs, B=99, match='start_within', tolerance_bins=20)
    alone = run(tmp_path, inputs[:1], inputs[1:2], B=99, match='start_within', tolerance_bins=20)
    again = run(tmp_path, inputs, inputs, B=99, match='start_within', tolerance_bins=20)
    pd.testing.assert_frame_equal(full, again)
    row = full.loc[(full['sample'] == 'A') & (full.against_sample == 'B')].iloc[0]
    assert (row.p, row.null_mean, row.observed) == (alone.p.iloc[0], alone.null_mean.iloc[0], alone.observed.iloc[0])
    assert len(full) == 6 and run(tmp_path, inputs[:1], inputs[1:2], B=99, match='start_within', tolerance_bins=20, seed=5).null_mean.iloc[0] != alone.null_mean.iloc[0]


def test_the_floor_is_one_over_B_plus_one_and_the_two_sides_are_both_written(tmp_path):
    rng = np.random.default_rng(5)
    own = calls(rng, 300)
    peak = peaks_at(own, rng, 1.0, 0)
    for alternative, floor in (('greater', 1 / 100), ('two-sided', 2 / 100)):
        row = run(tmp_path, [write(tmp_path, 'a', own, sample='A')], [write(tmp_path, 'p', peak, 'peak_set', condition='c')],
                  B=99, alternative=alternative).iloc[0]
        assert row.p_floor == pytest.approx(floor) and row.p >= floor - 1e-12 and row.p_above == pytest.approx(1 / 100) and row.B == 99
    assert row.p_below > 0.9


def test_classes_are_rows_of_their_own_with_enrichment_and_depletion(tmp_path):
    rng = np.random.default_rng(6)
    pieces = []
    for chrom, size in SIZES.items():
        edges = np.arange(0, size, 400_000)
        for i, start in enumerate(edges):
            pieces.append((chrom, start, min(start + 400_000, size), 'B2' if i % 3 == 0 else 'B3' if i % 3 == 1 else 'A1'))
    segments = pd.DataFrame(pieces, columns=['chrom', 'start', 'end', 'name'])
    nad = segments.loc[segments.name == 'B2'].copy()          # the annotation lies entirely in B2: B2 enriched, B3 and A1 not
    nad['start'] += 50_000
    nad['end'] -= 50_000
    table = run(tmp_path, [write(tmp_path, 's', segments, 'domain_set', sample='S1')], [write(tmp_path, 'n', nad[['chrom', 'start', 'end']], 'peak_set', condition='NAD')],
                B=199, statistic='overlap_bases', class_column='name')
    by = table.set_index('class')
    assert set(by.index) == {'A1', 'B2', 'B3'} and (table.unit == 'bases').all()
    assert by.loc['B2', 'observed'] == (nad.end - nad.start).sum() and by.loc['B3', 'observed'] == 0
    assert by.loc['B2', 'fold'] > 2 and by.loc['B2', 'p_above'] < 0.02 and by.loc['B3', 'fold'] == 0 and by.loc['B3', 'p_below'] < 0.25
    assert (by.n_observed.loc[['B2', 'B3']] > 0).all() and by.loc['B3', 'p_below'] >= 1 / 200
    one = run(tmp_path, [write(tmp_path, 's', segments, 'domain_set', sample='S1')], [write(tmp_path, 'n', nad[['chrom', 'start', 'end']], 'peak_set', condition='NAD')],
              B=199, statistic='overlap_bases', class_column='name', classes=['B2'])
    assert list(one['class']) == ['B2'] and one.p.iloc[0] == by.loc['B2', 'p']


def smooth(rng, n, width):
    """A strongly autocorrelated track: white noise smoothed by a moving average."""
    return np.convolve(rng.normal(size=n + width), np.ones(width) / width, mode='valid')[:n]


def tracks(tmp_path, seed, shared, width=60):
    rng = np.random.default_rng(seed)
    xs, ys = [], []
    for chrom, size in SIZES.items():
        n = size // BIN
        base = smooth(rng, n, width)
        x = base + shared * smooth(rng, n, width) if shared else smooth(rng, n, width)
        y = (-0.9 * x + 0.3 * smooth(rng, n, width)) if shared else smooth(rng, n, width)
        grid = pd.DataFrame({'chrom': chrom, 'start': np.arange(n) * BIN, 'end': (np.arange(n) + 1) * BIN})
        xs.append(grid.assign(delta=x))
        ys.append(grid.assign(value=y))
    return (write(tmp_path, f'x{seed}', pd.concat(xs, ignore_index=True), 'metric_table', sample='S'),
            write(tmp_path, f'y{seed}', pd.concat(ys, ignore_index=True), 'metric_table'))


def test_track_spearman_a_planted_association_is_found_and_two_autocorrelated_tracks_are_not_called_associated(tmp_path):
    x, y = tracks(tmp_path / 'planted', 1, shared=True)
    row = run(tmp_path / 'planted', [x], [y], statistic='track_spearman', x_column='delta', y_column='value', B=199).iloc[0]
    assert row.observed < -0.5 and row.p_below == pytest.approx(1 / 200) and row.p == pytest.approx(2 / 200)
    assert row.effect_kind == 'difference' and pd.isna(row.fold) and row.difference == pytest.approx(row.observed - row.null_mean)
    assert row.null_low < row.null_mean < row.null_high and (row.unit, row.n_observed) == ('Spearman rho', 1400)
    # independent tracks with long-range structure: a bin-by-bin permutation test would call most of these significant
    ps = []
    for seed in range(40):
        x, y = tracks(tmp_path / f'i{seed}', 50 + seed, shared=False)
        ps.append(run(tmp_path / f'i{seed}', [x], [y], statistic='track_spearman', x_column='delta', y_column='value', B=99).p.iloc[0])
    ps = np.array(ps)
    assert (ps < 0.05).mean() < 0.2 and 0.3 < ps.mean() < 0.75


def test_the_shuffle_in_the_universe_needs_a_universe_and_the_circular_shift_refuses_one(tmp_path):
    rng = np.random.default_rng(8)
    own = calls(rng, 120)
    peak = peaks_at(own, rng, 0.8, 50)
    o, p = [write(tmp_path, 'a', own, sample='A')], [write(tmp_path, 'p', peak, 'peak_set', condition='c')]
    with pytest.raises(ValueError, match='needs the universe'):
        run(tmp_path, o, p, B=9, method='shuffle_in_universe')
    cells = pd.concat([pd.DataFrame({'chrom': c, 'start': np.arange(size // BIN) * BIN, 'end': (np.arange(size // BIN) + 1) * BIN, 'strength': np.nan, 'evaluable': True})
                       for c, size in SIZES.items()], ignore_index=True)
    universe = [write(tmp_path, 'u', cells)]
    with pytest.raises(ValueError, match='does not read it'):
        run(tmp_path, o, p, universe=universe, B=9)
    row = run(tmp_path, o, p, universe=universe, B=99, method='shuffle_in_universe').iloc[0]
    assert row.method == 'shuffle_in_universe' and row.p_above < 0.05 and row.n_dropped_outside_universe == 0


def test_a_set_with_no_evaluable_interval_is_a_row_that_says_so_and_unevaluable_calls_are_left_out(tmp_path):
    rng = np.random.default_rng(9)
    own = calls(rng, 100).assign(evaluable=False)
    peak = peaks_at(own, rng, 0.5, 20)
    row = run(tmp_path, [write(tmp_path, 'a', own, sample='A')], [write(tmp_path, 'p', peak, 'peak_set', condition='c')], B=9).iloc[0]
    assert row.not_evaluable == 'no_observed_intervals' and pd.isna(row.p) and row.p_floor == pytest.approx(1 / 10)
    mixed = calls(rng, 100)
    mixed.loc[:19, 'evaluable'] = False
    row = run(tmp_path, [write(tmp_path, 'm', mixed, sample='M')], [write(tmp_path, 'p', peak, 'peak_set', condition='c')], B=9).iloc[0]
    assert row.n_observed == 80 and row.not_evaluable == ''


def test_one_table_of_several_conditions_sets_is_compared_condition_against_condition(tmp_path):
    """The consensus boundaries of boundary_consensus: one table, a condition column. Each condition is a set named by it, every
    ordered pair of conditions is a row (never a condition with itself), and a condition whose boundaries are kept in the other
    (planted) has a small p, one with its own random positions has not."""
    rng = np.random.default_rng(7)
    a = calls(rng, 80)
    kept = a.loc[rng.random(len(a)) < 0.7]
    c = calls(np.random.default_rng(8), 80)
    table = pd.concat([a.assign(condition='A'), kept.assign(condition='B'), c.assign(condition='C')], ignore_index=True)
    table = table[['chrom', 'start', 'end', 'condition']]
    rows = run(tmp_path, [write(tmp_path, 'cons', table)], [write(tmp_path, 'cons', table)], match='start_within', B=199)
    assert sorted(zip(rows['sample'], rows.against)) == [('A', 'B'), ('A', 'C'), ('B', 'A'), ('B', 'C'), ('C', 'A'), ('C', 'B')]
    assert (rows['sample'] == rows.condition).all() and (rows.against == rows.against_condition).all()
    by = rows.set_index(['sample', 'against'])
    assert by.loc[('B', 'A'), 'observed'] == pytest.approx(1.0) and by.loc[('B', 'A'), 'p'] < 0.05      # B is a subset of A, in place
    assert by.loc[('A', 'C'), 'observed'] < 0.2                                                      # A and C are unrelated: chance level


def _one_bp(rng, n, other_bins=(-1, 0, 1, 2, 5)):
    """Two sets of 1-bp calls (a DI-HMM caller's boundaries): the second keeps 60 % of the first moved by whole bins (-1, 0, 1, 2 or 5
    bins), and has a few calls of its own."""
    first = calls(rng, n)
    first['end'] = first.start + 1
    kept = first.loc[rng.random(len(first)) < 0.6].copy()
    kept['start'] = (kept.start + rng.choice(other_bins, len(kept)) * BIN).clip(lower=0)
    extra = calls(rng, 30)
    second = pd.concat([kept, extra], ignore_index=True)
    second['end'] = second.start + 1
    return first, second


def test_the_null_of_one_bp_calls_has_the_matched_fraction_of_the_pair_table_as_its_observed_value(tmp_path):
    """Q06 (E-wrong): the null widened each call by its own width times the tolerance, so 1-bp DI-HMM calls got +-1 bp where the
    pair table of boundary_consensus gives +-1 bin; the null's observed fraction (0.340) was not the table's (0.436). With the bin
    size given, the tolerance is bins x bin_size, the pair table's, and the observed values are equal."""
    first, second = _one_bp(np.random.default_rng(7), 400)
    sets = [write(tmp_path, 'a', first, sample='A', condition='x'), write(tmp_path, 'b', second, sample='B', condition='y')]
    consensus = operator_module('boundary_consensus')
    for bins in (0, 1, 2):
        table = run(tmp_path / f'bins{bins}', sets, sets, B=19, match='start_within', tolerance_bins=bins, bin_size=BIN)
        row = table.loc[table['sample'] == 'A'].iloc[0]
        matched, share = consensus.compare(first, second, bins * BIN)               # what dihmm_pairs.tsv delivers
        assert row.observed == pytest.approx(share) and row.n_observed == len(first), (bins, row.observed, share)
        assert 0 < share < 1
    # the old rule is what the pair table does not say: own width (1 bp) at +-1 bin
    old = run(tmp_path / 'old', sets, sets, B=19, match='start_within', tolerance_bins=1).iloc[0]
    assert old.observed < consensus.compare(first, second, BIN)[1]


def test_a_bin_wide_call_gets_the_same_tolerance_with_or_without_the_bin_size(tmp_path):
    rng = np.random.default_rng(3)
    a = calls(rng, 200)
    b = a.copy()
    b['start'] = (b.start + rng.choice([-2, -1, 0, 1, 3], len(b)) * BIN).clip(lower=0)
    b['end'] = b.start + BIN
    sets = [write(tmp_path, 'a', a, sample='A', condition='x'), write(tmp_path, 'b', b, sample='B', condition='y')]
    with_size = run(tmp_path / 'with', sets, sets, B=19, match='start_within', tolerance_bins=1, bin_size=BIN)
    without = run(tmp_path / 'without', sets, sets, B=19, match='start_within', tolerance_bins=1)
    assert list(with_size.observed) == list(without.observed) and list(with_size.null_mean) == list(without.null_mean)


def test_the_retention_null_and_the_retention_pair_table_agree_on_the_observed_value_of_calls_of_any_width(tmp_path):
    """The class check beside the one above: a null that re-derives the observed fraction of a delivered table reads the same
    number. replicate_retention takes the width of a call as the bin, so does the null that is given no bin size."""
    first, second = _one_bp(np.random.default_rng(11), 300)
    retention = operator_module('replicate_retention')
    for width in (1, BIN):
        a, b = first.assign(end=first.start + width), second.assign(end=second.start + width)
        sets = [write(tmp_path / f'w{width}', 'a', a, sample='A', condition='x'), write(tmp_path / f'w{width}', 'b', b, sample='B', condition='y')]
        row = run(tmp_path / f'w{width}', sets, sets, B=19, match='start_within', tolerance_bins=1).iloc[0]
        delivered = float((retention.match_counts(a, b, 1 * width) > 0).mean())
        assert row.observed == pytest.approx(delivered)
