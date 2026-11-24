"""The plan's coverage field (stage 2.3-b): one row per asked part with its status, summed from the plan's ledger of
what is and is not produced. Toy plans on the toy library; outcomes only (status, measures, parameters), never wording."""
from hicagent.planner import coverage
from tests.core.engine.test_coverage_keys import (BASIS, ON, SWITCH, compile_toy, one_sample, registry, switch_concept, toy_query)
from tests.helpers.engine import env, operator  # noqa: F401


def parts(result):
    return {row['part']: row for row in result['coverage']}


def states(result, kind):
    return sorted((r['output'] or r['measure'] or r['step'] or '', r['state']) for r in result['coverage_ledger'] if r['kind'] == kind)


def test_every_measure_is_a_part_and_one_planned_with_all_its_outputs_is_planned(env):
    query = toy_query(env[0], [('plain', None), ('other', None)])
    result = compile_toy(env, query)
    rows = parts(result)
    assert list(rows) == ['plain', 'other']
    assert {r['status'] for r in rows.values()} == {'planned'}
    assert rows['plain']['by_measure']['plain']['outputs_planned'] == ['plain_table']
    assert rows['plain']['reason'] is None and rows['plain']['give'] is None
    assert states(result, 'output') == [('other_table', 'produced'), ('plain_table', 'produced')]


def test_a_measure_under_a_switch_that_is_off_is_not_planned_and_gives_the_value_that_plans_it(env):
    switch_concept(env[0], 'plots')
    query = toy_query(env[0], [('plain', None), ('valued', 'plots'), ('supplied', 'sites')],
                      {'plots': {**SWITCH, 'basis': BASIS}, 'sites': dict(SWITCH)})
    result = compile_toy(env, query)
    rows = parts(result)
    assert rows['plain']['status'] == 'planned'
    assert rows['valued']['status'] == 'not_planned' and rows['valued']['give'] == [{'param': 'plots', 'value': '[enabled]'}]
    assert rows['supplied']['status'] == 'not_planned' and rows['supplied']['give'] == [{'param': 'sites', 'value': None}]
    assert {(r['output'], r['state']) for r in result['coverage_ledger'] if r['kind'] == 'output'} == {
        ('plain_table', 'produced'), ('valued_table', 'switch_off'), ('supplied_table', 'switch_off')}
    assert {r['measure'] for r in result['coverage_ledger'] if r['kind'] == 'off'} == {'valued', 'supplied'}


def test_a_measure_with_one_output_produced_and_one_not_is_partial(env):
    query = toy_query(env[0], [('mixed', None)], {'plots': {**SWITCH, 'basis': BASIS}})
    query['outputs']['mixed_extra'] = {'type': 'track', 'from': 'mixed', 'when': '$plots'}
    query['measure_outputs'] = {'mixed': ['mixed_table', 'mixed_extra']}
    result = compile_toy(env, query)
    [row] = result['coverage']
    assert row['status'] == 'partial'
    assert row['by_measure']['mixed']['outputs_planned'] == ['mixed_table']
    assert row['by_measure']['mixed']['outputs_not'] == ['mixed_extra']
    assert row['give'] == [{'param': 'plots', 'value': None}]       # the switch that would plan the rest


def test_a_component_without_its_reference_track_is_not_available(env):
    library = env[0]
    query = toy_query(library, [('plain', None), ('gc_m', 'gc_part')],
                      {'gc_part': {**SWITCH, 'default': ON, 'requires': {'bin_size': 25_000, 'operators': ['pairs']}}})
    library.operators['pairs'].spec['references'] = ['gc']
    result = compile_toy(env, query)
    rows = parts(result)
    assert rows['gc_m']['status'] == 'not_available' and rows['plain']['status'] == 'planned'
    assert states(result, 'component') == [('', 'unavailable_reference')]


def test_one_condition_leaves_the_optional_comparison_output_unmade_and_the_measure_planned(env):
    from tests.core.engine.test_optional_control import one_condition
    result = one_condition(env, ('enrichment',))
    [row] = result['coverage']
    assert row['part'] == 'enrichment' and row['status'] == 'planned'      # the only control-needing output is optional
    assert row['by_measure']['enrichment']['outputs_planned'] == ['table']
    assert row['by_measure']['enrichment']['outputs_not'] == []
    assert row['optional_not_made'] == ['optional output not made: delta needs a control; this dataset has one condition']


def test_a_measure_left_out_of_the_call_is_a_not_asked_row_and_has_no_part(env):
    query = toy_query(env[0], [('plain', None), ('other', None)])
    result = compile_toy(env, query, ['plain'])
    assert list(parts(result)) == ['plain']
    assert states(result, 'left_out') == [('other', 'not_asked')]
    rows = coverage.coverage_rows(coverage.Ledger(), query, {})
    assert [r['part'] for r in rows] == ['plain', 'other']      # a ledger of its own: both measures, nothing known against them


def test_unmet_needs_ledger_rows_and_the_measure_status(env):
    registry(env[0], pair_m={'needs': {'samples': 9}})
    result = compile_toy(env, toy_query(env[0], [('plain', None), ('pair_m', None)]))
    assert states(result, 'unmet') == [('pair_m', 'unmet_need')]
    assert parts(result)['plain']['status'] == 'planned'


def test_a_single_sample_selection_has_switch_and_selection_rows(env):
    one_sample(env)
    query = toy_query(env[0], [('plain', None), ('depth_m', 'same_depth')],
                      {'same_depth': {**SWITCH, 'default': ON, 'depth_match': True}})
    query['inputs']['matrices']['select']['conditions'] = ['KD']
    result = compile_toy(env, query)
    assert states(result, 'switch') == [('', 'single_sample')] and states(result, 'selection') == [('', 'single_sample')]
    assert parts(result)['depth_m']['status'] == 'not_planned'


def test_a_part_that_names_no_measure_of_the_plan_is_not_planned(env):
    query = toy_query(env[0], [('plain', None), ('valued', 'plots')], {'plots': {**SWITCH, 'basis': BASIS}})
    result = compile_toy(env, query)
    from hicagent.planner.coverage import Ledger
    ledger = Ledger()
    ledger.rows = result['coverage_ledger']
    rows = {r['part']: r for r in coverage.coverage_rows(ledger, query, {}, parts=[
        {'part': 'does the loop change?', 'measures': []},
        {'part': 'both', 'measures': ['plain', 'valued']},
        {'part': 'unknown', 'measures': ['nothing']}])}
    assert rows['does the loop change?']['status'] == 'not_planned' and rows['unknown']['status'] == 'not_planned'
    assert rows['both']['status'] == 'partial'
    assert rows['both']['by_measure']['valued']['status'] == 'not_planned'


def test_the_receipt_mirrors_the_coverage_rows_and_the_ledger(tmp_path):
    from tests.core.engine.test_not_produced import QUESTION, flow
    from tests.helpers.engine import toy_workspace
    ws = toy_workspace(tmp_path)
    plan = ws.run(flow=str(flow(tmp_path)), plan_only=True, question=QUESTION)
    receipt = ws.store.read_receipt(plan['run_id'])
    [row] = receipt['coverage']
    assert row['part'] and row['status'] in ('planned', 'partial', 'not_planned', 'not_available')
    assert {r['kind'] for r in receipt['coverage_ledger']} >= {'output'}
    assert plan['coverage'] == receipt['coverage']


def test_default_parts_leave_out_the_measures_the_call_did_not_ask_for_and_a_dropped_depth_draw_is_a_switch(env):
    query = toy_query(env[0], [('plain', None), ('other', None), ('drawn', None)])
    query['outputs']['drawn_depth'] = {'type': 'track', 'from': 'drawn'}
    query['measure_outputs']['drawn'] = ['drawn_table', 'drawn_depth']
    result = compile_toy(env, query, ['plain', 'drawn'])
    assert [r['part'] for r in result['coverage']] == ['plain', 'drawn']
    assert [r['measure'] for r in result['coverage_ledger'] if r['kind'] == 'left_out'] == ['other']


# ---- a measure's summary output (`summary_of`, stage 3) is no asked output -------------------------------------------------

def with_summary(env, entries, when=None, parameters=None):
    """The toy plan with one more step and output per measure: `<m>_summary`, declared `summary_of: <m>`, in no `measure_outputs`."""
    query = toy_query(env[0], entries, parameters)
    for m, _ in entries:
        query['steps'].append({'id': f'{m}_summary', 'operator': 'pairs', 'in': {'matrices': 'matrices'},
                               'params': {'result_key': f'{m}_summary'}})
        query['outputs'][f'{m}_summary'] = {'type': 'track', 'from': f'{m}_summary', 'summary_of': m,
                                            **({'when': when} if when else {})}
    return query


def test_a_summary_output_is_produced_but_is_not_a_ledger_row_or_an_output_of_its_measure(env):
    result = compile_toy(env, with_summary(env, [('plain', None), ('other', None)]))
    assert {'plain_summary', 'other_summary', 'plain_table', 'other_table'} <= set(result['outputs'])
    assert states(result, 'output') == [('other_table', 'produced'), ('plain_table', 'produced')]
    rows = parts(result)
    assert {r['status'] for r in rows.values()} == {'planned'}
    assert rows['plain']['by_measure']['plain']['outputs_planned'] == ['plain_table']


def test_a_summary_output_follows_its_measure_when_the_call_names_measures(env):
    result = compile_toy(env, with_summary(env, [('plain', None), ('other', None)]), ['plain'])
    assert 'plain_summary' in result['outputs'] and 'other_summary' not in result['outputs']
    assert 'plain_table' in result['outputs'] and 'other_table' not in result['outputs']
    assert states(result, 'output') == [('plain_table', 'produced')]
    assert [r['measure'] for r in result['left_out_measures']] == ['other']


def test_a_summary_output_that_is_switched_off_is_no_switch_off_row_and_leaves_the_measure_planned(env):
    switch_concept(env[0], 'plots')
    query = with_summary(env, [('plain', None)], when='$plots', parameters={'plots': {**SWITCH, 'basis': BASIS}})
    result = compile_toy(env, query)
    assert 'plain_summary' not in result['outputs']
    assert states(result, 'output') == [('plain_table', 'produced')]
    assert parts(result)['plain']['status'] == 'planned'
