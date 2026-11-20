"""Fixtures of the engine tests: a small asset set (the shipped operators and fragments with test-only queries) and a
workspace on the synthetic toy registry, so real runs on the 50 kb synthetic matrices take seconds."""
import shutil
import tempfile
from pathlib import Path

import pytest
import yaml

from hicagent import open_workspace
from tests.helpers.engine import toy_registry
from tests.helpers.library import copy_repository
from tests.helpers.executor import setup  # noqa: F401  (the mock executor environment)
from tests.helpers.registered_assets import registered_libraries, reuse_registered_libraries  # noqa: F401
from tests.helpers.core_runner import core_runner, core_worker_socket  # noqa: F401

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).with_name('fixtures')


def build_mini_assets(target):
    """The shipped asset repository with the lab set's queries replaced by the test-only ones (boundary-call,
    reference-boundaries) and the test-only check and types added to the lab set. The test
    sets (lab, synth) come from HICAGENT_ASSET_SETS, as in every test."""
    copy_repository(target)
    lab = target / 'sets/lab'
    shutil.rmtree(lab / 'queries')
    for name in ('reference-boundaries', 'boundary-call'):
        shutil.copytree(FIXTURES / 'queries' / name, lab / 'queries' / name)
    shutil.copytree(FIXTURES / 'checks/refset_provenance', lab / 'checks/refset_provenance')
    shutil.copytree(FIXTURES / 'types', lab / 'types', dirs_exist_ok=True)


@pytest.fixture(scope='session')
def mini_assets_master(tmp_path_factory):
    target = tmp_path_factory.mktemp('mini-assets') / 'assets'
    build_mini_assets(target)
    return target


@pytest.fixture
def project(tmp_path, monkeypatch, mini_assets_master):
    """(workspace, flow file, asset repository, registry directory) on the toy registry; the working directory is
    tmp_path (runs deliver into ./result). The repository is this test's own copy: a test may change it (its sets are
    under sets/core, sets/lab)."""
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '2')
    monkeypatch.setenv('HICAGENT_SCRATCH', str(tmp_path / 'scratch'))
    monkeypatch.setenv('TMPDIR', str(tmp_path))
    monkeypatch.chdir(tmp_path)
    registry = toy_registry(tmp_path, lambda raw: raw['defaults'].update(reference_samples=['C1']))
    assets = tmp_path / 'assets'
    shutil.copytree(mini_assets_master, assets)
    flow = yaml.safe_load((assets / 'sets/lab/queries/reference-boundaries/query.yaml').read_text())
    flow['name'] = 'learned-boundary'
    # A flat flow: the reference-boundary-calls steps written out (the template includes them as one fragment).
    flow['steps'] = [{'include': 'pooled-reference', 'as': 'reference', 'bind': {'matrices': 'matrices'}},
                     {'id': 'insulation', 'operator': 'insulation', 'in': {'matrix': 'reference.matrix'},
                      'params': {'window': '$window', 'chroms': '$chroms'}},
                     {'id': 'boundaries', 'operator': 'call_boundaries', 'in': {'track': 'insulation'},
                      'params': {'window': '$window', 'threshold': '$threshold'}}]
    flow['outputs'] = {'boundaries': {'type': 'boundary_set', 'from': 'boundaries'},
                       'insulation': {'type': 'insulation_track', 'from': 'insulation'}}
    flow_path = tmp_path / 'flow.yaml'
    flow_path.write_text(yaml.safe_dump(flow))
    ws = open_workspace('toy', root=tmp_path / 'workspace', assets_dir=assets, registry_dir=registry)
    return ws, flow_path, assets, registry


def summary_flow(flow, assets):
    """Replace the flow by the test-only one that saves a summary table (boundary-summary) beside its script."""
    fixture = FIXTURES / 'queries/boundary-summary'
    shutil.copyfile(fixture / 'summary.py', flow.parent / 'summary.py')
    query = yaml.safe_load((fixture / 'query.yaml').read_text())
    query['name'] = 'learned-boundary'
    flow.write_text(yaml.safe_dump(query))


@pytest.fixture
def disk_dir(tmp_path):
    """A directory for tests that run the container stand-in: container steps refuse to bind a folder under /dev/shm, where
    the test machine may keep its temporary files."""
    if not str(tmp_path).startswith('/dev/shm/'):
        yield tmp_path
        return
    path = Path(tempfile.mkdtemp(prefix='hicagent-engine-test-', dir='/var/tmp'))
    yield path
    shutil.rmtree(path, ignore_errors=True)
