"""Consensus membership is a vote by replicate and retention is directional."""
import math

import pandas as pd
import pytest

from tests.helpers.library import context, defaults, shipped, table_input


@pytest.mark.parametrize("mixed_spelling", [False, True])
def test_consensus_counts_distinct_replicates_and_matches_each_direction(tmp_path, mixed_spelling):
    lib = shipped()
    operator = 'boundary_consensus'
    samples = {
        'A1': ('A', [0, 10, 40, 70, 90], [True, True, True, True, False]),
        'A2': ('A', [0, 50, 90], [True, True, True]),
        'A3': ('A', [10, 50, 90], [True, True, True]),
        'B1': ('B', [10, 30, 50, 100], [True] * 4),
        'C1': ('C', [], []),
    }
    calls, tracks = [], []
    for sample, (condition, starts, evaluable) in samples.items():
        path = tmp_path / f'{sample}.parquet'
        chrom = 'A' if mixed_spelling and sample in ('A2', 'B1') else 'chrA'
        pd.DataFrame({'chrom': [chrom] * len(starts), 'start': starts,
                      'end': [s + 10 for s in starts],
                      'evaluable': pd.Series(evaluable, dtype=bool)}).to_parquet(path)
        calls.append(table_input(path, 'boundary_set', sample=sample, condition=condition))
        bins = list(range(0, 150, 10))
        track = tmp_path / f'{sample}.track.parquet'
        pd.DataFrame({'chrom': chrom, 'start': bins, 'end': [s + 10 for s in bins],
                      'is_bad_bin': [s == 30 and sample in ('A1', 'A3') for s in bins],
                      'log2_insulation_score_20': 0.0, 'n_valid_pixels_20': 1}).to_parquet(track)
        tracks.append(table_input(track, 'insulation_track', sample=sample, condition=condition,
                                  window=20, reference={'assembly': 'test'}))
    refs = {'test': {'chromsizes_lengths': {'chrA': 150}}}
    opts = dict(bin_size=10, window=20, reference_condition='A', match_tolerance_bins=1)
    result = lib.operators[operator].run(context(tmp_path, 'all', references=refs), {'calls': calls, 'tracks': tracks},
                                         defaults(lib, operator, min_replicates='all', **opts))
    sets = pd.read_parquet(result.files['boundaries'])
    assert sets.loc[sets.condition.eq('A'), ['start', 'n_replicates_called']].values.tolist() == [[0, 3], [50, 3]]
    assert sets.loc[sets.condition.eq('B'), 'start'].tolist() == [10, 30, 50, 100]
    pairs = pd.read_parquet(result.files['pairs']).set_index(['condition_a', 'condition_b'])
    assert pairs.loc[('A', 'B'), ['matched_A_in_B', 'matched_B_in_A', 'share_A_in_B', 'share_B_in_A']].tolist() == [2, 2, 1, 0.5]
    assert pairs.loc[('A', 'B'), ['only_A', 'only_B', 'not_evaluable_A_in_B', 'not_evaluable_B_in_A']].tolist() == [0, 1, 0, 1]
    assert math.isnan(pairs.loc[('A', 'C'), 'share_B_in_A'])
    assert pd.read_parquet(result.files['random']).empty
    assert not (tmp_path / 'all' / 'result' / 'boundary_consensus' / 'w20' / 'random.tsv').exists()

    majority = lib.operators[operator].run(context(tmp_path, 'majority', references=refs), {'calls': list(reversed(calls)), 'tracks': tracks},
                                           defaults(lib, operator, min_replicates='majority', **opts))
    sets = pd.read_parquet(majority.files['boundaries'])
    assert sets.loc[sets.condition.eq('A'), ['start', 'n_replicates_called']].values.tolist() == [[0, 3], [50, 3], [90, 2]]


def test_condition_only_boundaries_split_by_support_among_the_other_conditions_replicates(tmp_path):
    """A consensus boundary the other condition's consensus lacks is 'partial' when some single replicate call of that condition
    lies within the tolerance and 'none' when no replicate does; only_A / only_B stay the sums (4B-C1b)."""
    lib = shipped()
    operator = 'boundary_consensus'
    samples = {
        'A1': ('A', [20, 50, 80, 120, 140]),
        'A2': ('A', [20, 50, 80, 120]),
        'A3': ('A', [20, 50, 80, 120]),
        'B1': ('B', [20, 80, 140, 160]),
        'B2': ('B', [20, 80, 140, 160]),
        'B3': ('B', [20, 100, 140, 160]),
    }
    calls, tracks = [], []
    for sample, (condition, starts) in samples.items():
        path = tmp_path / f'{sample}.parquet'
        pd.DataFrame({'chrom': ['chrA'] * len(starts), 'start': starts, 'end': [s + 10 for s in starts],
                      'evaluable': True}).to_parquet(path)
        calls.append(table_input(path, 'boundary_set', sample=sample, condition=condition))
        bins = list(range(0, 200, 10))
        track = tmp_path / f'{sample}.track.parquet'
        pd.DataFrame({'chrom': 'chrA', 'start': bins, 'end': [s + 10 for s in bins], 'is_bad_bin': False,
                      'log2_insulation_score_20': 0.0, 'n_valid_pixels_20': 1}).to_parquet(track)
        tracks.append(table_input(track, 'insulation_track', sample=sample, condition=condition, window=20,
                                  reference={'assembly': 'test'}))
    refs = {'test': {'chromsizes_lengths': {'chrA': 200}}}
    opts = dict(bin_size=10, window=20, reference_condition='A', match_tolerance_bins=1, min_replicates='all')
    result = lib.operators[operator].run(context(tmp_path, 'split', references=refs), {'calls': calls, 'tracks': tracks},
                                         defaults(lib, operator, **opts))
    sets = pd.read_parquet(result.files['boundaries'])
    assert sets.loc[sets.condition.eq('A'), 'start'].tolist() == [20, 50, 80, 120]
    assert sets.loc[sets.condition.eq('B'), 'start'].tolist() == [20, 140, 160]
    pair = pd.read_parquet(result.files['pairs']).iloc[0]
    # A: 20 shared; 50 has no B replicate call (none); 80 is called by B1 and B2 (partial); 120 is 20 bp from B3's 100 (none)
    assert (pair.matched_A_in_B, pair.only_A, pair.only_A_partial, pair.only_A_none) == (1, 3, 1, 2)
    # B: 20 shared; 140 is called by A1 alone (partial); 160 has no A replicate call (none)
    assert (pair.matched_B_in_A, pair.only_B, pair.only_B_partial, pair.only_B_none) == (1, 2, 1, 1)
    assert (pair.not_evaluable_A_in_B, pair.not_evaluable_B_in_A) == (0, 0)
    assert pair.only_A == pair.only_A_partial + pair.only_A_none and pair.only_B == pair.only_B_partial + pair.only_B_none
    # the columns that were there keep their order; the new ones are appended
    columns = list(pd.read_parquet(result.files['pairs']).columns)
    assert columns.index('not_evaluable_B_in_A') < columns.index('only_A_partial') < columns.index('only_B_none')
