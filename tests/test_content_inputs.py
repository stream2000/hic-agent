"""An input whose description says 'by content' is bound as a copy named by its content: two calls that hand a per-sample
job the same mask written in different folders (by group jobs over different sets of maps) bind the same path, so the
job's key stays; a mask that differs binds another path."""
import pytest
import yaml

import hicrun
from hicrun import api, config, maps


def _setup(tmp_path, monkeypatch):
    cool = tmp_path / 'a.mcool'
    cool.write_text('c')
    reg = tmp_path / 'd.yaml'
    reg.write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'hg38', 'samples': {'a': {
        'condition': 'c', 'files': {'mcool': {'path': str(cool), 'resolutions': {5000: {}}}}}}}))
    record = {'name': 'pairs', 'recipe': 'pairs.py', 'per': 'sample',
              'inputs': {'map': 'the map', 'mask': 'optional, by content: the bins masked in any map of a call'},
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


def _bound(ds, seen, mask):
    seen.clear()
    with pytest.raises(RuntimeError):
        api.measure('pairs', ds, samples=['a'], depth_draws=0, mask=str(mask))
    return seen[0]['inputs']['mask']


def test_same_content_binds_one_path_and_other_content_another(tmp_path, monkeypatch):
    ds, seen = _setup(tmp_path, monkeypatch)
    one, two, other = tmp_path / 'g1' / 'masked_bins.tsv', tmp_path / 'g2' / 'masked_bins.tsv', tmp_path / 'm.tsv'
    for f, text in ((one, 'chrom\tstart\tend\nchr1\t0\t5000\n'), (two, 'chrom\tstart\tend\nchr1\t0\t5000\n'),
                    (other, 'chrom\tstart\tend\nchr1\t5000\t10000\n')):
        f.parent.mkdir(exist_ok=True)
        f.write_text(text)
    a, b, c = _bound(ds, seen, one), _bound(ds, seen, two), _bound(ds, seen, other)
    assert a == b != c
    assert a.startswith(str(config.work() / 'content')) and a.endswith('.tsv')
    assert open(a).read() == one.read_text()


def test_the_copy_is_written_once(tmp_path, monkeypatch):
    ds, seen = _setup(tmp_path, monkeypatch)
    src = tmp_path / 'masked_bins.tsv'
    src.write_text('chrom\tstart\tend\n')
    first = _bound(ds, seen, src)
    import os
    stamp = os.stat(first).st_mtime_ns
    assert _bound(ds, seen, src) == first and os.stat(first).st_mtime_ns == stamp


def test_none_omits_an_optional_file_but_not_a_named_entry(tmp_path, monkeypatch):
    ds, seen = _setup(tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match='stop'):
        api.measure('pairs', ds, mask=None)
    assert 'mask' not in seen[0]['inputs']
    with pytest.raises(api.MeasureError, match='input mask.*None'):
        api.measure('pairs', ds, mask={'a': None})
