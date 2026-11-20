"""A threaded engine can run parallel step work in either runner mode."""
from concurrent.futures import ThreadPoolExecutor
import os
import subprocess
import sys

import pytest

from hicagent.runners import LocalRunner, make_runner
from hicagent.schema import StepContext
from hicagent.step import StepSpec
from hicagent_config import Config


@pytest.mark.parametrize("mode", ["image", "host"])
def test_threaded_runner_keeps_nested_process_pools_live(tmp_path, monkeypatch, mode):
    (tmp_path / "pool_functions.py").write_text('''
from threading import Lock

guard = Lock()

def locked_square(value):
    with guard:
        return value * value

def pool_inside_worker(value):
    # What cooler/cooltools do inside a condition job of a fork-context pool (condition_merged_loops).
    import multiprocess
    with multiprocess.Pool(2) as pool:
        return sum(pool.map(locked_square, [value, value]))
''')
    source = tmp_path / "pool_step.py"
    source.write_text('''
import multiprocessing
import multiprocess

from hicagent.schema import StepOutput
from pool_functions import guard, locked_square, pool_inside_worker

def run(ctx, inputs, params):
    values = [1, 2, 3, 4]
    series = []
    # A reused scientific worker can have native locks held by other threads.
    # Children of a clean interpreter import the helper with an unlocked guard.
    with guard:
        for module in (multiprocessing, multiprocess):
            with module.Pool(ctx.nproc) as pool:
                series.append(pool.map_async(locked_square, values).get())
    # One shipped compound operator explicitly requests fork. Its bootstrap
    # must still be able to close stdin while the protocol reader is blocked.
    with multiprocessing.get_context("fork").Pool(ctx.nproc) as pool:
        series.append(pool.map_async(abs, [-value for value in values]).get())
    # An operator's fork-context pool whose workers start pools of their own, after the forkserver of this worker
    # has been started above: a forked child must not wait on the forkserver it inherited (ECHILD).
    with multiprocessing.get_context("fork").Pool(2) as pool:
        series.append(pool.map_async(pool_inside_worker, [1, 2, 3]).get())
    path = ctx.staging / "result.txt"
    path.write_text(str(series))
    return StepOutput(files={"out": path}, stats={"nproc": ctx.nproc})
''')
    pythonpath = os.environ.get("PYTHONPATH")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, (str(tmp_path), pythonpath))))
    if mode == "host":
        deep_scratch = tmp_path / ("scratch-" + "x" * 80)
        deep_scratch.mkdir()
        monkeypatch.setenv("TMPDIR", str(deep_scratch))
    monkeypatch.setenv("HICAGENT_RUNNER", mode)
    config_file = tmp_path / "config.yaml"
    config_file.write_text("{}")
    monkeypatch.setenv("HICAGENT_CONFIG", str(config_file))

    def popen(_argv, **kwargs):
        # Exercise the real worker entry point without requiring Apptainer.
        kwargs["env"].pop("TMPDIR", None)  # the image has its own short temporary directory
        return subprocess.Popen([sys.executable, "-B", "-u", "-m", "hicagent.step"], **kwargs)

    kwargs = dict(max_workers=2, read={source}, write={tmp_path}, scratch=tmp_path)
    environment = {"mode": mode, "path": "test.sif", "executable": sys.executable}

    def submit_from_engine_thread():
        runner = LocalRunner(**kwargs, popen=popen) if mode == "image" else make_runner(Config(), **kwargs)
        def job(index):
            staging = tmp_path / str(index)
            staging.mkdir()
            context = StepContext(staging, staging, 4, {})
            return StepSpec.create(source, "run", None, None, context, {}, {}, environment)

        with runner:
            futures = [runner.submit(job(index)) for index in range(2)]
            results = [future.result() for future in futures]
            reused = runner.submit(job(2)).result()
        for _, error, _, _, _ in [*results, reused]:
            assert error is None, error
        workers = {result[4]["worker_id"] for result in results}
        assert len(workers) == 2
        assert reused[4]["worker_id"] in workers and "worker_start_seconds" not in reused[4]
        for output, error, _, _, _ in [*results, reused]:
            assert error is None, error
            assert output.stats["nproc"] == 4
            assert output.files["out"].read_text() == "[[1, 4, 9, 16], [1, 4, 9, 16], [1, 2, 3, 4], [2, 8, 18]]"

    with ThreadPoolExecutor(max_workers=1) as engine:
        engine.submit(submit_from_engine_thread).result()
