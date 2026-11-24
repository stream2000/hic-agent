"""E2E-PLUGIN: a small shipped query through the MCP stdio server with a runner plugin the configuration names
(`runner: module:factory`, src/hicagent/runners.py), for example a lab's SSH runner executing on a second machine.

Skipped unless HICAGENT_E2E_PLUGIN_CONFIG names that configuration. The plugin's module is put on the server's
import path with HICAGENT_E2E_PYTHONPATH. A runner that executes elsewhere usually needs identical absolute paths
on both machines, so the inputs and the workspace go under HICAGENT_E2E_SHARED_ROOT (a shared disk) when it is
set. HICAGENT_E2E_EXPECT_HOST: the host name every executed step must record.

Engine-side outcomes: the run completes; every delivered file is the receipt's; every executed step ran through the
image (registered digest) and records the expected host; a new session reuses every step.
"""
import os
import shutil
import uuid
from pathlib import Path

import pytest

from tests.e2e.six_queries import prepare
from tests.e2e.test_six_queries_mcp import IMAGE, one_run, sha256, tables

pytestmark = [pytest.mark.timeout(1800), pytest.mark.xdist_group('mcp-runner-plugin')]
QUERY = 'reference-drf-segments'


@pytest.fixture(scope='module')
def plugin_runs(tmp_path_factory, e2e_evidence):
    config = os.environ.get('HICAGENT_E2E_PLUGIN_CONFIG')
    if not config:
        pytest.skip('runner-plugin e2e needs HICAGENT_E2E_PLUGIN_CONFIG (a config with runner: module:factory)')
    shared = os.environ.get('HICAGENT_E2E_SHARED_ROOT')
    root = Path(shared) / f'plugin-{uuid.uuid4().hex[:8]}' if shared else tmp_path_factory.mktemp('plugin')
    registry, cases = prepare(root / 'inputs')
    env = {'HICAGENT_CONFIG': str(Path(config).expanduser().absolute()), 'HICAGENT_RUNNER': None}
    evidence = e2e_evidence / 'runner-plugin' if e2e_evidence else None
    try:
        out = {'first': one_run(cases[QUERY], root, 'first', root / 'ws', registry, env, evidence)}
        if (out['first'].get('run') or {}).get('status') == 'completed':
            out['second'] = one_run(cases[QUERY], root, 'second', root / 'ws', registry, env, evidence)
        yield out
    finally:
        if shared:
            shutil.rmtree(root, ignore_errors=True)


def test_the_plugin_runs_the_query_on_its_execution_host(plugin_runs):
    first = plugin_runs['first']
    run, receipt = first['run'], first['receipt']
    assert run['status'] == 'completed' and receipt['errors'] == [] and receipt['failed_steps'] == []
    for rel, info in receipt['delivery_info']['files'].items():
        assert sha256(first['caller'] / rel) == info['sha256'], rel
    expected = os.environ.get('HICAGENT_E2E_EXPECT_HOST')
    executed = [s for s in receipt['steps'] if not s.get('reused_from')]
    assert executed
    for step in executed:
        environment = step.get('environment') or {}
        assert environment.get('mode') == 'image', (step['id'], environment)
        if environment.get('image') == 'hicagent-assets':
            assert environment['sha256'] == IMAGE['sha256'], step['id']
        if expected:
            assert step.get('host') == expected, (step['id'], step.get('host'))


def test_a_new_session_reuses_the_plugin_run(plugin_runs):
    first, second = plugin_runs['first'], plugin_runs['second']
    steps = second['receipt']['how']['steps']
    assert second['run']['status'] == 'completed' and steps['reused'] == steps['total'] > 0
    a = tables(first['caller'], first['receipt']['delivery_folder'])
    b = tables(second['caller'], second['receipt']['delivery_folder'])
    assert a and a == b
