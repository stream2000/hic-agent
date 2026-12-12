"""Schedule recipe jobs within the core budget of one call."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from threading import Condition

from hicrun import config

_CURRENT = ContextVar('hicrun_schedule', default=None)
_IN_PARALLEL = ContextVar('hicrun_parallel_steps', default=False)


def _submit(pool, fn, *args, **kwargs):
    return pool.submit(copy_context().run, fn, *args, **kwargs)


class Schedule:
    def __init__(self, total):
        self.total = self.free = total
        self.ready = Condition()

    @contextmanager
    def reserve(self, cores):
        with self.ready:
            self.ready.wait_for(lambda: self.free >= cores)
            self.free -= cores
        try:
            yield
        finally:
            with self.ready:
                self.free += cores
                self.ready.notify_all()


@contextmanager
def use(total=None):
    if current := _CURRENT.get():
        yield current
        return
    current = Schedule(total or config.cores())
    token = _CURRENT.set(current)
    try:
        yield current
    finally:
        _CURRENT.reset(token)


@contextmanager
def reserve(cores):
    current = _CURRENT.get()
    if current is None:
        yield
    else:
        with current.reserve(cores):
            yield


def batch(calls, workers, done=None, device_jobs=()):
    """Run one batch in input order. A batch's waiting jobs cannot block another batch from entering reserve()."""
    if not calls:
        return []
    # The one configured device has its own worker. Waiting for its cross-process lock occupies no CPU
    # worker. Both pools still reserve cores from the same Schedule after taking any device lock.
    with ThreadPoolExecutor(max_workers=min(workers, len(calls))) as pool, ThreadPoolExecutor(max_workers=1) as gpu:
        futures = [_submit(gpu if i in device_jobs else pool, call) for i, call in enumerate(calls)]
        if done:
            for future in futures:
                future.add_done_callback(done)
        return [future.result() for future in futures]


def independently():
    """A step has no siblings competing for the call's core budget."""
    return not _IN_PARALLEL.get()


def parallel(*steps):
    """Run independent query steps and return their results in argument order.

    Steps can call measures or other groups of steps. They wait outside the recipe pool
    and all their recipes share the enclosing call's core budget.
    """
    if len(steps) < 2 or config.plan_only() or config.cores() == 1:
        return tuple(step() for step in steps)
    with use():
        token = _IN_PARALLEL.set(True)
        try:
            return tuple(batch(steps, config.cores()))
        finally:
            _IN_PARALLEL.reset(token)
