"""The shared heavy-job store (config `heavy_store:` / HICRUN_HEAVY_STORE): a heavy job that misses in the work folder
is answered in place from the store folder of its key, under any label (same input files, parameters, references,
image digest, heavy_version); a different key computes as usual; the store is never written; non-heavy jobs never
read it; without a store nothing changes."""
import hashlib
import json
import os
import shutil
import time
import types

import pytest

from hicrun import catalog, config, conversion_cache, run, schedule
from hicrun.run import would_run  # conftest stubs run.would_run for tests with fake recipes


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
    state = {'store': None, 'sha': hashlib.sha256(sif.read_bytes()).hexdigest()}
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
        facts = {'n': 1, 'balance': {'scope': state.get('scope', 'genome-wide')}}
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {'cool': out + '::/resolutions/10000'},
                                                   'facts': facts, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)
    return types.SimpleNamespace(work=work, store=store, data=data, calls=calls, state=state)


def convert(lab, label='s1', recipe='hic_to_cool.py', measure='hic_to_cool', resolution=10000, cores=1):
    return run.run_job(measure, label, recipe, {'hic': str(lab.data)}, {'resolution': resolution}, {}, cores=cores)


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
    sif = config.images() / 'fake.sif'
    original = sif.read_bytes()
    sif.replace(sif.with_suffix('.old'))
    sif.write_bytes(b'y' * 10)
    lab.state['sha'] = hashlib.sha256(sif.read_bytes()).hexdigest()
    assert not convert(lab).reused and len(lab.calls) == 3
    sif.with_suffix('.old').replace(sif)
    lab.state['sha'] = hashlib.sha256(original).hexdigest()
    lab.data.write_text('new hic content')
    assert not convert(lab).reused and len(lab.calls) == 4
    assert snapshot(lab.store) == before
    assert not any('heavy_store' in json.loads(x) for x in (lab.work / 'ledger.jsonl').read_text().splitlines())


def test_another_heavy_version_computes(lab):
    convert(lab)
    harvest(lab)
    lab.state['store'] = lab.store
    (config.assets() / 'recipes' / 'cache.yaml').write_text('hic_to_cool.py: 3\n')
    assert not convert(lab).reused and len(lab.calls) == 2


def test_a_conversion_is_reused_by_content_across_work_folders(lab):
    first = convert(lab, cores=2)
    published = first.folder / 'out' / 'converted.cool'
    mtime = published.stat().st_mtime_ns
    moved = lab.data.with_name('same-bytes.hic')
    shutil.copyfile(lab.data, moved)
    lab.data = moved
    harvest(lab)
    second = convert(lab, label='another_sample', cores=4)
    local = second.folder / 'out' / 'converted.cool'
    assert second.reused and len(lab.calls) == 1
    assert second.files['cool'] == f'{local}::/resolutions/10000'
    assert local.read_text() == 'cool' and local.stat().st_mtime_ns == mtime
    assert json.loads((second.folder / 'job.json').read_text())['nproc'] == 2


def test_a_cis_conversion_with_another_core_count_is_not_restored(lab, monkeypatch):
    lab.state['scope'] = 'cis-only'
    convert(lab, cores=2)
    harvest(lab)
    monkeypatch.setattr(config, 'plan_only', lambda: True)
    with pytest.raises(run.PlanOnly):
        convert(lab, cores=4)
    monkeypatch.setattr(config, 'plan_only', lambda: False)
    second = convert(lab, cores=4)
    assert not second.reused and len(lab.calls) == 2


def test_batch_preview_and_plan_respect_the_cores_of_each_cis_conversion(lab, monkeypatch):
    lab.state['scope'] = 'cis-only'
    convert(lab, cores=2)
    harvest(lab)
    monkeypatch.setattr(config, 'cores', lambda: 4)
    job = dict(measure='hic_to_cool', label='s1', recipe_name='hic_to_cool.py', inputs={'hic': str(lab.data)},
               params={'resolution': 10000}, references={})
    assert not would_run([job], cores_per_job=2)
    assert not would_run([dict(job, allocated_cores=2)], cores_per_job=4)
    with schedule.use(2):
        assert not would_run([job], cores_per_job=4)

    jobs = [job, dict(job, label='s2', params={'resolution': 25000})]
    preview = would_run(jobs, cores_per_job=4)
    assert [j['label'] for j in preview] == ['s1', 's2']
    monkeypatch.setattr(config, 'plan_only', lambda: True)
    with pytest.raises(run.PlanOnly) as plan:
        run.run_many(jobs, cores_per_job=4)
    assert plan.value.jobs == preview
    assert not (lab.work / 'jobs').exists() and len(lab.calls) == 1

    monkeypatch.setattr(config, 'plan_only', lambda: False)
    results = run.run_many(jobs, cores_per_job=4)
    assert [str(r.folder) for r in results if not r.reused] == [j['folder'] for j in preview]
    assert len(lab.calls) == 3


def test_plan_only_never_launches_a_recipe_if_restoring_the_conversion_fails(lab, monkeypatch):
    convert(lab)
    harvest(lab)
    monkeypatch.setattr(config, 'plan_only', lambda: True)

    def fail_copy(*args, **kwargs):
        raise OSError('cache no longer available')

    monkeypatch.setattr(shutil, 'copytree', fail_copy)
    with pytest.raises(run.PlanOnly):
        convert(lab)
    assert len(lab.calls) == 1


def test_a_conversion_with_a_missing_cached_cooler_is_computed(lab):
    convert(lab)
    harvest(lab)
    cached, = config.conversion_cache().glob('*/out/converted.cool')
    cached.unlink()
    assert not convert(lab).reused and len(lab.calls) == 2


def test_content_change_is_detected_even_with_the_same_size_and_mtime(lab, monkeypatch):
    old = lab.data.stat()
    # Both writes land in one filesystem tick. Even ctime looks unchanged.
    monkeypatch.setattr(conversion_cache, 'os', types.SimpleNamespace(stat=lambda path: old, fstat=lambda fd: old))
    monkeypatch.setattr(conversion_cache, 'time_ns', lambda: old.st_ctime_ns)
    first = convert(lab)
    lab.data.write_text('hix')
    os.utime(lab.data, ns=(old.st_atime_ns, old.st_mtime_ns))
    second = convert(lab)
    assert not second.reused and second.folder != first.folder and len(lab.calls) == 2
    assert convert(lab).folder == second.folder


def test_without_a_store_or_conversion_cache_the_job_runs_again(lab, monkeypatch):
    monkeypatch.setenv('HICRUN_CONVERSION_CACHE', 'off')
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
