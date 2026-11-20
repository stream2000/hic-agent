"""An operator's `execution: {cores: N}` caps the cores of each of its jobs, and the cores it leaves go to the other
ready steps of the same pass (E2: a serial step held 6-16 cores since the scheduler gave every checked step its
fair share). `cores: all` and no declaration are as before. Mock executor (tests/helpers/executor.py)."""
import pytest

from tests.helpers.executor import compiled, execute, step

IDS = ["input-a", "input-b"]


def nprocs(result):
    return {(row["id"], row["job"]): row["nproc"] for row in result["steps"]}


def two_steps(monkeypatch, cores, **extra):
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "8")
    serial = step("serial", params={"value": "s", "delay": 0.2})
    wide = step("wide", params={"value": "w", "delay": 0.2})
    if cores is not None:
        serial["spec"]["execution"] = {"cores": cores}
    return [serial, wide]


def test_a_step_that_declares_one_core_gets_one_and_the_other_step_gets_the_rest(setup, monkeypatch):
    result = execute(setup, compiled(two_steps(monkeypatch, 1)))
    assert result["status"] == "completed"
    assert nprocs(result) == {("serial", 0): 1, ("wide", 0): 7}


def test_without_a_declaration_the_ready_steps_share_the_cores_evenly(setup, monkeypatch):
    result = execute(setup, compiled(two_steps(monkeypatch, None)))
    assert nprocs(result) == {("serial", 0): 4, ("wide", 0): 4}


def test_a_declared_count_is_an_upper_bound_not_a_demand(setup, monkeypatch):
    # fair share is 4; the step declares 6, so it keeps 4 and the other step is unchanged
    result = execute(setup, compiled(two_steps(monkeypatch, 6)))
    assert nprocs(result) == {("serial", 0): 4, ("wide", 0): 4}


def test_each_job_of_a_declaring_step_is_capped(setup, monkeypatch):
    steps = two_steps(monkeypatch, 2)
    steps[0] = step("serial", params={"value": "s", "delay": 0.2}, each=True)
    steps[0]["spec"]["execution"] = {"cores": 2}
    result = execute(setup, compiled(steps, IDS))
    got = nprocs(result)
    assert [got[("serial", 0)], got[("serial", 1)]] == [2, 2]
    assert got[("wide", 0)] == 4


def test_the_loop_pileup_operator_declares_one_core_because_its_pileups_are_serial(setup, monkeypatch):
    # E2 11-20: measure_loops snips with cooltools nproc=1 whatever it is given, so the cores the fair share handed it
    # idled while other steps waited. The shipped operator's own declaration, run through the scheduler.
    from tests.helpers.library import shipped
    steps = two_steps(monkeypatch, None)
    steps[0]["spec"]["execution"] = shipped().operators["measure_loops"].spec.get("execution", {})
    assert nprocs(execute(setup, compiled(steps))) == {("serial", 0): 1, ("wide", 0): 7}


@pytest.mark.parametrize("pooled, expected", [(False, (4, 4)), (True, (8, 8))])
def test_pooled_rebalance_gets_the_whole_budget_and_draws_share_it(setup, monkeypatch, pooled, expected):
    from tests.helpers.library import shipped
    execution = shipped().operators["rebalance_matrix"].spec["execution"]
    steps = two_steps(monkeypatch, None)
    steps[0]["params"]["inherit_contacts"] = pooled
    steps[0]["spec"]["execution"] = execution
    receipt = execute(setup, compiled(steps))
    assert receipt["status"] == "completed"
    result = nprocs(receipt)
    assert (result[("serial", 0)], result[("wide", 0)]) == expected
