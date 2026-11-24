"""A dataset without a default control and a call that gives none: the measures that compare with the control say that
reference_condition is needed (one line, with the conditions to choose from), not a switch that would not bring them
back; a template whose control may be absent (reference_condition: [condition, null]) selects the other conditions."""
from hicagent.compiler import compile_query
from hicagent.composing import generate, request_of
from tests.helpers.engine import toy_workspace


def no_default_control(raw):
    raw['defaults'].pop('reference_condition')


def test_a_measure_that_compares_with_the_control_asks_for_it_not_for_a_switch(tmp_path):
    ws = toy_workspace(tmp_path, no_default_control)
    lib = ws.library()
    query = generate(lib, request_of(['compartment_sign', 'compartment_switching']))['flow']
    errors = compile_query(lib, ws.dataset, ws.store, query, {})['errors']
    asked = [e for e in errors if e['where'] == 'params.reference_condition']
    assert len(asked) == 1 and asked[0]['what'] == 'required parameter not given', errors
    assert asked[0]['options'] == ['Control', 'Treatment']
    assert not [e for e in errors if e.get('what') == 'named measure produces nothing'], errors
    given = compile_query(lib, ws.dataset, ws.store, query, {'reference_condition': 'Control'})['errors']
    assert not [e for e in given if 'reference_condition' in e['where']], given


def test_an_absent_optional_control_selects_the_other_conditions(tmp_path):
    ws = toy_workspace(tmp_path, no_default_control)
    spec = {'select': {'conditions': ['$reference_condition', '$conditions'], 'bin_size': 50000}}
    chosen = ws.dataset.select(spec, {'reference_condition': None, 'conditions': ['Control', 'Treatment']}, ws.store)
    assert len(chosen) == 4


def test_an_include_left_without_its_control_reads_as_the_one_missing_control_line():
    # expression-change-by-switch inside integration-family: the family's control is optional (default null), the
    # include's is a condition; the call gave none and the dataset has no default
    from hicagent.compiler import caller_errors
    errors = [{'where': 'steps.integration_full.gene_switch.params.reference_condition', 'what': 'wrong parameter type',
               'got': None, 'expected': 'condition', 'got_type': 'NoneType', 'hint': 'it is NoneType: None'},
              {'where': 'params.reference_condition', 'what': 'required parameter not given', 'got': None,
               'options': ['Fetal', 'Adult'], 'hint': 'reference_condition is needed (this dataset has no default)'}]
    out = caller_errors(errors, [], {'reference_condition': {'type': ['condition', 'null']}}, {}, ['Fetal', 'Adult'])
    assert len(out) == 1 and out[0]['where'] == 'params.reference_condition'
    assert out[0]['what'] == 'required parameter not given' and out[0]['options'] == ['Fetal', 'Adult']
    assert 'NoneType' not in out[0]['hint']
