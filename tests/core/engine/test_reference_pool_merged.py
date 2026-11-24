"""A reference pool and the maps a registered merged map was merged from (coverage wave Q07): the pool takes the merged
map in place of its sources (pooling both counts the same reads twice), the plan says so, and leaving the merged map out
pools the replicates as before. A job's reuse key holds the chromosome names the job computes with, so the same job reuses
whichever spelling the plan's first matrix gave the step."""
import re
from copy import deepcopy

from tests.helpers.engine import toy_workspace
from tests.helpers.executor import compiled, execute, step


def with_merged_control(raw):
    """CM: a registered merged map of Control (the toy's C1 file), beside C1 and C2."""
    raw['samples']['CM'] = dict(deepcopy(raw['samples']['C1']), replicate=None, map_kind='merged')


def pools(plan):
    # a plan line names the step's resolved method in brackets: '<id> = merge_replicates[merge](...)'
    return [line for line in plan['plan'] if re.search(r'= merge_replicates[[(]', line)]


def test_a_reference_pool_takes_a_registered_merged_map_in_place_of_the_maps_it_was_merged_from(tmp_path):
    ws = toy_workspace(tmp_path, with_merged_control)
    plan = ws.compose(['compartment_strength'], plan_only=True)
    assert plan['status'] == 'completed', plan.get('errors') or plan.get('needs')
    assert not pools(plan)                                     # one map: the pool is the merged map itself
    (row,) = plan['how']['pools']
    assert row['merged_maps'] == {'CM': ['C1', 'C2']} and row['pooled'] == ['CM']
    assert sorted(plan['how']['samples'][row['input']]) == ['C1', 'C2', 'CM']   # other readers still see every map

    # without the merged map the replicates are pooled, as on a registry that has none
    apart = ws.compose(['compartment_strength'], plan_only=True, params={'exclude_samples': ['CM']})
    assert apart['status'] == 'completed' and len(pools(apart)) == 1 and 'pools' not in apart['how']


def test_the_same_job_reuses_whichever_spelling_the_step_gave_its_chromosomes(setup):
    # the inputs spell chr1; one plan's step says chroms ['1'] (as a first matrix spelled 1 makes it), the next ['chr1']
    first = execute(setup, compiled([step(params={'chroms': ['1']})]))
    again = execute(setup, compiled([step(params={'chroms': ['chr1']})]))
    assert first['status'] == again['status'] == 'completed'
    assert again['steps'][0]['reused_from'] == first['run_id']


# ---- the rule for every measured selection: a merged map or its replicates, never both (fix lead 2026-11-21) ----------

def selection(ws, **select):
    from hicagent.compiler import map_units
    values = {'mode': select.pop('_mode', None)}
    size = ws.dataset.options('shared_bin_sizes')[0]
    spec = {'select': {'conditions': ['Control'], 'bin_size': size, **select}}
    ids = ws.dataset.select(spec, values, ws.store)
    kept, row = map_units(ws.dataset, ws.store, 'matrices', spec['select'], values, ids)
    return sorted(ws.store.get(i)['facts']['sample']['value'] for i in kept), row


def test_a_measured_selection_takes_the_merged_map_or_the_replicates_as_its_measure_declares_and_never_both(tmp_path):
    from hicagent.compiler import unit_lines
    ws = toy_workspace(tmp_path, with_merged_control)
    one_map, row = selection(ws, maps='merged')                          # one map per condition (paper mode)
    assert one_map == ['CM'] and row['unit'] == 'merged' and row['left_out'] == ['C1', 'C2']
    assert 'merged map CM in place of the maps it was merged from (C1, C2)' in unit_lines([row])[0]
    by_mode = {'by': '$mode', 'paper': 'merged', 'replicate_vote': 'replicates'}   # a parameter of the measure decides
    replicates, row = selection(ws, maps=by_mode, _mode='replicate_vote')
    assert replicates == ['C1', 'C2'] and row['unit'] == 'replicates' and row['left_out'] == ['CM']
    assert 'the replicates C1, C2, without their registered merged map CM' in unit_lines([row])[0]
    assert selection(ws, maps=by_mode, _mode='paper')[0] == ['CM']


def test_named_samples_and_an_undeclared_selection_keep_both_and_the_plan_says_so(tmp_path):
    from hicagent.compiler import map_units, unit_lines
    ws = toy_workspace(tmp_path, with_merged_control)
    size = ws.dataset.options('shared_bin_sizes')[0]
    named = {'samples': ['C1', 'C2', 'CM'], 'bin_size': size, 'maps': 'merged'}
    ids = ws.dataset.select({'select': named}, {}, ws.store)
    kept, row = map_units(ws.dataset, ws.store, 'matrices', named, {}, ids)
    assert kept == ids and row['named'] and 'as the call named them' in unit_lines([row])[0]
    kept, row = selection(ws)
    assert kept == ['C1', 'C2', 'CM'] and row['unit'] is None and 'as the template selects them' in unit_lines([row])[0]
    try:
        selection(ws, maps='pooled')
    except ValueError as exc:
        assert 'maps must be one of merged, replicates' in str(exc)
    else:
        raise AssertionError('an unknown maps value is refused')


# ---- the plan says it left measures out only when the call named measures (kept follow-up, stage 2.1) -----------------

def test_a_plan_with_a_reference_pool_step_reports_measures_left_out_only_when_measures_were_named(tmp_path):
    ws = toy_workspace(tmp_path, with_merged_control)
    params = dict(bin_size=50000, classification_mode='replicate_vote', factor_groups={'treatment': ['Treatment']},
                  class_rules=[{'label': 'weakened', 'when': {'factor': 'treatment', 'op': 'gt'}}])
    vote = ['boundary_replicate_vote_classes']   # the replicate vote is its own measure (E4); the paper one locks the paper comparison
    every = ws.explain(query='boundary-replicate-vote-enrichment', params=dict(params, measures=[]))
    assert every['status'] == 'ready', every['receipt'].get('errors')
    assert 'left_out_by_measures' not in every['receipt']['how']['steps']      # no measure named: nothing is left out
    named = ws.explain(query='boundary-replicate-vote-enrichment',
                       params=dict(params, measures=vote))
    assert named['status'] == 'ready', named['receipt'].get('errors')
    assert 'left_out_by_measures' in named['receipt']['how']['steps']
