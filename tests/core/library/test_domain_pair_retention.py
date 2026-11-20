"""domain_pair_retention (core-set D, G10) against a brute-force reading of bedtools intersect -f F [-r] -u on a tiny
set of domains: the reciprocal rule (the primary number), the A-only rule, the best-Jaccard rule, a sample with no
domain, pairs in both directions, refusal of a fraction outside (0, 1]."""
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module

common = operator_module('_common')
SETS = {   # sample -> (chrom, start, end); one domain is split in two, one is nested, one is only in A, one chromosome only in A
    # The chrPrecision overlap fraction is 0.89999999, which bedtools evaluates as 0.9 in float32.
    'A': [('c1', 0, 100), ('c1', 100, 300), ('c1', 300, 400), ('c1', 500, 600), ('c2', 0, 50),
          ('chrPrecision', 0, 100_000_000)],
    'B': [('c1', 0, 100), ('c1', 100, 200), ('c1', 200, 300), ('c1', 305, 400), ('c1', 450, 650),
          ('chrPrecision', 10_000_001, 110_000_001)],
    'C': [],
}


def brute(own, other, f):
    """Per domain of own: (reciprocal, a_fraction, jaccard) kept, from the definitions."""
    out = []
    for c, s, e in own:
        flags = [False, False, False]
        for c2, s2, e2 in other:
            ov = min(e, e2) - max(s, s2)
            if c != c2 or ov <= 0:
                continue
            fa, fb = np.float32(ov) / np.float32(e - s), np.float32(ov) / np.float32(e2 - s2)
            flags[0] |= bool(fa >= np.float32(f) and fb >= np.float32(f))
            flags[1] |= bool(fa >= np.float32(f))
            flags[2] |= ov / (e - s + e2 - s2 - ov) >= f
        out.append(flags)
    return np.array(out, bool).reshape(-1, 3)


def run(tmp_path, sets=SETS, **params):
    ctx = StepContext(tmp_path / 'out', tmp_path, 1, {}, 'test')
    ctx.staging.mkdir(parents=True, exist_ok=True)
    objs = [StepInput(f'd{name}', 'domain_set',
                      common.write_table(ctx, f'{name}.parquet', pd.DataFrame(rows, columns=['chrom', 'start', 'end'])),
                      None, {'sample': name, 'condition': 'cond' + name}) for name, rows in sets.items()]
    out = operator_module('domain_pair_retention').run(
        ctx, {'calls': objs}, {**dict(overlap_fraction=0.9, window=1, depth_seed=None, result_key='t'), **params})
    return common.read_table(out.files['pairs'])[0], common.read_table(out.files['status'])[0]


@pytest.mark.parametrize('f', [0.9, 0.8, 0.5, 1.0])
def test_kept_domains_equal_the_definitions(tmp_path, f):
    pairs, status = run(tmp_path, overlap_fraction=f)
    for a in 'AB':
        b = 'B' if a == 'A' else 'A'
        row = pairs[(pairs.sample_a == a) & (pairs.sample_b == b)].iloc[0]
        want = brute(SETS[a], SETS[b], f)
        kept = status[(status.sample_a == a) & (status.sample_b == b)].sort_values('domain_index')
        assert list(kept.retained) == list(want[:, 0])
        assert (row.n_retained_in_b, row.n_a_fraction, row.n_jaccard) == tuple(want.sum(axis=0))
        assert row.frac_retained_in_b == want[:, 0].mean()


def test_empty_sample_and_directions(tmp_path):
    pairs, _ = run(tmp_path)
    assert len(pairs) == 6                                  # every ordered pair of three samples
    empty_a = pairs[pairs.sample_a == 'C']
    assert empty_a.frac_retained_in_b.isna().all() and empty_a.not_evaluable.str.contains('0 domains').all()
    empty_b = pairs[(pairs.sample_a == 'A') & (pairs.sample_b == 'C')].iloc[0]
    assert empty_b.n_retained_in_b == 0 and empty_b.frac_retained_in_b == 0     # a real zero, not a missing value


def test_fraction_out_of_range_is_refused(tmp_path):
    with pytest.raises(ValueError, match='overlap_fraction'):
        run(tmp_path, overlap_fraction=0)


def test_a_kept_domain_names_a_partner_that_keeps_it(tmp_path):
    """At f = 0.5 the largest-Jaccard partner (0-49, Jaccard 0.49, 49 % of A) does not keep A's 0-100; 50-150 does
    (50 % of each, Jaccard 1/3). The best partner of a kept domain is the one that keeps it."""
    pairs, status = run(tmp_path, sets={'A': [('c1', 0, 100)], 'B': [('c1', 0, 49), ('c1', 50, 150)]}, overlap_fraction=0.5)
    row = status[(status.sample_a == 'A')].iloc[0]
    assert row.retained and (row.best_start_b, row.best_end_b) == (50, 150)
    assert row.best_overlap_a >= 0.5 and row.best_overlap_b >= 0.5
    back = status[(status.sample_a == 'B')].sort_values('domain_index')
    assert list(back.retained) == [False, True] and back.iloc[0].best_start_b == 0   # not kept: largest Jaccard overall
