"""loop_pairs (the pairing rule of fixed_loops, match_loops, loop_pair_retention and loop_list_check) is a windowed join:
it gives the rows of the per-chromosome cartesian merge it replaced (coverage wave Q09: that merge held 16-37k x 16-37k
candidate pairs per chromosome and was killed by the memory watchdog). The old implementation stays here as the
reference; the new one must return the same (i, j, distance) rows, in the same order, with the same dtypes."""
import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from tests.helpers.library import operator_module

BEDPE = ['chrom1', 'start1', 'end1', 'chrom2', 'start2', 'end2']
loop_pairs = operator_module('interval_relations').loop_pairs
BIN = 5000


def reference_loop_pairs(reference, query, tolerance_bp):
    """The implementation before the windowed join (a merge on the chromosome pair, then the distance filter)."""
    pairs = reference[BEDPE[:2] + BEDPE[3:5]].assign(i=np.arange(len(reference))).merge(
        query[BEDPE[:2] + BEDPE[3:5]].assign(j=np.arange(len(query))), on=['chrom1', 'chrom2'])
    distance = np.maximum((pairs.start1_x - pairs.start1_y).abs(), (pairs.start2_x - pairs.start2_y).abs())
    pairs = pairs.assign(distance=distance).loc[distance <= tolerance_bp]
    return pairs.sort_values(['i', 'j'])[['i', 'j', 'distance']]


def table(rows, dtype='int64'):
    frame = pd.DataFrame(rows, columns=['chrom1', 'start1', 'chrom2', 'start2'])
    frame = frame.astype({'start1': dtype, 'start2': dtype})
    frame['end1'] = frame.start1 + BIN
    frame['end2'] = frame.start2 + BIN
    return frame[BEDPE]


def random_table(rng, n, chroms=('chr1', 'chr2', 'chr3'), span=200, trans=0.2, step=BIN):
    """n loops on a coarse grid (so that ties, duplicates and exact-tolerance distances are common)."""
    c1 = rng.choice(chroms, n)
    c2 = np.where(rng.random(n) < trans, rng.choice(chroms, n), c1)
    return table(list(zip(c1, rng.integers(0, span, n) * step, c2, rng.integers(0, span, n) * step)))


def same(reference, query, tolerance):
    old = reference_loop_pairs(reference, query, tolerance)
    new = loop_pairs(reference, query, tolerance)
    # the old rows keep the position they had in the merge; no caller reads the index, the new rows are a RangeIndex
    assert isinstance(new.index, pd.RangeIndex)
    assert_frame_equal(old.reset_index(drop=True), new, check_exact=True)
    return new


@pytest.mark.parametrize('seed', range(6))
@pytest.mark.parametrize('tolerance', [0, BIN, 2 * BIN, 7 * BIN + 123])
def test_loop_pairs_equal_the_cartesian_merge_on_random_loops(seed, tolerance):
    rng = np.random.default_rng(seed)
    reference, query = random_table(rng, 300), random_table(rng, 250)
    pairs = same(reference, query, tolerance)
    assert len(pairs) > 0 or tolerance == 0


def test_loop_pairs_on_cis_and_trans_pairs_of_several_chromosomes():
    rng = np.random.default_rng(11)
    chroms = ('chr1', 'chr2', 'chrX', 'chrUn_x')
    reference = random_table(rng, 400, chroms, span=60, trans=0.6)
    query = random_table(rng, 400, chroms, span=60, trans=0.6)
    pairs = same(reference, query, BIN)
    # trans loops (chrom1 != chrom2) pair only with the same ordered chromosome pair
    r, q = reference.loc[pairs.i].reset_index(drop=True), query.loc[pairs.j].reset_index(drop=True)
    assert (r.chrom1.eq(q.chrom1) & r.chrom2.eq(q.chrom2)).all() and (r.chrom1.ne(r.chrom2)).any()


def test_loop_pairs_at_exactly_the_tolerance_are_kept_and_one_bp_beyond_is_not():
    reference = table([('chr1', 100000, 'chr1', 500000)])
    query = table([('chr1', 100000 + BIN, 'chr1', 500000 - BIN),      # 5000 on both ends: kept
                   ('chr1', 100000 + BIN, 'chr1', 500000 + BIN + 1),  # 5001 on the second: not
                   ('chr1', 100000 - BIN - 1, 'chr1', 500000),        # 5001 on the first: not
                   ('chr1', 100000, 'chr1', 500000),                  # distance 0
                   ('chr1', 100000 - BIN, 'chr1', 500000 + BIN)])
    pairs = same(reference, query, BIN)
    assert list(pairs.j) == [0, 3, 4] and list(pairs.distance) == [BIN, 0, BIN]


def test_loop_pairs_with_zero_tolerance_keep_only_the_identical_starts():
    rng = np.random.default_rng(3)
    reference, query = random_table(rng, 200, span=15), random_table(rng, 200, span=15)
    pairs = same(reference, query, 0)
    assert len(pairs) and (pairs.distance == 0).all()


def test_loop_pairs_with_duplicate_anchors_give_every_pair_once():
    reference = table([('chr1', 100000, 'chr1', 500000)] * 3 + [('chr2', 100000, 'chr2', 500000)])
    query = table([('chr1', 100000, 'chr1', 500000)] * 2 + [('chr1', 105000, 'chr1', 500000)] * 2
                  + [('chr2', 100000, 'chr2', 500000)])
    pairs = same(reference, query, BIN)
    assert len(pairs) == 3 * 4 + 1 and list(pairs.i[:4]) == [0, 0, 0, 0]


def test_loop_pairs_of_a_set_with_itself_include_the_diagonal_and_both_orders():
    rng = np.random.default_rng(5)
    frame = random_table(rng, 300, span=40)
    pairs = same(frame, frame, BIN)
    assert ((pairs.i == pairs.j) & (pairs.distance == 0)).sum() == len(frame)
    lower = {(i, j) for i, j in zip(pairs.i, pairs.j)}
    assert all((j, i) in lower for i, j in lower)


@pytest.mark.parametrize('side', ['reference', 'query', 'both'])
def test_loop_pairs_with_an_empty_frame_give_an_empty_frame_of_the_same_dtypes(side):
    rng = np.random.default_rng(1)
    full = random_table(rng, 20)
    empty = full.iloc[:0]
    reference, query = {'reference': (empty, full), 'query': (full, empty), 'both': (empty, empty)}[side]
    pairs = same(reference, query, BIN)
    assert pairs.empty and list(pairs.columns) == ['i', 'j', 'distance']


def test_loop_pairs_without_a_shared_chromosome_pair_are_empty():
    pairs = same(table([('chr1', 100000, 'chr1', 500000)]), table([('chr2', 100000, 'chr2', 500000)]), BIN)
    assert pairs.empty


def test_loop_pairs_keep_the_distance_dtype_of_the_start_columns_and_ignore_the_input_index():
    rng = np.random.default_rng(2)
    for dtype in ('int32', 'int64', 'float64'):
        reference, query = random_table(rng, 80, span=20), random_table(rng, 70, span=20)
        reference, query = (f.astype({'start1': dtype, 'start2': dtype}) for f in (reference, query))
        new = same(reference, query, BIN)
        assert new.distance.dtype == np.dtype(dtype) and (new.i.dtype, new.j.dtype) == (np.int64, np.int64)
    shifted = query.set_axis(np.arange(len(query))[::-1] + 1000)
    assert_frame_equal(loop_pairs(reference, shifted, BIN), loop_pairs(reference, query, BIN))


def test_loop_pairs_return_the_same_rows_when_the_candidate_block_is_small(monkeypatch):
    rng = np.random.default_rng(9)
    reference, query = random_table(rng, 300, span=30), random_table(rng, 300, span=30)
    module = operator_module('interval_relations')
    whole = loop_pairs(reference, query, 3 * BIN)
    monkeypatch.setattr(module, 'PAIR_BLOCK', 50)
    assert_frame_equal(loop_pairs(reference, query, 3 * BIN), whole)
    same(reference, query, 3 * BIN)


def test_loop_pairs_do_not_build_the_per_chromosome_product():
    """6000 loops on one chromosome pair: the product is 3.6e7 candidate pairs (well over a GB through a merge); the
    windowed join holds only the pairs that are near on start1."""
    import tracemalloc

    rng = np.random.default_rng(4)
    n = 6000
    frame = table([('chr1', int(a) * BIN, 'chr1', int(a) * BIN + 100 * BIN) for a in rng.integers(0, 20_000, n)])
    tracemalloc.start()
    pairs = loop_pairs(frame, frame, BIN)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert len(pairs) < 20 * n and (pairs.distance <= BIN).all()
    assert peak < 150e6
