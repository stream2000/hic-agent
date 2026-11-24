"""An operator parameter's `default_from` (stage 2.2-g: pair_contrast `sample_depths`) and what a converter declares
(`converts`) are planner information: neither changes an operator's version, so no reuse key changes."""
from copy import deepcopy

from hicagent.library.load import operator_behaviour
from hicagent.planner import rules
from tests.helpers.library import shipped


def test_neither_default_from_on_a_parameter_nor_converts_enters_an_operators_version():
    for name, edit in (("pair_contrast", lambda spec: spec["params"]["sample_depths"].pop("default_from")),
                       ("hic_to_cooler", lambda spec: spec.pop("converts")),
                       ("rebalance_matrix", lambda spec: spec.pop("converts"))):
        spec = shipped().operators[name].spec
        bare = deepcopy(spec)
        edit(bare)
        assert operator_behaviour(spec) == operator_behaviour(bare), name


def test_the_depth_rules_read_of_each_sample_is_the_default_of_a_verdict_steps_sample_depths():
    depth = {"": {"depths": {"a": 10, "b": 0, "c": 30}}, "w": {"depths": {"a": 10, "d": 7}}}
    assert rules.apply("depth.sample_depths", {}, inputs={"depth": depth})["value"] == {"a": 10, "c": 30, "d": 7}
    assert rules.apply("depth.sample_depths", {}, inputs={"depth": {"": {"depths": {}}}})["value"] is None
    assert rules.apply("depth.sample_depths", {}, inputs={"depth": None})["value"] is None
    assert shipped().operators["pair_contrast"].spec["params"]["sample_depths"]["default_from"] == "depth.sample_depths"
