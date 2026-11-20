"""Shared workspace metadata has one engine owner and one confirmation winner."""
from concurrent.futures import ThreadPoolExecutor
import json
import multiprocessing
import sqlite3
import subprocess
import sys

import pytest

from hicagent.api import Workspace
from hicagent.workspace.store import Store
from tests.core.runtime.test_protocol import project


# Waits for an event that must happen carry no bound: the time before it (spawning a process, importing the engine,
# opening the library, sqlite commits) depends on the host, and pytest-timeout (pyproject.toml) is the deadlock
# failsafe. A bounded release.wait let the winner give up the workspace before a slow loser tried it (two 'ran').
def _confirm(root, assets, registry, plan_id, start, release, results):
    start.wait()
    store = None
    try:
        ws = Workspace('toy', root=root, assets_dir=assets, registry_dir=registry)
        store = ws.store
        result = ws.run_plan(plan_id)
        results.put(('ran', result['status']))
        release.wait()                  # the test sets it after both outcomes, or in its finally
    except Exception as exc:
        results.put((type(exc).__name__, str(exc)))
    finally:
        if store:
            store.close()


def test_two_processes_confirm_one_plan_once(project):
    ws = project.ws
    plan = ws.explain(query='toy', params={'choice': 1})
    assert plan['status'] == 'ready'
    ws.store.close()
    ctx = multiprocessing.get_context('spawn')
    start, release, results = ctx.Event(), ctx.Event(), ctx.Queue()
    workers = [ctx.Process(target=_confirm, args=(ws.store.root, project.repo, project.registry,
                                                 plan['plan_id'], start, release, results)) for _ in range(2)]
    try:
        for worker in workers:
            worker.start()
        start.set()
        outcomes = [results.get() for _ in workers]
        assert sorted(kind for kind, _ in outcomes) == ['WorkspaceBusy', 'ran'], outcomes
        assert ('ran', 'completed') in outcomes
    finally:
        release.set()
        for worker in workers:
            worker.join(10)
            if worker.is_alive():
                worker.kill()
                worker.join()
        results.close()
    reopened = project.reopen()
    stored = reopened.store.get_record('plans', plan['plan_id'])
    assert stored['status'] == 'completed'
    receipts = [json.loads(path.read_text()) for path in (reopened.store.root / 'runs').glob('*/receipt.json')]
    executed = [row for row in receipts if row.get('plan_id') == plan['plan_id'] and not row.get('plan_only')]
    assert len(executed) == 1
    assert all(worker.exitcode == 0 for worker in workers)


def test_atomic_plan_claim_has_one_winner(tmp_path):
    stores = [Store(tmp_path / 'workspace') for _ in range(2)]
    stores[0].put_record('plans', 'plan', {'status': 'ready'})
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(lambda store: store.claim_record('plans', 'plan', 'ready', {'status': 'running'}), stores))
    assert sorted(outcomes) == [False, True]
    assert stores[0].get_record('plans', 'plan')['status'] == 'running'


def test_close_does_not_release_a_live_transaction(tmp_path):
    root = tmp_path / 'workspace'
    store = Store(root)
    probe = '''from hicagent.workspace.store import Store
from hicagent.workspace.lease import WorkspaceBusy
import sys
try:
    store = Store(sys.argv[1])
except WorkspaceBusy:
    print('busy')
else:
    store.close()
    print('open')
'''
    def contender():
        return subprocess.check_output([sys.executable, '-c', probe, str(root)], text=True).strip()

    with store._connect(write=True) as db:
        store.close()
        assert contender() == 'busy'
        db.execute('INSERT INTO records VALUES (?, ?, ?)', ('plans', 'committed', '{"status":"ready"}'))
    assert contender() == 'open'
    assert Store(root).get_record('plans', 'committed') == {'status': 'ready'}


def _filestore_workspace(root):
    root.mkdir()
    (root / 'workspace.json').write_text('{"format": 1}')


def _older_shared_database(root):
    store = Store(root)
    store.put_record('plans', 'old', {'status': 'ready'})
    store.close()
    with sqlite3.connect(store.database) as db:
        db.execute('DROP TABLE workspace_identity')
        db.execute('PRAGMA user_version = 2')


def _unmarked_database(root):
    store = Store(root)
    store.put_record('plans', 'old', {'status': 'ready'})
    store.close()
    (root / 'workspace.json').unlink()


@pytest.mark.parametrize('make', [_filestore_workspace, _older_shared_database, _unmarked_database])
def test_workspace_not_created_by_this_engine_is_refused_untouched(tmp_path, make):
    root = tmp_path / 'workspace'
    make(root)
    database = root / '.metadata/workspace.sqlite3'
    before = {path: path.read_bytes() for path in root.rglob('*') if path.is_file() and path.name != 'writer.lock'}
    with pytest.raises(ValueError, match='not created by this engine'):
        Store(root)
    after = {path: path.read_bytes() for path in root.rglob('*') if path.is_file() and path.name != 'writer.lock'}
    assert after == before
    assert database.exists() == (make is not _filestore_workspace)
    from hicagent.workspace import lease
    assert str(root.resolve()) not in lease._leases


def test_foreign_database_is_refused_before_export_and_on_open_store(tmp_path):
    import shutil
    first, foreign = Store(tmp_path / 'first'), Store(tmp_path / 'foreign')
    first.put_record('plans', 'own', {'status': 'ready'})
    foreign.put_record('plans', 'foreign', {'status': 'completed'})
    with foreign._connect(write=True) as db:
        db.execute('INSERT INTO pending_exports VALUES (?, ?)', ('must-not-export.txt', 'foreign'))
    foreign.close()
    replacement = first.database.with_suffix('.replacement')
    shutil.copyfile(foreign.database, replacement)
    replacement.replace(first.database)
    with pytest.raises(ValueError, match='identity does not match'):
        first.get_record('plans', 'foreign')
    first.close()
    with pytest.raises(ValueError, match='identity does not match'):
        Store(first.root)
    assert not (first.root / 'must-not-export.txt').exists()


def test_fork_during_acquisition_does_not_keep_the_workspace_owned(tmp_path, monkeypatch):
    import os
    import select
    import threading
    from hicagent.workspace import lease
    root = tmp_path / 'workspace'
    acquired, resume = threading.Event(), threading.Event()
    real_flock = lease.fcntl.flock
    ready_read, ready_write = os.pipe()
    finish_read, finish_write = os.pipe()

    def paused_flock(fd, operation):
        result = real_flock(fd, operation)
        acquired.set()
        resume.wait()
        return result

    def fork_child():
        pid = os.fork()
        if pid == 0:
            os.write(ready_write, b'1')
            os.read(finish_read, 1)
            os._exit(0)
        return pid

    monkeypatch.setattr(lease.fcntl, 'flock', paused_flock)
    pid = None
    try:
        with ThreadPoolExecutor(2) as pool:
            opening = pool.submit(Store, root)
            acquired.wait()
            child = pool.submit(fork_child)
            # The before-fork hook must wait until acquisition publishes its fd.
            select.select([ready_read], [], [], 0.2)
            resume.set()
            store = opening.result()
            pid = child.result()
        assert select.select([ready_read], [], [])[0]
        os.read(ready_read, 1)
        store.close()
        probe = 'from hicagent.workspace.store import Store; import sys; Store(sys.argv[1]).close()'
        subprocess.run([sys.executable, '-c', probe, str(root)], check=True)
    finally:
        resume.set()
        os.write(finish_write, b'1')
        if pid:
            os.waitpid(pid, 0)
        for fd in (ready_read, ready_write, finish_read, finish_write):
            os.close(fd)


def test_lease_diagnostic_failure_does_not_keep_the_workspace_owned(tmp_path, monkeypatch):
    from hicagent.workspace import lease
    root = tmp_path / 'workspace'
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError('diagnostic write failed')
        patch.setattr(lease.os, 'ftruncate', fail)
        with pytest.raises(OSError, match='diagnostic write failed'):
            Store(root)
    probe = 'from hicagent.workspace.store import Store; import sys; Store(sys.argv[1]).close()'
    subprocess.run([sys.executable, '-c', probe, str(root)], check=True)
