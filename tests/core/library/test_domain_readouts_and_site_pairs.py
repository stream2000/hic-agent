"""C15: measure_domains readouts (between adjacent domains, Krijger 2016 domain score) against hand computations on a
small cooler, and the cis site pairs of site_pairs (coolpup.py pairwise mode). Synthetic data only."""
import cooler
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepInput
from tests.helpers.library import context, operator_module, shipped

N = 10   # bins of 10 bp on chrTest


def matrix(tmp_path):
    count = np.arange(1, N * N + 1, dtype=float).reshape(N, N)
    count = np.triu(count) + np.triu(count, 1).T
    i, j = np.triu_indices(N)
    path = tmp_path / 'matrix.cool'
    bins = pd.DataFrame({'chrom': 'chrTest', 'start': np.arange(N) * 10, 'end': (np.arange(N) + 1) * 10, 'weight': 1.0})
    cooler.create_cooler(str(path), bins, pd.DataFrame({'bin1_id': i, 'bin2_id': j, 'count': count[i, j].astype(int)}))
    return path, count


def run_readout(tmp_path, readout, ignore_diags=1, tads=None, view=(('chrTest', 0, N * 10, 'chrTest'),)):
    tmp_path.mkdir(parents=True, exist_ok=True)
    path, count = matrix(tmp_path)
    exp = pd.concat([pd.DataFrame({'region1': name, 'region2': name, 'dist': range(n), 'n_valid': [n - k for k in range(n)],
                                   'balanced.avg': [np.diag(block, k).mean() for k in range(n)]})
                     for _, lo, hi, name in view
                     for block in [count[lo // 10:hi // 10, lo // 10:hi // 10]] for n in [hi // 10 - lo // 10]],
                    ignore_index=True)
    ctx = context(tmp_path, 'out')
    expected = operator_module('_common').write_table(ctx, 'expected.parquet', exp, {
        'view_regions': [list(r) for r in view], 'weight_column': 'weight', 'ignore_diags': ignore_diags,
        'bin_size': 10, 'view': 'chrom', 'smoothed': False})
    domains = tmp_path / 'domains.parquet'
    if tads is None:
        pd.DataFrame({'chrom': 'chrTest', 'start': [10, 40], 'end': [40, 80], 'region': 'chrTest'}).to_parquet(domains)
    else:
        tads.to_parquet(domains)
    out = shipped().operators['measure_domains'].run(ctx, {
        'matrix': [StepInput('m', 'matrix', path, None, {'sample': 'one', 'condition': 'C', 'replicate': 1})],
        'expected': [StepInput('e', 'expected_table', expected, None, {})],
        'domains': [StepInput('d', 'domain_set' if tads is None else 'tad_set', domains, None, {})]},
        {'window': 500, 'result_key': 'test', 'depth_seed': None, 'readout': readout})
    return out, count


def test_adjacent_readout_is_the_mean_oe_of_the_block_between_two_neighbouring_domains(tmp_path):
    out, count = run_readout(tmp_path, 'adjacent')
    values = pd.read_parquet(out.files['values'])
    # domains are bins 1-3 and 4-7: the block is rows 1..3 x columns 4..7, O/E against the diagonal mean
    by_hand = np.mean([count[x, y] / np.diag(count, y - x).mean() for x in range(1, 4) for y in range(4, 8)])
    assert values.metric.tolist() == ['adjacent_domain_oe']
    assert values.value.iloc[0] == pytest.approx(by_hand)
    assert values.n_total.iloc[0] == 12 and values.window_bp.iloc[0] == 500


def test_domain_score_is_intradomain_over_all_cis_contacts_touching_the_domain(tmp_path):
    out, count = run_readout(tmp_path, 'domain_score', ignore_diags=1)
    values = pd.read_parquet(out.files['values']).sort_values('value')
    upper = np.triu(count, 1)            # ignore_diags=1 drops the main diagonal only

    def score(lo, hi):
        inside = upper[lo:hi, lo:hi].sum()
        return inside / (upper[lo:hi, :].sum() + upper[:, lo:hi].sum() - inside)
    assert sorted(values.value) == pytest.approx(sorted([score(1, 4), score(4, 8)]))
    summary = pd.read_parquet(out.files['summary'])
    assert summary.value.iloc[0] == pytest.approx(np.mean([score(1, 4), score(4, 8)]))
    # the domain score is a fraction of contacts, not an O/E
    assert ((values.value > 0) & (values.value < 1)).all()


def test_a_tad_set_is_read_as_given_intervals_inside_one_view_region(tmp_path):
    # Arrowhead-like intervals: nested (10-80 holds 10-40), an exact duplicate, one across the two view regions
    # (a centromere with arms) and the score column Arrowhead writes
    tads = pd.DataFrame({'chrom': 'chrTest', 'start': [10, 10, 10, 40, 30], 'end': [40, 40, 80, 80, 60],
                         'score': [1.0, 1.0, 2.0, 3.0, 4.0]})
    arms = (('chrTest', 0, 50, 'p'), ('chrTest', 50, N * 10, 'q'))
    out, count = run_readout(tmp_path / 'tad', 'intra', tads=tads, view=arms)
    values = pd.read_parquet(out.files['values'])

    def intra(lo, hi, region=(0, N)):   # mean O/E of the upper-triangle pixels with both bins in [lo, hi), diagonal
        block = count[region[0]:region[1], region[0]:region[1]]    # masked, against the region's own expected
        return np.mean([count[x, y] / np.diag(block, y - x).mean() for x in range(lo, hi) for y in range(x + 1, hi)])
    # with arms only 10-40 lies inside one region (p); 10-80, 40-80 and 30-60 cross 50; the duplicate is read once
    assert len(values) == 1
    assert values.value.iloc[0] == pytest.approx(intra(1, 4, region=(0, 5)))
    whole = (('chrTest', 0, N * 10, 'chrTest'),)
    out, _ = run_readout(tmp_path / 'chrom', 'intra', tads=tads, view=whole)
    values = pd.read_parquet(out.files['values']).sort_values('value')
    assert sorted(values.value) == pytest.approx(sorted([intra(1, 4), intra(1, 8), intra(4, 8), intra(3, 6)]))
    with pytest.raises(ValueError, match='no defined neighbours'):
        run_readout(tmp_path / 'adj', 'adjacent', tads=tads, view=whole)


def test_an_unknown_readout_is_refused(tmp_path):
    with pytest.raises(ValueError, match='readout is one of'):
        run_readout(tmp_path, 'flank')


def test_site_pairs_are_every_cis_pair_once_within_the_closed_midpoint_distance_range():
    pairs_of = operator_module('site_pairs').pairs_of
    sites = pd.DataFrame({'chrom': ['c1', 'c1', 'c1', 'c2', 'c1'],
                          'start': [300, 0, 100, 0, 1000], 'end': [310, 10, 110, 10, 1010]})
    pairs = pairs_of(sites, 100, 300)
    got = sorted(zip(pairs.start1, pairs.start2))
    # midpoints 5, 105, 305, 1005 on c1: distances 100 (closed), 300 (closed), 200; 1000 and 700/900 out; c2 alone
    assert got == [(0, 100), (0, 300), (100, 300)]
    assert (pairs.chrom1 == pairs.chrom2).all() and (pairs.start1 < pairs.start2).all()
    assert len(pairs_of(sites, 0, 10_000)) == 6        # C(4, 2) on c1, none across chromosomes


def test_site_pairs_between_two_sets_take_one_site_from_each_set_upstream_site_first():
    cross = operator_module('site_pairs').cross_pairs_of
    a = pd.DataFrame({'chrom': ['c1', 'c1', 'c2'], 'start': [0, 400, 0], 'end': [10, 410, 10]})
    b = pd.DataFrame({'chrom': ['c1', 'c1', 'c3'], 'start': [100, 300, 0], 'end': [110, 310, 10]})
    pairs = cross(a, b, 100, 300)
    got = sorted(zip(pairs.chrom1, pairs.start1, pairs.start2))
    # a midpoints 5, 405; b midpoints 105, 305: |d| a5-b105 = 100 (closed), a5-b305 = 300 (closed), b105-a405 = 300, b305-a405 = 100
    assert got == [('c1', 0, 100), ('c1', 0, 300), ('c1', 100, 400), ('c1', 300, 400)]
    assert (pairs.chrom1 == pairs.chrom2).all() and (pairs.start1 < pairs.start2).all()    # cis, upstream site first
    assert len(cross(a, b, 0, 10_000)) == 4                                               # 2 x 2 on c1; c2 and c3 share no chromosome
    brute = {('c1', min(x.start, y.start), max(x.start, y.start))
             for x in a[a.chrom == 'c1'].itertuples() for y in b[b.chrom == 'c1'].itertuples()
             if 100 <= abs((x.start + x.end) // 2 - (y.start + y.end) // 2) <= 300}
    assert brute == set(got)


def test_site_pairs_between_two_sets_keep_a_pair_that_two_shared_sites_form_twice_once():
    cross = operator_module('site_pairs').cross_pairs_of
    both = pd.DataFrame({'chrom': 'c1', 'start': [0, 200], 'end': [10, 210]})
    pairs = cross(both, both, 100, 1000)
    # (A0, B200) and (A200, B0) are the same two sites; (A0, B0) and (A200, B200) are at distance 0
    assert list(zip(pairs.start1, pairs.start2)) == [(0, 200)]
    # with min_distance 0 a site in both sets is still not paired with itself (G6 F6)
    assert list(zip(cross(both, both, 0, 1000).start1, cross(both, both, 0, 1000).start2)) == [(0, 200)]


def test_one_set_pairs_are_unchanged_by_the_second_set_option():
    pairs_of = operator_module('site_pairs').pairs_of
    sites = pd.DataFrame({'chrom': 'c1', 'start': [0, 100, 300, 1000], 'end': [10, 110, 310, 1010]})
    assert len(pairs_of(sites, 100, 300)) == 3 and list(pairs_of(sites, 100, 300).start1) == [0, 0, 100]


def test_viewpoint_profile_reads_the_viewpoint_row_and_column_of_the_stored_upper_triangle():
    vp = operator_module('viewpoint_profile')
    assert vp.viewpoint_bin('c1:1,234', 100) == ('c1', 1200)
    assert vp.viewpoint_bin('c1:1000-1400', 100) == ('c1', 1200)
    # upper-triangle pixels of a 100-bp map over [1000, 1600): the viewpoint bin 1200
    pixels = pd.DataFrame({'chrom1': 'c1', 'start1': [1000, 1100, 1200, 1200, 1200, 1300],
                           'chrom2': 'c1', 'start2': [1200, 1200, 1200, 1400, 1500, 1400],
                           'value': [5.0, np.nan, 9.0, 3.0, 1.0, 7.0]})
    out = vp.profile(pixels, 'c1', 1200, 1000, 1600, 100)
    assert out.start.tolist() == [1000, 1100, 1200, 1300, 1400, 1500]
    # left of the viewpoint from its column, right from its row; 1300 has no stored pixel with it: 0; NaN stays NaN;
    # the 1300-1400 pixel does not touch the viewpoint
    assert out.value.tolist()[:1] == [5.0] and np.isnan(out.value.iloc[1])
    assert out.value.tolist()[2:] == [9.0, 0.0, 3.0, 1.0]
    assert out.distance_bp.tolist() == [-200, -100, 0, 100, 200, 300]


def test_viewpoint_profile_writes_nan_for_a_bin_the_balancing_masked_even_without_a_stored_pixel(tmp_path):
    """R10 (milestone 2026-11-20): a masked bin with no raw contact has no pixel in the table, so it read 0.0; cooler gives NaN.
    Bin 5 is masked and has a raw contact (a stored NaN pixel), bin 6 is masked without one, bin 7 is an empty unmasked bin."""
    n = 8
    weight = np.ones(n)
    weight[[5, 6]] = np.nan
    bins = pd.DataFrame({'chrom': 'chrTest', 'start': np.arange(n) * 10, 'end': (np.arange(n) + 1) * 10, 'weight': weight})
    pixels = pd.DataFrame({'bin1_id': [1, 2, 3, 3, 3, 4], 'bin2_id': [3, 3, 3, 4, 5, 4], 'count': [4, 5, 9, 3, 6, 2]})
    path = tmp_path / 'm.cool'
    cooler.create_cooler(str(path), bins, pixels)
    matrix_input = StepInput('m', 'matrix', path, None, {'sample': 'one', 'condition': 'C'})
    table = shipped().operators['cooler_region_matrix'].run(context(tmp_path, 'region'), {'matrix': [matrix_input]}, {
        'region': 'chrTest:0-80', 'region2': None, 'resolution': 10, 'normalization': 'weight', 'values': 'observed'})
    pixel_input = StepInput('p', 'metric_table', table.files['pixels'], None, {'sample': 'one', 'condition': 'C'})
    operator = shipped().operators['viewpoint_profile']
    params = {'viewpoint': 'chrTest:35', 'region': 'chrTest:0-80', 'resolution': 10, 'normalization': 'weight', 'values': 'observed'}

    def run(name, **inputs):
        out = operator.run(context(tmp_path, name), {'pixels': [pixel_input], **inputs}, params)
        return pd.read_parquet(out.files['profile']).set_index('start').value, out

    before, _ = run('without')          # no cooler bound: what the pixel table alone can say
    assert before[60] == 0.0 and np.isnan(before[50])
    after, out = run('with', matrix=[matrix_input])
    reference = np.asarray(cooler.Cooler(str(path)).matrix(balance=True)[3, :], dtype=float).reshape(-1)      # the viewpoint row as cooler gives it
    assert np.isnan(after[60]) and np.isnan(after[50]) and after[70] == 0.0
    np.testing.assert_array_equal(np.isnan(after.to_numpy()), np.isnan(reference))
    np.testing.assert_allclose(after.dropna().to_numpy(), reference[~np.isnan(reference)])
    assert out.stats['n_not_evaluable_bins'] == 2 and out.facts['profile']['not_evaluable_bins'] == {'one': 2}


def test_per_domain_classes_use_joint_positive_support_and_keep_the_window(tmp_path):
    values = pd.DataFrame([
        (feature, sample, sample[0], 'chrTest', 'intra_domain_oe', value)
        for sample, profile in {'C1': [1, 1, 1, 1], 'C2': [2, 2, 2, 1024],
                                'T1': [0.25, 0.5, 4, 0], 'T2': [0.25, 0.5, 4, 1]}.items()
        for feature, value in zip(['a', 'b', 'c', 'd'], profile)
    ], columns=['feature_id', 'sample', 'condition', 'region_id', 'metric', 'value'])
    path = tmp_path / 'domain_values.parquet'
    values.to_parquet(path)
    result = shipped().operators['pair_classes'].run(
        context(tmp_path, 'out'),
        {'values': [StepInput('v', 'feature_values', path, None, {})]},
        dict(reference_condition='C', metric='intra_domain_oe', log2=True, window=200,
             noise_quantile=0.95, depth_seed=None, result_key='domain_per_domain_change'),
    )
    rows = pd.read_parquet(result.files['positions'])
    comparison = rows.loc[rows.sample_a.eq('C1') & rows.sample_b.eq('T1')].set_index('feature_id')
    assert comparison['class'].to_dict() == {'a': 'weakened', 'b': 'within_noise',
                                            'c': 'strengthened', 'd': 'not_evaluable'}
    assert comparison.noise_cutoff.eq(1).all()
    assert rows.window_bp.eq(200).all()
    pairs = pd.read_parquet(result.files['pairs'])
    control_treated = pairs.loc[pairs.sample_a.eq('C1') & pairs.sample_b.eq('T1')].iloc[0]
    assert (control_treated.n_evaluable, control_treated.n_weakened,
            control_treated.n_within_noise, control_treated.n_strengthened) == (3, 1, 1, 1)


def test_drf_tad_class_passes_only_evaluable_bins_to_the_sign_rule():
    """The adapter honors the published half-open slice and omits uncomputed edge zeros."""
    from types import SimpleNamespace

    classifier = operator_module('drf_tad_class')
    track = pd.DataFrame({
        'chrom': 'chrTest', 'start': np.arange(9) * 10, 'end': np.arange(1, 10) * 10,
        'sample': 'T1', 'condition': 'Treatment',
        'value': [0., -1., -2., 1., 2., 1., 0., 0., 0.],
        'evaluable': [False, True, True, True, True, True, True, False, False],
    })
    domains = pd.DataFrame({'chrom': 'chrTest', 'start': [0, 30, 50, 70], 'end': [30, 50, 70, 90]})
    source = SimpleNamespace(TADcallIS=None, DirectionalRelativeFreq=None)

    def classify(request):
        intervals = source.TADcallIS()
        values = source.DirectionalRelativeFreq().getDRF().iloc[:, 3]
        slices = [values.iloc[a // request.resolution:b // request.resolution]
                  for a, b in zip(intervals.start, intervals.end)]
        return intervals[[s.max() < 0 for s in slices]], intervals[[s.min() > 0 for s in slices]], values

    classified = classifier.classify(track, domains, 10, classify, source)
    assert classified['class'].tolist() == ['5prime_dTAD', '3prime_dTAD', 'non-dTAD', 'non-dTAD']
    assert classified.n_evaluable.tolist() == [2, 2, 2, 0]
