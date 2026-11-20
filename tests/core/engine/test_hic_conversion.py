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
from hicagent.compiler import bind_inputs, compile_query, reuse_key
from hicagent.container import ContainerRun
from hicagent.conversion import (CONVERTED, OPERATOR, ConversionStore, insert_conversions, receipt_rows, store_key,
                                 methods_lines, weight_refusals)
from hicagent.library.load import Operator
from hicagent.schema import StepContext, StepInput
from hicagent.workspace.store import Store
from tests.helpers.engine import env, operator  # noqa: F401  (the compile-test fixture)
from tests.helpers.library import SET, shipped

BIN = 100000
HIC_BYTES = b'hic bytes; never read to build identities'


# ---- the compiler -----------------------------------------------------------------------------------------------------

def with_hic(library, dataset, store, reads_hic=False):
    """The compile fixture plus one sample, h1, registered with only a .hic, and the converter operator."""
    dataset.samples["h1"] = {"condition": "Control"}
    store.add("mat-h1", "matrix", "h1", "Control", matrix_format="juicer_hic", normalizations=["KR"],
              binning={"bin_size": 25_000})
    library.operators[OPERATOR] = operator(
        {"matrix": {"type": "matrix", "count": 1}}, {"matrix": {"type": "matrix"}},
        {"normalization": {"type": "string", "default": "ICE"}}, reads={"matrix": ["sample"]})
    library.operators[OPERATOR].spec["matrix_formats"] = ["juicer_hic"]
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


def test_a_hic_matrix_named_by_several_inputs_is_converted_by_one_step_once(env):
    """B3: one sample set bound under three input names gave three conversion steps (22 jobs for 8 files)."""
    library, dataset, store, _ = env
    with_hic(library, dataset, store)
    store.add("mat-h2", "matrix", "h2", "Control", matrix_format="juicer_hic", normalizations=["KR"],
              binning={"bin_size": 25_000})
    inputs = {"matrices": ["mat-c1", "mat-h1", "mat-h2"], "reference_matrices": ["mat-h2", "mat-h1"], "qc": ["mat-h1"]}
    steps = [{"id": f"score_{ref}", "operator": "score", "in": {"matrix": ref}, "for_each": ref} for ref in inputs]
    out, extra = insert_conversions(library, deepcopy(steps), inputs, store, set(inputs))
    [conv] = [s for s in out if s.get("operator") == OPERATOR]
    [(name, (ids, sources))] = extra.items()
    assert conv["for_each"] == name and ids == ["mat-h1", "mat-h2"] and sources == list(inputs)
    assert all(s["in"][CONVERTED] == [conv["id"] + ".matrix"] for s in out if s is not conv)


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
    step = {"operator": OPERATOR, "version": version, "execution": {"mode": "host"}, "params": {"normalization": "ICE"},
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
elif tool == 'python':
    json.dump(json.loads(os.environ.get('FAKE_HIC_LISTS', '["KR", "SCALE", "VC", "VC_SQRT"]')), open(cmd[-1], 'w'))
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
    cooler.create_cooler(out, bins, pd.DataFrame({{'bin1_id': i[keep], 'bin2_id': j[keep], 'count': count[keep]}}),
                         ordered=True, columns=['count'], dtypes={{'count': int}})
    with h5py.File(out, 'r+') as f:
        for name in ('KR', 'SCALE', 'VC', 'VC_SQRT'):
            if name in f['bins']:
                f['bins'][name].attrs['divisive_weights'] = 1
elif tool == 'cooler':
    path = cmd[-1]
    assert cmd[1] == 'balance' and '--cis-only' not in cmd and '--name' in cmd, cmd
    clr = cooler.Cooler(path)
    cooler.balance_cooler(clr, ignore_diags=2, mad_max=5, min_nnz=10, min_count=0, tol=1e-5, store=True, store_name='weight')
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
               "params": {"normalization": "ICE"}, "version": stand_in.operator.version, "spec": stand_in.operator.spec}
    read = {"id": "consume", "operator": "consume", "in": {"matrix": "matrices", CONVERTED: ["hic_to_cooler__hic_matrices.matrix"]},
            "for_each": "matrices", "params": {}, "version": "consume-1", "spec": spec}
    plan = {"query": {"name": "test", "status": "reviewed", "version": "q"}, "params": {}, "param_sources": {},
            "inputs": {"matrices": [oid], "hic_matrices": [oid]}, "steps": [convert, read],
            "outputs": {"result": {"from": "consume", "type": "toy"}}, "checks": [], "errors": [], "needs": [],
            "how": {"samples": {}, "params": [], "steps": {"total": 2, "skipped_by_provided": 0}}}
    return library, store, plan, oid


def execute(library, store, plan):
    run_id, _ = store.new_run()
    return executor.execute(library, store, plan, {"run_id": run_id})


def test_the_converter_writes_a_balanced_cooler_with_only_weight_and_the_reciprocal_kr(stand_in):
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
    assert sorted(clr.bins().columns) == ["chrom", "end", "juicer_kr_mult", "start", "weight"]
    with h5py.File(store.resolve(cool_id).path) as handle:
        assert not handle["bins/weight"].attrs.get("divisive_weights", False)      # cooler writes False; multiplicative
        assert "divisive_weights" not in handle["bins/juicer_kr_mult"].attrs
    # the carried vector is the multiplicative reciprocal: NaN where KR was NaN, 1/KR elsewhere
    kr = np.random.default_rng(1).uniform(0.6, 1.6, 50)
    mult = clr.bins()["juicer_kr_mult"][:].to_numpy()
    assert np.isnan(mult[3]) and np.allclose(np.delete(mult, 3), 1 / np.delete(kr, 3))
    assert np.isfinite(clr.bins()["weight"][:]).any()
    assert len(receipt["conversions"]) == 1
    line = receipt["conversions"][0]
    assert line["from"] == {"object_id": hic, "sha256": "sha256:" + "b" * 64} and line["to"] == cool_id
    assert line["tool"] == "hictk 2.2.0" and line["normalization"] == "ICE" and line["image"] == "sha256:" + "d" * 64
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


def test_the_converter_fails_when_the_hic_lists_kr_and_none_was_copied(stand_in, monkeypatch):
    monkeypatch.setenv("FAKE_COPY_VECTORS", "0")
    library, store, plan, _ = workspace(stand_in, "ws")
    receipt = execute(library, store, plan)
    assert receipt["status"] == "failed"
    assert "lists a KR vector" in receipt["errors"][0]["what"] and "juicer_kr_mult" in receipt["errors"][0]["what"]


def test_a_hic_without_kr_gets_the_weight_only(stand_in, monkeypatch):
    monkeypatch.setenv("FAKE_HIC_LISTS", '["SCALE", "VC"]')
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


def store_path(store, receipt):
    cool_id = next(r for r in receipt["steps"] if r["id"].startswith("hic_to_cooler"))["outputs"][0]
    return store.resolve(cool_id).path


# ---- compartment_call: the method decides (by-use batch 3: compartment_method auto retired) ---------------------------

class _HicStore:
    """Every object is a .hic matrix (what insert_conversions asks of the store)."""
    def get(self, object_id):
        return {"type": "matrix", "facts": {"matrix_format": {"value": "juicer_hic"}}}


def test_compartment_call_converts_a_hic_only_sample_under_cooltools_and_reads_it_natively_under_custardpy():
    library = shipped()
    op = library.operators["compartment_call"]
    assert op.for_params({"method": "cooltools"}).spec["matrix_formats"] == ["cooler"]
    assert "juicer_hic" in op.for_params({"method": "custardpy_juicer"}).spec["matrix_formats"]
    assert "juicer_hic" in op.for_params({}).spec["matrix_formats"]          # the operator default, auto (lab DRF chain)
    for method, converted in (("cooltools", True), ("custardpy_juicer", False)):
        steps = [{"id": "pc1", "operator": "compartment_call", "in": {"matrix": "matrices"}, "for_each": "matrices",
                  "params": {"method": method}}]
        out, extra = insert_conversions(library, steps, {"matrices": ["mat-h1"]}, _HicStore(), {"matrices", "pc1"})
        assert any(s.get("operator") == OPERATOR for s in out) is converted, (method, out)
        assert bool(extra) is converted
