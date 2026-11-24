"""Flow execution, immutable redo, typed outputs and delivery on the synthetic registry."""
import json
from pathlib import Path

import pytest
import yaml

from hicagent import open_workspace
from hicagent.library import load
from hicagent.schema import sha256_file
from tests.core.engine.conftest import FIXTURES, summary_flow
from tests.helpers.delivery import delivery_flow


def test_a_confirmed_flow_replays_in_a_new_session_after_the_original_is_removed(project):
    ws, flow, assets, registry = project
    summary_flow(flow, assets)
    assert 'learned-boundary' not in ws.library().requests()
    explained = ws.explain(flow=flow, params={'conditions': ['Treatment']})
    assert explained['status'] == 'ready', explained['receipt']
    result = ws.run_plan(explained['plan_id'])
    assert result['status'] == 'completed', result
    delivered = Path(result['delivery_folder']) / 'summary/summary.tsv'
    assert str(delivered) in result['delivery_info']['files']
    table = delivered.read_bytes()
    second = open_workspace('toy', root=ws.store.root, assets_dir=assets, registry_dir=registry)
    assert 'learned-boundary' not in second.library().requests()
    frozen = ws.store.read_receipt(result['run_id'])['call']['flow']
    flow.unlink()
    (flow.parent / 'summary.py').unlink()
    again = second.run(flow=frozen, params={'conditions': ['Treatment']})
    assert again['status'] == 'completed', again
    assert again['how']['steps']['reused'] == again['how']['steps']['total']
    assert all(s.get('reused_from') for s in second.store.read_receipt(again['run_id'])['steps'])
    assert again['how']['methods'] == result['how']['methods']
    assert (Path(again['delivery_folder']) / 'summary/summary.tsv').read_bytes() == table


def test_a_shipped_query_records_its_run_and_returns_the_version_used(project):
    ws, _, _, _ = project
    called = ws.run(query='reference-boundaries', params={'reference_condition': 'Treatment'})
    assert called['status'] == 'completed' and ws.library().query_status('reference-boundaries') == 'shipped'
    ran_records = yaml.safe_load((ws.library().ran_dir('reference-boundaries') / 'ran.yaml').read_text())
    assert ran_records[-1]['run_id'] == called['run_id'] and not called.get('saved_asset')   # recorded, nothing saved
    assert called['query_used']['version'] == ran_records[-1]['hash']


def test_a_flow_with_errors_lists_them_all_before_any_calculation_and_an_empty_required_input_is_one_error(project):
    ws, flow, _, _ = project
    original = flow.read_text()
    q = yaml.safe_load(original)
    q['steps'] += [{'id': 'absent', 'operator': 'no_such_operator', 'in': ['no_such_input']},
                   {'id': 'script', 'script': 'scripts/missing.py', 'in': ['boundaries'], 'inputs': {'boundaries': 'boundary_set'},
                    'outputs': {'boundaries': 'boundary_set'}, 'params': {}}]
    flow.write_text(yaml.safe_dump(q))
    result = ws.run(flow=str(flow), params={'reference_condition': 'no_such_condition'})
    assert result['status'] == 'needs_input' and len(result['errors']) >= 3 and not ws.store.read_receipt(result['run_id'])['steps']
    q = yaml.safe_load(original)
    next(s for s in q['steps'] if s.get('id') == 'boundaries')['in'] = {'track': []}
    flow.write_text(yaml.safe_dump(q))
    empty = ws.run(flow=str(flow), params={'reference_condition': 'Treatment'})
    assert empty['status'] == 'needs_input'
    [error] = empty['errors']
    assert (error['where'], error['got'], error['expected']) == ('steps.boundaries.in.track', 0, {'min': 1, 'max': 1}) and error['hint']
    assert ws.store.read_receipt(empty['run_id'])['errors'] == empty['errors'] and ws.store.read_receipt(empty['run_id'])['steps'] == []


def test_a_reference_set_from_another_run_stops_the_run_and_an_explicit_accept_lets_it_through(project):
    ws, flow, assets, _ = project
    summary_flow(flow, assets)
    treatment = ws.run(query='boundary-call', params={'samples': ['T1']})
    provided = {'reference_set': [treatment['outputs'][0]['object_id']]}
    stopped = ws.run(flow=str(flow), params={'conditions': ['Treatment']}, provide=provided)
    assert stopped['status'] == 'stopped', stopped
    corrected = ws.run(flow=str(flow), params={'conditions': ['Treatment']})        # without the given set the check passes
    assert corrected['status'] == 'completed' and next(c for c in corrected['checks'] if c['check'] == 'refset_provenance')['result'] == 'pass'
    accepted = ws.run(flow=flow, params={'conditions': ['Treatment']}, provide=provided, accept=['refset_provenance'])
    assert accepted['status'] == 'completed' and accepted['outputs'][0]['label']['checks'] == 'some_accepted', accepted
    receipt = ws.store.read_receipt(accepted['run_id'])
    assert len({c['key'] for c in receipt['checks']}) == len(receipt['checks'])
    assert ws.detail(run_id=accepted['run_id'], check='refset_provenance', page_size=1)['items'][0]['result'] == 'mismatch'


def test_a_run_given_no_wait_reports_running_and_finishes_with_its_facts_recorded(project):
    ws, flow, _, _ = project
    q = yaml.safe_load((FIXTURES / 'queries/boundary-call/query.yaml').read_text())
    q['name'] = 'learned-boundary'
    flow.write_text(yaml.safe_dump(q))
    result = ws.run(flow=str(flow), params={'samples': ['T1', 'T2']}, wait=0)
    assert result['status'] == 'running'
    for _ in range(20):
        result = ws.detail(run_id=result['run_id'], wait=30)
        if result['status'] != 'running':
            break
    assert result['status'] == 'completed', result
    binned_types = set()
    for step in ws.store.read_receipt(result['run_id'])['steps']:
        for oid in step['outputs']:
            identity = ws.store.get(oid)
            if identity['type'] in {'insulation_track', 'boundary_set'}:
                assert identity['facts']['binning']['value']['digest']
                binned_types.add(identity['type'])
            if identity['type'] == 'insulation_track':
                assert [Path(item['path']).name for item in identity['content']['files']] == ['insulation.parquet']
    assert binned_types == {'insulation_track', 'boundary_set'}


def test_a_literal_in_a_script_is_warned_through_reuse_without_changing_the_plan(project, tmp_path, monkeypatch):
    from hicagent.compiler import compile_query
    ws, flow, assets, _ = project
    script = delivery_flow(flow)
    script.write_text(script.read_text() + "\nnames = ['C1', 'Control']\n")
    q = yaml.safe_load(flow.read_text())
    lib = ws.library()
    plan = compile_query(lib, ws.dataset, ws.store, q, base=flow.parent)
    with monkeypatch.context() as patch:
        patch.setattr('hicagent.literal_hint.literal_warnings', lambda *args: [])
        baseline = compile_query(lib, ws.dataset, ws.store, q, base=flow.parent)
    assert plan.pop('literal_warnings')
    baseline.pop('literal_warnings')
    assert plan == baseline                                                              # the warning changes no key and no step
    for args in ({'flow': str(flow), 'plan_only': True}, {'flow': str(flow)}, {'flow': str(flow)}):
        result = ws.run(**args)
        assert result['status'] == 'completed', result
        assert [w['count'] for w in result['literal_warnings']] == [2]
        full = ws.store.read_receipt(result['run_id'])
        assert {r['literal'] for r in full['literal_warnings']} == {'C1', 'Control'} and full['literal_warnings_summary'] == result['literal_warnings']
        assert json.loads(Path(result['literal_warnings_detail']['path']).read_text()) == full['literal_warnings']
    assert result['how']['steps']['reused'] == result['how']['steps']['total'] == 1
    assert not (ws.local / 'queries/learned-delivery').exists()


def test_frozen_flows_redo_the_numeric_result_of_each_script_revision(project, tmp_path, monkeypatch):
    ws, flow, assets, registry = project
    receipts = []
    for value in (1, 2):
        delivery_flow(flow, value=value)
        result = ws.run(flow=flow)
        assert result['status'] == 'completed', result
        measurement = Path(result['delivery_folder']) / 'analysis/measurement.json'
        assert json.loads(measurement.read_text()) == {'value': value}
        receipts.append(ws.store.read_receipt(result['run_id']))
    assert receipts[0]['steps'][0]['reuse_key'] != receipts[1]['steps'][0]['reuse_key']

    flow.unlink()
    (flow.parent / 'deliver.py').unlink()
    reopened = open_workspace('toy', root=ws.store.root, assets_dir=assets, registry_dir=registry)
    for value, receipt in enumerate(receipts, 1):
        destination = tmp_path / f'redo-{value}'
        destination.mkdir()
        monkeypatch.chdir(destination)
        redo = reopened.run(flow=receipt['call']['flow'])
        assert redo['status'] == 'completed', redo
        assert redo['how']['steps']['reused'] == redo['how']['steps']['total'] == 1
        measurement = destination / redo['delivery_folder'] / 'analysis/measurement.json'
        assert json.loads(measurement.read_text()) == {'value': value}


def test_a_flow_delivers_each_request_to_its_own_folder_with_the_parameters_it_ran_with(project, tmp_path, monkeypatch):
    ws, flow, _, _ = project
    (flow.parent / 'stage.py').write_text('''import json
from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    dest = ctx.staging / 'result/overview'
    dest.mkdir(parents=True)
    path = dest / 'grouping.json'
    path.write_text(json.dumps(params['groups']))
    (dest / 'conclusions.json').write_text(json.dumps({params['conclusion_id']: {'conditions': params['groups'], 'provenance': {'run_id': 'stale'}}}))
    return StepOutput(files={'groups': path}, facts={'groups': {}}, stats={})
''')
    flow.write_text(yaml.safe_dump({
        'format': 1, 'kind': 'query', 'name': 'reusable-delivery', 'question': 'Deliver current groups',
        'parameters': {'samples': {'type': 'list[sample]'}, 'groups': {'type': 'mapping'}, 'conclusion_id': {'type': 'string'}},
        'inputs': {'matrix': {'type': 'matrix', 'select': {'samples': '$samples', 'bin_size': 50000}}},
        'steps': [{'id': 'deliver', 'script': 'stage.py', 'in': {'matrix': 'matrix'}, 'inputs': {'matrix': 'matrix'}, 'outputs': {'groups': 'grouping_record'},
                   'parameters': {'groups': {'type': 'mapping'}, 'conclusion_id': {'type': 'string'}},
                   'params': {'groups': '$groups', 'conclusion_id': '$conclusion_id'}}],
        'outputs': {'delivery': {'type': 'grouping_record', 'from': 'deliver'}}}))
    work = tmp_path / 'delivery'
    work.mkdir()
    monkeypatch.chdir(work)

    def verify(receipt, cid, groups):
        assert receipt['status'] == 'completed', receipt
        dest = work / receipt['delivery_folder'] / 'overview'
        answer = json.loads((dest / 'conclusions.json').read_text())
        assert set(answer) == {cid} and answer[cid]['conditions'] == groups and answer[cid]['provenance'] == {'run_id': 'stale'}   # never rewritten
        provenance = json.loads((work / receipt['delivery_folder'] / 'provenance.json').read_text())
        assert provenance['run_id'] == receipt['run_id'] and provenance['actual_parameters']['deliver']['parameters']['groups'] == groups
        assert not (dest / 'provenance.json').exists() and json.loads((dest / 'index.json').read_text())['parameters']['groups'] == groups
        assert all(sha256_file(dest / f['file']) == f['sha256'] for f in json.loads((dest / 'index.json').read_text())['files'])
    asked = lambda samples, name: dict(params={'samples': samples, 'groups': {name: samples}, 'conclusion_id': name.lower()})   # noqa: E731
    first = ws.run(flow=str(flow), **asked(['C1'], 'Original'))
    verify(first, 'original', {'Original': ['C1']})
    changed = ws.run(flow=flow, **asked(['T1'], 'Timepoint'))
    verify(changed, 'timepoint', {'Timepoint': ['T1']})
    again = ws.run(flow=flow, **asked(['T1'], 'Timepoint'))
    verify(again, 'timepoint', {'Timepoint': ['T1']})
    assert again['how']['steps']['reused'] == again['how']['steps']['total'] and again['run_id'] != changed['run_id']
    assert [r['delivery_folder'] for r in (first, changed, again)] == ['result/reusable-delivery', 'result/reusable-delivery-2', 'result/reusable-delivery-2']


@pytest.mark.parametrize('per_sample', [True])
def test_a_flow_with_several_typed_outputs_reuses_every_object_in_the_next_session(project, per_sample):
    ws, flow, assets, registry = project
    script = flow.parent / 'multi.py'
    script.write_text('''from hicagent.schema import StepOutput
import json
import pandas as pd

def run(ctx, inputs, params):
    if 'metrics' in inputs:
        frame = pd.concat([pd.read_parquet(obj.path) for obj in inputs['metrics']])
        path = ctx.staging / 'overview.parquet'
        frame.to_parquet(path)
        return StepOutput(files={'overview': path}, facts={'overview': {}}, stats={})
    metric = ctx.staging / 'metrics.parquet'
    pd.DataFrame({'value': [len(inputs['source'])]}).to_parquet(metric)
    grouping = ctx.staging / 'groups.json'
    grouping.write_text(json.dumps({'groups': {'Control': ['C1', 'C2']}}))
    return StepOutput(files={'metrics': metric, 'grouping': grouping}, facts={'metrics': {}, 'grouping': {}}, stats={})
''')
    q = {'format': 1, 'kind': 'query', 'name': 'learned-multi', 'question': 'Multiple typed outputs', 'parameters': {},
         'inputs': {'matrices': {'type': 'matrix', 'select': {'samples': ['C1', 'C2'], 'bin_size': 50000}}},
         'steps': [{'id': 'report', 'script': 'multi.py', 'in': {'source': 'matrices'}, 'inputs': {'source': 'matrix'},
                    'outputs': {'metrics': 'metric_table', 'grouping': 'grouping_record'}},
                   {'id': 'consume', 'script': 'multi.py', 'in': {'metrics': 'report.metrics'},
                    'inputs': {'metrics': {'type': 'metric_table', 'count': 1}}, 'outputs': {'overview': 'overview_table'}}],
         'outputs': {'metrics': {'type': 'metric_table', 'from': 'report.metrics'}, 'groups': {'type': 'grouping_record', 'from': 'report.grouping'},
                     'overview': {'type': 'overview_table', 'from': 'consume.overview'}}}
    if per_sample:
        q['steps'][0]['for_each'], q['steps'][1]['for_each'] = 'matrices', 'report.metrics'
    flow.write_text(yaml.safe_dump(q, sort_keys=False))
    result = ws.run(flow=str(flow))
    assert result['status'] == 'completed', result

    def objects(run):
        return {row['name']: [row['object_id']] if 'object_id' in row else [i['object_id'] for i in json.loads(Path(row['manifest']).read_text())]
                for row in run['outputs'] if row['name'] in q['outputs']}
    outputs = objects(result)
    for name, kind in [('metrics', 'metric_table'), ('groups', 'grouping_record'), ('overview', 'overview_table')]:
        assert len(outputs[name]) == (2 if per_sample else 1) and all(ws.store.get(oid)['type'] == kind for oid in outputs[name])
    assert {oid for job in ws.store.read_receipt(result['run_id'])['steps'] if job['id'] == 'consume' for oid in job['inputs']['metrics']} == set(outputs['metrics'])
    second = open_workspace('toy', root=ws.store.root, assets_dir=assets, registry_dir=registry)
    plan = second.run(flow=flow, plan_only=True)
    assert plan['status'] == 'completed' and plan['how']['steps']['reused'] == plan['how']['steps']['total']
    again = second.run(flow=flow)
    assert again['status'] == 'completed' and again['how']['steps']['reused'] == again['how']['steps']['total'] and objects(again) == outputs


def test_an_externally_registered_file_reuses_across_callers_and_a_script_path_parameter_is_refused(project, tmp_path, monkeypatch):
    ws, flow, assets, registry = project
    callers = [tmp_path / name for name in ('caller-one', 'caller-two')]
    for caller in callers:
        caller.mkdir()
        (caller / 'peaks.bed').write_text('chr1\t10\t20\nchr1\t40\t50\n')
    path = callers[0] / 'peaks.bed'
    raw = yaml.safe_load((registry / 'toy.yaml').read_text())
    raw['external_sets'] = {'peaks': {'adapter': 'peak_bed', 'options': {'header': False},
                                      'file': {'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size, 'mtime_ns': path.stat().st_mtime_ns},
                                      'declare': {'assembly': 'synth1', 'coordinate_system': '0-based half-open', 'condition': 'Control', 'cell': 'toy',
                                                  'source': 'same annotation', 'role': 'fixed peaks'}}}
    (registry / 'toy.yaml').write_text(yaml.safe_dump(raw))
    ws = open_workspace('toy', root=ws.store.root, assets_dir=assets, registry_dir=registry)
    catalog = ws.describe('external_sets')['external_sets']
    assert catalog[0]['select'] == {'external_sets': ['peaks']} and 'external_sets=' in ws.describe('authoring')['help']
    (flow.parent / 'external.py').write_text('''from hicagent.schema import StepOutput
import pandas as pd
import json
def run(ctx, inputs, params):
    table = pd.read_parquet(inputs['peaks'][0].path)
    dest = ctx.staging / 'result/peaks'
    dest.mkdir(parents=True)
    path = dest / 'measurement.json'
    path.write_text(json.dumps({'n_peaks': len(table), 'total_bp': int((table.end-table.start).sum())}))
    return StepOutput(files={'result': path}, facts={'result': {}}, stats={})
''')
    query = {'format': 1, 'kind': 'query', 'name': 'external-demo', 'question': 'external inputs',
             'parameters': {'local_path': {'type': 'string', 'default': str(path)}},
             'inputs': {'peaks': {'type': 'peak_set', 'select': catalog[0]['select']}},
             'steps': [{'id': 'analysis', 'script': 'external.py', 'in': {'peaks': 'peaks'}, 'inputs': {'peaks': 'peak_set'},
                        'outputs': {'result': 'grouping_record'}}],
             'outputs': {'result': {'type': 'grouping_record', 'from': 'analysis'}}}
    flow.write_text(yaml.safe_dump(query))
    monkeypatch.chdir(callers[0])
    first = ws.run(flow=str(flow))
    assert first['status'] == 'completed', first
    monkeypatch.chdir(callers[1])                                                          # the same file under another caller's path
    raw['external_sets']['peaks']['file'].update(path=str(callers[1] / 'peaks.bed'), mtime_ns=(callers[1] / 'peaks.bed').stat().st_mtime_ns)
    (registry / 'toy.yaml').write_text(yaml.safe_dump(raw))
    ws = open_workspace('toy', root=ws.store.root, assets_dir=assets, registry_dir=registry)
    second = ws.run(flow=flow)
    assert second['status'] == 'completed' and second['how']['steps']['reused'] == second['how']['steps']['total'] == 1 and second['reuse_warnings'] == []
    assert ws.store.read_receipt(second['run_id'])['steps'][0]['reuse_key'] == ws.store.read_receipt(first['run_id'])['steps'][0]['reuse_key']
    assert json.loads((callers[1] / second['delivery_folder'] / 'peaks/measurement.json').read_text()) == {'n_peaks': 2, 'total_bp': 20}
    query['steps'][0]['params'] = {'path': '$local_path'}             # a file named by a script parameter: refused there
    query['parameters']['local_path']['default'] = str(callers[1] / 'peaks.bed')
    flow.write_text(yaml.safe_dump(query))
    refused = ws.run(flow=str(flow), plan_only=True)
    assert refused['status'] == 'needs_input'
    assert [e['where'] for e in refused['errors']] == ['params.local_path']   # the caller's parameter that carries it


def test_detail_sums_a_for_each_step_into_one_row_and_pages_its_jobs_and_values(project):
    ws, flow, assets, _ = project
    summary_flow(flow, assets)
    first = ws.run(flow=str(flow), params={'conditions': ['Treatment']})
    second = ws.run(flow=flow, params={'conditions': ['Treatment']})
    receipt = ws.store.read_receipt(second['run_id'])
    summary = ws.detail(run_id=second['run_id'])
    assert len(summary['steps']) == len(receipt['expanded']) < len(receipt['steps'])
    assert sum(s['jobs'] for s in summary['steps']) == second['how']['steps']['total'] and all(s['jobs'] == s['reused'] for s in summary['steps'])
    page = ws.detail(run_id=second['run_id'], section='jobs', page=1, page_size=2)
    assert page['total'] == len(receipt['steps']) and page['items'] == receipt['steps'][2:4]
    values = ws.detail(run_id=second['run_id'], section='values', page_size=1)
    assert values['total'] == len(receipt['values']) and values['items'] == receipt['values'][:1]
    # an unknown section is refused naming the run's sections (B8: section="parameters" was a bare KeyError)
    with pytest.raises(ValueError) as unknown:
        ws.detail(run_id=second['run_id'], section='parameters')
    assert all(name in str(unknown.value) for name in ('jobs', 'values', 'checks', 'cards', 'table')) and 'plan_id' in str(unknown.value)
