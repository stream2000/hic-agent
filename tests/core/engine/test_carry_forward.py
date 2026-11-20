"""C-FIND-5: a later request carries forward what the user confirmed and drops what the plan generated or the library
retired. `like="previous"` (or a run id) replays the caller's own choices with this call's changes on top, the next stage
takes the grouping already confirmed, and the history lists ways of doing without conclusions."""
import json
import shutil
from types import SimpleNamespace

import pytest
import yaml

from hicagent.api import Workspace
from tests.core.engine.conftest import summary_flow
from tests.helpers.engine import toy_workspace


MARKER = 'REVIEW-CONCLUSION-TEXT'


@pytest.mark.parametrize('source', ['run_id'])
def test_like_replays_the_callers_choices_and_discards_plan_generated_and_retired_parameters(tmp_path, source):
    ws = toy_workspace(tmp_path)
    first = ws.run('structure-change-recovery', params={
        'conditions': ['Treatment'], 'label_check': [], 'recovery_condition': 'Treatment', 'measures': ['compartment_strength']},
        plan_only=True)
    assert first['status'] == 'completed', first['errors']
    receipt = ws.store.read_receipt(first['run_id'])
    params = receipt['how']['params']
    seeds = next(p for p in params if p['name'] == 'compartment_depth_seeds')
    seeds.update(value=[0, 1, 2], **{'from': 'depth_rule'})  # the source in the failing historical receipts
    params += [{'name': 'compartment_same_depth', 'value': ['enabled'], 'from': 'caller'},
               {'name': 'old_parameter', 'value': True, 'from': 'caller'}]
    ws.store.write_receipt(receipt)
    history = tmp_path / 'previous.jsonl'
    history.write_text(json.dumps({'run_id': first['run_id'], 'query': 'structure-change-recovery', 'flow': False,
                                   'params': params}) + '\n')
    if source == 'previous':
        ws.previous = history
    replay = ws.run(query='structure-change-recovery', like=first['run_id'] if source == 'run_id' else 'previous',
                    params={'chroms': ['chrA']}, plan_only=True)
    assert replay['status'] == 'completed', replay['errors']
    actual = {p['name']: p for p in replay['how']['params']}
    assert actual['conditions']['value'] == ['Treatment'] and actual['label_check']['value'] == []
    assert actual['chroms']['value'] == ['chrA'] and actual['chroms']['from'] == 'caller'
    assert actual['compartment_depth_seeds']['from'] == 'depth_rule'   # recomputed by the plan, not replayed
    dropped = {p['name'] for p in replay['replay']['not_replayed']}
    assert {'compartment_depth_seeds', 'compartment_same_depth', 'old_parameter'} <= dropped


def test_like_previous_replays_the_base_with_the_overrides_and_reports_what_was_reused(project, tmp_path):
    ws, flow, assets, _ = project
    summary_flow(flow, assets)
    first = ws.run(query='boundary-call', params={'samples': ['C1'], 'window': 250000, 'threshold': 0.3})
    assert first['status'] == 'completed', first
    previous = tmp_path / 'previous-history.jsonl'
    shutil.copyfile(ws.store.root / 'history.jsonl', previous)
    ws.previous = previous
    # same base, same override: the same compiled plan, and the same one the written-out call gives
    plans = [ws.run(query='boundary-call', like='previous', params={'threshold': 0.5}, plan_only=True) for _ in range(2)]
    identities = {ws.store.read_receipt(p['run_id'])['plan_identity'] for p in plans}
    spelled = ws.run(query='boundary-call', params={'samples': ['C1'], 'window': 250000, 'threshold': 0.5}, plan_only=True)
    assert len(identities) == 1 and ws.store.read_receipt(spelled['run_id'])['plan_identity'] in identities
    second = ws.run(query='boundary-call', like='previous', params={'threshold': 0.5})
    assert second['status'] == 'completed', second
    sources = {r['name']: r['from'] for r in second['how']['params']}
    assert sources['samples'] == sources['window'] == 'previous run ' + first['run_id'] and sources['threshold'] == 'caller'
    p = second['previous_run']
    assert p['run_id'] == first['run_id'] and p['changed'] == [{'name': 'threshold', 'before': 0.3, 'now': 0.5}]
    assert {k['name'] for k in p['kept']} == {'samples', 'window'} and p['dropped'] == []
    assert (p['recomputed'], p['reused']) == (['boundaries'], ['insulation'])
    # a run id replays that run as resolved; neither query nor flow needed
    again = ws.run(like=second['run_id'], plan_only=True)
    assert ws.store.read_receipt(again['run_id'])['plan_identity'] in identities


def test_like_previous_without_a_previous_request_replays_the_workspaces_own_latest_run(project):
    ws, flow, assets, _ = project
    summary_flow(flow, assets)
    with pytest.raises(ValueError):   # nothing ran yet: refused, with the whole call to write instead
        ws.run(query='boundary-call', like='previous', params={'samples': ['C1']})
    first = ws.run(query='boundary-call', params={'samples': ['C1'], 'window': 250000, 'threshold': 0.3})
    assert first['status'] == 'completed', first
    second = ws.run(query='boundary-call', like='previous', params={'threshold': 0.5})
    assert second['status'] == 'completed', second
    assert {p['name']: p['value'] for p in second['how']['params']}['samples'] == ['C1']
    assert second['replay']['run_id'] == first['run_id']
    third = ws.run(like='previous', params={'threshold': 0.7}, plan_only=True)   # no template named: the latest completed
    assert third['replay']['run_id'] == second['run_id']
    with pytest.raises(ValueError) as refused:   # runs of another template only: the refusal names them
        ws.run(query='reference-boundaries', like='previous')
    assert second['run_id'] in str(refused.value)


def test_like_previous_prefers_a_completed_run_then_a_partial_then_any_own_run(project):
    ws, _, _, _ = project

    def rows(*runs):
        for run_id, query, status in runs:
            ws.store.append_history({'run_id': run_id, 'query': query, 'status': status, 'flow': False, 'params': []})

    lib = ws.library()
    rows(('run-1', 'a', 'completed'), ('run-2', 'a', 'stopped'), ('run-3', 'b', 'completed'))
    assert ws._own_run(lib, 'a')['run_id'] == 'run-1'      # the completed one, not the later stopped one
    assert ws._own_run(lib, None)['run_id'] == 'run-3'     # no template named: the latest completed of any
    rows(('run-4', 'c', 'stopped'), ('run-5', 'c', 'partial'), ('run-6', 'c', 'stopped'))
    assert ws._own_run(lib, 'c')['run_id'] == 'run-5'
    rows(('run-7', 'd', 'stopped'), ('run-8', 'd', 'failed'))
    assert ws._own_run(lib, 'd')['run_id'] == 'run-8'      # only runs that did not finish: the latest
    assert ws._own_run(lib, 'e') is None


def test_the_next_stage_without_groups_continues_the_last_confirmed_run(tmp_path):
    def receipt(run_id, status, rows):
        path = tmp_path / 'runs' / run_id
        path.mkdir(parents=True)
        (path / 'receipt.json').write_text(json.dumps({'run_id': run_id, 'status': status, 'how': {'params': rows}}))
    groups = {'Control': ['c1', 'c2'], 'KD': ['k1']}
    receipt('run-20261112-100000-aaaaaa', 'completed', [
        {'name': 'confirmed_groups', 'value': groups, 'from': 'caller'},
        {'name': 'exclude_samples', 'value': ['k2'], 'from': 'caller'},
        {'name': 'proposal', 'value': {'x': 'y'}, 'from': 'caller'},
        {'name': 'max_iters', 'value': 200, 'from': 'query'}])
    receipt('run-20261112-110000-bbbbbb', 'failed', [{'name': 'confirmed_groups', 'value': {'other': ['k1']}, 'from': 'caller'}])
    ws = SimpleNamespace(store=SimpleNamespace(root=tmp_path))
    query = {'parameters': {n: {} for n in ('confirmed_groups', 'exclude_samples', 'proposal', 'max_iters', 'conclusion_conditions')}}
    params, carried = Workspace._carry_confirmed(ws, query, {'conclusion_conditions': {'claim': ['KD']}})
    assert params == {'confirmed_groups': groups, 'exclude_samples': ['k2'], 'conclusion_conditions': {'claim': ['KD']}}
    assert carried == {'names': {'confirmed_groups', 'exclude_samples'}, 'run_id': 'run-20261112-100000-aaaaaa'}
    params, carried = Workspace._carry_confirmed(ws, query, {'confirmed_groups': {'A': ['c1']}})   # a stated grouping wins
    assert params == {'confirmed_groups': {'A': ['c1']}} and not carried['names']


def test_the_history_lists_ways_of_doing_without_conclusions(project):
    ws, _, assets, registry = project
    query = assets / 'sets/lab/queries/reference-boundaries/query.yaml'
    definition = yaml.safe_load(query.read_text())
    definition['parameters']['qc_proposal'] = {'type': 'mapping', 'after_results': True}
    query.write_text(yaml.safe_dump(definition))
    from hicagent import open_workspace
    ws = open_workspace('toy', root=ws.store.root.parent / 'full', assets_dir=assets, registry_dir=registry)
    ws.store.root.mkdir(parents=True, exist_ok=True)
    old = dict(run_id='run-old', started='2026-11-13T09:00:00+00:00', finished='2026-11-13T09:05:00+00:00',
               status='completed', query='reference-boundaries', version='sha256:' + 'a' * 64, flow=False,
               library='/old/assets', library_version='sha256:b',
               params=[{'name': 'qc_proposal', 'value': {'c1': MARKER}, 'from': 'caller'},
                       {'name': 'mad_max', 'value': 3.0, 'from': 'caller'},
                       {'name': 'ignore_diags', 'value': 2, 'from': 'query'}])
    (ws.store.root / 'history.jsonl').write_text(json.dumps(old) + '\n')
    page = ws.find(question='Do the replicates agree?')['page']
    assert 'How the previous request was done' not in page   # own log is not "previous"
    ws.previous = ws.store.root / 'history.jsonl'
    page = ws.find(question='Do the replicates agree?')['page']
    assert 'How the previous request was done' in page
    assert MARKER not in page   # a value read from results never travels with the way of doing
    line = [x for x in page.splitlines() if x.startswith('2026-11-13')][-1]   # the previous request's section
    assert 'reference-boundaries' in line and 'mad_max=3.0 (caller)' in line and 'ignore_diags' not in line
