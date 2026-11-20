"""Explanation and dispatch agree on reuse for confirmed inline scripts."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from hicagent.api import plan_identity
from hicagent.compiler import compile_query
from hicagent.confirmed_sources import ConfirmedSourceError, freeze_sources, source_fingerprints
from hicagent.dataset import Dataset
from hicagent.executor import execute
from hicagent.library import load
from hicagent.workspace.store import Store


@pytest.fixture
def flow(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv('PYTHONPATH', os.pathsep.join(filter(None, (str(tmp_path), os.environ.get('PYTHONPATH')))))
    monkeypatch.setenv('HICAGENT_RUNNER', 'host')
    monkeypatch.setenv('HICAGENT_MAX_PROCS', '1')
    monkeypatch.setenv('HICAGENT_SCRATCH', str(tmp_path / 'scratch'))
    assets = tmp_path / 'assets'
    assets.mkdir()
    (assets / 'assetset.yaml').write_text('name: synthetic\nversion: test\nenvironment: env.yaml\n')
    (assets / 'env.yaml').write_text('name: synthetic\n')
    (assets / 'types').mkdir()
    (assets / 'types/toy.yaml').write_text('prefix: toy\nstorage: text\n')
    registry = {'assembly': 'synthetic', 'samples': {'A': {'replicate': 1, 'files': {}}}}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump(registry))
    helper = tmp_path / '_confirmed_reuse_helper.py'
    helper.write_text('VALUE = "original"\n')
    (tmp_path / 'inline.py').write_text(
        'from hicagent.asset_api import StepOutput\n'
        'from _confirmed_reuse_helper import VALUE\n'
        'def run(ctx, inputs, params):\n'
        '    path = ctx.staging / "out.txt"\n'
        '    path.write_text(VALUE)\n'
        '    return StepOutput(files={"out": path})\n'
    )
    query = {'format': 1, 'kind': 'query', 'name': 'inline-reuse', 'parameters': {}, 'inputs': {},
             'steps': [{'id': 'inline', 'script': 'inline.py', 'in': {}, 'inputs': {},
                        'outputs': {'out': {'type': 'toy'}}}],
             'outputs': {'out': {'type': 'toy', 'from': 'inline'}}}
    source = tmp_path / 'flow.yaml'
    source.write_text(yaml.safe_dump(query))
    store = Store(tmp_path / 'workspace')
    yield SimpleNamespace(source=source, helper=helper, store=store, library=load(assets),
                          dataset=Dataset('toy', tmp_path))


def compile_flow(flow):
    query = yaml.safe_load(flow.source.read_text())
    plan = compile_query(flow.library, flow.dataset, flow.store, query, base=flow.source.parent)
    assert not plan['errors'], plan['errors']
    assert not plan['needs'], plan['needs']
    return plan


def run(flow, plan, *, confirmed):
    if confirmed:
        sources = source_fingerprints({'expanded': plan['steps'], 'steps': []}, flow=flow.source)
        plan, _ = freeze_sources(plan, flow.store.root, flow=flow.source, fingerprints={'sources': sources})
    run_id, _ = flow.store.new_run()
    query = {'name': plan['query']['name'], 'status': 'candidate'}
    receipt = execute(flow.library, flow.store, plan, {'run_id': run_id, 'query': query})
    assert receipt['status'] == 'completed', receipt['errors']
    return receipt


def test_second_explanation_predicts_reuse_after_confirmed_execution(flow):
    first_plan = compile_flow(flow)
    assert first_plan['steps'][0]['reuse']['status'] == 'compute'
    first = run(flow, first_plan, confirmed=True)

    second_plan = compile_flow(flow)
    assert second_plan['steps'][0]['reuse']['status'] == 'reuse'
    assert plan_identity(second_plan) == plan_identity(first_plan)
    second = run(flow, second_plan, confirmed=True)
    assert second['steps'][0]['reused_from'] == first['run_id']

    # The publishing path saves the executable bundle as the query's script.
    frozen_script = first['expanded'][0]['script']
    flow.source.with_name('inline.py').write_bytes(Path(frozen_script).read_bytes())
    flow.helper.unlink()
    saved_plan = compile_flow(flow)
    assert saved_plan['steps'][0]['reuse']['status'] == 'reuse'
    saved = run(flow, saved_plan, confirmed=True)
    assert saved['steps'][0]['reused_from'] == first['run_id']


def test_changed_helper_explanation_does_not_reuse_direct_run(flow):
    direct = run(flow, compile_flow(flow), confirmed=False)
    output = flow.store.resolve(direct['outputs'][0]['object_id']).path
    assert output.read_text() == 'original'

    earlier_plan = compile_flow(flow)
    flow.helper.write_text('VALUE = "updated helper"\n')
    with pytest.raises(ConfirmedSourceError, match='imports differ from the compiled plan'):
        source_fingerprints(earlier_plan, flow=flow.source)

    plan = compile_flow(flow)
    assert plan['steps'][0]['reuse']['status'] == 'compute'
    result = run(flow, plan, confirmed=True)
    assert result['steps'][0]['reused_from'] is None
    output = flow.store.resolve(result['outputs'][0]['object_id']).path
    assert output.read_text() == 'updated helper'
