"""What else a job is given besides its inputs and parameters, and how each reaches its job.json and its key: a
dataset's nuclear chromosomes (registration `nuclear_chromosomes:`, else <references>/<assembly>/reference.yaml), a
sample's map normalization (its record, else the registration's defaults), a dataset's contig_base, the sources of the
inputs bound from results, and an image's interpreter (images.yaml `interpreter:`, for an image without Python). Each
that changes a result is in the key when set and absent when not, so a job that does not get it keeps its key; sources
name where an input came from and are not keyed (the bound path already names the job folder that wrote it)."""
import hashlib
import json
import types
from pathlib import Path

import pytest
import yaml

from hicrun import api, measure_inputs, catalog, config, data, maps, run
from hicrun.run import JobResult

PY = {'local': 'py.sif', 'sha256': hashlib.sha256(b'x' * 10).hexdigest(), 'size': 10, 'python': '/usr/bin/python3'}
R = {'local': 'r.sif', 'sha256': hashlib.sha256(b'x' * 10).hexdigest(), 'size': 10, 'python': '/usr/bin/false', 'interpreter': ['Rscript']}
LG = ['LGI', 'LGII', 'LGIII', 'LGIV', 'LGV', 'LGVI', 'LGVII']


@pytest.fixture
def lab(tmp_path, monkeypatch):
    assets, images, work, refs = tmp_path / 'assets', tmp_path / 'images', tmp_path / 'work', tmp_path / 'refs'
    (assets / 'recipes').mkdir(parents=True)
    images.mkdir()
    refs.mkdir()
    (assets / 'recipes' / 'plain.py').write_text('pass\n')
    (assets / 'recipes' / 'plain.R').write_text('cat("x")\n')
    for name in ('py.sif', 'r.sif'):
        (images / name).write_bytes(b'x' * 10)
    table = tmp_path / 'table.tsv'
    table.write_text('a\n')
    registered = {'py': dict(PY), 'r': dict(R)}
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(config, 'references', lambda: refs)
    monkeypatch.setattr(catalog, 'images', lambda: registered)
    monkeypatch.setattr(catalog, 'get', lambda name: ('measure', {'name': name, 'recipe': 'plain.py'}))
    monkeypatch.delenv('HICRUN_GPU', raising=False)
    calls = []

    def fake_run(argv, stdout=None, **kwargs):
        calls.append(argv)
        job = json.loads(open(argv[-1]).read())
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {}, 'facts': {}, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)

    def dataset(name, **record):
        path = tmp_path / f'{name}.yaml'
        path.write_text(yaml.safe_dump({'schema_version': 1, 'samples': {}, **record}))
        return data.Dataset(name, path)

    return types.SimpleNamespace(assets=assets, images=images, refs=refs, table=table, dataset=dataset, calls=calls,
                                 registered=registered)


def _job_json(result):
    return json.loads((result.folder / 'job.json').read_text())


@pytest.mark.parametrize('field, value, empty', [('nuclear_chromosomes', LG, []), ('map_normalization', 'NONE', '')])
def test_a_field_is_in_the_job_and_its_key_only_when_set(lab, field, value, empty):
    recipe = lab.assets / 'recipes' / 'plain.py'
    inputs, params = {'table': str(lab.table)}, {'n': 1}
    key, identity = run.job_key(recipe, 'py', inputs, params, {}, **{field: None})
    assert field not in identity and run.job_key(recipe, 'py', inputs, params, {}, **{field: empty})[0] == key
    plain = run.run_job('m', 's', 'plain.py', inputs, params, {}, image_name='py')
    assert plain.folder.name == f's-{key}' and field not in _job_json(plain)
    given = run.run_job('m', 's', 'plain.py', inputs, params, {}, image_name='py', **{field: value})
    assert given.folder != plain.folder and _job_json(given)[field] == value


def test_nuclear_chromosomes_come_from_the_registration_else_reference_yaml(lab):
    assert lab.dataset('hela', assembly='hg38').nuclear_chromosomes() is None      # no field, no reference.yaml
    (lab.refs / 'NC12_Galazka2016').mkdir()
    (lab.refs / 'NC12_Galazka2016' / 'reference.yaml').write_text(yaml.safe_dump(
        {'NC12_Galazka2016': {'species': 'Neurospora crassa', 'nuclear_chromosomes': LG}}))
    assert lab.dataset('q16', assembly='NC12_Galazka2016').nuclear_chromosomes() == LG    # under the assembly's name
    (lab.refs / 'top').mkdir()
    (lab.refs / 'top' / 'reference.yaml').write_text(yaml.safe_dump({'nuclear_chromosomes': ['I', 'II']}))
    assert lab.dataset('t', assembly='top').nuclear_chromosomes() == ['I', 'II']            # or at its top
    assert lab.dataset('own', assembly='NC12_Galazka2016', nuclear_chromosomes=['LGI']).nuclear_chromosomes() == ['LGI']
    # the depth job a measure starts gets them too
    sample = types.SimpleNamespace(name='s1', dataset=lab.dataset('lg', nuclear_chromosomes=LG), map_kind=lambda: 'cool',
                                   resolutions=lambda: [])
    assert maps.depth_job(sample, str(lab.table), 50000, False, None)['nuclear_chromosomes'] == LG


def test_map_normalization_comes_from_the_sample_else_the_registration_defaults(lab):
    ds = lab.dataset('nc', assembly='NC12', defaults={'map_normalization': 'NONE'},
                     samples={'A': {'condition': 'c'}, 'B': {'condition': 'c', 'map_normalization': 'KR'}})
    assert ds.sample('A').map_normalization() == 'NONE' and ds.sample('B').map_normalization() == 'KR'
    plain = lab.dataset('hela', defaults={'bin_size': 50000}, samples={'A': {'condition': 'c'}})
    assert plain.sample('A').map_normalization() is None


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


def test_the_mcool_layer_list_builds_uris_and_exposes_the_same_layers(lab):
    sample = lab.dataset('layers', samples={'A': {'files': {'mcool': {
        'path': '/maps/a.mcool', 'resolutions': [25000, '10000']}}}}).sample('A')
    assert sample.resolutions() == [10000, 25000] and sample.has_layer(10000) and not sample.has_layer(5000)
    assert sample.map_uri(10000) == '/maps/a.mcool::/resolutions/10000' and sample.weight_notes(10000) == []
    with pytest.raises(ValueError):
        sample.map_uri(5000)


# ------------------------------------------------------------------------------------------------- sources

def _result(name, per, labels, tmp_path):
    jobs = {l: JobResult(l, tmp_path, {'out': str(tmp_path / f'{l}.tsv')}, {}, {}, [], 0., False) for l in labels}
    return api.MeasureResult(name, {'outputs': {'out': {}}}, {}, {}, jobs, Path(tmp_path), per=per)


def test_the_source_of_a_bound_result(tmp_path):
    e1 = _result('compartment_eigenvector', 'sample', ['s1', 's2'], tmp_path)
    assert measure_inputs.source(e1, 's2') == {'measure': 'compartment_eigenvector', 'label': 's2'}
    assert measure_inputs.source(e1) == {'measure': 'compartment_eigenvector'}             # every sample's, read by a group job
    base = _result('compartment_baseline', 'group', ['reference'], tmp_path)
    assert measure_inputs.source(base, 's1') == {'measure': 'compartment_baseline', 'label': 'reference'}
    assert measure_inputs.source(str(tmp_path / 'track.tsv'), 's1') is None and measure_inputs.source({'a': 'x'}) is None


def test_sources_reach_the_job_not_its_key(lab):
    inputs, params = {'track': str(lab.table)}, {'n': 1}
    plain = run.run_job('m', 's1', 'plain.py', inputs, params, {}, image_name='py')
    assert 'sources' not in _job_json(plain)
    source = {'track': {'measure': 'compartment_eigenvector', 'label': 's1'}}
    key, identity = run.job_key(config.assets() / 'recipes' / 'plain.py', 'py', inputs, params, {})
    assert plain.folder.name == f's1-{key}' and 'sources' not in identity
    # another job (n=2): the same job under another label would be reused, not written again
    other, _ = run.job_key(config.assets() / 'recipes' / 'plain.py', 'py', inputs, {'n': 2}, {})
    run.run_job('m', 's2', 'plain.py', inputs, {'n': 2}, {}, image_name='py', sources=source)
    folder = config.work() / 'jobs' / 'm' / f's2-{other}'
    assert json.loads((folder / 'job.json').read_text())['sources'] == source


# --------------------------------------------------------------------------------------------- interpreter

def test_an_image_without_interpreter_keeps_its_key_and_python_command(lab):
    recipe = lab.assets / 'recipes' / 'plain.py'
    inputs, params = {'table': str(lab.table)}, {'n': 1}
    key, identity = run.job_key(recipe, 'py', inputs, params, {})
    assert 'interpreter' not in identity
    lab.registered['py']['interpreter'] = None                          # the field present but empty: the same
    assert run.job_key(recipe, 'py', inputs, params, {})[0] == key
    del lab.registered['py']['interpreter']
    result = run.run_job('m', 's', 'plain.py', inputs, params, {}, image_name='py')
    assert result.folder.name == f's-{key}'
    assert lab.calls[-1][-5:] == [str(lab.images / 'py.sif'), '/usr/bin/python3', '-u', str(recipe),
                                  str(result.folder / 'job.json')]


def test_an_r_image_runs_its_recipe_with_rscript(lab):
    recipe = lab.assets / 'recipes' / 'plain.R'
    inputs, params = {'table': str(lab.table)}, {'n': 1}
    result = run.run_job('m', 's', 'plain.R', inputs, params, {}, image_name='r')
    assert lab.calls[-1][-4:] == [str(lab.images / 'r.sif'), 'Rscript', str(recipe), str(result.folder / 'job.json')]
    key, identity = run.job_key(recipe, 'r', inputs, params, {})
    assert identity['interpreter'] == ['Rscript'] and result.folder.name == f's-{key}'
    lab.registered['r']['interpreter'] = ['Rscript', '--vanilla']       # another interpreter is another job
    assert run.job_key(recipe, 'r', inputs, params, {})[0] != key


def test_an_r_recipe_has_no_python_helpers(tmp_path):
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
    with pytest.raises(FileNotFoundError, match='container'):
        run.image_of('py')
    monkeypatch.delenv('APPTAINER_CONTAINER')
    with pytest.raises(FileNotFoundError) as err:
        run.image_of('py')
    assert 'container' not in str(err.value)
