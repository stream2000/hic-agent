"""A dataset's nuclear chromosomes (registration `nuclear_chromosomes:`, else <references>/<assembly>/reference.yaml)
reach the job as the field `nuclear_chromosomes`; a dataset without them keeps its job and key."""
import hashlib
import json
import types

import pytest
import yaml

from hicrun import api, catalog, config, data, run

PY = {'local': 'py.sif', 'sha256': 'abc', 'size': 10, 'python': '/usr/bin/python3'}
LG = ['LGI', 'LGII', 'LGIII', 'LGIV', 'LGV', 'LGVI', 'LGVII']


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
        path.write_text(yaml.safe_dump({'schema_version': 1, 'samples': {}, **record}))
        return data.Dataset(name, path)

    return types.SimpleNamespace(assets=assets, refs=refs, table=table, dataset=dataset)


def _key_before(recipe, image_name, inputs, params, references):
    """The job key before the field existed (core e1854d062: no heavy step, no backend, no interpreter)."""
    code = {'recipe': hashlib.sha256(recipe.read_bytes()).hexdigest(),
            'helpers': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in run._helpers(recipe)}}
    identity = {**code, 'image': catalog.images()[image_name]['sha256'],
                'inputs': json.loads(json.dumps(inputs, default=str)),
                'files': sorted(run._file_identity(p) for p in set(run._paths_in(inputs)) | set(run._paths_in(references))),
                'params': params, 'references': {k: str(v) for k, v in references.items()}}
    return hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()[:16]


def test_without_nuclear_chromosomes_the_job_and_key_stay(lab):
    ds = lab.dataset('hela', assembly='hg38')                       # no field, no reference.yaml
    assert ds.nuclear_chromosomes() is None
    recipe = lab.assets / 'recipes' / 'plain.py'
    inputs, params = {'table': str(lab.table)}, {'n': 1}
    key, identity = run.job_key(recipe, 'py', inputs, params, {}, nuclear_chromosomes=ds.nuclear_chromosomes())
    assert key == _key_before(recipe, 'py', inputs, params, {}) and 'nuclear_chromosomes' not in identity
    assert run.job_key(recipe, 'py', inputs, params, {}, nuclear_chromosomes=[])[0] == key
    result = run.run_job('m', 's', 'plain.py', inputs, params, {}, image_name='py')
    assert result.folder.name == f's-{key}'
    assert 'nuclear_chromosomes' not in json.loads((result.folder / 'job.json').read_text())


def test_contig_base_only_changes_the_jobs_that_receive_it(lab, monkeypatch):
    monkeypatch.setattr(catalog, 'get', lambda name: ('measure', {
        'name': name, 'recipe': 'plain.py', 'image': 'py', 'per': 'group',
        '_path': lab.assets / 'measures' / 'plain.yaml'}))
    mapping = {'Xa': 'chrX', 'Xi': 'chrX'}
    plain = api.measure('m', lab.dataset('plain'))
    phased = api.measure('m', lab.dataset('phased', contig_base=mapping))
    changed = api.measure('m', lab.dataset('changed', contig_base={**mapping, 'Xi': 'chrY'}))
    empty = api.measure('m', lab.dataset('empty', contig_base={}))
    jobs = [r.jobs['group'].folder for r in (plain, phased, changed, empty)]
    assert len(set(jobs)) == 3 and jobs[0] == jobs[3]
    assert json.loads((jobs[1] / 'job.json').read_text())['contig_base'] == mapping
    assert 'contig_base' not in json.loads((jobs[0] / 'job.json').read_text())


def test_the_registration_list_reaches_the_job_and_its_key(lab):
    ds = lab.dataset('nc', assembly='NC12', nuclear_chromosomes=LG)
    assert ds.nuclear_chromosomes() == LG
    inputs, params = {'table': str(lab.table)}, {'n': 1}
    plain = run.run_job('m', 's', 'plain.py', inputs, params, {}, image_name='py')
    given = run.run_job('m', 's', 'plain.py', inputs, params, {}, image_name='py',
                        nuclear_chromosomes=ds.nuclear_chromosomes())
    assert given.folder != plain.folder                              # another job, not the plain one's folder
    assert json.loads((given.folder / 'job.json').read_text())['nuclear_chromosomes'] == LG


def test_the_field_comes_from_reference_yaml(lab):
    """The frozen registries need no edit: <references>/<assembly>/reference.yaml lists them (under the assembly's
    name, as the NC12_Galazka2016 folder writes it, or at its top). The registration's own list wins."""
    (lab.refs / 'NC12_Galazka2016').mkdir()
    (lab.refs / 'NC12_Galazka2016' / 'reference.yaml').write_text(yaml.safe_dump(
        {'NC12_Galazka2016': {'species': 'Neurospora crassa', 'nuclear_chromosomes': LG}}))
    ds = lab.dataset('q16', assembly='NC12_Galazka2016')
    assert ds.nuclear_chromosomes() == LG
    (lab.refs / 'top').mkdir()
    (lab.refs / 'top' / 'reference.yaml').write_text(yaml.safe_dump({'nuclear_chromosomes': ['I', 'II']}))
    assert lab.dataset('t', assembly='top').nuclear_chromosomes() == ['I', 'II']
    assert lab.dataset('own', assembly='NC12_Galazka2016', nuclear_chromosomes=['LGI']).nuclear_chromosomes() == ['LGI']
    result = run.run_job('m', 's', 'plain.py', {'table': str(lab.table)}, {'n': 1}, {}, image_name='py',
                         nuclear_chromosomes=ds.nuclear_chromosomes())
    assert json.loads((result.folder / 'job.json').read_text())['nuclear_chromosomes'] == LG


def test_the_depth_job_a_measure_starts_carries_the_nuclear_chromosomes(lab):
    from hicrun import maps
    ds = lab.dataset('lg', nuclear_chromosomes=LG)
    sample = types.SimpleNamespace(name='s1', dataset=ds, map_kind=lambda: 'cool', resolutions=lambda: [])
    job = maps.depth_job(sample, str(lab.table), 50000, False, None)
    assert job['nuclear_chromosomes'] == LG
