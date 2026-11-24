"""Worker images and runner mode control reuse through explain and dispatch."""

from copy import deepcopy
from hashlib import sha256
import json
import sys
from pathlib import Path

import pytest
import yaml

from hicagent import runners
from hicagent.schema import StepInput
from hicagent_config import Config
from tests.core.runtime.test_protocol import project  # noqa: F401


def test_dispatch_refuses_worker_mode_changed_after_confirmation(project, execution_flow, monkeypatch):
    from hicagent import executor

    flow, register = execution_flow
    register(b'image v1')
    monkeypatch.setenv('HICAGENT_RUNNER', 'image')
    plan = project.ws.explain(flow=flow, params={'choice': 1})
    original = executor.environment

    def changed(config, library, step):
        monkeypatch.setenv('HICAGENT_RUNNER', 'host')
        return original(config, library, step)

    monkeypatch.setattr(executor, 'environment', changed)
    result = project.ws.run_plan(plan['plan_id'])
    assert result['status'] == 'failed'
    receipt = project.ws.store.read_receipt(result['run_id'])
    assert 'Execution environment changed after compilation' in json.dumps(receipt['errors'])
    assert not any(step.get('outputs') for step in receipt['steps'])


@pytest.fixture
def execution_flow(project, monkeypatch):
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '1')
    manifest = project.assets / 'assetset.yaml'
    manifest.write_text(manifest.read_text() + 'execution_environment: hicagent-assets\n')
    operator_specs = project.assets / 'operators' / 'toy.yaml'
    specs = yaml.safe_load(operator_specs.read_text())
    specs['operators']['toy']['environment'] = 'stable'
    operator_specs.write_text(yaml.safe_dump(specs))

    images = project.assets / 'references' / 'images'
    images.mkdir(parents=True)
    worker_image = project.root / 'worker.sif'
    stable_image = project.root / 'stable.sif'
    stable_image.write_bytes(b'stable image')

    def image_record(path):
        data = path.read_bytes()
        return {'path': str(path), 'external': True, 'sha256': sha256(data).hexdigest(), 'size': len(data),
                'python': '/opt/synthetic/bin/python'}

    def register(worker_bytes):
        replacement = worker_image.with_suffix('.new')
        replacement.write_bytes(worker_bytes)
        replacement.replace(worker_image)
        record = image_record(worker_image)
        (images / 'hicagent-assets.yaml').write_text(yaml.safe_dump(record))
        (images / 'stable.yaml').write_text(yaml.safe_dump(image_record(stable_image)))
        project.ws.register_assets()
        return record['sha256']

    flow = project.root / 'flow.yaml'
    script = project.root / 'inline.py'
    script.write_text(
        'from hicagent.asset_api import StepOutput\n'
        'from .helper import VALUE\n'
        'def run(ctx, inputs, params):\n'
        '    path = ctx.staging / "inline.txt"\n'
        '    path.write_text(VALUE)\n'
        '    return StepOutput(files={"out": path})\n'
    )
    (project.root / 'helper.py').write_text('VALUE = "inline result"\n')
    query = deepcopy(project.template)
    query['name'] = 'execution-identity'
    query['steps'].append({'id': 'inline', 'script': script.name, 'in': {}, 'inputs': {},
                           'outputs': {'out': {'type': 'toy'}}})
    query['outputs']['inline'] = {'type': 'toy', 'from': 'inline'}
    flow.write_text(yaml.safe_dump(query))

    # Keep real image verification, worker protocol, compiler and cache. Only
    # replace the launch command so this test can run without Apptainer.
    monkeypatch.setattr(runners, '_argv',
                        lambda *args: [sys.executable, '-B', '-u', '-m', 'hicagent.step'])
    yield flow, register


def test_confirmed_steps_reuse_only_in_the_same_execution_environment(project, execution_flow, monkeypatch):
    flow, register = execution_flow
    ws = project.ws
    digest = register(b'image v1')

    def explain_and_run(expected, **invocation):
        plan = ws.explain(params={'choice': 1}, **invocation)
        assert plan['status'] == 'ready', plan['decisions']
        explained = ws.store.read_receipt(plan['explain_run_id'])
        assert {step['id']: step['reuse']['status'] for step in explained['expanded']} == {
            name: 'reuse' if run_id else 'compute' for name, run_id in expected.items()
        }
        result = ws.run_plan(plan['plan_id'])
        assert result['status'] == 'completed', result
        receipt = ws.store.read_receipt(result['run_id'])
        assert receipt['plan_identity'] == explained['plan_identity']
        versions = {step['id']: step['version'] for step in explained['expanded']}
        assert {step['id']: step['version'] for step in receipt['expanded']} == versions
        jobs = {step['id']: step for step in receipt['steps']}
        assert {name: job['reused_from'] for name, job in jobs.items()} == expected
        return receipt['run_id'], versions, jobs

    compute = {'inline': None, 'choose': None}
    host, _, host_jobs = explain_and_run(compute, flow=flow)
    assert all(job['environment']['mode'] == 'host' for job in host_jobs.values())

    monkeypatch.setenv('HICAGENT_RUNNER', 'image')
    first_image, first_versions, first_jobs = explain_and_run(compute, flow=flow)
    assert all(job['environment']['mode'] == 'image' for job in first_jobs.values())
    assert first_jobs['inline']['environment']['sha256'] == digest
    explain_and_run({'inline': first_image, 'choose': first_image}, flow=flow)

    digest = register(b'image v2')
    second_image, second_versions, second_jobs = explain_and_run({'inline': None, 'choose': first_image}, flow=flow)
    assert second_jobs['inline']['environment']['sha256'] == digest
    assert second_versions['inline'] != first_versions['inline']
    explain_and_run({'inline': second_image, 'choose': first_image}, flow=flow)

    monkeypatch.setenv('HICAGENT_RUNNER', 'host')
    # the host runner runs no image, so the image installed since does not make its earlier result stale
    explain_and_run({'inline': host, 'choose': host}, flow=flow)


def test_script_candidate_pins_the_same_registered_environment_as_an_operator(project, execution_flow):
    flow, register = execution_flow
    ws = project.ws
    image = register(b'image v1')
    document = yaml.safe_load(flow.read_text())
    script = document['steps'][-1]
    script.update(defines='inline_value', method={'does': 'Write the fixture value.',
                                                 'reference': {'source': 'Toy fixture'}})

    def publish():
        flow.write_text(yaml.safe_dump(document))
        ran = ws.run(flow=flow, params={'choice': 1})
        receipt = ws.store.read_receipt(ran['run_id'])
        assert ran['status'] == 'completed', ran
        [published] = receipt['published_measures']
        job = next(row for row in receipt['steps'] if row['id'] == 'inline')
        return published['revision'], job['reuse_key']

    first, key = publish()
    page = ws.describe('inline_value')
    assert page['environment'] == 'hicagent-assets'
    assert page['environment_identity']['environment']['sha256'] == image
    script.update(environment='stable', replaces=first)
    second, other_key = publish()
    assert first != second and key != other_key
    by_name = ws.compose(['inline_value'])
    [job] = ws.store.read_receipt(by_name['run_id'])['steps']
    assert job['reuse_key'] == other_key and job['reused_from']

    stable = project.root / 'stable.sif'
    stable.write_bytes(b'changed stable image')
    register(b'image v1')
    with pytest.raises(ValueError, match='image'):
        ws.compose(['inline_value'], plan_only=True)
    script['replaces'] = second
    third, changed_key = publish()
    # the revision follows the image the script is pinned to; this flow runs on the host, which runs no image, so the
    # key of the job (code, runtime, execution, params, inputs) is the one it had
    assert third != second and changed_key == other_key


def test_image_runner_without_an_installed_image_is_refused_at_explain(project, tmp_path, monkeypatch):
    images = tmp_path / 'images'
    images.mkdir()
    monkeypatch.setenv('HICAGENT_RUNNER', 'image')
    monkeypatch.setenv('HICAGENT_IMAGES', str(images))
    with pytest.raises(ValueError, match='no image for environment hicagent-assets') as refusal:
        project.ws.explain(query='toy', params={'choice': 1})
    assert 'build-assets-image.sh' in str(refusal.value) and 'HICAGENT_RUNNER=host' in str(refusal.value)
    assert list((project.ws.store.root / 'runs').glob('*')) == []


def test_image_runner_refuses_a_work_path_under_dev_shm_once_before_any_step(project, execution_flow, monkeypatch):
    flow, register = execution_flow
    register(b'image v1')
    monkeypatch.setenv('HICAGENT_RUNNER', 'image')
    monkeypatch.setenv('HICAGENT_SCRATCH', '/dev/shm/hicagent-no-such-scratch')

    def started(*args, **kwargs):
        pytest.fail('a step was started')

    monkeypatch.setattr(runners.LocalRunner, 'submit', started)
    for call in (lambda: project.ws.explain(flow=flow, params={'choice': 1}),
                 lambda: project.ws.run(flow=flow, params={'choice': 1})):
        with pytest.raises(RuntimeError, match='/dev/shm/hicagent-no-such-scratch is under /dev/shm'):
            call()
    assert list((project.ws.store.root / 'runs').glob('*')) == []


def test_image_runner_refuses_an_input_under_dev_shm_with_its_path(monkeypatch):
    monkeypatch.setenv('HICAGENT_RUNNER', 'image')
    obj = StepInput('map-1', 'matrix', Path('/dev/shm/in/s.mcool'), None, {})
    store = type('Store', (), {'resolve': lambda self, oid: obj})()
    library = type('Library', (), {'references': {}})()
    with pytest.raises(RuntimeError, match='/dev/shm/in/s.mcool is under /dev/shm'):
        runners.check_runner_paths(Config(), inputs=(store, library, ['map-1']))
    monkeypatch.setenv('HICAGENT_RUNNER', 'host')
    runners.check_runner_paths(Config(), inputs=(store, library, ['map-1']))


def test_a_symlink_into_dev_shm_is_refused_like_the_path_it_points_to(tmp_path):
    from hicagent.container import check_bindable
    (tmp_path / 'link').symlink_to('/dev/shm')
    with pytest.raises(RuntimeError, match='is under /dev/shm'):
        check_bindable(tmp_path / 'link' / 'in' / 's.mcool')
    check_bindable(tmp_path / 'in' / 's.mcool')


def test_installed_image_sidecar_replaces_the_registered_record(project, execution_flow, monkeypatch):
    flow, register = execution_flow
    register(b'image v1')
    installed = project.root / 'worker.sif'
    installed.write_bytes(b'image rebuilt')
    sidecar = {'sha256': sha256(b'image rebuilt').hexdigest(), 'size': len(b'image rebuilt'),
               'python': '/opt/synthetic/bin/python'}
    installed.with_name('worker.sif.json').write_text(json.dumps(sidecar))
    monkeypatch.setenv('HICAGENT_RUNNER', 'host')       # the host runner runs no image: its versions ignore the sidecar
    assert project.ws.library().image_records['hicagent-assets']['sha256'] == sha256(b'image v1').hexdigest()
    monkeypatch.setenv('HICAGENT_RUNNER', 'image')
    plan = project.ws.explain(flow=flow, params={'choice': 1})
    result = project.ws.run_plan(plan['plan_id'])
    assert result['status'] == 'completed', result
    jobs = project.ws.store.read_receipt(result['run_id'])['steps']
    assert {job['environment']['sha256'] for job in jobs} == {sidecar['sha256'], sha256(b'stable image').hexdigest()}
