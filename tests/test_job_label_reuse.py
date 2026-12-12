"""A job is its key, not the name a call gives it: the same job asked for under another label (a query's
reference after an earlier call's condition) is reused from the work folder; another input is another job."""
import hashlib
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
    monkeypatch.setattr(catalog, 'images', lambda: {'custardpy-3.6.1': {'local': 'fake.sif', 'sha256': hashlib.sha256(b'x' * 10).hexdigest(), 'size': 10,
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


def test_bind_separators_are_encoded_only_in_the_folder(lab):
    label = 'ΔNS1:1,rep/2'
    result = job(lab, label)
    assert result.folder.parent.name == 'compartment_baseline'
    assert result.folder.name.startswith('ΔNS1%3A1%2Crep%2F2-')
    assert result.label == json.loads((result.folder / 'job.json').read_text())['label'] == label
    assert run.path_name('a:b') != run.path_name('a%3Ab')


def test_readable_names_and_special_path_components():
    for label in ('Leptonema–zygonema', 'ΔNS1', 'WT (pooled)', '50%'):
        assert run.path_name(label) == label
    labels = ('.', '..', '%2E', '%2E%2E', '\x00', '%00', '/', '%2F', '%252F',
              '\t', '%09', '\n', '%0A', '\r', '%0D', '\x1b', '%1B', '\x7f', '%7F', '\x85', '%85')
    encoded = {run.path_name(label) for label in labels}
    assert len(encoded) == len(labels)
    assert not encoded.intersection({'.', '..', '\x00', '/', '\t', '\n', '\r', '\x1b', '\x7f', '\x85'})
    assert run.path_name('a\tb\nc\rd\x1be\x7ff') == 'a%09b%0Ac%0Dd%1Be%7Ff'


def test_control_characters_in_label_are_encoded_in_job_folder(lab):
    label = 'run\t1\nline\r2'
    result = job(lab, label)
    assert result.folder.name.startswith('run%091%0Aline%0D2-')
    assert result.label == json.loads((result.folder / 'job.json').read_text())['label'] == label
