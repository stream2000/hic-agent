"""Concurrent lifecycle calls preserve request ownership and finish synchronous runs."""
from concurrent.futures import Future
from copy import deepcopy
import threading

import pytest

from hicagent.api import public_receipt
from tests.core.runtime.test_protocol import project  # shared synthetic workspace


# Ordering comes from events, never from elapsed time. A wait for an event that must happen has no bound of its own:
# how long the work before it takes depends on the host (on a loaded host with a slow disk it took over 15 s), and the
# one deadlock failsafe is pytest-timeout (pyproject.toml), which interrupts the wait and prints every thread's stack.
# CLEANUP bounds only the joins in `finally`, which assert nothing.
CLEANUP = 15


def start_thread(name, action):
    outcome = Future()

    def work():
        try:
            outcome.set_result(action())
        except BaseException as exc:
            outcome.set_exception(exc)

    thread = threading.Thread(target=work, name=name, daemon=True)
    thread.start()
    return thread, outcome


def request(ws):
    record = dict(request_id='request-concurrency', question='Choose a number.',
                  original_request='Keep my choices.', status='matched', plan_ids=[])
    ws.store.put_record('requests', record['request_id'], record)
    return record['request_id']


def linked_receipt(ws, plan, status):
    run_id, _ = ws.store.new_run()
    receipt = dict(run_id=run_id, plan_id=plan['plan_id'], request_id=plan['request_id'],
                   status=status, checks=[], outputs=[], steps=[])
    ws._link_lifecycle(receipt, receipt)
    return receipt


@pytest.mark.parametrize('newer_status', ['ready', 'completed'])
def test_older_abandoned_claim_preserves_newer_request(project, newer_status):
    ws = project.ws
    request_id = request(ws)
    older = ws.explain(request_id=request_id, query='toy', params={'choice': 1})
    newer = ws.explain(request_id=request_id, query='toy', params={'choice': 2})
    # Crash after claiming an older ready plan, before creating its run receipt.
    older['status'] = 'running'
    older.pop('owner', None)
    ws.store.put_record('plans', older['plan_id'], older)
    if newer_status == 'completed':
        linked_receipt(ws, newer, 'completed')
    before = ws.store.get_record('requests', request_id)

    reopened = project.reopen()

    abandoned = reopened.store.get_record('plans', older['plan_id'])
    assert abandoned['status'] == 'interrupted'
    assert abandoned['refusal']['code'] == 'interrupted_submission'
    assert reopened.store.get_record('plans', newer['plan_id'])['status'] == newer_status
    after = reopened.store.get_record('requests', request_id)
    for field in ('latest_plan_id', 'plan_ids', 'status', 'run_id', 'original_request'):
        assert after.get(field) == before.get(field)
    assert after['latest_plan_id'] == newer['plan_id']


class ObservedLock:
    """Observe one contender while retaining the workspace's real RLock."""

    def __init__(self, lock, contender):
        self.lock, self.contender = lock, contender
        self.attempted = threading.Event()
        self.blocked = None

    def __enter__(self):
        if threading.current_thread().name == self.contender and not self.attempted.is_set():
            acquired = self.lock.acquire(blocking=False)
            self.blocked = not acquired
            self.attempted.set()
            if not acquired:
                self.lock.acquire()
        else:
            self.lock.acquire()
        return self

    def __exit__(self, *exc):
        self.lock.release()


def test_finalization_and_explain_retain_both_plans_and_new_ownership(project, monkeypatch):
    ws = project.ws
    request_id = request(ws)
    older = ws.explain(request_id=request_id, query='toy', params={'choice': 1})
    receipt = linked_receipt(ws, older, 'running')
    ws.store.write_receipt(dict(receipt, status='completed'))
    lock = ObservedLock(ws._lifecycle_lock, 'explain-newer-plan')
    monkeypatch.setattr(ws, '_lifecycle_lock', lock)
    read_request, finish_refresh = threading.Event(), threading.Event()
    get_record = ws.store.get_record

    def paused_request_read(kind, key):
        row = get_record(kind, key)
        if (threading.current_thread().name == 'finalize-older-plan'
                and kind == 'requests' and key == request_id):
            read_request.set()
            finish_refresh.wait()                 # the test releases finalization (also in its finally)
        return row

    monkeypatch.setattr(ws.store, 'get_record', paused_request_read)
    finalizer, finalized = start_thread('finalize-older-plan', lambda: ws.refresh_plan(older['plan_id']))
    explainer = None
    try:
        read_request.wait()                       # finalization reached the request update
        explainer, explained = start_thread('explain-newer-plan', lambda: ws.explain(
            request_id=request_id, query='toy', params={'choice': 2}))
        lock.attempted.wait()                     # explain attempted its protocol session
        if not lock.blocked:
            # Without refresh serialization, force explain to commit before the
            # older finalizer writes its stale request copy. No scheduler race.
            explained.result()
        finish_refresh.set()
        assert finalized.result()['status'] == 'completed'
        newer = explained.result()
    finally:
        finish_refresh.set()
        finalizer.join(CLEANUP)
        if explainer:
            explainer.join(CLEANUP)

    saved = ws.store.get_record('requests', request_id)
    assert saved['plan_ids'] == [older['plan_id'], newer['plan_id']]
    assert saved['latest_plan_id'] == newer['plan_id']
    assert saved['status'] == 'explained'
    assert ws.store.get_record('plans', older['plan_id'])['status'] == 'completed'
    assert ws.store.get_record('plans', newer['plan_id'])['status'] == 'ready'
    assert ws.store.get_record('deliveries', receipt['run_id'])['status'] == 'completed'


def test_synchronous_run_plan_allows_worker_finalization(project, monkeypatch):
    ws = project.ws
    request_id = request(ws)
    plan = ws.explain(request_id=request_id, query='toy', params={'choice': 1})
    original_run, original_join = ws._run, ws.join_run
    joining = threading.Event()
    workers = []

    def dispatch(*, plan_only=False, lifecycle=None, wait=None, **invocation):
        if plan_only:
            return original_run(plan_only=True, **invocation)
        run_id, _ = ws.store.new_run()
        receipt = dict(run_id=run_id, status='running', checks=[], outputs=[], steps=[])
        ws._link_lifecycle(receipt, lifecycle)

        def complete():
            joining.wait()                        # the synchronous caller joined the worker
            # Initial links must exist before execution finishes.
            initial = ws.store.read_receipt(run_id)
            assert initial['request_id'] == request_id
            assert initial['plan_id'] == plan['plan_id']
            assert ws.store.get_record('plans', plan['plan_id'])['run_id'] == run_id
            ws.store.write_receipt(dict(deepcopy(receipt), status='completed'))
            return ws.refresh_plan(plan['plan_id'])

        thread, outcome = start_thread('complete-confirmed-run', complete)
        workers.append((thread, outcome))
        ws._threads[run_id] = thread
        ws._failed_early[run_id] = threading.Event()
        ws.join_run(run_id, wait)
        return public_receipt(ws.store.read_receipt(run_id))

    def join(run_id, wait=None):
        if wait != 0:
            joining.set()
            # A lock/join regression hangs here; pytest-timeout interrupts it and the
            # exception releases the caller's protocol session.
            workers[-1][1].result()
        return original_join(run_id, wait)

    monkeypatch.setattr(ws, '_run', dispatch)
    monkeypatch.setattr(ws, 'join_run', join)
    try:
        result = ws.run_plan(plan['plan_id'])
    finally:
        joining.set()
        for thread, _ in workers:
            thread.join(CLEANUP)

    assert result['status'] == 'completed'
    assert result['request_id'] == request_id and result['plan_id'] == plan['plan_id']
    for kind, key in (('requests', request_id), ('plans', plan['plan_id']),
                      ('deliveries', result['run_id'])):
        assert ws.store.get_record(kind, key)['status'] == 'completed'
    assert all(not thread.is_alive() for thread, _ in workers)
