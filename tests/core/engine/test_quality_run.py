"""A check row that judges its objects `unavailable` (quality.yaml `requires:` with `consequence: refuse`, DESIGN-QUALITY §3.2)
makes the job's branch unavailable with the check's remedy and nothing else: the steps that read it are left out, a step that
does not read it runs on (the L07 property), the run does not stop, and the part that asked for it says why in its result."""
from hicagent.planner import coverage
from tests.helpers.executor import compiled, execute, executor, setup, step  # noqa: F401

REMEDY = 'give a grid with registered values'


def refusing(setup, monkeypatch, refused=('first',)):
    """A check `gate` that judges `unavailable` for the objects of the steps named, `pass` for the rest."""
    library, _ = setup
    library.checks["gate"] = object()

    def judge(library, name, objects, params, store):
        no = objects["items"] == ["input-a"] and "first" in refused
        verdict = ({"unit": "bins with a value", "result": "unavailable", "measured": 0, "required": "above 0", "reason": REMEDY}
                   if no else {"unit": "bins with a value", "result": "pass", "measured": 1, "required": "above 0"})
        return {"check": name, "result": verdict["result"], "line": "x", "hint": "", "accepted": False, "verdicts": [verdict]}

    monkeypatch.setattr(executor, "_run_check", judge)
    return {"check": "gate", "on": ["items"], "params": {}}


def test_a_refused_branch_is_unavailable_with_the_remedy_the_independent_branch_completes_and_the_run_does_not_stop(setup, monkeypatch):
    spec = refusing(setup, monkeypatch)
    refused = step("first", params={"value": "a"})
    refused["checks_before"] = [spec]
    downstream = step("second", ref="first.out", params={"value": "b"})
    downstream["in"] = {"items": "first.out"}
    independent = step("third", ref="other", params={"value": "c"})
    plan = compiled([refused, downstream, independent], ["input-a"])
    plan["inputs"] = {"initial": ["input-a"], "other": ["input-b"]}
    plan["outputs"] = {"r1": {"from": "second", "type": "toy"}, "r2": {"from": "third", "type": "toy"}}
    plan["query"] = dict(plan["query"], measure_outputs={"m_refused": ["r1"], "m_free": ["r2"]})
    ledger = coverage.Ledger()
    ledger.add("output", "produced", measure="m_refused", output="r1", step="second")
    ledger.add("output", "produced", measure="m_free", output="r2", step="third")
    rows = coverage.coverage_rows(ledger, plan["query"], plan["params"]), ledger.rows
    library, store = setup
    run_id, _ = store.new_run()
    result = executor.execute(library, store, plan, {"run_id": run_id, "coverage": rows[0], "coverage_ledger": rows[1]})
    status = {row["id"]: row["status"] for row in result["steps"]}
    assert status == {"first": "unavailable", "third": "completed"}          # the independent branch ran, the refused one did not
    assert [u["step"] for u in result["unavailable"]][0] == "first" and REMEDY in result["unavailable"][0]["reason"]
    assert {u["step"] for u in result["unavailable"]} == {"first", "second"}   # what reads the refused step is left out with it
    assert result["status"] != "stopped" and result["outputs"]
    parts = {r["part"]: r for r in result["coverage"]}
    assert parts["m_refused"]["result"] == "unavailable" and parts["m_free"]["result"] == "delivered"
    assert REMEDY in coverage.coverage_line([parts["m_refused"]])           # the part says why (the L46 case: nothing was delivered)


def test_a_check_row_that_does_not_refuse_changes_nothing_about_the_run(setup, monkeypatch):
    spec = refusing(setup, monkeypatch, refused=())
    only = step("first", params={"value": "a"})
    only["checks_before"] = [spec]
    result = execute(setup, compiled([only]))
    assert result["status"] == "completed" and [r["status"] for r in result["steps"]] == ["completed"] and not result.get("unavailable")


def test_a_quality_row_keeps_its_units_in_the_receipt_and_a_static_verdict_for_the_same_requirement_stands_in_for_the_run(setup, monkeypatch):
    spec = dict(refusing(setup, monkeypatch, refused=()), requirement="r1",
                params={"fact": "converged", "criterion": {"value": True}, "consequence": "unchecked", "units": "balanced maps"})
    only = step("first", params={"value": "a"})
    only["checks_before"] = [spec]
    plan = compiled([only])
    plan["query"] = dict(plan["query"], measure_outputs={"m": ["result"]})
    row = execute(setup, plan)["checks"][0]
    assert row["quality"] == {"requirement": "r1", "fact": "converged", "criterion": {"value": True}, "consequence": "unchecked",
                              "units": "balanced maps", "n": 1, "k": 1, "not_established": [], "met": ["bins with a value"], "steps": ["first"], "measures": ["m"]}
    plan = compiled([only])
    key = executor.check_key("gate", {"items": ["input-a"]}, "r1")
    plan["checks"] = [{"key": key, "check": "gate", "result": "pass", "line": "static", "verdicts": [], "hint": "", "accepted": False}]
    assert len(execute(setup, plan)["checks"]) == 1 and execute(setup, plan)["checks"][0]["line"] == "static"
