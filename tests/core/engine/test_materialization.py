"""C-EXEC-4: the store publishes bundles atomically and keeps every file of a multi-output step, and after-checks read the
staged objects before anything is registered. Real Store on disk; a toy operator writes the shape under test."""
import hashlib
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from hicagent import executor
from hicagent.library.load import Operator
from hicagent.workspace.store import Store


OPERATOR = '''from hicagent.schema import StepOutput
import json

def run(ctx, inputs, params):
    shape, count = params['shape'], params['count']
    files = {}
    for i in range(count):
        if shape == 'single':
            relative = 'main.json'
        elif shape == 'result':
            relative = f'result/bundle/value-{i}.json'
        elif shape == 'directories':
            relative = f'group-{i % 2}/value-{i}.json'
        elif shape == 'nested':
            relative = 'bundle/main.json' if i == 0 else f'bundle/nested/value-{i}.json'
        elif shape == 'same_primary':
            relative = 'bundle/main.json'
        else:
            relative = f'bundle/value-{i}.json'
        path = ctx.staging / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(value=0 if shape == 'same_primary' else i)))
        files[f'out{i}'] = path
    for directory in {p.parent for p in files.values()}:
        sidecar = directory / 'attachments' / 'side.txt'
        sidecar.parent.mkdir(parents=True, exist_ok=True)
        sidecar.write_text('indispensable side file')
    return StepOutput(files=files, facts={name: {'value': i} for i, name in enumerate(files)}, stats={})
'''


def case(root, shape='same', count=3, after_check=None):
    """Run one step of the shape cold, then again (reused). Returns the real store with both receipts."""
    root.mkdir(parents=True)
    script = root.parent / 'fixture_operator.py'
    script.write_text(OPERATOR)
    library = SimpleNamespace(root=root, version='fixed-library', references={}, checks={},
                              types={'toy': {'prefix': 'met', 'storage': 'text'}},
                              operators={'fixture': Operator({}, executor._load_run(script), 'fixed-operator')})
    store = Store(root / 'workspace')
    specs = {f'out{i}': {'type': 'toy'} for i in range(count)}
    step = dict(id='produce', operator='fixture', version='fixed-operator', code='fixed-code', runtime='fixed-runtime', params=dict(shape=shape, count=count),
                spec=dict(inputs={}, outputs=specs, reads_facts={}, report=[]), **{'in': {}})
    if after_check:
        library.checks['bundle-check'] = object()
        step['checks_after'] = [dict(check='bundle-check', on=list(specs), params={})]
    plan = dict(query=dict(name='cold-materialization', status='reviewed', version='fixed-query'), params={},
                param_sources={}, inputs={}, steps=[step],
                outputs={name: dict(type='toy', **{'from': 'produce.' + name}) for name in specs},
                checks=[], errors=[], needs=[], how=dict(samples={}, params=[], steps=dict(total=1, skipped_by_provided=0)))

    def run(run_id):
        _, directory = store.new_run()
        directory.rename(directory.with_name(run_id))
        return executor.execute(library, store, deepcopy(plan), dict(run_id=run_id))
    scratch = {'HICAGENT_MAX_PROCS': '1', 'HICAGENT_SCRATCH': str(root / 'scratch')}
    with patch.dict('os.environ', scratch), patch.object(executor, '_run_check', (lambda *args: after_check(store, *args)) if after_check else executor._run_check):
        cold = run('run-cold')
        again = run('run-reused') if cold['status'] == 'completed' else None
    return store, cold, again


@pytest.mark.parametrize('shape, count, bundles', [('single', 1, 1), ('same_primary', 3, 1), ('directories', 4, 2), ('nested', 3, 2)])
def test_the_store_keeps_every_file_of_a_bundle_with_its_primary_and_a_second_run_does_no_work(tmp_path, shape, count, bundles):
    store, cold, again = case(tmp_path / 'cold', shape, count)
    assert cold['status'] == 'completed'
    ids = cold['steps'][0]['outputs']
    identities = [store.get(oid) for oid in ids]
    assert len(set(ids)) == count and len({i['content']['hash'] for i in identities}) == bundles
    for oid, identity in zip(ids, identities):
        data = store.root / 'objects' / oid / 'data'
        on_disk = {p.relative_to(data).as_posix(): 'sha256:' + hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in sorted(data.rglob('*')) if p.is_file()}
        assert on_disk == {f['path'].removeprefix('data/'): f['hash'] for f in identity['content']['files']}
        assert any(name.endswith('side.txt') for name in on_disk)                     # the side file is part of the object
        assert store.resolve(oid).path.is_file()                                       # and the primary resolves
    assert again['status'] == 'completed' and again['compute_seconds'] == 0
    assert again['steps'][0]['reused_from'] == 'run-cold' and again['steps'][0]['outputs'] == ids


def test_outputs_sharing_a_bundle_share_its_files_instead_of_copying_them(tmp_path):
    store, cold, _ = case(tmp_path / 'cold', 'same', 4)
    ids = cold['steps'][0]['outputs']
    inodes = {oid: {p.relative_to(store.root / 'objects' / oid / 'data').as_posix(): p.stat().st_ino
                    for p in (store.root / 'objects' / oid / 'data').rglob('*') if p.is_file()} for oid in ids}
    assert len(set(map(lambda d: tuple(sorted(d)), inodes.values()))) == 1                       # the same files in each
    first = inodes[ids[0]]
    assert all(inodes[oid] == first for oid in ids[1:])                                          # as the same inodes (links)
    assert len({store.get(oid)['content']['hash'] for oid in ids}) == 1


def check_result(result):
    return dict(check='bundle-check', result=result, line='', verdicts=[], hint='')


def test_an_after_check_reads_all_staged_objects_before_any_is_registered_and_the_rerun_checks_the_registered_ones(tmp_path):
    seen = []

    def after_check(store, library, name, objects, params, staged):
        registered = [(store.root / 'objects' / ids[0] / 'identity.json').exists() for ids in objects.values()]
        readable = [staged.resolve(ids[0]).path.is_file() for ids in objects.values()]
        seen.append((registered, readable))
        return check_result('pass')
    store, cold, again = case(tmp_path / 'checked', 'same', 3, after_check)
    assert cold['status'] == 'completed' and again['status'] == 'completed'
    assert seen[0] == ([False] * 3, [True] * 3)           # staged: readable, nothing registered yet
    assert seen[1] == ([True] * 3, [True] * 3)            # the reused outputs are the registered ones
    assert all(store.get(oid)['label']['checks'] == 'all_passed' for oid in cold['steps'][0]['outputs'])


def test_a_failed_after_check_publishes_no_object_and_records_no_reuse(tmp_path):
    markers = []

    def after_check(store, library, name, objects, params, staged):
        assert all(staged.resolve(ids[0]).path.exists() for ids in objects.values())
        [job_scratch] = (store.root.parent / "scratch").glob("run-cold-*/produce-0")
        marker = job_scratch / "operator.log"
        marker.write_text("stopped after the check")
        markers.append(marker)
        return check_result('mismatch')
    store, cold, _ = case(tmp_path / 'stopped', 'same', 3, after_check)
    assert cold['status'] == 'stopped'
    [marker] = markers
    assert not marker.exists()          # the run's scratch is removed when execution ends, also when stopped
    assert not list((store.root / 'objects').iterdir())
    with store._connect() as db:
        assert db.execute('SELECT count(*) FROM reuse').fetchone()[0] == 0
