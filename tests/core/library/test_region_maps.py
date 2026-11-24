"""condition_region_maps and plot_region_map (core group C01): a condition's map is its replicates merged and
rebalanced, maps are compared at equal depth, the ratio is log2((a + p) / (b + p)) of the maps in contacts per 10
million on the chromosome, and .hic replicates are not merged (said, not computed another way)."""
import cooler
import numpy as np
import pandas as pd
import pytest
from matplotlib.colors import LogNorm, Normalize

from hicagent.schema import StepContext, StepInput

from tests.core.library.test_region_matrix import operator_module

maps_op = operator_module('condition_region_maps')
plot_op = operator_module('plot_region_map')
plotting = operator_module('_plotting')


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
    params = {'values': 'observed', 'ratio_limit': 1.0, 'name': 'm', 'formats': ['png', 'pdf']}
    fig = plot_op.run(ctx, {'pixels': [StepInput('px', 'metric_table', result.files['pixels'], None, {})]}, params)
    trunk = _trunk_plot(StepContext(tmp_path / 'old', tmp_path / 'old-tmp', 1, {}),
                        pixels, pd.DataFrame(), params)
    _assert_plot_bytes(fig, trunk)
    assert fig.stats['panels'] == 3


def _trunk_grid(part):
    """Dense matrix (rows: first region bins, columns: second region bins) from a pixel table; symmetric for one region."""
    rows = np.sort(part.start1.unique())
    cols = np.sort(part.start2.unique())
    same = part.chrom1.iloc[0] == part.chrom2.iloc[0] and len(np.intersect1d(rows, cols)) > 0
    if same:
        rows = cols = np.union1d(rows, cols)
    step = int((part.end1 - part.start1).max())
    rows = np.arange(rows.min(), rows.max() + step, step)
    cols = np.arange(cols.min(), cols.max() + step, step)
    mat = np.full((len(rows), len(cols)), np.nan)
    i = ((part.start1.to_numpy() - rows[0]) // step).astype(int)
    j = ((part.start2.to_numpy() - cols[0]) // step).astype(int)
    mat[i, j] = part.value.to_numpy(dtype=float)
    if same:
        lower = np.isnan(mat) & ~np.isnan(mat.T)
        mat[lower] = mat.T[lower]
    return mat, rows, cols, step


def _trunk_panels(frame):
    keys = [k for k in ['branch', 'depth_seed', 'condition', 'sample'] if k in frame]
    return keys, list(frame.groupby(keys, sort=False, dropna=False)) if keys else [((), frame)]


def _trunk_draw(ax, part, cmap, norm, title):
    mat, rows, cols, step = _trunk_grid(part)
    cmap = cmap.copy()
    cmap.set_bad('#cccccc')
    im = ax.imshow(mat, cmap=cmap, norm=norm, interpolation='nearest',
                   extent=(cols[0], cols[-1] + step, rows[-1] + step, rows[0]))
    plotting.mb_ticks(ax, cols[0], cols[-1] + step, 'x', n=4)
    plotting.mb_ticks(ax, rows[0], rows[-1] + step, 'y', n=4)
    ax.set_title(title, fontsize=8)
    return im


def _trunk_plot(ctx, pixels, ratios, params):
    """The eager rendering and evidence path before streaming."""
    oe = params['values'] == 'oe'
    pearson = params['values'] == 'pearson'
    panels = []
    if not pixels.empty:
        keys, parts = _trunk_panels(pixels)
        values = pixels.value.to_numpy(dtype=float)
        if oe:
            norm = LogNorm(0.2, 5.0)
        elif pearson:
            norm = Normalize(-1.0, 1.0)
        else:
            positive = values[np.isfinite(values) & (values > 0)]
            norm = LogNorm(positive.min(), positive.max())
        for key, part in parts:
            label = ' '.join(plotting.show(v) for v in (key if isinstance(key, tuple) else (key,)) if plotting.show(v))
            panels.append((part, plotting.SIGNED if pearson else plotting.CONTACTS, norm, label))
    if not ratios.empty:
        limit = float(params['ratio_limit'])
        norm_r = Normalize(-limit, limit)
        keys, parts = _trunk_panels(ratios)
        for key, part in parts:
            k = dict(zip(keys, key if isinstance(key, tuple) else (key,)))
            ref = part.reference_condition.iloc[0] if 'reference_condition' in part else ''
            label = f"log2 {k.get('condition', '')} / {ref} ({k.get('branch', '')})"
            panels.append((part, plotting.SIGNED, norm_r, label))
    cols = min(len(panels), 3)
    nrows = -(-len(panels) // cols)
    fig, axes = plotting.plt.subplots(nrows, cols, figsize=(3.6 * cols, 3.4 * nrows), squeeze=False)
    for ax in axes.ravel()[len(panels):]:
        ax.set_axis_off()
    last = {}
    for ax, (part, cmap, norm, label) in zip(axes.ravel(), panels):
        last[cmap.name] = (_trunk_draw(ax, part, cmap, norm, label), ax)
    for name, (im, ax) in last.items():
        bar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
        bar.set_label('Pearson r' if pearson and name == plotting.SIGNED.name else
                      ('log2 ratio' if name == plotting.SIGNED.name else ('O/E' if oe else 'contacts')), fontsize=7)
    region = pixels if not pixels.empty else ratios
    fig.suptitle(f"{params.get('region') or ''} {params.get('region2') or ''} at "
                 f"{int((region.end1 - region.start1).max())} bp".strip(), fontsize=9)
    plotting.caption(fig, 'Maps share one colour scale; grey = no balancing weight or no contacts. Ratio maps: log2((a+p)/(b+p)) '
            f'on a fixed symmetric scale ±{params["ratio_limit"]}.' if not ratios.empty else
            'Maps share one colour scale; grey = no balancing weight or no contacts.')
    data = pd.concat([pixels.assign(layer='map'), ratios.assign(layer='ratio')], ignore_index=True)
    return plotting.figure(ctx, params.get('name') or 'region_map', fig, data, params['formats'],
                           facts={'region': params.get('region'), 'region2': params.get('region2')},
                           stats={'panels': len(panels)})


def _assert_plot_bytes(actual, trunk):
    for suffix in ('.png', '.pdf', '.tsv'):
        actual_path = actual.files['figure'].with_suffix(suffix)
        trunk_path = trunk.files['figure'].with_suffix(suffix)
        assert actual_path.read_bytes() == trunk_path.read_bytes(), suffix


@pytest.mark.parametrize('second_chrom', ['chr1', 'chr2'], ids=['intra-region', 'region-pair'])
def test_plot_streams_the_same_evidence_and_draws_the_same_figure(tmp_path, monkeypatch, second_chrom):
    monkeypatch.setattr(plot_op, 'BATCH_ROWS', 2)
    starts = dict(start1=[10000, 0, 10000, 20000, 0], start2=[0, 10000, 10000, 20000, 20000])
    pixels = pd.DataFrame(dict(chrom1='chr1', **starts, chrom2=second_chrom))
    pixels.insert(2, 'end1', pixels.start1 + 10000)
    pixels['end2'] = pixels.start2 + 10000

    first = pixels.assign(value=[1.0, np.nan, 3.7, 5.0, 6.0], branch='main', sample='first', condition='control')
    first['set_id'] = 'sample-set'
    second = pixels.assign(value=[7.0, 5.0, np.nan, 4.3, 0.0])
    ratios = pixels.assign(value=[0.125, np.nan, -0.99, 0.0, np.nan], value_a=second.value, value_b=first.value,
                           branch='depth', depth_seed=0, reference_condition='control')
    first_path, second_path, ratio_path = tmp_path / 'a.parquet', tmp_path / 'b.tsv', tmp_path / 'ratio.parquet'
    first.to_parquet(first_path, index=False, row_group_size=2)
    second.to_csv(second_path, sep='\t', index=False)
    ratios.to_parquet(ratio_path, index=False, row_group_size=2)
    labels = {'sample': 'second', 'condition': 'treated'}
    inputs = {'pixels': [StepInput('a', 'metric_table', first_path, None, {}),
                         StepInput('b', 'metric_table', second_path, None, labels)],
              'ratios': [StepInput('ratio', 'metric_table', ratio_path, None, labels)]}
    params = {'values': 'observed', 'ratio_limit': 1.0, 'region': 'chr1', 'region2': second_chrom,
              'name': 'map', 'formats': ['png', 'pdf']}
    old_pixels = pd.concat([pd.read_parquet(first_path), pd.read_csv(second_path, sep='\t', float_precision='round_trip',
                                                                    dtype={'chrom1': str, 'chrom2': str}).assign(**labels)],
                           ignore_index=True)
    old_ratios = pd.read_parquet(ratio_path).assign(**labels)
    expected = pd.concat([old_pixels.assign(layer='map'), old_ratios.assign(layer='ratio')], ignore_index=True)

    actual = plot_op.run(StepContext(tmp_path / 'plot', tmp_path / 'temp', 1, {}), inputs, params)
    trunk = _trunk_plot(StepContext(tmp_path / 'old', tmp_path / 'old-tmp', 1, {}), old_pixels, old_ratios, params)
    # Parquet represents a missing object cell as None when read back.
    expected = expected.where(expected.notna(), None)
    actual_data = pd.read_parquet(actual.files['figure'])
    pd.testing.assert_frame_equal(actual_data, expected, check_exact=True)
    pd.testing.assert_frame_equal(actual_data, pd.read_parquet(trunk.files['figure']), check_exact=True)
    _assert_plot_bytes(actual, trunk)
    assert actual.stats['panels'] == 3


def test_plot_legend_accounts_for_sparse_zero_contacts_and_masked_bins(tmp_path, monkeypatch):
    captions = []
    monkeypatch.setattr(plot_op, 'caption', lambda fig, text: captions.append(text))
    pixels = tmp_path / 'pixels.tsv'
    pixels.write_text('chrom1\tstart1\tend1\tchrom2\tstart2\tend2\tvalue\n'
                      'chr1\t0\t10\tchr1\t0\t10\t1\n'
                      'chr1\t10\t20\tchr1\t10\t20\t\n'
                      'chr1\t20\t30\tchr1\t20\t30\t2\n')
    ctx = StepContext(tmp_path / 'plot-sparse', tmp_path / 'scratch', 1, {})
    plot_op.run(ctx, {'pixels': [StepInput('p', 'metric_table', pixels, None, {})]},
                {'values': 'observed', 'ratio_limit': 1.0, 'name': 'map', 'formats': ['png']})
    assert len(captions) == 1
    assert 'no contacts' in captions[0] and 'no balanc' in captions[0]
