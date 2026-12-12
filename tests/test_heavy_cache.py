"""The read-only heavy-job cache (config `cache:`): a heavy job that misses in the work folder is copied from the cache
when its folder is finished there (file times kept, result.json last) and reused; nothing else of the cache appears in
the work folder; non-heavy jobs never read it."""
import hashlib
import json
import os
import shutil
import time
import types

import pytest

from hicrun import catalog, config, run


@pytest.fixture
def lab(tmp_path, monkeypatch):
    assets, images, work, cache = tmp_path / 'assets', tmp_path / 'images', tmp_path / 'work', tmp_path / 'cache'
    (assets / 'recipes').mkdir(parents=True)
    images.mkdir()
    (assets / 'recipes' / 'hic_to_cool.py').write_text('print(1)\n')
    (assets / 'recipes' / 'light.py').write_text('print(2)\n')
    sif = images / 'fake.sif'
    sif.write_bytes(b'x' * 10)
    data = tmp_path / 'map.hic'
    data.write_text('hic')
    old = time.time() - 3600
    for path in (sif, data):
        os.utime(path, (old, old))
    state = {'cache': None}
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(config, 'cache', lambda: state['cache'])
    monkeypatch.setattr(catalog, 'images', lambda: {'custardpy-3.6.1': {'local': 'fake.sif', 'sha256': hashlib.sha256(b'x' * 10).hexdigest(), 'size': 10,
                                                                         'python': '/usr/bin/python3'}})
    calls = []

    def fake_run(argv, stdout=None, **kwargs):
        calls.append(argv)
        job = json.loads(open(argv[-1]).read())
        out = os.path.join(job['out_dir'], 'converted.cool')
        os.makedirs(job['out_dir'], exist_ok=True)
        open(out, 'w').write('cool')
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {'cool': out}, 'facts': {'n': 1}, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)
    return types.SimpleNamespace(work=work, cache=cache, data=data, calls=calls, state=state)


def convert(lab, recipe='hic_to_cool.py', measure='hic_to_cool'):
    return run.run_job(measure, 's1', recipe, {'hic': str(lab.data)}, {'resolution': 10000}, {})


def harvest(lab, measure='hic_to_cool'):
    """Move the work folder's finished jobs into the cache, as a harvested seed holds them."""
    lab.cache.mkdir(exist_ok=True)
    shutil.move(str(lab.work / 'jobs' / measure), str(lab.cache / measure))
    shutil.rmtree(lab.work)


def test_a_heavy_miss_is_copied_from_the_cache_and_reused(lab):
    first = convert(lab)
    assert not first.reused and len(lab.calls) == 1
    name = first.folder.name
    cool = first.folder / 'out' / 'converted.cool'
    os.utime(cool, ns=(1795772245686380186, 1795772245686380186))
    harvest(lab)
    lab.state['cache'] = lab.cache
    again = convert(lab)
    assert again.reused and len(lab.calls) == 1
    assert again.folder == lab.work / 'jobs' / 'hic_to_cool' / name
    copied = again.folder / 'out' / 'converted.cool'
    assert copied.read_text() == 'cool' and copied.stat().st_mtime_ns == 1795772245686380186
    assert sorted(p.name for p in (lab.work / 'jobs' / 'hic_to_cool').iterdir()) == [name]
    assert (lab.cache / 'hic_to_cool' / name / 'result.json').is_file()  # the cache is only read


def test_only_the_asked_folder_is_copied(lab):
    convert(lab)
    harvest(lab)
    other = lab.cache / 'hic_to_cool' / 's2-0123456789abcdef'
    other.mkdir()
    (other / 'result.json').write_text('{}')
    lab.state['cache'] = lab.cache
    convert(lab)
    assert not (lab.work / 'jobs' / 'hic_to_cool' / other.name).exists()


def test_without_a_cache_or_a_finished_folder_the_job_computes(lab, monkeypatch):
    monkeypatch.setenv('HICRUN_CONVERSION_CACHE', 'off')
    first = convert(lab)
    harvest(lab)
    (lab.cache / 'hic_to_cool' / first.folder.name / 'result.json').unlink()
    lab.state['cache'] = lab.cache
    assert not convert(lab).reused and len(lab.calls) == 2
    shutil.rmtree(lab.work)
    lab.state['cache'] = None
    assert not convert(lab).reused and len(lab.calls) == 3


def test_a_non_heavy_job_never_reads_the_cache(lab):
    first = convert(lab, recipe='light.py', measure='light_step')
    harvest(lab, measure='light_step')
    lab.state['cache'] = lab.cache
    again = convert(lab, recipe='light.py', measure='light_step')
    assert not again.reused and len(lab.calls) == 2 and again.folder.name == first.folder.name


def test_the_cache_is_a_config_file_entry(tmp_path, monkeypatch):
    path = tmp_path / 'config.yaml'
    path.write_text(f'cache: {tmp_path / "seed"}\n')
    monkeypatch.setenv('HICRUN_CONFIG', str(path))
    config.config.cache_clear()
    try:
        assert config.cache() == tmp_path / 'seed'
    finally:
        config.config.cache_clear()
