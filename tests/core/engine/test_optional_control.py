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


# ---- a dataset of one condition (one pooled sample): the control comparison does not apply --------------------------

FILES = 'result/toy_pairs/change.parquet'


def one_condition(env, measures=('enrichment',)):
    library, dataset, store, _ = env
    dataset.conditions = {'KD': {'aliases': []}}
    dataset.samples = {'k1': {'condition': 'KD'}}
    dataset.defaults = {'bin_size': 25_000}
    q = template(library, {'enrichment': ['delta']})
    library.operators['change'].spec['outputs']['delta']['files'] = [FILES]
    return compile_query(library, dataset, store, q, params={'measures': list(measures)})


def receipt_of(result):
    return {'how': {'params': []}, 'switch_scopes': {}, 'delivery_folder': 'result/run', 'outputs': [],
            'expanded': [], 'not_produced': {}, 'coverage_ledger': result['coverage_ledger']}


def test_one_condition_leaves_the_add_on_out_as_not_applicable_without_asking_or_warning(env, tmp_path):
    from hicagent.api import missing_delivers
    result = one_condition(env)
    assert not asks_for_the_control(result) and not result['errors']
    assert 'table' in result['outputs'] and 'delta' not in result['outputs']
    assert result['skipped'] == [] and result['will_not_produce'] == []     # nothing to give, nothing to fix
    assert result['skipped_outputs']['delta'].startswith('not applicable')
    item = {'quantity': 'pair change', 'table': 'toy_pairs/change.tsv', 'columns': [], 'measure': 'enrichment'}
    assert missing_delivers([item], receipt_of(result), tmp_path) == []      # not a missing delivery


def test_with_two_conditions_and_no_control_the_missing_table_names_the_skip_that_left_it_out(env, tmp_path):
    from hicagent.api import missing_delivers
    library, dataset, store, _ = env
    dataset.defaults = {'bin_size': 25_000}
    q = template(library, {'enrichment': ['delta']})
    library.operators['change'].spec['outputs']['delta']['files'] = [FILES]
    result = compile_query(library, dataset, store, q, params={'measures': ['enrichment']})
    [row] = result['skipped']
    assert 'reference_condition' in row['needs']
    item = {'quantity': 'pair change', 'table': 'toy_pairs/change.tsv', 'columns': [], 'measure': 'enrichment'}
    [missing] = missing_delivers([item], receipt_of(result), tmp_path)
    assert missing['why'].startswith('skipped') and 'reference_condition' in missing['why']


def test_a_named_measure_that_is_only_the_comparison_says_it_does_not_apply_to_one_condition(env):
    result = one_condition(env, ('enrichment', 'ratio'))
    [error] = [e for e in result['errors'] if e.get('measure') == 'ratio']
    assert error['what'] == 'measure does not apply'
