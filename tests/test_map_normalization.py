"""How a sample's stored values are normalized (its record's `map_normalization`, else the registration's
`defaults.map_normalization`) reaches the measure's job as the field `map_normalization`; a
sample without it keeps its job and key."""
import hashlib
import json
import types

import pytest
import yaml

from hicrun import catalog, config, data, run

PY = {'local': 'py.sif', 'sha256': 'abc', 'size': 10, 'python': '/usr/bin/python3'}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    assets, images, work, refs = tmp_path / 'assets', tmp_path / 'images', tmp_path / 'work', tmp_path / 'refs'
    (assets / 'recipes').mkdir(parents=True)
    images.mkdir()
    refs.mkdir()
    (assets / 'recipes' / 'plain.py').write_text('pass\n')
    (images / 'py.sif').write_bytes(b'x' * 10)
    table = tmp_path / 'table.tsv'
    table.write_text('a\n')
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(config, 'references', lambda: refs)
    monkeypatch.setattr(catalog, 'images', lambda: {'py': dict(PY)})
    monkeypatch.setattr(catalog, 'get', lambda name: ('measure', {'name': name, 'recipe': 'plain.py'}))
    monkeypatch.delenv('HICRUN_GPU', raising=False)

    def fake_run(argv, stdout=None, **kwargs):
        job = json.loads(open(argv[-1]).read())
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {}, 'facts': {}, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)

    def dataset(name, **record):
        path = tmp_path / f'{name}.yaml'
        path.write_text(yaml.safe_dump({'schema_version': 1, **record}))
        return data.Dataset(name, path)

    return types.SimpleNamespace(assets=assets, table=table, dataset=dataset)


def _key_before(recipe, image_name, inputs, params, references):
    """The job key before the field existed (core 2e9a7a6af: no heavy step, backend, interpreter or nuclear list)."""
    code = {'recipe': hashlib.sha256(recipe.read_bytes()).hexdigest(),
            'helpers': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in run._helpers(recipe)}}
    identity = {**code, 'image': catalog.images()[image_name]['sha256'],
                'inputs': json.loads(json.dumps(inputs, default=str)),
                'files': sorted(run._file_identity(p) for p in set(run._paths_in(inputs)) | set(run._paths_in(references))),
                'params': params, 'references': {k: str(v) for k, v in references.items()}}
    return hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()[:16]


def test_without_map_normalization_the_job_and_key_stay(lab):
    ds = lab.dataset('hela', assembly='hg38', defaults={'bin_size': 50000}, samples={'A': {'condition': 'c'}})
    assert ds.sample('A').map_normalization() is None
    recipe = lab.assets / 'recipes' / 'plain.py'
    inputs, params = {'table': str(lab.table)}, {'n': 1}
    key, identity = run.job_key(recipe, 'py', inputs, params, {}, map_normalization=ds.sample('A').map_normalization())
    assert key == _key_before(recipe, 'py', inputs, params, {}) and 'map_normalization' not in identity
    assert run.job_key(recipe, 'py', inputs, params, {}, map_normalization='')[0] == key
    result = run.run_job('m', 's', 'plain.py', inputs, params, {}, image_name='py')
    assert result.folder.name == f's-{key}'
    assert 'map_normalization' not in json.loads((result.folder / 'job.json').read_text())


def test_registration_defaults_reach_the_job_and_its_key(lab):
    """galazka2016 writes `defaults: map_normalization: NONE`; a sample's own value wins."""
    ds = lab.dataset('nc', assembly='NC12', defaults={'map_normalization': 'NONE'},
                     samples={'A': {'condition': 'c'}, 'B': {'condition': 'c', 'map_normalization': 'KR'}})
    assert ds.sample('A').map_normalization() == 'NONE' and ds.sample('B').map_normalization() == 'KR'
    inputs, params = {'table': str(lab.table)}, {'n': 1}
    plain = run.run_job('m', 's', 'plain.py', inputs, params, {}, image_name='py')
    given = run.run_job('m', 's', 'plain.py', inputs, params, {}, image_name='py',
                        map_normalization=ds.sample('A').map_normalization())
    assert given.folder != plain.folder                              # another job, not the plain one's folder
    assert json.loads((given.folder / 'job.json').read_text())['map_normalization'] == 'NONE'
    other = run.run_job('m', 's', 'plain.py', inputs, params, {}, image_name='py', map_normalization='KR')
    assert other.folder not in (plain.folder, given.folder)


def test_mcool_layer_list_builds_uris_and_exposes_the_same_layers(lab):
    ds = lab.dataset('layers', samples={'A': {'files': {'mcool': {
        'path': '/maps/a.mcool', 'resolutions': [25000, '10000'],
    }}}})
    sample = ds.sample('A')
    assert sample.resolutions() == [10000, 25000]
    assert sample.has_layer(10000)
    assert sample.map_uri(10000) == '/maps/a.mcool::/resolutions/10000'
    assert sample.weight_notes(10000) == []
    assert not sample.has_layer(5000)
    with pytest.raises(ValueError):
        sample.map_uri(5000)
