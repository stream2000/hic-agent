"""Plan-only sessions (HICRUN_PLAN_ONLY or `plan_only:` in the config file): a call is checked and keyed as usual, no
new job runs, a finished job is still reused, and the agent's own call that would run a job is recorded
(<work>/PLAN-CALLS.jsonl and a run log line `planned, not run`), prints a short page and ends the process with code 0.
The job keys are the ones a real run uses. Off by default."""
import json
import os
import time
import types

import pytest

from hicrun import api, catalog, config, run, runlog

from test_registered_inputs import _two_maps


@pytest.fixture
def lab(tmp_path, monkeypatch):
    assets, images, work = tmp_path / 'assets', tmp_path / 'images', tmp_path / 'work'
    (assets / 'recipes').mkdir(parents=True)
    images.mkdir()
    for name in ('light.py', 'calls.py', 'map_depth.py'):
        (assets / 'recipes' / name).write_text('print(2)\n')
    sif = images / 'fake.sif'
    sif.write_bytes(b'x' * 10)
    data = tmp_path / 'map.mcool'
    data.write_text('cool')
    old = time.time() - 3600
    for path in (sif, data):
        os.utime(path, (old, old))
    monkeypatch.setattr(config, 'assets', lambda: assets)
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(config, 'cache', lambda: None)
    monkeypatch.setattr(catalog, 'images', lambda: {'custardpy-3.6.1': {'local': 'fake.sif', 'sha256': 'abc', 'size': 10,
                                                                         'python': '/usr/bin/python3'}})
    monkeypatch.delenv('HICRUN_PLAN_ONLY', raising=False)
    calls = []

    def fake_run(argv, stdout=None, **kwargs):
        calls.append(argv)
        job = json.loads(open(argv[-1]).read())
        open(job['result'], 'w').write(json.dumps({'tables': {}, 'files': {}, 'facts': {}, 'notes': []}))
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(run.subprocess, 'run', fake_run)
    return types.SimpleNamespace(work=work, data=data, calls=calls, monkeypatch=monkeypatch)


def job(lab, label='s1'):
    return dict(measure='light', label=label, recipe_name='light.py', inputs={'map': str(lab.data)},
                params={'resolution': 10000}, references={})


def test_off_by_default_and_not_turned_off_once_on(lab, tmp_path):
    assert not config.plan_only()
    lab.monkeypatch.setenv('HICRUN_PLAN_ONLY', '1')
    assert config.plan_only()
    # set in the config file: the environment cannot turn it off (an agent under test tried HICRUN_PLAN_ONLY=0)
    lab.monkeypatch.setenv('HICRUN_PLAN_ONLY', '0')
    lab.monkeypatch.setattr(config, 'config', lambda: {'plan_only': True})
    assert config.plan_only()
    system = tmp_path / 'etc-config.yaml'
    system.write_text('plan_only: true\n')
    lab.monkeypatch.setattr(config, 'config', lambda: {'plan_only': False})   # another config file named in the env
    lab.monkeypatch.setattr(config, 'SYSTEM_CONFIG', system)
    assert config.plan_only()
    system.write_text('cache: /x\n')
    assert not config.plan_only()


def test_no_job_runs_and_the_keys_are_the_real_ones(lab):
    lab.monkeypatch.setenv('HICRUN_PLAN_ONLY', '1')
    with pytest.raises(run.PlanOnly) as stop:
        run.run_many([job(lab, 's1'), job(lab, 's2')])
    assert stop.value.code == 0 and not lab.calls and not (lab.work / 'jobs').exists()   # nothing run, nothing written
    planned = stop.value.jobs
    assert [j['label'] for j in planned] == ['s1', 's2'] and planned[0]['params'] == {'resolution': 10000}
    with pytest.raises(run.PlanOnly):                          # a job asked directly (compare's route) stops the same
        run.run_job(**job(lab, 's1'))
    lab.monkeypatch.delenv('HICRUN_PLAN_ONLY')
    done = run.run_many([job(lab, 's1'), job(lab, 's2')])
    assert [r.folder.name for r in done] == [f"{j['label']}-{j['key']}" for j in planned]
    assert [str(r.folder) for r in done] == [j['folder'] for j in planned]


def test_a_finished_job_is_reused_in_a_plan_only_session(lab):
    run.run_many([job(lab, 's1')])
    lab.monkeypatch.setenv('HICRUN_PLAN_ONLY', '1')
    again = run.run_many([job(lab, 's1')])                    # all reused: the batch goes through
    assert again[0].reused and len(lab.calls) == 1
    with pytest.raises(run.PlanOnly) as stop:                 # one of two to run: only that one is listed
        run.run_many([job(lab, 's1'), job(lab, 's2')])
    assert [j['label'] for j in stop.value.jobs] == ['s2'] and len(lab.calls) == 1


def test_the_agents_call_is_recorded_and_ends_the_process(tmp_path, monkeypatch, capsys):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})

    def stop_many(jobs, cores_per_job=1):
        raise run.PlanOnly([{'measure': j['measure'], 'label': j['label'], 'key': 'k', 'params': j['params']}
                            for j in jobs])

    monkeypatch.setattr(api, 'run_many', stop_many)
    monkeypatch.setenv('HICRUN_PLAN_ONLY', '1')
    with pytest.raises(SystemExit) as end:
        api.measure('calls', ds, samples=['a', 'b'], resolution=5000, label='x')
    assert end.value.code == 0
    lines = runlog.entries()
    assert [(x['kind'], x['name'], x['label'], x['status']) for x in lines] == \
        [('measure', 'calls', 'x', 'planned, not run')]
    record = json.loads((tmp_path / 'work' / 'PLAN-CALLS.jsonl').read_text())
    assert record['number'] == 1 and record['name'] == 'calls' and record['call']['given'] == {'resolution': 5000}
    assert record['call']['samples'] == ['a', 'b'] and record['jobs'] and record['jobs'][0]['label'] in ('a', 'b')
    page = capsys.readouterr().out
    assert page.startswith('# measure calls (label x): planned, not run') and 'PLAN.md' in page
    assert 'cannot be turned off' in page and 'the plan, not the answer' in page
    assert 'PLAN-CALLS.jsonl' in page and 'run log line 1' in page


def test_a_query_records_its_parameters_with_defaults(tmp_path, monkeypatch, capsys):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    code = tmp_path / 'q.py'
    code.write_text('def run(hic, ds, params, folder):\n'
                    "    hic.measure('calls', ds, samples=['a', 'b'])\n")
    record = {'name': 'q', 'code': 'q.py', 'parameters': {
        'cutoff': {'default': 0.3, 'type': 'float', 'decision': 'how much of a bin may be missing'}}}
    get = api.catalog.get
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('query', record) if name == 'q' else get(name))
    monkeypatch.setattr(api.catalog, 'query_code', lambda r: code)
    monkeypatch.setattr(api, 'run_many', lambda jobs, cores_per_job=1: (_ for _ in ()).throw(run.PlanOnly(
        [{'measure': j['measure'], 'label': j['label'], 'key': 'k'} for j in jobs])))
    monkeypatch.setenv('HICRUN_PLAN_ONLY', '1')
    with pytest.raises(SystemExit):
        api.query('q', ds)
    assert [(x['kind'], x['status']) for x in runlog.entries()] == [('query', 'planned, not run')]   # one line
    rec = json.loads((tmp_path / 'work' / 'PLAN-CALLS.jsonl').read_text())
    assert rec['call']['resolved'] == {'cutoff': 0.3} and rec['jobs'][0]['measure'] in ('calls', 'map_depth')
    assert capsys.readouterr().out.count('planned, not run') == 1
