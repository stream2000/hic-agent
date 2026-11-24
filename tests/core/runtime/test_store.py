"""Durability and asset publication through the workspace API."""

import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import threading
import time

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


def test_reads_and_writes_wait_out_another_connections_lock(tmp_path, monkeypatch):
    """A second connection holding the write lock longer than the busy timeout (a commit stalled on a loaded disk)
    delays a read or a write; neither fails nor calls the database broken."""
    connect = sqlite3.connect  # every connection's busy timeout 0.05 s, so the 0.5 s lock outlasts it
    monkeypatch.setattr(workspace_store.sqlite3, 'connect', lambda *args, **kwargs: connect(*args, **{**kwargs, 'timeout': 0.05}))
    workspace = SqliteStore(tmp_path / 'workspace')
    run_id = workspace.new_run()[0]
    workspace.write_receipt({'run_id': run_id, 'status': 'running', 'steps': []})
    for exclusive in (True, False):
        holder = sqlite3.connect(workspace.database, isolation_level=None)
        holder.execute('BEGIN EXCLUSIVE' if exclusive else 'BEGIN IMMEDIATE')
        results = []
        call = ((lambda: results.append(workspace.read_receipt(run_id)['status'])) if exclusive else
                (lambda: results.append(workspace.put_record('requests', 'r', {'status': 'pending'}))))
        worker = threading.Thread(target=lambda: results.append(_outcome(call)))
        worker.start()
        time.sleep(0.5)  # ten busy timeouts
        assert worker.is_alive()
        holder.execute('COMMIT')
        holder.close()
        worker.join(5)
        assert results[-1] == 'ok', results
    assert workspace.get_record('requests', 'r') == {'status': 'pending'}


def lock_from_another_process(database):
    """A process holding the database's exclusive lock until its stdin closes (a stalled or stuck writer)."""
    holder = subprocess.Popen([sys.executable, '-c', 'import sqlite3, sys; db = sqlite3.connect(sys.argv[1], '
                               'isolation_level=None); db.execute("BEGIN EXCLUSIVE"); print("held", flush=True); '
                               'sys.stdin.read()', str(database)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == 'held'
    return holder


def test_a_lock_held_past_the_limit_fails_the_call_with_the_holder_the_wait_and_the_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace_store, 'LOCK_WAIT_LIMIT', 0.3)
    monkeypatch.setattr(workspace_store, 'BUSY_TIMEOUT', 0.05)
    workspace = SqliteStore(tmp_path / 'workspace')
    run_id = workspace.new_run()[0]
    workspace.write_receipt({'run_id': run_id, 'status': 'running', 'steps': []})
    holder = lock_from_another_process(workspace.database)
    try:
        started = time.monotonic()
        with pytest.raises(workspace_store.WorkspaceLocked) as raised:
            workspace.read_receipt(run_id)
        assert 0.3 <= time.monotonic() - started < 5
        assert f'process {holder.pid}' in str(raised.value) and 'retry of the same call reuses' in str(raised.value)
    finally:
        holder.communicate('')
    assert workspace.read_receipt(run_id)['status'] == 'running'  # once the holder is gone the same read works


def _outcome(call):
    try:
        call()
    except Exception as exc:  # noqa: BLE001 - the test reports what the call raised
        return repr(exc)
    return 'ok'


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
