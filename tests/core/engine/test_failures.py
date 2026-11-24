"""C-EXEC-3: failures. An engine fault is told apart from an input the caller can change; a fault in one quantity leaves
the independent ones delivered (partial); an operator refusal also leaves independent work running. Finished jobs stay
reusable. Statuses, error fields, steps and delivered outputs are asserted, not the wording of hints."""
from concurrent.futures import Future
from pathlib import Path

import pytest

from hicagent import failure
from hicagent.api import public_receipt
from hicagent.mcp_server import wire
from tests.helpers.executor import HeldJobs, compiled, execute, executor, step


def test_a_failed_operator_keeps_its_upstream_and_a_retry_reuses_it(setup):
    plan = compiled([step(), step("second", "first", {"fail": True})])
    failed = execute(setup, plan)
    assert failed["status"] == "failed" and "deliberate operator failure" in failed["errors"][0]["what"]
    assert failed["steps"][1]["status"] == "failed"
    upstream = setup[1].get(failed["steps"][0]["outputs"][0])
    assert not failed["checks"]
    assert upstream["label"]["checks"] != "all_passed"
    plan["steps"][1]["params"] = {}
    retry = execute(setup, plan)
    assert retry["status"] == "completed" and retry["steps"][0]["reused_from"] == failed["run_id"]


def test_completed_job_scratch_is_removed_while_a_second_job_runs_and_the_run_scratch_at_its_end(setup, monkeypatch):
    held = HeldJobs(monkeypatch, executor)
    submit = held.submit
    paths = {}

    def submit_with_scratch(job):
        tmp = Path(job.context["tmp"])
        marker = tmp / "operator.log"
        marker.write_text(tmp.name)
        paths[tmp.name] = marker
        return submit(job)

    monkeypatch.setattr(held, "submit", submit_with_scratch)
    snapshots = []

    def during_execution(receipt):
        if any(row["id"] == "first" and row["status"] == "completed" for row in receipt["steps"]):
            if any(job["step"] == "second" for job in receipt["progress"].get("running", [])):
                snapshots.append((paths["first-0"].parent.exists(), paths["second-0"].is_file()))

    plan = compiled([step(), step("second", params={"fail": True})])
    result = execute(setup, plan, on_update=during_execution)

    assert snapshots == [(False, True)]
    assert result["status"] == "failed"
    completed = next(row for row in result["steps"] if row["id"] == "first")
    assert setup[1].resolve(completed["outputs"][0]).path.read_text() == "A"
    assert not paths["second-0"].exists()          # the run's scratch is removed when execution ends


def test_a_failed_job_is_on_the_receipt_while_the_other_job_still_runs_and_that_job_is_kept(setup):
    """A run once showed 1/11 for 26 minutes after an error in its first seconds: the caller got the answer when the last
    running job ended. The slow job here waits for the failure to be reported, so a late report makes the run fail."""
    signal = Path(setup[0].root / "failure-reported")
    seen = {}

    def on_failure():
        seen["receipt"] = setup[1].read_receipt(next(iter(setup[1].updates))["run_id"])
        signal.touch()
    failed = step("failed", params={"fault": True})
    failed.pop("operator")
    failed["script"] = str(setup[0].root / "operator.py")
    plan = compiled([failed, step("slow", params={"wait_for": str(signal), "value": "slow"}),
                     step("downstream", "failed"), step("later", "slow")])
    result = execute(setup, plan, on_failure=on_failure)
    early = seen["receipt"]
    assert early["status"] == "failed" and early["progress"]["failed"]["step"] == "failed"
    assert early["progress"]["cancelled"] == ["downstream"] and early["progress"]["not_started"] == ["later"]
    assert not any(row["id"] == "slow" and row["status"] == "completed" for row in early["steps"])   # still running then
    slow = next(row for row in result["steps"] if row["id"] == "slow")
    assert result["status"] == "failed" and slow["status"] == "completed" and setup[1].reuse(slow["reuse_key"])


def test_a_failure_in_one_branch_records_the_finished_branch_its_progress_and_its_report(setup):
    failed = step("failed", params={"fail": True})
    sibling = step("sibling", params={"value": "sibling"})
    sibling["spec"]["report"] = ["n"]
    result = execute(setup, compiled([failed, sibling, step("downstream", "failed")]))
    assert result["status"] == "failed"  # the sibling is an intermediate, and the only declared output was skipped
    assert {row["id"]: row["status"] for row in result["steps"]} == {"failed": "failed", "sibling": "completed"}
    assert result["progress"] == {"steps_done": 3, "steps_total": 3}
    assert result["values"] == [{"step": "sibling", "job": 0, "stats": {"n": 1}}]
    done = next(row for row in result["steps"] if row["id"] == "sibling")
    assert setup[1].reuse(done["reuse_key"])["objects"] == done["outputs"]


def test_a_failure_in_one_sample_job_records_every_job_and_starts_nothing_downstream(setup):
    plan = compiled([step(params={"fail_sample": "A"}, each=True), step("downstream", "first")], ["input-a", "input-b"])
    result = execute(setup, plan)
    assert result["status"] == "failed" and len(result["steps"]) == 2
    assert {row["status"] for row in result["steps"]} == {"failed", "completed"}
    assert all(row["id"] == "first" for row in result["steps"])


def test_a_step_the_data_cannot_give_leaves_the_rest_of_the_run(setup):
    # depth: per sample, B too shallow (DataUnavailable); depth_twin: the same job (same reuse key), waiting on it;
    # depth_measure reads only depth; joined reads [full, depth_measure] and runs on full alone
    depth = step("depth", params={"unavailable_sample": "B"}, each=True)
    twin = step("depth_twin", params={"unavailable_sample": "B"}, each=True)
    result = execute(setup, compiled([depth, twin, step("depth_measure", "depth"), step("full", params={"value": "f"}),
                                      step("joined", ["full", "depth_measure"])], ["input-a", "input-b"]))
    assert result["status"] == "completed" and not result["errors"]
    gone = {row["step"]: row for row in result["unavailable"]}
    assert set(gone) == {"depth", "depth_twin", "depth_measure"}
    assert gone["depth"]["reason"] == "too shallow to balance" and "because" not in gone["depth"]
    assert gone["depth_measure"]["because"] == "depth"
    rows = {(row["id"], row["job"]): row["status"] for row in result["steps"]}
    assert rows[("depth", 1)] == "unavailable" and rows[("depth", 0)] == "completed"
    out = setup[1].get(result["outputs"][0]["object_id"])
    path = setup[1].root / "objects" / out["object_id"] / out["content"]["files"][0]["path"]
    assert path.read_text() == "A|Bf"   # joined read full's output alone


# ---- an engine fault is told apart from an input error --------------------------------------------------------------

def fault_plan():
    """upstream -> fault (KeyError) -> later -> latest; sibling beside it. The measure table says which measure reads which
    output, so the call without the failed one can be written."""
    up = step("upstream", params={"value": "u"})
    fault = step("fault", "upstream", params={"fault": True, "result_key": "loop_count_change"})
    plan = compiled([up, fault, step("later", "fault"), step("latest", "later"), step("sibling", "upstream", params={"value": "s"})])
    plan["items"] = {"fault": "loop_count_change"}
    plan["outputs"] = {"bad": {"from": "latest", "type": "toy"}, "good": {"from": "sibling", "type": "toy"}}
    plan["query"] = dict(plan["query"], name="structure-change", parameters={"measures": {}},
                         measure_outputs={"loop_count_change": ["bad"], "decay_ratio": ["good"]})
    plan["params"] = {"measures": ["loop_count_change", "decay_ratio"], "plots": ["enabled"]}
    plan["param_sources"] = {"measures": "caller", "plots": "caller"}
    return plan


@pytest.mark.parametrize('exc, fault', [(KeyError('reference'), True), (IndexError('x'), True), (TypeError('x'), True),
                                        (AttributeError('x'), True), (ZeroDivisionError(), True),
                                        (ValueError('window below the bin size'), False), (FileNotFoundError('x'), False),
                                        (RuntimeError('x'), False)])
def test_only_faults_of_the_code_are_told_apart_from_inputs_the_caller_can_change(exc, fault):
    assert failure.is_fault(exc) is fault


def test_the_measures_a_failed_step_takes_out_are_those_reading_it_and_the_call_without_them_keeps_the_rest():
    steps = [{'id': 'a', 'in': {'x': 'initial'}}, {'id': 'b', 'in': {'x': 'a'}}, {'id': 'c', 'in': {'x': 'a'}}]
    query = {'name': 'structure-change', 'parameters': {'measures': {}}, 'measures': [],
             'measure_outputs': {'loop_count_change': ['loops'], 'decay_ratio': ['ratio'], 'reference_loops': ['ref']}}
    plan = {'query': query, 'params': {'measures': ['loop_count_change', 'decay_ratio'], 'plots': ['enabled'], 'seed': 3},
            'param_sources': {'measures': 'caller', 'plots': 'caller', 'seed': 'default'}, 'steps': steps,
            'outputs': {'loops': {'from': 'b'}, 'ratio': {'from': 'c.table'}, 'ref': {'from': 'a'}}}
    assert failure.measures_hit(plan, 'b', 'loop_count_change') == ['loop_count_change']
    assert failure.measures_hit(plan, 'a', 'x') == ['loop_count_change', 'decay_ratio', 'reference_loops']   # a shared step
    assert failure.measures_hit({'query': {}, 'steps': steps, 'outputs': {}}, 'b', 'loops_item') == ['loops_item']
    assert failure.call_without(plan, {'loop_count_change'}) == (
        'run(query="structure-change", params={"plots": ["enabled"], "measures": ["decay_ratio"]})')
    assert failure.call_without(plan, {'loop_count_change', 'decay_ratio'}) is None      # nothing left to ask for
    composed = dict(plan, query=dict(query, name='composed-ab12'), params=dict(
        plan['params'], measures=['loop_count_change', 'decay_ratio', 'reference_loops']))
    composed['query']['measures'] = [{'measure': 'reference_loops', 'auto': True}]       # a composition is called by its measures
    assert failure.call_without(composed, {'loop_count_change'}) == 'compose(measures=["decay_ratio"], params={"plots": ["enabled"]})'


def test_a_fault_of_the_code_names_its_quantity_and_the_call_without_it_and_an_input_error_does_not(setup):
    result = execute(setup, fault_plan())
    assert result["status"] == "partial"
    [error] = result["errors"]
    assert error["fault"] == "internal" and error["error_type"] == "KeyError" and error["item"] == "loop_count_change"
    assert error["measures"] == ["loop_count_change"] and "params" not in error      # no parameter changes it
    assert error["without"] == 'run(query="structure-change", params={"plots": ["enabled"], "measures": ["decay_ratio"]})'
    plan = fault_plan()
    plan["steps"][1]["params"] = {"fail": True, "result_key": "loop_count_change"}   # the same place, an error of the input
    result = execute(setup, plan)
    [error] = result["errors"]
    assert result["status"] == "partial" and "ValueError" in error["what"] and "fault" not in error
    assert error["measures"] == ["loop_count_change"] and "params" in error


def test_an_internal_fault_in_one_step_leaves_the_independent_steps_and_the_run_is_partial(setup):
    result = execute(setup, fault_plan())
    assert result["status"] == "partial"
    [error] = result["errors"]
    assert error["fault"] == "internal" and error["item"] == "loop_count_change"
    [failed] = result["failed_steps"]               # the steps that needed it are said under it, not among the data's limits
    assert failed["step"] == "fault" and failed["left_out"] == ["later", "latest"] and failed["without"] == error["without"]
    assert result["without"] == error["without"] and result["unavailable"] == []
    assert {row["id"]: row["status"] for row in result["steps"]} == {"upstream": "completed", "fault": "failed", "sibling": "completed"}
    assert result["progress"] == {"steps_done": 5, "steps_total": 5}
    assert [row["name"] for row in result["outputs"]] == ["good"]          # what finished is a result


def test_an_operator_error_skips_its_readers_and_a_retry_reuses_the_independent_branch(setup, monkeypatch):
    monkeypatch.setenv("HICAGENT_MAX_JOBS", "1")
    plan = fault_plan()
    plan["steps"][1]["params"] = {"fail": True, "result_key": "loop_count_change"}
    for job in plan["steps"][2:4]:
        job["params"] = {"value": job["id"]}
    result = execute(setup, plan)

    assert result["status"] == "partial"
    assert [row["name"] for row in result["outputs"]] == ["good"]
    [failed] = result["failed_steps"]
    assert failed["step"] == "fault" and failed["left_out"] == ["later", "latest"]
    assert "ValueError: deliberate operator failure" in failed["error"]
    assert not {"later", "latest"} & {job["id"] for job in result["steps"]}

    plan["steps"][1]["params"].pop("fail")
    retry = execute(setup, plan)
    assert retry["status"] == "completed" and {row["name"] for row in retry["outputs"]} == {"good", "bad"}
    assert {job["id"]: job["reused_from"] for job in retry["steps"]} == {
        "upstream": result["run_id"], "sibling": result["run_id"], "fault": None, "later": None, "latest": None,
    }


def test_a_fault_in_one_job_of_a_for_each_step_fails_the_step_and_the_rest_goes_on(setup):
    fault = step("fault", "initial", params={"fault_sample": "B", "result_key": "loop_count_change"}, each=True)
    plan = compiled([fault, step("later", "fault"), step("sibling", "initial", params={"value": "s"}, each=True)], ["input-a", "input-b"])
    plan["outputs"] = {"good": {"from": "sibling", "type": "toy"}}
    result = execute(setup, plan)
    assert result["status"] == "partial"
    [failed] = result["failed_steps"]
    assert failed["step"] == "fault" and failed["left_out"] == ["later"]
    rows = {(row["id"], row["job"]): row["status"] for row in result["steps"]}
    assert rows[("fault", 0)] == "completed" and rows[("fault", 1)] == "failed"
    assert rows[("sibling", 0)] == rows[("sibling", 1)] == "completed"


def test_failed_step_points_to_its_completed_input_without_naming_unrelated_outputs(setup):
    plan = compiled([step(), step("unrelated", params={"value": "other"}),
                     step("second", "first", {"fail": True})])
    receipt = execute(setup, plan)
    page = wire(public_receipt(receipt)).content[0].text
    [line] = [line for line in page.splitlines() if 'describe(names=["script"])' in line]
    jobs = {job["id"]: job for job in receipt["steps"]}
    assert jobs["first"]["outputs"][0] in line
    assert all(oid not in line for oid in jobs["unrelated"]["outputs"])


def test_a_failed_required_list_member_blocks_the_whole_input_and_a_without_slot_can_run(setup):
    first = step("first", params={"fail": True})
    second = step("second", params={"fail_sample": "A"})
    good = step("good", params={"value": "good"})
    required = step("required", ["first.out", "good.out", "second.out"])
    fallback = step("fallback", ["first.out", "good.out"])
    fallback["without"] = {"items": ["optional_input"]}
    result = execute(setup, compiled([first, second, good, required, step("downstream", "required.out"), fallback]))
    assert result["status"] == "partial"
    assert {row["step"]: row["left_out"] for row in result["failed_steps"]} == {
        "first": ["required", "downstream"],
        "second": ["required", "downstream"],
    }
    fallback_job = next(row for row in result["steps"] if row["id"] == "fallback")
    good_job = next(row for row in result["steps"] if row["id"] == "good")
    assert result["outputs"][0]["object_id"] in fallback_job["outputs"]
    assert fallback_job["inputs"]["items"] == good_job["outputs"]


def test_a_cancelled_job_stops_the_run_before_any_independent_pending_work(setup, monkeypatch):
    monkeypatch.setenv("HICAGENT_MAX_JOBS", "1")
    runner = HeldJobs(monkeypatch, executor)

    def cancel(job):
        future = Future()
        future.cancel()
        return future

    monkeypatch.setattr(runner, "submit", cancel)
    monkeypatch.setattr(executor, "wait", lambda futures, **kwargs: (set(futures), set()))
    result = execute(setup, compiled([step("first"), step("downstream", "first"), step("independent")]))
    assert result["status"] == "failed" and "CancelledError" in result["errors"][0]["what"]
    assert result["errors"][0]["where"] == "steps.first"
    assert not (result["failed_steps"] or result["outputs"] or result["steps"])


def test_same_key_failure_records_each_blocked_branch(setup):
    first = step("first", params={"fail": True})
    twin = step("twin", params={"fail": True})
    good = step("good", params={"value": "good"})
    result = execute(setup, compiled([first, twin, step("after_twin", "twin.out"), good]))

    assert result["status"] == "partial"
    failures = {row["step"]: row for row in result["failed_steps"]}
    assert failures["twin"]["error"] == failures["first"]["error"]
    assert failures["twin"]["left_out"] == ["after_twin"]
    assert {row["id"] for row in result["steps"]} == {"first", "twin", "good"}
