"""condition_region_maps on maps converted from a .hic under the stored vector (L37). The converted cooler carries the file's
vector as a multiplicative column (`juicer_kr_mult`) and no `weight`; the plan hands that column name to `normalization`.
A merged condition map (raw counts added, rebalanced) and an equal-depth draw (counts only, rebalanced) carry only the ICE
`weight` column they were given: the stored vector does not survive merging or drawing. Synthetic coolers only."""
import cooler
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepContext, StepInput

from tests.core.library.test_region_matrix import operator_module

maps_op = operator_module('condition_region_maps')
KR = 'juicer_kr_mult'
PARAMS = dict(region='chr1:50000-250000', region2=None, resolution=10000, normalization=KR, values='observed',
              reference_condition='ctl', equal_depth=[], depth_seed=0, pseudocount=1.0, median_filter=1)


def converted(path, seed, scale=200):
    """A converted cooler: raw counts and one multiplicative stored-vector column, no `weight`."""
    bins = pd.DataFrame([(c, i * 10000, (i + 1) * 10000) for c in ['chr1', 'chr2'] for i in range(40)],
                        columns=['chrom', 'start', 'end'])
    rng = np.random.default_rng(seed)
    bins[KR] = rng.uniform(0.5, 2.0, len(bins))
    pairs = [(i, j, int(rng.poisson(scale / (1 + j - i)))) for i in range(80) for j in range(i, 80)]
    pixels = pd.DataFrame(pairs, columns=['bin1_id', 'bin2_id', 'count']).query('count > 0')
    cooler.create_cooler(str(path), bins, pixels, ordered=True)
    assert 'weight' not in cooler.Cooler(str(path)).bins().columns
    return path


def matrix(path, sample, condition):
    return StepInput(f'mat-{sample}', 'matrix', path, None, {'sample': sample, 'condition': condition, 'reference': 'toy',
                                                             'binning': {'bin_size': 10000}})


@pytest.fixture
def read_with(monkeypatch):
    """The `normalization` every pixel table of a run was read with, in call order."""
    seen = []
    real = maps_op.cooler_region_matrix.run

    def spy(ctx, inputs, params):
        seen.append(params['normalization'])
        return real(ctx, inputs, params)
    monkeypatch.setattr(maps_op.cooler_region_matrix, 'run', spy)
    return seen


def run(tmp_path, inputs, **params):
    ctx = StepContext(tmp_path / 'staging', tmp_path / 'tmp', 1, {})
    result = maps_op.run(ctx, inputs, dict(PARAMS, **params))
    read = lambda k: pd.read_parquet(result.files[k])
    return read('pixels'), read('maps'), read('ratios'), result


def direct(path, column):
    return cooler.Cooler(str(path)).matrix(balance=column, as_pixels=True, join=True).fetch(PARAMS['region']).balanced.to_numpy()


def test_one_member_per_condition_reads_the_stored_vector(tmp_path, read_with):
    a, b = converted(tmp_path / 'a.cool', 1), converted(tmp_path / 'b.cool', 3, scale=600)
    inputs = {'matrices': [matrix(a, 'a', 'ctl'), matrix(b, 'b', 'trt')], 'hic_pixels': []}
    pixels, maps, ratios, result = run(tmp_path / 'one', inputs)
    assert read_with == [KR, KR]
    for sample, path in (('a', a), ('b', b)):
        np.testing.assert_array_equal(pixels.query('sample == @sample').value.to_numpy(), direct(path, KR))
    assert (maps.not_evaluable == '').all() and set(maps.n_replicates) == {1}
    assert len(ratios) and np.isfinite(ratios.value).any()
    assert 'data_notes' not in result.stats                      # one normalization throughout: nothing to say


def test_a_merged_condition_is_read_with_the_ice_weight_it_was_rebalanced_into(tmp_path, read_with):
    a1, a2 = converted(tmp_path / 'a1.cool', 1), converted(tmp_path / 'a2.cool', 2)
    b = converted(tmp_path / 'b.cool', 3, scale=600)
    inputs = {'matrices': [matrix(a1, 'a1', 'ctl'), matrix(a2, 'a2', 'ctl'), matrix(b, 'b', 'trt')], 'hic_pixels': []}
    pixels, maps, ratios, result = run(tmp_path / 'merged', inputs)
    assert read_with == ['weight', KR]                      # the merged control map has no stored-vector column
    merged = tmp_path / 'merged.cool'
    cooler.merge_coolers(str(merged), [str(a1), str(a2)], 1_000_000, columns=['count'], dtypes={'count': 'int64'})
    cooler.balance_cooler(cooler.Cooler(str(merged)), ignore_diags=2, max_iters=2000, store=True)
    np.testing.assert_array_equal(pixels.query("condition == 'ctl'").value.to_numpy(), direct(merged, 'weight'))
    np.testing.assert_array_equal(pixels.query("condition == 'trt'").value.to_numpy(), direct(b, KR))
    said = maps.set_index('condition').loc['ctl', 'map']
    assert 'merged' in said and 'ICE' in said and KR in said      # the table says which weight the merged map carries
    assert 'ICE' not in maps.set_index('condition').loc['trt', 'map']
    assert len(ratios) and np.isfinite(ratios.value).any()
    [note] = result.stats['data_notes']                          # the ratio mixes the stored vector and ICE: said
    assert 'different normalizations' in note and KR in note and 'weight' in note


def test_equal_depth_draws_carry_only_the_ice_weight(tmp_path, read_with):
    a1, a2 = converted(tmp_path / 'a1.cool', 1), converted(tmp_path / 'a2.cool', 2)
    b = converted(tmp_path / 'b.cool', 3, scale=600)
    inputs = {'matrices': [matrix(a1, 'a1', 'ctl'), matrix(a2, 'a2', 'ctl'), matrix(b, 'b', 'trt')], 'hic_pixels': []}
    pixels, maps, ratios, result = run(tmp_path / 'depth', inputs, equal_depth=['enabled'])
    assert read_with == ['weight', KR, 'weight', 'weight']  # main: merged ICE, single stored; depth: both ICE draws
    depth = maps.query("branch == 'depth'")
    assert len(depth) == 2 and (depth.not_evaluable == '').all()
    assert depth['map'].str.contains('ICE').all()
    assert set(ratios.branch) == {'depth'} and np.isfinite(ratios.value).any()
    assert 'data_notes' not in result.stats                      # every depth map is ICE: one normalization


def test_single_members_at_equal_depth_read_the_stored_vector_at_full_depth_only(tmp_path, read_with):
    a, b = converted(tmp_path / 'a.cool', 1), converted(tmp_path / 'b.cool', 3, scale=600)
    inputs = {'matrices': [matrix(a, 'a', 'ctl'), matrix(b, 'b', 'trt')], 'hic_pixels': []}
    pixels, maps, _, _ = run(tmp_path / 'depth1', inputs, equal_depth=['enabled'])
    assert read_with == [KR, KR, 'weight', 'weight']       # a draw keeps counts only: its balance is ICE
    assert (maps.query("branch == 'depth'")['map'].str.contains('ICE')).all()
    assert not maps.query("branch == 'main'")['map'].str.contains('ICE').any()


def test_the_default_weight_column_is_unchanged(tmp_path, read_with):
    """Nothing moves for a cooler read as `weight`: the merged and drawn maps are read as before, and the table text is the old one."""
    a1, a2 = converted(tmp_path / 'a1.cool', 1), converted(tmp_path / 'a2.cool', 2)
    b = converted(tmp_path / 'b.cool', 3, scale=600)
    for path in (a1, a2, b):
        cooler.balance_cooler(cooler.Cooler(str(path)), ignore_diags=2, store=True)
    inputs = {'matrices': [matrix(a1, 'a1', 'ctl'), matrix(a2, 'a2', 'ctl'), matrix(b, 'b', 'trt')], 'hic_pixels': []}
    _, maps, _, _ = run(tmp_path / 'plain', inputs, normalization='weight', equal_depth=['enabled'])
    assert read_with == ['weight'] * 4
    assert not maps['map'].str.contains('stored').any()
