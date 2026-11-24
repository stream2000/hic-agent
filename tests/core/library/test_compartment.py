"""C-LIB-1 compartment family (compartment-stratified-domains), on synthetic maps and tables.

E1 axis default and orientation, compartment strength (shared and own grouping, cis and trans) against the
definition, the reference classes and the integer >70% rule, domain O/E against a hand-computed expected,
domain readouts, CustardPy product identity, and pileups identical for any number of cores."""
import json
from pathlib import Path
from types import SimpleNamespace

import cooler
import cooltools
import numpy as np
import pandas as pd
import pytest
import yaml
from cooltools.api.saddle import digitize
from cooltools.lib.common import align_track_with_cooler
from scipy import stats

from hicagent.checks import run_check
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import (SET, SYNTH1, context, defaults, matrix_input, operator_module, shipped, table_input,
                                   write_cooler)

BIN = 100000


# ---- E1 axis and orientation ---------------------------------------------------------------------------------

def table_cols(done):
    return list(pd.read_parquet(done.files['orientation']).columns)


def axis_map(path):
    """chrA of synth1 (the bundled GC table) at 100 kb: a strong difference between the two arms and a weaker
    pattern that follows GC. Per whole chromosome E1 is the arm difference and E2 the A/B axis (GC)."""
    gc = pd.read_parquet(SYNTH1 / 'gc.100000.parquet')
    gc = gc[gc.chrom == 'chrA'].sort_values('start').reset_index(drop=True)
    g = ((gc.GC - gc.GC.mean()) / gc.GC.std()).clip(-2, 2).to_numpy()
    h = np.where(gc.start.to_numpy() < 8000000, 1.0, -1.0)
    return write_cooler(path, {'chrA': len(gc)}, lambda i, j, b: 300 / (1 + (j - i)) * (1 + 0.6 * h[i] * h[j]) * (1 + 0.4 * g[i] * g[j]))


def call_compartments(lib, tmp, path, name, **params):
    values = defaults(lib, 'compartment_call', **{'view': 'chrom', 'chroms': ['chrA'], **params})
    references = {'synth1': {'gc': {BIN: SYNTH1 / 'gc.100000.parquet'}, 'arms': SYNTH1 / 'arms.tsv'}}
    ctx = context(tmp, name, references=references)
    return lib.operators['compartment_call'].run(ctx, {'matrix': [matrix_input(path, chroms=[['chrA', 20000000]])]}, values)


def test_axis_gc_selects_the_strongest_axis_and_moves_its_eigenvalue(tmp_path):
    lib = shipped()
    path = axis_map(tmp_path / 'axis.mcool')
    first = call_compartments(lib, tmp_path, path, 'first', method='cooltools', axis='E1', e1_variance_fraction=True)
    selected = call_compartments(lib, tmp_path, path, 'selected', method='cooltools', axis='gc', e1_variance_fraction=True)
    before, after = pd.read_parquet(first.files['track']), pd.read_parquet(selected.files['track'])
    np.testing.assert_allclose(after.E1, before.E2, equal_nan=True)
    np.testing.assert_allclose(after.E2, before.E1, equal_nan=True)
    assert after.E1.notna().any()
    assert 'e1_withheld' not in selected.facts['track']
    assert selected.facts['track']['eigvec_index'] == {'chrA': 2}
    assert selected.facts['track']['correlation_metric'] == 'spearman'
    eigvals_before, eigvals_after = (pd.read_parquet(out.files['eigvals']) for out in (first, selected))
    assert eigvals_after.eigval1[0] == pytest.approx(eigvals_before.eigval2[0], abs=1e-12)
    from cooltools.lib import numutils

    clr = cooler.Cooler(f"{path}::/resolutions/{BIN}")
    matrix = clr.matrix(balance="weight").fetch("chrA")
    matrix[~np.isfinite(matrix)] = 0
    valid = matrix.sum(axis=0) > 0
    ignore = int(clr._load_attrs("bins/weight").get("ignore_diags", 2))
    for offset in range(1 - ignore, ignore):
        numutils.set_diag(matrix, 1.0, offset)
    oe, *_ = numutils.observed_over_expected(matrix, valid)
    oe = oe[np.ix_(valid, valid)]
    spectrum = np.linalg.eigvalsh(np.clip(oe, 0, np.percentile(oe, 99.9)) - 1)
    denominator = np.dot(spectrum, spectrum)
    for row in (eigvals_before.iloc[0], eigvals_after.iloc[0]):
        assert row.e1_variance_fraction == pytest.approx(row.eigval1 ** 2 / denominator, abs=1e-10)
    track = table_input(selected.files['track'], 'pc1_track', 'selected', **selected.facts['track'])
    output = lib.operators['compartment_orientation'].run(
        context(tmp_path, 'orientation'), {'tracks': [track]}, {'depth_seed': None})
    [row] = pd.read_parquet(output.files['orientation']).itertuples(index=False)
    assert row.chosen_index == 2 and row.sign_set and row.e2_stronger   # by rank: the second computed vector is the stronger one
    # by eigenvalue rank, not by "chosen" and "other": the vector taken (rank 2) is the stronger one, the first computed the weaker
    choice = selected.facts['track']['axis_choice']['chrA']
    assert row.abs_rho_chosen == pytest.approx(selected.facts['track']['gc_correlation']['chrA']['E1'])
    assert row.abs_rho_e2 == pytest.approx(choice['abs_rho']['E2']) == pytest.approx(row.abs_rho_chosen)
    assert row.abs_rho_e1 == pytest.approx(selected.facts['track']['gc_correlation']['chrA']['E2'])
    assert row.abs_rho_e2 > row.abs_rho_e1 and row.strongest_index == 2 and row.axis_reason == 'strongest_rho'


def test_phasing_and_check_agree_on_the_sign_of_a_supplied_vector():
    lib = shipped()
    eigs = operator_module('eigs_cis')
    gc = np.arange(1., 7.)
    e1 = np.array([1., 2., 3., 4., 5., -40.])
    assert stats.pearsonr(e1, gc).statistic < 0
    bins = pd.DataFrame({'chrom': 'chrA', 'start': np.arange(6), 'end': np.arange(1, 7)})
    view = pd.DataFrame([('chrA', 0, 6, 'chrA')], columns=['chrom', 'start', 'end', 'name'])
    track = bins.assign(E1=e1)
    correlations = eigs.gc_correlations(track, bins.assign(GC=gc), view)
    assert correlations['chrA']['E1'] == pytest.approx(stats.spearmanr(e1, gc).statistic)
    kept, withheld = eigs.withhold_e1(track, view, correlations, 'withhold')
    assert not withheld and kept.E1.tolist() == list(e1)
    fields = {'gc_correlation': correlations, 'axis': 'external', 'axis_candidates': 1,
              'correlation_metric': 'spearman'}
    store = SimpleNamespace(get=lambda oid: {'facts': {k: {'value': v, 'source': 'engine'} for k, v in fields.items()}})
    result = run_check(lib, 'pc1_orientation', {'track': ['supplied']}, {}, store)
    assert result['result'] == 'pass'
    [verdict] = result['verdicts']
    assert verdict['measured']['candidates'] == 1
    assert verdict['measured']['E1'] == pytest.approx(stats.spearmanr(e1, gc).statistic)
    assert str(verdict['measured']['E1'])[:3] in result['line'] and verdict['measured']['region'] in result['summary']


# ---- compartment strength ------------------------------------------------------------------------------------

def checkerboard_map(path, amplitude, trans_amplitude=None, bins=24, seed=4, near=None):
    """Two chromosomes with the same A/B bin pattern (s = +-1): count = 1000/(1+d) (1 + a s_i s_j) in cis and
    300 (1 + t s_i s_j) between chromosomes; with near, the cis pattern only below near bins apart. Returns the map
    and the E1 track (s with a distinct magnitude per bin)."""
    rng = np.random.default_rng(seed)
    s = rng.permutation(np.r_[np.ones(bins // 2), -np.ones(bins // 2)])
    e1 = s * (1 + rng.uniform(0, 1, bins))
    trans_amplitude = amplitude if trans_amplitude is None else trans_amplitude

    def counts(i, j, b):
        si, sj = np.tile(s, 2)[i], np.tile(s, 2)[j]
        same = b.chrom.cat.codes.to_numpy()[i] == b.chrom.cat.codes.to_numpy()[j]
        cis = amplitude * (np.abs(j - i) < near if near else 1)
        return np.where(same, 1000 / (1 + np.abs(j - i)) * (1 + cis * si * sj), 300 * (1 + trans_amplitude * si * sj))
    write_cooler(path, {'chrA': bins, 'chrB': bins}, counts)
    track = pd.concat([pd.DataFrame({'chrom': c, 'start': np.arange(bins) * BIN, 'end': (np.arange(bins) + 1) * BIN, 'E1': e1, 'E2': 0.})
                       for c in ('chrA', 'chrB')], ignore_index=True)
    track.to_parquet(Path(path).with_suffix('.track.parquet'))
    return Path(path).with_suffix('.track.parquet')


def strengths(lib, tmp, name, amplitude, trans_amplitude=None, **params):
    """(cis strength, trans strength, own-grouping strength, metrics table of the cis saddle) of a checkerboard map."""
    path = Path(tmp) / f'{name}.mcool'
    track = checkerboard_map(path, amplitude, trans_amplitude)
    matrix = matrix_input(path, sample=name, chroms=[['chrA', 2400000], ['chrB', 2400000]])
    reference = table_input(track, 'pc1_track', 'ref', sample=name, members=[name])
    saddle = dict(n_groups=6, corner_bins=1, view='chrom', chroms=['chrA', 'chrB'], **params)
    out = {}
    for kind in ('cis', 'trans'):
        expected = lib.operators['expected'].run(context(tmp, f'{name}-exp-{kind}'), {'matrix': [matrix]},
                                                 defaults(lib, 'expected', contact_type=kind, chroms=['chrA', 'chrB']))
        e = StepInput(f'e-{kind}', 'expected_table', expected.files['expected'], None, {'contact_type': kind})
        for grouping in ('shared', 'own') if kind == 'cis' else ('shared',):
            done = lib.operators['saddle'].run(context(tmp, f'{name}-{kind}-{grouping}'), {
                'matrix': [matrix], 'expected': [e], 'reference_track': [reference]},
                defaults(lib, 'saddle', contact_type=kind, grouping=grouping, **saddle))
            out[kind, grouping] = pd.read_parquet(done.files['metrics']).set_index('metric').value
            if (kind, grouping) == ('cis', 'shared'):
                out['cells'] = pd.read_parquet(done.files['cells'])
    return out


def test_compartment_strength_rises_with_the_planted_checkerboard_and_is_the_definition(tmp_path):
    lib = shipped()
    weak, strong, none = (strengths(lib, tmp_path, n, a) for n, a in (('weak', 0.2), ('strong', 0.8), ('none', 0.0)))
    cis = lambda m: m['cis', 'shared']['compartment_strength']
    assert cis(strong) > cis(weak) > cis(none)
    assert cis(none) == pytest.approx(1.0, abs=0.1) and cis(strong) > 1.5
    # strength = (AA + BB) / (AB + BA) over the extreme groups of the O/E, recomputed from the delivered cells
    cells = strong['cells'].set_index(['group_i', 'group_j'])
    last = int(cells.index.get_level_values(0).max()) - 1          # the first and last groups are out of range
    inside = lambda i, j: cells.loc[(i, j)]
    aa, bb, ab, ba = inside(last, last), inside(1, 1), inside(last, 1), inside(1, last)
    by_hand = ((aa['sum'] + bb['sum']) / (aa['count'] + bb['count'])) / ((ab['sum'] + ba['sum']) / (ab['count'] + ba['count']))
    assert by_hand == pytest.approx(cis(strong), rel=1e-6)
    # a sample grouped by its own E1 (here the same track) reads the same strength, under its own metric name
    assert strong['cis', 'own']['compartment_strength_own_e1'] == pytest.approx(cis(strong))


def test_trans_strength_follows_the_checkerboard_between_chromosomes_not_within_them(tmp_path):
    lib = shipped()
    a = strengths(lib, tmp_path, 'cis-only', amplitude=0.8, trans_amplitude=0.0)
    b = strengths(lib, tmp_path, 'trans-too', amplitude=0.0, trans_amplitude=0.8)
    trans = lambda m: m['trans', 'shared']['compartment_strength_trans']
    assert trans(a) == pytest.approx(1.0, abs=0.1) and trans(b) > 1.5
    assert a['cis', 'shared']['compartment_strength'] > 1.5
    assert b['cis', 'shared']['compartment_strength'] == pytest.approx(1.0, abs=0.1)


@pytest.mark.parametrize('grouping', ['shared', 'own'])
@pytest.mark.parametrize('drop_track_na', [False, True])
def test_saddle_groups_with_different_bad_bins(tmp_path, monkeypatch, grouping, drop_track_na):
    lib = shipped()
    saddle = lib.operators['saddle'].run
    track = pd.read_parquet(checkerboard_map(tmp_path / 'pool.mcool', 0.8))
    # The selected chromosome has a known range, distinct from the track outside the view.
    track['E1'] = np.r_[np.arange(24), np.arange(24) + 100.].astype(float)
    track.loc[8, 'E1'] = np.nan
    track_path = tmp_path / 'grouping.parquet'
    track.to_parquet(track_path)
    n_groups, qrange = 6, (0.05, 0.95)
    selected = track.loc[track.chrom.eq('chrA'), ['chrom', 'start', 'end', 'E1']]
    pooled_groups, pooled_edges = digitize(selected, n_groups, qrange=qrange)
    observed_edges, observed_groups = [], []

    def record_edges(*args, **kwargs):
        groups, edges = digitize(*args, **kwargs)
        observed_edges.append(edges)
        return groups, edges

    original_saddle = cooltools.saddle

    def record_groups(clr, expected, groups, *args, **kwargs):
        observed_groups.append(groups.loc[groups.chrom.eq('chrA')].iloc[:, 3].to_numpy())
        return original_saddle(clr, expected, groups, *args, **kwargs)

    monkeypatch.setitem(saddle.__globals__, 'digitize', record_edges)
    monkeypatch.setattr(cooltools, 'saddle', record_groups)
    for name, bad in [('first', [0, 1, 2]), ('second', [21, 22, 23])]:
        path = write_cooler(tmp_path / f'{name}.mcool', {'chrA': 24, 'chrB': 24},
                            lambda i, j, b: 120 / (1 + j - i))
        matrix = matrix_input(path, sample=name, chroms=[['chrA', 2400000], ['chrB', 2400000]])
        clr = cooler.Cooler(matrix.uri)
        with clr.open('r+') as handle:
            handle['bins/weight'][bad] = np.nan
        expected = lib.operators['expected'].run(context(tmp_path, f'{name}-expected'), {'matrix': [matrix]},
                                                 defaults(lib, 'expected', view='chrom', chroms=['chrA']))
        reference = table_input(track_path, 'pc1_track', sample=name if grouping == 'own' else 'pool')
        params = defaults(lib, 'saddle', grouping=grouping, view='chrom', chroms=['chrA'],
                          n_groups=n_groups, corner_bins=1, qrange=qrange, drop_track_na=drop_track_na)
        saddle(context(tmp_path, name), {'matrix': [matrix], 'reference_track': [reference],
               'expected': [table_input(expected.files['expected'], 'expected_table', contact_type='cis')]}, params)
        if grouping == 'own':
            aligned = align_track_with_cooler(track.iloc[:, :4], clr, drop_track_na=drop_track_na)
            own_groups, own_edges = digitize(aligned, n_groups, qrange=qrange)
            groups, edges = own_groups.loc[own_groups.chrom.eq('chrA'), 'value.d'].to_numpy(), own_edges
        else:
            groups, edges = pooled_groups['E1.d'].to_numpy().copy(), pooled_edges
            groups[bad] = -1
        np.testing.assert_array_equal(observed_edges[-1], edges)
        np.testing.assert_array_equal(observed_groups[-1], groups)


# ---- switch rates per starting class -------------------------------------------------------------------------

def test_switch_rates_divide_by_the_starting_class_so_a_change_inside_b_shows_where_the_headline_is_small():
    compare = operator_module('compartment_compare')
    # 90 A bins that stay A, 10 B bins of which 5 turn A; one bin missing and one at exactly 0 on one side
    start = np.r_[np.ones(90), -np.ones(10), np.nan, 1.]
    end = np.r_[np.ones(90), np.ones(5), -np.ones(5), 1., 0.]
    row = compare.class_switches(start, end, level='pair')
    assert row['n_valid'] == 100 and (row['n_from_A'], row['n_A_to_B']) == (90, 0)
    assert (row['n_from_B'], row['n_B_to_A'], row['frac_B_to_A']) == (10, 5, .5)
    headline = compare.class_switches(start, end)
    assert (headline['n_A_to_B'] + headline['n_B_to_A']) / headline['n_valid'] == .05    # the headline label difference
    # the other direction starts from the end track: 95 bins are A there, 5 of them were B
    back = compare.class_switches(end, start)
    assert (back['n_from_A'], back['n_A_to_B'], back['n_from_B'], back['n_B_to_A']) == (95, 5, 5, 0)
    assert np.isnan(compare.class_switches(np.ones(3), np.ones(3))['frac_B_to_A'])   # no B bin at the start: no rate


def test_a_pair_left_without_shared_e1_is_refused_naming_the_chromosomes_where_e1_was_withheld(tmp_path):
    # Q12 with chroms=[chr21, chr22] and gene-density orientation: E1 was withheld (E2 more gene-density correlated)
    # on both chromosomes of one sample, and the pair stopped with "Insufficient common PC1 bins (need at least 3)"
    lib = shipped()
    common = operator_module('_common')
    bins = pd.DataFrame({'chrom': ['chrA'] * 5 + ['chrB'] * 5, 'start': list(range(0, 500, 100)) * 2})
    bins['end'] = bins.start + 100
    regions = {'view': 'chrom', 'regions': [['chrA', 0, 500, 'chrA'], ['chrB', 0, 500, 'chrB']]}
    reason = 'E2 is more correlated with gene density than E1: E1 may not be the A/B axis here'
    tracks = []
    for sample, condition, e1, withheld in (('S1', 'Control', np.linspace(-1, 1, 10), None),
                                            ('S2', 'Treated', np.full(10, np.nan), ['chrA', 'chrB'])):
        facts = dict(sample=sample, condition=condition, regions=regions,
                     **({'e1_withheld': {c: {'r_e1_gc': 0.1, 'r_e2_gc': 0.2, 'reason': reason} for c in withheld}}
                        if withheld else {}))
        common.write_table(SimpleNamespace(staging=tmp_path), f'{sample}.parquet', bins.assign(E1=e1), facts)
        tracks.append(table_input(tmp_path / f'{sample}.parquet', 'pc1_track', sample, **facts))
    with pytest.raises(Exception) as refused:
        lib.operators['compartment_compare'].run(
            context(tmp_path, 'pairs'), {'tracks': tracks},
            defaults(lib, 'compartment_compare', reference_condition='Control', chroms=['chrA', 'chrB']))
    text = str(refused.value)
    assert getattr(refused.value, 'data_unavailable', False)
    assert 'Insufficient' not in text and 'S2: 0 finite E1 bins' in text and 'S1: 10 finite E1 bins' in text
    assert 'chrA (E2 is more correlated' in text and 'chrB' in text and 'accept=["pc1_orientation"]' in text


def test_a_sample_whose_e1_is_withheld_loses_only_its_own_pairs_and_the_other_pairs_are_compared(tmp_path):
    # Q13 r2 (chrXmat): the orientation check withheld one deletion line's E1, and compartment_compare failed every
    # pair, also the two samples whose E1 was there (D112: withhold the affected values, the rest goes on)
    lib = shipped()
    common = operator_module('_common')
    bins = pd.DataFrame({'chrom': ['chrA'] * 10, 'start': range(0, 1000, 100)})
    bins['end'] = bins.start + 100
    regions = {'view': 'chrom', 'regions': [['chrA', 0, 1000, 'chrA']]}
    e1 = np.linspace(-1, 1, 10)
    tracks = []
    for sample, condition, values, withheld in (('WT', 'Control', e1, False), ('KO1', 'KO1', np.full(10, np.nan), True),
                                                ('KO2', 'KO2', e1 ** 3, False)):
        facts = dict(sample=sample, condition=condition, regions=regions,
                     **({'e1_withheld': {'chrA': {'r_e1_gc': 0.1, 'r_e2_gc': 0.4, 'reason': 'E2 is more GC-correlated'}}}
                        if withheld else {}))
        common.write_table(SimpleNamespace(staging=tmp_path), f'{sample}.parquet', bins.assign(E1=values), facts)
        tracks.append(table_input(tmp_path / f'{sample}.parquet', 'pc1_track', sample, **facts))
    done = lib.operators['compartment_compare'].run(
        context(tmp_path, 'pairs'), {'tracks': tracks},
        defaults(lib, 'compartment_compare', reference_condition='Control', chroms=['chrA']))
    pairs = pd.read_parquet(done.files['pairs']).set_index(['sample_a', 'sample_b'])
    kept = pairs.loc[('WT', 'KO2')]
    assert kept.r > 0.9 and kept.n_valid == 10 and kept.not_evaluable == ''
    for pair in (('WT', 'KO1'), ('KO1', 'KO2')):
        assert np.isnan(pairs.loc[pair].r) and 'KO1: 0 finite E1 bins' in pairs.loc[pair].not_evaluable
    # the run's Data: lines say which pairs have no r
    note, = done.stats['data_notes']
    assert '2 of 3' in note and 'WT / KO1' in note and 'KO1 / KO2' in note
    # the pair_contrast of pc1_correlation judges the pair there is and says why the others have no value
    contrast = lib.operators['pair_contrast'].run(
        context(tmp_path, 'contrast'), {'pairs': [table_input(done.files['pairs'], 'compartment_pairs', 'pairs')]},
        defaults(lib, 'pair_contrast', value='r', direction='similarity', reference_condition='Control'))
    rows = pd.read_parquet(contrast.files['contrast']).set_index('condition')
    assert rows.loc['KO2', 'n_missing'] == 0 and rows.loc['KO2', 'across_max'] == pytest.approx(kept.r)
    assert rows.loc['KO1', 'n_missing'] == 1 and 'KO1: 0 finite E1 bins' in rows.loc['KO1', 'missing']


def test_corner_classes_give_the_product_strength_per_chromosome_and_split_the_contacts_by_distance(tmp_path):
    lib = shipped()
    path = tmp_path / 'near.mcool'
    track = checkerboard_map(path, 0.8, 0.0, bins=60, near=10)    # A/B contrast only between bins under 1 Mb apart
    matrix = matrix_input(path, sample='near', chroms=[['chrA', 6000000], ['chrB', 6000000]])
    reference = table_input(track, 'pc1_track', 'ref', sample='near', members=['near'])
    expected = lib.operators['expected'].run(context(tmp_path, 'exp'), {'matrix': [matrix]},
                                             defaults(lib, 'expected', chroms=['chrA', 'chrB']))
    e = StepInput('e', 'expected_table', expected.files['expected'], None, {'contact_type': 'cis'})

    def saddle(name, **params):
        done = lib.operators['saddle'].run(context(tmp_path, name), {'matrix': [matrix], 'expected': [e], 'reference_track': [reference]},
                                           defaults(lib, 'saddle', n_groups=6, corner_bins=1, view='chrom', chroms=['chrA', 'chrB'], **params))
        return done, pd.read_parquet(done.files['classes']).set_index(['region', 'low_bp', 'high_bp'])
    plain, classes = saddle('all')
    banded, bands = saddle('bands', distance_bands=[[0, 1000000], [1000000, -1]])
    genome = classes.loc[('genome', 0, -1)]
    assert genome.strength_product == pytest.approx(genome.AA_mean * genome.BB_mean / genome.AB_mean ** 2)
    assert genome.AA_over_AB == pytest.approx(genome.AA_mean / genome.AB_mean) and genome.strength_product > 1.5
    # the genome sums are the chromosomes' sums; each chromosome has its own ratios
    chroms = classes.loc[['chrA', 'chrB']]
    assert genome.AA_sum == pytest.approx(chroms.AA_sum.sum()) and genome.AB_count == chroms.AB_count.sum()
    # the A/B contrast sits below 1 Mb: the near band holds it, the far band reads about 1
    near, far = bands.loc[('genome', 0, 1000000)], bands.loc[('genome', 1000000, -1)]
    assert near.AA_over_AB > 1.5 and near.BB_over_AB > 1.5
    assert far.strength_product == pytest.approx(1.0, abs=0.15)
    # the bands step keeps every-distance rows and the strength of the step without bands, in its own folder
    assert bands.loc[('genome', 0, -1)].strength_product == pytest.approx(genome.strength_product)
    same = lambda d: pd.read_parquet(d.files['metrics']).set_index('metric').value['compartment_strength']
    assert same(banded) == pytest.approx(same(plain)) and 'saddle_bands' in str(banded.files['classes'])


def test_a_matrix_whose_weights_are_all_nan_is_refused_by_name_not_by_cooltools(tmp_path):
    # Q12 (GSE163548 FLS_Unstim_420 at 100 kb): a balance stored as NaN masks every bin, and cooltools stopped with
    # "no track values assigned to cooler bintable"; the step now says what the track and the matrix each hold
    import h5py
    lib = shipped()
    path = axis_map(tmp_path / 'nan.mcool')
    with h5py.File(path, 'r+') as f:
        f[f'resolutions/{BIN}/bins/weight'][:] = np.nan
    with pytest.raises(Exception) as refused:    # a limit of the data (DataUnavailable): said in full, the rest runs
        call_compartments(lib, tmp_path, path, 'nan')
    text = str(refused.value)
    assert getattr(refused.value, 'data_unavailable', False)
    assert 'no value to any bin' in text and '0 of its' in text and 'chrA' in text and 'exclude_samples' in text


# ---- orientation by gene density -----------------------------------------------------------------------------

def test_gene_density_orients_e1_by_the_genes_of_a_registered_annotation_without_an_assembly_table(tmp_path):
    lib = shipped()
    s = np.where((np.arange(40) // 5) % 2 == 0, 1.0, -1.0)                       # alternating A/B blocks of 5 bins
    path = write_cooler(tmp_path / 'ab.mcool', {'chrA': 40}, lambda i, j, b: 500 / (1 + (j - i)) * (1 + 0.6 * s[i] * s[j]))
    matrix = matrix_input(path, sample='S1', chroms=[['chrA', 4000000]])

    def genes(name, side):
        # two genes per bin of one side: a + gene starting in the bin and a - gene ending in it (TSS = end - 1)
        rows = [r for k in np.flatnonzero(s == side) for r in (('chrA', k * BIN + 10, k * BIN + 5000, '+'),
                                                             ('chrA', k * BIN - 3000, k * BIN + 900, '-'))]
        table = pd.DataFrame(rows, columns=['chrom', 'start', 'end', 'strand']).assign(gene_id=lambda f: [f'g{i}' for i in range(len(f))])
        table.loc[table.start < 0, 'start'] = 0
        table.to_parquet(tmp_path / f'{name}.parquet')
        return table_input(tmp_path / f'{name}.parquet', 'gene_set', name, sample=name)

    def e1(done):
        return pd.read_parquet(done.files['track']).E1.to_numpy()
    on_a = lib.operators['compartment_call'].run(context(tmp_path, 'on-a'), {'matrix': [matrix], 'genes': [genes('on_a', 1.0)]},
                                                 defaults(lib, 'compartment_call', view='chrom', chroms=['chrA'], orientation_track='gene_density'))
    on_b = lib.operators['compartment_call'].run(context(tmp_path, 'on-b'), {'matrix': [matrix], 'genes': [genes('on_b', -1.0)]},
                                                 defaults(lib, 'compartment_call', view='chrom', chroms=['chrA'], orientation_track='gene_density'))
    ok = np.isfinite(e1(on_a))
    assert (np.sign(e1(on_a)[ok]) == s[ok]).all() and (np.sign(e1(on_b)[ok]) == -s[ok]).all()   # positive E1 = gene-rich
    facts = on_a.facts['track']
    assert facts['orientation_basis'] == 'gene_density' and 'gc_correlation' not in facts
    rho = stats.spearmanr(e1(on_a)[ok], s[ok]).statistic
    assert facts['gene_density_correlation']['chrA']['E1'] == pytest.approx(rho)
    assert facts['orientation_genes']['sample'] == 'on_a'
    assert 'gene density' in on_a.stats['settings']['phasing_track_source']
    # the orientation table says the track and its correlation; the GC columns stay empty
    track = table_input(on_a.files['track'], 'pc1_track', 'on_a_track', **facts)
    table = lib.operators['compartment_orientation'].run(context(tmp_path, 'orient'), {'tracks': [track]},
                                                         defaults(lib, 'compartment_orientation'))
    row = pd.read_parquet(table.files['orientation']).iloc[0]
    assert row.orientation_track == 'gene_density' and row.abs_rho_chosen == pytest.approx(abs(rho))
    assert row.abs_rho_e1 == pytest.approx(abs(rho)) and row.chosen_index == 1
    assert 'r_e1_gc' not in table_cols(table) and 'r_e1_gene_density' not in table_cols(table)
    # no gene set, or the default gc with no GC table registered: refused, never oriented by something else
    with pytest.raises(ValueError, match='needs one registered gene annotation'):
        lib.operators['compartment_call'].run(context(tmp_path, 'none'), {'matrix': [matrix]},
                                              defaults(lib, 'compartment_call', view='chrom', chroms=['chrA'], orientation_track='gene_density'))
    with pytest.raises(KeyError):
        lib.operators['compartment_call'].run(context(tmp_path, 'gc'), {'matrix': [matrix]},
                                              defaults(lib, 'compartment_call', view='chrom', chroms=['chrA']))


def test_the_tracks_of_a_call_carry_the_condition_of_the_matrix_they_read(tmp_path):
    """The engine copies condition onto an output only from a parent object, and a call that reads one matrix beside a gene
    annotation has none (Q13 EC-b6), so eigs_cis names the condition of its matrix on the track and the eigenvalues itself.
    A matrix without one gives a track without one, and nothing is invented."""
    lib = shipped()
    path = axis_map(tmp_path / 'axis.mcool')
    values = defaults(lib, 'compartment_call', view='chrom', chroms=['chrA'], method='cooltools')
    references = {'synth1': {'gc': {BIN: SYNTH1 / 'gc.100000.parquet'}, 'arms': SYNTH1 / 'arms.tsv'}}
    treated = matrix_input(path, sample='S9', condition='Treatment', chroms=[['chrA', 20000000]])
    done = lib.operators['compartment_call'].run(context(tmp_path, 'with', references=references), {'matrix': [treated]}, values)
    for slot in ('track', 'eigvals'):
        assert done.facts[slot]['sample'] == 'S9' and done.facts[slot]['condition'] == 'Treatment', (slot, done.facts[slot])
    bare = matrix_input(path, sample='S9', chroms=[['chrA', 20000000]])
    del bare.facts['condition']
    done = lib.operators['compartment_call'].run(context(tmp_path, 'without', references=references), {'matrix': [bare]}, values)
    assert all('condition' not in done.facts[slot] for slot in ('track', 'eigvals'))
