"""images.yaml `interpreter:` (an argv per image) runs a recipe in an image without Python; an image that does not set
it keeps its command ([python, -u]) and its job key."""
import hashlib
import json
import types

import pytest

from hicrun import catalog, config, run

PY = {'local': 'py.sif', 'sha256': 'abc', 'size': 10, 'python': '/usr/bin/python3'}
R = {'local': 'r.sif', 'sha256': 'def', 'size': 10, 'python': '/usr/bin/false', 'interpreter': ['Rscript']}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    assets, images, work = tmp_path / 'assets', tmp_path / 'images', tmp_path / 'work'
    (assets / 'recipes').mkdir(parents=True)
    images.mkdir()
    (assets / 'recipes' / 'plain.py').write_text('pass\n')
    (assets / 'recipes' / 'plain.R').write_text('cat("x")\n')
    for name in ('py.sif', 'r.sif'):
        (images / name).write_bytes(b'x' * 10)
    data = tmp_path / 'table.tsv'
    data.write_text('a\n')
    table = {'py': dict(PY), 'r': dict(R)}
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(catalog, 'images', lambda: table)
    monkeypatch.setattr(catalog, 'get', lambda name: ('measure', {'name': name, 'recipe': 'plain.py'}))
    monkeypatch.delenv('HICRUN_GPU', raising=False)
    calls = []

    def fake_run(argv, stdout=None, **kwargs):
        calls.append(argv)
        job = json.loads(open(argv[-1]).read())
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {}, 'facts': {}, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)
    return types.SimpleNamespace(assets=assets, images=images, data=data, calls=calls, table=table)


def _key_before(recipe, image_name, inputs, params, references):
    """The job key as computed before `interpreter:` existed (core 80ce75bdf, no heavy step, no backend)."""
    code = {'recipe': hashlib.sha256(recipe.read_bytes()).hexdigest(),
            'helpers': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in run._helpers(recipe)}}
    identity = {**code, 'image': catalog.images()[image_name]['sha256'],
                'inputs': json.loads(json.dumps(inputs, default=str)),
                'files': sorted(run._file_identity(p) for p in set(run._paths_in(inputs)) | set(run._paths_in(references))),
                'params': params, 'references': {k: str(v) for k, v in references.items()}}
    return hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()[:16]


def test_an_image_without_interpreter_keeps_its_key_and_command(lab):
    recipe = lab.assets / 'recipes' / 'plain.py'
    inputs, params = {'table': str(lab.data)}, {'n': 1}
    key, identity = run.job_key(recipe, 'py', inputs, params, {})
    assert key == _key_before(recipe, 'py', inputs, params, {}) and 'interpreter' not in identity
    lab.table['py']['interpreter'] = None                          # the field present but empty: the same
    assert run.job_key(recipe, 'py', inputs, params, {})[0] == key
    del lab.table['py']['interpreter']
    result = run.run_job('m', 's', 'plain.py', inputs, params, {}, image_name='py')
    assert result.folder.name == f's-{key}'
    assert lab.calls[-1][-4:] == ['/usr/bin/python3', '-u', str(recipe), str(result.folder / 'job.json')]
    assert lab.calls[-1][-5] == str(lab.images / 'py.sif')


def test_an_r_image_runs_its_recipe_with_rscript(lab):
    recipe = lab.assets / 'recipes' / 'plain.R'
    inputs, params = {'table': str(lab.data)}, {'n': 1}
    result = run.run_job('m', 's', 'plain.R', inputs, params, {}, image_name='r')
    argv = lab.calls[-1]
    assert argv[-4:] == [str(lab.images / 'r.sif'), 'Rscript', str(recipe), str(result.folder / 'job.json')]
    assert '-u' not in argv[argv.index(str(lab.images / 'r.sif')):]
    key, identity = run.job_key(recipe, 'r', inputs, params, {})
    assert identity['interpreter'] == ['Rscript'] and result.folder.name == f's-{key}'
    lab.table['r']['interpreter'] = ['Rscript', '--vanilla']       # another interpreter is another job
    assert run.job_key(recipe, 'r', inputs, params, {})[0] != key


def test_r_recipe_has_no_python_helpers(tmp_path):
    """An .R recipe is not parsed as Python (R syntax would raise SyntaxError and break the job key)."""
    recipe = tmp_path / 'diff.R'
    recipe.write_text('f <- function(a) { a + 1 }\nlibrary(diffHic)\n')
    assert run._helpers(recipe) == []
    py = tmp_path / 'p.py'
    (tmp_path / '_h.py').write_text('X = 1\n')
    py.write_text('import _h\n')
    assert [p.name for p in run._helpers(py)] == ['_h.py']


def test_an_image_missing_inside_a_container_says_to_call_hicrun_outside_it(lab, monkeypatch):
    (config.images() / 'py.sif').unlink()
    monkeypatch.setenv('APPTAINER_CONTAINER', '/opt/images/custardpy.sif')
    with pytest.raises(FileNotFoundError) as err:
        run.image_of('py')
    assert 'inside a container' in str(err.value) and 'outside `apptainer exec`' in str(err.value)
    monkeypatch.delenv('APPTAINER_CONTAINER')
    with pytest.raises(FileNotFoundError) as err:
        run.image_of('py')
    assert 'is not at' in str(err.value) and 'container' not in str(err.value)
