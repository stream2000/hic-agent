"""chromosome_pair_contacts, chromosome_pair_change and contact_fractions against brute-force numpy on tiny coolers and
tables: the Lieberman-Aiden 2009 chromosome-pair O/E (T_i T_j / 2N), the chromosome sums at every resolution of an
mcool, the pooled change equal to the O/E of the summed matrices, the trans fraction and the 20 kb split, refusals."""
import cooler
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module

CHROMS = {'c1': 400, 'c2': 200, 'c3': 200}
BIN = 100


def bins_of(binsize):
    rows = [(c, s, min(s + binsize, n)) for c, n in CHROMS.items() for s in range(0, n, binsize)]
    return pd.DataFrame(rows, columns=['chrom', 'start', 'end'])


def counts(seed):
    """A symmetric 8 x 8 matrix of raw counts on the 100 bp bins (c1 bins 0-3, c2 4-5, c3 6-7)."""
    rng = np.random.default_rng(seed)
    m = rng.integers(0, 30, size=(8, 8))
    return np.triu(m) + np.triu(m, 1).T


def write_cool(path, matrix, binsize=BIN):
    """The 100 bp matrix, summed to binsize (a multiple of 100), as a cooler."""
    bins = bins_of(binsize)
    fine = bins_of(BIN)
    coarse_of = np.array([bins.index[(bins.chrom == r.chrom) & (bins.start <= r.start) & (bins.end > r.start)][0]
                          for r in fine.itertuples()])
    k = len(bins)
    m = np.zeros((k, k), dtype=np.int64)
    np.add.at(m, (coarse_of[:, None], coarse_of[None, :]), matrix)
    i, j = np.triu_indices(k)
    keep = m[i, j] > 0
    cooler.create_cooler(str(path), bins, pd.DataFrame({'bin1_id': i[keep], 'bin2_id': j[keep], 'count': m[i, j][keep]}),
                         mode='a')
    return str(path)


def matrix_input(tmp_path, name, condition, seed, mcool=False):
    if mcool:
        path = tmp_path / f'{name}.mcool'
        for b in (BIN, 2 * BIN):
            write_cool(f'{path}::/resolutions/{b}', counts(seed), b)
    else:
        path = tmp_path / f'{name}.cool'
        write_cool(path, counts(seed))
    internal = f'/resolutions/{BIN}' if mcool else None
    return StepInput(f'mat-{name}', 'matrix', path, internal, {'sample': name, 'condition': condition})


def ctx_of(tmp_path, sub):
    return StepContext(tmp_path / sub, tmp_path, 1, {}, 'test')


def chrom_matrix(matrix):
    """Brute force: 3 x 3 chromosome sums of the 100 bp matrix."""
    of = np.array([0, 0, 0, 0, 1, 1, 2, 2])
    out = np.zeros((3, 3), dtype=np.int64)
    for a in range(8):
        for b in range(8):
            out[of[a], of[b]] += matrix[a, b] if a <= b else 0
    return out + out.T - np.diag(np.diag(out))


def brute_oe(cm):
    names = list(CHROMS)
    trans = cm.sum(axis=1) - np.diag(cm)
    n = trans.sum() / 2
    return {(names[a], names[b]): cm[a, b] / (trans[a] * trans[b] / (2 * n)) for a in range(3) for b in range(a + 1, 3)}


def pairs_of(tmp_path, mats, chroms=()):
    out = operator_module('chromosome_pair_contacts').run(ctx_of(tmp_path, 'pairs'), {'matrices': mats},
                                                          {'chroms': list(chroms)})
    return out, pd.read_parquet(out.files['pairs']), pd.read_parquet(out.files['chromosomes'])


def test_pair_oe_is_observed_over_ti_tj_over_2n_and_the_chromosome_trans_fraction(tmp_path):
    out, pairs, chroms = pairs_of(tmp_path, [matrix_input(tmp_path, 'A', 'Ctl', 1)])
    cm = chrom_matrix(counts(1))
    want = brute_oe(cm)
    assert len(pairs) == 3
    for r in pairs.itertuples():
        assert r.observed == cm[list(CHROMS).index(r.chrom1), list(CHROMS).index(r.chrom2)]
        assert r.oe == pytest.approx(want[(r.chrom1, r.chrom2)], rel=1e-12)
        assert r.log2_oe == pytest.approx(np.log2(want[(r.chrom1, r.chrom2)]), rel=1e-12)
    # the expected of all pairs adds up to N (1 - sum f_i^2), f_i = T_i / 2N the share of trans read ends
    n = pairs.trans_total.iloc[0]
    f = (cm.sum(axis=1) - np.diag(cm)) / (2 * n)
    assert pairs.expected.sum() == pytest.approx(n * (1 - (f ** 2).sum()), rel=1e-12)
    for i, c in enumerate(CHROMS):
        r = chroms.set_index('chrom').loc[c]
        assert r.cis == cm[i, i] and r.trans == cm[i].sum() - cm[i, i]
        assert r.trans_fraction == pytest.approx(r.trans / (r.cis + r.trans), rel=1e-12)


def test_an_mcool_gives_the_same_sums_as_its_finest_resolution(tmp_path):
    _, coarse, _ = pairs_of(tmp_path, [matrix_input(tmp_path, 'A', 'Ctl', 2, mcool=True)])
    _, fine, _ = pairs_of(tmp_path / 'x', [matrix_input(tmp_path, 'B', 'Ctl', 2)])
    assert coarse.observed.tolist() == fine.observed.tolist()
    np.testing.assert_allclose(coarse.oe, fine.oe, rtol=1e-12)


def test_enrichment_reports_the_coarsest_layer_it_read_for_each_sample(tmp_path):
    multi = matrix_input(tmp_path, 'A', 'Ctl', 2, mcool=True)
    single = matrix_input(tmp_path, 'B', 'Ctl', 3)
    assert cooler.Cooler(multi.uri).binsize == BIN
    out, _, _ = pairs_of(tmp_path, [multi])
    assert out.stats['read_bin_size'] == 2 * BIN
    out, _, _ = pairs_of(tmp_path / 'mixed', [multi, single])
    assert out.stats['read_bin_size'] == {'A': 2 * BIN, 'B': BIN}


def test_cis_distance_bands_and_trans_baselines_use_the_same_bp_squared_scale(tmp_path):
    raw = counts(1)
    matrix = matrix_input(tmp_path, 'A', 'Ctl', 1, mcool=True)
    result = operator_module('cis_trans_probability').run(
        ctx_of(tmp_path, 'probabilities'), {'matrices': [matrix]},
        {'chroms': [], 'cis_chroms': ['c1'], 'cis_distance_bin_width': 200},
    )
    curve = pd.read_parquet(result.files['probabilities'])
    pair_counts = chrom_matrix(raw)
    assert curve.chrom.tolist() == ['c1', 'c1']
    assert curve.distance_mid_bp.tolist() == [100, 300]
    first = int(np.diag(raw[:4, :4], 1).sum())
    second = int(np.diag(raw[:4, :4], 2).sum() + np.diag(raw[:4, :4], 3).sum())
    assert curve.cis_contacts.tolist() == [first, second]
    assert curve.cis_probability.tolist() == pytest.approx([first / 60_000, second / 20_000])
    baselines = pd.read_parquet(result.files['trans_baselines']).set_index('chrom')
    pair_density = [pair_counts[0, 1] / 80_000, pair_counts[0, 2] / 80_000, pair_counts[1, 2] / 40_000]
    assert baselines.loc['c2', 'trans_aggregate'] == pytest.approx((pair_counts[0, 1] + pair_counts[1, 2]) / 120_000)
    assert curve.trans_min.tolist() == pytest.approx([min(pair_density[:2])] * 2)
    assert curve.trans_max.tolist() == pytest.approx([max(pair_density[:2])] * 2)
    assert curve.trans_mean.tolist() == pytest.approx([np.mean(pair_density)] * 2)
    # the highest and the lowest partner are named by the trans probability (contacts per bp^2), the quantity of Fig. 2A
    lengths, names = CHROMS, list(CHROMS)
    for i, chrom in enumerate(names):
        density = {other: pair_counts[i, j] / (lengths[chrom] * lengths[other]) for j, other in enumerate(names) if j != i}
        assert baselines.loc[chrom, 'trans_max_partner'] == max(density, key=density.get)
        assert baselines.loc[chrom, 'trans_min_partner'] == min(density, key=density.get)
        assert baselines.loc[chrom, 'trans_max'] == pytest.approx(max(density.values()))


def test_the_scope_sets_the_marginals_and_two_chromosomes_are_the_minimum(tmp_path):
    _, pairs, _ = pairs_of(tmp_path, [matrix_input(tmp_path, 'A', 'Ctl', 3)], chroms=['c1', 'c2'])
    assert len(pairs) == 1
    # over two chromosomes every trans contact is between them: O/E = 2
    assert pairs.oe.iloc[0] == pytest.approx(2.0)
    with pytest.raises(ValueError, match='at least two'):
        pairs_of(tmp_path / 'one', [matrix_input(tmp_path, 'B', 'Ctl', 3)], chroms=['c1'])
    with pytest.raises(ValueError, match='not in the matrix'):
        pairs_of(tmp_path / 'off', [matrix_input(tmp_path, 'C', 'Ctl', 3)], chroms=['c1', 'c9'])


def test_the_pooled_change_is_the_oe_of_the_summed_matrices(tmp_path):
    mats = [matrix_input(tmp_path, 'A1', 'Ctl', 4), matrix_input(tmp_path, 'A2', 'Ctl', 5),
            matrix_input(tmp_path, 'B1', 'Trt', 6)]
    out, _, _ = pairs_of(tmp_path, mats)
    pairs_in = StepInput('pairs', 'metric_table', out.files['pairs'], None, {})
    got = pd.read_parquet(operator_module('chromosome_pair_change').run(
        ctx_of(tmp_path, 'change'), {'pairs': [pairs_in]}, {'reference_condition': 'Ctl'}).files['change'])
    ctl = brute_oe(chrom_matrix(counts(4)) + chrom_matrix(counts(5)))
    trt = brute_oe(chrom_matrix(counts(6)))
    assert set(got.condition) == {'Trt'} and len(got) == 3
    for r in got.itertuples():
        assert (r.n_samples, r.n_reference_samples) == (1, 2)
        assert r.oe_reference == pytest.approx(ctl[(r.chrom1, r.chrom2)], rel=1e-12)
        assert r.log2_ratio == pytest.approx(np.log2(trt[(r.chrom1, r.chrom2)] / ctl[(r.chrom1, r.chrom2)]), rel=1e-12)
    with pytest.raises(ValueError, match='no samples'):
        operator_module('chromosome_pair_change').run(ctx_of(tmp_path, 'none'), {'pairs': [pairs_in]},
                                                      {'reference_condition': 'Absent'})


def qc_table(tmp_path, name, cis, total, short, cis_an, bin_size):
    path = tmp_path / f'{name}.qc.parquet'
    pd.DataFrame([dict(sample=name, condition='Ctl', bin_size=1000, chrom='ALL', metric='cis_fraction', value=cis / total,
                       numerator=cis, denominator=total),
                  dict(sample=name, condition='Ctl', bin_size=bin_size, chrom='ALL', metric='cis_share_lt_20kb',
                       value=short / cis_an, numerator=short, denominator=cis_an)]).to_parquet(path)
    return StepInput(f'qc-{name}', 'matrix_qc_metrics', path, None, {'sample': name, 'condition': 'Ctl'})


def test_fractions_from_the_matrix_and_the_report_side_by_side_and_no_20kb_split_from_coarse_bins(tmp_path):
    lib = tmp_path / 'library.parquet'
    pd.DataFrame([dict(sample='A', condition='Ctl', metric='cis_fraction', value=0.8, numerator=80.0, denominator=100.0,
                       format='pairtools', source='a.stats'),
                  dict(sample='A', condition='Ctl', metric='long_range_fraction', value=0.75, numerator=60.0,
                       denominator=80.0, format='pairtools', source='a.stats'),
                  dict(sample='A', condition='Ctl', metric='long_short_ratio', value=3.0, numerator=60.0,
                       denominator=20.0, format='pairtools', source='a.stats')]).to_parquet(lib)
    out = operator_module('contact_fractions').run(
        ctx_of(tmp_path, 'fr'),
        {'metrics': [qc_table(tmp_path, 'A', 80, 100, 18, 72, 10000), qc_table(tmp_path, 'B', 70, 100, 10, 60, 1000000)],
         'library': [StepInput('lib', 'metric_table', lib, None, {})]}, {})
    got = pd.read_parquet(out.files['fractions']).set_index(['sample', 'source', 'metric'])
    assert got.loc[('A', 'matrix', 'trans_fraction'), 'value'] == pytest.approx(0.2)
    assert got.loc[('A', 'matrix', 'cis_long_fraction'), 'value'] == pytest.approx(54 / 72)
    assert got.loc[('A', 'matrix', 'cis_long_short_ratio'), 'value'] == pytest.approx(54 / 18)
    assert got.loc[('A', 'report', 'trans_fraction'), 'value'] == pytest.approx(0.2)
    assert got.loc[('A', 'report', 'cis_long_short_ratio'), 'value'] == pytest.approx(3.0)
    assert got.loc[('B', 'matrix', 'trans_fraction'), 'value'] == pytest.approx(0.3)
    coarse = got.loc[('B', 'matrix', 'cis_long_fraction')]
    assert np.isnan(coarse['value']) and 'wider than 10000' in coarse['detail']
    assert 'no report rows' in coarse['detail'] and 'register the statistics report' not in coarse['detail']   # B has no report rows
    assert 'overstate' in got.loc[('A', 'matrix', 'cis_long_fraction'), 'detail']
