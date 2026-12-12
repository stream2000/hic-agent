"""A measure that asks for a CUDA device (cost gpu) runs with --nv and its device when HICRUN_GPU names one, keyed by
the backend; loop_calls is a heavy step (content version)."""
import hashlib
import json
import os
import time
import types

import pytest

from hicrun import catalog, config, run

PARAMS = {'caller': 'auto', 'resolution': 5000}
MEASURES = {'loop_calls': {'name': 'loop_calls', 'recipe': 'loop_calls.py',
                           'cost': {'cores': 4, 'gpu': {'when': [{'caller': 'hiccups'},
                                                                 {'caller': 'auto', 'without': ['registered_loop']}]}}},
            'plain': {'name': 'plain', 'recipe': 'plain.py', 'cost': {'cores': 1}}}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    assets, images, work = tmp_path / 'assets', tmp_path / 'images', tmp_path / 'work'
    (assets / 'recipes').mkdir(parents=True)
    images.mkdir()
    (assets / 'recipes' / '_loops.py').write_text('def stats():\n    return 1\n')
    (assets / 'recipes' / 'loop_calls.py').write_text('from _loops import stats\n')
    (assets / 'recipes' / 'plain.py').write_text('pass\n')
    sif = images / 'fake.sif'
    sif.write_bytes(b'x' * 10)
    data = tmp_path / 'map.mcool'
    data.write_text('cool')
    os.utime(data, (time.time() - 1800, time.time() - 1800))
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(catalog, 'images', lambda: {'custardpy-3.6.1': {'local': 'fake.sif', 'sha256': hashlib.sha256(b'x' * 10).hexdigest(), 'size': 10,
                                                                         'python': '/usr/bin/python3'}})
    monkeypatch.setattr(catalog, 'get', lambda name: ('measure', MEASURES[name]))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('TMPDIR', str(tmp_path / 'tmp-a'))
    monkeypatch.delenv('HICRUN_GPU', raising=False)
    calls = []

    def fake_run(argv, stdout=None, **kwargs):
        calls.append(argv)
        job = json.loads(open(argv[-1]).read())
        facts = {'caller': 'HiCCUPS', 'backend': job.get('backend', 'cpu'), 'deduplication': 'exact'}
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {}, 'facts': facts, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)
    return types.SimpleNamespace(assets=assets, work=work, data=data, sif=sif, calls=calls, tmp=tmp_path)


def call(params=None, measure='loop_calls', label='s', inputs=None):
    return run.run_job(measure, label, MEASURES[measure]['recipe'],
                       {'map': f'{call.data}::/resolutions/5000', **(inputs or {})}, dict(params or PARAMS), {})


@pytest.fixture(autouse=True)
def _data(lab):
    call.data = lab.data


def test_no_device_runs_on_the_cpu(lab):
    result = call()
    argv = lab.calls[0]
    assert '--nv' not in argv and not any('CUDA_VISIBLE_DEVICES' in a for a in argv)
    job = json.loads((result.folder / 'job.json').read_text())
    assert 'backend' not in job and len(job['heavy_version']) == 64


def test_device_binds_nv_and_its_index_and_keys_the_backend(lab, monkeypatch):
    cpu = call()
    monkeypatch.setenv('HICRUN_GPU', '0')
    gpu = call()
    argv = lab.calls[-1]
    assert argv[:3] == ['/usr/bin/apptainer', 'exec', '--nv']
    assert 'CUDA_VISIBLE_DEVICES=0' in argv[argv.index('--env') + 1].split(',')
    job = json.loads((gpu.folder / 'job.json').read_text())
    assert job['backend'] == 'cuda' and job['gpu'] == '0'
    assert gpu.folder != cpu.folder and not gpu.reused and len(lab.calls) == 2
    monkeypatch.setenv('HICRUN_GPU', '1')                 # the device is not part of the key
    again = call()
    assert again.reused and again.folder == gpu.folder
    entry = [json.loads(x) for x in (lab.work / 'ledger.jsonl').read_text().splitlines()][1]
    assert entry['backend'] == 'cuda' and entry['gpu'] == '0'


def test_device_only_for_the_parameters_that_ask(lab, monkeypatch):
    monkeypatch.setenv('HICRUN_GPU', '0')
    call({'caller': 'dots', 'resolution': 5000})
    call(measure='plain')
    assert all('--nv' not in argv for argv in lab.calls)


def test_device_only_for_jobs_that_call(lab, monkeypatch):
    """caller auto with registered calls bound reads them: no device, no lock, no backend in the key (review L1)."""
    monkeypatch.setenv('HICRUN_GPU', '0')
    registered = {'registered_loop': {'path': str(lab.data)}}
    read = call(inputs=registered, label='r')
    assert '--nv' not in lab.calls[-1] and 'backend' not in json.loads((read.folder / 'job.json').read_text())
    forced = call({'caller': 'hiccups', 'resolution': 5000}, inputs=registered, label='h')
    assert '--nv' in lab.calls[-1] and json.loads((forced.folder / 'job.json').read_text())['backend'] == 'cuda'
    assert run.gpu_device('loop_calls', PARAMS, {'map': 'x'}) == '0'
    assert run.gpu_device('loop_calls', PARAMS, {'map': 'x', **registered}) is None


def test_helper_edit_invalidates_calls_and_a_cpu_folder_is_not_reused_for_the_gpu(lab, monkeypatch):
    first = call()
    (lab.assets / 'recipes' / '_loops.py').write_text('def stats():\n    return 2\n')
    edited = call()
    assert not edited.reused and edited.folder != first.folder
    (lab.assets / 'recipes' / '_loops.py').write_text('def stats():\n    return 1\n')
    moved = first.folder.with_name('s-0000000000000000')        # an earlier key of the same CPU job
    first.folder.rename(moved)
    assert call(label='t').folder == moved
    monkeypatch.setenv('HICRUN_GPU', '0')
    assert not call(label='t').reused


def test_one_job_per_device_at_a_time(lab, monkeypatch):
    """The device lock is one per-user path, whatever the session's TMPDIR (review L2)."""
    monkeypatch.setenv('HICRUN_GPU', '0')
    monkeypatch.setenv('TMPDIR', str(lab.tmp / 'tmp-b'))              # another session's temp folder
    path = lab.tmp / 'home' / '.cache' / 'hicrun' / 'locks' / f'gpu-{os.uname().nodename}-0.lock'
    assert run.lock_dir() == path.parent
    lock = open(path, 'w')
    run.fcntl.flock(lock, run.fcntl.LOCK_EX)
    import threading
    done = []
    worker = threading.Thread(target=lambda: done.append(call()))
    worker.start()
    time.sleep(0.5)
    assert not done
    run.fcntl.flock(lock, run.fcntl.LOCK_UN)
    worker.join(10)
    assert done and not done[0].error


def test_gpu_wait_leaves_the_worker_and_core_for_cpu(lab, monkeypatch):
    import threading
    from hicrun import schedule

    monkeypatch.setenv('HICRUN_GPU', '0')
    ready = threading.Event()

    def job(measure, params, cores):
        if measure == 'loop_calls':
            assert ready.wait(5)
        with schedule.reserve(cores):
            ready.set()
            return measure

    monkeypatch.setattr(run, 'run_job', job)
    jobs = [{'measure': 'loop_calls', 'params': {'caller': 'hiccups'}}, {'measure': 'plain', 'params': {}}]
    assert run.run_many(jobs, total_cores=1) == ['loop_calls', 'plain']
