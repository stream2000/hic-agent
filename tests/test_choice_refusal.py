"""A value outside a parameter's choices is refused with the default and each value's when-to-use text."""
import pytest

from hicrun import api, catalog, result as rs


def test_refusal_names_each_value():
    record = {'name': 'm', 'parameters': {'view': {'default': 'arms', 'choices': ['arms', 'chrom'], 'level': 'convention',
                                                   'source': 'per arm', 'alternatives': {'chrom': 'when arms are unknown'}}}}
    with pytest.raises(api.MeasureError) as err:
        catalog.resolve_params(record, {'view': 'genome'})
    text = str(err.value)
    assert "view='genome' is not one of ['arms', 'chrom']" in text
    assert "'arms' (default): per arm" in text and "'chrom': when arms are unknown" in text


def test_query_refuses_before_any_step(monkeypatch):
    record = {'name': 'q', 'parameters': {'split_half': {'default': 'auto', 'choices': ['auto', 'all', 'none'],
                                                         'level': 'convention', 'source': 'auto = one-unit conditions',
                                                         'alternatives': {'none': 'off'}}}}
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('query', record))
    monkeypatch.setattr(api.catalog, 'query_code', lambda rec: (_ for _ in ()).throw(AssertionError('query ran')))
    with pytest.raises(api.MeasureError, match="split_half='some' is not one of"):
        api.query('q', object(), split_half='some')


def test_a_map_given_by_keyword_is_refused_saying_maps_come_from_the_samples(monkeypatch):
    # a map-reading measure called with map={label: cooler}: the refusal named only the parameters
    record = {'name': 'm', 'recipe': 'm', 'inputs': {'map': 'cooler URI'},
              'parameters': {'regions': {'default': [], 'level': 'question', 'source': 'the question'}}}
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', record))
    with pytest.raises(api.MeasureError) as e:
        api.measure('m', None, map={'a': 'a.cool'}, regions=['chr1:0-10'])
    text = str(e.value)
    assert 'map is not given by keyword' in text and 'samples=[...]' in text and "'files': {'cool'" in text
    assert 'unknown parameter' not in text


def test_a_combination_the_recipe_cannot_read_is_refused_at_the_call(monkeypatch):
    # open_chromatin_index distal_scope=cis with no local_distance_bp failed in every job; refuse: says it at the call
    record = {'name': 'm', 'recipe': 'm', 'inputs': {'map': 'cooler URI'},
              'parameters': {'scope': {'default': 'genome', 'level': 'convention', 'source': 's'},
                             'local_bp': {'default': None, 'type': 'int', 'level': 'question', 'source': 's'}},
              'refuse': [{'when': 'scope == cis and local_bp == None', 'say': 'scope=cis needs local_bp: pass  local_bp=20000000'}]}
    rs.check_record(record)
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', record))
    monkeypatch.setattr(api, '_inputs_at', lambda *a: (_ for _ in ()).throw(AssertionError('went past the call')))
    with pytest.raises(api.MeasureError, match=r'^m: scope=cis needs local_bp: pass local_bp=20000000$'):
        api.measure('m', None, scope='cis')
    assert rs.refused(record, {'scope': 'cis', 'local_bp': 5}) is None
    assert rs.refused(record, {'scope': 'genome', 'local_bp': None}) is None
    with pytest.raises(rs.AssetError, match=r'refuse\[0\]\.when'):
        rs.check_record({**record, 'refuse': [{'when': 'nothing == cis', 'say': 'x'}]})


def test_a_name_that_is_not_a_condition_is_refused_with_each_condition_and_its_samples(tmp_path):
    import yaml
    from hicrun.data import Dataset
    reg = tmp_path / 'r.yaml'
    reg.write_text(yaml.safe_dump({'samples': {'line_wt': {'condition': 'WT'}, 'line_delA': {'condition': 'ΔA'},
                                               'line_delA2': {'condition': 'ΔA'}}}, allow_unicode=True))
    ds = Dataset('d', reg)
    with pytest.raises(api.MeasureError) as err:
        api.compare({'line_wt': 1.0, 'line_delA': 2.0, 'line_delA2': 2.5}, ds, reference='WT', conditions=['delA'])
    assert "compare: conditions='delA' is not a condition of d" in str(err.value), err.value
    assert 'ΔA (line_delA, line_delA2); WT (line_wt)' in str(err.value), err.value
