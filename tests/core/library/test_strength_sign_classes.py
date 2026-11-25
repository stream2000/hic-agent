"""Compartment strength as AA x BB / AB^2 on the classes of the paper (Gu 2026 Methods: each map's own PC1, A = PC1 > 0,
B = PC1 < 0, AA and BB the mean level of interaction between regions of the same status, AB between different ones):
the saddle step's `grouping=sign`, checked against a plain numpy calculation of the same definition on the same map."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepInput
from tests.helpers.library import context, defaults, matrix_input, shipped, table_input, write_cooler

BIN, BINS = 100000, 12
MASK = 2       # ignore_diags of the balancing column of write_cooler: diagonals 0 and 1 are masked


def planted(path, signs, seed=3):
    """One cooler of the chromosomes in `signs` ({name: +-1 per bin, 0 = no class}), balanced with weight 1, counts
    1000 / (1 + d) x (1 + 0.6 s_i s_j) x a distinct factor per pixel; and the E1 track (sign x a distinct magnitude)."""
    rng = np.random.default_rng(seed)
    names = list(signs)
    offsets = np.cumsum([0] + [len(s) for s in signs.values()])
    s_all = np.concatenate([np.asarray(s, float) for s in signs.values()])
    chrom_of = np.concatenate([[k] * len(s) for k, s in enumerate(signs.values())])
    noise = {}

    def counts(i, j, b):
        same = chrom_of[i] == chrom_of[j]
        factor = np.array([noise.setdefault((a, c), rng.uniform(0.8, 1.2)) for a, c in zip(i, j)])
        return np.where(same, 1000 / (1 + np.abs(j - i)) * (1 + 0.6 * s_all[i] * s_all[j]) * factor, 0)
    write_cooler(path, {n: len(s) for n, s in signs.items()}, counts, resolution=BIN, ignore_diags=MASK)
    e1 = s_all * (1 + rng.uniform(0, 1, len(s_all)))
    track = pd.concat([pd.DataFrame({'chrom': n, 'start': np.arange(len(s)) * BIN, 'end': (np.arange(len(s)) + 1) * BIN,
                                     'E1': e1[o:o + len(s)], 'E2': 0.})
                       for n, s, o in zip(names, signs.values(), offsets)], ignore_index=True)
    track.to_parquet(Path(path).with_suffix('.track.parquet'))
    return Path(path).with_suffix('.track.parquet')


def by_numpy(path, name, e1):
    """The classes of one chromosome from the definition alone: the dense balanced map, O/E = value over the mean of its
    diagonal (the masked diagonals left out), A = E1 > 0, B = E1 < 0; mean O/E over A-A, B-B and A-B bin pairs."""
    import cooler
    clr = cooler.Cooler(f'{path}::/resolutions/{BIN}')
    m = clr.matrix(balance='weight', sparse=False).fetch(name)
    n = len(m)
    oe = np.full((n, n), np.nan)
    for d in range(MASK, n):
        idx = np.arange(n - d)
        oe[idx, idx + d] = m[idx, idx + d] / m[idx, idx + d].mean()
    oe = np.where(np.isfinite(oe), oe, np.nan)
    a, b = np.flatnonzero(e1 > 0), np.flatnonzero(e1 < 0)
    upper = lambda rows, cols: [oe[min(i, j), max(i, j)] for i in rows for j in cols if i != j and np.isfinite(oe[min(i, j), max(i, j)])]
    pairs = lambda rows: [oe[i, j] for ii, i in enumerate(rows) for j in rows[ii + 1:] if np.isfinite(oe[i, j])]
    cross = [oe[min(i, j), max(i, j)] for i in a for j in b if np.isfinite(oe[min(i, j), max(i, j)])]
    return {'AA': np.array(pairs(a)), 'BB': np.array(pairs(b)), 'AB': np.array(cross)}


def run_sign(tmp, name, signs, grouping='sign', **params):
    lib = shipped()
    path = Path(tmp) / f'{name}.mcool'
    track = planted(path, signs)
    chroms = [[c, len(s) * BIN] for c, s in signs.items()]
    matrix = matrix_input(path, sample=name, chroms=chroms)
    reference = table_input(track, 'pc1_track', 'ref', sample=name, members=[name])
    expected = lib.operators['expected'].run(context(tmp, f'{name}-exp'), {'matrix': [matrix]},
                                             defaults(lib, 'expected', chroms=list(signs)))
    e = StepInput('e', 'expected_table', expected.files['expected'], None, {'contact_type': 'cis'})
    done = lib.operators['saddle'].run(context(tmp, f'{name}-{grouping}'), {
        'matrix': [matrix], 'expected': [e], 'reference_track': [reference]},
        defaults(lib, 'saddle', grouping=grouping, view='chrom', chroms=list(signs), n_groups=6, corner_bins=1, **params))
    return path, track, done


def classes_of(done):
    return pd.read_parquet(done.files['classes']).set_index('region')


SIGNS = {'chrA': [1, -1, 1, 1, -1, -1, 1, -1, 1, -1, -1, 1], 'chrB': [-1, -1, 1, 1, 1, -1, 1, -1, -1, 1, 1, -1]}


def test_sign_classes_are_the_mean_oe_of_the_pairs_of_a_and_b_bins_per_chromosome_and_genome_wide(tmp_path):
    path, track, done = run_sign(tmp_path, 'planted', SIGNS)
    classes = classes_of(done)
    t = pd.read_parquet(track)
    sums = {'AA': 0., 'BB': 0., 'AB': 0.}
    counts = {'AA': 0, 'BB': 0, 'AB': 0}
    for chrom in SIGNS:
        hand = by_numpy(path, chrom, t[t.chrom == chrom].E1.to_numpy())
        row = classes.loc[chrom]
        for label, values in hand.items():
            assert row[f'{label}_mean'] == pytest.approx(values.mean(), rel=1e-9)
            # cooltools counts a pixel of the symmetric map once per orientation, the same for every chromosome of a class
            assert row[f'{label}_count'] > 0 and row[f'{label}_count'] % len(values) == 0
            sums[label] += values.sum()
            counts[label] += len(values)
        assert row.strength_product == pytest.approx(row.AA_mean * row.BB_mean / row.AB_mean ** 2)
        assert row.AA_over_AB == pytest.approx(row.AA_mean / row.AB_mean) and row.not_evaluable == ''
    genome = classes.loc['genome']
    means = {k: sums[k] / counts[k] for k in sums}
    assert genome.AA_mean == pytest.approx(means['AA']) and genome.BB_mean == pytest.approx(means['BB'])
    assert genome.strength_product == pytest.approx(means['AA'] * means['BB'] / means['AB'] ** 2)
    # the planted checkerboard: same-class pairs above and different-class pairs below the diagonal's mean
    assert genome.AA_mean > 1 > genome.AB_mean and genome.strength_product > 1.5


def test_the_sign_reading_has_its_own_metric_and_folder_and_the_corner_ratio_is_the_pixel_weighted_one(tmp_path):
    _, _, done = run_sign(tmp_path, 'planted', SIGNS)
    metrics = pd.read_parquet(done.files['metrics']).set_index('metric').value
    genome = classes_of(done).loc['genome']
    by_hand = ((genome.AA_sum + genome.BB_sum) / (genome.AA_count + genome.BB_count)) / genome.AB_mean
    assert metrics['compartment_strength_sign'] == pytest.approx(by_hand)
    assert 'saddle_sign' in str(done.files['classes'])
    assert 'compartment_strength' not in metrics.index         # the metric of the other readings is not written here


def test_a_bin_with_an_e1_of_zero_is_in_no_class(tmp_path):
    signs = {'chrA': [1, -1, 0, 1, -1, -1, 1, -1, 1, -1, -1, 1]}
    path, track, done = run_sign(tmp_path, 'zero', signs)
    e1 = pd.read_parquet(track).E1.to_numpy()
    assert e1[2] == 0
    row = classes_of(done).loc['chrA']
    hand = by_numpy(path, 'chrA', e1)
    assert [row.AA_mean, row.BB_mean, row.AB_mean] == pytest.approx([hand[k].mean() for k in ('AA', 'BB', 'AB')])
    assert row.AA_count / len(hand['AA']) == row.BB_count / len(hand['BB'])      # the bin with E1 = 0 is in neither class


def test_a_chromosome_without_a_b_bin_says_why_it_has_no_product_and_the_genome_still_has_one(tmp_path):
    signs = {**SIGNS, 'chrC': [1] * BINS}
    _, _, done = run_sign(tmp_path, 'noB', signs)
    classes = classes_of(done)
    row = classes.loc['chrC']
    assert np.isnan(row.strength_product) and row.AA_count > 0 and row.BB_count == 0 and row.AB_count == 0
    assert row.not_evaluable == 'no pair of B bins; no pair of an A bin with a B bin'
    assert np.isfinite(classes.loc['genome'].strength_product) and classes.loc['genome'].not_evaluable == ''
    assert (classes.loc[['chrA', 'chrB']].not_evaluable == '').all()


def test_sign_grouping_needs_the_samples_own_track_and_cis(tmp_path):
    lib = shipped()
    path = Path(tmp_path) / 'x.mcool'
    track = planted(path, SIGNS)
    matrix = matrix_input(path, sample='x', chroms=[[c, BINS * BIN] for c in SIGNS])
    other = table_input(track, 'pc1_track', 'ref', sample='someone-else', members=['someone-else'])
    expected = lib.operators['expected'].run(context(tmp_path, 'e'), {'matrix': [matrix]}, defaults(lib, 'expected', chroms=list(SIGNS)))
    e = StepInput('e', 'expected_table', expected.files['expected'], None, {'contact_type': 'cis'})
    with pytest.raises(ValueError, match='grouping=sign needs the sample'):
        lib.operators['saddle'].run(context(tmp_path, 's'), {'matrix': [matrix], 'expected': [e], 'reference_track': [other]},
                                    defaults(lib, 'saddle', grouping='sign', view='chrom', chroms=list(SIGNS)))
