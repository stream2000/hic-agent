"""A registered reference port is shared by a composition and by its flow form."""

from hicagent.planner.compose.lower import lower_measure_plan
from tests.helpers.engine import toy_workspace


def test_full_delivery_keeps_both_measures_when_an_include_uses_registered_wording(tmp_path):
    library = toy_workspace(tmp_path).library()
    query = {"name": "full-ports", "steps": [
        {"include": {"measure": "which E1 the saddle groups bins by", "deliver": True}, "as": "axis"},
        {"include": {"measure": "compartment_strength", "deliver": True}, "as": "strength"}]}
    plan = lower_measure_plan(library, query)
    for alias, name, port in (("axis", "reference_pc1", "reference_track"),
                              ("strength", "compartment_strength", "strength")):
        exported = plan.ports[f"{alias}.{port}"]["output"]
        assert exported in plan.query["measure_outputs"][name]
        assert exported in plan.query["outputs"]
    assert {"reference_pc1", "compartment_strength"} <= {d.get("measure") for d in plan.query["delivers"]}


def test_control_replicate_comparison_uses_the_same_ruler_on_the_bound_measure(tmp_path):
    from hicagent.value_expansion import walk_steps

    library = toy_workspace(tmp_path).library()
    steps = [{"include": {"measure": "boundary_count_change"}, "as": "bounds"},
             {"include": {"comparison": "control_replicates"}, "as": "course", "bind": {"measures": ["bounds"]}}]
    plan = lower_measure_plan(library, {"name": "control", "steps": steps})
    group = plan.library.queries[plan.query["steps"][0]["include"]]
    judged = [s for s in walk_steps(group["steps"]) if s.get("operator") in ("pair_contrast", "plot_pairs")]
    assert judged and all(s["params"]["within"] == "reference" for s in judged)
