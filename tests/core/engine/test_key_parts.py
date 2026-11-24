"""A reuse key hashes named components and a job row of a receipt names each by a short digest (`key_parts`), so the
difference of two keys says which component moved. The package import of a worker does not load the engine API."""
import subprocess
import sys
from types import SimpleNamespace

import pytest
from hicagent_config import Config
from hicagent.execution_identity import step_execution_identity
from tests.helpers.executor import compiled, execute, step
from tests.helpers.library_tree import ROOT

NAMED = {'code', 'runtime', 'execution', 'params', 'inputs', 'references'}


def parts_and_key(setup, edit=None):
    first = step()
    if edit:
        edit(first)
    row = execute(setup, compiled([first]))['steps'][0]
    return row['key_parts'], row['reuse_key']


def test_a_job_row_names_the_components_of_its_key_and_each_edit_moves_only_its_own(setup):
    base_parts, base_key = parts_and_key(setup)
    assert set(base_parts) == NAMED and all(len(digest) == 12 for digest in base_parts.values())
    edits = {'params': lambda s: s['params'].update(value='another'),
             'code': lambda s: s.update(code='another code'),
             'runtime': lambda s: s.update(runtime='another runtime'),
             'execution': lambda s: s.update(execution={'mode': 'image', 'sha256': 'another image'})}
    for moved, edit in edits.items():
        parts, key = parts_and_key(setup, edit)
        assert key != base_key, moved
        assert {name for name in NAMED if parts[name] != base_parts[name]} == {moved}, moved


def test_the_version_alone_is_no_part_of_the_key(setup):
    """The version is what readers (templates, measures) compare; the key takes the code and the runtime it is made of."""
    _, base_key = parts_and_key(setup)
    _, key = parts_and_key(setup, lambda s: s.update(version='another version'))
    assert key == base_key


def test_under_the_host_runner_the_execution_names_the_python_and_the_environment_file(monkeypatch):
    monkeypatch.setenv('HICAGENT_RUNNER', 'host')
    first = step_execution_identity(Config(), SimpleNamespace(environment='sha256:one'), None)
    second = step_execution_identity(Config(), SimpleNamespace(environment='sha256:two'), None)
    assert first['mode'] == 'host' and first['python'].count('.') == 2 and first['environment'] == 'sha256:one'
    assert first != second


def test_importing_the_package_does_not_load_the_engine_api_until_open_workspace_is_asked_for():
    code = ('import sys; sys.path.insert(0, sys.argv[1]); import hicagent; assert "hicagent.api" not in sys.modules; '
            'from hicagent import open_workspace; assert "hicagent.api" in sys.modules; '
            'import hicagent.step, hicagent.asset_api')
    subprocess.run([sys.executable, '-I', '-c', code, str(ROOT / 'src')], check=True)
    with pytest.raises(AttributeError):
        import hicagent
        hicagent.no_such_name
