"""Durable lifecycle outcomes with the real compiler, receipts and runtime Store.

The execution spy models the lead-owned initial-receipt lifecycle seam. Planning
uses Workspace.run unchanged; no fake persistence backend is used. Until the
runtime-store branch is integrated, store-dependent tests report that dependency.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from hicagent.api import Workspace
from hicagent.runtime_protocol import ProtocolError, RuntimeProtocol, _decisions, _plan_hash
from hicagent.workspace.store import Store


@pytest.fixture
def project(tmp_path, monkeypatch):
    if not hasattr(Store, 'put_record'):
        pytest.fail('requires t3/mcp-store Store.put_record/get_record/list_records integration')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('HICAGENT_METADATA', str(tmp_path / 'metadata'))
    monkeypatch.setenv('HICAGENT_SCRATCH', str(tmp_path / 'scratch'))
    monkeypatch.setenv('HICAGENT_RUNNER', 'host')
    for name in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME'):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv('HICAGENT_ASSET_SETS', '')      # this repository holds only a toy base set; no lab or synth set
    repo = tmp_path / 'assets'
    assets = repo / 'sets/core'
    (assets / 'operators').mkdir(parents=True)
    (assets / 'queries' / 'toy').mkdir(parents=True)
    (assets / 'environment.yml').write_text('name: synthetic\n')
    (assets / 'assetset.yaml').write_text(yaml.safe_dump(
        dict(format=1, name='core', version='1', environment='environment.yml', response='page.py:page')))
    (assets / 'page.py').write_text("def page(question, context, tools):\n    return {'page': 'Dataset ' + context['dataset']['name']}\n")
    (assets / 'types').mkdir()
    (assets / 'types/toy.yaml').write_text(yaml.safe_dump({'prefix': 'toy', 'storage': 'text', 'identity_fields': []}))
    (assets / 'operators' / '_common.py').write_text('')
    (assets / 'operators' / 'toy.py').write_text('''from hicagent.asset_api import StepOutput

def run(ctx, inputs, params):
    path = ctx.staging / 'out.txt'
    path.write_text(str(params['choice']))
    return StepOutput(files={'out': path}, facts={'out': {}}, stats={})
''')
    (assets / 'operators' / 'toy.yaml').write_text(yaml.safe_dump({'operators': {'toy': {
        'impl': 'toy.py:run', 'does': 'Write the chosen number.', 'inputs': {}, 'outputs': {'out': {'type': 'toy'}},
        'params': {'choice': {'type': 'int'}, 'switch': {'type': 'list[string]'}}}}}))
    template = dict(format=1, kind='query', name='toy', title='Synthetic choice', question='Choose a number.',
                    questions=['Choose a number.'], requires=[], inputs={},
                    parameters={'choice': {'type': 'int', 'enum': [1, 2]},
                                'switch': {'type': 'list[string]', 'default': []}},
                    steps=[{'id': 'choose', 'operator': 'toy', 'in': {},
                            'params': {'choice': '$choice', 'switch': '$switch'}}],
                    outputs={'out': {'type': 'toy', 'from': 'choose'}})
    (assets / 'queries' / 'toy' / 'query.yaml').write_text(yaml.safe_dump(template))
    registry = tmp_path / 'registry'
    registry.mkdir()
    source = tmp_path / 'source.txt'
    source.write_text('original')
    (registry / 'toy.yaml').write_text(yaml.safe_dump(
        {'samples': {'A': {'replicate': 1, 'condition': 'Control',
                           'alignment_stats': str(source), 'files': {}}}, 'defaults': {}}))
    def reopen():
        return Workspace('toy', root=tmp_path / 'workspace', assets_dir=repo, registry_dir=registry)
    ws = reopen()
    return SimpleNamespace(ws=ws, protocol=RuntimeProtocol(ws), reopen=reopen, source=source,
                           assets=assets, repo=repo, registry=registry, template=template, root=tmp_path)


def execution_spy(project, monkeypatch, *, crash=False):
    """Model the documented lead-owned receipt-before-scheduling integration seam."""
    ws = project.ws
    original = ws._run
    calls = []
    def run(*, plan_only=False, lifecycle=None, wait=None, **kwargs):
        if plan_only:
            return original(plan_only=True, **kwargs)
        assert lifecycle and lifecycle['plan_id']
        calls.append(deepcopy(kwargs))
        run_id, _ = ws.store.new_run()
        receipt = dict(run_id=run_id, status='running', checks=[], outputs=[], **lifecycle)
        ws.store.write_receipt(receipt)
        plan = ws.store.get_record('plans', lifecycle['plan_id'])
        plan.update(run_id=run_id, status='running')
        ws.store.put_record('plans', plan['plan_id'], plan)
        if crash:
            raise RuntimeError('interrupted after durable initial receipt')
        return receipt
    monkeypatch.setattr(ws, '_run', run)
    return calls


def test_structured_decisions_keep_schema_values_sources_and_locations():
    receipt = {'needs': [{'param': 'threshold', 'type': ['int', 'float'], 'options': [1, 2.5],
                          'default': 1, 'source': {'registry': 'convention'}}],
               'errors': [{'where': 'steps.compare.params.window', 'what': 'invalid', 'got': -1}],
               'how': {'params': [{'name': 'switch', 'value': [], 'from': 'query'}]}}
    rows = _decisions(receipt, 'request-1')
    assert rows[0]['detail'] == receipt['needs'][0]
    assert rows[0]['location'] == 'params.threshold'
    assert rows[1]['location'] == 'steps.compare.params.window'
    assert rows[2]['detail'] == receipt['how']['params'][0]
    assert rows[2]['status'] == 'resolved'
    assert receipt['needs'][0]['type'] == ['int', 'float']


def test_compiled_identity_ignores_receipt_timing_reuse_and_run_identifiers():
    receipt = {'plan_identity': 'sha256:scientific-plan', 'run_id': 'first', 'compute_seconds': 1,
               'plan': ['choose = toy() ×1'],
               'how': {'params': [{'name': 'switch', 'value': [], 'from': 'query'}],
                       'steps': {'reused': 0}}}
    second = deepcopy(receipt)
    second.update(run_id='other', compute_seconds=30, plan=['different display'])
    second['how']['steps']['reused'] = 1
    second['how']['params'][0]['from'] = 'caller'
    assert _plan_hash(receipt) == _plan_hash(second)
    second['how']['params'][0]['value'] = ['enabled']
    assert _plan_hash(receipt) != _plan_hash(second)


def test_ask_and_explain_are_durable_without_computation(project, monkeypatch):
    monkeypatch.setattr(project.ws, 'find', lambda **kwargs: pytest.fail('ask(query=) needs no find page'))
    request = project.protocol.ask('Choose a number.', 'Original request verbatim', query='toy')
    assert request['status'] == 'needs_input' and request['match']['query'] == 'toy'
    assert project.ws.store.read_receipt(request['match']['compile_run_id'])['status'] == request['match']['status']
    assert any(d['location'] == 'params.choice' for d in request['decisions'])
    plan = project.protocol.explain(query='toy', params={'choice': 2}, request_id=request['request_id'])
    assert plan['status'] == 'ready', plan
    assert plan['invocation']['params'] == {'choice': 2}
    assert next(r for r in plan['resolution'] if r['name'] == 'switch')['from'] == 'query'
    assert not (project.root / 'result').exists()
    assert not list((project.root / 'workspace' / 'objects').glob('*/identity.json'))
    reopened = RuntimeProtocol(project.reopen())
    assert reopened.store.get_record('requests', request['request_id'])['original_request'] == 'Original request verbatim'
    assert reopened.store.get_record('plans', plan['plan_id'])['compiled_plan_hash'] == plan['compiled_plan_hash']
    assert reopened.store.list_records('decisions')


def test_ask_with_query_and_params_records_the_compile_it_ran_and_no_draft(project):
    request = project.protocol.ask('Choose a number.', 'Verbatim', query='toy', params={'choice': 2})
    assert request['status'] == 'matched' and set(request['match']) == {'query', 'compile_run_id', 'status'}
    receipt = project.ws.store.read_receipt(request['match']['compile_run_id'])
    row = next(r for r in receipt['how']['params'] if r['name'] == 'choice')
    assert {k: row[k] for k in ('value', 'from', 'level', 'origin')} == {'value': 2, 'from': 'caller', 'level': 'runtime_slot', 'origin': 'caller'}
    assert any(d['location'] == 'params.choice' and d['detail']['value'] == 2 for d in request['decisions'])


def test_unresolved_and_changed_choices_cannot_execute(project, monkeypatch):
    unresolved = project.protocol.explain(query='toy')
    ready = project.protocol.explain(query='toy', params={'choice': 1})
    calls = execution_spy(project, monkeypatch)
    with pytest.raises(ProtocolError) as error:
        project.protocol.run_confirmed(unresolved['plan_id'], {'choice': 1})
    assert error.value.code == 'plan_not_ready'
    for choices in ({'choice': 2}, {'choice': True}, {'unknown': 1}, {'switch': ['enabled']}):
        with pytest.raises(ProtocolError) as error:
            project.protocol.run_confirmed(ready['plan_id'], choices)
        assert error.value.code == 'changed_choice'
    assert calls == []


@pytest.mark.parametrize('change', ['registry', 'flow', 'library', 'library_version', 'loaded_dataset'])
def test_changed_inputs_refuse_confirmation_before_execution(project, monkeypatch, change):
    flow = project.root / 'flow.yaml'
    flow.write_text(yaml.safe_dump({**project.template, 'name': 'candidate'}))
    request = {'request_id': 'request-stale', 'question': 'Choose a number.', 'plan_ids': []}
    project.ws.store.put_record('requests', request['request_id'], request)
    plan = project.protocol.explain(request_id=request['request_id'], flow=flow, params={'choice': 1})
    assert plan['status'] == 'ready', plan
    calls = execution_spy(project, monkeypatch)
    if change == 'registry':
        path = project.registry / 'toy.yaml'
        path.write_text(path.read_text() + '\n# a registry revision\n')
    elif change == 'flow':
        flow.write_text(flow.read_text().replace('choice: $choice', 'choice: 2'))
    elif change == 'library':
        from hicagent import compiler
        compiles = []
        compile_query = compiler.compile_query

        def count(*args, **kwargs):
            compiles.append(1)
            return compile_query(*args, **kwargs)

        monkeypatch.setattr(compiler, 'compile_query', count)
        path = project.assets / 'operators' / 'toy.py'
        path.write_text(path.read_text() + '\n# changed registered implementation\n')
        if hasattr(project.ws, 'register_assets'):
            project.ws.register_assets()
    elif change == 'library_version':
        original_library = project.ws.library
        def library_with_new_overlay():
            library = original_library()
            library.version += '-registered-local-operator-revision'
            return library
        monkeypatch.setattr(project.ws, 'library', library_with_new_overlay)
    else:
        project.ws.dataset.defaults['choice'] = 2
    with pytest.raises(ProtocolError) as error:
        project.protocol.run_confirmed(plan['plan_id'])
    assert error.value.code in ('stale_plan', 'stale_dataset')
    assert project.ws.store.get_record('plans', plan['plan_id'])['status'] == 'stale'
    assert project.ws.store.get_record('requests', request['request_id'])['status'] == 'stale'
    assert calls == []
    if change == 'library':
        assert compiles == []      # refused before any compile; the caller explains again
        receipt = project.ws.store.read_receipt(plan['explain_run_id'])
        assert receipt['compiled_from']['status'] == 'stale'
        assert receipt['compiled_from']['reason'] == 'library_changed'


def test_workspace_objects_added_after_explain_trigger_a_validated_recompile(project):
    ws = project.ws
    first = ws.explain(query='toy', params={'choice': 1})
    second = ws.explain(query='toy', params={'choice': 2})
    assert ws.run_plan(first['plan_id'])['status'] == 'completed'
    result = ws.run_plan(second['plan_id'])
    assert result['status'] == 'completed'
    receipt = ws.store.read_receipt(result['run_id'])
    assert receipt['compiled_from']['status'] == 'recompiled'
    assert receipt['compiled_from']['reason'] == 'workspace_objects_changed'
    assert receipt['plan_identity'] == ws.store.read_receipt(second['explain_run_id'])['plan_identity']
    assert ws.store.resolve(receipt['outputs'][0]['object_id']).path.read_bytes() == b'2'


def test_reopened_async_run_keeps_links_and_refreshes_delivery(project, monkeypatch):
    request = project.protocol.ask('Choose a number.', 'Verbatim')
    plan = project.protocol.explain(query='toy', params={'choice': 2}, request_id=request['request_id'])
    calls = execution_spy(project, monkeypatch)
    running = project.protocol.run_confirmed(plan['plan_id'], {'choice': 2, 'switch': []}, wait=0)
    assert running['status'] == 'running'
    assert calls == [plan['invocation']]
    reopened = RuntimeProtocol(project.reopen())
    receipt = reopened.store.read_receipt(running['run_id'])
    assert receipt['plan_id'] == plan['plan_id'] and receipt['request_id'] == request['request_id']
    assert reopened.store.get_record('plans', plan['plan_id'])['run_id'] == running['run_id']
    with pytest.raises(ProtocolError):
        reopened.run_confirmed(plan['plan_id'])
    receipt.update(status='completed', outputs=[{'name': 'out', 'object_id': 'toy-synthetic'}])
    reopened.store.write_receipt(receipt)
    assert reopened.refresh(plan['plan_id'])['outputs'] == receipt['outputs']
    assert reopened.store.get_record('requests', request['request_id'])['status'] == 'completed'
    assert reopened.store.get_record('deliveries', running['run_id'])['plan_id'] == plan['plan_id']
    assert reopened.refresh(plan['plan_id'])['status'] == 'completed'


def test_crash_preserves_initial_receipt_and_plan_run_link(project, monkeypatch):
    plan = project.protocol.explain(query='toy', params={'choice': 1})
    execution_spy(project, monkeypatch, crash=True)
    with pytest.raises(RuntimeError):
        project.protocol.run_confirmed(plan['plan_id'])
    reopened = RuntimeProtocol(project.reopen())
    saved = reopened.store.get_record('plans', plan['plan_id'])
    assert saved['run_id']
    assert reopened.store.read_receipt(saved['run_id'])['plan_id'] == plan['plan_id']
    with pytest.raises(ProtocolError):
        reopened.run_confirmed(plan['plan_id'])


def test_current_registry_must_match_cached_dataset_before_explain(project):
    path = project.registry / 'toy.yaml'
    raw = yaml.safe_load(path.read_text())
    raw['defaults']['choice'] = 2
    path.write_text(yaml.safe_dump(raw))
    with pytest.raises(ProtocolError) as error:
        project.protocol.explain(query='toy')
    assert error.value.code == 'stale_dataset'


def test_confirmed_candidate_refuses_edited_revision_and_redo_carries_lifted_values(project):
    ws = project.ws
    script = project.root / 'choose.py'
    script.write_text((project.assets / 'operators' / 'toy.py').read_text())
    definition = {**project.template, 'name': 'define-choice', 'steps': [{
        'id': 'choose', 'script': script.name, 'defines': 'number_choice', 'in': {}, 'inputs': {},
        'outputs': {'out': {'type': 'toy'}}, 'parameters': {'choice': {'type': 'int'}},
        'params': {'choice': '$choice'},
        'method': {'does': 'Write the chosen number.', 'reference': {'source': 'Synthetic fixture'}}}],
        'outputs': {'out': {'type': 'toy', 'from': 'choose.out'}}}
    published = ws.run(flow=definition, params={'choice': 1})
    [candidate] = published['published_measures']
    flow = {'name': 'choose-by-measure',
            'steps': [{'include': {'measure': 'number_choice'}, 'as': 'number'}],
            'outputs': {'out': {'type': 'toy', 'from': 'number.out'}}}
    explained = ws.explain(flow=flow, params={'choice': 2})
    assert explained['status'] == 'ready', explained['decisions']
    ws = project.reopen()
    result = ws.run_plan(explained['plan_id'])
    replay = ws.run(like=result['run_id'])
    assert replay['status'] == 'completed', replay
    receipt = ws.store.read_receipt(replay['run_id'])
    [row] = receipt['steps']
    assert row['params']['choice'] == 2 and row['reused_from'] == result['run_id']
    saved_flow = yaml.safe_load(Path(receipt['call']['flow']).read_text())
    assert saved_flow['steps'][0]['include']['revision'] == candidate['revision']

    composed = ws.compose(['number_choice'], params={'choice': 1})
    assert composed['status'] == 'completed', composed
    [selected] = ws.store.read_receipt(composed['run_id'])['steps']
    assert ws.store.resolve(selected['outputs'][0]).path.read_text() == '1'

    stale = ws.explain(flow=flow, params={'choice': 2})
    path = ws.local / 'measure-revisions' / candidate['revision'].removeprefix('sha256:') / 'measure.json'
    path.write_text(path.read_text().replace('Write the chosen number.', 'Write another number.'))
    with pytest.raises(ProtocolError) as error:
        ws.run_plan(stale['plan_id'])
    assert error.value.code == 'stale_source'
    saved = ws.store.get_record('plans', stale['plan_id'])
    assert saved['status'] == 'stale' and 'run_id' not in saved


def test_provided_input_bytes_are_part_of_confirmation(project):
    path = project.assets / 'queries' / 'toy' / 'query.yaml'
    query = yaml.safe_load(path.read_text())
    query['inputs'] = {'items': {'type': 'toy', 'count': {'min': 1}}}
    query['steps'][0]['in'] = {'items': 'items'}
    path.write_text(yaml.safe_dump(query))
    path = project.assets / 'operators' / 'toy.yaml'
    operators = yaml.safe_load(path.read_text())
    operators['operators']['toy']['inputs'] = {'items': {'type': 'toy'}}
    path.write_text(yaml.safe_dump(operators))
    project.ws.register_assets()
    identity = {'object_id': 'toy-input', 'type': 'toy', 'facts': {}, 'unknown': {},
                'label': {'origin': 'dataset', 'checks': None}, 'provenance': {},
                'content': {'hash': 'registered-input-hash', 'files': [],
                            'external': {'path': str(project.source), 'size': project.source.stat().st_size,
                                         'mtime_ns': project.source.stat().st_mtime_ns}}}
    project.ws.store.register(identity)
    plan = project.protocol.explain(query='toy', params={'choice': 1}, provide={'items': ['toy-input']})
    assert plan['status'] == 'ready', plan
    stat = project.source.stat()
    project.source.write_text('modified')
    os.utime(project.source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises(ProtocolError) as error:
        project.protocol.run_confirmed(plan['plan_id'])
    assert error.value.code == 'stale_plan'


def test_confirmed_invocation_executes_real_compiled_step(project, monkeypatch):
    plan = project.protocol.explain(query='toy', params={'choice': 2})
    again = project.protocol.explain(query='toy', params={'choice': 2})
    assert plan['compiled_plan_hash'] == again['compiled_plan_hash']
    original_run = project.ws._run
    original_write = project.ws.store.write_receipt
    initial = []

    def run(*, lifecycle=None, **kwargs):
        if lifecycle is None:
            return original_run(**kwargs)
        def write(receipt):
            receipt.update(lifecycle)
            original_write(receipt)
            if not initial:
                initial.append(project.ws.store.read_receipt(receipt['run_id']))
                saved = project.ws.store.get_record('plans', lifecycle['plan_id'])
                saved.update(run_id=receipt['run_id'], status=receipt['status'])
                project.ws.store.put_record('plans', saved['plan_id'], saved)
        monkeypatch.setattr(project.ws.store, 'write_receipt', write)
        try:
            return original_run(**kwargs)
        finally:
            monkeypatch.setattr(project.ws.store, 'write_receipt', original_write)

    monkeypatch.setattr(project.ws, '_run', run)
    result = project.protocol.run_confirmed(plan['plan_id'])
    assert result['status'] == 'completed', json.dumps(result, indent=2)
    assert initial[0]['status'] == 'running' and initial[0]['plan_id'] == plan['plan_id']
    receipt = project.ws.store.read_receipt(result['run_id'])
    assert receipt['plan_identity'] == project.ws.store.read_receipt(plan['explain_run_id'])['plan_identity']
    files = list((project.ws.store.root / 'objects').rglob('out.txt'))
    assert files and files[0].read_text() == '2'


def test_ask_without_query_matches_english_question_without_selecting(project, monkeypatch):
    second = project.assets / 'queries' / 'another'
    second.mkdir()
    (second / 'query.yaml').write_text(yaml.safe_dump({**project.template, 'name': 'another'}))
    project.ws.register_assets()
    import cooler
    matrix = Path(__file__).resolve().parents[3] / 'tests/fixtures/synth/ctrl_rep1.mcool'
    chroms = dict(cooler.Cooler(f'{matrix}::/resolutions/50000').chromsizes)
    project.ws.dataset.samples['A']['files'] = {'mcool': {
        'path': str(matrix), 'resolutions': {50000: {'chromsizes': chroms}}}}
    monkeypatch.setattr(project.ws, '_run', lambda **kwargs: pytest.fail('ask selected a query'))
    request = project.protocol.ask('Choose a number.', 'Verbatim unrelated original request', params={'choice': 2})
    assert {c['name'] for c in request['match']['candidates']} == {'toy', 'another'}
    assert all(c['score'] > 0 and 'number' in c['matched_terms'] for c in request['match']['candidates'])
    assert request['plan_ids'] == []
    assert request['supplied_params'] == {'choice': 2}
    assert request['original_request'] == 'Verbatim unrelated original request'
    assert project.protocol.ask('Unmatched zebras.', 'Choose a number.')['match']['candidates'] == []


@pytest.mark.parametrize('location', ['dot_ran', 'pinned_local', 'local_query'])
def test_runtime_records_do_not_invalidate_confirmed_plan(project, monkeypatch, location):
    query = 'toy'
    if location == 'local_query':
        query = 'local-copy'
        directory = project.ws.local / 'queries' / query
        directory.mkdir(parents=True)
        (directory / 'query.yaml').write_text(yaml.safe_dump({**project.template, 'name': query}))
    library = project.ws.library()
    if location == 'pinned_local':
        library.local = library.root / 'runtime-local'
    monkeypatch.setattr(project.ws, 'library', lambda: library)
    plan = project.protocol.explain(query=query, params={'choice': 1})
    assert plan['status'] == 'ready'
    directory = library.root / '.ran' if location == 'dot_ran' else library.ran_dir(query)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'ran.yaml').write_text('[]\n')
    if location != 'local_query':
        (directory / 'receipt.json').write_text('{"run_id": "unrelated-runtime-record"}\n')
    calls = execution_spy(project, monkeypatch)
    assert project.protocol.run_confirmed(plan['plan_id'])['status'] == 'running'
    assert len(calls) == 1
