"""A job is its key, not the name a call gives it: the same job asked for under another label (a query's
reference after an earlier call's condition) is reused from the work folder; another input is another job."""
import json
import types

import pytest

from hicrun import catalog, config, run


@pytest.fixture
def lab(tmp_path, monkeypatch):
    assets, images, work = tmp_path / 'assets', tmp_path / 'images', tmp_path / 'work'
    (assets / 'recipes').mkdir(parents=True)
    images.mkdir()
    (assets / 'recipes' / 'baseline.py').write_text('pass\n')
    (images / 'fake.sif').write_bytes(b'x' * 10)
    for name in ('a.mcool', 'b.mcool'):
        (tmp_path / name).write_text(name)
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(catalog, 'images', lambda: {'custardpy-3.6.1': {'local': 'fake.sif', 'sha256': 'abc', 'size': 10,
                                                                         'python': '/usr/bin/python3'}})
    monkeypatch.setattr(catalog, 'get', lambda name: ('measure', {'name': name, 'recipe': 'baseline.py',
                                                                  'cost': {'cores': 1}}))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    calls = []

    def fake_run(argv, stdout=None, **kwargs):
        calls.append(argv)
        job = json.loads(open(argv[-1]).read())
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {}, 'facts': {}, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)
    return types.SimpleNamespace(calls=calls, tmp=tmp_path)


def job(lab, label, name='a.mcool'):
    return run.run_job('compartment_baseline', label, 'baseline.py',
                       {'maps': [{'label': 's1', 'path': f'{lab.tmp / name}::/resolutions/40000'}]},
                       {'resolution': 40000}, {})


def test_the_same_job_under_another_label_is_reused(lab):
    first = job(lab, 'condition')
    again = job(lab, 'reference')
    assert len(lab.calls) == 1 and again.reused and again.folder == first.folder and again.label == 'reference'
    other = job(lab, 'reference', 'b.mcool')
    assert len(lab.calls) == 2 and not other.reused and other.folder != first.folder
