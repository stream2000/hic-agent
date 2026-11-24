"""What a parameter takes and what a measure answers (stage 2.3b-b, measure_schema.takes_problems / answers_problems): a concept's
`takes:` names a known target type and form, the form fits the concept's type, a measure's `answers:` is a type some parameter
takes or a positional table scopes, and no parameter of a readings axis takes a target. The library refuses each planted breakage."""
import yaml

from hicagent.measure_schema import answers_problems, takes_of, takes_problems
from tests.core.engine.test_measure_schema import load_copy

CONCEPTS = {
    'regions_p': {'name': 'regions_p', 'type': 'list[string]', 'unit': 'region', 'takes': {'region': 'regions', 'domain': 'regions'}},
    'point_p': {'name': 'point_p', 'type': 'string', 'takes': {'element': 'point'}},
    'span_p': {'name': 'span_p', 'type': 'string', 'takes': {'element': {'span': {'flank': 2000000}}}},
    'between': {'name': 'between', 'type': 'list[condition]', 'takes': {'contrast': 'conditions'}},
    'plain': {'name': 'plain', 'type': 'int'},
}


def test_a_well_formed_takes_has_no_problem_and_is_read_as_form_and_options():
    assert takes_problems(CONCEPTS) == []
    assert takes_of(CONCEPTS['span_p']) == {'element': ('span', {'flank': 2000000})}
    assert takes_of(CONCEPTS['regions_p']) == {'region': ('regions', {}), 'domain': ('regions', {})} and takes_of(CONCEPTS['plain']) == {}


def test_a_takes_names_a_known_type_a_known_form_and_a_form_that_fits_the_type_of_both_sides():
    def bad(**concept):
        return takes_problems({'x': {'name': 'x', 'type': 'string', **concept}})
    assert any('the target types are' in p for p in bad(takes={'place': 'point'}))
    assert any('the forms are' in p for p in bad(takes={'element': 'blob'}))
    assert any('not conditions' in p or 'is taken as' in p for p in bad(takes={'element': 'conditions'}))
    assert any('does not fit a parameter of type' in p for p in bad(type='int', takes={'element': 'point'}))
    assert any('does not fit a parameter of type' in p for p in bad(type='string', takes={'contrast': 'conditions'}))
    assert any('a map of target type to form' in p for p in bad(takes=['region']))
    assert any('only span takes options' in p for p in bad(takes={'element': {'point': {'flank': 3}}}))
    assert any('only span takes options' in p for p in bad(takes={'element': {'span': {'margin': 3}}}))


def measure(answers, delivers=(), readings=None):
    m = {'answers': answers, 'cost': 'cheap', 'delivers': list(delivers)}
    if readings:
        m['readings'] = readings
    return m


def problems(m, entries=('regions_p',)):
    return answers_problems('measures/m', m, {k: {} for k in entries}, CONCEPTS)


def test_a_measure_answers_what_a_parameter_takes_or_a_positional_table_scopes():
    assert problems(measure(['region', 'domain'])) == []
    positional = {'table': 'b/t.tsv', 'columns': ['chrom', 'start', 'end', 'value']}
    assert problems(measure(['element']), entries=()) != []
    assert problems(measure(['element', 'region', 'domain'], [positional]), entries=()) == []
    assert any('answers contrast' in p for p in problems(measure(['contrast'], [positional])))   # scope never answers a contrast
    assert any('answers element' in p for p in problems(measure(['element'])))                    # regions_p takes region/domain only


def test_a_measure_that_answers_a_type_declares_its_cost_class_and_it_is_a_known_one():
    m = measure(['region'])
    m.pop('cost')
    assert any('declares its cost' in p for p in problems(m))
    assert any('cost is one of' in p for p in problems({**measure(['region']), 'cost': 'free'}))


def test_answers_is_a_list_of_known_types():
    for bad in ([], 'region', ['place']):
        assert any('answers is a list of target types' in p for p in problems(measure(bad)))


def test_a_parameter_of_a_readings_axis_never_takes_a_target():
    axes = {'view': {'options': [{'name': 'a', 'sets': {'regions_p': ['x']}}, {'name': 'b', 'sets': {'plain': 3}}]}}
    assert any('a parameter of a readings axis never takes one' in p for p in problems({'delivers': [], 'readings': axes}))
    axes = {'view': {'options': [{'name': 'a', 'sets': {'plain': 1}}, {'name': 'b', 'sets': {'plain': 3}}]}}
    assert problems({'delivers': [], 'readings': axes}) == []


def test_a_library_with_a_planted_breakage_does_not_load(tmp_path):
    def change(repo):
        path = repo / 'sets/core/vocabulary/concepts/contact_regions.yaml'
        c = yaml.safe_load(path.read_text())
        c['takes'] = {'region': 'point'}                  # a list parameter cannot take a single point
        path.write_text(yaml.safe_dump(c, sort_keys=False))
    error = load_copy(tmp_path, change)
    assert 'vocabulary/concepts/contact_regions: takes.region: form point does not fit a parameter of type list[string]' in error


def test_a_library_with_an_answers_no_parameter_takes_does_not_load(tmp_path):
    def change(repo):
        path = repo / 'sets/core/measures/region_contact_counts.yaml'
        m = yaml.safe_load(path.read_text())
        m['answers'] = ['contrast']
        path.write_text(yaml.safe_dump(m, sort_keys=False))
    error = load_copy(tmp_path, change)
    assert 'measures/region_contact_counts: answers contrast' in error


def test_a_takes_may_need_a_control_and_nothing_else_beyond_a_span_flank():
    def concept(options):
        return {'x': {'name': 'x', 'type': 'list[string]', 'takes': {'domain': {'regions': options}}}}
    assert takes_problems(concept({'needs': 'control'})) == []
    assert takes_of(concept({'needs': 'control'})['x']) == {'domain': ('regions', {'needs': 'control'})}
    assert any('needs is control' in p for p in takes_problems(concept({'needs': 'treated'})))
    assert any('only span takes options' in p for p in takes_problems(concept({'flank': 3})))
