"""The DESeq2 source binds registered inputs to the gene-switch measure on request."""

import pandas as pd

from hicagent.schema import StepContext, StepInput
from tests.helpers.engine import toy_workspace
from tests.helpers.library import operator_module


def test_preparation_preserves_sample_identity_and_normalized_gene_intervals(tmp_path):
    sheet = tmp_path / "sheet.parquet"
    pd.DataFrame({"sample": ["01", "02"], "condition": ["before", "after"],
                  "donor": ["01", "01"]}).to_parquet(sheet)
    count_record = {"path": str(tmp_path / "counts.tsv"), "sha256": "a" * 64}
    samples = StepInput("samples", "metric_table", sheet, None, {"count_matrix": count_record, "condition": "after"})
    annotation = tmp_path / "annotation"
    annotation.mkdir()
    coordinates = annotation / "coordinates.parquet"
    pd.DataFrame({"chrom": ["chrA"], "start": [3], "end": [12]}).to_parquet(coordinates)
    pd.DataFrame({"name": ["G7"], "strand": ["-"]}).to_parquet(annotation / "annotations.parquet")
    genes = StepInput("genes", "gene_set", coordinates, None, {"assembly": "synth1"})
    staging = tmp_path / "staging"
    staging.mkdir()

    result = operator_module("prepare_deseq2_tables").run(
        StepContext(staging, tmp_path, 1, {}, "test"), {"samples": [samples], "annotation": [genes]}, {})

    prepared = pd.read_csv(result.files["samples"], sep="\t", dtype=str)
    assert prepared.to_dict("records") == [
        {"sample": "01", "condition": "before", "donor": "01"},
        {"sample": "02", "condition": "after", "donor": "01"},
    ]
    loci = pd.read_csv(result.files["annotation"], sep="\t")
    assert loci.to_dict("records") == [{"chrom": "chrA", "start": 3, "end": 12, "gene_id": "G7", "strand": "-"}]
    assert result.facts["samples"]["count_matrix"] == count_record
    assert result.facts["annotation"]["assembly"] == "synth1"


def test_bulk_count_switch_binds_one_gene_table_and_preserves_the_registered_recipe_id(tmp_path):
    ws = toy_workspace(tmp_path)
    annotation = tmp_path / "genes.bed"
    # the gene table carries a per-gene change (value) for the registered route; the count routes only read its genes
    annotation.write_text("chrom\tstart\tend\tname\tscore\tstrand\tvalue\nchrA\t10\t30\tG7\t0\t-\t1.5\n")
    sheet = tmp_path / "samples.tsv"
    sheet.write_text("sample\tcondition\tdonor\nbefore\tControl\t1\nafter\tTreatment\t1\n")
    matrix = tmp_path / "counts.tsv"
    matrix.write_text("gene_id\tbefore\tafter\nG7\t2.3\t6\n")
    fact = {"path": str(matrix)}   # the path alone, as an agent declares it: the engine computes the digest
    common = {"condition": "Treatment", "cell": "toy", "source": "synthetic"}
    external = {
        "genes": {"path": str(annotation), "type": "gene_set", "adapter": "gene_bed",
                  "declare": dict(common, coordinate_system="BED0", assembly="synth1", role="genes")},
        "bulk": {"path": str(sheet), "type": "metric_table", "adapter": "processed_table", "options": {"header": True},
                 "declare": dict(common, coordinate_system="none", role="RNA design", count_matrix=fact)},
    }
    measure = "expression_change_by_compartment_switch"
    baseline = ws.compose([measure], plan_only=True, external_sets=external,
                          params={"gene_change_table_sets": ["genes"]})
    opted_in = ws.compose([measure], plan_only=True, external_sets=external,
                          params={"expression_annotation_sets": ["genes"], "expression_change_count_matrix": ["bulk"],
                                  "expression_deseq2_block_column": "donor"})

    for plan in (baseline, opted_in):
        assert plan["status"] == "completed", plan.get("errors")
    assert baseline["how"]["measure_recipes"][0]["id"] == f"{measure}[e1_recipe=cooltools_e1,expression_source=registered]"
    assert opted_in["how"]["measure_recipes"][0]["id"] == f"{measure}[e1_recipe=cooltools_e1,expression_source=deseq2]"
    assert not any("count_matrix_deseq2" in row for row in baseline["plan"])
    [placed] = [row for row in opted_in["plan"] if ".placed = " in row]
    assert "genes<-full.expression_change_from_matrix.genes" in placed

    conflict = ws.compose([measure], plan_only=True, external_sets=external,
                          params={"expression_annotation_sets": ["genes"], "expression_change_count_matrix": ["bulk"],
                                  "expression_change_count_sets": ["single_nucleus"]})
    assert conflict["status"] == "needs_input", conflict
    assert any(set(error.get("got", [])) == {"expression_change_count_sets", "expression_change_count_matrix"}
               for error in conflict["errors"] if isinstance(error.get("got"), list))
