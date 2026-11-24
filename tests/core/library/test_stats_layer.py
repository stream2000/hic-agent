"""The statistics layer of the genomics asset layer (stage 3, step 1): `operators/_stats.py` and `_spatial_null.py`. Nothing
in a plan, measure or card calls them yet; these tests hold them to known answers on synthetic data: exact p-values
enumerated by hand on tiny cases, the floors of the design table, the rank-sum against scipy, BH against a worked
example, the spatial-null bounds, and `describe_small` never giving a p. Synthetic data only."""
import ast
import itertools
import math
import sys

import numpy as np
import pytest
from scipy import stats as sp

from assets.operators import _spatial_null as sn
from assets.operators import _stats as st
from tests.helpers.library_tree import REPO

# ------------------------------------------------------------------------ known exact p-values, enumerated by hand


def test_three_vs_three_separated_is_the_floor_and_one_swap_is_twice_that():
    # 20 label assignments. All three condition values above all three reference values: only the observed assignment is
    # that extreme (1/20 one-sided), so p = 2/20.
    res = st.replicate_permutation([1, 2, 3], [4, 5, 6])
    assert res['p'] == pytest.approx(0.10)
    assert res['n_assignments'] == 20 and res['exact'] is True
    # reference {1,2,4}, condition {3,5,6}: condition sum 14. Of the 3-subsets of 1..6 two have sum >= 14 ({3,5,6}, {4,5,6})
    # and 19 have sum <= 14 (all but {4,5,6}): p = 2 * min(2/20, 19/20) = 0.20.
    assert st.replicate_permutation([1, 2, 4], [3, 5, 6])['p'] == pytest.approx(0.20)


def test_four_vs_four_separated_is_two_over_seventy_and_one_overlap_doubles_it():
    # 70 assignments; all separated: 1/70 one-sided, so 2/70.
    assert st.replicate_permutation([1, 2, 3, 4], [5, 6, 7, 8])['p'] == pytest.approx(2 / 70)
    # reference {1,2,3,5}, condition {4,6,7,8}: sum 25. 4-subsets of 1..8 with sum >= 25: {5,6,7,8}=26 and {4,6,7,8}=25.
    # p = 2 * 2/70 = 4/70.
    assert st.replicate_permutation([1, 2, 3, 5], [4, 6, 7, 8])['p'] == pytest.approx(4 / 70)


def test_paired_sign_flip_with_four_pairs_by_hand():
    # n = 4: 16 sign vectors. d = (1,2,3,4): only the all-positive vector reaches the sum 10, so p = 2/16.
    res = st.sign_flip(differences=[1, 2, 3, 4])
    assert res['p'] == pytest.approx(2 / 16) and res['p_floor'] == pytest.approx(2 / 16) and res['n_assignments'] == 16
    # d = (1,2,3,-4), signed sum 2 = 10 - 2S with S the sum of the flipped values. Sum >= 2 means S <= 4: subsets {}, {1},
    # {2}, {3}, {4}, {1,2}, {1,3} = 7 of 16. Sum <= 2 means S >= 4: 16 - 5 = 11 ({} {1} {2} {3} {1,2} are < 4). p = 2 * 7/16.
    res = st.sign_flip(differences=[1, 2, 3, -4])
    assert res['p'] == pytest.approx(14 / 16)
    # treated and control give the same d
    assert st.sign_flip([2, 4, 6, 4], [1, 2, 3, 8])['p'] == pytest.approx(res['p'])
    # the interval of an exact test is [min d, max d] at 1 - 2/16 for n = 4 (m = 1)
    assert (res['ci_low'], res['ci_high'], res['ci_level']) == (-4.0, 3.0, pytest.approx(0.875))


def _brute_force_p(ref, cond):
    pool = np.array(list(ref) + list(cond), dtype=float)
    nc = len(cond)
    stats = [pool[list(c)].mean() - np.delete(pool, list(c)).mean() for c in itertools.combinations(range(pool.size), nc)]
    obs = np.mean(cond) - np.mean(ref)
    ge = sum(s >= obs - 1e-12 for s in stats) / len(stats)
    le = sum(s <= obs + 1e-12 for s in stats) / len(stats)
    return min(1.0, 2 * min(ge, le))


def test_the_permutation_p_equals_a_brute_force_enumeration_on_random_small_data():
    rng = np.random.default_rng(7)
    for n1, n2 in [(3, 3), (3, 4), (4, 4), (5, 3)]:
        ref, cond = rng.normal(size=n1).round(2), rng.normal(0.8, size=n2).round(2)
        assert st.replicate_permutation(ref, cond)['p'] == pytest.approx(_brute_force_p(ref, cond))


def test_the_interval_is_the_set_of_shifts_the_test_does_not_reject():
    # 3 vs 3 reaches 90 % at best (2/20 off each tail): the finite interval is the one at alpha = 0.1.
    ref, cond = [1.0, 2.0, 3.0], [4.0, 5.0, 6.0]
    res = st.replicate_permutation(ref, cond, alpha=0.1)
    assert res['ci_level'] == pytest.approx(0.90)
    grid = np.arange(-3, 9, 0.005)

    def not_rejected(delta):                    # both one-sided tails above alpha / 2 = 0.05, on the data shifted by delta
        shifted = np.array(cond) - delta
        pool = np.concatenate([ref, shifted])
        obs = shifted.mean() - np.mean(ref)
        stats = [pool[list(c)].mean() - np.delete(pool, list(c)).mean() for c in itertools.combinations(range(6), 3)]
        ge = np.mean([s >= obs - 1e-9 for s in stats])
        le = np.mean([s <= obs + 1e-9 for s in stats])
        return ge > 0.05 and le > 0.05

    inside = [d for d in grid if not_rejected(d)]
    assert res['ci_low'] == pytest.approx(min(inside), abs=0.01) and res['ci_high'] == pytest.approx(max(inside), abs=0.01)
    assert res['ci_low'] <= res['effect'] <= res['ci_high']


def test_the_log2_ratio_has_the_same_p_and_an_interval_on_the_ratio():
    ref, cond = [1.0, 2.0, 3.0, 4.0], [4.0, 6.0, 8.0, 9.0]
    d, r = st.replicate_permutation(ref, cond), st.replicate_permutation(ref, cond, effect_kind='log2_ratio')
    assert r['p'] == pytest.approx(d['p'])
    assert r['effect'] == pytest.approx(math.log2(np.mean(cond) / np.mean(ref)))
    assert r['ci_low'] <= r['effect'] <= r['ci_high']
    with pytest.raises(ValueError):
        st.replicate_permutation([0.0, 1, 2], [1, 2, 3], effect_kind='log2_ratio')


def test_swapping_reference_and_condition_negates_the_effect_and_keeps_p():
    a, b = [1.0, 2.5, 3.0, 4.1], [3.0, 4.4, 6.0, 7.7]
    x, y = st.replicate_permutation(a, b), st.replicate_permutation(b, a)
    assert x['p'] == pytest.approx(y['p']) and x['effect'] == pytest.approx(-y['effect'])
    assert x['ci_low'] == pytest.approx(-y['ci_high']) and x['ci_high'] == pytest.approx(-y['ci_low'])
    p1, p2 = st.sign_flip(a, b), st.sign_flip(b, a)
    assert p1['p'] == pytest.approx(p2['p']) and p1['effect'] == pytest.approx(-p2['effect'])


def test_a_monte_carlo_p_is_seeded_never_zero_and_close_to_the_exact_one():
    ref, cond = [1.0, 2.0, 3.5, 4.0, 5.0, 6.0], [3.0, 5.5, 6.5, 7.0, 9.0, 10.0]
    exact = st.replicate_permutation(ref, cond)
    mc = st.replicate_permutation(ref, cond, exact_limit=1, B=19999, seed=3)
    assert mc['exact'] is False and mc['n_draws'] == 19999 and mc['seed'] == 3
    assert mc['p'] == pytest.approx(exact['p'], abs=0.01)
    assert mc['p'] == st.replicate_permutation(ref, cond, exact_limit=1, B=19999, seed=3)['p']
    assert mc['p_floor'] == pytest.approx(2 / 20000)
    sep = st.replicate_permutation([1, 2, 3, 4, 5, 6], [7, 8, 9, 10, 11, 12], exact_limit=1, B=99, seed=1)
    assert sep['p'] >= 2 / 100 and sep['p'] > 0


def test_a_pair_table_test_for_four_vs_four_reaches_two_over_seventy():
    labels = ['a'] * 4 + ['b'] * 4
    dist = np.where(np.equal.outer(labels, labels), 1.0, 5.0)
    np.fill_diagonal(dist, 0.0)
    res = st.distance_permutation(dist, labels, reference='a', condition='b')
    assert res['p'] == pytest.approx(2 / 70) and res['p_floor'] == pytest.approx(2 / 70)
    assert res['effect'] == pytest.approx(4.0) and res['n'] == {'reference': 4, 'condition': 4}
    sim = st.distance_permutation(6.0 - dist, labels, reference='a', condition='b', kind='similarity')
    assert sim['p'] == pytest.approx(2 / 70) and sim['effect'] == pytest.approx(-4.0)
    # no separation: every pair the same -> p = 1
    flat = np.ones((8, 8))
    assert st.distance_permutation(flat, labels, reference='a', condition='b')['p'] == pytest.approx(1.0)
    # 4 vs 6: the partition is unique, so the floor is 1/210
    labels = ['a'] * 4 + ['b'] * 6
    d46 = np.where(np.equal.outer(labels, labels), 1.0, 5.0)
    res = st.distance_permutation(d46, labels, reference='a', condition='b')
    assert res['p'] == pytest.approx(1 / 210) and res['p_floor'] == pytest.approx(1 / 210)


# ----------------------------------------------------------------------------------- the floors of the design table


@pytest.mark.parametrize('n1, n2, floor', [(2, 2, 0.333), (3, 3, 0.10), (4, 4, 0.0286), (4, 6, 0.0095), (6, 6, 0.0022)])
def test_the_two_sided_floors_of_the_design_table(n1, n2, floor):
    assert st.exact_floor(n1, n2) == pytest.approx(floor, rel=0.02)     # the table rounds to two figures
    assert st.exact_floor(n1, n2) == pytest.approx(2 / math.comb(n1 + n2, n1))
    if min(n1, n2) >= 3:                          # the full separation gives exactly the floor, and no p goes below it
        res = st.replicate_permutation(range(1, n1 + 1), range(n1 + 1, n1 + n2 + 1))
        assert res['p'] == pytest.approx(res['p_floor']) == pytest.approx(st.exact_floor(n1, n2))
        rng = np.random.default_rng(n1 * 10 + n2)
        for _ in range(5):
            r = st.replicate_permutation(rng.normal(size=n1), rng.normal(size=n2))
            assert r['p'] >= r['p_floor'] - 1e-12
    else:
        with pytest.raises(st.TooSmallForTest):
            st.replicate_permutation([1, 2], [3, 4])


def test_the_paired_and_trend_floors_of_the_design_table():
    assert [st.sign_flip_floor(n) for n in (2, 3, 4, 5, 6, 8)] == pytest.approx([0.5, 0.25, 0.125, 0.0625, 0.03125, 0.0078125])
    assert st.sign_flip_floor(4) == pytest.approx(2 / 2 ** 4)
    assert st.sign_flip(differences=[1, 2, 3, 4, 5])['p'] == pytest.approx(2 / 32)
    # Jonckheere-Terpstra: k = 3, n = 2 -> 90 arrangements; k = 4, n = 2 -> 2520
    jt3 = st.jonckheere_terpstra([[1, 2], [3, 4], [5, 6]], direction='increasing')
    assert jt3['n_assignments'] == 90 and jt3['p'] == pytest.approx(1 / 90) == pytest.approx(jt3['p_floor'])
    jt4 = st.jonckheere_terpstra([[1, 2], [3, 4], [5, 6], [7, 8]], direction='increasing')
    assert jt4['n_assignments'] == 2520 and jt4['p'] == pytest.approx(1 / 2520)
    # Kendall with one sample per time point: k! orderings; 0.17, 0.042, 0.0083
    for k, floor in [(3, 0.167), (4, 0.0417), (5, 0.00833)]:
        res = st.kendall_trend(list(range(k)), direction='increasing')
        assert res['p'] == pytest.approx(1 / math.factorial(k)) == pytest.approx(floor, rel=0.01)
        assert res['p_floor'] == pytest.approx(1 / math.factorial(k))
    # a direction that the data do not follow gives a large p, not the floor
    assert st.kendall_trend([4, 3, 2, 1], direction='increasing')['p'] == pytest.approx(1.0)


def test_page_is_exact_by_permuting_within_each_subject():
    # three subjects, three time points, every subject increasing: 6**3 = 216 assignments, one is as extreme
    res = st.page([[1, 2, 3], [2, 3, 5], [0, 4, 9]], direction='increasing')
    assert res['n_assignments'] == 216 and res['p'] == pytest.approx(1 / 216) and res['statistic'] == 3 * (1 * 1 + 2 * 2 + 3 * 3) * 1
    assert st.page([[3, 2, 1], [5, 3, 2], [9, 4, 0]], direction='increasing')['p'] == pytest.approx(1.0)
    with pytest.raises(st.TooSmallForTest):
        st.page([[1, 2, 3], [2, 3, 4]], direction='increasing')


def test_a_trend_needs_a_declared_direction():
    with pytest.raises(ValueError):
        st.kendall_trend([1, 2, 3], direction='either')
    with pytest.raises(TypeError):
        st.jonckheere_terpstra([[1, 2], [3, 4], [5, 6]])


# ------------------------------------------------------------------------------------------- the rank-sum on positions


def test_the_rank_sum_agrees_with_scipy_and_with_the_normal_formula_on_a_fixed_seed():
    rng = np.random.default_rng(20261123)
    ref, cond = rng.normal(0.0, 1.0, 400), rng.normal(0.25, 1.0, 350)
    res = st.rank_sum_positions(ref, cond)
    scipy_p = sp.mannwhitneyu(cond, ref, alternative='two-sided', method='asymptotic').pvalue
    assert res['p'] == pytest.approx(scipy_p, rel=1e-12)
    n1, n2 = cond.size, ref.size
    ranks = sp.rankdata(np.concatenate([cond, ref]))
    u = ranks[:n1].sum() - n1 * (n1 + 1) / 2
    z = (abs(u - n1 * n2 / 2) - 0.5) / math.sqrt(n1 * n2 * (n1 + n2 + 1) / 12)
    assert res['p'] == pytest.approx(2 * sp.norm.sf(z), rel=1e-9)
    assert res['statistic'] == pytest.approx(u) and res['auc'] == pytest.approx(u / (n1 * n2))
    assert res['effect'] == pytest.approx(cond.mean() - ref.mean()) and res['effect_kind'] == 'difference'
    assert res['unit'] == 'positions of pooled maps' and res['n'] == {'reference': 400, 'condition': 350}
    assert res['method'] == 'rank_sum' and res['p_method'] == 'asymptotic' and res['p_floor'] is None


def test_the_rank_sum_is_exact_on_small_untied_samples_and_states_its_unit():
    res = st.rank_sum_positions([1, 2, 3, 4], [5, 6, 7, 8])
    assert res['p'] == pytest.approx(2 / 70) and res['p_floor'] == pytest.approx(2 / 70) and res['p_method'] == 'exact'
    assert 'not replicates' in res['note']
    # many positions give a tiny p whatever the number of replicates behind them: this is why the unit is stated
    rng = np.random.default_rng(1)
    big = st.rank_sum_positions(rng.normal(0, 1, 20000), rng.normal(0.2, 1, 20000))
    assert big['p'] < 1e-30 and big['unit'] == st.POSITIONS
    assert st.rank_sum_positions([1, 2, 4], [2, 4, 8], effect_kind='log2_ratio')['effect'] == pytest.approx(math.log2(14 / 7) )


# --------------------------------------------------------------------------------------------------------------- BH


def test_bh_on_a_worked_example():
    # p = 0.01, 0.04, 0.03, 0.005 (m = 4). Sorted: 0.005 (1) -> 0.02, 0.01 (2) -> 0.02, 0.03 (3) -> 0.04, 0.04 (4) -> 0.04.
    res = st.bh([0.01, 0.04, 0.03, 0.005])
    assert res['q'] == pytest.approx([0.02, 0.04, 0.04, 0.02]) and res['m'] == 4 and res['reject'] == [True] * 4
    # the 15 p-values of Benjamini & Hochberg 1995: at 0.05 the 4 smallest are rejected (0.0095 <= 4 * 0.05 / 15, 0.0201 > 5 * 0.05 / 15)
    p = [0.0001, 0.0004, 0.0019, 0.0095, 0.0201, 0.0278, 0.0298, 0.0344, 0.0459, 0.3240, 0.4262, 0.5719, 0.6528, 0.7590, 1.0]
    res = st.bh(p)
    assert sum(res['reject']) == 4
    assert res['q'][:4] == pytest.approx([0.0001 * 15, 0.0004 * 7.5, 0.0019 * 5, 0.0095 * 15 / 4])
    shuffled = list(np.random.default_rng(3).permutation(len(p)))
    back = st.bh([p[i] for i in shuffled])
    assert [back['q'][shuffled.index(i)] for i in range(len(p))] == pytest.approx(res['q'])
    assert all(a <= b + 1e-15 for a, b in zip(res['q'], res['q'][1:]))                    # monotone in p
    assert max(res['q']) <= 1.0


def test_bh_leaves_nan_out_of_the_family_and_flags_floors():
    res = st.bh([0.01, float('nan'), 0.04, 0.03, 0.005])
    assert res['m'] == 4 and res['q'][1] is None and res['q'][0] == pytest.approx(0.02)
    # 4 vs 4 floors (0.0286) are not above alpha, but in a family of 5 the bar is alpha / 5 = 0.01
    flags = st.bh([0.03] * 5, floors=[st.exact_floor(4, 4)] * 5)
    assert flags['p_floor_above_alpha'] == [False] * 5 and flags['family_cannot_pass'] is True
    # a 3 vs 3 row's floor 0.10 is above alpha
    assert st.bh([0.1, 0.2], floors=[0.1, st.exact_floor(8, 8)])['p_floor_above_alpha'] == [True, False]
    assert st.bh([0.001, 0.2], floors=[0.0005, 0.0005])['family_cannot_pass'] is False


# ------------------------------------------------------------------------------------ the replicate-derived null


def test_the_replicate_null_finds_planted_positions_and_never_gives_p_zero():
    rng = np.random.default_rng(11)
    n = 2000
    base = rng.normal(10, 1, n)
    ref = base[:, None] + rng.normal(0, 0.3, (n, 3))
    cond = base[:, None] + rng.normal(0, 0.3, (n, 3))
    planted = np.arange(0, 60)
    cond[planted] += 3.0
    res = st.replicate_null_positions(ref, cond)
    p, q, rej = np.array(res['p']), np.array(res['q']), np.array(res['reject'])
    assert p.min() > 0 and res['unit'] == 'positions' and res['family_size'] == n
    assert rej[planted].mean() > 0.95 and rej[60:].mean() < 0.02
    assert res['n'] == {'reference': 3, 'condition': 3, 'positions': n}
    assert res['p_floor']['0'] == pytest.approx(1 / (1 + res['n_null']['0']))
    assert q[np.argsort(p)].tolist() == sorted(q.tolist())                                   # q is monotone in p
    with pytest.raises(ValueError):
        st.replicate_null_positions(ref[:, :1], cond[:, :1])


def test_the_replicate_null_works_within_strata_and_leaves_missing_positions_out():
    rng = np.random.default_rng(5)
    ref, cond = rng.normal(0, 1, (300, 2)), rng.normal(0, 1, (300, 2))
    ref[7, 0] = np.nan
    strata = st.abundance_strata(np.abs(ref).mean(axis=1) + 0, 3)
    res = st.replicate_null_positions(ref, cond, strata=strata)
    assert res['p'][7] is None and res['q'][7] is None and res['family_size'] == 299
    assert len(res['n_null']) == len(set(strata[np.arange(300) != 7]))


# --------------------------------------------------------------------------------------------- n <= 2: no p, ever


@pytest.mark.parametrize('ref, cond', [([1.0], [2.0]), ([1.0], [2.0, 3.0]), ([1.0, 2.0], [3.0, 4.0]), ([1.0, 2.0], [1.5, 3.0]),
                                       ([5.0, 4.0], [1.0])])
def test_describe_small_never_returns_a_p(ref, cond):
    res = st.describe_small(ref, cond)
    forbidden = {'p', 'q', 'p_value', 'p_floor', 'p_method', 'ci_low', 'ci_high', 'ci_level', 'family'}
    assert not forbidden & set(res)
    assert 'n_too_small_for_test' in res['flags']
    assert res['n'] == {'reference': len(ref), 'condition': len(cond)}
    assert res['effect'] == pytest.approx(np.mean(cond) - np.mean(ref))


def test_describe_small_flags_are_the_extreme_ruler_as_a_description():
    sep = st.describe_small([1.0, 2.0], [3.0, 4.0])
    assert 'outside_replicate_range' in sep['flags'] and 'within_replicate_range' not in sep['flags']
    assert sep['reference_range'] == [1.0, 2.0] and sep['condition_range'] == [3.0, 4.0]
    assert sep['floor'] == pytest.approx(1 / 3)
    over = st.describe_small([1.0, 3.0], [2.0, 4.0])
    assert 'within_replicate_range' in over['flags'] and 'outside_replicate_range' not in over['flags']
    single = st.describe_small([1.0, 2.0], [5.0])
    assert 'single_sample_side' in single['flags'] and 'outside_replicate_range' in single['flags']
    both = st.describe_small([1.0], [2.0])
    assert 'single_sample_side' in both['flags'] and not {'outside_replicate_range', 'within_replicate_range'} & set(both['flags'])


# ----------------------------------------------------------------------------------------------------- spatial nulls

CHROM = {'chr1': 1_000_000, 'chr2': 600_000}


def overlap_with(fixed):
    """The statistic: how many regions overlap at least one interval of the fixed set."""
    fixed = {c: np.asarray(a) for c, a in fixed.items()}

    def statistic(regions):
        total = 0
        for chrom, a in regions.items():
            f = fixed.get(chrom)
            if f is None or f.shape[0] == 0 or a.shape[0] == 0:
                continue
            f = f[np.argsort(f[:, 0])]
            ends = np.maximum.accumulate(f[:, 1])
            k = np.searchsorted(f[:, 0], a[:, 1], side='left')              # fixed intervals starting before the region's end
            total += int(((k > 0) & (ends[np.maximum(k - 1, 0)] > a[:, 0])).sum())
        return float(total)
    return statistic


def planted():
    starts = np.arange(50_000, 950_000, 45_000)
    fixed = {'chr1': np.stack([starts, starts + 1000], axis=1)}
    return fixed, {'chr1': fixed['chr1'].copy()}


def test_the_spatial_p_is_between_the_floor_and_one_and_a_planted_overlap_reaches_the_floor():
    fixed, regions = planted()
    for B in (99, 1000):
        for name, fn in (('circular_shift', lambda **k: sn.circular_shift(regions, CHROM, overlap_with(fixed), **k)),
                         ('shuffle_in_universe',
                          lambda **k: sn.shuffle_in_universe(regions, {'chr1': [[0, CHROM['chr1']]]}, overlap_with(fixed), **k))):
            res = fn(B=B, seed=4)
            assert res['method'] == name and res['p_floor'] == pytest.approx(1 / (B + 1))
            assert 1 / (B + 1) <= res['p'] <= 1.0
            # a planted overlap is rarely matched at random: at the floor, or within a few draws of it (a shift of less than a
            # bin width puts the whole set back on its partners, which a few draws in a thousand do)
            assert res['p'] <= 4 / (B + 1)
            assert res['fold'] > 1 and res['log2_fold'] > 0 and res['statistic'] == len(regions['chr1'])
            assert res['n_draws_at_least_as_extreme'] == round(res['p'] * (B + 1)) - 1 and res['B'] == B
            assert res['unit'] == 'random placements' and res['null_low'] <= res['null_mean'] <= res['null_high']
    sh = sn.shuffle_in_universe(regions, {'chr1': [[0, CHROM['chr1']]]}, overlap_with(fixed), B=99, seed=4)
    assert sh['p'] == pytest.approx(1 / 100)                                  # at the floor


def test_an_observed_value_below_the_null_gives_p_one_and_the_default_B_is_a_thousand():
    fixed, _ = planted()
    away = {'chr1': np.array([[10, 20], [10_000, 10_020]])}                     # overlaps nothing
    res = sn.shuffle_in_universe(away, {'chr1': [[0, CHROM['chr1']]]}, overlap_with(fixed), seed=2)
    assert res['B'] == 1000 and res['p'] == pytest.approx(1.0) and res['fold'] == pytest.approx(0.0)
    two = sn.shuffle_in_universe(away, {'chr1': [[0, CHROM['chr1']]]}, overlap_with(fixed), B=199, seed=2, alternative='two-sided')
    assert two['p_floor'] == pytest.approx(2 / 200) and 2 / 200 <= two['p'] <= 1.0
    less = sn.shuffle_in_universe(away, {'chr1': [[0, CHROM['chr1']]]}, overlap_with(fixed), B=199, seed=2, alternative='less')
    assert 1 / 200 <= less['p'] <= 1.0
    with pytest.raises(ValueError):
        sn.circular_shift(away, CHROM, overlap_with(fixed), B=9, alternative='sideways')


def test_the_p_of_a_random_draw_set_is_roughly_uniform_and_never_below_the_floor():
    rng = np.random.default_rng(8)
    fixed = {'chr1': np.stack([np.arange(40_000, 960_000, 30_000), np.arange(40_000, 960_000, 30_000) + 5000], axis=1)}
    ps = []
    for i in range(30):
        pos = np.sort(rng.integers(0, 990_000, 40))
        ps.append(sn.circular_shift({'chr1': np.stack([pos, pos + 1000], axis=1)}, CHROM, overlap_with(fixed), B=99, seed=i)['p'])
    assert min(ps) >= 1 / 100 and max(ps) <= 1.0 and 0.2 < np.mean(ps) < 0.8


def test_a_circular_shift_keeps_each_chromosomes_set_size_widths_and_spacing():
    rng = np.random.default_rng(3)
    regions = {c: np.stack([np.sort(rng.integers(0, L - 3000, 25)), np.zeros(25, dtype=int)], axis=1) for c, L in CHROM.items()}
    for a in regions.values():
        a[:, 1] = a[:, 0] + rng.integers(200, 2000, a.shape[0])
    seen = []

    def statistic(r):
        seen.append(r)
        return 0.0

    sn.circular_shift(regions, CHROM, statistic, B=5, seed=9)
    assert len(seen) == 6                                                      # the observed set, then B draws
    for draw in seen[1:]:
        for chrom, a in regions.items():
            moved = draw[chrom]
            assert moved.shape == a.shape
            assert sorted(moved[:, 1] - moved[:, 0]) == sorted(a[:, 1] - a[:, 0])        # widths
            L = CHROM[chrom]
            gaps = lambda s: sorted(np.diff(np.sort(s % L), append=np.sort(s % L)[0] + L).tolist())
            assert gaps(moved[:, 0]) == gaps(a[:, 0])                                     # spacing around the circle
            assert (moved[:, 0] >= 0).all() and (moved[:, 0] < L).all()
        assert not np.array_equal(draw['chr1'], seen[0]['chr1'])
    with pytest.raises(ValueError):
        sn.circular_shift({'chrX': np.array([[0, 10]])}, CHROM, statistic, B=2)


def test_a_shuffle_keeps_widths_chromosomes_and_stays_inside_the_universe():
    universe = {'chr1': np.array([[100_000, 130_000], [400_000, 410_000], [700_000, 900_000]]),
                'chr2': np.array([[0, 50_000]])}
    regions = {'chr1': np.array([[100_000, 101_000], [400_500, 402_500], [800_000, 800_100], [120_000, 125_000]]),
               'chr2': np.array([[10_000, 12_000]])}
    seen = []
    sn.shuffle_in_universe(regions, universe, lambda r: seen.append(r) or 0.0, B=200, seed=5)
    assert len(seen) == 201
    obs = seen[0]
    for draw in seen[1:]:
        for chrom in regions:
            a, d = obs[chrom], draw[chrom]
            assert d.shape == a.shape and (d[:, 1] - d[:, 0] == a[:, 1] - a[:, 0]).all()
            for s, e in d:
                assert any(u0 <= s and e <= u1 for u0, u1 in universe[chrom])
    # every interval gets draws: a 200-draw sample puts regions in all three chr1 intervals
    hits = {i for draw in seen[1:] for s, e in draw['chr1'][:1] for i, (u0, u1) in enumerate(universe['chr1']) if u0 <= s and e <= u1}
    assert hits == {0, 1, 2}


def test_positions_outside_the_universe_change_neither_the_observed_value_nor_the_null():
    universe = {'chr1': np.array([[100_000, 300_000], [500_000, 700_000]])}
    fixed = {'chr1': np.array([[150_000, 152_000], [520_000, 522_000], [650_000, 651_000]])}
    inside = {'chr1': np.array([[150_500, 151_500], [520_500, 521_500], [660_000, 661_000]])}
    outside = np.array([[10_000, 11_000], [350_000, 351_000], [900_000, 901_000]])          # not measurable
    padded = {'chr1': np.vstack([inside['chr1'], outside])}
    fixed_padded = {'chr1': np.vstack([fixed['chr1'], [[10_000, 12_000], [900_000, 905_000]]])}
    a = sn.shuffle_in_universe(inside, universe, overlap_with(sn.restrict_to_universe(fixed, universe)[0]), B=300, seed=6)
    b = sn.shuffle_in_universe(padded, universe, overlap_with(sn.restrict_to_universe(fixed_padded, universe)[0]), B=300, seed=6)
    assert (a['statistic'], a['null_mean'], a['null_low'], a['null_high'], a['p']) == (b['statistic'], b['null_mean'], b['null_low'], b['null_high'], b['p'])
    assert a['n_dropped_outside_universe'] == 0 and b['n_dropped_outside_universe'] == 3 and a['n'] == b['n']


def test_restrict_to_universe_merges_touching_intervals():
    kept, dropped = sn.restrict_to_universe({'chr1': np.array([[10, 40], [45, 60], [20, 30]])},
                                            {'chr1': np.array([[0, 30], [30, 50], [100, 200]])})
    assert dropped == 1 and kept['chr1'].tolist() == [[10, 40], [20, 30]]


# -------------------------------------------------------- the exact rank-sum over samples, strata (stage 3, S3-2)


def _brute_rank_p(ref, cond):
    """Two-sided p of the rank-sum by enumerating every label assignment, with midranks for ties (independent of the code)."""
    pool = np.array(list(ref) + list(cond), dtype=float)
    ranks = sp.rankdata(pool)
    nc = len(cond)
    sums = [ranks[list(c)].sum() for c in itertools.combinations(range(pool.size), nc)]
    obs = ranks[len(ref):].sum()
    ge = sum(s >= obs - 1e-9 for s in sums) / len(sums)
    le = sum(s <= obs + 1e-9 for s in sums) / len(sums)
    return min(1.0, 2 * min(ge, le))


def test_the_rank_sum_over_samples_has_the_floors_of_the_design_table_when_everything_is_separated():
    # 3 vs 3: rank sum 15 is reached by one of 20 assignments, so p = 2/20 = 0.10 = the floor
    res = st.rank_sum_samples([1, 2, 3], [4, 5, 6])
    assert res['p'] == pytest.approx(0.10) and res['p_floor'] == pytest.approx(0.10) and res['n_assignments'] == 20
    assert res['unit'] == 'replicates' and res['exact'] is True and res['n'] == {'reference': 3, 'condition': 3}
    assert st.rank_sum_samples([1, 2, 3, 4], [5, 6, 7, 8])['p'] == pytest.approx(2 / 70)             # 4 vs 4
    res = st.rank_sum_samples([1, 2, 3, 4], [5, 6, 7, 8, 9, 10])                                       # 4 vs 6
    assert res['p'] == pytest.approx(2 / 210) and res['p_floor'] == pytest.approx(2 / 210)
    res = st.rank_sum_samples(list(range(1, 8)), list(range(8, 20)))                                   # 7 vs 12
    assert res['p_floor'] == pytest.approx(2 / math.comb(19, 7))


def test_the_rank_sum_over_samples_by_hand_on_an_overlap_and_the_two_orders_agree():
    # reference {1,2,4}, condition {3,5,6}: ranks 3, 5, 6 sum to 14; 2 of the 20 subsets reach >= 14 ({3,5,6}, {4,5,6})
    res = st.rank_sum_samples([1, 2, 4], [3, 5, 6])
    assert res['p'] == pytest.approx(2 * 2 / 20) and res['statistic'] == 14.0
    assert st.rank_sum_samples([3, 5, 6], [1, 2, 4])['p'] == pytest.approx(res['p'])          # antisymmetric: swapping keeps p
    assert res['auc'] == pytest.approx((14 - 6) / 9)                                           # U = 8 of 9 pairs


def test_the_rank_sum_over_samples_equals_a_brute_force_enumeration_with_ties():
    rng = np.random.default_rng(11)
    for n1, n2 in [(3, 3), (3, 5), (4, 4), (5, 3), (4, 6)]:
        ref, cond = rng.integers(0, 6, n1), rng.integers(1, 8, n2)           # small integers: many ties
        assert st.rank_sum_samples(ref, cond)['p'] == pytest.approx(_brute_rank_p(ref, cond))
    assert st.rank_sum_samples([1, 1, 2], [2, 3, 3])['p'] == pytest.approx(_brute_rank_p([1, 1, 2], [2, 3, 3]))


def test_the_rank_sum_over_samples_agrees_with_scipy_where_no_approximation_is_involved():
    ref, cond = [1.1, 2.3, 2.9, 4.2], [3.5, 5.1, 6.0, 7.7, 8.3]
    ours = st.rank_sum_samples(ref, cond)
    theirs = sp.mannwhitneyu(cond, ref, alternative='two-sided', method='exact')
    assert ours['p'] == pytest.approx(theirs.pvalue)
    assert ours['statistic'] - 5 * 6 / 2 == theirs.statistic


def test_the_hodges_lehmann_shift_and_its_interval_for_three_vs_three_by_hand():
    # all nine differences condition - reference of 4,5,6 against 1,2,3 are 1,2,2,3,3,3,4,4,5: the median is 3. The
    # smallest rank-sum (U = 0) has probability 1/20 > 0.025, so k = 1 and the interval is [min, max] = [1, 5] at 1 - 2/20.
    res = st.rank_sum_samples([1, 2, 3], [4, 5, 6])
    assert (res['effect'], res['ci_low'], res['ci_high']) == (3.0, 1.0, 5.0)
    assert res['ci_level'] == pytest.approx(0.90) and res['ci_level_requested'] == pytest.approx(0.95)
    # 5 vs 5 (252 assignments): U = 0, 1, 2, 3 occur in 1, 1, 2, 3 of them, so P(U <= 2) = 4/252 <= 0.025 < P(U <= 3) = 7/252:
    # k = 3, the interval runs from the 3rd smallest to the 3rd largest difference, at the level 1 - 2 * 4/252
    res = st.rank_sum_samples([1, 2, 3, 4, 5], [6, 7, 8, 9, 11])
    diffs = sorted(c - r for c in [6, 7, 8, 9, 11] for r in [1, 2, 3, 4, 5])
    assert (res['ci_low'], res['ci_high']) == (diffs[2], diffs[-3])
    assert res['ci_level'] == pytest.approx(1 - 2 * 4 / 252)
    # 4 vs 4: P(U <= 0) = 1/70 <= 0.025 < P(U <= 1) = 2/70, so k = 1: the extreme differences, at 1 - 2/70
    res = st.rank_sum_samples([1, 2, 3, 4], [5, 6, 7, 9])
    assert (res['ci_low'], res['ci_high'], res['ci_level']) == (1.0, 8.0, pytest.approx(1 - 2 / 70))


def test_the_interval_of_the_rank_sum_is_the_shifts_the_test_does_not_reject():
    ref, cond = [1.0, 2.0, 3.0], [4.0, 5.0, 6.0]
    res = st.rank_sum_samples(ref, cond)
    level = res['ci_level']
    inside = [c - (res['ci_low'] + 1e-6) for c in cond]                 # shifting the condition back by a value inside
    outside = [c - (res['ci_low'] - 1e-6) for c in cond]                # ... and by one just outside the interval
    assert st.rank_sum_samples(ref, inside)['p'] > 1 - level            # not rejected at the achieved level
    assert st.rank_sum_samples(ref, outside)['p'] <= 1 - level + 1e-12  # rejected


def test_a_log2_ratio_rank_sum_has_the_same_p_and_a_shift_on_the_log_scale():
    ref, cond = [1.0, 2.0, 4.0], [3.0, 8.0, 16.0]
    a, b = st.rank_sum_samples(ref, cond), st.rank_sum_samples(ref, cond, effect_kind='log2_ratio')
    assert a['p'] == b['p']
    assert b['effect'] == pytest.approx(float(np.median([math.log2(c) - math.log2(r) for c in cond for r in ref])))
    with pytest.raises(ValueError):
        st.rank_sum_samples([0.0, 1.0, 2.0], [3.0, 4.0, 5.0], effect_kind='log2_ratio')


def test_the_rank_sum_over_samples_draws_above_the_exact_limit_and_never_returns_zero():
    ref, cond = list(range(1, 7)), list(range(7, 13))
    res = st.rank_sum_samples(ref, cond, exact_limit=10, B=999, seed=3)
    assert res['exact'] is False and res['n_draws'] == 999 and res['seed'] == 3 and res['n_assignments'] is None
    assert res['p'] >= 2 / 1000 - 1e-12 and res['p_floor'] == pytest.approx(2 / 1000)
    assert st.rank_sum_samples(ref, cond, exact_limit=10, B=999, seed=3)['p'] == res['p']          # same seed, same p


@pytest.mark.parametrize('ref, cond', [([1, 2], [3, 4, 5]), ([1, 2, 3], [4, 5]), ([1], [2, 3, 4])])
def test_the_rank_sum_over_samples_has_no_p_at_two_or_fewer_on_a_side(ref, cond):
    with pytest.raises(st.TooSmallForTest):
        st.rank_sum_samples(ref, cond)


def test_van_elteren_two_strata_all_separated_is_two_over_thirty_six():
    # two strata of 2 vs 2: 6 x 6 = 36 within-stratum assignments; every condition value is above its reference values in
    # both, a unique extreme (T = 7/5 + 7/5): p = 2/36 = the floor. Unstratified the same values are not separated (the
    # strata differ in level) and give 0.34: the strata are what makes the comparison.
    groups = {'A': ([1, 2], [3, 4]), 'B': ([5, 6], [7, 8])}
    res = st.van_elteren(groups)
    assert res['p'] == pytest.approx(2 / 36) and res['p_floor'] == pytest.approx(2 / 36) and res['n_assignments'] == 36
    assert res['statistic'] == pytest.approx(14 / 5) and res['unit'] == 'replicates'
    assert res['n'] == {'reference': 4, 'condition': 4} and res['strata_dropped'] == []
    assert st.rank_sum_samples([1, 2, 5, 6], [3, 4, 7, 8])['p'] == pytest.approx(0.342857, abs=1e-6)


def test_van_elteren_by_hand_with_one_mixed_stratum():
    # A: reference {1,2}, condition {3,4}: W_A = 3 + 4 = 7. B: reference {5,8}, condition {6,7}: ranks 2 and 3, W_B = 5.
    # W of a 2-subset of 1..4 is 3,4,5,5,6,7: counts 1,1,2,1,1. T = (W_A + W_B)/5 = 12/5. Pairs with W_A + W_B >= 12: 8 of 36;
    # <= 12: 33 of 36. p = 2 * 8/36 = 16/36.
    res = st.van_elteren({'A': ([1, 2], [3, 4]), 'B': ([5, 8], [6, 7])})
    assert res['statistic'] == pytest.approx(12 / 5) and res['p'] == pytest.approx(16 / 36)


def test_van_elteren_equals_a_brute_force_enumeration_inside_the_strata():
    rng = np.random.default_rng(5)
    groups = {'a': (rng.normal(size=4).round(1), rng.normal(1, size=3).round(1)),
              'b': (rng.normal(size=3).round(1), rng.normal(1, size=4).round(1))}
    res = st.van_elteren(groups)
    parts = []
    for ref, cond in groups.values():
        pool = sp.rankdata(np.concatenate([ref, cond]))
        parts.append((1 / (pool.size + 1), [pool[list(c)].sum() for c in itertools.combinations(range(pool.size), len(cond))]))
    sums = [sum(w * x for (w, _), x in zip(parts, combo)) for combo in itertools.product(*[v for _, v in parts])]
    obs = sum(w * sp.rankdata(np.concatenate(g))[len(g[0]):].sum() for (w, _), g in zip(parts, groups.values()))
    ge = sum(s >= obs - 1e-9 for s in sums) / len(sums)
    le = sum(s <= obs + 1e-9 for s in sums) / len(sums)
    assert res['p'] == pytest.approx(min(1.0, 2 * min(ge, le))) and res['n_assignments'] == len(sums)


def test_van_elteren_effect_is_the_weighted_mean_of_the_strata_shifts_and_leaves_one_sided_strata_out():
    res = st.van_elteren({'A': ([1, 2, 3], [4, 5, 6]), 'B': ([10, 11, 12], [11, 12, 13]), 'C': ([], [9, 9]), 'D': ([5], [])})
    rows = {r['stratum']: r for r in res['strata']}
    assert set(rows) == {'A', 'B'} and sorted(res['strata_dropped']) == ['C', 'D']
    assert rows['A']['effect'] == 3.0 and rows['B']['effect'] == 1.0
    assert res['effect'] == pytest.approx((rows['A']['weight'] * 3 + rows['B']['weight'] * 1) / (rows['A']['weight'] + rows['B']['weight']))
    assert res['ci_low'] is None and res['ci_high'] is None


def test_van_elteren_has_no_p_at_two_or_fewer_on_a_side_over_the_strata_together_and_draws_when_large():
    with pytest.raises(st.TooSmallForTest):
        st.van_elteren({'A': ([1, 2], [3, 4])})
    res = st.van_elteren({'A': ([1, 2, 3, 4], [5, 6, 7]), 'B': ([1, 3, 5], [2, 4, 6, 8])}, exact_limit=100, B=499, seed=2)
    assert res['exact'] is False and res['n_draws'] == 499 and res['p'] >= 2 / 500 - 1e-12


def test_a_permutation_within_strata_by_hand():
    # the same two strata: the condition sum is largest (3+4+7+8 = 22) in one of 36 within-stratum assignments: p = 2/36,
    # where the unstratified test (70 assignments, the two strata at different levels) gives 24/70
    ref, cond = [1, 2, 5, 6], [3, 4, 7, 8]
    strata = (['A', 'A', 'B', 'B'], ['A', 'A', 'B', 'B'])
    res = st.replicate_permutation(ref, cond, strata=strata)
    assert res['p'] == pytest.approx(2 / 36) and res['n_assignments'] == 36 and res['p_floor'] == pytest.approx(2 / 36)
    assert st.replicate_permutation(ref, cond)['p'] == pytest.approx(24 / 70)
    assert res['effect'] == pytest.approx(2.0) and {r['stratum'] for r in res['strata']} == {'A', 'B'}


def test_a_stratified_permutation_equals_a_brute_force_enumeration_inside_the_strata():
    ref, cond = [1.0, 2.5, 4.0, 3.0, 0.5], [2.0, 5.5, 4.5, 6.0]
    strata = (['a', 'a', 'a', 'b', 'b'], ['a', 'b', 'b', 'b'])
    res = st.replicate_permutation(ref, cond, strata=strata)
    stats_ = []
    groups = {'a': (ref[:3], [cond[0]]), 'b': (ref[3:], cond[1:])}
    pools = [(np.array(r + c), len(c)) for r, c in ((list(r), list(c)) for r, c in groups.values())]
    for combo in itertools.product(*[list(itertools.combinations(range(p.size), k)) for p, k in pools]):
        stats_.append(sum(p[list(idx)].sum() for (p, _), idx in zip(pools, combo)))
    obs = sum(cond)
    ge = sum(s >= obs - 1e-9 for s in stats_) / len(stats_)
    le = sum(s <= obs + 1e-9 for s in stats_) / len(stats_)
    assert res['p'] == pytest.approx(min(1.0, 2 * min(ge, le))) and res['n_assignments'] == len(stats_)


def test_a_stratified_permutation_with_one_stratum_is_the_plain_permutation_and_leaves_out_one_sided_strata():
    ref, cond = [1.0, 2.0, 3.5, 4.0], [3.0, 5.0, 6.5]
    plain = st.replicate_permutation(ref, cond)
    one = st.replicate_permutation(ref, cond, strata=(['x'] * 4, ['x'] * 3))
    for key in ('p', 'p_floor', 'effect', 'ci_low', 'ci_high', 'ci_level', 'n_assignments'):
        assert one[key] == pytest.approx(plain[key])
    extra = st.replicate_permutation(ref + [9.0], cond + [1.0, 1.0], strata=(['x'] * 4 + ['y'], ['x'] * 3 + ['z', 'z']))
    assert sorted(extra['strata_dropped']) == ['y', 'z'] and extra['p'] == pytest.approx(plain['p'])
    assert st.replicate_permutation(ref, cond, strata=(['x', 'x', 'x', 'x'], ['x', 'x', 'x']))['n'] == plain['n']


def test_a_stratified_permutation_refuses_what_it_cannot_do():
    with pytest.raises(st.TooSmallForTest):
        st.replicate_permutation([1, 2, 3], [4, 5], strata=(['a'] * 3, ['a'] * 2))
    with pytest.raises(ValueError):
        st.replicate_permutation([1, 2, 3], [4, 5, 6], effect_kind='log2_ratio', strata=(['a'] * 3, ['a'] * 3))
    with pytest.raises(ValueError):
        st.replicate_permutation([1, 2, 3], [4, 5, 6], strata=(['a'] * 2, ['a'] * 3))                 # a label short
    with pytest.raises(ValueError):
        st.replicate_permutation([1, 2, 3], [4, 5, 6], strata=(['a'] * 3, ['b'] * 3))                 # no stratum on both sides


def test_a_stratified_permutation_draws_above_the_exact_limit_with_a_seed():
    ref, cond = list(range(1, 7)), list(range(5, 11))
    strata = (['a', 'a', 'a', 'b', 'b', 'b'], ['a', 'a', 'a', 'b', 'b', 'b'])
    res = st.replicate_permutation(ref, cond, strata=strata, exact_limit=10, B=499, seed=4)
    assert res['exact'] is False and res['n_draws'] == 499 and res['p'] >= 2 / 500 - 1e-12
    assert st.replicate_permutation(ref, cond, strata=strata, exact_limit=10, B=499, seed=4)['p'] == res['p']


# ------------------------------------------------------------------------------------------------ the import check


@pytest.mark.parametrize('name', ['_stats.py', '_spatial_null.py'])
def test_the_statistics_files_import_only_the_standard_library_numpy_and_scipy(name):
    """The same rule as `rules/` (no engine import, so the file can move to a genomics set unchanged), with numpy and scipy
    allowed: the statistics code is plain Python plus those two."""
    tree = ast.parse((REPO / 'sets/core/operators' / name).read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split('.')[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f'{name}: a relative import'
            imported.add((node.module or '').split('.')[0])
    allowed = set(sys.stdlib_module_names) | {'numpy', 'scipy'}
    assert imported <= allowed, f'{name} imports {sorted(imported - allowed)}'
    assert not {'hicagent', 'assets'} & imported
