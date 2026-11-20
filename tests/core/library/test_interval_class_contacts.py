"""interval_class_contacts (core-set D, G5) against brute-force numpy on a tiny two-chromosome map: the mean O/E of
the ordered bin pairs of two interval classes (XX, XY, YY) per cis distance band and in trans, the shuffled-position
control drawn as documented, one class against the other bins, classes given as regions, the log2 conditions table,
refusals."""
import cooler
import cooltools
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module

common = operator_module('_common')
BIN, SIZES, MASK = 1000, {'c1': 12, 'c2': 10}, 1
OFFSET = {'c1': 0, 'c2': SIZES['c1']}
N = sum(SIZES.values())
CHROM = np.array(['c1'] * SIZES['c1'] + ['c2'] * SIZES['c2'])
VIEW = pd.DataFrame([[c, 0, n * BIN, c] for c, n in SIZES.items()], columns=['chrom', 'start', 'end', 'name'])
# classes: X on c1 bins 1, 2, 5 and c2 bin 3; Y on c1 bins 2, 8 and c2 bins 0, 7 (bin 2 of c1 in both)
X_ROWS = [('c1', 1000, 1500), ('c1', 2500, 3000), ('c1', 5000, 6000), ('c2', 3200, 3300)]
Y_ROWS = [('c1', 2999, 3001), ('c1', 8000, 9000), ('c2', 0, 1000), ('c2', 7000, 8000)]
REFERENCES = {'asmA': {'chromsizes_lengths': {c: n * BIN for c, n in SIZES.items()}}}
PARAMS = dict(chroms=['c1', 'c2'], weight='weight', class_regions=[], distance_bands=[[0, 3000], [3000, -1]],
              trans=True, random_draws=0, random_seed=0, reference_condition=None, depth_seed=None, result_key='t')


def a_map(tmp_path, name, seed):
    rng = np.random.default_rng(seed)
    bins = pd.DataFrame({'chrom': CHROM, 'start': [i * BIN for c in SIZES for i in range(SIZES[c])]})
    bins['end'] = bins.start + BIN
    ii, jj = np.triu_indices(N)
    counts = rng.integers(1, 50, size=len(ii)) + np.where(CHROM[ii] == CHROM[jj], 200 // (1 + jj - ii), 0)
    path = tmp_path / f'{name}.cool'
    cooler.create_cooler(str(path), bins, pd.DataFrame({'bin1_id': ii, 'bin2_id': jj, 'count': counts}))
    weight = rng.uniform(0.5, 1.5, N)
    weight[[4, 16]] = np.nan                         # a bad bin on each chromosome (c1 bin 4, c2 bin 4)
    clr = cooler.Cooler(str(path))
    with clr.open('r+') as h:
        h['bins'].create_dataset('weight', data=weight)
        h['bins/weight'].attrs['ignore_diags'] = MASK
    return path, clr


def run(tmp_path, maps, sets=(X_ROWS, Y_ROWS), spoil_trans=False, **params):
    tmp_path.mkdir(parents=True, exist_ok=True)
    ctx = StepContext(tmp_path / 'out', tmp_path, 1, REFERENCES, 'test')
    ctx.staging.mkdir(parents=True, exist_ok=True)
    matrices, cis, trans, clrs = [], [], [], {}
    for k, (name, condition) in enumerate(maps.items()):
        path, clr = a_map(tmp_path, name, k)
        e = cooltools.expected_cis(clr, view_df=VIEW, smooth=False, aggregate_smoothed=False, ignore_diags=0, nproc=1,
                                   intra_only=True)
        t = cooltools.expected_trans(clr, view_df=VIEW, nproc=1)
        clrs[name] = (clr, e, t)
        if spoil_trans:                  # no trans expected for any chromosome pair
            t = t.assign(**{'balanced.avg': np.nan})
        matrices.append(StepInput(name, 'matrix', path, None, {'sample': name, 'condition': condition, 'reference': {'assembly': 'asmA'}}))
        cis.append(StepInput('e' + name, 'expected_table', common.write_table(ctx, f'e{name}.parquet', e), None, {'source_matrix': name}))
        trans.append(StepInput('t' + name, 'expected_table', common.write_table(ctx, f't{name}.parquet', t), None, {'source_matrix': name}))
    peaks = [StepInput(f's{i}', 'peak_set', common.write_table(ctx, f's{i}.parquet', pd.DataFrame(rows, columns=['chrom', 'start', 'end'])),
                       None, {'set_name': f'set{i}'}) for i, rows in enumerate(sets)]
    out = operator_module('interval_class_contacts').run(
        ctx, {'matrices': matrices, 'expecteds': cis, 'trans_expecteds': trans, 'class_sets': peaks}, dict(PARAMS, **params))
    read = lambda k: common.read_table(out.files[k])[0]
    run.facts = common.read_table(out.files['summary'])[1]
    return read('summary'), read('regions'), read('conditions'), clrs


def oe_matrix(clr, e, t):
    """Dense O/E of the whole map: cis B / expected at |i - j| of the chromosome, trans B / the pair's expected."""
    B = clr.matrix(balance='weight')[:]
    E = np.full((N, N), np.nan)
    for c in SIZES:
        avg = e[e.region1 == c].sort_values('dist')['balanced.avg'].to_numpy()
        lo, n = OFFSET[c], SIZES[c]
        d = np.abs(np.subtract.outer(np.arange(n), np.arange(n)))
        E[lo:lo + n, lo:lo + n] = avg[d]
    v = float(t['balanced.avg'].iloc[0])
    E[np.ix_(CHROM == 'c1', CHROM == 'c2')] = v
    E[np.ix_(CHROM == 'c2', CHROM == 'c1')] = v
    with np.errstate(invalid='ignore', divide='ignore'):
        return B / E


def members(rows):
    m = np.zeros(N, bool)
    for c, s, e in rows:
        for i in range(SIZES[c]):
            m[OFFSET[c] + i] |= i * BIN < e and (i + 1) * BIN > s
    return m


def brute(oe, a, b, contact, lo=None, hi=None):
    """Sum and count of the finite O/E of every ordered pair (i in a, j in b) in the range."""
    i, j = np.meshgrid(np.arange(N), np.arange(N), indexing='ij')
    keep = a[:, None] & b[None, :] & np.isfinite(oe)
    if contact == 'trans':
        keep &= CHROM[i] != CHROM[j]
    else:
        d = np.abs(i - j)
        keep &= (CHROM[i] == CHROM[j]) & (d >= MASK) & (d * BIN >= lo) & ((hi < 0) | (d * BIN < hi))
    return float(oe[keep].sum()), int(keep.sum())


def test_class_pairs_equal_brute_force_per_band_and_trans(tmp_path):
    summary, regions, _, clrs = run(tmp_path, {'A': 'Ctl'})
    oe = oe_matrix(*clrs['A'])
    X, Y = members(X_ROWS), members(Y_ROWS)
    classes = {'XX': (X, X), 'XY': (X, Y), 'YY': (Y, Y)}
    assert len(summary) == 9
    for row in summary.itertuples():
        lo = None if pd.isna(row.low_bp) else int(row.low_bp)
        hi = None if pd.isna(row.high_bp) else int(row.high_bp)
        s, n = brute(oe, *classes[row.metric], row.contact, lo, hi)
        assert row.n_pairs == n and n > 0
        assert row.sum_oe == pytest.approx(s, rel=1e-12)
        assert row.value == pytest.approx(s / n, rel=1e-12)
    # the regions table splits the same sums by chromosome (cis) and chromosome pair (trans)
    xy = regions[regions.metric.eq('XY')]
    assert xy.groupby(['contact', 'low_bp', 'high_bp'], dropna=False).n_pairs.sum().sum() == \
        summary[summary.metric.eq('XY')].n_pairs.sum()


def test_one_class_is_read_against_every_other_bin(tmp_path):
    summary, _, _, clrs = run(tmp_path, {'A': 'Ctl'}, sets=(X_ROWS,), trans=False, distance_bands=[[0, -1]])
    oe = oe_matrix(*clrs['A'])
    X = members(X_ROWS)
    assert set(summary.class_b[summary.metric.eq('XY')]) == {'other'}
    for metric, (a, b) in {'XX': (X, X), 'XY': (X, ~X), 'YY': (~X, ~X)}.items():
        row = summary[summary.metric.eq(metric)].iloc[0]
        s, n = brute(oe, a, b, 'cis', 0, -1)
        assert (row.n_pairs, row.value) == (n, pytest.approx(s / n, rel=1e-12))


def test_classes_given_as_regions(tmp_path):
    regions = ['c1:2,000-5,000', 'c2:0-3000;c1:8000-9000']
    summary, _, _, clrs = run(tmp_path, {'A': 'Ctl'}, sets=(), class_regions=regions, distance_bands=[[0, -1]])
    oe = oe_matrix(*clrs['A'])
    a, b = members([('c1', 2000, 5000)]), members([('c2', 0, 3000), ('c1', 8000, 9000)])
    for contact in ('cis', 'trans'):
        row = summary[summary.metric.eq('XY') & summary.contact.eq(contact)].iloc[0]
        s, n = brute(oe, a, b, contact, 0, -1)
        assert (row.n_pairs, row.value) == (n, pytest.approx(s / n, rel=1e-12))


def test_shuffled_positions_follow_the_documented_draws(tmp_path):
    draws = 7
    summary, _, _, clrs = run(tmp_path, {'A': 'Ctl'}, random_draws=draws, random_seed=3, distance_bands=[[0, -1]], trans=False)
    oe = oe_matrix(*clrs['A'])
    X, Y = members(X_ROWS), members(Y_ROWS)
    rng = np.random.default_rng(3)        # order: draw, class X then Y, chromosome; as many distinct bins per chromosome
    means = {'XX': [], 'XY': [], 'YY': []}
    for _ in range(draws):
        drawn = {}
        for cls, base in (('X', X), ('Y', Y)):
            m = np.zeros(N, bool)
            for c in SIZES:
                lo, n = OFFSET[c], SIZES[c]
                m[lo + rng.choice(n, size=int(base[lo:lo + n].sum()), replace=False)] = True
            drawn[cls] = m
        for metric, (p, q) in {'XX': 'XX', 'XY': 'XY', 'YY': 'YY'}.items():
            s, n = brute(oe, drawn[p], drawn[q], 'cis', 0, -1)
            means[metric].append(s / n)
    for metric, values in means.items():
        row = summary[summary.metric.eq(metric)].iloc[0]
        assert row.n_draws == draws
        assert row.shuffled_mean_oe == pytest.approx(np.mean(values), rel=1e-12)
        r = int(sum(v >= row.value for v in values))
        assert row.n_draws_at_least == r
        assert row.shuffle_p == pytest.approx((r + 1) / (draws + 1))
        assert row.observed_over_shuffled == pytest.approx(row.value / np.mean(values), rel=1e-12)


def test_conditions_table_gives_log2_over_the_reference_condition(tmp_path):
    summary, _, cond, _ = run(tmp_path, {'A': 'Ctl', 'B': 'Trt', 'C': 'Trt'}, reference_condition='Ctl',
                              distance_bands=[[0, -1]])
    for metric in ('XX', 'XY', 'YY'):
        for contact in ('cis', 'trans'):
            part = summary[summary.metric.eq(metric) & summary.contact.eq(contact)].set_index('sample').value
            row = cond[cond.metric.eq(metric) & cond.contact.eq(contact) & cond.condition.eq('Trt')].iloc[0]
            assert row.n_samples == 2
            assert row.value == pytest.approx((part['B'] + part['C']) / 2)
            assert row.log2_vs_reference == pytest.approx(np.log2(row.value / part['A']))


def test_refusals(tmp_path):
    with pytest.raises(ValueError, match='not both'):
        run(tmp_path / 'a', {'A': 'Ctl'}, class_regions=['c1:0-1000'])
    with pytest.raises(ValueError, match='at least two chromosomes'):
        run(tmp_path / 'b', {'A': 'Ctl'}, chroms=['c1'])
    with pytest.raises(ValueError, match='distance band'):
        run(tmp_path / 'c', {'A': 'Ctl'}, distance_bands=[[5000, 2000]])


def test_chromosome_pairs_left_out_of_the_trans_sums_are_recorded_and_the_card_says_how_many(tmp_path):
    """core-set/D G5 F7: a pair without a finite positive trans expected is dropped from the trans sums and counts; the facts
    name it per sample, the summary carries the count on the trans rows, and the card's support text says how many."""
    import importlib.util
    from tests.helpers.library import SET
    summary, _, _, _ = run(tmp_path / 'ok', {'A': 'Ctl'})
    assert run.facts['trans_pairs_skipped'] == {'A': []} and summary.trans_pairs_skipped.dropna().eq(0).all()
    kept, _, _, _ = run(tmp_path / 'cis', {'A': 'Ctl'}, trans=False)
    assert 'trans_pairs_skipped' not in kept and 'trans_pairs_skipped' not in run.facts
    _, _, _, _ = run(tmp_path / 'spoiled', {'A': 'Ctl'}, spoil_trans=True)
    assert run.facts['trans_pairs_skipped'] == {'A': ['c1|c2']}
    spec = importlib.util.spec_from_file_location('class_cards', SET / 'tools' / 'cards.py')
    cards = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cards)
    rows = [{'trans_pairs_skipped': '2'}, {'trans_pairs_skipped': '3'}]
    assert '2–3 chromosome pair(s) per sample left out' in cards._support(rows, {})
    assert cards._support([{'trans_pairs_skipped': '0'}, {'trans_pairs_skipped': ''}], {}) == ''
