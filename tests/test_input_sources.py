"""An input bound from a library result reaches the job as `sources` ({input: {measure, label}}): the recipe names
where an input came from without reading its path (compartment_strength's grouping). A given file has none, and the
key stays the bound path's: the path already names the job folder that wrote it."""
import json
import types
from pathlib import Path

import pytest

from hicrun import api, catalog, config, run
from hicrun.run import JobResult

PY = {'local': 'py.sif', 'sha256': 'abc', 'size': 10, 'python': '/usr/bin/python3'}


def _result(name, per, labels, tmp_path):
    jobs = {l: JobResult(l, tmp_path, {'out': str(tmp_path / f'{l}.tsv')}, {}, {}, [], 0., False) for l in labels}
    return api.MeasureResult(name, {'outputs': {'out': {}}}, {}, {}, jobs, Path(tmp_path), per=per)


def test_the_source_of_a_bound_result(tmp_path):
    e1 = _result('compartment_eigenvector', 'sample', ['s1', 's2'], tmp_path)
    assert api._source(e1, 's2') == {'measure': 'compartment_eigenvector', 'label': 's2'}
    assert api._source(e1) == {'measure': 'compartment_eigenvector'}             # every sample's, read by a group job
    base = _result('compartment_baseline', 'group', ['reference'], tmp_path)
    assert api._source(base, 's1') == {'measure': 'compartment_baseline', 'label': 'reference'}
    assert api._source(str(tmp_path / 'track.tsv'), 's1') is None and api._source({'a': 'x'}) is None


@pytest.fixture
def lab(tmp_path, monkeypatch):
    assets, images, work = tmp_path / 'assets', tmp_path / 'images', tmp_path / 'work'
    (assets / 'recipes').mkdir(parents=True)
    images.mkdir()
    (assets / 'recipes' / 'plain.py').write_text('pass\n')
    (images / 'py.sif').write_bytes(b'x' * 10)
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(catalog, 'images', lambda: {'py': dict(PY)})
    monkeypatch.delenv('HICRUN_GPU', raising=False)

    def fake_run(argv, stdout=None, **kwargs):
        job = json.loads(open(argv[-1]).read())
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {}, 'facts': {}, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)
    table = tmp_path / 'track.tsv'
    table.write_text('a\n')
    return table


def test_sources_reach_the_job_not_its_key(lab):
    inputs, params = {'track': str(lab)}, {'n': 1}
    plain = run.run_job('m', 's1', 'plain.py', inputs, params, {}, image_name='py')
    assert 'sources' not in json.loads((plain.folder / 'job.json').read_text())
    source = {'track': {'measure': 'compartment_eigenvector', 'label': 's1'}}
    key, identity = run.job_key(config.assets() / 'recipes' / 'plain.py', 'py', inputs, params, {})
    assert plain.folder.name == f's1-{key}' and 'sources' not in identity
    run.run_job('m', 's2', 'plain.py', inputs, params, {}, image_name='py', sources=source)
    folder = config.work() / 'jobs' / 'm' / f's2-{key}'
    assert json.loads((folder / 'job.json').read_text())['sources'] == source
