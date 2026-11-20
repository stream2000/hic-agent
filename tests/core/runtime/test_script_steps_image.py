"""A flow's script step under the image runner sees what the image binds, and nothing else.

The worker here is the real step worker launched from the real image argv, with one change: instead of Apptainer, an
audit hook refuses to open any file outside the paths that argv binds (-B), the worker's own Python and the engine
code. So a file the image would not see is not seen here either (dogfood K9, N10 of core-set B)."""
import json
import sys
from pathlib import Path

import pytest
import yaml

from hicagent import runners
from tests.core.runtime.test_execution_identity import execution_flow  # noqa: F401
from tests.core.runtime.test_protocol import project  # noqa: F401

_REAL_ARGV = runners._argv   # before execution_flow replaces it
CONFINED = '''import json, os, runpy, sys
allowed = [os.path.realpath(p) for p in json.loads(sys.argv[1])]
allowed += [os.path.realpath(p) for p in {sys.prefix, sys.base_prefix, sys.exec_prefix}] + ["/dev", "/proc", "/tmp"]
# --containall: a clean environment with only the variables the argv passes (--env), working directory /tmp
variables = dict(item.split("=", 1) for item in json.loads(sys.argv[2]))
variables["PYTHONPATH"] = os.environ.get("PYTHONPATH", "")
os.environ.clear()
os.environ.update(variables, PATH="/usr/bin:/bin")
os.chdir("/tmp")
def hook(event, args):
    if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
        path = os.path.realpath(os.fsdecode(args[0]))
        if not any(path == root or path.startswith(root.rstrip("/") + "/") for root in allowed):
            raise FileNotFoundError(2, "not bound in the image", os.fsdecode(args[0]))
sys.addaudithook(hook)
sys.argv = ["hicagent.step"]
runpy.run_module("hicagent.step", run_name="__main__", alter_sys=True)
'''


@pytest.fixture
def confined(project, execution_flow, monkeypatch):  # noqa: F811
    """The image runner with the bind set of its real argv enforced."""
    _, register = execution_flow
    register(b'image v1')
    monkeypatch.setenv('HICAGENT_RUNNER', 'image')
    launcher = project.root / 'confined_worker.py'
    launcher.write_text(CONFINED)

    def argv(environment, read, write):
        args = _REAL_ARGV(environment, read, write)
        binds = [args[i + 1].split(':')[0] for i, arg in enumerate(args) if arg == '-B']
        variables = args[args.index('--env') + 1].split(',')
        return [sys.executable, '-B', '-u', str(launcher), json.dumps(binds), json.dumps(variables)]

    monkeypatch.setattr(runners, '_argv', argv)
    return project


def _flow(project, name, step, *, inputs=None, parameters=None):
    flow = {'format': 1, 'kind': 'query', 'name': name, 'question': 'A script step.', 'questions': ['A script step.'],
            'requires': [], 'inputs': inputs or {}, 'parameters': parameters or {}, 'steps': [step],
            'outputs': {'out': {'type': 'toy', 'from': step['id']}}}
    folder = project.root / 'caller'
    folder.mkdir(exist_ok=True)
    path = folder / f'{name}.yaml'
    path.write_text(yaml.safe_dump(flow))
    return path


def _out(project, receipt, step):
    [job] = [row for row in project.ws.store.read_receipt(receipt['run_id'])['steps'] if row['id'] == step]
    assert job['environment']['mode'] == 'image'
    return project.ws.store.resolve(job['outputs'][0]).path.read_text()


WRITE = '''
def run(ctx, inputs, params):
    path = ctx.staging / "out.txt"
    path.write_text({text})
    return StepOutput(files={{"out": path}})
'''


def test_a_script_importing_its_sibling_module_runs_in_the_image(confined):
    """K9 t18: a wrapper importing the module beside it (from contact_classes import run) ran without that module."""
    folder = confined.root / 'caller'
    folder.mkdir()
    (folder / 'classes_helper.py').write_text('VALUE = "from the sibling"\n')
    (folder / 'classes.py').write_text('from hicagent.asset_api import StepOutput\nfrom classes_helper import VALUE\n'
                                       + WRITE.format(text='VALUE'))
    flow = _flow(confined, 'sibling-import', {'id': 'classes', 'script': 'classes.py', 'in': {}, 'inputs': {},
                                              'outputs': {'out': {'type': 'toy'}}})
    receipt = confined.ws.run(flow=flow)
    assert receipt['status'] == 'completed', json.dumps(receipt.get('errors'))
    assert _out(confined, receipt, 'classes') == 'from the sibling'


def test_an_earlier_runs_object_given_as_an_input_is_readable_in_the_image(confined):
    """N10, the supported way: an earlier run's output is a declared input of the script, not a path."""
    first = confined.ws.run(query='toy', params={'choice': 2})
    assert first['status'] == 'completed', json.dumps(first.get('errors'))
    [job] = [row for row in confined.ws.store.read_receipt(first['run_id'])['steps'] if row['id'] == 'choose']
    folder = confined.root / 'caller'
    folder.mkdir()
    (folder / 'reread.py').write_text('from hicagent.asset_api import StepOutput\n'
                                      + WRITE.format(text='"read " + inputs["earlier"][0].path.read_text()'))
    flow = _flow(confined, 'earlier-input', {'id': 'reread', 'script': 'reread.py', 'in': {'earlier': 'earlier'},
                                             'inputs': {'earlier': {'type': 'toy'}},
                                             'outputs': {'out': {'type': 'toy'}}},
                 inputs={'earlier': {'type': 'toy'}})
    receipt = confined.ws.run(flow=flow, provide={'earlier': job['outputs']})
    assert receipt['status'] == 'completed', json.dumps(receipt.get('errors'))
    assert _out(confined, receipt, 'reread') == 'read 2'


def test_an_absolute_path_given_as_a_script_parameter_is_refused_at_plan_time(confined):
    """N10 t7/t12: a delivered file passed as a plain string parameter failed in the image (not bound). Any absolute
    path in a script step's parameters is refused before anything runs, at the parameter, whether or not the file
    exists (the plan does not depend on the disk); a relative string such as a region or a sample name plans."""
    delivered = confined.root / 'caller' / 'result' / 'positions.tsv'
    delivered.parent.mkdir(parents=True)
    delivered.write_text('chrom\tstart\n')
    (confined.root / 'caller' / 'positions.py').write_text(
        'from hicagent.asset_api import StepOutput\n' + WRITE.format(text='params["positions_path"]'))
    flow = _flow(confined, 'path-parameter', {'id': 'contacts', 'script': 'positions.py', 'in': {}, 'inputs': {},
                                              'outputs': {'out': {'type': 'toy'}},
                                              'parameters': {'positions_path': {'type': 'string'}},
                                              'params': {'positions_path': '$positions_path'}},
                 parameters={'positions_path': {'type': 'string'}})
    for value in (str(delivered), str(delivered.parent / 'not-written-yet.tsv'), '/' + 'x' * 300):
        plan = confined.ws.explain(flow=flow, params={'positions_path': value})
        assert plan['status'] != 'ready', value
        errors = confined.ws.store.read_receipt(plan['explain_run_id'])['errors']
        assert any(e['where'].endswith('params.positions_path') for e in errors), (value, errors)
    for value in ('chr1:1000000-2000000', 'Control_1', 'result/positions.tsv'):
        assert confined.ws.explain(flow=flow, params={'positions_path': value})['status'] == 'ready', value
