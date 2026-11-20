"""Run real steps without fresh scientific imports in each engine-test run.

The scheduler, source checks, operators, failures and receipts remain real.
Process/JSON/image boundaries are exercised by tests/core/runtime and the MCP
subprocess tests. Engine fixtures fork fresh workers from a clean, preloaded
forkserver, so jobs keep process isolation without repeated scientific imports.
"""
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
from tempfile import TemporaryDirectory
import time

import pytest

from hicagent.step import run_step
from hicagent.container import THREAD_LIMITS


def timed_step(job):
    result = run_step(job)
    return result.timed(time.monotonic())


class CoreRunner:
    def __init__(self, config, *, max_workers, **kwargs):
        self.pool = ProcessPoolExecutor(max_workers=max_workers,
                                        mp_context=multiprocessing.get_context('forkserver'))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.pool.shutdown(wait=True)

    def submit(self, job):
        return self.pool.submit(timed_step, job)


@pytest.fixture(scope='session')
def core_worker_socket():
    multiprocessing.set_forkserver_preload([
        'numpy', 'pandas', 'cooler', 'cooltools', 'scipy.stats',
        'matplotlib.pyplot', 'seaborn', 'hicagent.step',
    ])
    # Pytest's nested basetemps can exceed the Unix socket pathname limit.
    # Keep this private listener alive across modules, not inside any test's tmp.
    with TemporaryDirectory(prefix='core-pool-', dir='/tmp') as directory:
        yield directory


@pytest.fixture(scope='module', autouse=True)
def core_runner(request):
    if request.module.__name__.endswith(('.test_container_steps', '.test_hic_conversion')):
        # These cases assert the real parent-side container transport itself.
        yield
        return
    socket_dir = request.getfixturevalue('core_worker_socket')
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(multiprocessing.current_process()._config, 'tempdir', socket_dir)
        for name in THREAD_LIMITS:
            patch.setenv(name, '1')
        patch.setattr('hicagent.executor.make_runner', CoreRunner)
        yield
