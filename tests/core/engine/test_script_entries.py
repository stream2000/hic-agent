"""D72 script entries: an operator whose entry is its own script, run directly in the operator's registered image with
a file contract (job.json in; output files and result.json out). The image is a stand-in: under the image runner the
transport is replaced by one that checks the apptainer command and runs the in-image part on this machine. What is
tested is the contract: what enters the version, what the script is given, what comes back, refusals and failures."""
from dataclasses import replace
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from hicagent import executor, runners
from hicagent.container import THREAD_LIMITS
from hicagent.library.load import Library, Operator
from hicagent.runners import WORKER_CODE
from hicagent.schema import StepContext, StepInput
from hicagent.step import StepSpec, run_step
from hicagent.workspace.store import Store

SCRIPT = r'''
import json, sys
from pathlib import Path
job = json.loads(Path(sys.argv[-1]).read_text())
params = job["params"]
if params.get("mode") == "fail":
    print("the tool said no", file=sys.stderr)
    sys.exit(3)
if params.get("mode") == "unavailable":
    Path(job["result"]).write_text(json.dumps({"unavailable": "no contacts in that region"}))
    sys.exit(0)
if params.get("mode") == "silent":
    sys.exit(0)
(item,) = job["inputs"]["items"]
out = Path(job["output_dir"]) / "result" / "out.txt"
out.parent.mkdir()
out.write_text(Path(item["path"]).read_text() + "|" + str(params["k"]))
Path(job["result"]).write_text(json.dumps({
    "files": {"out": "result/out.txt"}, "facts": {"out": {"seen_sample": item["facts"].get("sample")}},
    "stats": {"n": 1, "nproc": job["nproc"], "settings": {"k": params["k"]}}}))
'''


# ---- registration: what a script entry is and what enters its version ----------------------------------------------

def tiny_set(root, operator, script=SCRIPT, tool_sha='a' * 64):
    (root / 'operators').mkdir(parents=True)
    (root / 'references/images').mkdir(parents=True)
    (root / 'types').mkdir()
    (root / 'assetset.yaml').write_text(yaml.safe_dump({'name': 'tiny', 'version': '1', 'format': 1,
                                                        'environment': 'environment.yml',
                                                        'execution_environment': 'default'}))
    (root / 'environment.yml').write_text('name: tiny\n')
    (root / 'types/toy.yaml').write_text(yaml.safe_dump({'prefix': 'toy', 'storage': 'text'}))
    for name, record in (('default', {'path': 'default.sif', 'sha256': 'b' * 64, 'size': 1}),
                         ('tool', {'path': 'tool.sif', 'sha256': tool_sha, 'size': 2})):
        (root / f'references/images/{name}.yaml').write_text(yaml.safe_dump(record))
    (root / 'operators/entry.py').write_text(script)
    (root / 'operators/_common.py').write_text('')   # every set has one; every operator's version covers it
    (root / 'operators/ops.yaml').write_text(yaml.safe_dump({'operators': {'scripted': operator}}))


OPERATOR = {'impl': 'entry.py', 'interpreter': ['python3'], 'environment': 'tool', 'does': 'Copies the input.',
            'inputs': {'items': {'type': 'toy'}}, 'outputs': {'out': {'type': 'toy'}}, 'params': {}}


def test_a_script_entry_is_not_imported_and_its_version_covers_the_script_the_image_and_the_interpreter(tmp_path):
    # a script for another image may import what the engine's environment does not have: it is never imported here
    tiny_set(tmp_path / 'a', OPERATOR, script='import a_module_only_the_tool_image_has\n' + SCRIPT)
    op = Library(tmp_path / 'a').operators['scripted']
    assert op.run is None and op.script == {'path': tmp_path / 'a/operators/entry.py', 'interpreter': ['python3']}

    def version(name, operator=OPERATOR, script=SCRIPT, tool_sha='a' * 64):
        tiny_set(tmp_path / name, operator, script, tool_sha)
        return Library(tmp_path / name).operators['scripted'].version

    base = version('base')
    assert version('reworded', dict(OPERATOR, does='Says it differently.')) == base
    assert version('edited', script=SCRIPT + '\n# edited\n') != base          # no image rebuild: the script is the code
    assert version('image', tool_sha='c' * 64) != base                       # the operator's own image
    assert version('interpreter', dict(OPERATOR, interpreter=['python3', '-I'])) != base


@pytest.mark.parametrize('change', [{'impl': 'entry.py:run'}, {'interpreter': []}, {'interpreter': 'python3'},
                                    {'container': {'image': 'tool', 'commands': {'go': ['tool']}}}])
def test_a_script_entry_that_is_not_one_script_in_one_image_is_refused_at_load(tmp_path, change):
    tiny_set(tmp_path, dict(OPERATOR, **change))
    with pytest.raises(ValueError, match='script entry'):
        Library(tmp_path)


# ---- execution through the executor (runner: host, the tests' runner) ---------------------------------------------

def scripted_library(tmp_path, script=SCRIPT):
    path = tmp_path / 'entry.py'
    path.write_text(script)
    entry = {'path': path, 'interpreter': [sys.executable]}
    return SimpleNamespace(root=tmp_path, version='library-1', references={}, checks={},
                           types={'toy': {'prefix': 'toy', 'storage': 'text'}},
                           operators={'scripted': Operator({}, None, 'v1', 'scripted', None, entry)})


def run_scripted(tmp_path, library, params, store=None):
    store = store or Store(tmp_path / 'workspace')
    data = tmp_path / 'input.txt'
    data.write_text('payload')
    oid = store.register({'object_id': 'input-0', 'type': 'toy', 'content': {
        'hash': executor._file_hash(data), 'files': [], 'external': {'path': str(data)}},
        'facts': {'sample': {'value': 'S1', 'source': 'dataset'}}, 'unknown': {},
        'label': {'origin': 'dataset', 'checks': None}, 'provenance': {}})
    step = {'id': 'scripted', 'operator': 'scripted', 'in': {'items': 'initial'}, 'params': params, 'for_each': None,
            'version': library.operators['scripted'].version, 'code': 'c1', 'runtime': 'r1',
            'spec': {'inputs': {'items': {'type': 'toy'}}, 'outputs': {'out': {'type': 'toy'}},
                     'reads_facts': {'items': ['sample']}}}
    plan = {'query': {'name': 'test', 'status': 'reviewed', 'version': 'q'}, 'params': {}, 'param_sources': {},
            'inputs': {'initial': [oid]}, 'steps': [step], 'outputs': {'result': {'from': 'scripted', 'type': 'toy'}},
            'checks': [], 'errors': [], 'needs': [],
            'how': {'samples': {}, 'params': [], 'steps': {'total': 1, 'skipped_by_provided': 0}}}
    run_id, _ = store.new_run()
    return store, executor.execute(library, store, plan, {'run_id': run_id})


def test_the_script_reads_the_job_file_and_its_result_file_becomes_the_step_output(tmp_path, monkeypatch):
    monkeypatch.setenv('HICAGENT_SCRATCH', str(tmp_path / 'scratch'))
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '2')
    library = scripted_library(tmp_path)
    store, receipt = run_scripted(tmp_path, library, {'k': 7})
    assert receipt['status'] == 'completed', receipt['errors']
    (row,) = receipt['steps']
    identity = store.get(row['outputs'][0])
    assert store.resolve(row['outputs'][0]).path.read_text() == 'payload|7'
    assert identity['facts']['seen_sample']['value'] == 'S1'              # only the declared reads_facts, as values
    assert identity['provenance']['stats']['n'] == 1 and row['settings'] == {'k': 7} and row['entry'] == 'script'
    _, again = run_scripted(tmp_path, library, {'k': 7}, store)
    assert again['steps'][0]['reused_from'] == receipt['run_id']           # the ordinary reuse key


@pytest.mark.parametrize('mode, status, text', [('fail', 'failed', 'the tool said no'),
                                                ('silent', 'failed', 'wrote no result.json'),
                                                ('unavailable', 'unavailable', 'no contacts in that region')])
def test_a_failing_script_fails_its_step_with_its_log_and_an_unavailable_result_is_reported(tmp_path, monkeypatch,
                                                                                        mode, status, text):
    monkeypatch.setenv('HICAGENT_SCRATCH', str(tmp_path / 'scratch'))
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '1')
    _, receipt = run_scripted(tmp_path, scripted_library(tmp_path), {'k': 1, 'mode': mode})
    (row,) = receipt['steps']
    assert row['status'] == status
    said = row.get('unavailable') if status == 'unavailable' else receipt['errors'][0]['what']
    assert text in said


# ---- the image runner: one apptainer exec in the operator's own image, no Python worker ----------------------------

def scripted_job(tmp_path, environment, script=SCRIPT, **params):
    source = tmp_path / 'entry.py'
    source.write_text(script)
    data = tmp_path / 'input.txt'
    data.write_text('payload')
    staging, scratch = tmp_path / 'staging', tmp_path / 'tmp'
    staging.mkdir()
    scratch.mkdir()
    obj = StepInput('in-1', 'toy', data, None, {'sample': 'S1'})
    context = StepContext(staging, scratch, 3, {}, 'run-1')
    return StepSpec.create(source, '', None, None, context, {'items': [obj]}, params, environment,
                           [sys.executable])


def test_the_image_runner_runs_the_script_in_the_operators_image_with_its_inputs_read_only(tmp_path):
    job = scripted_job(tmp_path, {'mode': 'image', 'path': '/images/tool.sif'}, k=2)
    bundle = tmp_path / 'operator-bundle'
    bundle.mkdir()
    job = replace(job, source=job.source.rename(bundle / 'entry.py'), asset_root=tmp_path / 'assets')
    seen = []

    def launch(argv, stdout, **kwargs):
        seen.append(argv)
        image = argv.index('/images/tool.sif')
        return subprocess.run(argv[image + 1:], stdout=stdout, **kwargs)   # the part that runs inside the image

    def no_worker(*args, **kwargs):
        raise AssertionError('a script entry starts no Python step worker')

    with runners.LocalRunner(max_workers=1, read=set(), write={tmp_path / 'staging', tmp_path / 'tmp'},
                             scratch=tmp_path, popen=no_worker, launch=launch) as runner:
        output, error, _, _, trace = runner.submit(job).result(timeout=30)
    assert error is None and output.files['out'].read_text() == 'payload|2' and output.stats['nproc'] == 3
    (argv,) = seen
    assert argv[0].endswith('apptainer') and argv[1:6] == ['exec', '--containall', '--no-home', '--no-mount',
                                                           'hostfs,bind-paths,cwd']
    binds = {argv[i + 1] for i, arg in enumerate(argv) if arg == '-B'}
    assert f'{tmp_path / "input.txt"}:{tmp_path / "input.txt"}:ro' in binds
    assert f'{bundle}:{bundle}:ro' in binds
    assert {f'{p}:{p}:rw' for p in (tmp_path / 'staging', tmp_path / 'tmp')} <= binds
    assert not any(WORKER_CODE in bind for bind in binds)                    # the engine's code is not in the image
    assert set(argv[argv.index('--env') + 1].split(',')) == {f'{name}=1' for name in THREAD_LIMITS}
    assert argv[argv.index('/images/tool.sif') + 1:] == [sys.executable, str(bundle / 'entry.py'),
                                                         str(tmp_path / 'tmp/job.json')]
    job_file = json.loads((tmp_path / 'tmp/job.json').read_text())
    assert job_file['inputs']['items'][0]['facts'] == {'sample': 'S1'} and job_file['output_dir'] == str(tmp_path / 'staging')
    assert trace['entry'] == 'script' and trace['environment']['path'] == '/images/tool.sif'


def test_a_script_changed_after_dispatch_or_handed_to_a_python_worker_does_not_run(tmp_path):
    job = scripted_job(tmp_path, {'mode': 'host'}, k=1)
    (tmp_path / 'entry.py').write_text(SCRIPT + '\n# changed\n')
    assert 'changed after dispatch' in run_step(job).error
    (tmp_path / 'other').mkdir()
    image = scripted_job(tmp_path / 'other', {'mode': 'image', 'path': '/images/tool.sif'}, k=1)
    assert 'own image' in run_step(image).error                              # never in the default image's worker
    assert not (tmp_path / 'other/staging/result').exists()
