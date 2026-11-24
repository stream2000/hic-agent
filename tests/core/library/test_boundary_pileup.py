"""S3-11 (ledger L10): the boundary-centred insulation pileup and its variance at a fixed boundary set, per sample and per
condition (boundary_fixed_set -> site_pileup -> boundary_pileup_table), beside the depth of the boundary family. The two
small operators on synthetic tables (a variance that falls over a time course, the flag of a sample measured at its own
calls), and the plan: the steps, the window named as a library choice with its alternatives, the switch."""
import numpy as np
import pandas as pd
import pytest

from hicagent.schema import StepContext, StepInput
from tests.helpers.engine import toy_workspace
from tests.helpers.library import operator_module, shipped

COORDS = ['chrom', 'start', 'end']


def context(tmp_path, name):
    ctx = StepContext(tmp_path / name, tmp_path, 1, {}, 'test')
    ctx.staging.mkdir()
    return ctx


def calls_input(tmp_path, sample, starts, evaluable=None):
    starts = np.asarray(starts)
    frame = pd.DataFrame({'chrom': 'chr1', 'start': starts, 'end': starts + 25000,
                          'evaluable': True if evaluable is None else evaluable})
    path = tmp_path / f'{sample}.calls.parquet'
    frame.to_parquet(path)
    return StepInput(sample, 'boundary_set', path, None, {'sample': sample})


def fixed_set(tmp_path, name, calls, **params):
    op = shipped().operators['boundary_fixed_set']
    out = op.run(context(tmp_path, name), {'calls': calls}, {'source': 'held_out', 'reference_condition': 'Ctl',
                                                            'held_out_callers': {}, **params})
    return operator_module('_common').read_table(out.files['sites'])[0], out.facts['sites']


def test_the_self_called_set_is_the_evaluable_calls_of_the_boundary_set_given(tmp_path):
    pooled = calls_input(tmp_path, 'pooled_reference', [0, 50000, 100000, 150000], evaluable=[True, True, False, True])
    sites, facts = fixed_set(tmp_path, 'self', [pooled], source='self_called')
    assert list(sites.start) == [0, 50000, 150000] and facts['boundary_source'] == 'self_called' and facts['self_called'] == []
    assert facts['calling_samples'] == ['pooled_reference'] and facts['n_sites'] == 3


def test_the_held_out_set_is_the_union_of_the_calls_of_the_samples_that_call_for_the_reference_samples(tmp_path):
    a1, a2 = calls_input(tmp_path, 'A1', [0, 50000, 100000]), calls_input(tmp_path, 'A2', [50000, 200000])
    b1 = calls_input(tmp_path, 'B1', [300000, 400000])
    other = calls_input(tmp_path, 'Trt', [900000])                     # a treated sample's calls are nobody's boundaries
    sites, facts = fixed_set(tmp_path, 'held', [a1, a2, b1, other], held_out_callers={'A1': ['B1'], 'A2': ['B1', 'A1']})
    assert sorted(sites.start) == [0, 50000, 100000, 300000, 400000] and facts['calling_samples'] == ['B1', 'A1']
    assert facts['self_called'] == [] and facts['n_calls_by_sample'] == {'B1': 2, 'A1': 3}
    # a reference sample with no other sample to call for it contributes its own calls and is named
    solo, facts = fixed_set(tmp_path, 'solo', [a1, other], held_out_callers={'A1': []})
    assert sorted(solo.start) == [0, 50000, 100000] and facts['self_called'] == ['A1'] and facts['calling_samples'] == ['A1']


def pileup_inputs(tmp_path, spreads, callers=('B1',), alone=(), reference='Ctl', n_sites=200, seed=11):
    """site_pileup's tables for `spreads` {sample: (condition, strength of the mean pileup, spread of the per-site strength)}."""
    rng = np.random.default_rng(seed)
    values, summary = [], []
    for sample, (condition, strength, spread) in spreads.items():
        site = rng.normal(strength, spread, n_sites)
        values.append(pd.DataFrame({'feature_id': np.arange(n_sites), 'sample': sample, 'condition': condition,
                                    'metric': 'site_insulation', 'value': site}))
        summary.append(pd.DataFrame({'sample': sample, 'condition': condition, 'metric': 'site_insulation', 'value': strength,
                                     'n_features': n_sites, 'n_eligible': n_sites}, index=[0]))
    paths = {}
    for name, frames in (('values', values), ('summary', summary)):
        paths[name] = tmp_path / f'{name}.parquet'
        pd.concat(frames, ignore_index=True).to_parquet(paths[name])
    sites = tmp_path / 'sites.parquet'
    pd.DataFrame({'chrom': 'chr1', 'start': [0], 'end': [1]}).to_parquet(sites)
    return {'values': [StepInput('v', 'feature_values', paths['values'], None, {})],
            'summary': [StepInput('s', 'metric_table', paths['summary'], None, {})],
            'sites': [StepInput('x', 'peak_set', sites, None, {'boundary_source': 'held_out', 'calling_samples': list(callers),
                                                                'self_called': list(alone), 'n_sites': n_sites})]}


def pileup_table(tmp_path, name, inputs, **params):
    op = shipped().operators['boundary_pileup_table']
    out = op.run(context(tmp_path, name), inputs, {'reference_condition': 'Ctl', 'boundary_source': 'held_out', 'flank': 500000,
                                                  'window': 200000, 'depth_seed': None, 'result_key': '', **params})
    return operator_module('_common').read_table(out.files['summary'])[0]


def test_the_variance_across_the_fixed_boundaries_falls_over_a_time_course_and_is_given_per_sample_and_condition(tmp_path):
    # the strength of the mean pileup and the spread of the per-site strength fall with time: sd 2 -> 1 -> 0.5 (variance 4 -> 1 -> 0.25)
    spreads = {'G2_1': ('G2', 2.0, 2.0), 'G2_2': ('G2', 2.0, 2.0), 'T7': ('T7', 1.4, 1.0), 'T15': ('T15', 1.1, 0.5)}
    table = pileup_table(tmp_path, 'course', pileup_inputs(tmp_path, spreads), reference_condition='G2')
    cond = table.loc[table['sample'] == ''].set_index('condition')
    assert list(cond.index) == ['G2', 'T7', 'T15'] and (table.boundary_source == 'held_out').all()
    assert cond.loc['G2', 'site_variance'] == pytest.approx(4.0, rel=0.25)
    assert cond.loc['T7', 'variance_ratio_to_reference'] < 0.5 and cond.loc['T15', 'variance_ratio_to_reference'] < 0.1
    assert cond.loc['T7', 'strength_ratio_to_reference'] == pytest.approx(0.7) and cond.loc['G2', 'variance_ratio_to_reference'] == pytest.approx(1.0)
    assert (table.n_sites == 200).all() and (table.calling_samples == 'B1').all()
    one = table.loc[table['sample'] == 'T7'].iloc[0]
    assert one.site_sd == pytest.approx(one.site_variance ** 0.5) and one.n_eligible == 200 and one['flags'] == ''


def test_a_sample_measured_at_positions_it_called_is_flagged_and_the_reference_level_leaves_it_out(tmp_path):
    spreads = {'G2_1': ('G2', 3.0, 3.0), 'G2_2': ('G2', 2.0, 2.0), 'T7': ('T7', 1.4, 1.0)}
    # G2_1 is among the callers of the set (replicates calling for one another): its own calls are in the set
    table = pileup_table(tmp_path, 'own', pileup_inputs(tmp_path, spreads, callers=('G2_1', 'B1'), alone=()), reference_condition='G2')
    flags = dict(zip(table['sample'], table['flags']))
    assert flags['G2_1'] == 'self_called_boundaries' and flags['G2_2'] == '' and flags['T7'] == ''
    # the level of the ratios is the reference samples that did not take part in calling: G2_2 alone
    own = table.loc[table['sample'] == 'G2_2'].iloc[0]
    assert own.reference_site_variance == pytest.approx(own.site_variance) and own.variance_ratio_to_reference == pytest.approx(1.0)
    # self-called source: every sample of the reference condition was pooled to call the set, so each is flagged
    pooled = pileup_table(tmp_path, 'pooled', pileup_inputs(tmp_path, spreads), boundary_source='self_called', reference_condition='G2')
    flagged = dict(zip(pooled['sample'] + '|' + pooled.condition, pooled['flags']))
    assert flagged['G2_1|G2'] == flagged['G2_2|G2'] == 'self_called_boundaries' and flagged['T7|T7'] == ''
    assert pooled.loc[pooled.condition == 'G2', 'flags'].str.contains('self_called_boundaries').all()


# ---- the plan: the steps, the window and its alternatives, the switch ------------------------------------------------------

CHROMS = {'chroms': ['chrA']}


def planned(ws, **params):
    result = ws.compose(['boundary_insulation_change'], params={**CHROMS, 'windows': [200000], 'conditions': ['Treatment'],
                                                                 **params}, plan_only=True)
    return ws.store.read_receipt(result['run_id'])


def param(receipt, name):
    return next(p for p in receipt['how']['params'] if p['name'] == name)


def operators(receipt):
    return [s['operator'] for s in receipt['expanded']]


def test_the_pileup_reads_the_pooled_control_map_and_the_held_out_boundaries_at_500_kb_and_says_the_window_is_a_library_choice(tmp_path):
    plan = planned(toy_workspace(tmp_path))
    ops = operators(plan)
    assert ops.count('boundary_fixed_set') == 2 and ops.count('site_pileup') == 2 and ops.count('boundary_pileup_table') == 2
    flank = param(plan, 'boundary_pileup_flank')
    assert flank['value'] == 500000 and 'library' in str(flank.get('source', flank))
    assert [a['value'] for a in flank['alternatives']] == [250000, 1000000]
    sets = {s['params']['source'] for s in plan['expanded'] if s['operator'] == 'boundary_fixed_set'}
    assert sets == {'self_called', 'held_out'}
    piled = [s for s in plan['expanded'] if s['operator'] == 'site_pileup']
    assert {s['params']['flank'] for s in piled} == {500000} and {s['params']['shift_controls'] for s in piled} == {0}
    assert param(plan, 'boundary_pileup')['value'] == ['enabled'] and param(plan, 'boundary_pileup_shift_controls')['value'] == 0


def test_the_switch_and_the_boundary_sources_choose_which_pileups_are_made(tmp_path):
    ws = toy_workspace(tmp_path)
    off = operators(planned(ws, boundary_pileup=[]))
    assert 'site_pileup' not in off and 'boundary_pileup_table' not in off and 'boundary_fixed_set' not in off
    only = planned(ws, boundary_sources=['self_called'])
    assert operators(only).count('site_pileup') == 1
    assert [s['params']['source'] for s in only['expanded'] if s['operator'] == 'boundary_fixed_set'] == ['self_called']
    wider = planned(ws, boundary_pileup_flank=1000000)
    assert {s['params']['flank'] for s in wider['expanded'] if s['operator'] == 'site_pileup'} == {1000000}
    assert param(wider, 'boundary_pileup_flank')['origin'] == 'caller'
