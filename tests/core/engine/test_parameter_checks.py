"""C-COMP-3: parameters are checked when the plan compiles. Unknown, mistyped and region/locus values are refused with
the value given and what is accepted instead (nothing is computed), all type errors of a call come back together, and
no template declares a parameter nothing reads."""
from copy import deepcopy
from pathlib import Path

import pytest

from hicagent import open_workspace
from hicagent.compiler import compile_query, region_parts
from hicagent.library.load import load
from hicagent.param_use import reads, unread
from tests.helpers.engine import env


from tests.helpers.library import SET  # the library tree: core + lab + the test set


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('param-checks')
    return open_workspace('toy', root=tmp / 'ws')


def stop(ws, **params):
    out = ws.run('compartment-stratified-domains', params=params, plan_only=True)
    assert out['status'] == 'needs_input'
    return {e['where']: e for e in out['errors']}


def test_no_template_declares_a_parameter_nothing_reads():
    assert unread(load(SET).queries) == {}


def test_a_switch_an_include_fixes_off_reads_nothing_below_it():
    templates = {
        'child': {'parameters': {'genes': {'type': 'list[string]'}, 'flank': {'type': 'int'}, 'size': {'type': 'int'}},
                  'inputs': {'degs': {'type': 'gene_set'}},
                  'steps': [{'id': 'g', 'operator': 'x', 'when': '$genes', 'in': {'d': 'degs'}, 'params': {'f': '$flank'}},
                            {'id': 'h', 'operator': 'y', 'in': {}, 'params': {'s': '$size'}}]},
        'top': {'parameters': {'gene_sets': {'type': 'list[string]'}, 'flank': {'type': 'int'}, 'size': {'type': 'int'},
                               'chroms': {'type': 'list[string]'}},
                'inputs': {'degs': {'type': 'gene_set', 'select': {'external_sets': '$gene_sets'}}},
                'steps': [{'include': 'child', 'as': 'c', 'bind': {'degs': 'degs'}, 'params': {'genes': []}}]},
    }
    # flank and the degs input are read only under genes, which the include fixes to []; size is inherited and read
    assert unread(templates)['top'] == ['gene_sets', 'flank', 'chroms']
    templates['top']['steps'][0]['params'] = {'genes': '$gene_sets'}
    read, slots = reads('top', templates)
    assert read >= {'gene_sets', 'flank', 'size'} and 'chroms' not in read and slots == {'degs'}


def test_region_and_locus_texts():
    assert region_parts('chr18:20,000,000-25,000,000', 'region') == ('chr18', 20000000, 25000000)
    assert region_parts('18', 'region') == ('18', None, None)
    assert region_parts('', 'region') == ()
    assert region_parts('chr18', 'locus') is None
    assert region_parts('chr18:5-1', 'region') is None


def test_a_region_or_locus_parameter_of_the_wrong_form_is_a_type_error(env):
    library, dataset, store, _ = env
    query = deepcopy(library.queries['small'])
    query['parameters'] = {'view': {'type': 'region'}, 'viewpoint': {'type': 'locus'}}
    result = compile_query(library, dataset, store, query, {'view': 'chr1:9-2', 'viewpoint': 'chr1'}, {'matrices': ['mat-c1']})
    wrong = {e['where']: e for e in result['errors'] if e['what'] == 'wrong parameter type'}
    assert wrong['params.view']['got'] == 'chr1:9-2' and wrong['params.viewpoint']['got'] == 'chr1'
    assert not compile_query(library, dataset, store, query, {'view': 'chr1', 'viewpoint': 'chr1:5-9'},
                             {'matrices': ['mat-c1']})['errors']


def test_all_type_errors_of_a_call_come_back_together_with_usable_field_paths(env):
    library, dataset, store, _ = env
    library.operators['score'].spec['params']['groups'] = {'type': 'mapping'}
    child = deepcopy(library.queries['small'])
    child['parameters'] = {'settings': {'type': 'mapping'}}
    child['steps'][0]['params'] = {'window': 'bad', 'groups': 'bad'}
    library.queries['typed_module'] = child
    script = library.root / 'typed.py'
    script.write_text('def run(*args): raise AssertionError("must not execute")\n')
    query = dict(name='types', parameters={}, inputs={}, outputs={}, steps=[
        {'as': 'module', 'include': 'typed_module', 'params': {'settings': 'bad'}, 'bind': {'matrices': 'matrices'}},
        {'id': 'script', 'script': str(script), 'in': {}, 'inputs': {}, 'outputs': {},
         'parameters': {'config': {'type': 'mapping'}}, 'params': {'config': 'bad'}}])
    result = compile_query(library, dataset, store, query)
    errors = {e['where']: e for e in result['errors'] if e['what'] == 'wrong parameter type'}
    assert set(errors) == {'steps.module.params.settings', 'steps.module.score.params.window',
                           'steps.module.score.params.groups', 'steps.script.params.config'}
    for error in errors.values():
        assert error['got'] == 'bad' and error['got_type'] == 'str' and error['expected'] in ('mapping', 'int')


def test_a_mistyped_value_is_refused_with_what_was_given_and_the_type_expected(ws):
    errors = stop(ws, chroms='chrA', bin_size='big')
    assert errors['params.chroms']['got'] == 'chrA' and errors['params.chroms']['expected'] == 'list[string]'
    assert errors['params.bin_size']['got'] == 'big' and errors['params.bin_size']['expected'] == 'int'


def test_an_unknown_parameter_is_refused_before_anything_is_computed(ws):
    out = ws.run('compartment-stratified-domains', params={'nope': 1, 'chroms': ['chrA']})
    assert out['status'] == 'needs_input'
    assert 'params.nope' in {e['where'] for e in out['errors']}
    assert not ws.store.read_receipt(out['run_id'])['steps']


def test_an_unknown_condition_is_refused_with_the_registered_ones(ws):
    error = stop(ws, reference_condition='Ctrl')['params.reference_condition']
    assert error['got'] == 'Ctrl' and sorted(error['options']) == ['Control', 'Treatment']
