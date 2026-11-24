"""C-COMP-6: composing two registered measures by name plans the computation they share once, runs it, and delivers both
measures' declared tables; through the MCP server a composition and a flow that includes the same measures explain to
plans whose plan_id runs them, share the reference job, and give the same tables, and a replay reuses every job.
Synthetic toy registry; the shipped asset set; the real (preloaded) step runner."""
import asyncio
import json
import os
import re
import sys
from pathlib import Path

import pandas as pd
import yaml

from hicagent.schema import sha256_file
from tests.helpers.engine import toy_registry, toy_workspace


ASSETS = Path(__file__).resolve().parents[2] / 'assets'


def test_composing_two_measures_shares_their_common_computation_and_delivers_both_measures_tables(tmp_path):
    """decay_slope and decay_ratio both read each sample's P(s) curve (the contact-decay step); a composition of the two
    plans that step once, computes it once, and delivers every table either measure declares, each with its recorded
    sha256."""
    ws = toy_workspace(tmp_path)
    measures, params = ['decay_slope', 'decay_ratio'], {'chroms': ['chrA']}

    plan = ws.compose(measures, params=params, plan_only=True)
    assert plan['status'] == 'completed' and plan['plan_id'] and not plan['errors'], plan['errors']
    composed = plan['composed']
    assert {m['measure'] for m in composed['measures']} >= set(measures)
    [shared] = composed['shared']                                              # one group: the computation both measures need
    assert len(shared) == 2 and all(step.endswith('.decay') for step in shared), composed['shared']

    result = ws.run_plan(plan['plan_id'])                                      # the explained plan runs as it was explained
    assert result['status'] == 'completed', (result.get('errors'), result.get('hint'))
    assert not result.get('saved_asset')                                       # composing delivers; it saves nothing

    steps = ws.store.read_receipt(result['run_id'])['steps']
    first, later = (sorted((row['job'], row['reused_from']) for row in steps if row['id'] == step) for step in shared)
    assert all(source is None for _, source in first)                          # computed once ...
    assert later and all(source == result['run_id'] for _, source in later)    # ... and the other measure takes that result

    work = tmp_path
    provenance = {}
    for path in (work / result['delivery_folder']).rglob('provenance.json'):
        provenance.update(json.loads(path.read_text())['files'])
    for measure in measures:
        declared = {t for m in composed['measures'] if m['measure'] == measure for t in m['tables'] if ' (when ' not in t}
        delivered = {item['table']: work / item['path'] for item in result['delivers'] if item['measure'] == measure}
        assert declared and declared <= set(delivered), (measure, declared - set(delivered))
        for table, path in delivered.items():
            assert path.is_file() and path.stat().st_size, (measure, table)
            assert provenance[path.relative_to(work).as_posix()]['sha256'] == sha256_file(path), (measure, table)


def test_per_sample_jobs_of_one_step_deliver_one_long_table_with_a_sample_column(tmp_path, monkeypatch, e2e_runner):
    """local_distal_ratio runs one contact_ratio_track job per sample; each job's track goes in its own directory and
    the delivery merges them into one table with a sample column, instead of failing with DeliveryCollision because
    every job wrote the same file name (coverage wave Q14, 11-21). The operator is a script entry of the
    hicagent-assets image, so this runs with the e2e runner."""
    for name, value in e2e_runner[1].items():
        monkeypatch.delenv(name, raising=False) if value is None else monkeypatch.setenv(name, value)
    ws = toy_workspace(tmp_path)
    # with the sibling open_chromatin_index (same operator, distal percentage): each has its own table
    plan = ws.compose(['local_distal_ratio', 'open_chromatin_index'], params={}, plan_only=True)
    assert plan['status'] == 'completed', plan.get('errors')
    result = ws.run_plan(plan['plan_id'])
    assert result['status'] == 'completed', (result.get('errors'), result.get('failed_steps'))
    tracks = {}
    for name in ('local_distal_ratio', 'open_chromatin_index'):
        table, = (tmp_path / result['delivery_folder']).rglob(f'{name}/track.tsv')
        track = tracks[name] = pd.read_csv(table, sep='\t')
        assert track['sample'].nunique() >= 2 and set(track['sample']) <= set(ws.dataset.samples)
        assert track.groupby('sample').size().nunique() == 1
    quotient, percent = (tracks[n].set_index(['sample', 'feature_id']) for n in tracks)
    both = quotient.join(percent, rsuffix='_pct', how='inner').dropna(subset=['raw_ratio', 'raw_ratio_pct'])
    assert len(both) and (both.raw_ratio_pct.round(9) == (100 / (1 + both.raw_ratio)).round(9)).all()


COMPARTMENTS = ['reference_pc1', 'compartment_strength']
# the same two measures as a flow: each included by name, its typed outputs read by port
FLOW = dict(format=1, kind='query', name='compartments-by-include', question='Compartment strength on the control E1 track.',
            steps=[{'include': {'measure': 'reference_pc1'}, 'as': 'axis'},
                   {'include': {'measure': 'compartment_strength'}, 'as': 'strength'}],
            outputs={'reference_track': {'type': 'pc1_track', 'from': 'axis.reference_track'},
                     'strength': {'type': 'compartment_metrics', 'from': 'strength.strength'}})


def test_a_composition_and_a_flow_of_the_same_measures_explain_to_plans_that_run_once_and_replay_through_mcp(tmp_path):
    """compose(plan_only) and explain(flow) each answer a plan_id; run(plan_id) runs it. The reference track is one job
    of the composition, the flow computes nothing the composition computed, both deliver the same E1 track and
    strength table, and the same composition explained and run again reuses every job."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from hicagent import open_workspace

    registry = toy_registry(tmp_path)
    flow = tmp_path / 'flow.yaml'
    flow.write_text(yaml.safe_dump(FLOW))
    params = {'chroms': ['chrA']}

    async def scenario(client):
        async def call(tool, **arguments):
            reply = await client.call_tool(tool, arguments)
            assert not reply.is_error, reply.content[0].text
            return reply.content[0].text

        async def confirmed(plan_id):
            return json.loads(await call('run', plan_id=plan_id))
        page = await call('compose', measures=COMPARTMENTS, params=params, plan_only=True)
        plan_id = re.search(r'plan_id (plan-[0-9a-f]+)', page.splitlines()[0]).group(1)
        assert f'run(plan_id={plan_id!r})' in page and 'Shared steps' in page, page
        cold = await confirmed(plan_id)
        explained = json.loads(await call('explain', flow=str(flow), params=params))
        assert explained['status'] == 'ready', explained
        included = await confirmed(explained['plan_id'])
        again = re.search(r'plan_id (plan-[0-9a-f]+)', (await call('compose', measures=COMPARTMENTS, params=params,
                                                                     plan_only=True)).splitlines()[0]).group(1)
        assert again != plan_id
        replay = await confirmed(again)
        return cold, included, replay

    before = os.getcwd()
    os.chdir(tmp_path)
    try:
        async def exercise():
            server = StdioServerParameters(command=sys.executable, args=[
                '-m', 'hicagent.mcp_server', '--dataset', 'toy', '--workspace', str(tmp_path / 'ws'),
                '--assets', str(ASSETS), '--registry', str(registry)], env={**os.environ, 'MPLCONFIGDIR': str(tmp_path / 'mpl')})
            async with stdio_client(server) as streams:
                async with ClientSession(*streams) as client:
                    await client.initialize()
                    return await scenario(client)
        cold, included, replay = asyncio.run(exercise())
    finally:
        os.chdir(before)
    assert cold['status'] == included['status'] == replay['status'] == 'completed', (cold, included, replay)
    ws = open_workspace('toy', root=tmp_path / 'ws', registry_dir=registry, assets_dir=ASSETS)
    first, by_flow, last = (ws.store.read_receipt(r['run_id']) for r in (cold, included, replay))

    reference = [row for row in first['steps'] if row['id'].split('.')[0] == 'reference_track']
    assert reference and all(row['reused_from'] is None for row in reference)                 # the reference track: computed once ...
    assert len({row['id'] for row in reference}) == len(reference)                         # one job per reference step
    explained = ws.store.read_receipt(ws.store.get_record('plans', cold['plan_id'])['explain_run_id'])
    for ids in explained['composed']['shared']:                                              # ... and every shared step after its first is reused
        later = [row for row in first['steps'] if row['id'] in ids[1:]]
        assert later and all(row['reused_from'] == first['run_id'] for row in later), ids
    assert all(row['reused_from'] for row in by_flow['steps'])                                # the flow computes nothing the composition did
    assert all(row['reused_from'] for row in last['steps'])                                   # the replay reuses every job
    assert first['query']['status'] == 'composed' and by_flow['query']['status'] == 'candidate'
    chosen = lambda receipt: {p['name']: p['value'] for p in receipt['how']['params'] if p['name'] in ('chroms', 'bin_size', 'saddle_groups')}  # noqa: E731
    assert chosen(first) == chosen(by_flow) == chosen(last) and chosen(first)['chroms'] == ['chrA']

    def table(receipt, suffix):
        [path] = [p for p in (tmp_path / receipt['delivery_folder']).rglob('*.tsv') if p.as_posix().endswith(suffix)]
        return path.read_bytes()
    for suffix in ('reference_track/pc1.tsv', 'saddle/strength.tsv'):
        assert table(first, suffix) == table(last, suffix), suffix
    flow_files = {p.relative_to(tmp_path / by_flow['delivery_folder']).as_posix(): p
                  for p in (tmp_path / by_flow['delivery_folder']).rglob('*.tsv')}
    assert table(first, 'reference_track/pc1.tsv') == flow_files['reference_track/pc1.tsv'].read_bytes()   # the same E1 track
    # the composition delivers both depth branches of the strength table; the flow's port is the main branch
    main = lambda path: (pd.read_csv(path, sep='\t').query('branch == "main"')  # noqa: E731
                         .set_index(['sample', 'condition', 'metric'])['value'].sort_index())
    pd.testing.assert_series_equal(main(tmp_path / first['delivery_folder'] / 'saddle/strength.tsv'),
                                   main(flow_files['saddle/strength.tsv']))
