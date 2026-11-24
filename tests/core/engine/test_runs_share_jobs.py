"""Runs in one process share running jobs and their resource budget."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

import pytest

from hicagent import runners
from tests.helpers.executor import check, compiled, execute, executor, step


@pytest.fixture
def fixed_budget(setup, monkeypatch):
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "4")
    monkeypatch.delenv("HICAGENT_MAX_JOBS", raising=False)
    monkeypatch.setattr(executor, "memory_limit", lambda: (4, "test"))
    monkeypatch.setattr(executor, "_own_rss_gb", lambda: 0.0)
    monkeypatch.setattr(runners.LocalRunner, "idle_rss_gb", lambda self: 0.0)
    return setup


def memory_step(setup, name, gb, params=None, cores=1):
    library, _ = setup
    library.operators[name] = replace(library.operators["copy"], spec={"memory": {"peak_gb": gb}})
    job = step(name, params=params)
    job["operator"] = name
    if cores is not None:
        job["spec"]["execution"] = {"cores": cores}
    return job


def first_admission(setup, monkeypatch, job):
    # Keep the first receipt written after this job was considered, even if the run has
    # no job of its own to report in progress.running.
    _, gate = check(setup, monkeypatch)
    job["checks_before"] = [gate]
    ready = Event()
    running = []

    def on_update(receipt):
        if receipt["checks"] and not ready.is_set():
            running.extend(row["step"] for row in receipt["progress"].get("running", []))
            ready.set()
    return ready, running, on_update


def test_a_rerun_reuses_a_job_still_running_after_early_failure(fixed_budget, monkeypatch):
    release = fixed_budget[0].root / "release-slow"
    slow_started = fixed_budget[0].root / "slow-started"
    slow = memory_step(fixed_budget, "slow", 1.0, {"signal": str(slow_started), "wait_for": str(release)})
    fail = step("fail", params={"wait_for": str(slow_started), "fault": True})
    fail.pop("operator")
    fail["script"] = str(fixed_budget[0].root / "operator.py")
    rerun_slow = dict(slow)
    ready, running, on_update = first_admission(fixed_budget, monkeypatch, rerun_slow)
    early = Event()
    calls = []
    submit = runners.LocalRunner.submit

    def count_slow(runner, job):
        if job.params.get("wait_for") == str(release):
            calls.append(job.context["run_id"])
        return submit(runner, job)

    monkeypatch.setattr(runners.LocalRunner, "submit", count_slow)
    with ThreadPoolExecutor(2) as pool:
        try:
            first = pool.submit(execute, fixed_budget, compiled([fail, slow]), on_failure=early.set)
            early.wait()
            rerun = pool.submit(execute, fixed_budget, compiled([rerun_slow]), on_update=on_update)
            ready.wait()
            assert running == []
            assert len(calls) == 1
        finally:
            release.touch()
        failed, result = first.result(), rerun.result()

    assert failed["status"] == "failed" and result["status"] == "completed"
    assert calls == [failed["run_id"]]
    [slow_row] = result["steps"]
    assert slow_row["reused_from"] == failed["run_id"]
    assert result["how"]["steps"]["reused"] == 1


def test_a_new_run_waits_for_memory_and_counts_cores_still_held_by_another_run(fixed_budget, monkeypatch):
    monkeypatch.setenv("HICAGENT_MEMORY_ADMISSION", "1")
    release_heavy = fixed_budget[0].root / "release-heavy"
    release_light = fixed_budget[0].root / "release-light"
    heavy = memory_step(fixed_budget, "heavy", 3.0, {"wait_for": str(release_heavy)})
    light = memory_step(fixed_budget, "light", 0.5, {"wait_for": str(release_light)})
    next_job = memory_step(fixed_budget, "next", 2.0, cores=None)
    ready, running, on_update = first_admission(fixed_budget, monkeypatch, next_job)
    first_running = Event()

    def on_first_update(receipt):
        if {row["step"] for row in receipt["progress"].get("running", [])} == {"heavy", "light"}:
            first_running.set()

    with ThreadPoolExecutor(2) as pool:
        try:
            first = pool.submit(execute, fixed_budget, compiled([heavy, light]), on_update=on_first_update)
            first_running.wait()
            second = pool.submit(execute, fixed_budget, compiled([next_job]), on_update=on_update)
            ready.wait()
            assert running == []
            release_heavy.touch()
            result = second.result()
        finally:
            release_heavy.touch()
            release_light.touch()
        original = first.result()

    assert original["status"] == result["status"] == "completed"
    heavy_row, light_row = original["steps"]
    [next_row] = result["steps"]
    assert heavy_row["finished_at"] <= next_row["started_at"] <= light_row["finished_at"]
    assert next_row["memory_other_runs_gb"] == 0.5
    assert next_row["nproc"] == 3
