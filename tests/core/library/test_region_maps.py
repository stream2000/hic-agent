"""condition_region_maps and plot_region_map (core group C01): a condition's map is its replicates merged and
rebalanced, maps are compared at equal depth, the ratio is log2((a + p) / (b + p)) of the maps in contacts per 10
million on the chromosome, and .hic replicates are not merged (said, not computed another way)."""
import cooler
import numpy as np
import pandas as pd

from hicagent.schema import StepContext, StepInput

from tests.core.library.test_region_matrix import operator_module

maps_op = operator_module('condition_region_maps')
plot_op = operator_module('plot_region_map')


def make_cool(path, seed, scale=200):
    bins = pd.DataFrame([(c, i * 10000, (i + 1) * 10000) for c in ['chr1', 'chr2'] for i in range(40)],
                        columns=['chrom', 'start', 'end'])
    rng = np.random.default_rng(seed)
    pairs = [(i, j, int(rng.poisson(scale / (1 + j - i)))) for i in range(80) for j in range(i, 80)]
    pixels = pd.DataFrame(pairs, columns=['bin1_id', 'bin2_id', 'count']).query('count > 0')
    cooler.create_cooler(str(path), bins, pixels, ordered=True)
    cooler.balance_cooler(cooler.Cooler(str(path)), ignore_diags=2, store=True)
    return path


def matrix(path, sample, condition):
    return StepInput(f'mat-{sample}', 'matrix', path, None, {'sample': sample, 'condition': condition, 'reference': 'toy',
                                                             'binning': {'bin_size': 10000}})


PARAMS = dict(region='chr1:50000-250000', region2=None, resolution=10000, normalization='weight', values='observed',
              reference_condition='ctl', equal_depth=[], depth_seed=0, pseudocount=1.0, median_filter=1)


def run(tmp_path, inputs, **params):
    ctx = StepContext(tmp_path / 'staging', tmp_path / 'tmp', 1, {})
    result = maps_op.run(ctx, inputs, dict(PARAMS, **params))
    read = lambda k: pd.read_parquet(result.files[k])
    return read('pixels'), read('maps'), read('ratios'), result


def test_merged_maps_ratio_and_equal_depth(tmp_path):
    a1, a2 = make_cool(tmp_path / 'a1.cool', 1), make_cool(tmp_path / 'a2.cool', 2)
    b = make_cool(tmp_path / 'b.cool', 3, scale=600)
    inputs = {'matrices': [matrix(a1, 'a1', 'ctl'), matrix(a2, 'a2', 'ctl'), matrix(b, 'b', 'trt')], 'hic_pixels': []}
    pixels, maps, ratios, _ = run(tmp_path / 'full', inputs)
    assert maps.set_index('condition').loc['ctl', 'n_replicates'] == 2 and 'merged' in maps.set_index('condition').loc['ctl', 'map']
    # the treated sample is its own map: its pixels are cooler's own fetch of it
    own = pixels.query("condition == 'trt'")
    direct = cooler.Cooler(str(b)).matrix(balance=True, as_pixels=True, join=True).fetch(PARAMS['region'])
    np.testing.assert_array_equal(own.value.to_numpy(), direct.balanced.to_numpy())
    # the ratio: dense maps scaled by 1e7 / the dense chromosome sum, log2((a + 1) / (b + 1)), upper triangle
    merged_ctl = tmp_path / 'merged.cool'
    cooler.merge_coolers(str(merged_ctl), [str(a1), str(a2)], 1_000_000, columns=['count'], dtypes={'count': 'int64'})
    cooler.balance_cooler(cooler.Cooler(str(merged_ctl)), ignore_diags=2, max_iters=2000, store=True)
    scaled = {}
    for k, p in (('a', b), ('b', merged_ctl)):
        clr = cooler.Cooler(str(p))
        scaled[k] = clr.matrix(balance=True).fetch(PARAMS['region']) * 1e7 / np.nansum(clr.matrix(balance=True).fetch('chr1'))
    want = np.log2((scaled['a'] + 1) / (scaled['b'] + 1))[np.triu_indices(20)]
    assert (ratios.branch == 'main').all() and (ratios.reference_condition == 'ctl').all()
    np.testing.assert_allclose(ratios.sort_values(['start1', 'start2']).value.to_numpy(), want, rtol=1e-9, equal_nan=True)
    # equal depth: every map drawn to the lowest cis contacts on the region's chromosome, the ratio read there
    pixels, maps, ratios, result = run(tmp_path / 'depth', inputs, equal_depth=['enabled'])
    depth = maps.query("branch == 'depth'")
    assert len(depth) == 2 and (depth.not_evaluable == '').all()
    # the draw is binomial at frac = target / source (downsample_matrix: the expected count, not an exact one)
    target = result.stats['equal_depth_cis_contacts']['chr1']
    np.testing.assert_allclose(depth.cis_contacts, target, rtol=0.02)
    assert set(ratios.branch) == {'depth'}
    np.testing.assert_allclose(ratios.value, np.log2((ratios.value_a + 1) / (ratios.value_b + 1)), equal_nan=True)


def test_hic_replicates_are_not_merged_and_have_no_ratio(tmp_path):
    rows = pd.DataFrame({'chrom1': 'chr1', 'start1': [0, 0, 10000], 'end1': [10000, 10000, 20000], 'chrom2': 'chr1',
                         'start2': [0, 10000, 10000], 'end2': [10000, 20000, 20000], 'value': [5.0, 2.0, 4.0]})
    tables = []
    for s, c in (('a1', 'ctl'), ('a2', 'ctl'), ('b', 'trt')):
        p = tmp_path / f'{s}.tsv'
        rows.to_csv(p, sep='\t', index=False)
        tables.append(StepInput(f'px-{s}', 'metric_table', p, None, {'sample': s, 'condition': c, 'normalization': 'SCALE'}))
    pixels, maps, ratios, result = run(tmp_path, {'matrices': [], 'hic_pixels': tables})
    merged = maps.query("sample == 'merged_ctl'")
    assert merged['map'].iloc[0] == 'not made' and 'cannot be summed' in merged.not_evaluable.iloc[0]
    assert set(pixels['sample']) == {'a1', 'a2', 'b'} and ratios.empty
    assert result.facts['pixels']['normalization'] == 'SCALE' and result.facts['pixels']['source_format'] == 'hic'
    # the plot reads the same pixel table, whichever format it came from
    ctx = StepContext(tmp_path / 'plot', tmp_path / 'ptmp', 1, {})
    fig = plot_op.run(ctx, {'pixels': [StepInput('px', 'metric_table', result.files['pixels'], None, {})], 'ratios': []},
                      {'values': 'observed', 'ratio_limit': 1.0, 'name': 'm', 'formats': ['png']})
    assert (tmp_path / 'plot/result/plots/m.png').exists() and fig.stats['panels'] == 3
