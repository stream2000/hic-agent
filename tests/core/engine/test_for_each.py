"""C-EXEC-2: for_each and scheduling. Each sample's job runs once and its outputs keep order and manifest. Core counts
and wall clock are not asserted."""
import json
from pathlib import Path

from tests.helpers.executor import HeldJobs, compiled, execute, executor, step


def test_every_sample_job_runs_once_and_its_outputs_keep_order_and_manifest_and_reuse(setup):
    plan = compiled([step(params={"delay": 0.05}, each=True)], ["input-a", "input-b"])
    result = execute(setup, plan)
    assert result["status"] == "completed"
    jobs = result["steps"]
    assert len(jobs) == 2
    stats = [setup[1].get(job["outputs"][0])["provenance"]["stats"] for job in jobs]
    assert all(row["n"] == 1 for row in stats)                     # one sample per job
    manifest = json.loads(Path(result["outputs"][0]["manifest"]).read_text())
    assert [setup[1].get(row["object_id"])["facts"]["sample"]["value"] for row in manifest] == ["A", "B"]
    assert result["outputs"][0]["count"] == 2
    reused = execute(setup, plan)
    assert reused["compute_seconds"] == 0 and all(row["reused_from"] == result["run_id"] for row in reused["steps"])


def test_one_report_line_per_for_each_step_and_a_reused_run_keeps_the_requested_stats(setup):
    first = step(each=True)
    first["spec"]["report"] = ["n", "pid", "nproc"]
    plan = compiled([first], ["input-a", "input-b"])
    result = execute(setup, plan)
    assert result["status"] == "completed" and len(result["values"]) == 1
    row = result["values"][0]
    assert row["count"] == 2
    records = json.loads(Path(row["manifest"]).read_text())
    assert all(record["stats"]["n"] == 1 for record in records)
    reused = execute(setup, plan)
    reused_records = json.loads(Path(reused["values"][0]["manifest"]).read_text())
    assert sorted(records, key=lambda r: r["job"]) == sorted(reused_records, key=lambda r: r["job"])


def test_a_for_each_step_can_take_a_reference_list_beside_each_sample(setup):
    first = step(ref=["initial", "aux"], each=False)
    first["for_each"] = "initial"
    plan = compiled([first], ["input-a", "input-b"])
    plan["inputs"]["aux"] = ["input-a"]
    result = execute(setup, plan)
    assert result["status"] == "completed"
    assert [row["inputs"]["items"] for row in sorted(result["steps"], key=lambda r: r["job"])] == [
        ["input-a", "input-a"], ["input-b", "input-a"]]


def test_a_ready_step_does_not_wait_for_an_unrelated_branch_and_the_receipt_lists_jobs_in_plan_order(setup, monkeypatch):
    monkeypatch.setattr(executor, "memory_limit", lambda: (4, "test"))
    monkeypatch.delenv("HICAGENT_MEMORY_ADMISSION", raising=False)
    runner = HeldJobs(monkeypatch, executor)
    plan = compiled([step("short", params={"value": "short"}),
                     step("long", params={"value": "long"}),
                     step("child", "short", {"value": "child"})])
    result = execute(setup, plan)
    assert result["status"] == "completed"
    [active_at_child] = [active for job, active in runner.starts if job.params["value"] == "child"]
    assert [job.params["value"] for job in active_at_child] == ["long"]
    assert [row["id"] for row in result["steps"]] == ["short", "long", "child"]
