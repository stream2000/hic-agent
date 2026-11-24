"""C-MCP-1: the MCP server is a separate process offering find, describe, run, detail, catalog and compose; its replies agree with the Python API,
a refused call is an error that points elsewhere, and a run through it imports the caller's declared file. Synthetic toy registry.

In e2e, not core: the server subprocess and its run take about 30 s. The reply-to-error rule and the progress line stay
in tests/core/engine/test_mcp_subprocess.py."""
import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from hicagent import open_workspace
from hicagent.schema import sha256_file
from tests.helpers.engine import toy_registry, whole


from tests.helpers.library import REPO as ASSETS  # the asset repository (sets/core, sets/lab); the test sets come from the environment


# One stdio conversation supplies all three assertions.
pytestmark = pytest.mark.xdist_group('mcp-subprocess')

QUESTION = 'Does boundary strength change?'
COUNT = '''import pandas as pd
from hicagent.schema import StepOutput
from assets.operators._common import write_table

def run(ctx, inputs, params):
    frame = pd.read_parquet(inputs['source'][0].path)
    path = write_table(ctx, 'counts.parquet', pd.DataFrame({'rows': [len(frame)]}), tsv=True)
    return StepOutput(files={'counts': path}, facts={'counts': {}}, stats={})
'''


@pytest.fixture(scope='module')
def served(tmp_path_factory):
    """One server subprocess (its start is the cost: about 7 s) answers every call the three tests look at."""
    tmp = tmp_path_factory.mktemp('mcp')
    registry = toy_registry(tmp, lambda raw: raw['defaults'].update(reference_condition='Control'))
    source = tmp / 'loops.bedpe'
    source.write_text('chr1\t0\t10\tchr1\t40\t50\n')
    flow = dict(format=1, kind='query', name='external-row-count', question='Count supplied intervals.', parameters={'sets': {'type': 'list'}},
                inputs={'source': {'type': 'loop_set', 'select': {'external_sets': '$sets'}}},
                steps=[dict(id='count', script='count.py', **{'in': {'source': 'source'}}, inputs={'source': {'type': 'loop_set', 'count': 1}},
                            outputs={'counts': {'type': 'metric_table'}})],
                outputs={'counts': {'type': 'metric_table', 'from': 'count'}})
    (tmp / 'flow.yaml').write_text(yaml.safe_dump(flow))
    (tmp / 'count.py').write_text(COUNT)
    declaration = dict(path=str(source), type='loop_set', adapter='loop_bedpe', options={'header': False},
                       declare=dict(assembly='synth1', coordinate_system='0-based half-open', condition='untreated', cell='HCT-116',
                                    source='provided BEDPE', role='fixed untreated loop anchors'))

    async def scenario(client):
        got = {'tools': {t.name: t for t in (await client.list_tools()).tools}}
        got['find'] = whole((await client.call_tool('find', {'question': QUESTION})).content[0].text)
        named = await client.call_tool('describe', {'names': 'contact_decay'})
        batch = await client.call_tool('describe', {'names': ['authoring', 'contact_decay']})
        got['named'], got['batch'] = json.loads(whole(named.content[0].text)), json.loads(whole(batch.content[0].text))
        got['batch_error'] = batch.is_error
        got['authoring'] = got['batch']['pages'][0]
        got['unknown'] = await client.call_tool('describe', {'names': 'CTCF boundary strength'})
        got['no_question'] = await client.call_tool('find', {'question': '', 'query': 'contact_decay'})
        got['lookup'] = await client.call_tool('find', {'question': QUESTION, 'query': 'contact_decay'})
        got['extra'] = await client.call_tool('run', {'query': 'x', 'explain': True})
        got['run'] = await client.call_tool('run', {'flow': str(tmp / 'flow.yaml'), 'params': {'sets': ['supplied']}, 'external_sets': {'supplied': declaration}})
        return got
    before = os.getcwd()
    os.chdir(tmp)
    ws = open_workspace('toy', root=tmp / 'ws', registry_dir=registry, assets_dir=ASSETS)      # the Python API's answers, before the run imports a file
    expected = SimpleNamespace(find=ws.find(QUESTION)['page'], registered=bool(ws.library().registered_response()),
                               named=ws.describe('contact_decay'), batch={'pages': [ws.describe(n) for n in ['authoring', 'contact_decay']]})
    ws.store.close()  # Hand the workspace lease to the server process after collecting the API baseline.
    try:
        async def exercise():
            env = {**os.environ, 'MPLCONFIGDIR': str(tmp / 'mpl')}
            server = StdioServerParameters(command=sys.executable, args=['-m', 'hicagent.mcp_server', '--dataset', 'toy', '--workspace', str(tmp / 'ws'),
                                                                         '--assets', str(ASSETS), '--registry', str(registry)], env=env)
            async with stdio_client(server) as streams:
                async with ClientSession(*streams) as client:
                    await client.initialize()
                    return await scenario(client)
        got = asyncio.run(exercise())
    finally:
        os.chdir(before)
    return SimpleNamespace(tmp=tmp, registry=registry, source=source, expected=expected, **got)


def python_api(served):
    return open_workspace('toy', root=served.tmp / 'ws', registry_dir=served.registry, assets_dir=ASSETS)


def test_the_server_offers_its_tools_and_answers_as_the_python_api_does(served):
    expected = served.expected
    assert set(served.tools) == {
        'ask', 'explain', 'find', 'describe', 'run', 'detail', 'catalog', 'compose', 'register_assets', 'register_operator',
    }
    assert served.find == expected.find and expected.registered                                  # the page the asset set registers is the default page
    assert served.named == expected.named and not served.batch_error and served.batch == expected.batch


def test_a_refused_call_is_an_error_that_points_to_where_to_go(served):
    assert served.unknown.is_error and 'describe' in served.unknown.content[0].text                      # a name that is not one points at describe
    assert served.no_question.is_error and 'describe' in served.no_question.content[0].text            # find needs the request text; a name goes to describe
    assert served.lookup.is_error and 'describe' in served.lookup.content[0].text
    assert served.extra.is_error and 'plan_only' in served.extra.content[0].text                       # an argument the tool lacks is refused, not dropped


def test_a_run_through_the_server_imports_the_callers_declared_file(served):
    assert 'external_sets' in served.tools['run'].input_schema['properties']                # the way to import an unregistered file is on run and on authoring
    assert 'external_sets=' in served.tools['run'].description and 'external_sets=' in served.authoring['help']
    assert not served.run.is_error
    text = served.run.content[0].text
    status, *_, run_id = (part.strip() for part in text.splitlines()[0].split('|'))
    assert status == 'completed', text
    receipt = python_api(served).store.read_receipt(run_id)
    assert [row['sha256'] for row in receipt['external_sets']] == [sha256_file(served.source)]    # the receipt records the declared file's content
