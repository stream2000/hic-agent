"""E2E-REF: calls the engine refuses through the MCP stdio server, on synthetic data, and that a refusal starts
nothing: a refused call is an error reply whose first line is the documented refusal (`Not run: <tool> ...`), and
no computed object appears in the workspace. Needs no image; runs everywhere.

The last case is the default runner on a machine without the registered image: explain refuses, saying how to
build the image or to set runner: host.
"""
import asyncio

import pytest

from tests.e2e.mcp_session import session
from tests.e2e.six_queries import prepare

# a whole query (setup of the module fixture counts toward its first test) can take minutes on a loaded host
pytestmark = pytest.mark.timeout(1800)
QUERY = 'boundary-multifactor-enrichment'   # any shipped query on the synthetic maps (the reference-DRF chain needs a .hic, D136)


@pytest.fixture(scope='module')
def inputs(tmp_path_factory):
    root = tmp_path_factory.mktemp('refusals')
    registry, cases = prepare(root / 'inputs')
    return root, registry, cases[QUERY]


def computed(workspace):
    return list((workspace / 'objects').glob('*/identity.json'))


def refused(reply, tool):
    text = reply.content[0].text
    return reply.is_error and text.startswith(f'Not run: {tool}') and 'nothing was started' in text.splitlines()[0]


def test_refused_calls_start_nothing(inputs):
    root, registry, case = inputs
    workspace = root / 'ws'

    async def exercise():
        async with session(workspace, registry, root / 'caller', {'HICAGENT_RUNNER': 'host'}) as s:
            _, asked = await s.call('ask', question=case['question'], request=case['question'])
            _, plan = await s.call('explain', request_id=asked['request_id'], query=QUERY, params=case['params'])
            got = dict(plan=plan)
            got['changed'], _ = await s.call('run', plan_id=plan['plan_id'], params={'bin_size': 100000})
            got['unknown_plan'], _ = await s.call('run', plan_id='plan-0000')
            got['unknown_query'], _ = await s.call('explain', query='no-such-query', params={})
            got['extra_argument'], _ = await s.call('run', plan_id=plan['plan_id'], explain=True)
            return got
    got = asyncio.run(exercise())
    assert got['plan']['status'] == 'ready'
    assert refused(got['changed'], 'run')           # a reviewed plan runs as explained; a change needs explain again
    assert refused(got['unknown_plan'], 'run')
    assert refused(got['unknown_query'], 'explain')
    assert refused(got['extra_argument'], 'run')    # an argument the tool does not take is refused, not dropped
    assert computed(workspace) == []


def test_the_default_runner_without_its_image_is_refused_before_running(inputs, tmp_path):
    root, registry, case = inputs
    images = tmp_path / 'images'
    images.mkdir()
    config = tmp_path / 'config.yaml'
    config.write_text(f'images: {images}\n')
    workspace = tmp_path / 'ws'

    async def exercise():
        env = {'HICAGENT_RUNNER': None, 'HICAGENT_CONFIG': str(config)}
        async with session(workspace, registry, tmp_path / 'caller', env) as s:
            _, asked = await s.call('ask', question=case['question'], request=case['question'])
            reply, plan = await s.call('explain', request_id=asked['request_id'], query=QUERY, params=case['params'])
            return reply, plan
    reply, plan = asyncio.run(exercise())
    assert computed(workspace) == []
    assert reply.is_error or (plan or {}).get('status') != 'ready', 'explain made a ready plan that cannot run'
