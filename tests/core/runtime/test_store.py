"""Durability and asset publication through the workspace API."""

import json
from pathlib import Path
import shutil

import pytest

from hicagent.library.load import load
from hicagent.workspace import store as workspace_store
from hicagent.workspace.registry import register_assets, registered_library
from hicagent.workspace.store import SqliteStore, Store


def test_workspace_metadata_survives_reopen(tmp_path):
    root = tmp_path / 'workspace'
    workspace = SqliteStore(root)
    receipt = {'run_id': workspace.new_run()[0], 'status': 'running', 'steps': []}
    workspace.write_receipt(receipt)
    workspace.write_receipt(dict(receipt, status='completed',
                                 steps=[{'id': 'one', 'job': 0, 'image': 'image-v1', 'host': 'worker'}]))
    for kind in ('requests', 'decisions', 'plans', 'deliveries'):
        workspace.put_record(kind, 'request/ß', {'status': 'pending'})
        workspace.put_record(kind, 'request/ß', {'status': 'complete', 'kind': kind})
    workspace.append_history({'run_id': receipt['run_id']})

    reopened = SqliteStore(root)
    assert reopened.read_receipt(receipt['run_id'])['steps'] == [
        {'id': 'one', 'job': 0, 'image': 'image-v1', 'host': 'worker'}]
    for kind in ('requests', 'decisions', 'plans', 'deliveries'):
        record = {'status': 'complete', 'kind': kind}
        assert reopened.get_record(kind, 'request/ß') == record
        assert reopened.get_record(kind, 'missing') is None
        assert reopened.list_records(kind) == [record]
    assert reopened.read_history() == [{'run_id': receipt['run_id']}]
    # api.detail and planning.history read the export, so it must match the database
    assert [json.loads(line) for line in (root / 'history.jsonl').read_text().splitlines()] == reopened.read_history()
    exported = json.loads((root / 'runs' / receipt['run_id'] / 'receipt.json').read_text())
    assert exported['status'] == 'completed'


def test_reopen_repairs_interrupted_receipt_export(tmp_path, monkeypatch):
    root = tmp_path / 'workspace'
    workspace = Store(root)
    database = workspace.database
    run_id, _ = workspace.new_run()
    receipt = {'run_id': run_id, 'status': 'completed', 'steps': [{'id': 'compute', 'job': 0}]}

    def interrupted(path, text):
        raise OSError('simulated export interruption')

    with monkeypatch.context() as patch:
        patch.setattr(workspace_store, 'write_text', interrupted)
        with pytest.raises(OSError):
            workspace.write_receipt(receipt)
        assert workspace.read_receipt(run_id) == receipt

    assert Store(root).read_receipt(run_id) == receipt
    assert json.loads((root / 'runs' / run_id / 'receipt.json').read_text()) == receipt
    assert database.is_file()


def test_metadata_configuration_cannot_split_a_workspace_database(tmp_path, monkeypatch):
    config = tmp_path / 'config' / 'hicagent.yaml'
    config.parent.mkdir()
    config.write_text('metadata: metadata\n')
    monkeypatch.setenv('HICAGENT_CONFIG', str(config))
    monkeypatch.delenv('HICAGENT_METADATA', raising=False)
    root = tmp_path / 'workspace'
    store = Store(root)
    assert store.database == root / '.metadata' / 'workspace.sqlite3'
    monkeypatch.setenv('HICAGENT_METADATA', str(tmp_path / 'different-host-metadata'))
    assert Store(root / '..' / 'workspace').database == store.database


@pytest.fixture
def asset_set(tmp_path):
    """(repository, its base set `core`)."""
    repository = tmp_path / 'reviewed-assets'
    source = repository / 'sets/core'
    (source / 'operators').mkdir(parents=True)
    (source / 'assetset.yaml').write_text('name: core\nversion: test\nenvironment: env.yaml\n')
    (source / 'env.yaml').write_text('name: synthetic\n')
    (source / 'operators/_common.py').write_text('')
    (source / 'operators/value.yaml').write_text('value:\n  impl: value.py:run\n')
    (source / 'operators/value.py').write_text('def run():\n    return 1\n')
    return repository, source


def test_registry_refreshes_live_and_preserves_pinned_executable_bytes(tmp_path, asset_set):
    repository, source = asset_set
    root = tmp_path / 'workspace'
    store = Store(root)
    with pytest.raises(FileNotFoundError):
        registered_library(store, repository, bootstrap=False)
    first, _ = registered_library(store, repository)
    assert first.is_relative_to(root)
    assert load(first).operators['value'].run() == 1

    manifest = source / 'assetset.yaml'
    manifest.write_text(manifest.read_text().replace('version: test', 'version: edited'))
    assert load(registered_library(store, repository)[0]).release == 'test'
    register_assets(store, repository)
    assert load(registered_library(store, repository)[0]).release == 'edited'
    assert load(first).release == 'test'

    executable = source / 'operators/value.py'
    executable.write_text('def run():\n    return 2\n')
    assert load(registered_library(store, repository)[0]).operators['value'].run() == 1

    record = register_assets(Store(root), repository)
    second, _ = registered_library(store, repository)
    assert second == Path(record['root'])
    assert second != first
    assert load(second).operators['value'].run() == 2
    assert load(first).operators['value'].run() == 1
    assert register_assets(store, repository)['sets'][0]['revision'] == record['sets'][0]['revision']

    executable.write_text('def run(:\n')
    with pytest.raises(ValueError):
        register_assets(store, repository)
    assert registered_library(store, repository)[0] == second

    # A pinned tree that is gone is written again from the database, byte for byte.
    shutil.rmtree(second)
    assert registered_library(Store(root), repository, bootstrap=False)[0] == second
    assert (second / 'operators/value.py').read_text() == 'def run():\n    return 2\n'
    assert (first / 'operators/value.py').read_text() == 'def run():\n    return 1\n'
