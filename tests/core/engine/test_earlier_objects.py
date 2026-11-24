"""An earlier run's objects as inputs of a later request in the same workspace (D77, earlier_objects.py): named by id,
content hash or run and output, in provide or as an external set name, or in place of a step's output; checked for
existence, type and content; recorded with their run; reused by content; and a recomputation from the same sources with
other settings is named with the settings that differ.

One workspace for the module: the boundary flow run once, and once more with another window."""
import shutil

import pandas as pd
import pytest
import yaml

from hicagent import open_workspace
from hicagent.earlier_objects import _compare, resolve, resolve_call
from hicagent.mcp_server import earlier_lines
from tests.core.engine.conftest import FIXTURES
from tests.helpers.engine import toy_registry

# The assertions share two completed runs in one workspace.
pytestmark = pytest.mark.xdist_group('earlier-objects')

SCRIPT = {'script': 'summary.py',
          'inputs': {'reference_set': {'type': 'boundary_set', 'count': {'min': 1, 'max': 1}}},
          'outputs': {'summary': {'type': 'feature_summary_table'}},
          'method': {'does': 'Count boundaries in a summary table.', 'reference': {'source': 'test fixture'},
                     'limits': 'Engine contract fixture only.'}}


@pytest.fixture(scope='module')
def earlier(tmp_path_factory, mini_assets_master):
    """(workspace, boundary flow, first run, run with twice the window, folder, assets, registry)."""
    root = tmp_path_factory.mktemp('earlier')
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv('HICAGENT_MAX_PROCS', '2')
        patch.setenv('HICAGENT_SCRATCH', str(root / 'scratch'))
        patch.setenv('TMPDIR', str(root))
        patch.chdir(root)
        registry = toy_registry(root, lambda raw: raw['defaults'].update(reference_samples=['C1']))
        assets = root / 'assets'
        shutil.copytree(mini_assets_master, assets)
        flow = yaml.safe_load((assets / 'sets/lab/queries/reference-boundaries/query.yaml').read_text())
        flow['name'] = 'learned-boundary'
        flow['steps'] = [{'include': 'pooled-reference', 'as': 'reference', 'bind': {'matrices': 'matrices'}},
                         {'id': 'insulation', 'operator': 'insulation', 'in': {'matrix': 'reference.matrix'},
                          'params': {'window': '$window', 'chroms': '$chroms'}},
                         {'id': 'boundaries', 'operator': 'call_boundaries', 'in': {'track': 'insulation'},
                          'params': {'window': '$window', 'threshold': '$threshold'}}]
        flow['outputs'] = {'boundaries': {'type': 'boundary_set', 'from': 'boundaries'},
                           'insulation': {'type': 'insulation_track', 'from': 'insulation'}}
        path = root / 'flow.yaml'
        path.write_text(yaml.safe_dump(flow))
        shutil.copyfile(FIXTURES / 'queries/boundary-summary/summary.py', root / 'summary.py')
        ws = open_workspace('toy', root=root / 'workspace', assets_dir=assets, registry_dir=registry)
        first = ws.run(flow=str(path))
        assert first['status'] == 'completed', first.get('errors')
        window = next(p['value'] for p in first['how']['params'] if p['name'] == 'window')
        other = ws.run(flow=str(path), params={'window': window * 2})
        assert other['status'] == 'completed', other.get('errors')
        yield ws, path, first, other, root, assets, registry


def output(run, name):
    return next(o['object_id'] for o in run['outputs'] if o['name'] == name)


def consumer(root, select=False):
    """A flow counting the boundaries of its one input `bounds`: given by provide, or chosen by the external set names
    in parameter `sets`."""
    bounds = {'type': 'boundary_set', 'count': {'min': 1, 'max': 1}}
    flow = {'format': 1, 'kind': 'query', 'name': 'count-earlier', 'question': 'How many boundaries did it call?',
            'parameters': {'sets': {'type': 'list[string]', 'default': []}} if select else {},
            'inputs': {'bounds': {**bounds, 'select': {'external_sets': '$sets'}} if select else bounds},
            'steps': [{'id': 'report', **SCRIPT, 'in': {'reference_set': 'bounds'}}],
            'outputs': {'summary': {'type': 'feature_summary_table', 'from': 'report.summary'}}}
    path = root / ('select.yaml' if select else 'consumer.yaml')
    path.write_text(yaml.safe_dump(flow))
    return str(path)


def job(ws, run, step='report'):
    [row] = [j for j in ws.store.read_receipt(run['run_id'])['steps'] if j['id'] == step]
    return row


def test_an_earlier_runs_boundaries_are_named_by_id_hash_or_run_and_output_and_recorded_with_their_run(earlier):
    """One reference form names the object three ways; the receipt records its hash, run and that run's plan identity;
    the counting step reads it as it is (nothing recomputed) and, the content being the same, is reused across names."""
    ws, _, first, _, root, _, _ = earlier
    oid = output(first, 'boundaries')
    identity = ws.store.get(oid)
    rows = len(pd.read_parquet(ws.store.resolve(oid).path))
    path = consumer(root)
    by_id = ws.run(flow=path, provide={'bounds': {'object': oid}})
    assert by_id['status'] == 'completed', by_id.get('errors')
    [record] = by_id['earlier_objects']
    assert (record['object'], record['hash'], record['run']) == (oid, identity['content']['hash'], first['run_id'])
    assert record['plan_identity'] == ws.store.read_receipt(first['run_id'])['plan_identity']
    assert record['inputs'] == ['bounds'] and record['rows'] == rows
    for ref in ({'hash': identity['content']['hash'][:24]}, {'run': first['run_id'], 'output': 'boundaries', 'type': 'boundary_set'},
                {'run': first['run_id'], 'object': oid}):
        found, error = resolve(ws.store, ref, 'provide.bounds')
        assert error is None and {k: found[k] for k in ('object', 'hash', 'run', 'plan_identity')} == \
            {k: record[k] for k in ('object', 'hash', 'run', 'plan_identity')}
    assert job(ws, by_id)['inputs']['reference_set'] == [oid]
    assert {j['id'] for j in ws.store.read_receipt(by_id['run_id'])['steps']} == {'report'}
    assert pd.read_parquet(ws.store.resolve(job(ws, by_id)['outputs'][0]).path)['value'].tolist() == [rows]
    by_hash = ws.run(flow=path, provide={'bounds': {'hash': identity['content']['hash']}})
    assert job(ws, by_hash).get('reused_from') == by_id['run_id']


def test_a_set_name_stands_for_an_earlier_object_in_that_call_only(earlier):
    """external_sets={name: reference}: selected where the set name goes and read as that object, named among the
    run's position sources with its run; the name is not added to the dataset's sets, so a later call needs it again."""
    ws, _, first, _, root, _, _ = earlier
    oid = output(first, 'boundaries')
    path = consumer(root, select=True)
    run = ws.run(flow=path, params={'sets': ['earlier_bounds']}, external_sets={'earlier_bounds': {'object': oid}})
    assert run['status'] == 'completed', run.get('errors')
    [record] = run['earlier_objects']
    assert (record['name'], record['inputs'], record['run']) == ('earlier_bounds', ['bounds'], first['run_id'])
    assert job(ws, run)['inputs']['reference_set'] == [oid]
    source = next(r for r in ws.store.read_receipt(run['run_id'])['position_sources'] if r.get('set') == 'earlier_bounds')
    assert (source['earlier_run'], source['object']) == (first['run_id'], oid)
    overlay = ws.store.root / 'external_sets.json'
    assert 'earlier_bounds' not in ws.dataset.external_sets
    assert not overlay.exists() or 'earlier_bounds' not in overlay.read_text()
    assert ws.run(flow=path, params={'sets': ['earlier_bounds']}, plan_only=True)['status'] == 'needs_input'
    # a registered set keeps its name: an earlier object cannot take it for one call
    *_, errors = resolve_call(ws.store, None, {'bounds_set': {'object': oid}}, registered={'bounds_set': {}})
    assert [e['what'] for e in errors] == ['a set of that name is registered']


def test_an_earlier_object_replaces_a_steps_output_and_the_steps_only_it_needed_do_not_run(earlier):
    """provide={step id: reference}: the flow's own boundary call is replaced by the earlier object, typed as that
    step's output, so neither the call nor the insulation and pooled map it read runs; another type is refused."""
    ws, flow, first, _, root, _, _ = earlier
    oid = output(first, 'boundaries')
    q = yaml.safe_load(flow.read_text())
    q['steps'].append({'id': 'report', **SCRIPT, 'in': {'reference_set': 'boundaries'}})
    q['outputs'] = {'summary': {'type': 'feature_summary_table', 'from': 'report.summary'}}
    path = root / 'replaced.yaml'
    path.write_text(yaml.safe_dump(q))
    run = ws.run(flow=str(path), provide={'boundaries': {'object': oid}})
    assert run['status'] == 'completed', run.get('errors')
    assert {j['id'] for j in ws.store.read_receipt(run['run_id'])['steps']} == {'report'}
    assert job(ws, run)['inputs']['reference_set'] == [oid]
    assert run['earlier_objects'][0]['inputs'] == ['given:boundaries']
    wrong = ws.run(flow=str(path), provide={'boundaries': {'object': output(first, 'insulation')}}, plan_only=True)
    assert wrong['status'] == 'needs_input' and any(e.get('what') == 'wrong object type' for e in wrong['errors'])
    unknown = ws.run(flow=str(path), provide={'no_such_step': {'object': oid}}, plan_only=True)
    assert unknown['status'] == 'needs_input' and any(e['where'] == 'provide.no_such_step' for e in unknown['errors'])


def test_a_recomputation_from_the_same_sources_with_other_settings_names_the_settings_that_differ(earlier):
    """The same matrices with another window: the boundaries are named beside the earlier run's (not also the insulation
    track they were called on), with the window of each, both row counts and the positions they share. A rerun of
    the first settings, everything reused, still names the run that used the other window: reuse does not hide it."""
    ws, flow, first, other, _, _, _ = earlier
    window = next(p['value'] for p in first['how']['params'] if p['name'] == 'window')
    rows = other['earlier_differences']
    mine, theirs = output(other, 'boundaries'), output(first, 'boundaries')
    assert {r['object'] for r in rows} == {mine}
    [row] = rows
    assert (row['earlier']['object'], row['earlier']['run']) == (theirs, first['run_id'])
    [param] = [p for p in row['params'] if p['param'] == 'window']
    assert [v['value'] for v in param['earlier']] == [window] and [v['value'] for v in param['now']] == [window * 2]
    frames = [pd.read_parquet(ws.store.resolve(i).path) for i in (mine, theirs)]
    assert (row['rows'], row['earlier']['rows']) == tuple(map(len, frames))
    positions = [set(map(tuple, f[['chrom', 'start', 'end']].astype(str).values)) for f in frames]
    assert row['identical_positions'] == len(positions[0] & positions[1])
    again = ws.run(flow=str(flow))
    assert again['how']['steps']['reused'] == again['how']['steps']['total']
    [back] = again['earlier_differences']
    assert (back['object'], back['earlier']['object'], back['earlier']['run']) == (theirs, mine, other['run_id'])
    [param] = [p for p in back['params'] if p['param'] == 'window']
    assert [v['value'] for v in param['earlier']] == [window * 2] and [v['value'] for v in param['now']] == [window]
    [line] = earlier_lines(again)          # the reply's line
    assert line.startswith('Made from the same sources as an earlier run, with other settings') and other['run_id'] in line
    assert f"window {window * 2} (" in line and f"{back['identical_positions']} identical positions" in line
    assert f'{{"object": "{mine}"}}' in line


def test_a_reference_the_workspace_cannot_satisfy_is_refused_before_anything_runs(earlier):
    """Unknown id (through a run: a plan-time error, nothing run), another type, several matches, an object of another
    run, a fresh workspace (an evaluation's) and changed content."""
    ws, _, first, other, root, assets, registry = earlier
    oid = output(first, 'boundaries')
    out = ws.run(flow=consumer(root), provide={'bounds': {'object': 'bnd-000000000000'}})
    assert out['status'] == 'needs_input' and not ws.store.read_receipt(out['run_id'])['steps']
    assert [e['what'] for e in out['errors'] if e['where'] == 'provide.bounds'] == ['no such object in this workspace']

    def refused(ref, what, store=ws.store):
        found, error = resolve(store, ref, 'provide.bounds')
        assert found is None and error['what'] == what, error
        return error

    refused({'object': oid, 'type': 'loop_set'}, 'wrong object type')
    assert 'boundaries' in refused({'run': first['run_id'], 'output': 'nothing-of-that-name'},
                                   'the run made no object of that output name')['run_outputs']
    assert refused({'run': other['run_id'], 'object': oid}, 'the object is not that output of that run')['its_run'] == first['run_id']
    assert refused({'object': oid, 'hash': 'sha256:' + '0' * 12}, 'the content hash does not match')['its_hash'] == \
        ws.store.get(oid)['content']['hash']
    refused({'hash': 'sha256:0'}, 'a content hash needs at least 12 hex characters')
    refused({'object': ['bnd-000000000000']}, 'not a reference to an earlier object')
    refused({'run': first['run_id']}, 'a run needs the output it made')
    twins = {oid: ws.store.get(oid), 'bnd-twin': ws.store.get(oid)}   # two objects of one content (a step's bundle)
    error = resolve(ws.store, {'hash': ws.store.get(oid)['content']['hash']}, 'provide.bounds', twins)[1]
    assert error['what'] == 'the reference names several objects' and error['n_candidates'] == 2
    fresh = open_workspace('toy', root=root / 'fresh', assets_dir=assets, registry_dir=registry)
    refused({'object': oid}, 'no such object in this workspace', fresh.store)
    track = output(other, 'insulation')            # changed here: nothing later reads it
    data = ws.store.resolve(track).path
    data.chmod(0o644)
    data.write_bytes(data.read_bytes() + b'\0')
    refused({'object': track}, "the earlier object's content changed")


def test_a_value_only_a_step_one_side_ran_holds_is_named_as_that_step_not_as_a_parameter_of_the_shared_steps():
    # recorded dogfood case (nora-degron N10 vs N6): N6 rebalanced the pooled map before insulation, N10 did not
    earlier = {'m': ('merge_replicates', {'rebalance': False}), 'r': ('rebalance_matrix', {'mad_max': 3, 'chroms': []}),
               'i': ('insulation', {'chroms': ['chr18'], 'window': 200000})}
    now = {'m': ('merge_replicates', {'rebalance': True, 'mad_max': 5}), 'i': ('insulation', {'chroms': ['chr18'], 'window': 200000})}
    params, only_earlier, only_now = _compare(now, earlier)
    assert [p['param'] for p in params] == ['mad_max', 'rebalance']  # chroms agrees on the steps both ran
    assert params[0]['earlier'] == [{'value': 3, 'operators': ['rebalance_matrix']}]
    assert (only_earlier, only_now) == (['rebalance_matrix'], [])
    # the same value on another step is no difference (N6 balanced in rebalance_matrix, N10 in merge_replicates)
    params, *_ = _compare({'m': ('merge_replicates', {'tol': 1e-05})}, {'m': ('merge_replicates', {}), 'r': ('rebalance_matrix', {'tol': 1e-05})})
    assert params == []
    # with nothing else different, a parameter one side set on a step both ran is what differs
    params, *_ = _compare({'i': ('insulation', {'window': 200000, 'ignore_diags': 2})}, {'i': ('insulation', {'window': 200000})})
    assert params == [{'param': 'ignore_diags', 'earlier': [], 'now': [{'value': 2, 'operators': ['insulation']}]}]
    # a one-value list is that value (insulation takes a list of windows, call_boundaries one)
    assert _compare({'i': ('insulation', {'window': 200000})}, {'i': ('insulation', {'window': [200000.0]})})[0] == []
    assert _compare(earlier, earlier) == ([], [], [])
