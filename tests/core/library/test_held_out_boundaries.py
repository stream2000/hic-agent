"""S3-10 (ledger L09): the depth at a fixed boundary set measured where the set was selected is biased high, so the boundary
family also reads it at boundaries called in another sample (held_out_boundary_depth), beside the pooled control map's number.
The operator on a noise-only map, the callers the plan names (the replicates of the control condition, the same-time samples of
other series, none: the self-call, flagged), the maps of unselected callers added to the plan, and the readings axis
`boundary_source` (sensitivity, computed beside)."""
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepContext, StepInput
from tests.helpers.engine import toy_workspace
from tests.helpers.library import operator_module, shipped

BIN, WINDOW, CHROM = 25000, 50000, 10_000_000
CHROMS = {'chroms': ['chrA']}      # the toy registry has no autosomes to default to


def noise_inputs(root, samples, calls, seed=7):
    """Insulation tracks of pure noise (log2 insulation score ~ N(0, 1) per bin, no boundary anywhere) for `samples`
    [(name, condition)], and `calls` {sample: n}: the n bins where that sample's score is lowest (the strongest depth), as a
    boundary caller would pick them."""
    rng = np.random.default_rng(seed)
    starts = np.arange(0, CHROM, BIN)
    inputs = {'calls': [], 'tracks': []}
    for name, condition in samples:
        log2 = rng.normal(size=len(starts))
        pd.DataFrame({'chrom': 'chr1', 'start': starts, 'end': starts + BIN, 'is_bad_bin': False,
                      f'log2_insulation_score_{WINDOW}': log2,
                      f'n_valid_pixels_{WINDOW}': (WINDOW // BIN) ** 2 - 1}).to_parquet(root / f'{name}.track.parquet')
        inputs['tracks'].append(StepInput(name, 'insulation_track', root / f'{name}.track.parquet', None,
                                          {'sample': name, 'condition': condition, 'reference': {'assembly': 'test'}}))
        if name in calls:
            where = np.sort(np.argsort(log2)[:calls[name]])
            pd.DataFrame({'chrom': 'chr1', 'start': starts[where], 'end': starts[where] + BIN, 'evaluable': True}
                         ).to_parquet(root / f'{name}.calls.parquet')
            inputs['calls'].append(StepInput(name, 'boundary_set', root / f'{name}.calls.parquet', None, {'sample': name}))
    return inputs


def held_out(tmp_path, name, inputs, **params):
    op = shipped().operators['held_out_boundary_depth']
    ctx = StepContext(tmp_path / name, tmp_path, 1, {'test': {'chromsizes_lengths': {'chr1': CHROM}}}, 'test')
    ctx.staging.mkdir()
    common = operator_module('_common')
    out = op.run(ctx, inputs, {'reference_condition': 'Ctl', 'window': WINDOW, 'support_fraction': 0.66, 'held_out_callers': {},
                               'caller_only': [], 'depth_seed': None, 'result_key': '', **params})
    return common.read_table(out.files['summary'])[0], common.read_table(out.files['by_caller'])[0]


def row(summary, sample):
    return summary.loc[summary['sample'] == sample].iloc[0]


def test_on_a_noise_only_map_the_self_called_depth_is_above_zero_and_the_held_out_depth_is_about_zero(tmp_path):
    samples = [('Ctl_R1', 'Ctl'), ('Ctl_R2', 'Ctl'), ('Trt', 'Trt')]
    inputs = noise_inputs(tmp_path, samples, {'Ctl_R1': 40, 'Ctl_R2': 40})
    # held out: each control replicate is measured at the other's calls
    summary, by_caller = held_out(tmp_path, 'held', inputs, held_out_callers={'Ctl_R1': ['Ctl_R2'], 'Ctl_R2': ['Ctl_R1']})
    r1 = row(summary, 'Ctl_R1')
    assert r1.boundary_source == 'held_out' and r1.calling_samples == 'Ctl_R2' and r1.calling_rule == 'replicate' and r1['flags'] == ''
    assert abs(r1.median_depth) < 0.4 and abs(row(summary, 'Ctl_R2').median_depth) < 0.4 and abs(row(summary, 'Trt').median_depth) < 0.4
    # self-called: the same sample measured at its own calls (no caller named) reads the selection, far above zero
    solo = noise_inputs(tmp_path, samples[:1] + samples[2:], {'Ctl_R1': 40})
    solo['tracks'][0] = inputs['tracks'][0]
    solo['calls'] = [inputs['calls'][0]]
    own, _ = held_out(tmp_path, 'self', solo, held_out_callers={'Ctl_R1': []})
    mine = row(own, 'Ctl_R1')
    assert mine.median_depth > 1.2 and mine.boundary_source == 'self_called' and mine['flags'] == 'self_called_boundaries'
    assert mine.calling_samples == 'Ctl_R1' and mine.calling_rule == 'self'
    assert abs(row(own, 'Trt').median_depth) < 0.4 and row(own, 'Trt')['flags'] == ''      # a treated sample is held out of itself
    assert mine.median_depth > abs(r1.median_depth) + 1.0
    # the rows say whose boundaries they are, per calling sample too, and the calling sample is not measured at its own calls
    assert not ((by_caller.calling_sample == by_caller['sample']) & (by_caller['flags'] == '')).any()


def test_a_control_sample_is_read_at_the_calls_of_its_callers_and_every_other_sample_at_all_of_them(tmp_path):
    samples = [('A1', 'Ctl'), ('A2', 'Ctl'), ('B1', 'Other'), ('Trt', 'Trt')]
    inputs = noise_inputs(tmp_path, samples, {'A1': 120, 'A2': 120, 'B1': 120}, seed=3)
    # B1 is a sample of another series at the same time as A1 and A2: it calls for both and is not selected (caller only)
    summary, by_caller = held_out(tmp_path, 'callers', inputs, held_out_callers={'A1': ['A2', 'B1'], 'A2': ['A1', 'B1']},
                                  caller_only=['B1'])
    a1, trt = row(summary, 'A1'), row(summary, 'Trt')
    assert a1.calling_samples == 'A2;B1' and a1.calling_rule == 'replicate;same_time_other_series' and a1.n_callers == 2
    assert sorted(trt.calling_samples.split(';')) == ['A1', 'A2', 'B1'] and trt.n_callers == 3
    assert 'B1' not in set(summary['sample']) and 'B1' not in set(by_caller['sample'])          # measured nowhere
    assert set(by_caller.loc[by_caller.calling_sample == 'B1', 'sample']) == {'A1', 'A2', 'Trt'}
    assert a1.depth_min <= a1.median_depth <= a1.depth_max
    # the change is against the control condition at the same positions
    at_b1 = by_caller.loc[by_caller.calling_sample == 'B1'].set_index('sample')
    level = (at_b1.loc['A1', 'median_depth'] + at_b1.loc['A2', 'median_depth']) / 2
    assert at_b1.loc['Trt', 'reference_median_depth'] == pytest.approx(level)
    assert at_b1.loc['Trt', 'median_delta_depth'] == pytest.approx(at_b1.loc['Trt', 'median_depth'] - level)
    # one row per condition, sample empty, with the callers of its samples
    ctl = summary.loc[(summary.condition == 'Ctl') & (summary['sample'] == '')].iloc[0]
    assert set(ctl.calling_samples.split(';')) == {'A1', 'A2', 'B1'}


def test_a_caller_with_no_jointly_evaluable_position_is_left_out_of_the_mean_and_the_row_says_so(tmp_path):
    samples = [('X1', 'Ctl'), ('X2', 'Ctl'), ('X3', 'Ctl')]
    inputs = noise_inputs(tmp_path, samples, {'X1': 60, 'X2': 60, 'X3': 60}, seed=5)
    track = pd.read_parquet(tmp_path / 'X3.track.parquet')
    track[f'log2_insulation_score_{WINDOW}'] = np.nan                    # X3 reads nothing anywhere
    track.to_parquet(tmp_path / 'X3.track.parquet')
    summary, by_caller = held_out(tmp_path, 'empty', inputs, held_out_callers={'X1': ['X2', 'X3'], 'X2': ['X1'], 'X3': ['X1']})
    x1 = row(summary, 'X1')
    # at X2's calls X3 is measured and unreadable, so nothing is jointly evaluable there; X3's calls are the only reading of X1
    assert x1.n_callers == 1 and x1.calling_samples == 'X3' and x1['flags'] == 'callers_without_positions'
    assert x1.median_depth == pytest.approx(by_caller.loc[(by_caller.calling_sample == 'X3') & (by_caller['sample'] == 'X1'), 'median_depth'].iloc[0])
    # a sample no caller can be read in is left without a number (X3 spoils every joint set it is measured in, as in compare_positions)
    assert np.isnan(row(summary, 'X3').median_depth) and row(summary, 'X2').n_callers == 0 and row(summary, 'X2')['flags'] == 'callers_without_positions'


# ---- the plan: callers from the registry, the unselected callers' maps, the axis ---------------------------------------------

def series_registry(raw):
    """Control = C1 (one sample) in series A at time 0; C2 is time 0 of series B, in its own condition; T1 and T2 follow them."""
    raw['conditions']['ControlB'] = {'aliases': []}
    raw['samples']['C2']['condition'] = 'ControlB'
    for name, batch, minutes in (('C1', 'A', 0), ('T1', 'A', 30), ('C2', 'B', 0), ('T2', 'B', 60)):
        raw['samples'][name].update(batch=batch, minutes=minutes)
    raw['series'] = {'by': 'batch', 'time': 'minutes', 'source': 'GSE000000: the toy time courses, minutes after release'}


def planned(ws, **params):
    result = ws.compose(['boundary_insulation_change'], params={**CHROMS, 'windows': [200000], 'conditions': ['Treatment'],
                                                                 **params}, plan_only=True)
    return ws.store.read_receipt(result['run_id'])


def param(receipt, name):
    return next(p for p in receipt['how']['params'] if p['name'] == name)


def operators(receipt):
    return [s['operator'] for s in receipt['expanded']]


def test_replicates_of_the_control_condition_call_each_others_boundaries_and_no_map_is_added(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = planned(ws)
    callers = param(plan, 'held_out_callers')
    assert callers['value'] == {'C1': ['C2'], 'C2': ['C1']} and callers['origin'] == 'rule:dataset.held_out_callers'
    assert 'C1 is measured at boundaries called in C2' in callers['basis']
    assert param(plan, 'held_out_samples')['value'] == [] and param(plan, 'boundary_sources')['value'] == ['self_called', 'held_out']
    assert operators(plan).count('held_out_boundary_depth') == 1
    [reading] = [r for r in plan['how']['readings'] if r['axis'] == 'boundary_source']
    assert (reading['kind'], reading['primary']) == ('sensitivity', 'self_called')
    assert reading['companions'] == [{'name': 'held_out', 'cost': 'moderate', 'computed': True, 'computed_by': 'default'}]


def test_a_registry_series_fact_adds_the_same_time_samples_of_other_series_as_callers_whose_maps_are_read_only_to_call(tmp_path):
    ws = toy_workspace(tmp_path, series_registry)
    plan = planned(ws)
    assert param(plan, 'held_out_callers')['value'] == {'C1': ['C2']}
    assert param(plan, 'held_out_samples')['value'] == ['C2']
    ops = operators(plan)
    # C2 gets its own insulation and calls (callers' maps) and is measured nowhere: the depth step reads both
    assert ops.count('held_out_boundary_depth') == 1 and ops.count('call_boundaries') >= 2
    depth = next(s for s in plan['expanded'] if s['operator'] == 'held_out_boundary_depth')
    assert depth['params']['caller_only'] == ['C2'] and depth['params']['held_out_callers'] == {'C1': ['C2']}
    # a caller who gives only the self-called reading gets no held-out step and no extra map
    pinned = planned(ws, boundary_sources=['self_called'])
    assert 'held_out_boundary_depth' not in operators(pinned) and param(pinned, 'held_out_samples')['value'] == []
    [reading] = [r for r in pinned['how']['readings'] if r['axis'] == 'boundary_source']
    assert reading['chosen_by'] == 'caller' and reading['companions'][0]['computed'] is False


def test_without_another_sample_the_self_call_stays_and_the_family_says_no_map_is_added(tmp_path):
    from tests.helpers.engine import one_control
    ws = toy_workspace(tmp_path, one_control)
    plan = planned(ws)
    assert param(plan, 'held_out_callers')['value'] == {'C1': []} and param(plan, 'held_out_samples')['value'] == []
    assert 'self_called_boundaries' in param(plan, 'held_out_callers')['basis']
