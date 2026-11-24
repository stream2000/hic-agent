"""Single-nucleus counts flow to the same gene-set contract as a registered BED."""

import hashlib
import tarfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy import sparse
from scipy.io import mmwrite

from hicagent.schema import StepContext, StepInput
from tests.helpers.library import operator_module


def make_archive(root, name, condition, ids, counts):
    source = root / name
    source.mkdir()
    mmwrite(source / "matrix.mtx", sparse.coo_matrix(counts))
    (source / "features.tsv").write_text("".join(f"{gene}\t{gene}\n" for gene in ids))
    (source / "barcodes.tsv").write_text("CellA\nCellB\n")
    archive = source.with_suffix(".tar.gz")
    with tarfile.open(archive, "w:gz") as bundle:
        for file in source.iterdir():
            bundle.add(file, arcname=file.name)
    record = {"path": str(archive), "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}
    return StepInput(name, "metric_table", source / "sheet.tsv", None,
                     {"sample": name, "condition": condition, "count_archive": record})


def test_pseudobulk_uses_full_library_size_and_switch_contrast_keeps_shared_genes(tmp_path):
    annotation_path = tmp_path / "annotation.parquet"
    pd.DataFrame({"chrom": ["chr1"] * 3, "start": [0, 10, 20], "end": [10, 20, 30],
                  "strand": ["-", "+", "+"], "gene_id": ["a", "b", "c"]}).to_parquet(annotation_path)
    annotation = StepInput("genes", "gene_set", annotation_path, None, {"assembly": "test1"})
    treated = make_archive(tmp_path, "treat", "Treatment", ["a", "b", "d"], [[2, 2], [0, 0], [1, 3]])
    control = make_archive(tmp_path, "control", "Control", ["a", "c", "b"], [[0, 2], [4, 10], [0, 0]])
    operator = operator_module("count_table_to_gene_table")
    inputs = {"counts": [treated], "annotation": [annotation]}

    cpm = operator.run(StepContext(tmp_path / "cpm", tmp_path, 1, {}, "test"),
                       inputs, {"method": "pseudobulk_cpm", "min_count": None})
    table = pd.read_parquet(cpm.files["genes"]).set_index("gene_id")
    assert table["count"].to_dict() == {"a": 4, "b": 0}
    assert table.value.to_dict() == {"a": 500000, "b": 0}
    assert table.loc["a", "strand"] == "-"
    assert cpm.stats["n_unplaced"] == 1

    contrast = operator.run(StepContext(tmp_path / "contrast", tmp_path, 1, {}, "test"),
                            {**inputs, "reference_counts": [control]},
                            {"method": "pseudobulk_logcpm", "prior_count": 2,
                             "min_count": None, "reference_condition": "Control"})
    table = pd.read_parquet(contrast.files["genes"]).set_index("gene_id")
    expected = np.log2((4 + 2 * 8 / 12) / (8 + 4 * 8 / 12)) - np.log2((2 + 2 * 16 / 12) / (16 + 4 * 16 / 12))
    assert table.log2FoldChange.to_dict() == pytest.approx({"a": expected, "b": 0.0}, abs=1e-14)
    assert contrast.facts["genes"]["condition"] == "Treatment"
    assert contrast.stats["genes_in_one_library_only"] == 2


def test_a_matrix_with_nul_bytes_is_refused_as_corrupt_input_naming_the_line(tmp_path):
    good = make_archive(tmp_path, "good", "Treatment", ["a", "b"], [[2, 2], [1, 3]])
    mtx = tmp_path / "good" / "matrix.mtx"
    text = mtx.read_bytes().split(b"\n")
    text[-2] = text[-2][:2] + b"\0\0" + text[-2][2:]     # the last record, as in the recorded GEO archive
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "matrix.mtx").write_bytes(b"\n".join(text))
    for name in ("features.tsv", "barcodes.tsv"):
        (bad / name).write_bytes((tmp_path / "good" / name).read_bytes())
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        for file in bad.iterdir():
            bundle.add(file, arcname=file.name)
    operator = operator_module("count_table_to_gene_table")
    assert operator.pseudobulk(Path(good.facts["count_archive"]["path"]), tmp_path).to_dict() == {"a": 4, "b": 4}
    with pytest.raises(ValueError, match=rf"bad.tar.gz: matrix.mtx is corrupt: a NUL byte at line {len(text) - 1}\.") as caught:
        operator.pseudobulk(archive, tmp_path)
    assert caught.value.input_file is True and "Replace" not in str(caught.value)      # the engine says the routes (F1 item 1)


def test_join_precomputed_values_to_gtf_counts_unmatched_on_both_sides(tmp_path, monkeypatch):
    from tests.helpers.engine import toy_workspace

    monkeypatch.chdir(tmp_path)
    ws = toy_workspace(tmp_path)
    annotation = tmp_path / "genes.gtf"
    annotation.write_text(
        'chrA\tlab\tgene\t1\t10\t.\t-\t.\tgene_id "001.2";\n'
        'chrA\tlab\tgene\t11\t20\t.\t+\t.\tgene_id "002";\n'
        'chrA\tlab\tgene\t21\t30\t.\t+\t.\tgene_id "003";\n'
    )
    values = tmp_path / "values.tsv"
    values.write_text("ensembl\tTPM\n001\t4.25\n002\t0\n005\t8\n")
    common = {"cell": "toy", "source": "synthetic", "condition": "Control", "assembly": "synth1"}
    external = {
        "genes": {"path": str(annotation), "adapter": "gene_gtf",
                  "declare": dict(common, coordinate_system="1-based closed", role="annotation")},
        "values": {"path": str(values), "adapter": "processed_table", "type": "metric_table",
                   "options": {"key": "ensembl"}, "declare": dict(common, coordinate_system="none", role="TPM")},
    }
    for strip_version, expected, unmatched in (
        (False, [("002", 10, 20, "+", 0.0)], 2),
        (True, [("001.2", 0, 10, "-", 4.25), ("002", 10, 20, "+", 0.0)], 1),
    ):
        flow = {
            "format": 1, "name": "precomputed-gtf-values",
            "inputs": {slot: {"type": type_, "select": {"external_sets": [slot]}}
                       for slot, type_ in (("genes", "gene_set"), ("values", "metric_table"))},
            "steps": [{"id": "join", "operator": "count_table_to_gene_table",
                       "in": {"counts": "values", "annotation": "genes"},
                       "params": {"method": "precomputed_values", "key": "ensembl", "value_column": "TPM",
                                  "strip_version": strip_version}}],
            "outputs": {"genes": {"type": "gene_set", "from": "join.genes"}},
        }
        if not strip_version:
            values.write_text("ensembl\tTPM\tother\n001\t\t4.25\n002\t\t0\n005\t\t8\n")
            preview = ws.run(flow=flow, external_sets=external, plan_only=True)
            assert preview["status"] == "needs_input", preview
            assert any("value_column" in e["where"] and "other" in str(e) for e in preview["errors"])
            values.write_text("ensembl\tTPM\n001\t4.25\n002\t0\n005\t8\n")
        result = ws.run(flow=flow, external_sets=external)
        assert result["status"] == "completed", result.get("errors") or result.get("failed_steps")
        payload = ws.store.resolve(result["outputs"][0]["object_id"]).path
        table = pd.read_parquet(payload)
        assert list(table[["gene_id", "start", "end", "strand", "TPM"]].itertuples(index=False, name=None)) == expected
        receipt = ws.store.read_receipt(result["run_id"])
        stats = next(row["stats"] for row in receipt["values"] if row["step"] == "join")
        assert stats["rows_left_out"] == {"values": unmatched, "annotation": unmatched}


def test_compose_delivers_each_single_nucleus_contrast(tmp_path, monkeypatch):
    from tests.helpers.engine import toy_workspace

    def add_stage(raw):
        raw["conditions"]["Recovery"] = {"aliases": []}
        raw["samples"]["T2"]["condition"] = "Recovery"
        raw["defaults"]["bin_size"] = 50000

    monkeypatch.chdir(tmp_path)
    ws = toy_workspace(tmp_path, add_stage)
    annotation = tmp_path / "genes.bed"
    annotation.write_text("chrA\t10\t30\ta\t0\t+\nchrA\t50001\t50040\tb\t0\t-\n")
    common = {"cell": "toy", "source": "synthetic"}
    external = {
        "genes": {"path": str(annotation), "type": "gene_set", "adapter": "gene_bed",
                  "declare": dict(common, coordinate_system="BED0", assembly="synth1", role="genes",
                                  condition="Control")},
    }
    for name, condition, counts in (
        ("ref", "Control", [[4, 0], [1, 1]]),
        ("mid", "Treatment", [[3, 3], [0, 1]]),
        ("end", "Recovery", [[1, 1], [3, 5]]),
    ):
        library = make_archive(tmp_path, name, condition, ["a", "b"], counts)
        library.path.write_text("id\n" + name + "\n")
        external[name] = {
            "path": str(library.path), "type": "metric_table", "adapter": "processed_table",
            "options": {"header": True},
            "declare": dict(common, coordinate_system="none", role="RNA counts", condition=condition,
                            sample=name, count_archive=library.facts["count_archive"]),
        }

    measure = "expression_change_by_compartment_switch"
    params = {"expression_annotation_sets": ["genes"], "chroms": ["chrA"], "view": "chrom"}
    tables = ("gene_compartment_class/expression_change_by_switch.tsv",
              "class_comparison/expression_change_by_switch.tsv")

    def call(treatments, references, *, plan_only=False, **extra):
        return ws.compose([measure], external_sets=external,
                          params=dict(params, expression_change_count_sets=treatments,
                                      expression_reference_count_sets=references, **extra),
                          plan_only=plan_only)

    first = call(["mid"], ["ref"])
    assert first["status"] == "completed", first.get("errors") or first.get("failed_steps")
    first_root = Path(first["delivery_directory"]) / first["delivery_folder"]
    single_bytes = b"\0".join((first_root / path).read_bytes() for path in tables)
    print("SINGLE_TABLES_SHA256", hashlib.sha256(single_bytes).hexdigest())
    first_tables = [pd.read_csv(first_root / path, sep="\t") for path in tables]

    for refs, treatments, expected in (
        (["ref"], ["mid", "end"], [("Control", "Treatment"), ("Control", "Recovery")]),
        (["ref", "ref", "mid"], ["mid", "end", "end"],
         [("Control", "Treatment"), ("Control", "Recovery"), ("Treatment", "Recovery")]),
    ):
        preview = call(treatments, refs, plan_only=True)
        assert preview["status"] == "completed", preview.get("errors")
        assert sum(" = count_table_to_gene_table" in row for row in preview["plan"]) == len(expected)
        result = ws.run_plan(preview["plan_id"])
        assert result["status"] == "completed", result.get("errors") or result.get("failed_steps")
        receipt = ws.store.read_receipt(result["run_id"])
        assert {row["stats"]["contrast"] for row in receipt["values"] if "contrast" in row.get("stats", {})} == {
            f"{condition} vs {reference}" for reference, condition in expected
        }
        root = Path(result["delivery_directory"]) / result["delivery_folder"]
        for path, single in zip(tables, first_tables, strict=True):
            both = pd.read_csv(root / path, sep="\t")
            assert set(zip(both.reference_condition, both.condition)) == set(expected)
            treatment = both.loc[both.condition.eq("Treatment")].reset_index(drop=True)
            pd.testing.assert_frame_equal(treatment.drop(columns="gene_set"), single.drop(columns="gene_set"),
                                          check_dtype=False)
        # the full card (detail(section="cards")): the page shows each card's first summary lines and points to the rest
        card = receipt["card_details"]["measures"]["expression_change_by_compartment_switch"]
        for reference, condition in expected:
            assert any(f"{reference}→{condition} " in line and "auc" in line
                       for line in card.splitlines()), card

    unknown_archive = call(["mid", "end"], ["ref", "missing_archive"], plan_only=True)
    assert unknown_archive["status"] == "needs_input", unknown_archive
    assert any(error.get("external_set") == "missing_archive" for error in unknown_archive["errors"])

    unknown_condition = call(["mid", "end"], ["ref", "mid"], plan_only=True,
                             conditions=["Treatment", "Missing"])
    assert unknown_condition["status"] == "needs_input", unknown_condition
    assert any(error.get("got") == "Missing" and set(error.get("options", [])) == {
        "Control", "Treatment", "Recovery"
    } for error in unknown_condition["errors"]), unknown_condition["errors"]
