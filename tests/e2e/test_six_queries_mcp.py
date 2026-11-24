"""E2E-6Q: each of the six shipped queries, asked through the MCP stdio server as a user's local agent asks it
(ask -> explain -> run -> detail), on synthetic data, with the engine's default runner (tests/e2e/conftest.py).

Engine-side outcomes only: the query is among the matches; the explained plan is ready, has no open decision and
carries the values the call gave; the run completes with every step done and no error; every delivered file is
the one the receipt records (sha256); every executed step ran in the runner the case asked for (for the image
runner: the registered image's digest); a new session on the same workspace reuses every step and delivers
byte-identical tables; for the queries in FROM_SCRATCH a fresh workspace computes byte-identical tables again; no
step writes an input's object id or a path under the inputs' directory into its output files (an id carries its
step's reuse key and a path the files' location, so either would change the content hash, and every key after it,
though the numbers are the same).
Not part of `core`; blocks nothing (docs/TESTING.md). The smoke (`tier.sh e2e`) runs SMOKE only; the other five
queries and the fresh-workspace cases are marked `full` (`tier.sh e2e --full`).
"""
import asyncio
import hashlib
import json
from pathlib import Path

import pytest

from tests.helpers.output_content import assert_clean_outputs
import yaml

from hicagent import open_workspace
from tests.e2e.mcp_session import ASSETS, session
from tests.e2e.six_queries import QUERIES, prepare

# a whole query (setup of the module fixture counts toward its first test) can take minutes on a loaded host
pytestmark = pytest.mark.timeout(1800)
SMOKE = 'boundary-multifactor-enrichment'   # the smoke query: the cheapest
FROM_SCRATCH = ('boundary-multifactor-enrichment',)   # computed again in a fresh workspace (~35 s)
# The reference-DRF chain reads its PC1 from a .hic through the CustardPy image (Juicer eigenvector, D136) and the synthetic
# registry is cooler-only, so the query cannot run on it; it needs a real .hic with VC_SQRT (tests/e2e/test_juicer_eigenvector_manuscript.py
# runs the producer on one, the compile of the chain is in tests/core/library/test_reference_drf.py).
NEEDS_HIC = {'reference-drf-segments': 'its PC1 is Juicer eigenvector on a .hic (D136); the synthetic maps are coolers'}
MATCH_RANK = 3   # the keyword matcher's ranking is a hint for the agent, which picks; the query must be near the top
IMAGE = yaml.safe_load((ASSETS / 'sets/core/references/images/hicagent-assets.yaml').read_text())


def sha256(path):
    return 'sha256:' + hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture(scope='session')
def prepared(tmp_path_factory):
    root = tmp_path_factory.mktemp('six')
    registry, cases = prepare(root / 'inputs')
    return root, registry, cases


async def lifecycle(case, workspace, registry, caller, env):
    """One user turn through the server: ask, explain with the case's values, the plan's parameters, run, detail."""
    got = {}
    async with session(workspace, registry, caller, env) as s:
        try:
            _, got['ask'] = await s.call('ask', question=case['question'], request=case['question'])
            arguments = dict(request_id=got['ask']['request_id'], query=case['query'], params=case['params'])
            if case['external_sets']:
                arguments['external_sets'] = case['external_sets']
            _, got['plan'] = await s.call('explain', **arguments)
            if got['plan'].get('status') == 'ready':
                _, got['parameters'] = await s.call('detail', plan_id=got['plan']['plan_id'], section='parameters',
                                                    page_size=1000)
                reply, got['run'] = await s.call('run', plan_id=got['plan']['plan_id'])
                got['run_error'] = reply.is_error
                if got['run'] and got['run'].get('run_id'):
                    reply, _ = await s.call('detail', run_id=got['run']['run_id'])
                    got['detail_error'] = reply.is_error
        finally:
            got['transcript'] = s.transcript
    return got


def tables(caller, folder):
    root = Path(caller) / folder
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob('*.tsv'))}


def one_run(case, root, label, workspace, registry, env, evidence):
    caller = root / label
    got = asyncio.run(lifecycle(case, workspace, registry, caller, env))
    got['caller'] = caller
    run = got.get('run') or {}
    if run.get('run_id'):
        ws = open_workspace('toy', root=workspace, registry_dir=registry, assets_dir=ASSETS)
        try:
            got['receipt'] = ws.store.read_receipt(run['run_id'])
        finally:
            ws.store.close()
    if evidence is not None:
        out = evidence / case['query'] / label
        out.mkdir(parents=True, exist_ok=True)
        (out / 'transcript.json').write_text(json.dumps(got['transcript'], indent=1, default=str))
        receipt = got.get('receipt') or {}
        (out / 'summary.json').write_text(json.dumps(dict(
            query=case['query'], status=run.get('status'), run_id=run.get('run_id'),
            steps=receipt.get('how', {}).get('steps'), errors=receipt.get('errors'),
            failed_steps=receipt.get('failed_steps'), seconds=sum(e['seconds'] for e in got['transcript']),
            receipt_path=receipt.get('receipt_path')), indent=1, default=str))
    return got


# Every query owns a workspace and a first run/rerun pair. Its assertions share that pair.
@pytest.fixture(scope='module', params=[
    pytest.param(query, marks=[pytest.mark.xdist_group(f'mcp-query-{query}')]
                 + ([pytest.mark.full] if query != SMOKE else [])
                 + ([pytest.mark.skip(reason=NEEDS_HIC[query])] if query in NEEDS_HIC else []))
    for query in QUERIES
])
def query_runs(request, prepared, e2e_runner, e2e_evidence):
    root, registry, cases = prepared
    case = cases[request.param]
    runner, env = e2e_runner
    base = root / request.param
    out = dict(case=case, runner=runner)
    out['first'] = one_run(case, base, 'first', base / 'ws', registry, env, e2e_evidence)
    out['prepared'], out['env'], out['evidence'] = (root, registry), env, e2e_evidence
    if (out['first'].get('run') or {}).get('status') == 'completed':
        out['second'] = one_run(case, base, 'second', base / 'ws', registry, env, e2e_evidence)
    return out


@pytest.fixture(scope='module')
def fresh_run(query_runs):
    case = query_runs['case']
    if case['query'] not in FROM_SCRATCH:
        pytest.skip(f"computed from scratch only for {', '.join(FROM_SCRATCH)}")
    (root, registry), base = query_runs['prepared'], query_runs['prepared'][0] / case['query']
    return one_run(case, base, 'fresh', base / 'ws-fresh', registry, query_runs['env'], query_runs['evidence'])


def test_the_question_matches_its_query(query_runs):
    ask = query_runs['first']['ask']
    names = [c['name'] for c in ask['match']['candidates']]
    assert query_runs['case']['query'] in names[:MATCH_RANK], names


def test_the_plan_is_ready_with_the_values_the_call_gave(query_runs):
    first, case = query_runs['first'], query_runs['case']
    plan = first['plan']
    assert plan['status'] == 'ready', json.dumps(plan.get('decisions'), default=str)[:3000]
    assert not [d for d in plan['decisions'] if d.get('required')]
    resolved = {row['name']: row for row in first['parameters']['items']}
    assert first['parameters']['total'] == len(resolved)
    for name, value in case['params'].items():
        assert name in resolved, name
        assert resolved[name]['value'] == value, (name, resolved[name])


def test_the_run_completes_and_delivers_the_recorded_files(query_runs):
    first = query_runs['first']
    run, receipt = first['run'], first['receipt']
    assert not first['run_error'] and run['status'] == 'completed', json.dumps(run, default=str)[:3000]
    assert receipt['status'] == 'completed' and receipt['errors'] == [] and receipt['failed_steps'] == []
    assert receipt['query']['name'] == query_runs['case']['query']
    # the large plans reuse some steps inside the same run (identical jobs on several branches); most are computed
    assert receipt['how']['steps']['reused'] < receipt['how']['steps']['total']
    assert not first['detail_error']
    files = receipt['delivery_info']['files']
    assert files
    for rel, info in files.items():
        assert info['step'] and info['operator'], rel
        assert sha256(first['caller'] / rel) == info['sha256'], rel
    assert receipt['asset_coverage']['untracked_files'] == []


def test_every_executed_step_ran_in_the_chosen_runner(query_runs):
    steps = [s for s in query_runs['first']['receipt']['steps'] if not s.get('reused_from')]
    assert steps
    for step in steps:
        environment = step.get('environment') or {}
        assert environment.get('mode') == query_runs['runner'], (step['id'], environment)
        if environment.get('image') == 'hicagent-assets':
            assert environment['sha256'] == IMAGE['sha256'], step['id']


def test_a_new_session_reuses_every_step_and_delivers_identical_tables(query_runs):
    first, second = query_runs['first'], query_runs['second']
    assert second['plan']['status'] == 'ready' and second['run']['status'] == 'completed'
    steps = second['receipt']['how']['steps']
    assert steps['reused'] == steps['total'] > 0, steps
    a = tables(first['caller'], first['receipt']['delivery_folder'])
    b = tables(second['caller'], second['receipt']['delivery_folder'])
    assert a and a.keys() == b.keys()
    assert [k for k in a if a[k] != b[k]] == []


def test_no_output_holds_an_input_id_or_an_input_path(query_runs):
    first = query_runs['first']
    root = query_runs['prepared'][0]
    workspace = root / query_runs['case']['query'] / 'ws'
    assert_clean_outputs(workspace, (s for s in first['receipt']['steps'] if not s.get('reused_from')), root / 'inputs')


@pytest.mark.full
def test_a_fresh_workspace_computes_identical_tables(query_runs, fresh_run):
    first, fresh = query_runs['first'], fresh_run
    steps = fresh['receipt']['how']['steps']
    assert fresh['run']['status'] == 'completed' and steps['reused'] < steps['total']
    a = tables(first['caller'], first['receipt']['delivery_folder'])
    b = tables(fresh['caller'], fresh['receipt']['delivery_folder'])
    assert a and a.keys() == b.keys()
    assert [k for k in a if a[k] != b[k]] == []
