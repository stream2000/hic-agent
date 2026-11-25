"""An id returned by an earlier call (plan_id, request_id, run_id) names its dataset: run, detail and explain look in the workspace
that holds it, not only in the default dataset (EC-ly1 Q06: compose on the human dataset, run(plan_id) without dataset= was refused
as "No such lifecycle record. Nothing ran", and worked once the agent repeated dataset=). Two holders, or none, are refused with the
datasets checked."""
import inspect
import json
import re
import shutil
import sqlite3
from pathlib import Path

import pytest

from hicagent.lifecycle_lookup import DATABASE, resolve_dataset
from tests.core.engine.test_readings_rule import CHROMS
from tests.helpers.engine import toy_registry

PARAMS = {**CHROMS, 'bin_size': 50000}


def _workspace(root, plans=(), runs=()):
    database = Path(root) / DATABASE
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE records (kind TEXT, key TEXT, payload TEXT)')
        db.execute('CREATE TABLE runs (id TEXT, receipt TEXT)')
        db.executemany('INSERT INTO records VALUES (?, ?, ?)', [('plans', p, '{}') for p in plans])
        db.executemany('INSERT INTO runs VALUES (?, ?)', [(r, '{}') for r in runs])
    return Path(root)


def test_the_resolver_takes_the_dataset_that_holds_the_id_and_refuses_none_or_two_naming_what_it_checked(tmp_path):
    roots = {'human': _workspace(tmp_path / 'human', plans=['plan-a', 'plan-both'], runs=['run-1']),
             'mouse': _workspace(tmp_path / 'mouse', plans=['plan-both'])}
    assert resolve_dataset('mouse', roots, plan_id='plan-a') == 'human'             # the default dataset does not hold it
    assert resolve_dataset('mouse', roots, plan_id='plan-both') == 'mouse'          # it holds it: the caller's dataset stays
    assert resolve_dataset('mouse', roots, run_id='run-1') == 'human'
    assert resolve_dataset('mouse', roots) == 'mouse' and resolve_dataset('mouse', roots, plan_id=None) == 'mouse'
    assert resolve_dataset('mouse', roots, run_id='run-nobody') == 'mouse'          # an unknown run keeps the tool's own page
    with pytest.raises(LookupError, match=r'plan-zzz.*Checked the datasets (mouse, human|human, mouse).*Nothing ran'):
        resolve_dataset('mouse', roots, plan_id='plan-zzz')
    roots['third'] = _workspace(tmp_path / 'third', plans=['plan-both'])
    with pytest.raises(LookupError, match=r'more than one dataset'):
        resolve_dataset('human', {k: v for k, v in roots.items() if k != 'human'}, plan_id='plan-both')


def test_every_tool_that_takes_a_plan_request_or_run_id_resolves_the_dataset_the_same_way(tmp_path, monkeypatch):
    from tests.helpers.engine import mcp_server
    server, _ = mcp_server(tmp_path)
    taking = {t.name: t for t in server._tool_manager.list_tools()
              if {'plan_id', 'request_id', 'run_id'} & set(t.parameters.get('properties', {}))}
    assert {'run', 'detail', 'explain'} <= set(taking), sorted(taking)
    for name, tool in taking.items():
        assert 'home(dataset' in inspect.getsource(tool.fn), f'{name} takes an id and must resolve its dataset with home()'


def test_run_and_detail_find_a_plan_composed_on_another_dataset_without_dataset(tmp_path, monkeypatch):
    import asyncio
    from hicagent.mcp_server import create_server
    registry = toy_registry(tmp_path)
    shutil.copy(registry / 'toy.yaml', registry / 'toy2.yaml')
    monkeypatch.setenv('HICAGENT_WORKSPACES', str(tmp_path / 'wss'))
    monkeypatch.chdir(tmp_path)
    server = create_server('toy', str(tmp_path / 'wss' / 'toy'), str(Path(__file__).resolve().parents[3] / 'assets'), str(registry))

    def call(tool, **arguments):
        result = asyncio.run(server.call_tool(tool, arguments))
        blocks = result.content if hasattr(result, 'content') else result[0] if isinstance(result, tuple) else result
        return blocks[0].text

    composed = call('compose', measures=['decay_slope'], dataset='toy2', plan_only=True, params=PARAMS)
    plan_id = re.search(r'plan_id (plan-[0-9a-f]+)', composed).group(1)
    detail = call('detail', plan_id=plan_id)                                         # no dataset=: the default one is toy
    assert 'No such lifecycle record' not in detail and 'Nothing ran' not in detail, detail[:300]
    ran = call('run', plan_id=plan_id)
    assert 'No such lifecycle record' not in ran and 'Nothing ran' not in ran, ran[:300]
    assert (tmp_path / 'wss' / 'toy2' / '.metadata' / 'workspace.sqlite3').exists()
    refused = call('run', plan_id='plan-no-such-plan')
    assert 'No workspace holds plan_id plan-no-such-plan' in refused and 'toy' in refused and 'toy2' in refused
