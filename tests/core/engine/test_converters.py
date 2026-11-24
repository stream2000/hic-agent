"""Typed converters (stage 2.2-f): the converters declare what they convert, the readers what they need, and the planner
inserts by type (planner/converters.py)."""
from types import SimpleNamespace

import pytest

from hicagent.planner import converters
from tests.helpers.library import shipped


def test_the_shipped_library_has_one_edge_per_pair_and_they_are_the_two_the_engine_always_had():
    found = converters.edges(shipped())
    assert found["hic_to_cooler"] == {"from": "juicer_hic", "to": "cooler", "param": "normalization",
                                      "order": ["raw", "juicer", "ICE"],
                                      "balance_param": "converted_balance",
                                      "stored_columns": {"SCALE": "juicer_scale_mult", "KR": "juicer_kr_mult"},
                                      "carries": {"juicer": ["juicer_scale_mult", "juicer_kr_mult", "juicer_gw_kr_mult", "juicer_vc_mult"],
                                                  "raw": ["NONE"]}}
    assert found["rebalance_matrix"]["trigger"] == "param:rebalance_samples"
    assert set(found) == {"hic_to_cooler", "rebalance_matrix"}


def test_two_converters_of_the_same_pair_are_a_library_error():
    real = shipped().operators["hic_to_cooler"]
    twin = type(real)(dict(real.spec), real.run, "v", "other")
    library = SimpleNamespace(operators={"hic_to_cooler": real, "other": twin})
    with pytest.raises(ValueError, match="both convert juicer_hic to cooler"):
        converters.edges(library)


DECLARED = converters.edges(shipped())["hic_to_cooler"]


@pytest.mark.parametrize(("spec", "params", "mode"), [
    ({"conversion_normalization": "raw"}, {}, "raw"),
    ({}, {}, "ICE"),
    ({}, {"weight": "juicer_vc_mult"}, "juicer"),
    ({"params": {"weight": {"default": "by_input", "converted_hic_weight": "juicer_gw_kr_mult"}}}, {}, "juicer"),
    ({"conversion_weight_param": "normalization"}, {"normalization": "NONE"}, "raw"),
    ({"conversion_weight_param": "normalization"}, {"normalization": "weight"}, "ICE"),
    ({}, {"weight": "NONE"}, "ICE"),      # a reader that names no weight parameter is not told NONE means raw
])
def test_a_readers_mode_comes_from_its_declaration_then_the_converters_carried_columns_else_the_default(spec, params, mode):
    assert converters.mode_needed({"inputs": {}, **spec}, params, DECLARED) == mode
