"""D96 route 2: a sample registered with only a .hic is converted to a cooler by an engine-inserted `hic_to_cooler` step
(measure-schema DESIGN 10.2, 10.3). Synthetic data only; the image is a stand-in (a fake `apptainer` that runs hictk's
convert, cooler's balance and hictkpy's listing on a small synthetic map). What is tested: the compiler inserts the
step for an operator that does not read .hic maps and only then; the consumer reads the converted cooler; the reuse key
and the content-addressed conversion store do not depend on the dataset; the receipt and methods say what was converted;
a weight column cooler reads divisively is refused; the converter fails when it did not carry a KR vector the .hic has."""
import json
import stat
import sys
from copy import deepcopy
from types import SimpleNamespace

import cooler
import h5py
import numpy as np
import pandas as pd
import pytest

from hicagent import executor
from hicagent.checks import run_check as run_registered_check
from hicagent.compiler import bind_inputs, compile_query, reuse_key
from hicagent.container import ContainerRun
from hicagent.conversion import (CONVERTED, OPERATOR, REBALANCE, ConversionStore, receipt_rows,
                                 rebalance_note, store_key, methods_lines, weight_refusals)
from hicagent.library.load import Operator
from hicagent.planner.converters import insert_by_type
from hicagent.schema import StepContext, StepInput
from hicagent.workspace.store import Store
from tests.helpers.engine import env, operator  # noqa: F401  (the compile-test fixture)
from tests.helpers.library import SET, shipped

BIN = 100000
HIC_BYTES = b'hic bytes; never read to build identities'


# ---- the compiler -----------------------------------------------------------------------------------------------------

def with_hic(library, dataset, store, reads_hic=False):
    """The compile fixture plus one sample, h1, registered with only a .hic, and the converter operator."""
    dataset.samples = {**dataset.samples, "h1": {"condition": "Control"}}   # its own dict: the class default is shared
    store.add("mat-h1", "matrix", "h1", "Control", matrix_format="juicer_hic", normalizations=["KR"],
              binning={"bin_size": 25_000})
    library.operators[OPERATOR] = operator(
        {"matrix": {"type": "matrix", "count": 1}}, {"matrix": {"type": "matrix"}},
        {"normalization": {"type": "string", "default": "ICE", "alternatives": [{"value": "juicer"}]}},
        reads={"matrix": ["sample"]})
    library.operators[OPERATOR].spec["matrix_formats"] = ["juicer_hic"]
    library.operators[OPERATOR].spec["converts"] = shipped().operators[OPERATOR].spec["converts"]
    if reads_hic:
        library.operators["score"].spec["matrix_formats"] = ["cooler", "juicer_hic"]


def test_a_hic_only_sample_gets_one_conversion_step_and_its_consumer_waits_for_it(env):
    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    result = compile_query(library, dataset, store, "small", provide={"matrices": ["mat-c1", "mat-h1"]})
    assert not result["errors"], result["errors"]
    steps = {s["id"]: s for s in result["steps"]}
    [conv] = [s for s in result["steps"] if s.get("operator") == OPERATOR]
    assert result["inputs"][conv["for_each"]] == ["mat-h1"]            # only the .hic matrix is walked
    assert result["steps"][0] is conv                                  # and it comes first
    assert steps["score"]["in"][CONVERTED] == [conv["id"] + ".matrix"]
    assert steps["score"]["in"]["matrix"] == "matrices"                # the consumer still names the whole input
    assert steps["call"]["in"].get(CONVERTED) is None                  # a step that reads no matrix is untouched


@pytest.mark.parametrize(("column", "balance", "normalization"), [
    ("juicer_kr_mult", "stored", "juicer"),
    ("juicer_scale_mult", "stored", "juicer"),
    ("juicer_vc_mult", "stored", "juicer"),
    ("juicer_gw_kr_mult", "stored", "juicer"),
    ("by_input", "stored", "juicer"),
    ("weight", "stored", "juicer"),
    ("weight", "ice", "ICE"),
])
def test_conversion_follows_the_consumers_bound_weight(env, column, balance, normalization):
    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    library.operators["score"].spec["params"]["weight"] = {
        "type": "string", "default": "weight", "converted_hic_weight": "juicer_gw_kr_mult",
    }
    query = library.queries["small"]
    query["parameters"]["column"] = {"type": "string", "default": "weight"}
    query["parameters"]["converted_balance"] = {"type": "string", "default": "stored", "choices": ["stored", "ice"]}
    query["steps"][0]["params"] = {"weight": "$column"}
    result = compile_query(library, dataset, store, "small", params={"column": column, "converted_balance": balance},
                           provide={"matrices": ["mat-h1"]})
    assert not result["errors"], result["errors"]
    [conv] = [s for s in result["steps"] if s.get("operator") == OPERATOR]
    assert conv["params"]["normalization"] == normalization
    assert bool(result["how"].get("ice_skipped")) == (normalization == "juicer")


def test_a_carried_weight_reader_shares_ice_only_for_the_maps_that_need_it(env):
    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    library.operators["score"].spec["params"]["weight"] = {"type": "string", "default": "weight"}
    store.add("mat-h2", "matrix", "h2", "Control", matrix_format="juicer_hic")
    inputs = {"all": ["mat-h1", "mat-h2"], "one": ["mat-h2"]}
    steps = [
        {"id": "kr", "operator": "score", "in": {"matrix": "all"}, "params": {"weight": "juicer_kr_mult"}},
        {"id": "ice", "operator": "score", "in": {"matrix": "one"}, "params": {"weight": "weight"}},
    ]
    out, extra = insert_by_type(library, steps, inputs, store, set(inputs))
    by_map = {tuple(extra[s["for_each"]][0]): (s["params"].get("normalization", "ICE"), s["id"] + ".matrix")
              for s in out if s.get("operator") == OPERATOR}
    assert {k: v[0] for k, v in by_map.items()} == {("mat-h1",): "juicer", ("mat-h2",): "ICE"}
    assert set(steps[0]["in"][CONVERTED]) == {v[1] for v in by_map.values()}
    assert steps[1]["in"][CONVERTED] == [by_map[("mat-h2",)][1]]


@pytest.mark.parametrize(("operator_name", "params", "mode"), [
    ("contact_ratio_track", {"method": "oci"}, "raw"),
    ("directionality_index", {}, "raw"),
    ("directionality_index", {"weight": "weight"}, "ICE"),
    ("cooler_region_matrix", {"normalization": "NONE"}, "raw"),
])
def test_shipped_raw_readers_do_not_request_ice(operator_name, params, mode):
    steps = [{"id": "read", "operator": operator_name, "in": {"matrix": "maps"}, "params": params}]
    out, _ = insert_by_type(shipped(), steps, {"maps": ["mat-h1"]}, _HicStore(), {"maps", "read"})
    [conv] = [s for s in out if s["operator"] == OPERATOR]
    assert conv["params"].get("normalization", "ICE") == mode


def test_an_ice_reader_skipped_by_a_precondition_does_not_trigger_ice(env):
    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    library.operators["score"].spec["params"]["weight"] = {"type": "string", "default": "weight"}
    conditional = deepcopy(library.operators["score"])
    conditional.spec["preconditions"] = [{"objects": ["matrix"], "at_least": 2, "otherwise": "skip"}]
    library.operators["conditional"] = conditional
    query = library.queries["small"]
    query["steps"][0]["params"] = {"weight": "juicer_kr_mult"}
    query["steps"].append({"id": "needs_two", "operator": "conditional", "in": ["matrices"]})
    query["outputs"]["optional"] = {"type": "track", "from": "needs_two"}
    result = compile_query(library, dataset, store, "small", provide={"matrices": ["mat-h1"]})
    assert not result["errors"], result["errors"]
    assert "needs_two" in result["skipped_steps"]
    [conv] = [s for s in result["steps"] if s.get("operator") == OPERATOR]
    assert conv["params"]["normalization"] == "juicer"


def test_a_hic_matrix_named_by_several_inputs_is_converted_by_one_step_once(env):
    """B3: one sample set bound under three input names gave three conversion steps (22 jobs for 8 files)."""
    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    store.add("mat-h2", "matrix", "h2", "Control", matrix_format="juicer_hic", normalizations=["KR"],
              binning={"bin_size": 25_000})
    inputs = {"matrices": ["mat-c1", "mat-h1", "mat-h2"], "reference_matrices": ["mat-h2", "mat-h1"], "qc": ["mat-h1"]}
    steps = [{"id": f"score_{ref}", "operator": "score", "in": {"matrix": ref}, "for_each": ref} for ref in inputs]
    out, extra = insert_by_type(library, deepcopy(steps), inputs, store, set(inputs))
    [conv] = [s for s in out if s.get("operator") == OPERATOR]
    [(name, (ids, sources))] = extra.items()
    assert conv["for_each"] == name and ids == ["mat-h1", "mat-h2"] and sources == list(inputs)
    assert all(s["in"][CONVERTED] == [conv["id"] + ".matrix"] for s in out if s is not conv)


@pytest.mark.parametrize(("weight", "balance", "mode"), [
    ("weight", "ice", "ICE"),
    ("weight", "stored", "juicer"),
    ("juicer_kr_mult", "stored", "juicer"),
])
def test_raw_and_weighted_consumers_share_one_conversion(env, weight, balance, mode):
    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    library.operators["score"].spec["params"]["weight"] = {"type": "string", "default": "weight"}
    raw = deepcopy(library.operators["score"])
    raw.spec["conversion_normalization"] = "raw"
    library.operators["raw_score"] = raw
    steps = [{"id": "raw", "operator": "raw_score", "in": {"matrix": "matrices"}},
             {"id": "weighted", "operator": "score", "in": {"matrix": "matrices"}, "params": {"weight": weight}}]
    out, extra = insert_by_type(library, steps, {"matrices": ["mat-h1"]}, store,
                                {"raw", "weighted", "matrices"}, values={"converted_balance": balance})
    [conv] = [s for s in out if s["operator"] == OPERATOR]
    assert conv["params"].get("normalization", "ICE") == mode
    assert extra[conv["for_each"]][0] == ["mat-h1"]
    assert all(s["in"][CONVERTED] == [conv["id"] + ".matrix"] for s in steps)


def test_a_script_step_reading_a_matrix_waits_for_the_conversion_unless_it_declares_it_reads_hic(env):
    """gap-fill 11-21: a script step got the .hic of a .hic-only sample and failed in cooler.Cooler(obj.uri) at run
    time, after compile passed; a script reads coolers unless it says otherwise, as an operator does."""
    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    inputs = {"matrices": ["mat-c1", "mat-h1"]}
    script = {"id": "mine", "script": "scripts/mine.py", "in": {"matrices": "matrices"},
              "inputs": {"matrices": {"type": "matrix", "count": {"min": 1}}}, "outputs": {"t": {"type": "matrix"}}}
    out, extra = insert_by_type(library, [deepcopy(script)], inputs, store, set(inputs))
    [conv] = [s for s in out if s.get("operator") == OPERATOR]
    assert out[-1]["in"][CONVERTED] == [conv["id"] + ".matrix"]
    assert list(extra.values())[0][0] == ["mat-h1"]
    native = {**deepcopy(script), "matrix_formats": ["cooler", "juicer_hic"]}
    out, extra = insert_by_type(library, [native], inputs, store, set(inputs))
    assert extra == {} and CONVERTED not in out[0]["in"]


def test_nothing_is_inserted_for_a_cooler_an_operator_that_reads_hic_or_a_library_without_the_converter(env):
    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    cooler_only = compile_query(library, dataset, store, "small", provide={"matrices": ["mat-c1"]})
    assert not cooler_only["errors"] and all(s.get("operator") != OPERATOR for s in cooler_only["steps"])
    assert all(CONVERTED not in s["in"] for s in cooler_only["steps"])

    library, dataset, store, _ = env
    with_hic(library, dataset, store, reads_hic=True)
    native = compile_query(library, dataset, store, "small", provide={"matrices": ["mat-h1"]})
    assert not native["errors"] and all(s.get("operator") != OPERATOR for s in native["steps"])

    del library.operators[OPERATOR]
    library.operators["score"].spec["matrix_formats"] = ["cooler"]
    refused = compile_query(library, dataset, store, "small", provide={"matrices": ["mat-h1"]})
    assert [e["what"] for e in refused["errors"]] == ["matrix format the operator does not read"]


def test_the_consumer_reads_the_converted_cooler_in_place_of_the_hic_matrix(env):
    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    store.add("cool-h1", "matrix", "h1", "Control", converted_from={"object_id": "mat-h1", "sha256": "x", "bin_size": 25_000})
    step = {"id": "score", "in": {"matrix": "matrices", CONVERTED: ["conv.matrix"]}, "for_each": "matrices"}
    bindings = {"matrices": ["mat-c1", "mat-h1"], "conv.matrix": ["cool-h1"]}
    assert bind_inputs(step, bindings, store, "mat-h1") == {"matrix": ["cool-h1"]}
    assert bind_inputs(step, bindings, store, "mat-c1") == {"matrix": ["mat-c1"]}   # a cooler stays itself
    plain = {"id": "score", "in": {"matrix": "matrices"}, "for_each": "matrices"}
    assert bind_inputs(plain, bindings, store, "mat-h1") == {"matrix": ["mat-h1"]}   # no conversion, no swap


# ---- the same swap for a layer stored as NaN, at the caller's request (rebalance_samples) ---------------------------

def with_store_nan(library, dataset, store):
    """The compile fixture with c1's 25 kb layer stored as NaN (Dataset.nan_weights), rebalance_matrix in the library,
    and a template that takes rebalance_samples."""
    for name in ("mat-c1", "mat-c2", "mat-k1"):
        store.get(name)["facts"]["binning"] = {"value": {"bin_size": 25_000}, "source": "data"}
    dataset.nan_weights = {("c1", 25_000): ["weight"]}
    library.operators[REBALANCE] = operator(
        {"matrix": {"type": "matrix", "count": 1}, "like": {"type": "matrix", "count": {"min": 0}}},
        {"matrix": {"type": "matrix"}}, {"chroms": {"type": "list[string]", "default": []}}, reads={"matrix": ["sample"]})
    library.operators[REBALANCE].spec["converts"] = shipped().operators[REBALANCE].spec["converts"]
    query = deepcopy(library.queries["small"])
    query["parameters"] = {"rebalance_samples": {"type": "list[sample]", "default": []}}
    return query


def test_a_sample_asked_to_rebalance_gets_one_rebalance_step_and_every_reader_of_its_layer_waits_for_it(env):
    library, dataset, store, _ = env
    query = with_store_nan(library, dataset, store)
    result = compile_query(library, dataset, store, query, params={"rebalance_samples": ["c1", "c2", "k1"]},
                           provide={"matrices": ["mat-c1", "mat-c2"]})
    assert not result["errors"], result["errors"]
    steps = {s["id"]: s for s in result["steps"]}
    [step] = [s for s in result["steps"] if s.get("operator") == REBALANCE]
    assert result["steps"][0] is step and result["inputs"][step["for_each"]] == ["mat-c1", "mat-c2"]   # the NaN layer and the named usable one
    assert steps["score"]["in"][CONVERTED] == [step["id"] + ".matrix"]
    notes = result["rebalance_notes"]
    assert notes[0].startswith("the stored balance of c1 at 25000 bp is unusable (the weight column weight has no finite value")
    assert "the engine rebalanced it with cooler balance defaults, keeping the final weights (--convergence-policy store_final)" in notes[0]
    assert notes[1].startswith("c2 is in rebalance_samples: the engine rebalanced its layer at 25000 bp")
    assert "k1, whose matrices this plan does not read: nothing rebalanced" in notes[2]


def test_cached_expected_is_checked_against_the_rebalanced_matrix(env):
    library, dataset, store, calls = env
    query = with_store_nan(library, dataset, store)
    query["steps"][1].update({"in": {"matrix": "matrices", "track": {"from": "score.track", "match": "sample"}},
                              "for_each": "matrices"})
    library.operators["call"].spec["inputs"]["matrix"] = {"type": "matrix", "count": 1}
    library.operators["call"].spec["checks"] = [{"check": "origin", "on": ["matrix", "track"]}]
    params = {"rebalance_samples": ["c1"]}
    provide = {"matrices": ["mat-c1"]}
    first = compile_query(library, dataset, store, query, params=params, provide=provide)
    assert not first["errors"], first["errors"]
    assert not calls
    rebalance, expected, _ = first["steps"]
    store.add("reb-c1", "matrix", "c1", "Control", source_matrices=["mat-c1"])
    store.add("expected-c1", "track", "c1", "Control", source_matrix="reb-c1")
    store.hits[reuse_key(library, store, rebalance, {"matrix": ["mat-c1"], "like": []})] = {"objects": ["reb-c1"]}
    store.hits[reuse_key(library, store, expected, {"matrix": ["reb-c1"]})] = {"objects": ["expected-c1"]}

    retry = compile_query(library, dataset, store, query, params=params, provide=provide)

    assert not retry["errors"], retry["errors"]
    assert [(name, objects) for name, objects, _ in calls] == [
        ("origin", {"matrix": ["reb-c1"], "track": ["expected-c1"]})]


def test_a_layer_with_usable_weights_gets_no_rebalance_step(env):
    library, dataset, store, _ = env
    query = with_store_nan(library, dataset, store)
    dataset.nan_weights = {}      # (a NaN layer is rebalanced without rebalance_samples: test_ifull_b2)
    result = compile_query(library, dataset, store, query, provide={"matrices": ["mat-c1", "mat-c2"]})
    assert not result["errors"] and all(s.get("operator") != REBALANCE for s in result["steps"])
    assert all(CONVERTED not in s["in"] for s in result["steps"]) and not result["rebalance_notes"]


def test_the_reader_takes_the_rebalanced_copy_and_a_conversion_still_swaps_by_converted_from_only(env):
    library, dataset, store, _ = env
    store.add("reb-c1", "matrix", "c1", "Control", source_matrices=["mat-c1"])
    sid = f"{REBALANCE}__rebalance_matrices"
    step = {"id": "score", "in": {"matrix": "matrices", CONVERTED: [f"{sid}.matrix"]}, "for_each": "matrices"}
    bindings = {"matrices": ["mat-c1", "mat-c2"], f"{sid}.matrix": ["reb-c1"]}
    assert bind_inputs(step, bindings, store, "mat-c1") == {"matrix": ["reb-c1"]}
    assert bind_inputs(step, bindings, store, "mat-c2") == {"matrix": ["mat-c2"]}
    # a conversion's output that also records source_matrices is swapped by converted_from, as before
    conv = {"id": "score", "in": {"matrix": "matrices", CONVERTED: ["conv.matrix"]}, "for_each": "matrices"}
    assert bind_inputs(conv, {"matrices": ["mat-c1"], "conv.matrix": ["reb-c1"]}, store, "mat-c1") == {"matrix": ["mat-c1"]}


def test_the_run_says_what_was_rebalanced_and_whether_it_converged():
    def identity(converged):
        return {"facts": {"sample": {"value": "c1"}, "binning": {"value": {"bin_size": 25_000}},
                          "weights": {"value": {"weight": {"converged": converged}}}}}
    assert rebalance_note(identity(True)).endswith("the engine rebalanced it with cooler balance defaults, store_final: weight converged true")
    assert rebalance_note(identity(False)).startswith("c1 at 25000 bp: the engine rebalanced it")
    assert rebalance_note(identity(False)).endswith("weight converged false")


def test_a_weight_column_cooler_reads_divisively_is_refused_at_plan_time(env):
    library, dataset, store, _ = env
    library.operators["score"].spec["params"]["weight"] = {"type": "string", "default": "weight"}
    for name in ("KR", "VC", "VC_SQRT", "SCALE"):
        query = deepcopy(library.queries["small"])
        query["steps"][0]["params"] = {"weight": name}
        result = compile_query(library, dataset, store, query, provide={"matrices": ["mat-c1"]})
        assert [e["where"] for e in result["errors"]] == ["steps.score.params.weight"], name
        assert "multiplies counts" in result["errors"][0]["hint"]
    store.add("mat-div", "matrix", "d1", "Control", weights={"w": {"divisive_weights": True}, "weight": {}})
    query = deepcopy(library.queries["small"])
    query["steps"][0]["params"] = {"weight": "w"}
    flagged = compile_query(library, dataset, store, query, provide={"matrices": ["mat-div"]})
    assert [e["where"] for e in flagged["errors"]] == ["steps.score.params.weight"]
    query["steps"][0]["params"] = {"weight": "weight"}
    assert not compile_query(library, dataset, store, query, provide={"matrices": ["mat-div"]})["errors"]


def test_only_a_step_that_takes_a_weight_parameter_is_checked():
    assert weight_refusals({"params": {}}, {"weight": "KR"}, []) == []
    assert weight_refusals({"params": {"weight": {}}}, {"weight": "weight"}, []) == []
    assert weight_refusals({"params": {"weight": {}}}, {"weight": "SCALE"}, [])


# ---- the reuse key and the store shared by workspaces ---------------------------------------------------------------

def step_of(version="v1", normalization="ICE"):
    return {"version": version, "params": {"normalization": normalization}}


def test_the_store_key_is_converter_version_hic_content_bin_size_and_normalization_only():
    base = store_key(step_of(), "sha256:aa", 100000)
    assert base == store_key(step_of(), "sha256:aa", 100000)
    for changed in (store_key(step_of("v2"), "sha256:aa", 100000), store_key(step_of(), "sha256:bb", 100000),
                    store_key(step_of(), "sha256:aa", 25000), store_key(step_of(normalization="KR"), "sha256:aa", 100000)):
        assert changed != base


def test_the_workspace_reuse_key_follows_the_hic_content_and_the_sample_the_object_will_carry(tmp_path):
    library = shipped()
    version = library.operators[OPERATOR].version
    step = {"operator": OPERATOR, "version": version, "code": "c", "runtime": "r", "execution": {"mode": "host"}, "params": {"normalization": "ICE"},
            "spec": library.operators[OPERATOR].spec}

    def key(sample, digest, n):
        store = Store(tmp_path / f"ws{n}")
        oid = store.register({"object_id": "mat-1", "type": "matrix", "content": {
            "hash": digest, "files": [], "external": {"path": str(tmp_path / "x.hic")}},
            "facts": {"sample": {"value": sample, "source": "declared"},
                      "reference": {"value": {"assembly": "synth1", "chroms": []}, "source": "data"},
                      "binning": {"value": {"bin_size": BIN}, "source": "data"},
                      "matrix_format": {"value": "juicer_hic", "source": "declared"}},
            "unknown": {}, "label": {"origin": "dataset", "checks": None}, "provenance": {}})
        return reuse_key(library, store, step, {"matrix": [oid]})

    assert key("A", "sha256:one", 1) == key("A", "sha256:one", 2)       # another workspace, same .hic: the same key
    assert key("A", "sha256:one", 3) != key("A", "sha256:two", 4)       # other bytes: another conversion


def test_a_stored_conversion_is_read_back_whole_taken_for_the_other_workspaces_hic_and_never_half_written(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "converted.cool").write_bytes(b"cool bytes")
    (data / "conversion.json").write_text("{}")
    facts = {"normalization": "ICE", "members": ["A", "B"], "converted_from": {"object_id": "mat-first", "sha256": "s", "bin_size": 1}}
    store = ConversionStore(tmp_path / "shared")
    store.put("sha256:abcdef", data, "converted.cool", facts, {"sum": 3})
    other = {"facts": {"members": {"value": ["X"], "source": "declared"}}}
    main, found, stats, files = store.find("sha256:abcdef", "mat-second", other)
    assert main == "converted.cool" and stats == {"sum": 3} and sorted(files) == ["conversion.json", "converted.cool"]
    assert found["converted_from"] == {"object_id": "mat-second", "sha256": "s", "bin_size": 1}   # this workspace's .hic
    assert found["members"] == ["X"] and found["normalization"] == "ICE"                           # this dataset's lineage
    assert store.find("sha256:other", "mat-second", other) is None
    files["converted.cool"].write_bytes(b"changed")                                                # a damaged entry is no entry
    assert store.find("sha256:abcdef", "mat-second", other) is None


def test_the_receipt_line_and_the_methods_text_name_the_conversion():
    ident = lambda facts, content="sha256:hic": {"content": {"hash": content}, "facts": {k: {"value": v} for k, v in facts.items()}}
    objects = {"mat-hic": ident({}), "mat-cool": ident({
        "sample": "S1", "normalization": "ICE", "converted_from": {"object_id": "mat-hic", "bin_size": BIN},
        "converter": {"tool": "hictk", "version": "2.2.0", "balance_tool": "cooler", "balance_version": "0.9.3",
                      "image": "custardpy-3.6.1", "image_digest": "sha256:img"}})}
    store = SimpleNamespace(get=objects.__getitem__)
    rows = [{"operator": OPERATOR, "status": "completed", "inputs": {"matrix": ["mat-hic"]}, "outputs": ["mat-cool"]},
            {"operator": "other", "status": "completed", "inputs": {}, "outputs": []}]
    [line] = receipt_rows(store, rows)
    assert line["sample"] == "S1" and line["bin_size"] == BIN and line["from"] == {"object_id": "mat-hic", "sha256": "sha256:hic"}
    assert line["to"] == "mat-cool" and line["tool"] == "hictk 2.2.0" and line["image"] == "sha256:img"
    assert line["normalization"] == "ICE"
    assert methods_lines([line]) == ["S1: converted from .hic with hictk 2.2.0 (ICE, cooler balance defaults)"]


# ---- the operator and the executor, on a stand-in image ---------------------------------------------------------------

FAKE_APPTAINER = '''#!{python}
import json, os, sys
import cooler, h5py, numpy as np, pandas as pd
argv = sys.argv[1:]
cmd = argv[argv.index({image!r}) + 1:]
tool = os.path.basename(cmd[0])
if tool == 'hictk' and cmd[1] == '--version':
    print('hictk-v2.2.0-bioconda')
elif tool == 'cooler' and cmd[1] == '--version':
    print('cooler, version 0.9.3')
elif tool == 'python' and cmd[1] == '-I':
    # the balance: balance_ordered.py <cooler> <processes>, run in this interpreter (cooler and multiprocess are here);
    # small chunks, so a map has several of them to spread over the processes
    import importlib.util
    spec = importlib.util.spec_from_file_location('balance_ordered', cmd[2])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert len(cmd) == 5, cmd
    if procs := os.environ.get('FAKE_BALANCE_PROCS'):
        assert cmd[-1] == procs, cmd
    module.balance(cmd[-2], int(cmd[-1]), max_iters=int(os.environ.get('FAKE_MAX_ITERS', '200')), chunksize=256)
    if os.environ.get('FAKE_NUDGE'):                                  # one weight one ulp off
        with h5py.File(cmd[-2], 'r+') as f:
            weight = f['bins/weight'][:]
            weight[np.flatnonzero(np.isfinite(weight))[0]] = np.nextafter(weight[np.isfinite(weight)][0], 2.0)
            f['bins/weight'][:] = weight
elif tool == 'python':
    json.dump(json.loads(os.environ.get('FAKE_HIC_LISTS', '["KR", "SCALE", "VC", "VC_SQRT", "GW_KR"]')), open(cmd[-1], 'w'))
elif tool == 'hictk':
    resolution, out = int(cmd[cmd.index('-r') + 1]), cmd[-1]
    assert cmd[1] == 'convert' and 'ALL' not in cmd, cmd
    names = ['chrA', 'chrB']
    sizes = [30, 20]
    bins = pd.concat([pd.DataFrame({{'chrom': c, 'start': np.arange(n) * resolution, 'end': (np.arange(n) + 1) * resolution}})
                      for c, n in zip(names, sizes)], ignore_index=True)
    bins['chrom'] = pd.Categorical(bins.chrom, categories=names)
    n = len(bins)
    i, j = np.triu_indices(n)
    near = np.rint(300 / (1 + np.abs(i - j))).astype(int)
    count = np.where(bins.chrom.cat.codes.to_numpy()[i] == bins.chrom.cat.codes.to_numpy()[j], near, np.maximum(near // 30, 1))
    keep = count > 0
    if os.environ.get('FAKE_COPY_VECTORS', '1') == '1':
        rng = np.random.default_rng(1)
        kr = rng.uniform(0.6, 1.6, n)
        kr[3] = np.nan
        bins['KR'], bins['SCALE'] = kr, rng.uniform(0.6, 1.6, n)
        bins['VC'], bins['VC_SQRT'] = rng.uniform(1.0, 3.0, n), rng.uniform(1.0, 2.0, n)
        # a Juicer 1 .hic also lists genome-wide and inter-chromosomal vectors; hictk copies them all
        bins['GW_KR'] = np.linspace(0.5, 2, n)
        bins.loc[[3, 35], 'GW_KR'] = [0, np.nan]
        for name in ('GW_VC', 'INTER_KR', 'INTER_VC'):
            bins[name] = rng.uniform(0.6, 1.6, n)
    cooler.create_cooler(out, bins, pd.DataFrame({{'bin1_id': i[keep], 'bin2_id': j[keep], 'count': count[keep]}}),
                         ordered=True, columns=['count'], dtypes={{'count': int}})
    with h5py.File(out, 'r+') as f:
        if os.environ.get('FAKE_STAMP'):
            f.attrs['creation-date'] = os.environ['FAKE_STAMP']      # what the writers stamp with the time they ran
        for name in ('KR', 'SCALE', 'VC', 'VC_SQRT', 'GW_KR', 'GW_VC', 'INTER_KR', 'INTER_VC'):
            if name in f['bins']:
                f['bins'][name].attrs['divisive_weights'] = 1
else:
    sys.exit('unknown command ' + str(cmd))
'''

CONSUME = '''
import cooler
from hicagent.schema import StepOutput
def run(ctx, inputs, params):
    (obj,) = inputs["matrix"]
    clr = cooler.Cooler(str(obj.path))
    path = ctx.staging / "out.txt"
    path.write_text(f"{obj.facts.get('sample')} {int(clr.info['sum'])} {sorted(clr.bins().columns)}")
    return StepOutput(files={"out": path}, facts={"out": {}}, stats={"columns": sorted(clr.bins().columns)})
'''


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    monkeypatch.setenv("HICAGENT_SCRATCH", str(tmp_path / "scratch"))
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "2")
    image = tmp_path / "x.sif"
    image.write_bytes(b"12345")
    fake = tmp_path / "apptainer"
    fake.write_text(FAKE_APPTAINER.format(python=sys.executable, image=str(image)))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr("hicagent.container.APPTAINER", str(fake))
    real = shipped().operators[OPERATOR]
    container = ContainerRun(str(image), 5, real.container.commands, real.container.memory, registration="custardpy-3.6.1",
                             digest="sha256:" + "d" * 64)
    return SimpleNamespace(tmp=tmp_path, operator=Operator(real.spec, real.run, real.version, OPERATOR, container=container))


def workspace(stand_in, name):
    """(library, store, plan, hic id): a workspace holding one cooler sample and one sample with only a .hic."""
    tmp = stand_in.tmp
    consumer = tmp / "consume.py"
    consumer.write_text(CONSUME)
    run = executor._load_run(consumer)
    types = {"matrix": {"prefix": "mat", "storage": "cooler"}, "toy": {"prefix": "toy", "storage": "text"}}
    library = SimpleNamespace(root=tmp, version="library-1", references={}, checks={}, types=types, images={},
                              operators={OPERATOR: stand_in.operator,
                                         "consume": Operator({}, run, "consume-1")})
    store = Store(tmp / name)
    hic = tmp / "sample.hic"
    hic.write_bytes(HIC_BYTES)
    declared = {"sample": "S1", "condition": "Control", "replicate": 1, "matrix_format": "juicer_hic",
                "normalizations": ["KR", "SCALE", "VC", "VC_SQRT"], "members": ["S1"]}
    facts = {k: {"value": v, "source": "declared"} for k, v in declared.items()}
    facts.update(reference={"value": {"assembly": "synth1", "chroms": [["chrA", 3_000_000], ["chrB", 2_000_000]], "lengths": "exact"}, "source": "data"},
                 binning={"value": {"bin_size": BIN, "digest": "d"}, "source": "data"})
    oid = store.register({"object_id": "mat-hic", "type": "matrix", "content": {
        "hash": "sha256:" + "b" * 64, "files": [], "external": {"path": str(hic), "internal": f"hic:{BIN}"}},
        "facts": facts, "unknown": {}, "label": {"origin": "dataset", "checks": None}, "provenance": {}})
    spec = {"inputs": {"matrix": {"type": "matrix"}}, "outputs": {"out": {"type": "toy"}}, "reads_facts": {"matrix": ["sample"]}}
    convert = {"id": "hic_to_cooler__hic_matrices", "operator": OPERATOR, "in": {"matrix": "hic_matrices"}, "for_each": "hic_matrices",
               "params": {"normalization": "ICE"}, "version": stand_in.operator.version, "code": "c", "runtime": "r", "spec": stand_in.operator.spec}
    read = {"id": "consume", "operator": "consume", "in": {"matrix": "matrices", CONVERTED: ["hic_to_cooler__hic_matrices.matrix"]},
            "for_each": "matrices", "params": {}, "version": "consume-1", "code": "c", "runtime": "r", "spec": spec}
    plan = {"query": {"name": "test", "status": "reviewed", "version": "q"}, "params": {}, "param_sources": {},
            "inputs": {"matrices": [oid], "hic_matrices": [oid]}, "steps": [convert, read],
            "outputs": {"result": {"from": "consume", "type": "toy"}}, "checks": [], "errors": [], "needs": [],
            "how": {"samples": {}, "params": [], "steps": {"total": 2, "skipped_by_provided": 0}}}
    return library, store, plan, oid


def execute(library, store, plan):
    run_id, _ = store.new_run()
    return executor.execute(library, store, plan, {"run_id": run_id})


def test_raw_conversion_preserves_counts_and_skips_balancing(stand_in):
    library, store, plan, _ = workspace(stand_in, "ws")
    plan["steps"][0]["params"]["normalization"] = "raw"
    receipt = execute(library, store, plan)
    assert receipt["status"] == "completed", receipt["errors"]
    conversion = receipt["conversions"][0]
    clr = cooler.Cooler(str(store.resolve(conversion["to"]).path))
    assert list(clr.bins().columns) == ["chrom", "start", "end"]
    assert int(clr.pixels()[:]["count"].sum()) == int(clr.info["sum"]) > 0
    assert conversion["normalization"] == "raw"
    assert "balance_tool" not in conversion


def test_conversion_uses_granted_cores_and_preserves_the_balanced_map(stand_in, monkeypatch):
    maps = []
    for procs in (1, 4):
        monkeypatch.setenv("HICAGENT_MAX_PROCS", str(procs))
        monkeypatch.setenv("FAKE_BALANCE_PROCS", str(procs))
        library, store, plan, _ = workspace(stand_in, f"ws-{procs}")
        receipt = execute(library, store, plan)
        assert receipt["status"] == "completed", receipt["errors"]
        conversion = next(row for row in receipt["steps"] if row["operator"] == OPERATOR)
        assert conversion["nproc"] == procs
        maps.append(cooler.Cooler(str(store.resolve(conversion["outputs"][0]).path)))

    serial, parallel = maps
    pd.testing.assert_frame_equal(serial.pixels()[:], parallel.pixels()[:], check_exact=True)
    bins_serial, bins_parallel = serial.bins()[:], parallel.bins()[:]
    pd.testing.assert_frame_equal(bins_serial.drop(columns="weight"), bins_parallel.drop(columns="weight"),
                                  check_exact=True)
    assert np.isfinite(bins_serial["weight"]).any()
    # the ordered map: the same bits at one process and at four, not a rounding apart
    np.testing.assert_array_equal(bins_serial["weight"].to_numpy(), bins_parallel["weight"].to_numpy())


@pytest.mark.parametrize("has_gw_kr", [True, False])
def test_the_converter_carries_reciprocals_only_for_listed_kr_vectors(stand_in, monkeypatch, has_gw_kr):
    if not has_gw_kr:
        monkeypatch.setenv("FAKE_HIC_LISTS", '["KR", "SCALE", "VC", "VC_SQRT"]')
    library, store, plan, hic = workspace(stand_in, "ws")
    receipt = execute(library, store, plan)
    assert receipt["status"] == "completed", receipt["errors"]
    conv = next(r for r in receipt["steps"] if r["id"].startswith("hic_to_cooler"))
    read = next(r for r in receipt["steps"] if r["id"] == "consume")
    cool_id = conv["outputs"][0]
    assert read["inputs"]["matrix"] == [cool_id]                       # the consumer read the converted cooler
    identity = store.get(cool_id)
    facts = {k: v["value"] for k, v in identity["facts"].items()}
    assert facts["matrix_format"] == "cooler" and facts["normalization"] == "ICE"
    assert facts["converted_from"] == {"object_id": hic, "sha256": "sha256:" + "b" * 64, "bin_size": BIN}
    assert facts["converter"]["tool"] == "hictk" and facts["converter"]["version"] == "2.2.0"
    assert facts["converter"]["image_digest"] == "sha256:" + "d" * 64
    assert facts["weights"]["weight"]["mad_max"] == 5 and facts["weights"]["weight"]["ignore_diags"] == 2
    assert facts["sample"] == "S1" and facts["members"] == ["S1"] and facts["binning"]["bin_size"] == BIN
    clr = cooler.Cooler(str(store.resolve(cool_id).path))
    carried = ["juicer_scale_mult", "juicer_kr_mult"] + (["juicer_gw_kr_mult"] if has_gw_kr else []) + ["juicer_vc_mult"]
    assert set(clr.bins().columns) == {"chrom", "end", "start", "weight", *carried}
    assert set(facts["weights"]) == {"weight"} and set(facts["carried_weights"]) == set(carried)
    for column in carried:
        assert weight_refusals({"params": {"weight": {}}}, {"weight": column}, [identity]) == []
    with h5py.File(store.resolve(cool_id).path) as handle:
        assert not handle["bins/weight"].attrs.get("divisive_weights", False)      # cooler writes False; multiplicative
        assert "divisive_weights" not in handle["bins/juicer_kr_mult"].attrs
        if has_gw_kr:
            attrs = handle["bins/juicer_gw_kr_mult"].attrs
            assert attrs["convention"] == "multiplicative: balanced = raw * v_i * v_j"
            assert attrs["derived_from"] == "Juicer GW_KR vector, 1/GW_KR"
            assert "divisive_weights" not in attrs
            assert facts["carried_weights"]["juicer_gw_kr_mult"]["derived_from"] == attrs["derived_from"]
    # the carried vector is the multiplicative reciprocal: NaN where KR was NaN, 1/KR elsewhere
    kr = np.random.default_rng(1).uniform(0.6, 1.6, 50)
    mult = clr.bins()["juicer_kr_mult"][:].to_numpy()
    assert np.isnan(mult[3]) and np.allclose(np.delete(mult, 3), 1 / np.delete(kr, 3))
    if has_gw_kr:
        expected = 1 / np.linspace(0.5, 2, 50)
        expected[[3, 35]] = np.nan
        np.testing.assert_allclose(clr.bins()["juicer_gw_kr_mult"][:], expected)
    assert np.isfinite(clr.bins()["weight"][:]).any()
    assert len(receipt["conversions"]) == 1
    line = receipt["conversions"][0]
    assert line["from"] == {"object_id": hic, "sha256": "sha256:" + "b" * 64} and line["to"] == cool_id
    assert line["tool"] == "hictk 2.2.0" and line["normalization"] == "ICE" and line["image"] == "sha256:" + "d" * 64
    assert line["carried_weights"] == carried
    assert methods_lines([line])[0].endswith(", ".join(carried))
    # a second run in the same workspace reuses both steps
    again = execute(library, store, plan)
    assert [r["reused_from"] is not None for r in again["steps"]] == [True, True]
    assert again["conversions"][0]["to"] == cool_id


def test_a_per_sample_output_of_a_converted_map_carries_what_the_dataset_says_of_the_sample(stand_in):
    library, store, plan, hic = workspace(stand_in, "ws")
    receipt = execute(library, store, plan)
    assert receipt["status"] == "completed", receipt["errors"]
    read = next(r for r in receipt["steps"] if r["id"] == "consume")
    assert read["inputs"]["matrix"] != [hic]                           # the step read the converted cooler, not the .hic
    out = store.get(read["outputs"][0])
    said = store.get(hic)["facts"]
    for name in ("sample", "condition", "replicate"):                  # as it would for a sample registered as a cooler
        assert out["facts"][name] == said[name], name
    assert "sample" not in out["unknown"]


def test_a_converted_map_whose_balance_does_not_converge_keeps_its_final_weights_and_says_so(stand_in, monkeypatch):
    """D114 for the .hic conversion (as rebalance_matrix and merge_replicates): cooler balance that stops at its
    iteration limit (store_final) leaves finite weights; the step keeps them, records converged false and names the
    sample in a Data: line, and the consumer runs; it used to make the map unavailable."""
    monkeypatch.setenv("FAKE_MAX_ITERS", "1")
    library, store, plan, _ = workspace(stand_in, "ws-slow")
    receipt = execute(library, store, plan)
    assert receipt["status"] == "completed" and not receipt.get("unavailable"), receipt.get("unavailable")
    conv = next(r for r in receipt["steps"] if r["id"].startswith("hic_to_cooler"))
    assert next(r for r in receipt["steps"] if r["id"] == "consume")["inputs"]["matrix"] == conv["outputs"]
    facts = {k: v["value"] for k, v in store.get(conv["outputs"][0])["facts"].items()}
    assert facts["weights"]["weight"]["converged"] is False
    assert np.isfinite(cooler.Cooler(str(store.resolve(conv["outputs"][0]).path)).bins()["weight"][:]).any()
    (note,) = [n for n in receipt["dataset_notes"] if "did not converge" in n]
    assert "S1" in note and "final weights" in note


@pytest.mark.parametrize("listed", ["KR", "SCALE"])
def test_the_converter_fails_when_the_hic_lists_a_stored_vector_and_none_was_copied(stand_in, monkeypatch, listed):
    monkeypatch.setenv("FAKE_COPY_VECTORS", "0")
    monkeypatch.setenv("FAKE_HIC_LISTS", json.dumps([listed, "VC"]))
    library, store, plan, _ = workspace(stand_in, "ws")
    receipt = execute(library, store, plan)
    assert receipt["status"] == "failed"
    column = {"KR": "juicer_kr_mult", "SCALE": "juicer_scale_mult"}[listed]
    assert f"lists a {listed} vector" in receipt["errors"][0]["what"] and column in receipt["errors"][0]["what"]


def test_a_hic_without_kr_gets_the_weight_only(stand_in, monkeypatch):
    monkeypatch.setenv("FAKE_HIC_LISTS", '["VC_SQRT"]')
    library, store, plan, _ = workspace(stand_in, "ws")
    receipt = execute(library, store, plan)
    assert receipt["status"] == "completed", receipt["errors"]
    cool_id = next(r for r in receipt["steps"] if r["id"].startswith("hic_to_cooler"))["outputs"][0]
    assert sorted(cooler.Cooler(str(store.resolve(cool_id).path)).bins().columns) == ["chrom", "end", "start", "weight"]


def test_a_second_workspace_copies_the_stored_conversion_instead_of_balancing_again(stand_in, monkeypatch):
    monkeypatch.setenv("HICAGENT_CONVERSION_STORE", str(stand_in.tmp / "shared"))
    first = workspace(stand_in, "ws1")
    receipt = execute(*first[:3])
    assert receipt["status"] == "completed", receipt["errors"]
    stored = list((stand_in.tmp / "shared").rglob("entry.json"))
    assert len(stored) == 1
    first_cooler = store_path(first[1], receipt)
    # the stand-in image is now broken: a second workspace has to take the conversion from the store
    monkeypatch.setattr("hicagent.container.APPTAINER", "/nonexistent/apptainer")
    second = workspace(stand_in, "ws2")
    # the plan says the job will be copied from the store (B1: plan_only said 0 reused and nothing restored)
    from hicagent.compiler import _content_stores, _kept_elsewhere
    from hicagent_config import Config
    library2, store2, plan2, hic2 = second
    step = plan2["steps"][0]
    assert _kept_elsewhere(_content_stores(Config()), store2, step, {"matrix": [hic2]}, "unused")
    monkeypatch.setenv("HICAGENT_CONVERSION_STORE", str(stand_in.tmp / "empty"))
    assert not _kept_elsewhere(_content_stores(Config()), store2, step, {"matrix": [hic2]}, "unused")
    monkeypatch.setenv("HICAGENT_CONVERSION_STORE", str(stand_in.tmp / "shared"))
    again = execute(*second[:3])
    assert again["status"] == "completed", again["errors"]
    conv = next(r for r in again["steps"] if r["id"].startswith("hic_to_cooler"))
    assert conv["conversion_store"] and conv["reused_from"] is None
    # the receipt says it was reused, and from where (B1: it said reused=false)
    assert again["conversions"][0]["reused"] is True and again["conversions"][0]["reused_from"] == "conversion_store"
    assert again["how"]["steps"]["restored_from_store"] == 1
    assert receipt["conversions"][0]["reused"] is False and receipt["conversions"][0]["reused_from"] is None
    second_cooler = store_path(second[1], again)
    assert second_cooler.read_bytes() == first_cooler.read_bytes()      # the same bytes
    assert again["conversions"][0]["from"]["object_id"] == "mat-hic"


@pytest.mark.parametrize("first_mode", ["juicer", "ICE"])
def test_ice_and_carried_conversions_use_distinct_workspace_and_shared_cache_entries(stand_in, monkeypatch, first_mode):
    from hicagent.library.load import module_at

    monkeypatch.setenv("HICAGENT_CONVERSION_STORE", str(stand_in.tmp / "shared"))
    monkeypatch.setenv("FAKE_MAX_ITERS", "1")
    library, store, plan, _ = workspace(stand_in, "ws")
    cards = module_at(SET / "tools/cards.py")
    modes = [first_mode, "ICE" if first_mode == "juicer" else "juicer"]
    keys = set()
    for mode in modes:
        plan["steps"][0]["params"]["normalization"] = mode
        receipt = execute(library, store, plan)
        assert receipt["status"] == "completed", receipt["errors"]
        [conversion] = receipt["conversions"]
        assert conversion["reused"] is False and conversion["normalization"] == mode
        assert ("balance_tool" in conversion) == (mode == "ICE")
        clr = cooler.Cooler(str(store_path(store, receipt)))
        facts = store.get(conversion["to"])["facts"]
        assert ("weights" in facts) == ("weight" in clr.bins().columns) == (mode == "ICE")
        np.testing.assert_allclose(clr.bins()["juicer_kr_mult"][:],
                                   1 / np.where(np.arange(50) == 3, np.nan,
                                                np.random.default_rng(1).uniform(0.6, 1.6, 50)))
        if mode == "ICE":
            assert np.isfinite(clr.bins()["weight"][:]).any()
        assert bool(cards._balance_lines(receipt)) == (mode == "ICE")
        keys.add(receipt["steps"][0]["reuse_key"])
    assert len(keys) == 2

    monkeypatch.setattr("hicagent.container.APPTAINER", "/nonexistent/apptainer")
    library, store, plan, _ = workspace(stand_in, "ws2")
    for mode in modes:
        plan["steps"][0]["params"]["normalization"] = mode
        copied = execute(library, store, plan)
        assert copied["status"] == "completed", copied["errors"]
        [conversion] = copied["conversions"]
        assert conversion["normalization"] == mode and conversion["reused_from"] == "conversion_store"
        assert ("weight" in cooler.Cooler(str(store_path(store, copied))).bins().columns) == (mode == "ICE")


def store_path(store, receipt):
    cool_id = next(r for r in receipt["steps"] if r["id"].startswith("hic_to_cooler"))["outputs"][0]
    return store.resolve(cool_id).path


# ---- compartment_call: the method decides (by-use batch 3: compartment_method auto retired) ---------------------------

class _HicStore:
    """Every object is a .hic matrix (what planner.converters asks of the store)."""
    def get(self, object_id):
        return {"type": "matrix", "facts": {"matrix_format": {"value": "juicer_hic"}}}


def test_compartment_call_converts_a_hic_only_sample_under_cooltools_and_reads_it_natively_under_custardpy():
    library = shipped()
    op = library.operators["compartment_call"]
    assert op.for_params({"method": "cooltools"}).spec["matrix_formats"] == ["cooler"]
    assert "juicer_hic" in op.for_params({"method": "custardpy_juicer"}).spec["matrix_formats"]
    assert op.for_params({}).spec["matrix_formats"] == ["cooler"]            # the operator default is cooltools; no method `auto`
    assert "auto" not in op.methods
    for method, converted in (("cooltools", True), ("custardpy_juicer", False)):
        steps = [{"id": "pc1", "operator": "compartment_call", "in": {"matrix": "matrices"}, "for_each": "matrices",
                  "params": {"method": method}}]
        out, extra = insert_by_type(library, steps, {"matrices": ["mat-h1"]}, _HicStore(), {"matrices", "pc1"})
        assert any(s.get("operator") == OPERATOR for s in out) is converted, (method, out)
        assert bool(extra) is converted


def test_cards_identify_the_chromosomes_on_unconverged_converted_weights(stand_in, monkeypatch):
    from hicagent.library.load import module_at
    from tests.helpers.library import SET

    monkeypatch.setenv('FAKE_MAX_ITERS', '1')
    library, store, plan, _ = workspace(stand_in, "ws-unconverged")
    receipt = execute(library, store, plan)
    assert receipt['status'] == 'completed', receipt['errors']
    module = module_at(SET / 'tools/cards.py')
    for completed in (receipt, execute(library, store, plan)):
        trust = module._balance_lines(completed)
        assert any(all(text in line for text in ('S1', 'chrA', 'chrB', 'did not converge', str(BIN))) for line in trust)


def test_cached_conversion_replaces_source_for_loop_expected_in_preview_and_runtime(env, monkeypatch):
    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    library.types['expected_table'] = {}
    library.checks['loop_expected_matches'] = shipped().checks['loop_expected_matches']
    monkeypatch.setattr('hicagent.checks.run_check', run_registered_check)
    library.operators['score'].spec['inputs']['expected'] = {'type': 'expected_table'}
    library.operators['score'].spec['checks'] = [{'check': 'loop_expected_matches', 'on': ['matrix', 'expected']}]
    library.operators['score'].spec['params'].update(weight={'type': 'string', 'default': 'weight'},
                                                      view={'type': 'string', 'default': 'chromosomes'})
    store.add('mat-converted', 'matrix', 'h1', 'Control', matrix_format='cooler',
              converted_from={'object_id': 'mat-h1'}, weights={'weight': {'ignore_diags': 2}},
              binning={'bin_size': 25_000})
    store.add('exp-cached', 'expected_table', 'h1', 'Control', source_matrix='mat-converted',
              weight_column='weight', view='chromosomes', ignore_diags=2)
    store.identities['mat-h1']['facts']['normalizations'] = {'value': [], 'source': 'declared'}
    query = deepcopy(library.queries['small'])
    query['inputs']['expected'] = {'type': 'expected_table'}
    query['steps'][0]['in'] = {'matrix': 'matrices', 'expected': 'expected'}
    provided = {'matrices': ['mat-h1'], 'expected': ['exp-cached']}
    first = compile_query(library, dataset, store, query, provide=provided)
    conversion = next(step for step in first['steps'] if step['operator'] == OPERATOR)
    key = reuse_key(library, store, conversion, {'matrix': ['mat-h1']})
    store.hits[key] = {'objects': ['mat-converted']}
    cached = compile_query(library, dataset, store, query, provide=provided)
    [preview] = [check for check in cached['checks'] if check['check'] == 'loop_expected_matches']
    assert preview['result'] == 'pass' and len(preview['verdicts']) == 4
    score = next(step for step in cached['steps'] if step['id'] == 'score')
    bound = bind_inputs(score, {**provided, conversion['id'] + '.matrix': ['mat-converted']}, store, 'mat-h1')
    runtime = run_registered_check(library, 'loop_expected_matches', bound, score['params'], store)
    assert runtime['verdicts'] == preview['verdicts']
    store.identities['exp-cached']['facts']['source_matrix']['value'] = 'mat-other'
    assert run_registered_check(library, 'loop_expected_matches', bound, score['params'], store)['result'] == 'mismatch'


def converted_id(stand_in, name, monkeypatch, **env):
    for key, value in env.items():
        monkeypatch.setenv(key, str(value))
    library, store, plan, _ = workspace(stand_in, name)
    receipt = execute(library, store, plan)
    assert receipt["status"] == "completed", receipt["errors"]
    conversion = next(row for row in receipt["steps"] if row["operator"] == OPERATOR)
    return store, conversion["outputs"][0]


def test_the_same_conversion_and_balance_run_twice_is_one_object(stand_in, monkeypatch):
    """Byte-identical reproducibility of a balanced cooler: the same conversion and balance give the same weights at any
    number of cores (the ordered map), and the object id follows the content, not the time the writers stamped on the file:
    two runs with a different creation-date (and different HDF5 object-header times) are one object."""
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "4")
    first_store, first = converted_id(stand_in, "ws-a", monkeypatch, FAKE_STAMP="2026-11-23T01:00:00")
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "1")
    second_store, second = converted_id(stand_in, "ws-b", monkeypatch, FAKE_STAMP="2026-11-23T05:59:59")
    assert first == second
    paths = [store.resolve(oid).path for store, oid in ((first_store, first), (second_store, second))]
    stamps = []
    for path in paths:
        with h5py.File(path, "r") as handle:
            stamps.append(handle.attrs["creation-date"])
    assert stamps == ["2026-11-23T01:00:00", "2026-11-23T05:59:59"]        # the files do differ, in the stamp only
    assert paths[0].read_bytes() != paths[1].read_bytes()
    identity = first_store.get(first)
    record = next(f for f in identity["content"]["files"] if f["path"].endswith(".cool"))
    assert record["hash"].startswith("sha256:") and record["content"].startswith("cooler-content-v1:")
    assert not any("content" in f for f in identity["content"]["files"] if not f["path"].endswith(".cool"))
    from hicagent.earlier_objects import content_problem
    assert content_problem(first_store, first, identity) is None


def test_a_converted_cooler_that_differs_in_one_weight_is_another_object(stand_in, monkeypatch):
    _, first = converted_id(stand_in, "ws-a", monkeypatch, FAKE_STAMP="2026-11-23T01:00:00")
    _, same = converted_id(stand_in, "ws-b", monkeypatch)
    _, nudged = converted_id(stand_in, "ws-c", monkeypatch, FAKE_NUDGE="1")
    assert first == same and nudged != first


# ---- L37: converted .hic keeps the file's stored converged vector (synthetic .hic fixtures) ---------------------------

def _stored_vector_env(env, tmp_path, *, vectors, values, res=100_000, chroms=(('chr1', 400_000), ('chr2', 300_000)),
                       query_chroms=None, extra_samples=()):
    """Compile environment with one (or more) synthetic .hic files written via write_hic and a weight-reading consumer."""
    from tests.helpers.hic_file import write_hic
    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    library.operators["score"].spec["params"]["weight"] = {"type": "string", "default": "weight"}
    library.operators["score"].spec["params"]["chroms"] = {"type": "list[string]", "default": []}
    query = deepcopy(library.queries["small"])
    query["parameters"]["converted_balance"] = {"type": "string", "default": "stored", "choices": ["stored", "ice"]}
    query["parameters"]["chroms"] = {"type": "list[string]", "default": list(query_chroms or [])}
    query["steps"][0]["params"] = {"weight": "weight", "chroms": "$chroms"}
    query["steps"][0]["for_each"] = "matrices"

    hic_path = write_hic(tmp_path / "h1.hic", chroms=list(chroms), resolutions=sorted({res, *vectors.keys()}),
                         vectors=vectors, values=values)
    declared = sorted({v for vs in vectors.values() for v in (vs.keys() if isinstance(vs, dict) else vs)})
    store.add("mat-h1", "matrix", "h1", "Control", matrix_format="juicer_hic", normalizations=declared,
              binning={"bin_size": res},
              reference={"assembly": "synth1", "chroms": [[c, l] for c, l in chroms], "lengths": "exact"})
    store.identities["mat-h1"]["content"]["external"] = {"path": str(hic_path)}
    oids = ["mat-h1"]
    for idx, (sample, s_vectors, s_values) in enumerate(extra_samples, start=2):
        dataset.samples[sample] = {"condition": "Control"}
        spath = write_hic(tmp_path / f"{sample}.hic", chroms=list(chroms), resolutions=sorted({res, *s_vectors.keys()}),
                          vectors=s_vectors, values=s_values)
        sdecl = sorted({v for vs in s_vectors.values() for v in (vs.keys() if isinstance(vs, dict) else vs)})
        oid = f"mat-h{idx}"
        store.add(oid, "matrix", sample, "Control", matrix_format="juicer_hic", normalizations=sdecl,
                  binning={"bin_size": res},
                  reference={"assembly": "synth1", "chroms": [[c, l] for c, l in chroms], "lengths": "exact"})
        store.identities[oid]["content"]["external"] = {"path": str(spath)}
        oids.append(oid)
    return library, dataset, store, query, oids


def test_stored_kr_at_step_resolution_uses_carried_vector_without_ice(env, tmp_path):
    """A .hic holding a finite KR vector (no SCALE) at the step's resolution converts in juicer mode and points the
    consumer's weight at juicer_kr_mult; how.params and vector_choices name KR."""
    library, dataset, store, query, oids = _stored_vector_env(
        env, tmp_path,
        vectors={100_000: ["KR", "VC"]},
        values={("KR", 100_000, 1): [1.0, float("nan"), 1.5, 2.0], ("KR", 100_000, 2): [1.2, 0.9, 1.1]},
    )
    plan = compile_query(library, dataset, store, query, provide={"matrices": oids})
    assert not plan["errors"], plan["errors"]
    [conv] = [s for s in plan["steps"] if s.get("operator") == OPERATOR]
    [score] = [s for s in plan["steps"] if s["id"] == "score"]
    assert conv["params"]["normalization"] == "juicer"
    assert score["params"]["weight"] == "juicer_kr_mult"
    assert conv["stored_vectors"] == {"mat-h1": {"vector": "KR", "column": "juicer_kr_mult"}}
    assert not plan["conversion_notes"]
    [vc] = [r for r in plan["vector_choices"] if r.get("route") == "converted_hic"]
    assert (vc["value"], vc["column"], vc["samples"]) == ("KR", "juicer_kr_mult", ["h1"])
    [cb] = [r for r in plan["how"]["params"] if r["name"] == "converted_balance"]
    assert "KR" in cb["basis"] and "juicer_kr_mult" in cb["basis"]


def test_stored_vector_follows_native_order_scale_before_kr(env, tmp_path):
    """When both SCALE and KR are held and finite, SCALE (native order) is used as juicer_scale_mult; when SCALE is
    non-finite on the used chromosome, the rule falls through to KR."""
    library, dataset, store, query, oids = _stored_vector_env(
        env, tmp_path,
        vectors={100_000: ["KR", "SCALE", "VC"]},
        values={("SCALE", 100_000, 1): [1.0, 1.2, 1.3, 1.4], ("SCALE", 100_000, 2): [1.1, 1.0, 0.9],
                ("KR", 100_000, 1): [1.0, 1.0, 1.0, 1.0], ("KR", 100_000, 2): [1.0, 1.0, 1.0]},
    )
    plan = compile_query(library, dataset, store, query, provide={"matrices": oids})
    assert not plan["errors"], plan["errors"]
    [conv] = [s for s in plan["steps"] if s.get("operator") == OPERATOR]
    [score] = [s for s in plan["steps"] if s["id"] == "score"]
    assert conv["params"]["normalization"] == "juicer"
    assert score["params"]["weight"] == "juicer_scale_mult"
    assert [r["value"] for r in plan["vector_choices"] if r.get("route") == "converted_hic"] == ["SCALE"]

    # Non-finite SCALE on chr1 falls through native order to finite KR
    (tmp_path / "fallthrough").mkdir(exist_ok=True)
    library2, dataset2, store2, query2, oids2 = _stored_vector_env(
        env, tmp_path / "fallthrough",
        vectors={100_000: ["KR", "SCALE"]},
        values={("SCALE", 100_000, 1): [float("nan")] * 4, ("SCALE", 100_000, 2): [1.1, 1.0, 0.9],
                ("KR", 100_000, 1): [1.0, 1.0, 1.0, 1.0], ("KR", 100_000, 2): [1.0, 1.0, 1.0]},
    )
    plan2 = compile_query(library2, dataset2, store2, query2, provide={"matrices": oids2})
    assert not plan2["errors"], plan2["errors"]
    [score2] = [s for s in plan2["steps"] if s["id"] == "score"]
    assert score2["params"]["weight"] == "juicer_kr_mult"


def test_missing_vector_at_step_resolution_falls_back_to_ice_with_note(env, tmp_path):
    """KR held only at 25 kb (none at the step's 100 kb resolution) falls back to ICE plus a note."""
    library, dataset, store, query, oids = _stored_vector_env(
        env, tmp_path,
        vectors={25_000: ["KR"], 100_000: ["VC"]},
        values={("KR", 25_000, 1): [1.0] * 16, ("KR", 25_000, 2): [1.0] * 12,
                ("VC", 100_000, 1): [1.0] * 4, ("VC", 100_000, 2): [1.0] * 3},
        res=100_000,
    )
    plan = compile_query(library, dataset, store, query, provide={"matrices": oids})
    assert not plan["errors"], plan["errors"]
    [conv] = [s for s in plan["steps"] if s.get("operator") == OPERATOR]
    [score] = [s for s in plan["steps"] if s["id"] == "score"]
    assert conv["params"]["normalization"] == "ICE"
    assert score["params"]["weight"] == "weight"
    [vc] = [r for r in plan["vector_choices"] if r.get("route") == "converted_hic"]
    assert vc["value"] == "ICE" and vc.get("fallback") is True
    assert any("h1" in note and "ICE" in note for note in plan["conversion_notes"])


def test_non_finite_stored_vector_on_used_bins_falls_back_to_ice_with_note(env, tmp_path):
    """A stored KR vector whose values are all NaN (or 0) on a used chromosome falls back to ICE plus a note; reading
    only a chromosome where KR is finite still uses KR."""
    library, dataset, store, query, oids = _stored_vector_env(
        env, tmp_path,
        vectors={100_000: ["KR"]},
        values={("KR", 100_000, 1): [float("nan")] * 4, ("KR", 100_000, 2): [1.0, 1.5, 2.0]},
        query_chroms=["chr1"],
    )
    bad = compile_query(library, dataset, store, query, params={"chroms": ["chr1"]}, provide={"matrices": oids})
    assert not bad["errors"], bad["errors"]
    [conv_bad] = [s for s in bad["steps"] if s.get("operator") == OPERATOR]
    [score_bad] = [s for s in bad["steps"] if s["id"] == "score"]
    assert conv_bad["params"]["normalization"] == "ICE"
    assert score_bad["params"]["weight"] == "weight"
    assert any("chr1" in note and "non-finite" in note for note in bad["conversion_notes"])

    good = compile_query(library, dataset, store, query, params={"chroms": ["chr2"]}, provide={"matrices": oids})
    assert not good["errors"], good["errors"]
    [conv_good] = [s for s in good["steps"] if s.get("operator") == OPERATOR]
    [score_good] = [s for s in good["steps"] if s["id"] == "score"]
    assert conv_good["params"]["normalization"] == "juicer"
    assert score_good["params"]["weight"] == "juicer_kr_mult"
    assert not good["conversion_notes"]


def test_a_stored_vector_that_is_zero_on_every_used_bin_falls_back_to_ice_with_note(env, tmp_path):
    """The carried reciprocal is NaN where the stored value is 0, so a vector of zeros is no usable vector: ICE plus a note."""
    library, dataset, store, query, oids = _stored_vector_env(
        env, tmp_path,
        vectors={100_000: ["KR"]},
        values={("KR", 100_000, 1): [0.0] * 4, ("KR", 100_000, 2): [1.0, 1.5, 2.0]},
        query_chroms=["chr1"],
    )
    plan = compile_query(library, dataset, store, query, params={"chroms": ["chr1"]}, provide={"matrices": oids})
    assert not plan["errors"], plan["errors"]
    [score] = [s for s in plan["steps"] if s["id"] == "score"]
    assert score["params"]["weight"] == "weight"
    assert any("chr1" in note and "non-finite" in note for note in plan["conversion_notes"])


def test_explicit_ice_request_runs_ice_even_when_stored_kr_is_finite(env, tmp_path):
    """converted_balance='ice' runs cooler ICE into weight even when the .hic holds a finite KR vector."""
    library, dataset, store, query, oids = _stored_vector_env(
        env, tmp_path,
        vectors={100_000: ["KR"]},
        values={("KR", 100_000, 1): [1.0, 1.5, 2.0, 1.2], ("KR", 100_000, 2): [1.0, 1.1, 1.2]},
    )
    plan = compile_query(library, dataset, store, query, params={"converted_balance": "ice"}, provide={"matrices": oids})
    assert not plan["errors"], plan["errors"]
    [conv] = [s for s in plan["steps"] if s.get("operator") == OPERATOR]
    [score] = [s for s in plan["steps"] if s["id"] == "score"]
    assert conv["params"]["normalization"] == "ICE"
    assert score["params"]["weight"] == "weight"
    [vc] = [r for r in plan["vector_choices"] if r.get("route") == "converted_hic"]
    assert vc["value"] == "ICE" and vc["origin"] == "caller"
    [cb] = [r for r in plan["how"]["params"] if r["name"] == "converted_balance"]
    assert "ICE" in cb["basis"]


def test_heterogeneous_hic_panel_uses_stored_vector_where_present_and_ice_where_absent(env, tmp_path):
    """A for_each step over one .hic with SCALE and one .hic with no stored vector converts the first in juicer mode
    (per-job weight juicer_scale_mult) and the second in ICE mode (weight) with a note."""
    from hicagent.executor import job_params
    library, dataset, store, query, oids = _stored_vector_env(
        env, tmp_path,
        vectors={100_000: ["SCALE", "KR"]},
        values={("SCALE", 100_000, 1): [1.0] * 4, ("SCALE", 100_000, 2): [1.0] * 3,
                ("KR", 100_000, 1): [1.0] * 4, ("KR", 100_000, 2): [1.0] * 3},
        extra_samples=[("h2", {100_000: []}, {})],
    )
    plan = compile_query(library, dataset, store, query, provide={"matrices": oids})
    assert not plan["errors"], plan["errors"]
    convs = {tuple(plan["inputs"][s["for_each"]]): s["params"]["normalization"]
             for s in plan["steps"] if s.get("operator") == OPERATOR}
    assert convs == {("mat-h1",): "juicer", ("mat-h2",): "ICE"}
    [score] = [s for s in plan["steps"] if s["id"] == "score"]
    assert job_params(library, store, score, {"matrix": ["mat-h1"]})["weight"] == "juicer_scale_mult"
    assert job_params(library, store, score, {"matrix": ["mat-h2"]})["weight"] == "weight"
    assert any("h2" in note and "ICE" in note for note in plan["conversion_notes"])


def test_receipt_names_the_stored_vector_used_on_converted_hic_execution(stand_in, monkeypatch):
    """End-to-end execution in juicer mode records the stored vector and carried column in receipt['conversions'],
    methods_lines and vector_choices, with no ICE balance and no non-convergence note."""
    monkeypatch.setenv("FAKE_HIC_LISTS", '["KR", "VC", "VC_SQRT"]')
    library, store, plan, oid = workspace(stand_in, "ws-stored")
    plan["steps"][0]["params"]["normalization"] = "juicer"
    plan["steps"][0]["stored_vectors"] = {oid: {"vector": "KR", "column": "juicer_kr_mult"}}
    plan["vector_choices"] = [{"step": plan["steps"][0]["id"], "route": "converted_hic",
                               "value": "KR", "column": "juicer_kr_mult", "samples": ["S1"]}]
    receipt = execute(library, store, plan)
    assert receipt["status"] == "completed", receipt["errors"]
    [conv] = receipt["conversions"]
    assert conv["normalization"] == "juicer"
    assert conv["vector"] == "KR"
    assert conv["weight_column"] == "juicer_kr_mult"
    assert "balance_tool" not in conv
    assert "stored KR (juicer_kr_mult)" in methods_lines([conv])[0]
    assert receipt["vector_choices"][0]["value"] == "KR"
    assert not [n for n in receipt.get("dataset_notes") or [] if "did not converge" in n]
    from hicagent import contract
    assert contract.of_identity(store.get(conv["to"])).quality == {}
