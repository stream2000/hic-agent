"""site_pileup (core group C14; measure_loops with sites before the split): an on-diagonal pileup at 1D sites is cooltools.pileup on the 1D features,
averaged over the sites on the pixels valid in every sample; its insulation strength is coolpup.py's (within-side over
cross quadrants); minus-strand sites are turned as coolpup.py turns them; loops behave as before."""
import cooler
import cooltools
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module

common = operator_module('_common')
strength = operator_module('_insulation_strength').insulation_strength
BIN, N, DOMAIN = 10000, 240, 40
SITES = [(b * DOMAIN * BIN, b * DOMAIN * BIN + 2000) for b in range(1, N // DOMAIN)]


def boundary_map(tmp_path, name, across):
    """A decaying map in domains of DOMAIN bins; contacts between two domains are `across` times the decay."""
    bins = pd.DataFrame({'chrom': 'chrA', 'start': np.arange(N) * BIN, 'end': (np.arange(N) + 1) * BIN})
    ii, jj = np.triu_indices(N)
    counts = 1e5 / (1.0 + (jj - ii)) ** 1.1
    counts = np.where(ii // DOMAIN != jj // DOMAIN, counts * across, counts)
    path = tmp_path / f'{name}.cool'
    cooler.create_cooler(str(path), bins, pd.DataFrame({'bin1_id': ii, 'bin2_id': jj, 'count': np.round(counts)}))
    clr = cooler.Cooler(str(path))
    with clr.open('r+') as h:
        h['bins'].create_dataset('weight', data=np.ones(N))
        h['bins/weight'].attrs['ignore_diags'] = 2
    return path, clr


VIEW = pd.DataFrame([['chrA', 0, N * BIN, 'chrA']], columns=['chrom', 'start', 'end', 'name'])
PARAMS = dict(view='chrom', chroms=[], weight='weight', flank=100000, center_window=3, min_diag=None, min_distance=100000,
              max_distance=2000000, batch_size=2, expected_value_col='balanced.avg', common_support='pixel',
              result_key='sites', depth_seed=None, shift_controls=0, min_shift=100000, max_shift=1000000, shift_seed=0,
              backgrounds=[], flip_negative_strand=False)


def measure(tmp_path, maps, sites, **params):
    ctx = StepContext(tmp_path / 'out', tmp_path, 1, {}, 'test')
    ctx.staging.mkdir(parents=True, exist_ok=True)
    matrices, expecteds, clrs = [], [], {}
    for name, across in maps.items():
        path, clr = boundary_map(tmp_path, name, across)
        clrs[name] = (clr, cooltools.expected_cis(clr, view_df=VIEW, smooth=False, ignore_diags=0, nproc=1))
        matrices.append(StepInput(name, 'matrix', path, None, {'sample': name, 'condition': name[0]}))
        expecteds.append(StepInput('e' + name, 'expected_table', common.write_table(ctx, f'e{name}.parquet', clrs[name][1]),
                                   None, {'source_matrix': name}))
    peaks = StepInput('sites', 'peak_set', common.write_table(ctx, 'sites.parquet', sites), None, {})
    result = operator_module('site_pileup').run(ctx, {'matrices': matrices, 'expecteds': expecteds, 'sites': [peaks]},
                                                dict(PARAMS, **params))
    read = lambda k: common.read_table(result.files[k])[0]
    return read('summary'), read('cells'), read('values'), clrs, result


def sites_frame(strand='.'):
    return pd.DataFrame({'chrom': 'chrA', 'start': [a for a, _ in SITES], 'end': [b for _, b in SITES], 'strand': strand})


def test_the_strength_formula_is_coolpups_quadrants():
    rng = np.random.default_rng(0)
    amap = rng.uniform(0.5, 2.0, (11, 11))
    amap[2, 9] = np.nan
    # coolpup.py get_insulation_strength(ignore_central=0, ignore_diags=2), written out cell by cell
    n, i = 11, 5
    intra, inter = [], []
    for r in range(n):
        for c in range(n):
            if abs(r - c) < 2 or not np.isfinite(amap[r, c]):
                continue
            if (r < i and c < i) or (r >= n - i and c >= n - i):
                intra.append(amap[r, c])
            elif (r < i and c >= n - i) or (r >= n - i and c < i):
                inter.append(amap[r, c])
    assert strength(amap) == pytest.approx(np.mean(intra) / np.mean(inter), rel=1e-12)


def test_site_pileup_equals_cooltools_pileup_and_reads_the_insulation(tmp_path):
    summary, cells, values, clrs, result = measure(tmp_path, {'C1': 0.3, 'T1': 0.8}, sites_frame())
    # the mean pileup: cooltools.pileup on the 1D features, O/E, mean over the sites of the pixels finite in both samples
    stacks = {name: np.asarray(cooltools.pileup(clr, sites_frame()[['chrom', 'start', 'end']], view_df=VIEW, expected_df=exp,
                                                flank=100000, min_diag=2, clr_weight_name='weight', nproc=1), dtype=float)
              for name, (clr, exp) in clrs.items()}
    joint = np.isfinite(stacks['C1']) & np.isfinite(stacks['T1'])
    for name, stack in stacks.items():
        want = np.where(joint, stack, 0).sum(axis=0) / joint.sum(axis=0)
        got = cells.loc[cells['sample'].eq(name)].pivot(index='offset_y', columns='offset_x', values='value_mean').to_numpy()
        np.testing.assert_allclose(got, want, rtol=1e-12, equal_nan=True)
        row = summary.set_index(['sample', 'metric']).loc[(name, 'site_insulation')]
        assert row.value == pytest.approx(strength(want), rel=1e-12)
        assert row.n_features == len(SITES)
    s = summary.set_index('sample').value
    assert s['C1'] > s['T1'] > 1.0          # weaker separation across the boundaries, weaker insulation
    assert set(values.metric) == {'site_insulation'} and len(values) == 2 * len(SITES)
    assert 'unused_params' not in result.stats     # the operator has no loop-only parameter to report as unused


def test_minus_strand_sites_are_turned_as_coolpup_turns_them(tmp_path):
    one = pd.DataFrame({'chrom': 'chrA', 'start': [400000], 'end': [402000], 'strand': ['-']})
    # the site's bin (40) opens the second domain, so its window is not symmetric about its centre
    _, plain, *_ = measure(tmp_path / 'a', {'C1': 0.3}, one)
    _, turned, *_ = measure(tmp_path / 'b', {'C1': 0.3}, one, flip_negative_strand=True)
    grid = lambda c: c.pivot(index='offset_y', columns='offset_x', values='value_mean').to_numpy()
    np.testing.assert_array_equal(grid(turned), np.rot90(np.flipud(grid(plain))))
    # a site without a strand is not turned
    _, kept, *_ = measure(tmp_path / 'c', {'C1': 0.3}, one.assign(strand='.'), flip_negative_strand=True)
    np.testing.assert_array_equal(grid(kept), grid(plain))


def test_shifted_controls_read_near_one_and_the_rules_are_said(tmp_path):
    summary, *_ = measure(tmp_path / 'a', {'C1': 0.3}, sites_frame(), shift_controls=3, min_shift=50000, max_shift=150000)
    rows = summary.set_index('metric').value
    assert {'site_insulation_shifted_control', 'site_insulation_over_shifted_control'} <= set(rows.index)
    assert rows['site_insulation'] > rows['site_insulation_shifted_control']
    with pytest.raises(ValueError, match='common_support is pixel'):
        measure(tmp_path / 'b', {'C1': 0.3}, sites_frame(), common_support='center')


def test_pixel_support_with_loops_is_refused(tmp_path):
    """pixel is the site rule; on the loop path it would silently read as center, so it is refused."""
    ctx = StepContext(tmp_path / 'out', tmp_path, 1, {}, 'test')
    loops = StepInput('loops', 'loop_set', tmp_path / 'loops.parquet', None, {})
    with pytest.raises(ValueError, match='pixel is the site rule; with loops use center, window or independent'):
        operator_module('loop_pileup').run(ctx, {'matrices': [], 'expecteds': [], 'loops': [loops]},
                                           dict(PARAMS, common_support='pixel'))


def test_the_declared_pair_delivery_of_site_insulation_selects_rows_the_operators_write(tmp_path):
    """N9 (milestone 2026-11-20): the measure declared the pair table with analysis=site_insulation while its rows carry
    analysis=sites (the label of the site pileup), so a clean run reported "missing 1". The two operators run as the
    fragment wires them; every pair delivery the measure declares must select a row of what they write."""
    import yaml
    from hicagent.api import has_rows
    from tests.helpers.library import SET
    summary, *_ = measure(tmp_path, {'C1': 0.3, 'C2': 0.32, 'T1': 0.8, 'T2': 0.78}, sites_frame())
    fragment = yaml.safe_load((SET / 'fragments/site-pileup-change/fragment.yaml').read_text())
    step = next(s for s in fragment['steps'] if s['id'] == 'pairs')
    assert step['operator'] == 'sample_pair_difference'
    ctx = StepContext(tmp_path / 'pairs', tmp_path, 1, {}, 'test')
    ctx.staging.mkdir(parents=True, exist_ok=True)
    values = StepInput('summary', 'metric_table', common.write_table(ctx, 'summary.parquet', summary), None, {})
    result = operator_module('sample_pair_difference').run(ctx, {'values': [values]}, {'filter': {}, 'result_key': '', **step['params']})
    delivered = tmp_path / 'delivered' / 'sample_pair_difference'
    delivered.mkdir(parents=True)
    pairs = common.read_table(result.files['pairs'])[0]
    pairs.to_csv(delivered / 'pairs.tsv', sep='\t', index=False)
    assert set(pairs.analysis) == {'sites'} and set(pairs.metric) == {'site_insulation'}
    measure_card = yaml.safe_load((SET / 'measures/site_insulation.yaml').read_text())
    declared = [d for d in measure_card['delivers'] if d['table'] == 'sample_pair_difference/pairs.tsv']
    assert declared
    for item in declared:
        assert set(item['columns']) <= set(pairs.columns), item['quantity']
        assert has_rows(tmp_path / 'delivered' / item['table'], item.get('where')), item['quantity']
