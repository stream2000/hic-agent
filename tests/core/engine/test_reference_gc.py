from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import yaml

from hicagent import open_workspace
from hicagent.compiler import parameter_default
from hicagent.library import load
from hicagent.reference_gc import compute
from hicagent.step_store import ContentStore
from hicagent_config import Config
from tests.helpers.engine import one_sample, toy_registry
from tests.helpers.library import copy_synth_set
from tests.helpers.library_tree import library_tree


def test_mouse_and_chicken_assembly_defaults_apply_to_toy_matrix_metadata():
    library = load(library_tree())
    for assembly, autosomes, sex_chrom in (
        ("mm39", range(1, 20), "chrX"),
        ("galGal5", [*range(1, 29), 30, 31, 32, 33], "chrZ"),
    ):
        expected = [f"chr{number}" for number in autosomes]
        toy_sizes = dict.fromkeys([*expected, sex_chrom, "chrM"], 200_000)
        dataset = SimpleNamespace(raw={"assembly": assembly}, defaults={},
                                  samples={"toy": {"files": {"mcool": {"chromsizes": toy_sizes}}}})
        scope, source = parameter_default(library, dataset, "chroms", {"default_from": "assembly.autosomes"}, {})
        assert source == "assembly"
        assert scope == expected
        view, _ = parameter_default(library, dataset, "view", {"default_from": "assembly.view"}, {})
        assert view == "chrom"


def test_hg18_matrix_metadata_takes_the_assembly_autosomes_and_arm_view_like_hg19():
    # The GSE18199 maps (Lieberman-Aiden 2009) are hg18 with no chrY or chrM: without a table their compile had no GC.
    library = load(library_tree())
    expected = [f"chr{number}" for number in range(1, 23)]
    for assembly in ("hg18", "hg19"):
        names = expected if assembly == "hg18" else [c.removeprefix("chr") for c in expected]
        toy_sizes = dict.fromkeys([*names, "chrX" if assembly == "hg18" else "X"], 200_000)
        dataset = SimpleNamespace(raw={"assembly": assembly}, defaults={},
                                  samples={"toy": {"files": {"mcool": {"chromsizes": toy_sizes}}}})
        scope, source = parameter_default(library, dataset, "chroms", {"default_from": "assembly.autosomes"}, {})
        assert source == "assembly" and scope == names
        view, _ = parameter_default(library, dataset, "view", {"default_from": "assembly.view"}, {})
        assert view == "arms"
    assert set(library.references["hg18"]["gc"]) >= {25000, 100000}


def test_pig_matrix_metadata_uses_registered_autosomes_and_gc():
    library = load(library_tree())
    assembly = "Sscrofa11.1"
    autosomes = [str(number) for number in range(1, 19)]
    toy_sizes = dict.fromkeys([*autosomes, "X", "Y", "MT"], 200_000)
    dataset = SimpleNamespace(raw={"assembly": assembly}, defaults={},
                              samples={"toy": {"files": {"hic": {"chromsizes": toy_sizes}}}})
    scope, source = parameter_default(library, dataset, "chroms", {"default_from": "assembly.autosomes"}, {})
    assert (scope, source) == (autosomes, "assembly")
    view, _ = parameter_default(library, dataset, "view", {"default_from": "assembly.view"}, {})
    assert view == "chrom"
    reference = library.references[assembly]
    assert list(reference["chromsizes_lengths"]) == list(toy_sizes)
    assert 40000 in reference["gc"]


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
        object_id = job["outputs"][0]          # the track; method cooltools also stores its eigenvalues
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


def test_gc_reads_a_fasta_that_spells_the_chromosomes_otherwise(tmp_path):
    # hg19: the chromosome table is b37 (1, X), the FASTA UCSC (chr1, chrX); the track keeps the table's names
    fasta = tmp_path / "genome.fa"
    fasta.write_text(">chrA\ngCNnNNtA\n>chrB_random\nGG\n")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    track = compute({"fasta": str(fasta), "chromsizes_lengths": {"A": 8}}, 3, scratch)
    assert track.chrom.tolist() == ["A"] * 3 and track.GC.iloc[0] == 1.0 and track.GC.iloc[2] == 0.0


def test_at_and_cpg_oe_use_the_same_bins_and_keep_missing_values(tmp_path):
    fasta = tmp_path / "genome.fa"
    fasta.write_text(">chrA\ncgNnNCNGNAA\n")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    reference = {"fasta": str(fasta), "chromsizes_lengths": {"chrA": 11}}
    at = compute(reference, 5, scratch, "at")
    cpg = compute(reference, 5, scratch, "cpg_oe")
    pd.testing.assert_frame_equal(at.iloc[:, :3], cpg.iloc[:, :3])
    assert at.end.tolist() == [5, 10, 11]
    np.testing.assert_array_equal(at["at"].to_numpy(), [0, 1 - 2 / 3, 1])
    np.testing.assert_array_equal(cpg.cpg_oe.to_numpy(), [2, 0, np.nan])


def test_composed_sequence_signal_uses_condition_switch_bins(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = toy_registry(tmp_path)
    synth = copy_synth_set(tmp_path / "synth")
    ws = open_workspace("toy", root=tmp_path / "workspace", asset_sets=["core", str(synth)], registry_dir=registry)
    settings = dict(signal_track="at", bin_size=100000, chroms=["chrA"], reference_condition="Control",
                    conditions=["Treatment"], view="chrom")
    ab = ws.compose(measures=["signal_by_compartment"], params=settings)
    assert ab["status"] == "completed", ab.get("errors") or ab.get("failed_steps") or ab.get("hint")
    result = ws.compose(measures=["signal_by_compartment"], params=dict(settings, signal_switch_classes=["enabled"]))
    assert result["status"] == "completed", result.get("errors") or result.get("failed_steps") or result.get("hint")
    receipt = ws.store.read_receipt(result["run_id"])
    [used] = receipt["composition_tracks"]
    assert used["track"] == "at" and used["status"] == "reused"
    tables = Path(result["delivery_folder"])
    bins = pd.read_csv(tables / "bin_signal/switch_bins.tsv", sep="\t")
    valid = (bins.reference_pc1.notna() & bins.pc1.notna() & bins.reference_pc1.ne(0) & bins.pc1.ne(0))
    expected = np.where(np.sign(bins.loc[valid, "reference_pc1"]) == np.sign(bins.loc[valid, "pc1"]),
                        "stable", "switched")
    assert len(expected) > 0
    np.testing.assert_array_equal(bins.loc[valid, "interval_class"], expected)
    assert bins.loc[~valid, "interval_class"].isna().all()
    [row] = pd.read_csv(tables / "class_comparison/signal_by_switch_class.tsv", sep="\t").itertuples()
    assert row.n_a == int((bins.interval_class.eq("switched") & bins.value.notna()).sum())
    assert row.n_b == int((bins.interval_class.eq("stable") & bins.value.notna()).sum())
