"""cooler_region_matrix (core group C01): the pixel table of a region pair of a cooler is cooler's own selector, the
same rows as a .hic dump would give (stored upper triangle), and oe divides by the cis expected of the same matrix."""
import cooler
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepContext, StepInput
import importlib
import json
import sys
import types
from pathlib import Path

CORE = Path(__file__).resolve().parents[3] / 'assets/sets/core'


def operator_module(name):
    """sets/core/operators/<name>.py as a module (tests/helpers/library.py still points at the flat assets layout)."""
    package = 'core_set_operators'
    if package not in sys.modules:
        parent = types.ModuleType(package)
        parent.__path__ = [str(CORE / 'operators')]
        sys.modules[package] = parent
    return importlib.import_module(package + '.' + name)

region_matrix = operator_module('cooler_region_matrix').run
expected = operator_module('expected').run


def make_cool(path):
    bins = pd.DataFrame([(c, i * 10000, (i + 1) * 10000) for c in ['chr1', 'chr2'] for i in range(40)], columns=['chrom', 'start', 'end'])
    rng = np.random.default_rng(3)
    pairs = [(i, j, int(rng.poisson(200 / (1 + j - i)))) for i in range(80) for j in range(i, 80)]
    pixels = pd.DataFrame(pairs, columns=['bin1_id', 'bin2_id', 'count']).query('count > 0')
    cooler.create_cooler(str(path), bins, pixels, ordered=True)
    cooler.balance_cooler(cooler.Cooler(str(path)), ignore_diags=2, store=True)
    return path


def step(tmp_path, name, path, facts):
    return StepInput(name, 'matrix' if name.startswith('mat') else 'expected_table', path, None, facts)


def run(tmp_path, path, exp=None, **params):
    ctx = StepContext(tmp_path / 'staging', tmp_path / 'tmp', 1, {})
    matrix = step(tmp_path, 'mat-a', path, {'sample': 'a', 'binning': {'bin_size': 10000}})
    params = {'region2': None, 'resolution': 10000, 'normalization': 'weight', 'values': 'observed', **params}
    result = region_matrix(ctx, {'matrix': [matrix], 'expected': [exp] if exp else []}, params)
    return pd.read_csv(result.files['pixels'], sep='\t', float_precision='round_trip'), result


def test_pixels_are_coolers_upper_triangle_raw_or_balanced_and_oe_divides_by_the_same_matrix_expected(tmp_path):
    path = make_cool(tmp_path / 'a.cool')
    clr = cooler.Cooler(str(path))
    for norm, balance, column in (('NONE', False, 'count'), ('weight', True, 'balanced')):
        table, result = run(tmp_path / norm, path, region='chr1:50,000-200000', region2='chr1:150000-300000', normalization=norm)
        direct = clr.matrix(balance=balance, as_pixels=True, join=True).fetch('chr1:50000-200000', 'chr1:150000-300000')
        assert list(table.columns) == ['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2', 'value']
        assert (table.start1 <= table.start2).all() and len(table) == len(direct)
        np.testing.assert_array_equal(table.value.to_numpy(), direct[column].to_numpy(dtype=float))
        assert result.facts['pixels']['normalization'] == norm
    ctx = StepContext(tmp_path / 'exp', tmp_path / 'exptmp', 1, {})
    out = expected(ctx, {'matrix': [step(tmp_path, 'mat-a', path, {'sample': 'a'})]},
                   dict(contact_type='cis', view='chrom', chroms=[], weight='weight', ignore_diags=0, smooth=False,
                        aggregate_smoothed=True, smooth_sigma=0.1, intra_only=True, chunksize=10000000))
    exp = StepInput('exp-a', 'expected_table', out.files['expected'], None, out.facts['expected'])
    oe, _ = run(tmp_path / 'oe', path, exp, region='chr2', values='oe')
    obs, _ = run(tmp_path / 'obs', path, region='chr2')
    avg = pd.read_parquet(out.files['expected']).query("region1 == 'chr2'").set_index('dist')['balanced.avg']
    want = obs.value.to_numpy() / avg.reindex((obs.start2 - obs.start1) // 10000).to_numpy()
    np.testing.assert_allclose(oe.value.to_numpy(), want, equal_nan=True)
    assert np.isnan(oe.value[obs.start1 == obs.start2]).all()    # the masked diagonals have no expected
    # the chromosome spelled without chr reads the same pixels (the library's alias rule)
    bare, _ = run(tmp_path / 'bare', path, region='1:50,000-200000', region2='1:150000-300000')
    spelled, _ = run(tmp_path / 'spelled', path, region='chr1:50,000-200000', region2='chr1:150000-300000')
    assert bare.equals(spelled) and (bare.chrom1 == 'chr1').all()
    with pytest.raises(ValueError, match='bin size'):
        run(tmp_path / 'res', path, region='chr1', resolution=5000)
    with pytest.raises(ValueError, match='one chromosome'):
        run(tmp_path / 'trans', path, exp, region='chr1', region2='chr2', values='oe')


def test_pearson_is_the_correlation_of_the_rows_of_the_chromosomes_oe_and_the_region_selects_entries(tmp_path):
    """values=pearson (Lieberman-Aiden 2009): rows of the whole chromosome's balanced observed over its cis expected, correlated
    pairwise-complete (masked entries missing); the region only picks the entries written. Direct: pandas corr of the dense matrix."""
    path = make_cool(tmp_path / 'a.cool')
    clr = cooler.Cooler(str(path))
    ctx = StepContext(tmp_path / 'exp', tmp_path / 'exptmp', 1, {})
    out = expected(ctx, {'matrix': [step(tmp_path, 'mat-a', path, {'sample': 'a'})]},
                   dict(contact_type='cis', view='chrom', chroms=[], weight='weight', ignore_diags=0, smooth=False,
                        aggregate_smoothed=True, smooth_sigma=0.1, intra_only=True, chunksize=10000000))
    exp = StepInput('exp-a', 'expected_table', out.files['expected'], None, out.facts['expected'])
    a = clr.matrix(balance='weight').fetch('chr2')
    avg = pd.read_parquet(out.files['expected']).query("region1 == 'chr2'").set_index('dist')['balanced.avg']
    n = a.shape[0]
    e = np.full(n, np.nan)
    e[avg.index.to_numpy()] = avg.to_numpy()
    i, j = np.indices((n, n))
    want = pd.DataFrame(a / e[np.abs(i - j)]).corr(min_periods=3).to_numpy()
    whole, result = run(tmp_path / 'whole', path, exp, region='chr2', values='pearson')
    got = np.full((n, n), np.nan)
    got[(whole.start1 // 10000) % n, (whole.start2 // 10000) % n] = whole.value
    iu = np.triu_indices(n)
    finite = np.isfinite(want[iu])
    assert len(whole) == int(finite.sum()) and (whole.start1 <= whole.start2).all()
    np.testing.assert_allclose(got[iu][finite], want[iu][finite], atol=1e-12)
    assert whole.value.between(-1, 1).all() and np.allclose(whole.value[whole.start1 == whole.start2], 1.0)
    # a region keeps the rows of the whole chromosome: its entries are the whole map's entries
    part, _ = run(tmp_path / 'part', path, exp, region='chr2:100000-300000', values='pearson')
    key = ['start1', 'start2']
    merged = part.merge(whole, on=key, suffixes=('_p', '_w'))
    assert len(merged) == len(part) > 0
    np.testing.assert_allclose(merged.value_p.to_numpy(), merged.value_w.to_numpy(), atol=1e-12)   # the same entries; the sums run over other row blocks (last bits)
    with pytest.raises(ValueError):
        run(tmp_path / 'trans', path, exp, region='chr1', region2='chr2', values='pearson')


def test_pearson_refuses_a_view_region_over_the_bin_cap_and_names_a_bin_size_the_file_holds(tmp_path, monkeypatch):
    """The cooler recipe holds the whole view region densely (bins squared): over MAX_PEARSON_BINS it is refused before any
    dense matrix is built, naming the smallest bin size of the .mcool that fits; under the cap it runs."""
    path = make_cool(tmp_path / 'a.cool')
    mcool = tmp_path / 'a.mcool'
    cooler.zoomify_cooler(str(path), str(mcool), [10000, 20000, 40000], chunksize=10000000)
    uri = f'{mcool}::resolutions/10000'
    cooler.balance_cooler(cooler.Cooler(uri), ignore_diags=2, store=True)
    ctx = StepContext(tmp_path / 'exp', tmp_path / 'exptmp', 1, {})
    out = expected(ctx, {'matrix': [step(tmp_path, 'mat-a', uri, {'sample': 'a'})]},
                   dict(contact_type='cis', view='chrom', chroms=[], weight='weight', ignore_diags=0, smooth=False,
                        aggregate_smoothed=True, smooth_sigma=0.1, intra_only=True, chunksize=10000000))
    exp = StepInput('exp-a', 'expected_table', out.files['expected'], None, out.facts['expected'])
    # chr2 has 40 bins at 10 kb: 400 kb / 30 bins -> at least 13334 bp
    with pytest.raises(ValueError, match='40 bins at 10000 bp') as refusal:
        run(tmp_path / 'big', uri, exp, region='chr2:0-100000', values='pearson', max_pearson_bins=30)
    assert 'at least 13334 bp' in str(refusal.value) and 'holds that is allowed is 20000 bp' in str(refusal.value)
    assert 'max_pearson_bins=40' in str(refusal.value)                      # the other way on: the cap is the caller's (D110)
    table, _ = run(tmp_path / 'fits', uri, exp, region='chr2:0-100000', values='pearson', max_pearson_bins=40)
    assert len(table) > 0
    # without the parameter the default cap (6000) applies, which this small map is under
    assert len(run(tmp_path / 'default', uri, exp, region='chr2:0-100000', values='pearson')[0]) == len(table)


def test_the_juicer_pearson_cap_is_a_parameter_and_its_heap_grows_with_the_chromosome(tmp_path, capsys):
    """hic_region_matrix: a chromosome over max_pearson_bins is refused before Java runs, naming the bin size and the value
    that would run it with its heap; at the default cap the heap is the 4 GB of a dump, above it it grows with bins squared."""
    hic = operator_module('hic_region_matrix')
    facts = {'sample': 's', 'reference': {'chroms': [['chr1', 1000000]]}, 'resolutions': [100000, 200000], 'normalizations': ['SCALE']}
    job = tmp_path / 'job.json'
    job.write_text(json.dumps({'inputs': {'hic': [{'facts': facts, 'path': '/none.hic'}]}, 'tmp': str(tmp_path),
                               'output_dir': str(tmp_path / 'out'), 'params': {
                                   'resolution': 100000, 'normalization': 'SCALE', 'values': 'pearson', 'map_kind': 'correlation',
                                   'region': 'chr1', 'region2': None, 'max_pearson_bins': 5}}))
    with pytest.raises(SystemExit):
        hic.main(str(job))
    err = capsys.readouterr().err
    assert '10 bins at 100000 bp' in err and 'max_pearson_bins=10' in err and '200000 bp' in err
    assert hic.pearson_heap(4990) == hic.pearson_heap(6000) == 4 and hic.pearson_heap(10000) == 11 and hic.pearson_heap(8000) < hic.pearson_heap(10000)


def test_a_call_can_raise_the_pearson_cap_through_the_step_of_either_recipe(tmp_path):
    from tests.helpers.engine import toy_workspace
    ws = toy_workspace(tmp_path)
    for measure, step in (('contact_correlation_map', 'full.correlation.maps'), ('contact_correlation_map_juicer', 'full.correlation_juicer.hic')):
        plan = ws.compose([measure], plan_only=True, params={f'{step}.max_pearson_bins': 10000})
        assert not [e for e in plan.get('errors') or [] if 'max_pearson_bins' in e['where']], plan.get('errors')


def test_pearson_is_refused_unless_the_caller_is_a_correlation_map_measure(tmp_path, capsys):
    """A contact-map measure (contact_map, contact_map_ratio) with map_values=pearson used to deliver a correlation map under a contact map's
    id. The map operators refuse it unless map_kind=correlation, which only the two correlation fragments set; the message names them."""
    maps = operator_module('condition_region_maps').run
    ctx = StepContext(tmp_path / 'staging', tmp_path / 'tmp', 1, {})
    with pytest.raises(ValueError, match='contact_correlation_map_juicer'):
        maps(ctx, {}, {'values': 'pearson'})
    with pytest.raises(ValueError, match='contact_correlation_map_juicer'):
        maps(ctx, {}, {'values': 'pearson', 'map_kind': 'contact'})
    hic = operator_module('hic_region_matrix')
    facts = {'sample': 's', 'reference': {'chroms': [['chr1', 1000000]]}, 'resolutions': [100000], 'normalizations': ['SCALE']}
    job = tmp_path / 'job.json'
    job.write_text(json.dumps({'inputs': {'hic': [{'facts': facts}]}, 'tmp': str(tmp_path), 'output_dir': str(tmp_path / 'out'),
                               'params': {'resolution': 100000, 'normalization': 'SCALE', 'values': 'pearson', 'region': 'chr1', 'region2': None}}))
    with pytest.raises(SystemExit):
        hic.main(str(job))
    assert 'contact_correlation_map' in capsys.readouterr().err


def test_only_the_correlation_fragments_set_map_kind_correlation():
    import yaml
    def steps(name):
        return {s['id']: s for s in yaml.safe_load((CORE / 'fragments' / name / 'fragment.yaml').read_text())['steps']}
    for name, ids in (('correlation-maps', ['maps']), ('correlation-maps-juicer', ['hic', 'maps'])):
        for i in ids:
            assert steps(name)[i]['params']['map_kind'] == 'correlation' and steps(name)[i]['params']['values'] == 'pearson'
    for name in ('region-maps',):
        for step in steps(name).values():
            assert 'map_kind' not in step['params'] and step['params'].get('values') != 'pearson'


def test_the_juicer_size_refusal_names_a_bin_size_the_hic_holds(tmp_path, capsys):
    """A 100 Mb chromosome needs bins of at least 16667 bp for juicer_tools pearsons; the advice is the smallest resolution
    the .hic has that is that coarse (25000), not the bare quotient, and says so when it has none."""
    hic = operator_module('hic_region_matrix')

    def refused(resolutions):
        facts = {'sample': 's', 'reference': {'chroms': [['chr1', 100_000_000]]}, 'resolutions': resolutions, 'normalizations': ['SCALE']}
        job = tmp_path / 'job.json'
        job.write_text(json.dumps({'inputs': {'hic': [{'facts': facts}]}, 'tmp': str(tmp_path), 'output_dir': str(tmp_path / 'out'),
                                   'params': {'resolution': 10000, 'normalization': 'SCALE', 'values': 'pearson', 'map_kind': 'correlation',
                                              'region': 'chr1', 'region2': None}}))
        with pytest.raises(SystemExit):
            hic.main(str(job))
        return capsys.readouterr().err

    assert '25000' in refused([10000, 25000, 100000])
    assert 'holds no bin size' in refused([5000, 10000])
