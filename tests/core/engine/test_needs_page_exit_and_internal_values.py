"""The not-runnable page ends with one exit line and, for a page about one measure, a skeleton of the flow that reads the same
inputs; a missing internal value no call parameter sets is said as a library defect of its measure, and a renamed parameter
that is missing reads "required parameter not given" (I-full items 2 and 3)."""
import json

from hicagent.compiler import caller_errors
from hicagent.mcp_server import SKELETON_MAX, needs_page, own_step_skeleton
from tests.helpers.engine import toy_workspace

LAST = ('Nothing ran. The other parameters resolved (values and the full receipt: detail(run_id={run!r})). To run it: give what '
        'the points above name and send the call again. If that cannot be had on these data, leave this measure out and answer '
        'its part another way: another measure, a switch, or your own script step in a flow (describe(names=["script"]) has a '
        "template); say in the answer what was computed instead and how it differs from the library's method.")


def test_the_not_runnable_page_ends_with_the_one_exit_line_and_a_skeleton_before_it(tmp_path):
    ws = toy_workspace(tmp_path)
    result = ws.compose(['compartment_switching'], params={'between_conditions': ['enabled']}, plan_only=True)
    assert result['status'] == 'needs_input'
    lines = needs_page(result).splitlines()
    assert lines[-1] == LAST.format(run=result['run_id'])
    line = lines[-2]
    assert line.startswith('A script step reads the same inputs: ') and ' Whole step, ready to fill' in line     # item 16: the file
    skeleton = 'A script step reads the same inputs: ' + line.removeprefix('A script step reads the same inputs: ').split(' Whole step', 1)[0]
    assert len(skeleton) <= len('A script step reads the same inputs: ') + 600
    flow = json.loads(skeleton.removeprefix('A script step reads the same inputs: ').removesuffix('…'))
    include, script = flow['steps']
    assert include['include'] == {'measure': 'compartment_switching'} and script['script'].startswith('scripts/')
    assert include['params']['between_conditions'] == '<…>'                                                 # the one still to give
    assert include['params']['bin_size'] == 100000                                                          # a resolved one, by name
    assert 'steps.' not in skeleton


def test_no_skeleton_when_the_page_is_about_several_measures(tmp_path):
    ws = toy_workspace(tmp_path)
    result = ws.compose(['compartment_switching', 'compartment_strength'], params={'between_conditions': ['enabled']}, plan_only=True)
    assert result['status'] == 'needs_input'
    assert 'A script step reads' not in needs_page(result)


def test_a_skeleton_longer_than_the_limit_ends_with_an_ellipsis():
    value = {'composed': {'request': {'measures': ['m']}}, 'errors': [],
             'how': {'params': [{'name': f'p{i}', 'value': list(range(30)), 'from': 'caller'} for i in range(20)]}}
    skeleton = own_step_skeleton(value)
    assert len(skeleton) <= SKELETON_MAX and skeleton.endswith('…') and '"script"' in skeleton      # what fits, then …


DECLARED = {'integration_reference_condition': {'type': ['condition', 'null'], 'default': None, 'dataset_key': 'reference_condition'},
            'compartment_reference_condition': {'type': 'condition', 'dataset_key': 'reference_condition'}}
INCLUDE = {'where': 'steps.integration_full.gene_switch.params.reference_condition', 'what': 'wrong parameter type', 'got': None,
           'expected': 'condition', 'got_type': 'NoneType', 'hint': 'it is NoneType: None'}


def test_a_renamed_parameter_that_is_missing_reads_required_not_wrong_type():
    [error] = caller_errors([dict(INCLUDE)], [], DECLARED, {}, ['Fetal', 'Adult'])
    assert error['where'] == 'params.integration_reference_condition' and error['what'] == 'required parameter not given'
    assert 'steps.' not in json.dumps(error) and 'NoneType' not in json.dumps(error)


def test_a_missing_value_no_call_parameter_sets_is_a_library_defect_of_its_measure():
    steps = [{'id': 'full.sharpness', 'param_refs': {}, 'in': {}, 'params': {}}]
    error = {'where': 'steps.full.sharpness.params.cutoff', 'what': 'wrong parameter type', 'got': None, 'expected': 'float'}
    [out] = caller_errors([error], steps, {}, {}, owners={'full.sharpness': ['boundary_sharpness']}, asked=['boundary_sharpness'])
    assert out == {'where': 'boundary_sharpness', 'what': (
        'an internal value (cutoff) that no call parameter sets is missing; this is a library defect, not something the call '
        'can give. Leave this measure out (see the last line).')}


def test_a_parameter_that_a_call_parameter_binds_is_named_by_it():
    steps = [{'id': 'a.b', 'param_refs': {'cutoff': '$min_score'}, 'in': {}, 'params': {}}]
    error = {'where': 'steps.a.b.params.cutoff', 'what': 'wrong parameter type', 'got': None, 'expected': 'float'}
    [out] = caller_errors([error], steps, {'min_score': {'type': 'float'}}, {}, owners={'a.b': ['m']}, asked=['m'])
    assert out['where'] == 'params.min_score' and out['what'] == 'required parameter not given'


def test_any_other_error_at_a_step_is_said_at_its_measure_without_the_step_path():
    error = {'where': 'steps.full.cnv.infer.references.neoloopfinder', 'what': 'no registered tracks',
             'hint': 'so steps.full.cnv.infer has none; leave the measures that need it out'}
    [out] = caller_errors([error], [], {}, {}, owners={'full.cnv.infer': ['loop_cnv']}, asked=['loop_cnv', 'other'])
    assert out == {'where': 'loop_cnv', 'what': 'no registered tracks', 'hint': 'so loop_cnv has none; leave the measures that need it out'}


def test_a_hint_that_names_a_step_parameter_names_the_call_parameter_that_binds_it():
    steps = [{'id': 'integration_full.gene_switch.placed', 'param_refs': {'value_column': '$gene_value_column'}, 'in': {}, 'params': {}}]
    error = {'where': 'params.gene_value_column', 'what': 'No row has value',
             'hint': 'Choose a populated column with steps.integration_full.gene_switch.placed.params.value_column.'}
    [out] = caller_errors([error], steps, {'gene_value_column': {'type': 'string'}}, {}, owners={}, asked=['m'])
    assert out['hint'] == 'Choose a populated column with params.gene_value_column.'
