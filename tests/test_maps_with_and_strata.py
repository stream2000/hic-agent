"""A measure whose maps input is read only beside another input (`maps_with`, object_change: objects=) reads no map
without it, and asks for resolution= with it; a measure with a stratum_field parameter gets each sample's stratum
(auto = the registry field that splits the samples), and other measures get nothing (their job keys do not move)."""
import types

import pytest
import yaml

from hicrun import api, catalog, data

RECORD = {'name': 'oc', 'recipe': 'oc.py', 'per': 'group', 'maps_with': 'objects',
          'inputs': {'tables': 'optional: a table', 'objects': 'optional: a BEDPE', 'maps': 'optional, read with objects'},
          'parameters': {'resolution': {'default': None, 'type': 'int'}, 'stratum_field': {'default': 'auto'}}}


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'enz.yaml'
    samples = {f'{c}_{e}': {'condition': c, 'biological_unit': f'{c}_line', 'batch': e,
                            'files': {'cool': {'path': str(tmp_path / f'{c}_{e}.cool'), 'resolutions': [1000]}}}
               for c in ('WT', 'KO') for e in ('E1', 'E2')}
    path.write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'x', 'samples': samples}))
    return data.Dataset('enz', path)


def test_maps_are_read_only_with_objects(ds, tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, 'get', lambda name: ('measure', dict(RECORD)))
    monkeypatch.setattr(api, '_map_uris', lambda *a, **k: (_ for _ in ()).throw(AssertionError('maps read')))
    seen = []
    monkeypatch.setattr(api, 'run_many', lambda jobs, **k: seen.extend(jobs) or (_ for _ in ()).throw(StopIteration()))
    table = tmp_path / 't.tsv'
    table.write_text('a\n')
    with pytest.raises(StopIteration):
        api.measure('oc', ds, tables=[{'label': 'x', 'path': str(table)}])
    assert 'maps' not in seen[0]['inputs'] and seen[0]['params']['resolution'] is None
    with pytest.raises(api.MeasureError, match='give resolution='):
        api.measure('oc', ds, objects=str(table))


def test_stratum_reaches_only_measures_that_declare_it(ds):
    samples = ds.samples()
    params = {'stratum_field': 'auto'}
    of = api._strata_of(RECORD, params, ds, samples)
    assert params['stratum_field'] == 'batch' and {of(s)['stratum'] for s in samples} == {'E1', 'E2'}
    params = {'stratum_field': 'none'}
    assert api._strata_of(RECORD, params, ds, samples)(samples[0]) == {} and params['stratum_field'] == 'none'
    plain = {'name': 'm', 'parameters': {'resolution': {}}}
    assert api._strata_of(plain, {}, ds, samples)(samples[0]) == {}
