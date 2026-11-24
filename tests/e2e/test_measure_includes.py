"""A registered reference port is shared by a composition and by its flow form, through a real run.

In e2e, not core: it runs the composition and the flow on the synthetic maps (about 40 s); the plan-level tests
stay in tests/core/engine/test_measure_includes.py."""

from dataclasses import replace

import pandas as pd
import yaml

from hicagent.compiler import compile_query
from hicagent.planner.compose.lower import lower_measure_plan
from tests.helpers.engine import toy_workspace


def test_reference_and_strength_flow_share_the_reference_and_deliver_compose_tables(tmp_path):
    params = {"chroms": ["chrA"], "compartment_axis": "gc", "depth_seeds": []}
    ws = toy_workspace(tmp_path)
    flow = {
        "name": "toy-strength-flow",
        "inputs": {},
        "parameters": {"axis_view": {"type": "string", "default": "chrom"}},
        "steps": [
            {"include": {"measure": "reference_pc1"}, "as": "axis", "params": {"view": "$axis_view"}},
            {"include": {"measure": "compartment_strength"}, "as": "strength", "params": {"view": "$axis_view"}},
        ],
        "outputs": {
            "reference_track": {"type": "pc1_track", "from": "axis.reference_track"},
            "pairs": {"type": "metric_table", "from": "strength.pairs"},
            "strength": {"type": "compartment_metrics", "from": "strength.strength"},
        },
    }

    library = ws.library()
    direct = compile_query(library, ws.dataset, ws.store, flow, params=params)
    assert not (direct["errors"] or direct["needs"]), (direct["errors"], direct["needs"])
    [reference] = direct["measure_ports"]["axis.reference_track"]["refs"]
    [saddle] = [s for s in direct["steps"] if s.get("operator") == "saddle"]
    assert saddle["in"]["reference_track"] == reference
    assert not any(s["id"].endswith(".saddle_own") for s in direct["steps"])
    assert len([s for s in direct["steps"] if s.get("operator") == "compartment_call"]) == 1
    lowering = lower_measure_plan(library, flow)
    assert library.queries.keys() < lowering.library.queries.keys()
    explicit = compile_query(library, ws.dataset, ws.store, flow, params=params, lowering=lowering)
    assert explicit == direct
    version = library.query_version(flow, lowering=lowering)
    assert library.query_version(flow) == version
    # The revision identifies the reusable definition even if its lowered steps are identical.
    with_candidate = replace(lowering, candidates={"axis": {"revision": "revision-one"}})
    new_revision = replace(lowering, candidates={"axis": {"revision": "revision-two"}})
    assert library.query_version(flow, lowering=with_candidate) != library.query_version(flow, lowering=new_revision)

    path = tmp_path / "strength.yaml"
    path.write_text(yaml.safe_dump(flow))
    result = ws.run(flow=path, params=params)
    assert result["status"] == "completed", (result.get("errors"), result.get("hint"))
    cold = ws.store.read_receipt(result["run_id"])
    assert all(job["reused_from"] is None for job in cold["steps"] if job["operator"] == "compartment_call")

    flow["steps"][1]["bind"] = {"reference_track": "axis.reference_track"}
    path.write_text(yaml.safe_dump(flow))
    replay = ws.run(flow=path, params=params)
    assert replay["status"] == "completed", (replay.get("errors"), replay.get("hint"))
    jobs = ws.store.read_receipt(replay["run_id"])["steps"]
    [reference_job] = [job for job in jobs if job["operator"] == "compartment_call"]
    assert reference_job["reused_from"] == result["run_id"]
    assert all(job["inputs"]["reference_track"] == reference_job["outputs"]
               for job in jobs if job["operator"] == "saddle")

    composed = ws.compose(["reference_pc1", "compartment_strength"], params={**params, "view": "chrom"})
    assert composed["status"] == "completed", (composed.get("errors"), composed.get("hint"))
    # The flow requests the reference, pair and sample-strength ports. These
    # tables appear alongside the additional evidence in the composed result.
    for table in ("reference_track/pc1.tsv", "sample_pair_difference/pairs.tsv", "saddle/strength.tsv"):
        expected = pd.read_csv(tmp_path / composed["delivery_folder"] / table, sep="\t")
        if table.startswith("sample_pair_difference/"):
            expected = expected[expected["analysis"] == "compartment_strength"].reset_index(drop=True)
        for run in (result, replay):
            actual = pd.read_csv(tmp_path / run["delivery_folder"] / table, sep="\t")
            pd.testing.assert_frame_equal(actual, expected)
