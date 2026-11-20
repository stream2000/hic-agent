"""K7 (dogfood core-set/B): a check that can stop the run is reached before unrelated work. The first K7 run computed
96 s of depth draws and calls before the orientation check on the full-depth E1 stopped it, with nothing delivered.
The ready step carrying such a check gets a core for each of its jobs first; the order changes no reuse key and no
output. Mock executor (tests/helpers/executor.py), two cores."""
from copy import deepcopy

from tests.helpers.executor import Store, check, compiled, execute, step

IDS = ["input-a", "input-b"]


def plan(signal=None):
    # the unrelated step has the longer chain below it, so the depth order alone ran it first, beside the checked step
    unrelated = step("unrelated", params={"value": "u", **({"signal": str(signal)} if signal else {})})
    return [unrelated, step("after_unrelated", "unrelated"), step("gate", params={"value": "g", "delay": 0.2}, each=True)]


def test_k7_a_check_that_can_stop_the_run_stops_it_before_unrelated_work_starts(setup, monkeypatch, tmp_path):
    _, spec = check(setup, monkeypatch, "mismatch")
    spec["on"] = ["out"]
    signal = tmp_path / "unrelated-started"
    steps = plan(signal)
    steps[2]["checks_after"] = [spec]
    result = execute(setup, compiled(steps, IDS))
    assert result["status"] == "stopped"
    assert {row["id"] for row in result["steps"]} == {"gate"} and not signal.exists()


def test_k7_the_order_changes_no_reuse_key_and_no_output(setup, monkeypatch):
    library, store = setup
    unchecked = execute(setup, compiled(plan(), IDS))          # no check: the ready steps share the cores as before
    _, spec = check(setup, monkeypatch, "pass")
    spec["on"] = ["out"]
    steps = plan()
    steps[2]["checks_after"] = [spec]
    other = Store(store.root.parent / "other")
    other.identities = deepcopy({oid: v for oid, v in store.identities.items() if oid in IDS})
    checked = execute((library, other), compiled(steps, IDS))
    assert unchecked["status"] == checked["status"] == "completed"
    # every job computes the same; the keys of the jobs reading the inputs are the same (a key downstream also takes
    # the upstream object, whose side file in this mock records its pid and cores, so it differs from run to run anyway)
    text = lambda result, s: {(row["id"], row["job"]): [s.resolve(o).path.read_text() for o in row["outputs"]]
                              for row in result["steps"]}
    keys = lambda result: {(row["id"], row["job"]): row["reuse_key"] for row in result["steps"] if row["id"] != "after_unrelated"}
    assert text(unchecked, store) == text(checked, other) and keys(unchecked) == keys(checked)
    assert not any(row["reused_from"] for row in checked["steps"])
