"""The public MCP lifecycle keeps durable links and runs only reviewed choices."""
import asyncio
import json
import re
from copy import deepcopy
import shutil
import pytest
import yaml

from hicagent.mcp_server import create_server, wire
from tests.core.runtime.test_protocol import project  # shared synthetic operator fixture


def test_mcp_ask_explain_run_and_reopen(project, monkeypatch):
    monkeypatch.setenv('HICAGENT_RUNNER', 'host')
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '1')
    registry = project.registry / 'toy.yaml'
    raw = yaml.safe_load(registry.read_text())
    raw['samples']['A']['files'] = {'hic': {'chromsizes': {'chrA': 100}, 'resolutions': []}}
    registry.write_text(yaml.safe_dump(raw))
    template = project.assets / 'queries' / 'toy' / 'query.yaml'
    spec = yaml.safe_load(template.read_text())
    spec['limits'] = ['A number is not a measurement.', '(when choice is 2) Two is even.']
    template.write_text(yaml.safe_dump(spec))
    project.ws.register_assets()
    server = create_server('toy', project.ws.store.root, project.repo, project.registry)

    async def exercise():
        async def call(name, **kwargs):
            result = await server.call_tool(name, kwargs)
            assert not result.is_error, [block.text for block in result.content]
            return result.structured_content
        request = await call('ask', question='Choose a number.', request='Keep my original words.')
        pending = await call('explain', request_id=request['request_id'], query='toy')
        assert pending['status'] == 'needs_input'
        refused = await server.call_tool('run', {'plan_id': pending['plan_id']})
        assert refused.is_error
        plan = await call('explain', request_id=request['request_id'], query='toy', params={'choice': 2})
        assert plan['status'] == 'ready'
        assert not list((project.ws.store.root / 'objects').glob('*/identity.json'))
        details = await call('detail', plan_id=plan['plan_id'], section='parameters', page_size=1)
        # a parameter whose value and template default are both empty is left out of the page and named there
        assert details['total'] == 1 and len(details['items']) == 1 and 'hidden_empty' in details
        assert plan['query']['limits'] == ['A number is not a measurement.']                             # the ones that always hold
        pointer = re.search(r"detail\(plan_id='([^']+)', section='limits'\)", plan['query']['conditional_limits'])
        assert pointer and pointer.group(1) == plan['plan_id']                                        # the conditional one is counted, with where to read it
        limits = (await server.call_tool('detail', {'plan_id': pointer.group(1), 'section': 'limits'})).content[0].text
        assert '- A number is not a measurement.' in limits and '- (when choice is 2) Two is even.' in limits   # the list itself
        refused = await server.call_tool('run', {'plan_id': plan['plan_id'], 'params': {'choice': 1}})
        assert refused.is_error
        result = await call('run', plan_id=plan['plan_id'])
        assert result['status'] == 'completed', json.dumps(result, default=str)
        assert result['query']['limits'] == ['A number is not a measurement.']
        pointer = re.search(r"detail\(run_id='([^']+)', section='limits'\)", result['query']['conditional_limits'])
        assert pointer and pointer.group(1) == result['run_id']
        assert 'Two is even.' in (await server.call_tool('detail', {'run_id': pointer.group(1), 'section': 'limits'})).content[0].text
        import hicagent.planning as planning
        budget = planning.PAGE_BUDGET
        monkeypatch.setattr(planning, 'PAGE_BUDGET', 20)                                   # a detail reply over the budget
        for args in ({'run_id': result['run_id'], 'section': 'limits'}, {'plan_id': plan['plan_id'], 'section': 'limits'},
                     {'plan_id': plan['plan_id'], 'section': 'parameters'}):
            long = await server.call_tool('detail', args)
            text = long.content[0].text
            path = re.search(r' in (/\S+/pages/\S+\.md) ', text.split('\n', 1)[0])
            assert path and len(text) <= 2000 and not long.structured_content, args      # is kept whole in a file, with an index
            assert ('Two is even.' if args['section'] == 'limits' else '"total": 1') in open(path.group(1)).read()
        monkeypatch.setattr(planning, 'PAGE_BUDGET', budget)
        return request, plan, result

    request, plan, result = asyncio.run(exercise())
    reopened = project.reopen()
    receipt = reopened.store.read_receipt(result['run_id'])
    assert receipt['request_id'] == request['request_id']
    assert receipt['plan_id'] == plan['plan_id']
    assert reopened.store.get_record('plans', plan['plan_id'])['run_id'] == result['run_id']
    assert reopened.store.get_record('requests', request['request_id'])['original_request'] == 'Keep my original words.'
    assert reopened.store.get_record('deliveries', result['run_id'])['status'] == 'completed'
    assert next((reopened.store.root / 'objects').rglob('out.txt')).read_text() == '2'


def test_reopen_repairs_a_receipt_written_before_plan_link(project):
    plan = project.ws.explain(query='toy', params={'choice': 1})
    stored = project.ws.store.get_record('plans', plan['plan_id'])
    stored['status'] = 'running'
    project.ws.store.put_record('plans', plan['plan_id'], stored)
    run_id, _ = project.ws.store.new_run()
    project.ws.store.write_receipt({'run_id': run_id, 'plan_id': plan['plan_id'], 'request_id': None,
                                   'status': 'running', 'steps': []})
    reopened = project.reopen()
    assert reopened.store.get_record('plans', plan['plan_id'])['run_id'] == run_id


def test_explain_writes_no_objects(project):
    assert project.ws.explain(query='toy', params={'choice': 1})['status'] == 'ready'
    assert not list((project.ws.store.root / 'objects').glob('*/identity.json'))


def test_explain_external_declarations_stay_private_until_confirmation(project):
    registry = project.registry / 'toy.yaml'
    raw = yaml.safe_load(registry.read_text())
    raw['assembly'] = 'toy'
    raw['samples']['A']['files'] = {'hic': {'chromsizes': {'chrA': 100}, 'resolutions': []}}
    raw['external_sets'] = {}   # a registry that declares its own sets (none here) holds them in raw as well
    registry.write_text(yaml.safe_dump(raw))
    ws = project.reopen()
    table = project.root / 'measurements.tsv'
    table.write_text('sample\tvalue\nA\t1\n')
    declaration = {'measurements': {'path': str(table), 'adapter': 'processed_table', 'type': 'metric_table',
                                    'declare': {'coordinate_system': 'none', 'condition': 'Control',
                                                'cell': 'toy', 'source': 'supplied', 'role': 'measurement'}}}
    plan = ws.explain(query='toy', params={'choice': 1}, external_sets=declaration)
    assert plan['status'] == 'ready', plan['decisions']
    assert not (ws.store.root / 'external_sets.json').exists()
    assert 'measurements' not in ws.dataset.external_sets
    assert not list((ws.store.root / 'objects').glob('*/identity.json'))
    result = ws.run_plan(plan['plan_id'])
    assert result['status'] == 'completed', result
    assert 'measurements' in ws.dataset.external_sets
    assert (ws.store.root / 'external_sets.json').exists()
    assert table.read_text() == 'sample\tvalue\nA\t1\n'
    # the next call in the same open workspace is not refused as a registry that changed under it (Q15, coverage wave)
    again = ws.explain(query='toy', params={'choice': 2})
    assert again['status'] == 'ready', again['decisions']


@pytest.mark.parametrize('saved_status', ['running', 'completed'])
def test_reopen_reconciles_final_receipt_even_with_existing_run_link(project, saved_status):
    ws = project.ws
    ws.store.put_record('requests', 'request-crash', {'request_id': 'request-crash', 'status': 'running'})
    plan = ws.explain(query='toy', params={'choice': 1})
    run_id, _ = ws.store.new_run()
    plan.update(status=saved_status, run_id=run_id, request_id='request-crash')
    ws.store.put_record('plans', plan['plan_id'], plan)
    ws.store.write_receipt({'run_id': run_id, 'plan_id': plan['plan_id'], 'request_id': 'request-crash',
                           'status': 'completed', 'steps': [], 'outputs': []})
    reopened = project.reopen()
    assert reopened.store.get_record('requests', 'request-crash')['status'] == 'completed'
    assert reopened.store.get_record('plans', plan['plan_id'])['status'] == 'completed'
    assert reopened.store.get_record('deliveries', run_id)['status'] == 'completed'


def test_reopen_marks_abandoned_submission_interrupted(project):
    plan = project.ws.explain(query='toy', params={'choice': 1})
    plan['status'] = 'running'
    project.ws.store.put_record('plans', plan['plan_id'], plan)
    reopened = project.reopen()
    assert reopened.store.get_record('plans', plan['plan_id'])['status'] == 'interrupted'
    with pytest.raises(ValueError, match='already submitted'):
        reopened.run_plan(plan['plan_id'])


def test_registration_uses_configured_source_and_registered_assembly_candidates(project):
    checks = project.assets / 'references/assembly_check'
    checks.mkdir(parents=True)
    (checks / 'a.yaml').write_text(yaml.safe_dump({'species': 'toy', 'lengths': {'chrA': 100}}))
    project.ws.register_assets()
    (checks / 'a.yaml').unlink()
    (checks / 'b.yaml').write_text(yaml.safe_dump({'species': 'toy', 'lengths': {'chrA': 200}}))
    reopened = project.reopen()
    assert set(reopened.dataset.assembly_check) == {'a'}
    reopened.register_assets()
    assert set(reopened.dataset.assembly_check) == {'b'}
    (project.assets / 'queries' / 'toy' / 'query.yaml').unlink()
    with pytest.raises(ValueError, match='same name'):
        reopened._check_local_name('toy')
    other = project.root / 'different-assets'
    shutil.copytree(project.repo, other)
    with pytest.raises(ValueError, match='configured asset source'):
        reopened.register_assets(other)


@pytest.mark.parametrize('with_imports', [False, True])
def test_confirmation_refuses_flow_changed_after_last_validation(project, monkeypatch, with_imports):
    flow = project.root / 'flow.yaml'
    template = deepcopy(project.template)
    template['name'] = 'custom-choice'
    flow.write_text(yaml.safe_dump(template))
    declarations = None
    if with_imports:
        registry = project.registry / 'toy.yaml'
        raw = yaml.safe_load(registry.read_text())
        raw['assembly'] = 'toy'
        raw['samples']['A']['files'] = {'hic': {'chromsizes': {'chrA': 100}, 'resolutions': []}}
        registry.write_text(yaml.safe_dump(raw))
        project.ws = project.reopen()
        table = project.root / 'measurements.tsv'
        table.write_text('sample\tvalue\nA\t1\n')
        declarations = {'measurements': {'path': str(table), 'adapter': 'processed_table', 'type': 'metric_table',
                                         'declare': {'coordinate_system': 'none', 'condition': 'Control',
                                                     'cell': 'toy', 'source': 'supplied', 'role': 'measurement'}}}
    plan = project.ws.explain(flow=flow, params={'choice': 1}, external_sets=declarations)
    assert plan['status'] == 'ready'
    original = project.ws._run
    def raced(**kwargs):
        if kwargs.get('lifecycle'):
            template['steps'][0]['params']['choice'] = 2
            flow.write_text(yaml.safe_dump(template))
        return original(**kwargs)
    monkeypatch.setattr(project.ws, '_run', raced)
    with pytest.raises(ValueError, match='dispatch plan changed'):
        project.ws.run_plan(plan['plan_id'])
    assert project.ws.store.get_record('plans', plan['plan_id'])['status'] == 'stale'
    assert not (project.ws.store.root / 'external_sets.json').exists()
    assert 'measurements' not in project.ws.dataset.external_sets
    assert not list((project.ws.store.root / 'objects').glob('*/identity.json'))


def test_mcp_uses_new_registered_response_without_restart(project):
    registry = project.registry / 'toy.yaml'
    raw = yaml.safe_load(registry.read_text())
    raw['samples']['A']['files'] = {'hic': {'chromsizes': {'chrA': 100}, 'resolutions': []}}
    registry.write_text(yaml.safe_dump(raw))
    manifest = project.assets / 'assetset.yaml'
    spec = yaml.safe_load(manifest.read_text())
    spec['response'] = 'response.py:respond'
    manifest.write_text(yaml.safe_dump(spec))
    (project.assets / 'response.py').write_text(
        "from pathlib import Path\n"
        "def respond(question, context, tools):\n"
        "    return {'page': Path(__file__).with_name('word.txt').read_text()}\n")
    word = project.assets / 'word.txt'
    word.write_text('First registered response')
    project.ws.register_assets()
    server = create_server('toy', project.ws.store.root, project.repo, project.registry)

    async def exercise():
        first = await server.call_tool('find', {'question': 'Choose a number.'})
        assert not first.is_error
        assert 'First registered response' in first.content[0].text
        word.write_text('Second registered response')
        registered = await server.call_tool('register_assets', {})
        assert not registered.is_error
        second = await server.call_tool('find', {'question': 'Choose a number.'})
        assert not second.is_error
        assert 'Second registered response' in second.content[0].text
    asyncio.run(exercise())


def test_confirmed_flow_runs_frozen_script_and_helper_after_sources_disappear(project, monkeypatch):
    flow = project.root / 'flow.yaml'
    template = deepcopy(project.template)
    template['name'] = 'frozen-choice'
    template['steps'] = [{'id': 'choose', 'script': 'choose.py', 'in': {}, 'inputs': {},
                          'outputs': {'out': {'type': 'toy'}},
                          'parameters': {'choice': {'type': 'int'}}, 'params': {'choice': '$choice'}}]
    flow.write_text(yaml.safe_dump(template))
    script = project.root / 'choose.py'
    script.write_text('from hicagent.asset_api import StepOutput\nfrom .helper import render\n'
                      'def run(ctx, inputs, params):\n'
                      '    path = ctx.staging / "out.txt"\n'
                      '    path.write_text(render(params["choice"]))\n'
                      '    return StepOutput(files={"out": path}, facts={"out": {}}, stats={})\n')
    helper = project.root / 'helper.py'
    helper.write_text('def render(value): return "approved " + str(value)\n')
    plan = project.ws.explain(flow=flow, params={'choice': 2})
    assert plan['status'] == 'ready', plan['decisions']
    assert str(helper) in plan['fingerprints']['sources']
    from hicagent import executor
    original = executor.execute
    def remove_originals(*args, **kwargs):
        flow.unlink()
        script.unlink()
        helper.unlink()
        return original(*args, **kwargs)
    monkeypatch.setattr(executor, 'execute', remove_originals)
    result = project.ws.run_plan(plan['plan_id'])
    assert result['status'] == 'completed', result
    assert next((project.ws.store.root / 'objects').rglob('out.txt')).read_text() == 'approved 2'
    # Snapshot directories are deliberately sealed; permit pytest's fixture cleanup.


def latest(ws):
    return max((ws.store.root / 'runs').glob('run-*/receipt.json'), key=lambda path: path.stat().st_mtime_ns).parent.name


def test_mcp_reports_candidate_evidence_publication_and_replayed_checks(project):
    ws = project.ws
    folder = project.assets / 'checks' / 'number'
    folder.mkdir(parents=True)
    (folder / 'check.yaml').write_text(yaml.safe_dump(dict(
        name='number', title='Check number', requires='Number present', reads=[], unit='output', hint='Check the number')))
    (folder / 'check.py').write_text("from hicagent.asset_api import Verdict\n"
                                     "def judge(facts, params):\n"
                                     "    return [Verdict('number', 'pass', 1, 'one number')]\n")
    ws.register_assets()
    server = create_server('toy', ws.store.root, project.repo, project.registry)
    script = project.root / 'choice.py'
    script.write_text((project.assets / 'operators/toy.py').read_text())
    flow = project.root / 'define.yaml'
    spec = {**project.template, 'name': 'choose', 'steps': [{
        'id': 'choose', 'script': script.name, 'defines': 'chosen_number', 'in': {}, 'inputs': {},
        'outputs': {'out': {'type': 'toy'}}, 'params': {'choice': '$choice'}, 'combine_checks': [],
        'checks': [{'check': 'number', 'on': ['out'], 'after': True}],
        'method': {'does': 'Write one number.', 'reference': {'source': 'Synthetic fixture'}}}]}
    flow.write_text(yaml.safe_dump(spec))
    def call(path, params):
        reply = asyncio.run(server.call_tool('run', {'flow': str(path), 'params': params}))
        return reply.content[0].text
    first = call(flow, {'choice': 1})
    assert 'Measure publication: chosen_number new' in first
    # detail names its run: without run_id (or plan_id) it is refused even though a run exists here
    assert asyncio.run(server.call_tool('detail', {})).is_error
    with pytest.raises(ValueError):
        ws.detail()
    receipt = ws.store.read_receipt(latest(ws))
    compact = wire({key: receipt[key] for key in ('run_id', 'status', 'outputs', 'published_measures')})
    assert 'Measure publication: chosen_number new' in json.loads(compact.content[0].text)['measure_evidence']
    revision = ws.describe('chosen_number')['revision']
    replay = project.root / 'again.yaml'
    replay.write_text(yaml.safe_dump({'name': 'again', 'steps': [{'include': {'measure': 'chosen_number'}, 'as': 'n'}],
                                      'outputs': {'out': {'type': 'toy', 'from': 'n.out'}}}))
    answer = call(replay, {})
    assert f'chosen_number {revision} (outputs: out)' in answer, answer
    receipt = ws.store.read_receipt(latest(ws))
    assert any(c['check'] == 'number' and c['result'] == 'pass' for c in receipt['checks'])
    assert receipt['expanded'][0]['spec']['combine_checks'] == []
    script.write_text(script.read_text() + '\n# edited\n')
    refused = call(flow, {'choice': 1})
    assert 'chosen_number refused' in refused and 'another definition' in refused


def test_the_question_block_keeps_the_limits_that_always_hold_and_counts_the_conditional_ones():
    from hicagent.mcp_server import query_head
    head = query_head({'name': 'q', 'limits': ['Always.', '(when x is 1) Written.', {'text': 'Mapped.', 'when': 'y is on'},
                                              {'text': 'Mapped, always.'}]}, 'detail(...)')
    assert head['limits'] == ['Always.', 'Mapped, always.'] and 'detail(...)' in head['conditional_limits']
    assert 'limits' not in query_head({'limits': ['(when x) A.']}, 'w') and 'conditional_limits' not in query_head({'limits': ['A.']}, 'w')


def test_a_tool_call_on_a_database_locked_past_the_limit_says_so_instead_of_error_executing_tool(project, monkeypatch):
    from hicagent.workspace import store as workspace_store
    from tests.core.runtime.test_store import lock_from_another_process
    server = create_server('toy', project.ws.store.root, project.repo, project.registry)
    monkeypatch.setattr(workspace_store, 'LOCK_WAIT_LIMIT', 0.3)
    monkeypatch.setattr(workspace_store, 'BUSY_TIMEOUT', 0.05)
    holder = lock_from_another_process(project.ws.store.database)
    try:
        result = asyncio.run(server.call_tool('explain', {'query': 'toy', 'params': {'choice': 1}}))
    finally:
        holder.communicate('')
    text = result.content[0].text
    assert result.is_error and 'locked by process' in text and 'retry of the same call reuses' in text
