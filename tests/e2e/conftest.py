"""Which runner the e2e cases use.

The default runner of the engine is the image runner (src/hicagent/runners.py): every Python step runs in the
registered `hicagent-assets` image. That is what a user gets, so the six-query cases run with it. The root conftest
forces HICAGENT_RUNNER=host for every test; the server processes started here drop that setting instead.

- HICAGENT_E2E_CONFIG=<config.yaml>: a config file (CONFIG.md) whose `images:` directory holds the registered
  images; the cases run with the default image runner. Lab machines: the e2e run directory keeps one per host.
- HICAGENT_E2E_RUNNER=host: run the cases with the host runner (a machine without the image).
- neither: the image cases are skipped with that reason; the refusal cases still run.

HICAGENT_E2E_EVIDENCE=<dir>: each case writes its MCP transcript and run summary there (kept after the run).
"""
import os
from pathlib import Path

import pytest


def runner_choice():
    config = os.environ.get('HICAGENT_E2E_CONFIG')
    if config:
        return 'image', {'HICAGENT_CONFIG': str(Path(config).expanduser().absolute()), 'HICAGENT_RUNNER': None}
    if os.environ.get('HICAGENT_E2E_RUNNER') == 'host':
        return 'host', {'HICAGENT_RUNNER': 'host'}
    return None, {}


@pytest.fixture(scope='session')
def e2e_runner():
    """(runner name, environment changes for the server process); skips when no runner is chosen."""
    name, env = runner_choice()
    if name is None:
        pytest.skip('six-query e2e needs the image runner: set HICAGENT_E2E_CONFIG to a config whose images '
                    'directory holds the registered images (or HICAGENT_E2E_RUNNER=host on a machine without them)')
    return name, env


@pytest.fixture(scope='session')
def e2e_evidence():
    value = os.environ.get('HICAGENT_E2E_EVIDENCE')
    if not value:
        return None
    path = Path(value)
    path.mkdir(parents=True, exist_ok=True)
    return path
