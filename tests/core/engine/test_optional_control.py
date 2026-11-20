"""A measure whose control-only output is an add-on plans without the control (absent_control, `control_addons`): the
add-on is left out and named; a measure without the declaration still asks for the control, and so does one whose
point is the comparison (the P(s) ratio). Toy template, nothing runs."""
from tests.helpers.engine import env, operator
from hicagent.compiler import compile_query

CONTROL = {'reference_condition': {'type': 'condition'}}


def template(library, addons):
    library.operators['pairs'] = operator({'matrices': {'type': 'matrix', 'count': {'min': 1}}}, {'table': {'type': 'track'}},
                                          {'result_key': {'type': 'string', 'default': ''}})
    changed = operator({'matrices': {'type': 'matrix', 'count': {'min': 1}}}, {'delta': {'type': 'delta'}},
                       {'result_key': {'type': 'string', 'default': ''}, **CONTROL})
    library.operators['change'] = changed
    return {
        'name': 'composed-toy', 'parameters': {'measures': {'type': 'list[string]', 'default': []}, **CONTROL},
        'inputs': {'matrices': {'type': 'matrix', 'select': {'conditions': ['$reference_condition', 'KD'], 'bin_size': 25_000}}},
        'steps': [{'id': 'pairs', 'operator': 'pairs', 'in': {'matrices': 'matrices'}, 'params': {'result_key': 'enrichment'}},
                  {'id': 'change', 'operator': 'change', 'in': {'matrices': 'matrices'},
                   'params': {'result_key': 'enrichment', 'reference_condition': '$reference_condition'}},
                  {'id': 'ratio', 'operator': 'change', 'in': {'matrices': 'matrices'},
                   'params': {'result_key': 'ratio', 'reference_condition': '$reference_condition'}}],
        'outputs': {'table': {'type': 'track', 'from': 'pairs'}, 'delta': {'type': 'delta', 'from': 'change'},
                    'ratio_delta': {'type': 'delta', 'from': 'ratio'}},
        'measure_outputs': {'enrichment': ['table', 'delta'], 'ratio': ['ratio_delta']},
        **({'control_addons': addons} if addons else {})}


def plan(env, measures, addons):
    library, dataset, store, _ = env
    dataset.defaults = {'bin_size': 25_000}          # no control condition anywhere: the call gives none, nothing supplies it
    return compile_query(library, dataset, store, template(library, addons), params={'measures': measures})


def asks_for_the_control(result):
    return 'reference_condition' in {item['param'] for item in result['needs']}


def test_a_measure_with_a_declared_add_on_plans_without_the_control_and_names_the_add_on_it_leaves_out(env):
    result = plan(env, ['enrichment'], {'enrichment': ['delta']})
    assert not asks_for_the_control(result) and not result['errors']
    assert 'table' in result['outputs'] and 'delta' not in result['outputs']
    [row] = result['skipped']
    assert row['unavailable'] == ['enrichment: output delta (step change)']


def test_a_measure_without_the_declaration_still_asks_for_the_control(env):
    result = plan(env, ['enrichment'], None)
    assert asks_for_the_control(result)


def test_a_declaration_on_another_output_does_not_free_the_measure(env):
    # the add-on list names `table`, which needs nothing; the tied `delta` is still a required output of the measure
    assert asks_for_the_control(plan(env, ['enrichment'], {'enrichment': ['table']}))


def test_a_measure_whose_point_is_the_comparison_asks_even_when_another_measure_declares_an_add_on(env):
    # the P(s)-ratio case: every output of `ratio` needs the control and it declares nothing
    assert asks_for_the_control(plan(env, ['ratio'], {'enrichment': ['delta']}))
    result = plan(env, ['enrichment', 'ratio'], {'enrichment': ['delta']})      # named with a free measure: planned, ratio skipped
    assert not asks_for_the_control(result)
    assert {row['item']: row['unavailable'] for row in result['skipped']} == {
        'enrichment': ['enrichment: output delta (step change)'], 'ratio': ['ratio']}
