"""The shared heavy-job store (config `heavy_store:` / HICRUN_HEAVY_STORE): a heavy job that misses in the work folder
is answered in place from the store folder of its key, under any label (same input files, parameters, references,
image digest, heavy_version); a different key computes as usual; the store is never written; non-heavy jobs never
read it; without a store nothing changes."""
import json
import os
import shutil
import time
import types

import pytest

from hicrun import catalog, config, ledger, run


@pytest.fixture
def lab(tmp_path, monkeypatch):
    assets, images, work, store = tmp_path / 'assets', tmp_path / 'images', tmp_path / 'work', tmp_path / 'store'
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
    state = {'store': None, 'sha': 'abc'}
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(config, 'cache', lambda: None)
    monkeypatch.setattr(config, 'heavy_store', lambda: state['store'])
    monkeypatch.setattr(catalog, 'images', lambda: {'custardpy-3.6.1': {
        'local': 'fake.sif', 'sha256': state['sha'], 'size': 10, 'python': '/usr/bin/python3'}})
    calls = []

    def fake_run(argv, stdout=None, **kwargs):
        calls.append(argv)
        job = json.loads(open(argv[-1]).read())
        out = os.path.join(job['out_dir'], 'converted.cool')
        os.makedirs(job['out_dir'], exist_ok=True)
        open(out, 'w').write('cool')
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {'cool': out + '::/resolutions/10000'},
                                                   'facts': {'n': 1}, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)
    return types.SimpleNamespace(work=work, store=store, data=data, calls=calls, state=state)


def convert(lab, label='s1', recipe='hic_to_cool.py', measure='hic_to_cool', resolution=10000):
    return run.run_job(measure, label, recipe, {'hic': str(lab.data)}, {'resolution': resolution}, {})


def harvest(lab, measure='hic_to_cool'):
    """Move the work folder's finished jobs into the store, as the lab's harvest script holds them; start a new work
    folder (a new run)."""
    lab.store.mkdir(exist_ok=True)
    shutil.move(str(lab.work / 'jobs' / measure), str(lab.store / measure))
    shutil.rmtree(lab.work)


def snapshot(root):
    return sorted((str(p.relative_to(root)), p.stat().st_mtime_ns) for p in root.rglob('*'))


def test_the_same_key_is_read_in_place_from_the_store_under_any_label(lab):
    first = convert(lab)
    assert not first.reused and len(lab.calls) == 1
    key = first.folder.name.rsplit('-', 1)[1]
    harvest(lab)
    held = lab.store / 'hic_to_cool' / first.folder.name
    before = snapshot(lab.store)
    lab.state['store'] = lab.store
    again = convert(lab, label='ES_rep1')            # another label, the same job
    assert again.reused and len(lab.calls) == 1
    assert again.folder == held and again.extra == {'heavy_store': str(held)}
    assert again.files['cool'] == f'{held}/out/converted.cool::/resolutions/10000'   # moved to where the store holds it
    entry = [json.loads(x) for x in (lab.work / 'ledger.jsonl').read_text().splitlines()][-1]
    assert entry['reused'] and entry['folder'] == str(held)
    assert entry['heavy_store'] == {'folder': str(held), 'key': key}
    assert snapshot(lab.store) == before            # nothing written to the store


def test_a_different_key_computes_in_the_work_folder(lab):
    convert(lab)
    harvest(lab)
    before = snapshot(lab.store)
    lab.state['store'] = lab.store
    other = convert(lab, resolution=25000)          # another parameter
    assert not other.reused and len(lab.calls) == 2 and other.folder.parent == lab.work / 'jobs' / 'hic_to_cool'
    lab.state['sha'] = 'def'                        # another image digest
    assert not convert(lab).reused and len(lab.calls) == 3
    lab.state['sha'] = 'abc'
    os.utime(lab.data, (time.time() - 60, time.time() - 60))   # the input file changed
    assert not convert(lab).reused and len(lab.calls) == 4
    assert snapshot(lab.store) == before
    assert not any('heavy_store' in json.loads(x) for x in (lab.work / 'ledger.jsonl').read_text().splitlines())


def test_another_heavy_version_computes(lab, monkeypatch):
    convert(lab)
    harvest(lab)
    lab.state['store'] = lab.store
    monkeypatch.setitem(run.HEAVY, 'hic_to_cool.py', run.HEAVY['hic_to_cool.py'] + 1)
    assert not convert(lab).reused and len(lab.calls) == 2


def test_without_a_store_nothing_changes(lab):
    convert(lab)
    harvest(lab)
    assert not convert(lab).reused and len(lab.calls) == 2


def test_a_non_heavy_job_never_reads_the_store(lab):
    first = convert(lab, recipe='light.py', measure='light_step')
    harvest(lab, measure='light_step')
    lab.state['store'] = lab.store
    again = convert(lab, recipe='light.py', measure='light_step')
    assert not again.reused and len(lab.calls) == 2 and again.folder.name == first.folder.name


def test_plan_only_counts_a_store_hit_as_reused(lab, monkeypatch):
    convert(lab)
    harvest(lab)
    lab.state['store'] = lab.store
    monkeypatch.setattr(config, 'plan_only', lambda: True)
    assert convert(lab).reused and len(lab.calls) == 1
    with pytest.raises(run.PlanOnly):
        convert(lab, resolution=25000)


def test_the_store_is_a_config_file_entry_or_the_environment(tmp_path, monkeypatch):
    path = tmp_path / 'config.yaml'
    path.write_text(f'heavy_store: {tmp_path / "store"}\n')
    monkeypatch.setenv('HICRUN_CONFIG', str(path))
    monkeypatch.delenv('HICRUN_HEAVY_STORE', raising=False)
    config.config.cache_clear()
    try:
        assert config.heavy_store() == tmp_path / 'store'
        monkeypatch.setenv('HICRUN_HEAVY_STORE', str(tmp_path / 'other'))
        assert config.heavy_store() == tmp_path / 'other'
    finally:
        config.config.cache_clear()
