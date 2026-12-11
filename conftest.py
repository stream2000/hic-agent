"""Test isolation for every test in this repository (docs/TESTING.md).

`scripts/test/tier.sh core` runs tests/, the tests of the runtime (src/hicrun), on synthetic data only.

Before anything is collected, the settings a developer or a lab machine may have exported are cleared and the XDG
directories point into a private temporary directory, so no test reads a lab registry, asset set, image folder or
work folder. A test that needs one builds it under its own tmp_path and sets it there. A test that sets no work
folder writes its results and run log under its own tmp_path (`<tmp_path>/hic`), never into the checkout. Set HICAGENT_TEST_KEEP_ENV=1
to keep the caller's settings.
"""
import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Settings read by hicrun.config and hicagent_config.Config, and model credentials no test may use.
CLEARED = ('HICRUN_CONFIG', 'HICRUN_ASSETS', 'HICRUN_REFERENCES', 'HICRUN_IMAGES', 'HICRUN_REGISTRY', 'HICRUN_WORK',
           'HICRUN_CORES', 'HICRUN_GPU', 'HICRUN_ENGINE', 'HICRUN_CONVERSION_CACHE',
           'HICAGENT_CONFIG', 'HICAGENT_HOME', 'HICAGENT_REGISTRY', 'HICAGENT_REFERENCES', 'HICAGENT_IMAGES',
           'HICAGENT_RUNS', 'HICAGENT_CACHE',
           'ANTHROPIC_BASE_URL', 'ANTHROPIC_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_API_KEY')

_private = None


def pytest_configure(config):
    global _private
    if os.environ.get('HICAGENT_TEST_KEEP_ENV') == '1':
        return
    _private = Path(tempfile.mkdtemp(prefix='hicrun-test-env-'))
    for name in CLEARED:
        os.environ.pop(name, None)
    for name in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME'):
        path = _private / name.lower()
        path.mkdir()
        os.environ[name] = str(path)


def pytest_unconfigure(config):
    if _private is not None:
        shutil.rmtree(_private, ignore_errors=True)


@pytest.fixture(autouse=True)
def _no_starting_line(monkeypatch):
    """Tests fake their jobs (recipes that are not in the asset set): a call counts none as to run, so it prints no
    starting line (api._start_text). The tests of that line set run.would_run themselves."""
    from hicrun import run
    monkeypatch.setattr(run, 'would_run', lambda jobs: [])


@pytest.fixture(autouse=True)
def _no_user_config(tmp_path, monkeypatch):
    """The installer's ~/.hicagent/config.yaml of whoever runs the tests is not read (a test that wants one sets
    config.user_config or HOME itself)."""
    if os.environ.get('HICAGENT_TEST_KEEP_ENV') == '1':
        return
    from hicrun import config
    monkeypatch.setattr(config, 'user_config', lambda: tmp_path / 'no-user-config' / 'config.yaml')
    config.config.cache_clear()


@pytest.fixture(autouse=True)
def _apptainer_engine(monkeypatch):
    """Jobs are faked (run.subprocess.run): every test sees Apptainer as the engine, whatever this machine has. The
    tests of engine detection call engine._detect."""
    from hicrun import engine
    found = {'engine': 'apptainer', 'version': 'test', 'path': '/usr/bin/apptainer', 'chosen_by': 'auto', 'others': {}}
    monkeypatch.setattr(engine, 'detect', lambda: found)


@pytest.fixture(autouse=True)
def _work_under_tmp_path(tmp_path, monkeypatch):
    if os.environ.get('HICAGENT_TEST_KEEP_ENV') == '1':
        return
    from hicrun import config
    monkeypatch.setattr(config, 'work', lambda: tmp_path / 'hic')
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))


@pytest.fixture(autouse=True)
def _no_agent_start(monkeypatch):
    """An agent is not started in a real sandbox to check it starts (hicrun.setup.start): tests fake their agents; the
    tests of that check set start._start_in_sandbox themselves. Nothing is reused from another test's check."""
    from hicrun.setup import start
    monkeypatch.setattr(start, '_start_in_sandbox', lambda agent, env: '')
    monkeypatch.setattr(start, '_CACHE', {})
