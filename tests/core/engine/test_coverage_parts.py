"""The caller's `parts` (stage 2.3-g): the coverage rows follow the parts the caller names, and parts change nothing in
the plan's steps, values or reuse keys. Toy plans; outcomes only (statuses, measures, parameters)."""
import json

import pytest

from hicagent.planner import coverage
from tests.core.engine.test_coverage_keys import (BASIS, ON, SWITCH, compile_toy, switch_concept, toy_query)
from tests.helpers.engine import env, operator  # noqa: F401


def rows_for(result, query, parts):
    return {r['part']: r for r in coverage.rows_of(dict(result, query=query), coverage.check_parts(parts))}


def test_a_part_over_two_measures_one_of_them_off_is_partial_and_gives_the_switch(env):
    switch_concept(env[0], 'plots')
    query = toy_query(env[0], [('plain', None), ('valued', 'plots')], {'plots': {**SWITCH, 'basis': BASIS}})
    result = compile_toy(env, query)
    rows = rows_for(result, query, [{'part': 'does the strength change, and where?', 'measures': ['plain', 'valued']},
                                    {'part': 'where?', 'measures': ['valued']}])
    both = rows['does the strength change, and where?']
    assert both['status'] == 'partial' and both['measures'] == ['plain', 'valued']
    assert both['by_measure']['plain']['status'] == 'planned' and both['by_measure']['valued']['status'] == 'not_planned'
    assert both['give'] == [{'param': 'plots', 'value': '[enabled]'}]
    assert rows['where?']['status'] == 'not_planned'


def test_a_part_naming_no_measure_of_the_plan_is_not_planned(env):
    query = toy_query(env[0], [('plain', None)])
    result = compile_toy(env, query)
    rows = rows_for(result, query, [{'part': 'nothing', 'measures': []}, {'part': 'unknown', 'measures': ['loops']}])
    assert {r['status'] for r in rows.values()} == {'not_planned'}


def test_a_part_on_a_missing_reference_track_is_not_available(env):
    library = env[0]
    query = toy_query(library, [('plain', None), ('gc_m', 'gc_part')],
                      {'gc_part': {**SWITCH, 'default': ON, 'requires': {'bin_size': 25_000, 'operators': ['pairs']}}})
    library.operators['pairs'].spec['references'] = ['gc']
    result = compile_toy(env, query)
    rows = rows_for(result, query, [{'part': 'GC content', 'measures': ['gc_m']}])
    assert rows['GC content']['status'] == 'not_available'


@pytest.mark.parametrize('bad', ['loops', {'part': 'x', 'measures': ['a']}, [{'measures': ['a']}],
                                 [{'part': 'x', 'measures': 'a'}], [{'part': '', 'measures': []}],
                                 [{'part': 'x', 'measures': [1]}], [{'part': 'x', 'measures': [], 'extra': 1}]])
def test_a_shape_that_is_not_a_list_of_part_and_measures_is_a_call_error(bad):
    with pytest.raises(ValueError, match='parts is a list'):
        coverage.check_parts(bad)
    assert coverage.check_parts(None) is None and coverage.check_parts([]) == []


def test_a_part_with_only_its_words_is_accepted_and_names_no_measure():
    """M3: it used to be a call error ("measures or target"); the words alone now ask the catalog for candidates."""
    assert coverage.check_parts([{'part': 'x'}]) == [{'part': 'x', 'measures': []}]


def test_parts_change_nothing_in_steps_params_or_reuse_keys_and_a_bad_shape_is_refused(tmp_path):
    from tests.core.engine.test_not_produced import QUESTION, flow
    from tests.helpers.engine import toy_workspace
    ws = toy_workspace(tmp_path)
    path = str(flow(tmp_path))
    plain = ws.run(flow=path, plan_only=True, question=QUESTION)
    named = ws.run(flow=path, plan_only=True, question=QUESTION,
                   parts=[{'part': 'how many peaks per sample?', 'measures': ['peak-overlap']}])
    a, b = (ws.store.read_receipt(r['run_id']) for r in (plain, named))
    key = lambda r: [(s['id'], s.get('operator'), s['params'], s.get('reuse_key')) for s in r['expanded']]
    assert key(a) == key(b) and a['how']['params'] == b['how']['params'] and a['plan_identity'] == b['plan_identity']
    assert a['coverage_ledger'] == b['coverage_ledger']
    assert [r['part'] for r in b['coverage']] == ['how many peaks per sample?'] and a['coverage'] != b['coverage']
    with pytest.raises(ValueError, match='parts is a list'):
        ws.run(flow=path, plan_only=True, question=QUESTION, parts='peaks')


def test_a_composed_plan_with_parts_naming_only_asked_measures_has_the_same_steps_params_and_reuse_keys(tmp_path):
    """Pinned before 2.3b narrows it: a part that only names measures the call already asks for changes nothing in the
    plan (stage 2.3b-T1: parts that carry a target or add a measure may change it; these never do)."""
    from tests.helpers.engine import toy_workspace
    ws = toy_workspace(tmp_path)
    params = {'chroms': ['chrA'], 'registered_sample_loops': []}
    plain = ws.compose(['loop_count_per_sample'], params=params, plan_only=True)
    named = ws.compose(['loop_count_per_sample'], params=params, plan_only=True,
                       parts=[{'part': 'how many loops per sample?', 'measures': ['loop_count_per_sample']}])
    assert plain['status'] == 'completed' == named['status'], (plain.get('errors'), named.get('errors'))
    a, b = (ws.store.read_receipt(r['run_id']) for r in (plain, named))
    key = lambda r: sorted((s['id'], s.get('operator'), json.dumps(s['params'], sort_keys=True, default=str), s.get('reuse_key'))
                           for s in r['expanded'])
    assert key(a) == key(b) and a['how']['params'] == b['how']['params'] and a['plan_identity'] == b['plan_identity']
    assert a['coverage_ledger'] == b['coverage_ledger']
