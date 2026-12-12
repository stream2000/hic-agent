"""A parameter is explained once for the whole set (the asset set's parameters.yaml) and every measure that has it gets
that text where its own definition leaves it out: the caution, and the text of each value the measure accepts. The
measure's own text wins; a locked parameter is not filled; a set without parameters.yaml still describes."""
import pytest
import yaml

from hicrun import catalog, config
from hicrun.describe import describe, param_entry
from hicrun.ui import blocks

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


def test_parameter_units_apply_to_new_asset_names(assets):
    (assets / 'parameters.yaml').write_text('custom_span: {unit: bp}\n')
    catalog.shared_parameters.cache_clear()
    assert blocks.plain('custom_span', 5000) == 'custom span 5 kb'
    assert blocks.value_said('custom_span', 5000) == '5 kb'
    assert blocks.value_said('counts', 5000) == '5000'


def test_legacy_catalog_keeps_its_reading_and_records_the_rule_source(assets):
    path = assets / 'measures' / 'm.yaml'
    record = {**MEASURE, 'methods': ['depth_dependent_readings']}
    path.write_text(yaml.safe_dump(record))
    assert catalog.measures()[record['name']]['primary_depth'] == 'equal_depth'
    assert str(config.rule_root().parent) in config.assets_text()
    assert config.assets_digest(config.rule_root().parent) in config.assets_text()
    assert blocks.plain('resolution', 10000) == '10 kb'
    assert blocks._display_only('figure')
    # Once a set owns its rules, the method note is just documentation.
    (assets / 'rules').mkdir()
    catalog.measures.cache_clear()
    catalog.shared_parameters.cache_clear()
    assert blocks.plain('resolution', 10000) == 'resolution 10000'
    assert not blocks._display_only('figure')
    assert 'primary_depth' not in catalog.measures()[record['name']]
    assert 'compatibility rules' not in config.assets_text()
