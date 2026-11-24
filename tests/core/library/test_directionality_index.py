"""directionality_index (Dixon 2012 DI of each bin) and directionality_index_profile against brute-force numpy on tiny
maps: the window sums from the pixel table, the chromosome ends, a bin with an empty side, A == B, the balanced route
with a masked bin, the common-support profile, the standard score and the control level, refusals. Synthetic data only."""
import cooler
import numpy as np
import pandas as pd
import pytest

from hicagent import open_workspace
from hicagent.schema import StepContext, StepInput, sha256_file
from tests.helpers.library import operator_module

BIN = 10
REFERENCES = {'asmA': {'chromsizes_lengths': {'c1': 120, 'c2': 70}}}
LENGTHS = {'c1': 12, 'c2': 7}


def brute(M, d):
    """Dixon's DI of every bin from a dense symmetric matrix (the module text of directionality_index)."""
    n = M.shape[0]
    out = np.full(n, np.nan)
    for i in range(n):
        if i - d < 0 or i + d >= n:
            continue
        a, b = M[i, i - d:i].sum(), M[i, i + 1:i + d + 1].sum()
        e = (a + b) / 2
        if not np.isfinite(a + b) or e == 0:
            continue
        out[i] = 0.0 if a == b else np.sign(b - a) * ((a - e) ** 2 / e + (b - e) ** 2 / e)
    return out


def make_cooler(tmp_path, seed=3, weights=None):
    rng = np.random.default_rng(seed)
    bins = pd.DataFrame({'chrom': ['c1'] * 12 + ['c2'] * 7, 'start': list(range(0, 120, BIN)) + list(range(0, 70, BIN)),
                         'end': list(range(BIN, 130, BIN)) + list(range(BIN, 80, BIN))})
    if weights is not None:
        bins['weight'] = weights
    n = len(bins)
    full = rng.integers(0, 40, (n, n)).astype(float)
    full = np.triu(full) + np.triu(full, 1).T
    full[11, :] = 0                                   # bin 11 of c1 has no contacts
    full[:, 11] = 0
    chrom = bins.chrom.to_numpy()
    full[chrom[:, None] != chrom[None, :]] = 0        # cis only
    full[5, 2], full[2, 5] = 3, 3                     # bins 2 and 5: A == B can be made below
    i, j = np.triu_indices(n)
    keep = full[i, j] > 0
    path = tmp_path / 'map.cool'
    cooler.create_cooler(str(path), bins, pd.DataFrame({'bin1_id': i[keep], 'bin2_id': j[keep], 'count': full[i, j][keep].astype(int)}))
    return path, full


def matrix_input(path):
    return StepInput('mat-1', 'matrix', path, None, {'sample': 'S1', 'condition': 'Ctl', 'replicate': 1,
                                                     'reference': {'assembly': 'asmA'}, 'binning': {'bin_size': BIN}})


def run(tmp_path, path, **params):
    ctx = StepContext(tmp_path / 'staging', tmp_path, 1, REFERENCES, 'test')
    base = {'di_window': 30, 'weight': 'NONE', 'chroms': []}
    out = operator_module('directionality_index').run(ctx, {'matrix': [matrix_input(path)]}, dict(base, **params))
    return pd.read_parquet(out.files['track'])


def test_raw_di_equals_the_dense_formula_on_every_chromosome_with_ends_and_empty_bins(tmp_path):
    path, full = make_cooler(tmp_path)
    got = run(tmp_path, path)
    expected = np.concatenate([brute(full[:12, :12], 3), brute(full[12:, 12:], 3)])
    assert len(got) == 19 and got.chrom.tolist() == ['c1'] * 12 + ['c2'] * 7
    np.testing.assert_allclose(got.di.to_numpy(), expected, rtol=1e-12, equal_nan=True)
    # no value within one window (3 bins) of an end; c2 (7 bins) has only its middle bin
    assert got.di.iloc[:3].isna().all() and got.di.iloc[9:12].isna().all()
    assert got.di.iloc[12:].notna().sum() <= 1 and got.di.iloc[15] == pytest.approx(expected[15], nan_ok=True)
    # upstream and downstream are the window sums A and B
    assert got.upstream.iloc[5] == full[5, 2:5].sum() and got.downstream.iloc[5] == full[5, 6:9].sum()


def test_cut_window_keeps_the_available_flanks_at_both_ends(tmp_path):
    bins = pd.DataFrame({'chrom': ['c1'] * 6, 'start': np.arange(6) * BIN, 'end': np.arange(1, 7) * BIN})
    pixels = pd.DataFrame([(0, 1, 2), (0, 2, 4), (1, 2, 2), (2, 3, 3), (3, 5, 5)],
                          columns=['bin1_id', 'bin2_id', 'count'])
    path = tmp_path / 'ends.cool'
    cooler.create_cooler(str(path), bins, pixels)

    full = run(tmp_path, path, di_window=20, ends='none')
    cut = run(tmp_path, path, di_window=20, ends='cut_window')
    np.testing.assert_allclose(full.di, [np.nan, np.nan, -1, 0.5, np.nan, np.nan])
    np.testing.assert_allclose(cut.di, [6, 0, -1, 0.5, np.nan, -5])
    np.testing.assert_array_equal(cut.upstream, [0, 2, 6, 3, 0, 5])
    np.testing.assert_array_equal(cut.downstream, [6, 2, 3, 5, 0, 0])


def test_both_di_fragments_hand_the_end_rule_to_the_operator():
    # read, not composed (a compose costs about a minute): the DI step takes ends, and the family, which includes it
    # and hands parameters on by name, declares it too
    import yaml
    from tests.helpers.library import SET
    read = lambda name: yaml.safe_load((SET / f'fragments/{name}/fragment.yaml').read_text())
    di, family = read('directionality-index'), read('directionality-family')
    (step,) = [step for step in di['steps'] if step.get('operator') == 'directionality_index']
    assert step['params']['ends'] == '$ends' and di['parameters']['ends']['default'] == 'none'
    assert family['parameters']['ends'] == di['parameters']['ends']
    assert any(step.get('include') == 'directionality-index' for step in family['steps'])


def test_a_bin_with_an_empty_side_keeps_its_value_and_equal_sides_give_zero(tmp_path):
    path, full = make_cooler(tmp_path)
    full2 = full.copy()
    full2[6, 3:6] = 0                                  # bin 6: upstream empty, downstream not
    full2[3:6, 6] = 0
    # rebuild the cooler from the changed matrix
    bins = cooler.Cooler(str(path)).bins()[:][['chrom', 'start', 'end']]
    i, j = np.triu_indices(len(bins))
    keep = full2[i, j] > 0
    changed = tmp_path / 'changed.cool'
    cooler.create_cooler(str(changed), bins, pd.DataFrame({'bin1_id': i[keep], 'bin2_id': j[keep], 'count': full2[i, j][keep].astype(int)}))
    got = run(tmp_path, changed)
    a, b = got.upstream.iloc[6], got.downstream.iloc[6]
    assert a == 0 and b > 0
    assert got.di.iloc[6] == pytest.approx(b)          # E = b / 2: (b/2)^2/(b/2) * 2 = b, sign +
    equal = brute(np.array([[0, 2, 0], [2, 0, 2], [0, 2, 0.]]), 1)
    assert equal[1] == 0.0                              # A == B > 0 gives 0, as the module states


def test_balanced_route_leaves_masked_bins_out_and_their_di_empty(tmp_path):
    weights = np.ones(19)
    weights[7] = np.nan                                # bin 7 of c1 is masked
    weights[4] = 0.5
    path, full = make_cooler(tmp_path, weights=weights)
    got = run(tmp_path, path, weight='weight')
    w = np.nan_to_num(weights, nan=0.0)
    balanced = full * w[:, None] * w[None, :]
    expected = np.concatenate([brute(balanced[:12, :12], 3), brute(balanced[12:, 12:], 3)])
    expected[7] = np.nan
    np.testing.assert_allclose(got.di.to_numpy(), expected, rtol=1e-10, equal_nan=True)
    assert np.isnan(got.di.iloc[7])


def test_refusals(tmp_path):
    path, _ = make_cooler(tmp_path)
    with pytest.raises(ValueError, match='multiple of the bin size'):
        run(tmp_path, path, di_window=25)
    with pytest.raises(ValueError, match='no balancing column'):
        run(tmp_path, path, weight='weight')
    with pytest.raises(ValueError, match='not in the matrix'):
        run(tmp_path, path, chroms=['c9'])


def track(tmp_path, name, values, condition):
    rows = [('c1', i * BIN, (i + 1) * BIN) for i in range(12)] + [('c2', i * BIN, (i + 1) * BIN) for i in range(7)]
    frame = pd.DataFrame(rows, columns=['chrom', 'start', 'end'])
    frame['di'] = np.asarray(values, float)
    path = tmp_path / f'{name}.parquet'
    frame.to_parquet(path)
    return StepInput(f'di-{name}', 'di_track', path, None, {'sample': name, 'condition': condition, 'replicate': 1,
                                                          'window': 30, 'reference': {'assembly': 'asmA'}})


def test_profile_is_the_common_support_mean_with_absolute_and_standard_score_and_control_level(tmp_path):
    a = np.arange(19, dtype=float) - 9
    b = 3 * a + 2
    b[5] = np.nan                                      # a missing DI in B only
    c = a + 100
    ta, tb, tc = track(tmp_path, 'A', a, 'Ctl'), track(tmp_path, 'B', b, 'Ctl'), track(tmp_path, 'C', c, 'Trt')
    pos_path = tmp_path / 'positions.parquet'
    pd.DataFrame([('c1', 40, 50), ('c1', 80, 90), ('c2', 0, 10)], columns=['chrom', 'start', 'end']).to_parquet(pos_path)
    ctx = StepContext(tmp_path / 'staging', tmp_path, 1, REFERENCES, 'test')
    out = operator_module('directionality_index_profile').run(
        ctx, {'tracks': [ta, tb, tc], 'positions': [StepInput('bnd-1', 'boundary_set', pos_path, None, {})]},
        {'profile_flank': 20, 'border_range': 20, 'positions_name': 'sites', 'reference_condition': 'Ctl'})
    got = pd.read_parquet(out.files['profile'])
    assert sorted(got.offset_bins.unique()) == [-2, -1, 0, 1, 2]
    bins = [4, 8, 12]                                  # row of the positions' bins in the 19-row track
    chrom_end = {4: (0, 12), 8: (0, 12), 12: (12, 19)}
    vals = {'A': a, 'B': b, 'C': c}
    mu_sd = {s: (np.nanmean(v), np.nanstd(v)) for s, v in vals.items()}
    for sample, v in vals.items():
        part = got[got['sample'].eq(sample)].set_index('offset_bins')
        for off in range(-2, 3):
            rows = [r + off for r in bins if chrom_end[r][0] <= r + off < chrom_end[r][1]]
            joint = [r for r in rows if all(np.isfinite(vals[s][r]) for s in vals)]
            own = [r for r in rows if np.isfinite(v[r])]
            assert part.loc[off, 'n_positions'] == len(joint) and part.loc[off, 'n_own'] == len(own)
            if joint:
                assert part.loc[off, 'mean_di'] == pytest.approx(np.mean(v[joint]))
                assert part.loc[off, 'mean_abs_di'] == pytest.approx(np.mean(np.abs(v[joint])))
                mu, sd = mu_sd[sample]
                assert part.loc[off, 'mean_z'] == pytest.approx(np.mean((v[joint] - mu) / sd))
    t = got[got['sample'].eq('C')].set_index('offset_bins')
    control = np.mean([got[got['sample'].eq(s)].set_index('offset_bins').loc[0, 'mean_di'] for s in 'AB'])
    assert t.loc[0, 'control_mean'] == pytest.approx(control)
    assert t.loc[0, 'difference'] == pytest.approx(t.loc[0, 'mean_di'] - control)
    zc = np.mean([got[got['sample'].eq(s)].set_index('offset_bins').loc[0, 'mean_z'] for s in 'AB'])
    assert t.loc[0, 'difference_z'] == pytest.approx(t.loc[0, 'mean_z'] - zc)
    # the readout beside the positions: the mean of mean_abs_di over 1 <= |offset| <= border_range, the position bin left out
    for sample in vals:
        part = got[got['sample'].eq(sample)].set_index('offset_bins')
        beside = part.loc[[-2, -1, 1, 2], 'mean_abs_di']
        assert (part.border_abs_di == part.border_abs_di.iloc[0]).all()
        assert part.border_abs_di.iloc[0] == pytest.approx(beside[np.isfinite(beside)].mean())
    narrow = operator_module('directionality_index_profile').run(
        ctx, {'tracks': [ta, tb, tc], 'positions': [StepInput('bnd-1', 'boundary_set', pos_path, None, {})]},
        {'profile_flank': 20, 'border_range': 10, 'positions_name': 'sites2', 'reference_condition': 'Ctl'})
    part = pd.read_parquet(narrow.files['profile']).query("`sample` == 'A'").set_index('offset_bins')
    assert part.border_abs_di.iloc[0] == pytest.approx(part.loc[[-1, 1], 'mean_abs_di'].mean())
    for bad in (15, 0, 30):                            # not a multiple of the bin size, below one bin, beyond the flank
        with pytest.raises(ValueError, match='border_range'):
            operator_module('directionality_index_profile').run(
                ctx, {'tracks': [ta, tb, tc], 'positions': [StepInput('bnd-1', 'boundary_set', pos_path, None, {})]},
                {'profile_flank': 20, 'border_range': bad, 'positions_name': 'sites3', 'reference_condition': 'Ctl'})


def test_engine_refuses_a_profile_with_mixed_di_tracks(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ws = open_workspace('toy', root=tmp_path / 'ws')

    def register(kind, object_id, frame, **facts):
        path = tmp_path / f'{object_id}.parquet'
        frame.to_parquet(path)
        stat = path.stat()
        external = dict(path=str(path), size=stat.st_size, mtime_ns=stat.st_mtime_ns)
        ws.store.register(dict(format=1, object_id=object_id, type=kind,
                               content={'hash': sha256_file(path), 'external': external, 'files': []},
                               facts={key: {'value': val, 'source': 'data'} for key, val in facts.items()},
                               unknown={}, provenance={'kind': 'import'}, label={'origin': 'no_query', 'checks': None}))
        return object_id

    bins = pd.DataFrame({'chrom': 'chrA', 'start': np.arange(10) * BIN, 'end': np.arange(1, 11) * BIN,
                         'di': np.arange(10, dtype=float)})
    shared = dict(window=30, weight='NONE', binning={'bin_size': BIN}, reference={'assembly': 'synth1'})
    a = register('di_track', 'di-a', bins, sample='C1', condition='Control', **shared)
    positions = register('peak_set', 'peaks-a', bins.loc[[4], ['chrom', 'start', 'end']])
    flow = tmp_path / 'flow.yaml'
    flow.write_text("""
format: 1
kind: query
name: mixed-di-profile
inputs:
  tracks: {type: di_track}
  positions: {type: peak_set}
steps:
- id: profile
  operator: directionality_index_profile
  in: {tracks: tracks, positions: positions}
  params: {reference_condition: Control, profile_flank: 20, border_range: 20}
outputs:
  profile: {type: metric_table, from: profile.profile}
""")
    for changed, value, check in (
        ('window', 40, 'di_track_consistent'),
        ('weight', 'weight', 'di_track_consistent'),
        ('binning', {'bin_size': 20}, 'bins_consistent'),
    ):
        b = register('di_track', f'di-{changed}', bins, sample='T1', condition='Treatment', **(shared | {changed: value}))
        receipt = ws.run(flow=flow, provide={'tracks': [a, b], 'positions': [positions]}, wait=None)
        assert receipt['status'] == 'needs_input', receipt
        assert not receipt.get('steps')
        assert any(row['check'] == check and row['result'] == 'mismatch' for row in receipt['checks'])


def test_boundary_di_correlation_uses_aligned_offsets_and_independent_random_bins():
    from scipy.stats import spearmanr

    profile = operator_module('directionality_index_profile')
    rng = np.random.default_rng(17)
    a, b = rng.integers(0, 10, size=(2, 50)).astype(float)
    start = np.arange(len(a)) * BIN
    tracks = {name: pd.DataFrame({'chrom': 'c1', 'start': start, 'end': start + BIN, 'di': values})
              for name, values in [('A', a), ('B', b)]}
    sites = pd.DataFrame({'chrom': ['c1', 'c1'], 'start': [190, 20], 'end': [200, 30]})
    mid = sites.assign(mid=(sites.start + sites.end) // 2)
    observed, null = profile.boundary_correlations(tracks, sites, mid, {'A': 'C', 'B': 'T'}, draws=12, seed=9)
    rng = np.random.default_rng(9)
    expected_null = np.array([spearmanr(rng.choice(a, 20, replace=False),
                                       rng.choice(b, 20, replace=False)).statistic for _ in range(12)])
    expected = spearmanr(a[9:30], b[9:30]).statistic
    np.testing.assert_allclose(null.spearman, expected_null, atol=1e-15)
    assert observed.iloc[0].spearman == pytest.approx(expected)
    assert observed.iloc[0].empirical_p == (expected_null >= expected).mean()
    assert np.isnan(observed.iloc[1].spearman)
