"""A measure's `readings:` are named axes (the choices a conclusion can rest on), each with two or more declared readings
(measure_schema.readings_problems, DESIGN-READINGS §2.1). The library refuses an axis that cannot be planned from: no or two
defaults, a parameter the measure does not have or a value the concept does not offer, a table the measure does not deliver,
a reading computed beside the primary that no parameter or step can compute there, one parameter in two axes."""
from copy import deepcopy

import yaml

from hicagent.measure_schema import readings_problems
from tests.core.engine.test_measure_schema import load_copy

ENTRIES = {'window': {'level': 'runtime_slot'}, 'view': {'level': 'runtime_slot'}}
CONCEPTS = {'saddle_groupings': {'type': 'list[string]', 'switch': True, 'choices': [['shared'], ['own'], ['shared', 'own']]},
            'window': {'type': 'int', 'list': 'windows'}, 'view': {'type': 'string', 'choices': ['arms', 'chrom']}}
DELIVERS = [{'table': 'saddle/strength.tsv', 'columns': ['sample', 'metric', 'value']},
            {'table': 'saddle_own_e1/strength.tsv', 'columns': ['sample', 'metric', 'value']}]
SOURCE = {'library': 'a choice of the library'}


def option(name, **fields):
    return {'name': name, 'says': f'the {name} reading', 'sets': {}, 'source': SOURCE, 'cost': 'none', **fields}


def measure(**axis):
    one = {'kind': 'school', 'says': 'whose E1 groups the bins',
           'options': [option('shared', default=True, sets={'saddle_groupings': 'shared'}),
                       option('own', sets={'saddle_groupings': 'own'}, cost='moderate', computed='beside')]}
    one.update(axis)
    return {'delivers': deepcopy(DELIVERS), 'switches': ['saddle_groupings'], 'readings': {'e1_grouping': one}}


def problems(m):
    return readings_problems('measures/m', m, ENTRIES, CONCEPTS, None)


def test_a_well_formed_axis_has_no_problem_and_a_measure_without_readings_has_none():
    assert problems(measure()) == []
    assert problems({'delivers': []}) == []


def test_exactly_one_option_of_an_axis_is_the_default():
    m = measure()
    m['readings']['e1_grouping']['options'][1]['default'] = True
    assert any('exactly one option is the default' in p for p in problems(m))
    m['readings']['e1_grouping']['options'][0].pop('default')
    m['readings']['e1_grouping']['options'][1].pop('default')
    assert any('exactly one option is the default' in p for p in problems(m))


def test_an_axis_needs_a_known_kind_two_options_and_unique_names():
    assert any('kind is one of' in p for p in problems(measure(kind='taste')))
    m = measure()
    m['readings']['e1_grouping']['options'] = m['readings']['e1_grouping']['options'][:1]
    assert any('two or more readings' in p for p in problems(m))
    m = measure()
    m['readings']['e1_grouping']['options'][1]['name'] = 'shared'
    assert any('its own name' in p for p in problems(m))


def test_a_switch_the_measure_turns_on_counts_as_a_parameter_an_option_can_set():
    m = measure()
    assert problems(m) == []                                  # a vocabulary switch a measure's fragment reads
    m['readings']['e1_grouping']['options'][1]['sets'] = {'saddle_groups': 38}
    m['readings']['e1_grouping']['options'][1].pop('computed')
    assert any('sets.saddle_groups is no parameter or switch of this measure' in p for p in problems(m))   # neither


def test_what_an_option_sets_is_a_declared_parameter_and_one_of_the_concepts_choices():
    m = measure()
    m['readings']['e1_grouping']['options'][1]['sets'] = {'no_such_parameter': 'own'}
    assert any('sets.no_such_parameter is no parameter or switch of this measure' in p for p in problems(m))
    m = measure()
    m['readings']['e1_grouping']['options'][1]['sets'] = {'saddle_groupings': 'neither'}
    assert any("sets.saddle_groupings 'neither' is not one of its choices" in p for p in problems(m))


def test_a_reading_computed_beside_is_not_expensive_and_sets_nothing_or_a_list_parameter():
    m = measure()
    m['readings']['e1_grouping']['options'][1]['cost'] = 'expensive'
    assert any('an expensive reading is listed' in p for p in problems(m))
    m = measure()
    m['readings']['e1_grouping']['options'][1]['sets'] = {'view': 'arms'}   # a string parameter: one value per run
    assert any('computed beside needs a list parameter' in p for p in problems(m))
    m = measure()
    m['readings']['e1_grouping']['options'][1]['sets'] = {}                  # written by the primary step: form (a)
    assert problems(m) == []
    m = measure()
    m['readings']['e1_grouping']['options'][1].pop('computed')               # listed: any parameter
    m['readings']['e1_grouping']['options'][1]['sets'] = {'view': 'arms'}
    assert problems(m) == []


def test_an_option_has_no_rows_of_its_own():
    """The summary rows are the card's numbers (S3-20): an option that still lists `rows` is refused."""
    m = measure()
    m['readings']['e1_grouping']['options'][1]['rows'] = {'table': 'saddle_own_e1/strength.tsv', 'value': 'value'}
    assert "measures/m: readings.e1_grouping.options.own: unknown fields ['rows']" in problems(m)


def test_two_axes_may_not_set_the_same_parameter():
    m = measure()
    m['readings']['again'] = deepcopy(m['readings']['e1_grouping'])
    assert any('one axis per parameter' in p for p in problems(m))


def test_every_option_names_a_source_and_a_cost():
    m = measure()
    m['readings']['e1_grouping']['options'][1].pop('source')
    m['readings']['e1_grouping']['options'][1].pop('cost')
    found = problems(m)
    assert any('source is required' in p for p in found) and any('cost is one of' in p for p in found)


def test_a_library_whose_measure_has_a_bad_axis_does_not_load(tmp_path):
    def change(repo):
        path = repo / 'sets/core/measures/boundary_count_change.yaml'
        m = yaml.safe_load(path.read_text())
        m['readings'] = {'window_size': {'kind': 'sensitivity', 'says': 'the insulation window', 'options': [option('w200k')]}}
        path.write_text(yaml.safe_dump(m, sort_keys=False))
    error = load_copy(tmp_path, change)
    assert 'measures/boundary_count_change: readings.window_size: options lists two or more readings' in error
