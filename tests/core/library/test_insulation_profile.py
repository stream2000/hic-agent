"""insulation_profile (mean insulation-score profile around a position set) and insulation_track_correlation against
brute-force numpy on tiny tracks: the bin of a position, offsets off the chromosome, the common-support mean, the
control level, refusals."""
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module

BIN = 100
REFERENCES = {'asmA': {'chromsizes_lengths': {'c1': 800, 'c2': 400}}}
W = 300


def track(tmp_path, name, scores, condition):
    """A track of two chromosomes, c1 (8 bins) and c2 (4 bins); scores is the 12 values in order."""
    rows = [('c1', i * BIN, (i + 1) * BIN) for i in range(8)] + [('c2', i * BIN, (i + 1) * BIN) for i in range(4)]
    frame = pd.DataFrame(rows, columns=['chrom', 'start', 'end'])
    frame[f'log2_insulation_score_{W}'] = np.asarray(scores, float)
    path = tmp_path / f'{name}.parquet'
    frame.to_parquet(path)
    return StepInput(f'ins-{name}', 'insulation_track', path, None,
                     {'sample': name, 'condition': condition, 'replicate': 1, 'reference': {'assembly': 'asmA'}})


def positions(tmp_path, rows):
    path = tmp_path / 'positions.parquet'
    pd.DataFrame(rows, columns=['chrom', 'start', 'end']).to_parquet(path)
    return StepInput('bnd-1', 'boundary_set', path, None, {'derivation': {}})


def profile(tmp_path, tracks, pos, flank=200, reference='Ctl'):
    ctx = StepContext(tmp_path / 'staging', tmp_path, 1, REFERENCES, 'test')
    out = operator_module('insulation_profile').run(
        ctx, {'tracks': tracks, 'positions': [pos]},
        {'window': W, 'profile_flank': flank, 'positions_name': 'boundaries', 'reference_condition': reference})
    return pd.read_parquet(out.files['profile'])


def test_profile_is_the_mean_at_each_offset_over_positions_finite_in_every_sample(tmp_path):
    a = np.arange(12, dtype=float)
    b = a * 2 + 1
    b[3] = np.nan                                   # a bad bin in B only
    ta, tb = track(tmp_path, 'A', a, 'Ctl'), track(tmp_path, 'B', b, 'Trt')
    # positions: the bins 2 and 5 of c1 (midpoints 250 and 550), the first bin of c2, one off the tracks (c9)
    pos = positions(tmp_path, [('c1', 200, 300), ('c1', 500, 600), ('c2', 0, 100), ('c9', 0, 100)])
    got = profile(tmp_path, [ta, tb], pos)
    assert sorted(got.offset_bins.unique()) == [-2, -1, 0, 1, 2]
    length = {'c1': 8, 'c2': 4}
    row = lambda chrom, i: i if chrom == 'c1' else 8 + i       # row of bin i of a chromosome in the 12-value track
    bins = [('c1', 2), ('c1', 5), ('c2', 0)]                    # the positions' bins (the c9 position is off the tracks)
    for sample, score in (('A', a), ('B', b)):
        part = got[got['sample'].eq(sample)].set_index('offset_bins')
        for offset in range(-2, 3):
            rows = [row(c, i + offset) for c, i in bins if 0 <= i + offset < length[c]]
            both = [score[r] for r in rows if np.isfinite(a[r]) and np.isfinite(b[r])]
            own = [score[r] for r in rows if np.isfinite(score[r])]
            assert part.loc[offset, 'n_positions'] == len(both)
            assert part.loc[offset, 'n_own'] == len(own)
            assert part.loc[offset, 'mean_log2_insulation'] == pytest.approx(np.mean(both))
            assert part.loc[offset, 'mean_own'] == pytest.approx(np.mean(own))
    # bin 3 of c1 is bad in B: the position at bin 2 loses offset +1, the one at bin 5 loses offset -2, for both samples
    assert got[(got['sample'].eq('A')) & (got.offset_bins.eq(1))].n_positions.item() == 2


def test_control_level_and_difference(tmp_path):
    scores = {'C1': np.arange(12.), 'C2': np.arange(12.) + 2, 'T': np.arange(12.) + 10}
    tracks = [track(tmp_path, n, s, 'Ctl' if n.startswith('C') else 'Trt') for n, s in scores.items()]
    got = profile(tmp_path, tracks, positions(tmp_path, [('c1', 300, 400)]), flank=100)
    t = got[got['sample'].eq('T')].set_index('offset_bins')
    # control mean of C1 and C2 at offset 0 (bin 3): (3 + 5) / 2 = 4; T is 13
    assert t.loc[0, 'control_mean'] == pytest.approx(4.0)
    assert t.loc[0, 'difference'] == pytest.approx(9.0)


def test_profile_at_zero_agrees_with_scores_measured_at_common_boundaries(tmp_path):
    a = np.arange(12, dtype=float)
    b = 2 * a + 1
    b[5] = np.nan
    tracks = [track(tmp_path, 'A', a, 'Ctl'), track(tmp_path, 'B', b, 'Trt')]
    boundaries = positions(tmp_path, [('c1', 200, 300), ('c1', 500, 600), ('c2', 100, 200)])
    got = profile(tmp_path, tracks, boundaries)
    zero = got[got.offset_bins.eq(0)].set_index('sample')

    ctx = StepContext(tmp_path / 'staging', tmp_path, 1, REFERENCES, 'test')
    measure = operator_module('measure_boundaries')
    scores = []
    for obj in tracks:
        out = measure.run(ctx, {'track': [obj], 'boundaries': [boundaries]},
                          {'window': W, 'support_fraction': None})
        scores.append(pd.read_parquet(out.files['values']))
    by_position = (pd.concat(scores).pivot(index=['chrom', 'start', 'end'], columns='sample', values='is')
                   .dropna())
    assert len(by_position) == 2
    for sample, mean in by_position.mean().items():
        assert zero.loc[sample, 'n_positions'] == len(by_position)
        assert zero.loc[sample, 'mean_log2_insulation'] == pytest.approx(mean)


def test_a_position_set_off_the_tracks_is_refused_and_a_flank_off_the_bin_grid_too(tmp_path):
    ta = track(tmp_path, 'A', np.arange(12.), 'Ctl')
    with pytest.raises(ValueError, match='no common name'):
        profile(tmp_path, [ta], positions(tmp_path, [('c9', 0, 100)]))
    with pytest.raises(ValueError, match='multiple of the bin size'):
        profile(tmp_path, [ta], positions(tmp_path, [('c1', 0, 100)]), flank=150)


def test_track_correlation_is_pearson_over_bins_finite_in_both(tmp_path):
    rng = np.random.default_rng(1)
    x, y, z = rng.normal(size=12), rng.normal(size=12), rng.normal(size=12)
    y[[0, 7]] = np.nan
    tracks = [track(tmp_path, 'A', x, 'Ctl'), track(tmp_path, 'B', y, 'Ctl'), track(tmp_path, 'C', z, 'Trt')]
    ctx = StepContext(tmp_path / 'staging', tmp_path, 1, REFERENCES, 'test')
    out = operator_module('insulation_track_correlation').run(ctx, {'tracks': tracks}, {'window': W})
    got = pd.read_parquet(out.files['correlation']).set_index(['sample_a', 'sample_b'])
    ok = np.isfinite(y)
    assert got.loc[('A', 'B'), 'r'] == pytest.approx(np.corrcoef(x[ok], y[ok])[0, 1])
    assert got.loc[('A', 'B'), 'n_bins'] == 10
    assert got.loc[('A', 'B'), 'pair'] == 'within_condition'
    assert got.loc[('B', 'C'), 'pair'] == 'across_conditions'
    assert len(got) == 3
