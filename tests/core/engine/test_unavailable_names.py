"""A skipped step names what it leaves unavailable at the level lost: the output (and step) of a measure whose other
outputs are delivered, the whole measure only when nothing of it is produced. Toy template, nothing runs."""
from tests.helpers.engine import env, operator
from hicagent.compiler import compile_query

SKIP = {'objects': ['matrices'], 'at_least': 99, 'otherwise': 'skip', 'what': 'matrices', 'fix': 'give more samples'}


def template(library):
    library.operators['pairs'] = operator({'matrices': {'type': 'matrix', 'count': {'min': 1}}}, {'table': {'type': 'track'}},
                                          {'result_key': {'type': 'string', 'default': ''}})
    changed = operator({'matrices': {'type': 'matrix', 'count': {'min': 1}}}, {'delta': {'type': 'delta'}},
                       {'result_key': {'type': 'string', 'default': ''}})
    changed.spec['preconditions'] = [SKIP]
    library.operators['change'] = changed
    return {
        'name': 'toy', 'parameters': {'measures': {'type': 'list[string]', 'default': []}},
        'inputs': {'matrices': {'type': 'matrix', 'select': {'conditions': ['Control', 'KD'], 'bin_size': 25_000}}},
        'steps': [{'id': 'pairs', 'operator': 'pairs', 'in': ['matrices'], 'params': {'result_key': 'enrichment'}},
                  {'id': 'change', 'operator': 'change', 'in': ['matrices'], 'params': {'result_key': 'enrichment'}},
                  {'id': 'solo', 'operator': 'change', 'in': ['matrices'], 'params': {'result_key': 'solo'}}],
        'outputs': {'table': {'type': 'track', 'from': 'pairs'}, 'delta': {'type': 'delta', 'from': 'change'},
                    'alone': {'type': 'delta', 'from': 'solo'}},
        'measure_outputs': {'enrichment': ['table', 'delta'], 'solo': ['alone']}}


def test_a_measure_with_one_output_left_out_names_the_output_and_a_wholly_skipped_measure_names_itself(env):
    library, dataset, store, _ = env
    result = compile_query(library, dataset, store, template(library), params={'measures': ['enrichment', 'solo']})
    rows = {row['item']: row for row in result['skipped']}
    assert rows['enrichment']['unavailable'] == ['enrichment: output delta (step change)']
    assert rows['solo']['unavailable'] == ['solo']
    assert 'table' in result['outputs'] and 'delta' not in result['outputs']
