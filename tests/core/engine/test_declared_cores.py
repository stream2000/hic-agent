"""An operator's `execution: {cores: N}` caps the cores of each of its jobs, and the cores it leaves go to the other
ready steps of the same pass (E2: a serial step held 6-16 cores since the scheduler gave every checked step its
fair share). `cores: all` and no declaration are as before. Mock executor (tests/helpers/executor.py)."""
from collections import Counter
from copy import deepcopy
from dataclasses import replace

import pytest

from tests.helpers.executor import HeldJobs, check, compiled, execute, executor, step

IDS = ["input-a", "input-b"]


def nprocs(result):
    return {(row["id"], row["job"]): row["nproc"] for row in result["steps"]}


@pytest.fixture
def fixed_scheduler(monkeypatch):
    monkeypatch.setattr(executor, "memory_limit", lambda: (4, "test"))
    monkeypatch.delenv("HICAGENT_MEMORY_ADMISSION", raising=False)
    return HeldJobs(monkeypatch, executor)


def two_steps(monkeypatch, cores):
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "8")
    monkeypatch.delenv("HICAGENT_MAX_JOBS", raising=False)
    serial = step("serial", params={"value": "s"})
    wide = step("wide", params={"value": "w"})
    if cores is not None:
        serial["spec"]["execution"] = {"cores": cores}
    return [serial, wide]


def test_a_step_that_declares_one_core_gets_one_and_the_other_step_gets_the_rest(setup, monkeypatch, fixed_scheduler):
    result = execute(setup, compiled(two_steps(monkeypatch, 1)))
    assert result["status"] == "completed"
    assert nprocs(result) == {("serial", 0): 1, ("wide", 0): 7}


def test_without_a_declaration_the_ready_steps_share_the_cores_evenly(setup, monkeypatch, fixed_scheduler):
    result = execute(setup, compiled(two_steps(monkeypatch, None)))
    assert nprocs(result) == {("serial", 0): 4, ("wide", 0): 4}


def test_a_declared_count_is_an_upper_bound_not_a_demand(setup, monkeypatch, fixed_scheduler):
    # fair share is 4; the step declares 6, so it keeps 4 and the other step is unchanged
    result = execute(setup, compiled(two_steps(monkeypatch, 6)))
    assert nprocs(result) == {("serial", 0): 4, ("wide", 0): 4}


def test_each_job_of_a_declaring_step_is_capped(setup, monkeypatch, fixed_scheduler):
    steps = two_steps(monkeypatch, 2)
    steps[0] = step("serial", params={"value": "s"}, each=True)
    steps[0]["spec"]["execution"] = {"cores": 2}
    result = execute(setup, compiled(steps, IDS))
    got = nprocs(result)
    assert [got[("serial", 0)], got[("serial", 1)]] == [2, 2]
    assert got[("wide", 0)] == 4


@pytest.mark.parametrize("method, cap", [("cooltools", 16), ("juicer_apa", 1)])
def test_each_pileup_method_receives_its_own_core_limit(setup, monkeypatch, fixed_scheduler, method, cap):
    from tests.helpers.library import shipped

    steps = two_steps(monkeypatch, None)
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "48")
    operator = shipped().operators["loop_pileup"]
    steps[0]["spec"]["execution"] = operator.methods[method].spec["execution"]
    assert nprocs(execute(setup, compiled(steps))) == {("serial", 0): cap, ("wide", 0): 48 - cap}


@pytest.mark.parametrize("pooled, expected", [(False, (4, 4)), (True, (8, 8))])
def test_pooled_rebalance_gets_the_whole_budget_and_draws_share_it(setup, monkeypatch, fixed_scheduler, pooled, expected):
    from tests.helpers.library import shipped
    execution = shipped().operators["rebalance_matrix"].spec["execution"]
    steps = two_steps(monkeypatch, None)
    steps[0]["params"]["inherit_contacts"] = pooled
    steps[0]["spec"]["execution"] = execution
    receipt = execute(setup, compiled(steps))
    assert receipt["status"] == "completed"
    result = nprocs(receipt)
    assert (result[("serial", 0)], result[("wide", 0)]) == expected


@pytest.mark.parametrize(
    "override, exclusive, peak, cores",
    [(None, False, 4, 2), ("8", False, 8, 1), (None, True, 1, 8)],
    ids=["default", "override", "exclusive"],
)
@pytest.mark.parametrize("opt_in", [False, True], ids=["unset", "need-based"])
def test_job_limit_redistributes_cores_without_changing_exclusive_steps(
    setup, monkeypatch, fixed_scheduler, override, exclusive, peak, cores, opt_in,
):
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "8")
    if override is None:
        monkeypatch.delenv("HICAGENT_MAX_JOBS", raising=False)
    else:
        monkeypatch.setenv("HICAGENT_MAX_JOBS", override)
    if opt_in:
        monkeypatch.setenv("HICAGENT_JOB_CORES", "copy-7=1" if exclusive else "unused=1")
    library, _ = setup
    library.operators["copy"] = replace(library.operators["copy"], spec={"memory": {"peak_gb": 8}})

    steps = [step(f"copy-{i}", params={"value": i}) for i in range(8)]
    if exclusive:
        steps[-1]["spec"]["execution"] = {"cores": "all"}
    receipt = execute(setup, compiled(steps))
    assert receipt["status"] == "completed", receipt["errors"]
    starts = fixed_scheduler.starts
    assert len(starts) == 8
    assert receipt["memory_limit"] == {"gb": 4, "source": "test"}
    assert receipt["memory_admission"] == "off"
    assert receipt["memory_admission_source"] == "default"
    assert {row["memory_gb"] for row in receipt["steps"]} == {8}
    if exclusive:
        job, active = starts[0]
        assert not active
        assert (job.params["value"], job.context["nproc"]) == (7, cores)
    else:
        assert fixed_scheduler.peak == peak
        assert [job.context["nproc"] for job, _ in starts[:peak]] == [cores] * peak
        assert receipt["max_jobs"] == {
            "count": peak,
            "source": "default nproc//2" if override is None else "HICAGENT_MAX_JOBS",
        }


@pytest.mark.parametrize("override", [None, "copy.custardpy_juicer=3"], ids=["unset", "fixed"])
def test_juicer_jobs_run_with_a_full_grant_as_cores_are_released(setup, monkeypatch, fixed_scheduler, override):
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "5")
    monkeypatch.setenv("HICAGENT_MAX_JOBS", "5")
    if override is not None:
        monkeypatch.setenv("HICAGENT_JOB_CORES", override)
    else:
        monkeypatch.delenv("HICAGENT_JOB_CORES", raising=False)
    pc1 = step("pc1", params={"method": "custardpy_juicer"}, each=True)
    drf = step("drf", params={"method": "other"})
    plan = compiled([pc1, drf], IDS)

    result = execute(setup, plan)
    assert result["status"] == "completed", result["errors"]
    starts = fixed_scheduler.starts
    assert len(starts) == 3
    if override is None:
        assert nprocs(result) == {("pc1", 0): 2, ("pc1", 1): 1, ("drf", 0): 2}
        assert all(job.context.get("job_cores") is None for job, _ in starts)
    else:
        assert nprocs(result) == {("pc1", 0): 3, ("pc1", 1): 3, ("drf", 0): 2}
        assert [job.context.get("job_cores") for job, _ in starts] == [3, None, 3]
        assert [job.params["method"] for job in starts[2][1]] == ["other"]
        assert result["job_cores"]["resolved"] == {"pc1": 3}


def test_a_fixed_job_waits_if_a_higher_priority_step_leaves_too_few_cores(setup, monkeypatch, fixed_scheduler):
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "5")
    monkeypatch.setenv("HICAGENT_MAX_JOBS", "5")
    monkeypatch.setenv("HICAGENT_JOB_CORES", "other=3,copy.custardpy_juicer=3")
    other = step("other", params={"method": "other"})
    pc1 = step("pc1", params={"method": "custardpy_juicer"}, each=True)

    result = execute(setup, compiled([other, pc1], IDS))
    assert result["status"] == "completed", result["errors"]
    assert nprocs(result) == {("other", 0): 3, ("pc1", 0): 3, ("pc1", 1): 3}
    assert all(not active for _, active in fixed_scheduler.starts)


@pytest.mark.parametrize("grant", [5, 12])
def test_fixed_grants_also_apply_to_jobs_prioritized_for_checks(setup, monkeypatch, fixed_scheduler, grant):
    monkeypatch.setenv("HICAGENT_MAX_PROCS", str(grant))
    monkeypatch.setenv("HICAGENT_MAX_JOBS", str(grant))
    monkeypatch.setenv("HICAGENT_JOB_CORES", "copy.custardpy_juicer=3")
    _, gate = check(setup, monkeypatch)
    pc1 = step("pc1", params={"method": "custardpy_juicer"}, each=True)
    pc1["checks_after"] = [dict(gate, on=["out"])]
    other = step("other", params={"method": "other"})

    result = execute(setup, compiled([pc1, other], IDS))
    assert result["status"] == "completed", result["errors"]
    assert nprocs(result) == {("pc1", 0): 3, ("pc1", 1): 3, ("other", 0): grant - (3 if grant == 5 else 6)}
    starts = fixed_scheduler.starts
    assert [job.params["method"] for job, _ in starts] == (
        ["custardpy_juicer", "other", "custardpy_juicer"] if grant == 5
        else ["custardpy_juicer", "custardpy_juicer", "other"])


def test_fixed_cores_reuse_the_same_workspace_result(setup, monkeypatch, fixed_scheduler):
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "4")
    plan = compiled([step("pc1", params={"method": "custardpy_juicer"})])
    first = execute(setup, plan)
    assert first["status"] == "completed"
    monkeypatch.setenv("HICAGENT_JOB_CORES", "copy.custardpy_juicer=2")
    second = execute(setup, plan)
    assert second["status"] == "completed"
    assert len(fixed_scheduler.starts) == 1
    assert second["steps"][0]["reuse_key"] == first["steps"][0]["reuse_key"]
    assert second["steps"][0]["reused_from"] == first["run_id"]


@pytest.mark.parametrize("opt_in", [False, True], ids=["unset", "need-based"])
def test_first_pass_for_sixteen_pc1_jobs_fifteen_drf_jobs_and_a_script(setup, monkeypatch, fixed_scheduler, opt_in):
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "128")
    monkeypatch.setenv("HICAGENT_MAX_JOBS", "128")
    if opt_in:
        monkeypatch.setenv("HICAGENT_JOB_CORES", "drf=1,script_segments=1,compartment_call.custardpy_juicer=7")
    library, store = setup
    library.operators["compartment_call"] = library.operators["copy"]
    ids = []
    for i in range(16):
        oid = f"sample-{i}"
        path = library.root / f"{oid}.txt"
        path.write_text(oid)
        identity = deepcopy(store.get("input-a"))
        identity.update(object_id=oid, content={"hash": executor._file_hash(path), "files": [],
                                               "external": {"path": str(path)}})
        store.identities[oid] = identity
        ids.append(oid)

    drf = step("drf", ref="drf_inputs", params={"value": "drf"}, each=True)
    pc1 = step("pc1", params={"value": "pc1", "method": "custardpy_juicer"}, each=True)
    pc1.update(operator="compartment_call")
    script = step("script_segments", params={"value": "script"})
    script.pop("operator")
    script["script"] = str(library.root / "operator.py")
    plan = compiled([drf, pc1, script], ids)
    plan["inputs"]["drf_inputs"] = ids[:15]

    receipt = execute(setup, plan)
    assert receipt["status"] == "completed", receipt["errors"]
    first_pass = Counter((job.params["value"], job.context["nproc"])
                         for i, (job, active) in enumerate(fixed_scheduler.starts) if len(active) == i)
    if opt_in:
        assert first_pass == {("drf", 1): 15, ("pc1", 7): 16, ("script", 1): 1}
        assert receipt["job_cores"]["resolved"] == {"drf": 1, "pc1": 7, "script_segments": 1}
    else:
        assert first_pass == {("drf", 3): 13, ("drf", 2): 2, ("pc1", 3): 11, ("pc1", 2): 5, ("script", 42): 1}
    for row in receipt["steps"]:
        suffix = {"drf": "drf", "pc1": "pc1", "script_segments": "script"}[row["id"]]
        samples = ids if row["id"] == "script_segments" else [ids[row["job"]]]
        assert store.resolve(row["outputs"][0]).path.read_bytes() == ("|".join(samples) + suffix).encode()


def test_released_cores_admit_an_earlier_pending_job_while_later_jobs_run(setup, monkeypatch, fixed_scheduler):
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "7")
    monkeypatch.setenv("HICAGENT_MAX_JOBS", "7")
    monkeypatch.setenv("HICAGENT_JOB_CORES", "pc1=4,drf=1,copy.custardpy_juicer=5")
    pc1 = step("pc1", params={"method": "custardpy_juicer", "value": "pc1"}, each=True)
    drf = step("drf", params={"value": "drf"}, each=True)
    script = step("segments", params={"value": "script"})
    script.pop("operator")
    script["script"] = str(setup[0].root / "operator.py")

    receipt = execute(setup, compiled([pc1, drf, script], IDS))
    assert receipt["status"] == "completed", receipt["errors"]
    assert nprocs(receipt) == {("pc1", 0): 4, ("pc1", 1): 4, ("drf", 0): 1, ("drf", 1): 1, ("segments", 0): 1}
    first, drf_a, drf_b, segments, second = fixed_scheduler.starts
    assert [job.params["value"] for job, _ in (first, drf_a, drf_b, segments, second)] == [
        "pc1", "drf", "drf", "script", "pc1",
    ]
    assert second[1] == (drf_a[0], drf_b[0], segments[0])


def test_memory_blocked_job_leaves_cores_for_a_later_ready_step(setup, monkeypatch, fixed_scheduler):
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "8")
    monkeypatch.setenv("HICAGENT_MAX_JOBS", "8")
    monkeypatch.setenv("HICAGENT_JOB_CORES", "heavy=4")
    monkeypatch.setenv("HICAGENT_MEMORY_ADMISSION", "1")
    monkeypatch.setattr(executor, "_own_rss_gb", lambda: 0.0)
    library, _ = setup
    library.operators["copy"] = replace(library.operators["copy"], spec={"memory": {"peak_gb": 2.5}})
    library.operators["light"] = replace(library.operators["copy"], spec={"memory": {"peak_gb": 1}})
    heavy = step("heavy", params={"value": "heavy"}, each=True)
    light = step("light", params={"value": "light"})
    light.update(operator="light")
    light["spec"]["execution"] = {"cores": 3}

    receipt = execute(setup, compiled([heavy, light], IDS))
    assert receipt["status"] == "completed", receipt["errors"]
    first, light_job, second = fixed_scheduler.starts
    assert [job.params["value"] for job, _ in (first, light_job, second)] == ["heavy", "light", "heavy"]
    assert light_job[1] == (first[0],)
    assert second[1] == (light_job[0],)
    assert nprocs(receipt) == {("heavy", 0): 4, ("heavy", 1): 4, ("light", 0): 3}


def test_leftover_cores_grow_only_admitted_elastic_jobs(setup, monkeypatch, fixed_scheduler):
    # 8 cores: two named jobs at 3 and one undeclared operator job reserving 1; the 1 left goes to that job only
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "8")
    monkeypatch.setenv("HICAGENT_MAX_JOBS", "8")
    monkeypatch.setenv("HICAGENT_JOB_CORES", "pc1=3")
    pc1 = step("pc1", params={"value": "pc1"}, each=True)
    wide = step("wide", params={"value": "w"})
    receipt = execute(setup, compiled([pc1, wide], IDS))
    assert receipt["status"] == "completed", receipt["errors"]
    assert nprocs(receipt) == {("pc1", 0): 3, ("pc1", 1): 3, ("wide", 0): 2}
    assert receipt["job_cores"]["needs"] == {"pc1": 3, "wide": "elastic"}
