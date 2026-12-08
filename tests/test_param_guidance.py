"""A parameter is explained once for the whole set (the asset set's parameters.yaml) and every measure that has it gets
that text where its own definition leaves it out: the caution, and the text of each value the measure accepts. The
measure's own text wins; a locked parameter is not filled; a set without parameters.yaml still describes."""
import pytest
import yaml

from hicrun import catalog, config
from hicrun.describe import describe, param_entry

SHARED = {'chroms': {'says': 'shared caution',
                     'alternatives': {'all': 'shared all', 'autosomes+X': 'shared X', 'never_declared': 'unused'}},
          'weight': {'alternatives': {'NONE': 'shared NONE'}}}
MEASURE = {'name': 'm', 'title': 'M', 'says': 's', 'recipe': 'm.py', 'per': 'sample', 'inputs': {'map': 'the map'},
           'parameters': {
               'chroms': {'default': 'autosomes', 'choices': ['autosomes', 'autosomes+X', 'all'], 'level': 'question',
                          'source': 'own source', 'alternatives': {'all': 'own all'}},
               'weight': {'default': 'weight', 'level': 'convention', 'source': 'ICE', 'alternatives': {'NONE': None}},
               'distance': {'default': 500, 'choices': [100, 500, 1000], 'level': 'convention', 'source': 'scale'},
               'mode': {'default': 'a', 'choices': ['a', 'b'], 'level': 'convention', 'source': 'x'},
               'locked_chroms': {'default': 'autosomes', 'level': 'locked', 'source': 'fixed'}}}


@pytest.fixture
def assets(tmp_path, monkeypatch):
    (tmp_path / 'measures').mkdir()
    (tmp_path / 'queries').mkdir()
    (tmp_path / 'recipes').mkdir()
    (tmp_path / 'measures' / 'm.yaml').write_text(yaml.safe_dump(MEASURE))
    monkeypatch.setenv('HICRUN_ASSETS', str(tmp_path))
    for f in (config.config, catalog.measures, catalog.queries, catalog.shared_parameters):
        f.cache_clear()
    yield tmp_path
    for f in (config.config, catalog.measures, catalog.queries, catalog.shared_parameters):
        f.cache_clear()


def _write_shared(root):
    (root / 'parameters.yaml').write_text(yaml.safe_dump(SHARED))
    catalog.shared_parameters.cache_clear()


def test_shared_text_fills_declared_values_and_own_text_wins(assets):
    _write_shared(assets)
    spec = MEASURE['parameters']
    chroms = param_entry('chroms', spec['chroms'])
    assert chroms['says'] == 'shared caution' and chroms['source'] == 'own source'
    assert dict(chroms['alternatives']) == {'all': 'own all', 'autosomes+X': 'shared X'}   # only values it accepts
    assert dict(param_entry('weight', spec['weight'])['alternatives']) == {'NONE': 'shared NONE'}
    assert param_entry('distance', spec['distance'])['alternatives'] == []        # numbers stay in the choices list
    assert param_entry('mode', spec['mode'])['alternatives'] == [('b', None)]      # an unexplained value is visible
    locked = param_entry('chroms', {**spec['locked_chroms'], 'choices': ['autosomes', 'all']})
    assert locked['says'] is None and locked['alternatives'] == [('all', None)]


def test_question_parameters_print_once_with_their_options(assets):
    _write_shared(assets)
    page = describe('m', detail=True)
    assert page.count('shared X') == 1 and page.count('own all') == 1


def test_a_set_without_shared_definitions_still_describes(assets):
    assert catalog.shared_parameters() == {}
    assert param_entry('weight', MEASURE['parameters']['weight'])['alternatives'] == [('NONE', None)]
    assert describe('m', detail=True)
