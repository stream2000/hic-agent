"""normalization 'auto' with a `prefer:` list is resolved once for the whole call from the registry's stored vectors
(the old library's dataset-wide choice); a measure without `prefer` keeps 'auto' for each job, its keys unchanged."""
import pytest
import yaml

import hicrun
from hicrun import api


def _record(prefer=None):
    norm = {'default': 'auto', 'type': 'str', 'level': 'convention', 'source': 's'}
    if prefer:
        norm['prefer'] = prefer
    return {'name': 'calls', 'recipe': 'calls.py', 'per': 'sample', 'inputs': {'hic': 'the sample .hic'},
            'parameters': {'normalization': norm}}


def _run(tmp_path, monkeypatch, record, vectors, **given):
    samples = {}
    for n, v in vectors.items():
        (tmp_path / f'{n}.hic').write_text('h')
        hic = {'path': str(tmp_path / f'{n}.hic')}
        if v is not None:
            hic['normalizations'] = v
        samples[n] = {'condition': n, 'files': {'hic': hic}}
    reg = tmp_path / 'd.yaml'
    reg.write_text(yaml.safe_dump({'schema_version': 1, 'assembly': 'hg38', 'samples': samples}))
    seen = []

    def fake_run_many(jobs, cores_per_job=1):
        seen.extend(jobs)
        raise RuntimeError('stop')

    monkeypatch.setattr(api.catalog, 'get', lambda name: ('measure', record))
    monkeypatch.setattr(api, 'run_many', fake_run_many)
    ds = hicrun.dataset(str(reg))
    with pytest.raises(RuntimeError):
        api.measure('calls', ds, samples=list(vectors), **given)
    return seen


def test_without_prefer_auto_stays_for_each_job(tmp_path, monkeypatch):
    record = _record()
    jobs = _run(tmp_path, monkeypatch, record, {'a': ['SCALE', 'KR'], 'b': ['KR']})
    assert [j['params'] for j in jobs] == [{'normalization': 'auto'}] * 2
    params = {'normalization': 'auto'}
    assert api._prefer_normalization('calls', record, params, [], {'hic'}) == '' and params == {'normalization': 'auto'}


def test_prefer_picks_one_vector_for_every_sample(tmp_path, monkeypatch):
    jobs = _run(tmp_path, monkeypatch, _record(['SCALE', 'KR']), {'a': ['SCALE', 'KR'], 'b': ['KR', 'SCALE']})
    assert [j['params']['normalization'] for j in jobs] == ['SCALE', 'SCALE']
    (tmp_path / 'x').mkdir()
    jobs = _run(tmp_path / 'x', monkeypatch, _record(['SCALE', 'KR']), {'a': ['SCALE', 'KR'], 'b': ['KR', 'VC']})
    assert [j['params']['normalization'] for j in jobs] == ['KR', 'KR']           # not SCALE for one, KR for the other
    (tmp_path / 'y').mkdir()
    jobs = _run(tmp_path / 'y', monkeypatch, _record(['SCALE', 'KR']), {'a': ['SCALE'], 'b': ['KR']},
                normalization='SCALE')                                             # given: not resolved
    assert [j['params']['normalization'] for j in jobs] == ['SCALE', 'SCALE']


def test_no_common_vector_is_an_error_and_unlisted_vectors_stay_auto(tmp_path, monkeypatch):
    with pytest.raises(api.MeasureError, match=r"no normalization of \['SCALE', 'KR'\].*b: none"):
        _run(tmp_path, monkeypatch, _record(['SCALE', 'KR']), {'a': ['SCALE', 'KR'], 'b': []})
    (tmp_path / 'x').mkdir()
    jobs = _run(tmp_path / 'x', monkeypatch, _record(['SCALE', 'KR']), {'a': ['SCALE', 'KR'], 'b': None})
    assert [j['params']['normalization'] for j in jobs] == ['auto', 'auto']
    note = api._prefer_normalization('calls', _record(['SCALE', 'KR']), {'normalization': 'auto'},
                                     [type('S', (), {'name': 'b', 'record': {'files': {'hic': {'path': 'p'}}}})()],
                                     {'hic'})
    assert 'does not list the stored vectors of b' in note
