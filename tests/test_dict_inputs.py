"""A group measure's input takes a dict only when its description gives a {name: ...} form (or says 'named files'):
a dict handed to an input of results or tables is refused on the host with what the input takes, before any job
runs; an input that says {name: ...} binds it as given."""
import pytest
import yaml

import hicrun
from hicrun import api, maps


def _setup(tmp_path, monkeypatch):
    cool = tmp_path / 'a.mcool'
    cool.write_text('c')
    reg = tmp_path / 'd.yaml'
    reg.write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'hg38', 'samples': {'a': {
        'condition': 'c', 'files': {'mcool': {'path': str(cool), 'resolutions': {5000: {}}}}}}}))
    record = {'name': 'change', 'recipe': 'change.py', 'per': 'group',
              'inputs': {'tracks': 'optional: insulation_track results of the samples',
                         'classes': '{name: bed} interval classes'},
              'parameters': {'resolution': {'default': 5000, 'type': 'int', 'level': 'question', 'source': 's'}},
              'depth_line': False}
    seen = []

    def fake_run_many(jobs, cores_per_job=1):
        seen.extend(jobs)
        raise RuntimeError('stop')

    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', record))
    monkeypatch.setattr(maps, '_map_uris', lambda ds, samples, res, convert, draw=None, carried=False:
                        ({'a': f'{cool}::/resolutions/5000'}, [], []))
    monkeypatch.setattr(api, 'run_many', fake_run_many)
    monkeypatch.setenv('HICRUN_WORK', str(tmp_path / 'work'))
    return hicrun.dataset(str(reg)), seen


def test_a_dict_for_an_input_of_results_is_refused_with_what_it_takes(tmp_path, monkeypatch):
    ds, seen = _setup(tmp_path, monkeypatch)
    track = tmp_path / 't.tsv'
    track.write_text('chrom\tstart\tend\n')
    with pytest.raises(api.MeasureError, match='input tracks of change takes optional: insulation_track results') as e:
        api.measure('change', ds, samples=['a'], depth_draws=0, tracks={'a': str(track)})
    assert not seen
    # it names the Python forms the input takes and one call built from the given ones, with one table there
    assert 'tracks= takes a path, or a result (a per-sample result: every sample\'s table' in str(e.value)
    assert f"hic.measure('change', ds, samples=['a'], tracks={str(track)!r})" in str(e.value)


def test_an_input_that_gives_a_dict_form_binds_it(tmp_path, monkeypatch):
    ds, seen = _setup(tmp_path, monkeypatch)
    bed = tmp_path / 'x.bed'
    bed.write_text('chr1\t0\t10\n')
    with pytest.raises(RuntimeError):
        api.measure('change', ds, samples=['a'], depth_draws=0, classes={'x': str(bed)})
    assert seen[0]['inputs']['classes'] == {'x': str(bed)}


def test_a_dict_entry_named_after_a_registered_sample_carries_its_condition_into_the_job(tmp_path, monkeypatch):
    # {sample: calls} is how runs hand per-sample tables over; the condition a result of that sample would give is
    # kept (input_groups, in the job key), so a recipe can read one condition's samples against each other
    ds, seen = _setup(tmp_path, monkeypatch)
    bed = tmp_path / 'x.bed'
    bed.write_text('chr1\t0\t10\n')
    with pytest.raises(RuntimeError):
        api.measure('change', ds, samples=['a'], depth_draws=0, classes={'a': str(bed), 'x': str(bed)})
    assert seen[0]['input_groups'] == {'classes': {'a': 'c'}}
    assert seen[0]['inputs']['classes'] == {'a': str(bed), 'x': str(bed)}


def test_a_table_given_by_its_path_out_of_a_job_folder_names_that_job_as_its_source(tmp_path, monkeypatch):
    # result.tables()[label] hands a path over; the job reading it is told whose table it is, as a result would tell it
    monkeypatch.setattr(api.config, 'work', lambda: tmp_path / 'work')
    folder = tmp_path / 'work' / 'jobs' / 'calls' / 's1-0123abcd'
    (folder / 'out').mkdir(parents=True)
    (folder / 'job.json').write_text('{"label": "s1"}')
    (folder / 'out' / 'loops.tsv').write_text('x\n')
    assert api._source(str(folder / 'out' / 'loops.tsv')) == {'measure': 'calls', 'label': 's1'}
    other = tmp_path / 'given.tsv'
    other.write_text('x\n')
    assert api._source(str(other)) is None
