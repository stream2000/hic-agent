""".hic conversion (a heavy step): keyed on data, parameters, image and a version, and reused from earlier folders
only when the current code would write the same output."""
import hashlib
import json
import os
import time
import types

import pytest

from hicrun import catalog, config, run

PARAMS = {'resolution': 100000, 'normalization': 'ICE'}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    assets, images, work = tmp_path / 'assets', tmp_path / 'images', tmp_path / 'work'
    (assets / 'recipes').mkdir(parents=True)
    images.mkdir()
    (assets / 'recipes' / '_hic.py').write_text('def convert():\n    return 1\n\n\ndef pool():\n    return 2\n')
    (assets / 'recipes' / 'hic_to_cool.py').write_text('from _hic import convert\n')
    (assets / 'recipes' / 'e1.py').write_text('from _hic import pool\n')
    sif = images / 'fake.sif'
    sif.write_bytes(b'x' * 10)
    os.utime(sif, (time.time() - 3600, time.time() - 3600))
    data = tmp_path / 'map.hic'
    data.write_text('hic')
    os.utime(data, (time.time() - 1800, time.time() - 1800))
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(catalog, 'images', lambda: {'custardpy-3.6.1': {'local': 'fake.sif', 'sha256': hashlib.sha256(b'x' * 10).hexdigest(), 'size': 10,
                                                                         'python': '/usr/bin/python3'}})
    calls = []

    def fake_run(argv, stdout=None, **kwargs):
        calls.append(argv)
        job = json.loads(open(argv[-1]).read())
        stdout.write('converting\n')
        facts = {'carried': {}, 'weight': {'max_iters': 200, 'cis_only': False}}
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {}, 'facts': facts, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)
    return types.SimpleNamespace(assets=assets, work=work, data=data, sif=sif, calls=calls)


def convert(lab, label='m'):
    return run.run_job('hic_to_cool', label, 'hic_to_cool.py', {'hic': str(lab.data)}, dict(PARAMS), {})


def key(lab, recipe):
    return run.job_key(lab.assets / 'recipes' / recipe, 'custardpy-3.6.1', {'hic': str(lab.data)}, PARAMS, {})[0]


def test_unrelated_helper_edit_keeps_the_conversion(lab):
    first = convert(lab)
    assert not first.reused and len(lab.calls) == 1
    job = json.loads((first.folder / 'job.json').read_text())
    assert job['heavy_version'] == 2  # older asset sets have no cache.yaml
    assert job['image_digest'] == hashlib.sha256(lab.sif.read_bytes()).hexdigest() and job['files']
    before = key(lab, 'hic_to_cool.py'), key(lab, 'e1.py')
    (lab.assets / 'recipes' / '_hic.py').write_text('def convert():\n    return 1\n\n\ndef pool():\n    return 3\n')
    assert key(lab, 'hic_to_cool.py') == before[0]
    assert key(lab, 'e1.py') != before[1]          # other recipes keep the whole-file key
    again = convert(lab)
    assert again.reused and again.folder == first.folder and len(lab.calls) == 1


def test_version_bump_converts_again(lab):
    first = convert(lab)
    policy = lab.assets / 'recipes' / 'cache.yaml'
    policy.write_text('hic_to_cool.py: 2\n')
    assert convert(lab).folder == first.folder and len(lab.calls) == 1
    policy.write_text('hic_to_cool.py: 3\n')
    second = convert(lab)
    assert not second.reused and second.folder != first.folder and len(lab.calls) == 2


def test_asset_policy_controls_which_recipes_can_use_the_shared_store(lab):
    recipes = lab.assets / 'recipes'
    (recipes / 'cache.yaml').write_text('e1.py: 1\n')
    first = run.run_job('e1', 'm', 'e1.py', {}, {}, {})
    assert json.loads((first.folder / 'job.json').read_text())['heavy_version'] == 1
    ordinary = convert(lab)
    assert 'heavy_version' not in json.loads((ordinary.folder / 'job.json').read_text())
    (recipes / '_hic.py').write_text('def convert(): return 3\n')
    assert run.run_job('e1', 'm', 'e1.py', {}, {}, {}).reused
    assert not convert(lab).reused


@pytest.mark.parametrize('version', ['true', '0', 'file'])
def test_invalid_cache_policy_does_not_enable_reuse(lab, version):
    (lab.assets / 'recipes' / 'cache.yaml').write_text(f'hic_to_cool.py: {version}\n')
    with pytest.raises(catalog.AssetError, match='hic_to_cool.py'):
        convert(lab)
    assert not lab.calls


def test_loop_key_covers_a_dynamically_selected_transitive_helper(lab):
    recipes = lab.assets / 'recipes'
    (recipes / 'loop_calls.py').write_text('from _loops import dispatch\ndispatch("dots")\n')
    (recipes / '_loops.py').write_text('import _routes\ndef dispatch(name):\n    return getattr(_routes, name)()\n')
    routes = recipes / '_routes.py'
    routes.write_text('def dots():\n    return 1\n')
    before = key(lab, 'loop_calls.py')
    (recipes / 'cache.yaml').write_text('loop_calls.py: source\n')
    assert key(lab, 'loop_calls.py') == before
    (recipes / '_other.py').write_text('def dots():\n    return 2\n')
    assert key(lab, 'loop_calls.py') == before
    routes.write_text('def dots():\n    return 2\n')
    assert key(lab, 'loop_calls.py') != before


def test_earlier_folder_is_reused_and_marked(lab):
    first = convert(lab, label='old_label')
    # the same job under an older key (as before an edit that changed the key)
    moved = first.folder.with_name('old_label-0000000000000000')
    first.folder.rename(moved)
    again = convert(lab, label='new_label')
    assert again.reused and again.folder == moved and len(lab.calls) == 1
    entry = [json.loads(x) for x in (lab.work / 'ledger.jsonl').read_text().splitlines()][-1]
    assert entry['reused'] and entry['reused_earlier_folder'] and entry['folder'] == str(moved)


def _unversioned(lab, facts):
    folder = lab.work / 'jobs' / 'hic_to_cool' / 'm-unversioned'
    folder.mkdir(parents=True)
    (folder / 'job.json').write_text(json.dumps({'format': 1, 'measure': 'hic_to_cool', 'label': 'm',
                                                 'inputs': {'hic': str(lab.data)}, 'params': PARAMS,
                                                 'references': {}}))
    (folder / 'log.txt').write_text(f'/usr/bin/apptainer exec --containall {lab.sif} python hic_to_cool.py job.json\n')
    (folder / 'result.json').write_text(json.dumps({'tables': {}, 'files': {}, 'facts': facts, 'notes': []}))
    return folder


def test_unversioned_folder_is_not_reused_past_version_1(lab):
    # hic_to_cool is at version 2 (one ICE retry plan, one conversion): a folder from before heavy_version is converted
    # again, whatever its facts
    _unversioned(lab, {'carried': {}, 'weight': {'max_iters': 200, 'cis_only': False}})
    assert not convert(lab).reused and len(lab.calls) == 1


def test_changed_input_is_not_reused(lab):
    first = convert(lab)
    time.sleep(0.01)
    lab.data.write_text('hic, rewritten')
    second = convert(lab)
    assert not second.reused and second.folder != first.folder and len(lab.calls) == 2
