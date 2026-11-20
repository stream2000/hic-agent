import numpy as np
import pandas as pd
import yaml

from hicagent import open_workspace
from hicagent.reference_gc import compute
from hicagent.step_store import ContentStore
from hicagent_config import Config
from tests.helpers.engine import one_sample, toy_registry
from tests.helpers.library import copy_synth_set


def test_compartments_use_registered_or_computed_gc_and_share_the_computed_track(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HICAGENT_MAX_PROCS", "2")
    registry = toy_registry(tmp_path, one_sample)
    synth = copy_synth_set(tmp_path / "synth")
    assembly = synth / "references/assemblies/synth1.yaml"
    reference = yaml.safe_load(assembly.read_text())
    registered_track = reference["gc"].pop(50000)
    assembly.write_text(yaml.safe_dump(reference, sort_keys=False))
    flow = {
        "format": 1, "kind": "query", "name": "gc-phasing", "question": "Phase PC1 using GC",
        "parameters": {},
        "inputs": {"matrices": {"type": "matrix", "select": {"samples": ["C1"], "bin_size": 50000}}},
        "steps": [{"id": "pc1", "operator": "compartment_call", "in": {"matrix": "matrices"},
                   "for_each": "matrices", "params": {"view": "chrom", "chroms": ["chrA"], "axis": "gc"}}],
        "outputs": {"pc1": {"type": "pc1_track", "from": "pc1.track"}},
    }

    def run(name, bin_size):
        ws = open_workspace("toy", root=tmp_path / name, asset_sets=["core", str(synth)], registry_dir=registry)
        flow["inputs"]["matrices"]["select"]["bin_size"] = bin_size
        response = ws.run(flow=flow)
        return ws, ws.store.read_receipt(response["run_id"])

    def pc1(ws, receipt):
        [job] = [step for step in receipt["steps"] if step["operator"] == "compartment_call"]
        [object_id] = job["outputs"]
        return pd.read_parquet(ws.store.resolve(object_id).path)

    ws, first = run("first", 50000)
    assert first["status"] == "completed", first["errors"]
    [made] = first["gc_tracks"]
    assert made["bin_size"] == 50000 and made["status"] == "computed"
    assert "frac_gc(mapped_only=True)" in made["method"]
    paths = ContentStore(Config().cache / "gc-tracks").find(made["key"])[1]
    known = pd.read_parquet(synth / "references" / registered_track["path"])
    actual = pd.read_parquet(paths["gc.50000.parquet"])
    pd.testing.assert_frame_equal(actual, known)
    original = pc1(ws, first)
    assert original.E1.notna().any()

    ws, second = run("second", 50000)
    assert second["status"] == "completed", second["errors"]
    assert second["gc_tracks"] == [dict(made, status="reused")]
    pd.testing.assert_frame_equal(pc1(ws, second), original, check_exact=False)

    _, registered = run("second", 100000)
    assert registered["status"] == "completed", registered["errors"]
    assert not registered.get("gc_tracks")


def test_gc_uses_mapped_bases_and_clips_the_last_bin_without_writing_an_index_next_to_fasta(tmp_path):
    fasta = tmp_path / "genome.fa"
    fasta.write_text(">chrA\ngCNnNNtA\n")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    track = compute({"fasta": str(fasta), "chromsizes_lengths": {"chrA": 8}}, 3, scratch)
    expected = pd.DataFrame({"chrom": ["chrA"] * 3, "start": [0, 3, 6], "end": [3, 6, 8],
                             "GC": [1.0, np.nan, 0.0]})
    pd.testing.assert_frame_equal(track, expected, check_dtype=False)
    assert not fasta.with_suffix(".fa.fai").exists()
