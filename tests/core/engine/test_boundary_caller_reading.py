"""The boundary_caller axis of boundary_consensus_retention (4B-C1, L14): the replicates' consensus boundaries are read on the
insulation calls (the primary) and, beside them, on the domain edges of Dixon's DI-HMM, unless the caller pinned the callers.
The consensus operator labels a caller other than insulation and writes its tables under names of their own."""
import pandas as pd

from tests.core.engine.test_readings_rule import CHROMS, readings_of, rows_of
from tests.helpers.engine import toy_workspace
from tests.helpers.library import context, defaults, shipped, table_input

PARAMS = {**CHROMS, 'bin_size': 50000}


def operators(ws, plan):
    receipt = ws.store.read_receipt(plan['run_id'])
    return [step['operator'] for step in receipt['expanded']]


def test_the_dihmm_reading_is_computed_beside_the_insulation_one_unless_the_caller_pins_the_callers(tmp_path):
    ws = toy_workspace(tmp_path)
    free = ws.compose(['boundary_consensus_retention'], plan_only=True, params=PARAMS)
    assert free['status'] == 'completed', free['errors']
    assert rows_of(free)['boundary_callers']['value'] == ['insulation', 'dihmm']
    axis = readings_of(free)['boundary_consensus_retention', 'boundary_caller']
    assert (axis['primary'], axis['kind'], axis['question_names']) == ('insulation', 'school', True)
    # the DI-HMM step is a single-core caller in its own image (a quarter of an hour a map, the maps side by side): moderate,
    # computed beside the primary (the readings rule), one boundary for each gap between domains (Dixon 2012)
    assert axis['companions'] == [{'name': 'dihmm', 'cost': 'moderate', 'computed': True, 'computed_by': 'rule:readings'}]
    ops = operators(ws, free)
    assert ops.count('dihmm_domains') > 0 and ops.count('directionality_index') > 0
    fits = [step for step in ws.store.read_receipt(free['run_id'])['expanded'] if step['operator'] == 'dihmm_domains']
    assert {(step['params']['boundaries_as'], step['params']['max_gap_bp']) for step in fits} == {('gap_regions', 400000)}

    # a caller who pins the insulation caller gets the insulation reading alone and no DI-HMM step
    pinned = ws.compose(['boundary_consensus_retention'], plan_only=True, params={**PARAMS, 'boundary_callers': ['insulation']})
    assert pinned['status'] == 'completed', pinned['errors']
    only = operators(ws, pinned)
    assert 'dihmm_domains' not in only and 'directionality_index' not in only
    # the companion only adds: the insulation steps are the same, and the consensus step runs once more per window
    assert ops.count('boundary_consensus') == 2 * only.count('boundary_consensus') > 0


def test_the_consensus_operator_writes_a_dihmm_reading_under_names_of_its_own(tmp_path):
    lib = shipped()
    operator = 'boundary_consensus'
    samples = {'A1': ('A', [10, 40, 90]), 'A2': ('A', [10, 40, 70]), 'B1': ('B', [10, 90]), 'B2': ('B', [10, 90])}
    calls, tracks = [], []
    for sample, (condition, starts) in samples.items():
        path = tmp_path / f'{sample}.parquet'
        # as dihmm_domains writes its boundaries: a position, end = start + 1, evaluable, no strength
        pd.DataFrame({'chrom': ['chrA'] * len(starts), 'start': starts, 'end': [s + 1 for s in starts],
                      'strength': float('nan'), 'evaluable': True}).to_parquet(path)
        calls.append(table_input(path, 'boundary_set', sample=sample, condition=condition))
        bins = list(range(0, 150, 10))
        track = tmp_path / f'{sample}.track.parquet'
        pd.DataFrame({'chrom': 'chrA', 'start': bins, 'end': [s + 10 for s in bins], 'is_bad_bin': False,
                      'log2_insulation_score_20': 0.0, 'n_valid_pixels_20': 1}).to_parquet(track)
        tracks.append(table_input(track, 'insulation_track', sample=sample, condition=condition, window=20,
                                  reference={'assembly': 'test'}))
    refs = {'test': {'chromsizes_lengths': {'chrA': 150}}}
    opts = dict(bin_size=10, window=20, reference_condition='A', match_tolerance_bins=1, min_replicates='all')
    result = lib.operators[operator].run(context(tmp_path, 'dihmm', references=refs), {'calls': calls, 'tracks': tracks},
                                         defaults(lib, operator, boundary_caller='dihmm', **opts))
    sets = pd.read_parquet(result.files['boundaries'])
    assert result.files['pairs'].name == 'dihmm_pairs.parquet' and result.files['boundaries'].name == 'dihmm_boundaries.parquet'
    assert set(sets.boundary_caller) == {'dihmm'}
    assert sets.loc[sets.condition.eq('A'), 'start'].tolist() == [10, 40]          # 90 and 70 are two bins apart, tolerance is one
    assert sets.loc[sets.condition.eq('B'), 'start'].tolist() == [10, 90]
    pair = pd.read_parquet(result.files['pairs']).iloc[0]
    assert (pair.matched_A_in_B, pair.n_A, pair.only_A, pair.matched_B_in_A, pair.n_B) == (1, 2, 1, 1, 2)
    assert pair.boundary_caller == 'dihmm'
    plain = lib.operators[operator].run(context(tmp_path, 'plain', references=refs), {'calls': calls, 'tracks': tracks},
                                        defaults(lib, operator, **opts))
    assert plain.files['pairs'].name == 'pairs.parquet'
    assert 'boundary_caller' not in pd.read_parquet(plain.files['pairs']).columns   # the insulation tables are unchanged
