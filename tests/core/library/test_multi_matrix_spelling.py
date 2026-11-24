"""Operators that combine maps with equivalent chromosome spellings write results in the first map's spelling."""
import cooler
import numpy as np
import pandas as pd
import pytest

from hicagent.result_rows import library_settings
from hicagent.schema import StepContext, StepInput
from tests.helpers.library import defaults, operator_module, shipped

concordance = operator_module('replicate_concordance')
draw = operator_module('downsample_matrix')
merge = operator_module('merge_replicates')

N, RES = 30, 50000


def make_cool(path, names=('chr1', 'chr2'), seed=0, shorten=0, internal=None):
    rng = np.random.default_rng(seed)
    bins = pd.DataFrame([(c, i * RES, (i + 1) * RES) for c in names for i in range(N)], columns=['chrom', 'start', 'end'])
    bins['chrom'] = pd.Categorical(bins.chrom, categories=names)
    bins.loc[len(bins) - 1, 'end'] -= shorten
    pairs = [(i, j, int(50 + rng.integers(0, 50) + 400 / (1 + j - i))) for i in range(2 * N) for j in range(i, 2 * N)
             if (i < N) == (j < N)]
    uri = f'{path}::{internal}' if internal else str(path)
    cooler.create_cooler(uri, bins, pd.DataFrame(pairs, columns=['bin1_id', 'bin2_id', 'count']), ordered=True)
    return path


def obj(path, name, internal=None):
    clr = cooler.Cooler(f'{path}::{internal}' if internal else str(path))
    facts = dict(sample=name, condition=name, replicate=1, binning={'bin_size': RES},
                 reference={'assembly': 'synth', 'chroms': list(clr.chromsizes.items()), 'lengths': 'exact'})
    return StepInput('mat-' + name, 'matrix', path, internal, facts)


def ctx(tmp_path, name):
    return StepContext(tmp_path / name / 'staging', tmp_path / name / 'scratch', 1, {})


def test_scc_reads_each_map_under_its_own_names(tmp_path):
    a = obj(make_cool(tmp_path / 'a.cool', seed=1), 'a')
    b_same = obj(make_cool(tmp_path / 'b.cool', seed=2), 'b')
    b_bare = obj(make_cool(tmp_path / 'b1.cool', ('1', '2'), seed=2), 'b')
    params = dict(bin_size=RES, h=1, max_dist=500000, chroms=[], weight=False)
    same = pd.read_parquet(concordance.run(ctx(tmp_path, 'same'), {'matrices': [a, b_same]}, params).files['scc'])
    for chroms in ([], ['1'], ['chr1']):
        out = concordance.run(ctx(tmp_path, f'mixed{chroms}'), {'matrices': [a, b_bare]}, dict(params, chroms=chroms))
        mixed = pd.read_parquet(out.files['scc'])
        expect = same if not chroms else same.loc[same.chrom.isin(['chr1'])]
        got = mixed.loc[mixed.chrom.ne('ALL')]
        assert set(got.chrom) == set(expect.loc[expect.chrom.ne('ALL')].chrom)      # the first map's spelling
        np.testing.assert_allclose(got.scc.to_numpy(), expect.loc[expect.chrom.ne('ALL')].scc.to_numpy(), atol=0)


def test_a_draw_to_a_reference_of_another_spelling_takes_its_depth_per_chromosome(tmp_path):
    source = obj(make_cool(tmp_path / 's.cool', seed=3), 's')
    ref_same = obj(make_cool(tmp_path / 'r.cool', seed=4), 'r')
    ref_bare = obj(make_cool(tmp_path / 'r1.cool', ('1', '2'), seed=4), 'r')
    params = dict(target_contacts=None, scope='chromosome_cis', seed=7, chunksize=10000000)
    a = draw.run(ctx(tmp_path, 'same'), {'matrix': [source], 'reference': [ref_same]}, params)
    b = draw.run(ctx(tmp_path, 'bare'), {'matrix': [source], 'reference': [ref_bare]}, dict(params, chroms=['1']))
    pa = cooler.Cooler(str(a.files['matrix'])).matrix(balance=False, as_pixels=True).fetch('chr1')
    pb = cooler.Cooler(str(b.files['matrix'])).matrix(balance=False, as_pixels=True).fetch('chr1')
    assert int(pb['count'].sum()) == int(pa['count'].sum()) > 0
    assert cooler.Cooler(str(b.files['matrix'])).chromnames == ['chr1', 'chr2']   # the drawn map keeps its own names


def pool(step_ctx, *matrices):
    params = defaults(shipped(), 'merge_replicates')
    return merge.run(step_ctx, {'matrices': list(matrices)}, params)


@pytest.mark.parametrize('internal', [None, f'/resolutions/{RES}'], ids=['cool', 'mcool'])
def test_pooling_adds_pixels_in_the_first_maps_spelling(tmp_path, internal):
    a = obj(make_cool(tmp_path / 'a.cool', seed=1), 'a')
    b_path = tmp_path / ('b.mcool' if internal else 'b.cool')
    b = obj(make_cool(b_path, ('1', '2'), seed=2, internal=internal), 'b', internal)
    step_ctx = ctx(tmp_path, 'm')
    out = pool(step_ctx, a, b)
    merged = cooler.Cooler(str(out.files['matrix']))
    first, second = cooler.Cooler(a.uri), cooler.Cooler(b.uri)
    assert merged.chromnames == ['chr1', 'chr2']
    assert second.chromnames == ['1', '2']
    for chrom, alias in zip(first.chromnames, second.chromnames):
        expected = first.matrix(balance=False).fetch(chrom) + second.matrix(balance=False).fetch(alias)
        np.testing.assert_array_equal(merged.matrix(balance=False).fetch(chrom), expected)
    assert out.facts['matrix']['reference'] == a.facts['reference']
    renamed = {'b': {'1': 'chr1', '2': 'chr2'}}
    assert out.stats['renamed_chroms'] == renamed
    spec = shipped().operators['merge_replicates'].spec
    steps = [dict(id='pool', operator='merge_replicates', spec=spec)]
    jobs = [dict(id='pool', status='completed', settings=out.stats['settings'])]
    assert any('"b":{"1":"chr1","2":"chr2"}' in value for _, value, _ in library_settings(steps, jobs))
    assert not list(step_ctx.tmp.iterdir())


@pytest.mark.parametrize(('first', 'second', 'shorten'), [
    (('chr1', 'chr2'), ('1', '2'), 1),
    (('chr1', 'chr2'), ('2', '1'), 0),
    (('chr1', 'chr2'), ('1', '3'), 0),
    (('chrM', 'M'), ('MT', 'M'), 0),
], ids=['length', 'order', 'set', 'ambiguous'])
def test_pooling_refuses_maps_that_cannot_share_a_bin_table(tmp_path, first, second, shorten):
    a = obj(make_cool(tmp_path / 'a.cool', first), 'a')
    b = obj(make_cool(tmp_path / 'b.cool', second, shorten=shorten), 'b')
    with pytest.raises(ValueError):
        pool(ctx(tmp_path, 'm'), a, b)
