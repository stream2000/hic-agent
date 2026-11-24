"""A common `bin_size` over a composed template (rules.common_bin_size, stage 2.2-e): each family fragment declares whether it
follows the common size or keeps its own, and the engine reads the declaration; T-Q07-1 and T-Q07-2 of the regression bed in
miniature."""
from hicagent.planner import rules
from tests.helpers.engine import toy_workspace


def families(**own):
    spec = {"boundary": {"slots": ["boundary_bin_size"], "bin_size": "follows"},
            "compartment": {"slots": ["compartment_bin_size"], "bin_size": "own", "why": "compartments choose independently",
                            "unless_alone": True}}
    return {name: spec[name] for name in ("boundary", "compartment") if name not in own}


DECLARED = {"boundary_bin_size": {}, "compartment_bin_size": {}}


def mapping(size, supplied, slots, declarations=DECLARED, alone=None):
    return rules.apply("common_bin_size", {}, size=size, supplied=dict(supplied), declarations=declarations, families=slots,
                       alone=len(slots) == 1 if alone is None else alone)


def test_a_family_that_follows_takes_the_common_size_and_an_own_family_keeps_its_default_and_says_the_size_as_an_alternative():
    got = mapping(25000, {}, families())
    assert [(r["name"], r["value"], r["given_as"]) for r in got["rows"]] == [("boundary_bin_size", 25000, "bin_size")]
    assert got["mapping"] == {"value": 25000, "families": {"boundary": "boundary_bin_size"},
                              "defaults": {"compartment": {"parameter": "compartment_bin_size",
                                                           "why": "compartments choose independently"}}}
    assert got["alternatives"] == {"compartment_bin_size": [{"value": 25000, "origin": "rule:common_bin_size",
                                                           "why": "compartments choose independently"}]}


def test_an_own_family_that_is_the_only_one_takes_the_common_size_when_it_says_unless_alone():
    slots = families(boundary=1)
    got = mapping(25000, {}, slots)
    assert [(r["name"], r["given_as"]) for r in got["rows"]] == [("compartment_bin_size", "bin_size (compartment-only request)")]
    assert got["mapping"] == {"value": 25000, "families": {}, "taken": {"compartment": "compartment_bin_size"}}
    assert mapping(25000, {}, slots, alone=False)["rows"] == []


def test_a_slot_the_call_gave_another_value_refuses_the_common_size():
    got = mapping(25000, {"boundary_bin_size": 10000}, families())
    assert got["mapping"] is None and "boundary already gives boundary_bin_size=10000" in got["error"]["hint"]
    assert mapping(25000, {"boundary_bin_size": 25000}, families())["rows"] == []


def test_a_family_that_names_its_slot_bin_size_and_is_own_takes_the_common_size_by_itself():
    slots = {"compartment": {"slots": ["bin_size"], "bin_size": "own", "why": "w", "unless_alone": True},
             "boundary": {"slots": ["boundary_bin_size"], "bin_size": "follows"}}
    assert list(rules.bin_size_families(slots, {"bin_size": {}})[0]) == ["compartment"]
    assert rules.bin_size_families({"boundary": slots["boundary"]}, {"bin_size": {}}) == ({}, True)
    assert rules.bin_size_families({"boundary": slots["boundary"]}, {}) == ({"boundary": slots["boundary"]}, True)


def test_every_family_fragment_says_what_it_does_of_a_common_bin_size():
    from tests.helpers.library_tree import library_tree
    import yaml
    declared = {}
    for path in sorted((library_tree() / "fragments").glob("*-family/fragment.yaml")):   # core and lab
        doc = yaml.safe_load(path.read_text())
        declared[doc["name"]] = doc.get("bin_size")
    assert declared and all(v == "follows" or (isinstance(v, dict) and list(v) == ["own"]) for v in declared.values()), declared
    assert [n for n, v in declared.items() if v != "follows"] == ["compartment-family"]


def bin_size_rows(ws, params):
    plan = ws.compose(["subcompartment_states", "boundary_consensus_retention"], params=params, plan_only=True)
    assert plan["status"] == "completed", plan["errors"]
    how = ws.store.read_receipt(plan["run_id"])["how"]
    return how, {row["name"]: row for row in how["params"] if row["name"].endswith("bin_size")}


def test_t_q07_1_a_common_bin_size_goes_to_the_boundary_family_only_and_compartments_stay_at_their_default(tmp_path):
    how, rows = bin_size_rows(toy_workspace(tmp_path), {"bin_size": 50_000})
    assert how["bin_size_mapping"]["families"] == {"boundary": "boundary_bin_size"}
    assert how["bin_size_mapping"]["defaults"]["compartment"]["parameter"] == "compartment_bin_size"
    assert (rows["boundary_bin_size"]["value"], rows["boundary_bin_size"]["origin"]) == (50_000, "rule:common_bin_size")
    assert rows["compartment_bin_size"]["value"] == 100_000
    assert rows["compartment_bin_size"]["alternatives"] == [
        {"value": 50_000, "origin": "rule:common_bin_size", "why": "compartments choose their resolution independently"}]


def test_t_q07_2_a_compartment_size_the_call_pinned_names_the_default_it_replaced_as_an_alternative(tmp_path):
    how, rows = bin_size_rows(toy_workspace(tmp_path), {"bin_size": 50_000, "compartment_bin_size": 50_000})
    assert how["bin_size_mapping"]["families"] == {"boundary": "boundary_bin_size"} and "defaults" not in how["bin_size_mapping"]
    pinned = rows["compartment_bin_size"]
    assert (pinned["value"], pinned["origin"], pinned["rule_value"]) == (50_000, "caller", 100_000)
    assert [(a["value"], a["origin"]) for a in pinned["alternatives"]] == [(100_000, "rule:dataset.shared_resolution_near")]


def test_a_composition_of_the_compartment_family_alone_takes_the_common_size(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(["subcompartment_states"], params={"bin_size": 50_000}, plan_only=True)
    assert plan["status"] == "completed", plan["errors"]
    how = ws.store.read_receipt(plan["run_id"])["how"]
    assert how["bin_size_mapping"] == {"value": 50_000, "families": {}, "taken": {"compartment": "compartment_bin_size"}}
    row = next(r for r in how["params"] if r["name"] in ("bin_size", "compartment_bin_size"))
    assert (row["value"], row["given_as"], row["origin"]) == (50_000, "bin_size (compartment-only request)", "rule:common_bin_size")
