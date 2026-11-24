"""A metric_table declared with a count_matrix and no path gets a draft sample sheet, and a page that names what it matched."""

import hashlib
import json

from hicagent.mcp_server import needs_page
from tests.helpers.engine import toy_workspace

MEASURE = "expression_change_by_compartment_switch"
GENES = "chrom\tstart\tend\tname\tscore\tstrand\tvalue\nchrA\t10\t30\tENSG7\t0\t-\t1.5\nchrA\t40\t60\tENSG9\t0\t+\t0.5\n"


def two_conditions(raw):
    """The dataset of the brief: conditions Unstimulated (the reference) and TNF."""
    for sample, condition in {"C1": "Unstimulated", "C2": "Unstimulated", "T1": "TNF", "T2": "TNF"}.items():
        raw["samples"][sample]["condition"] = condition
    raw["conditions"] = {"Unstimulated": {"aliases": []}, "TNF": {"aliases": []}}
    raw["defaults"]["reference_condition"] = "Unstimulated"


def matrix_file(tmp_path, header, rows):
    path = tmp_path / "counts.tsv"
    path.write_text("\n".join("\t".join(r) for r in [header, *rows]) + "\n")
    return path


def declarations(tmp_path, matrix, bulk_path=None, count_matrix=None):
    genes = tmp_path / "genes.bed"
    genes.write_text(GENES)
    common = {"cell": "toy", "source": "synthetic"}
    bulk = {"type": "metric_table", "adapter": "processed_table", "options": {"header": True},
            "declare": dict(common, coordinate_system="none", role="RNA design",
                            count_matrix=count_matrix or {"path": str(matrix)})}
    if bulk_path:
        bulk["path"] = str(bulk_path)
    return {"genes": {"path": str(genes), "type": "gene_set", "adapter": "gene_bed",
                      "declare": dict(common, condition="TNF", coordinate_system="BED0", assembly="synth1", role="genes")},
            "bulk": bulk}


def draft_of(ws, external):
    result = ws.compose([MEASURE], plan_only=True, external_sets=external,
                        params={"expression_annotation_sets": ["genes"], "expression_change_count_matrix": ["bulk"]})
    return result, needs_page(result)


def test_blank_gene_column_and_suffixes_give_the_draft_rows_donor_and_gene_column_by_position(tmp_path):
    ws = toy_workspace(tmp_path, two_conditions)
    matrix = matrix_file(tmp_path, ["", "", "230_Unstim", "230_TNF", "387_Unstim", "387_TNF", "chromosome", "strand", "type"],
                         [["G7", "ENSG7", "2", "6", "3", "9", "chrA", "-", "gene"],
                          ["G9", "ENSG9", "4", "1", "5", "2", "chrA", "+", "gene"]])
    external = declarations(tmp_path, matrix)

    result, page = draft_of(ws, external)

    assert result["status"] == "needs_input"
    draft = ws.store.root / "drafts" / "bulk-samples.tsv"
    assert draft.read_text() == ("sample\tcondition\tdonor\n230_Unstim\tUnstimulated\t230\n230_TNF\tTNF\t230\n"
                                 "387_Unstim\tUnstimulated\t387\n387_TNF\tTNF\t387\n")
    declared = external["bulk"]["declare"] | {"condition": "TNF"}
    entry = {"path": str(draft), "type": "metric_table", "adapter": "processed_table", "options": {"header": True},
             "declare": declared}
    assert page.startswith("Not run yet: a sample sheet was drafted for bulk; check it and declare it | run-")
    assert page.split("\n\n", 1)[1] == "\n".join([
        f"Sample sheet drafted from the count matrix (nothing ran): {draft}",
        f"4 numeric columns of counts.tsv read as counts, 4 of them matched to this dataset's conditions "
        f"({', '.join(ws.dataset.conditions)}) by the "
        "words in their names; gene ids in column 2 (e.g. ENSG7, ENSG9); 5 other columns are not counts (column 1, column 2, "
        "chromosome, strand, type).",
        "sample | condition | donor",
        "230_Unstim | Unstimulated | 230", "230_TNF | TNF | 230", "387_Unstim | Unstimulated | 387", "387_TNF | TNF | 387",
        "Check the conditions and the donor column (a donor is filled only when every donor appears under two conditions "
        "or more; it is the pairing DESeq2 can use as expression_deseq2_block_column=\"donor\"). Edit the file with "
        "write_file if needed, then declare it, once per compared condition (the sheet's condition is the one compared "
        "against the reference Unstimulated):",
        "external_sets=" + json.dumps({"bulk": entry}),
        "and give expression_deseq2_gene_id_column=2."])


def test_unmatched_and_ambiguous_columns_are_named_and_left_blank(tmp_path):
    ws = toy_workspace(tmp_path, two_conditions)
    matrix = matrix_file(tmp_path, ["gene_id", "230_Unstim", "231_X", "232_Unstim_TNF", "230_TNF"],
                         [["ENSG7", "2", "6", "3", "9"], ["ENSG9", "4", "1", "5", "2"]])

    result, page = draft_of(ws, declarations(tmp_path, matrix))

    assert result["status"] == "needs_input"
    assert (ws.store.root / "drafts" / "bulk-samples.tsv").read_text().splitlines()[1:] == [
        "230_Unstim\tUnstimulated\t230", "231_X\t\t", "232_Unstim_TNF\t\t", "230_TNF\tTNF\t230"]
    assert "No condition found for: 231_X. Two conditions fit: 232_Unstim_TNF. Their condition is blank; fill it or delete the row." in page
    assert "4 numeric columns of counts.tsv read as counts, 2 of them matched" in page
    assert "expression_deseq2_gene_id_column" not in page     # the gene id column is named gene_id


def test_a_declaration_with_a_path_is_unchanged(tmp_path):
    ws = toy_workspace(tmp_path)
    sheet = tmp_path / "samples.tsv"
    sheet.write_text("sample\tcondition\tdonor\nbefore\tControl\t1\nafter\tTreatment\t1\n")
    matrix = matrix_file(tmp_path, ["gene_id", "before", "after"], [["ENSG7", "2.3", "6"]])
    fact = {"path": str(matrix), "sha256": hashlib.sha256(matrix.read_bytes()).hexdigest()}
    external = declarations(tmp_path, matrix, bulk_path=sheet, count_matrix=fact)
    external["bulk"]["declare"]["condition"] = "Treatment"
    external["genes"]["declare"]["condition"] = "Treatment"

    result, _ = draft_of(ws, external)

    assert not any(e.get("draft") for e in result.get("errors", []))
    assert not (ws.store.root / "drafts").exists()


def test_the_declared_draft_compiles_the_deseq2_switch(tmp_path):
    ws = toy_workspace(tmp_path)
    matrix = matrix_file(tmp_path, ["gene_id", "1_Control", "1_Treatment", "2_Control", "2_Treatment"],
                         [["ENSG7", "2", "6", "3", "9"], ["ENSG9", "4", "1", "5", "2"]])
    external = declarations(tmp_path, matrix)
    result, page = draft_of(ws, external)
    assert result["status"] == "needs_input"
    line = next(x for x in page.splitlines() if x.startswith("external_sets="))
    declared = json.loads(line.removeprefix("external_sets="))["bulk"]
    assert declared["declare"]["condition"] == "Treatment"
    assert declared["declare"]["count_matrix"] == {"path": str(matrix)}      # the path alone: the engine adds the digest (E2)
    external["bulk"] = declared
    external["genes"]["declare"]["condition"] = "Treatment"

    plan = ws.compose([MEASURE], plan_only=True, external_sets=external,
                      params={"expression_annotation_sets": ["genes"], "expression_change_count_matrix": ["bulk"],
                              "expression_deseq2_block_column": "donor"})

    assert plan["status"] == "completed", plan.get("errors")
    assert plan["how"]["measure_recipes"][0]["id"] == f"{MEASURE}[e1_recipe=cooltools_e1,expression_source=deseq2]"
    assert any(".placed = " in row for row in plan["plan"])


HINT = ('Have a count matrix rather than a gene table? Declare it with no sheet: external_sets={"rna": {"type": "metric_table", '
        '"adapter": "processed_table", "declare": {"count_matrix": {"path": "<matrix>"}}}} and give '
        'expression_change_count_matrix=["rna"]; the engine drafts the sample sheet from the column names for you to check.')


def test_a_dataset_without_a_reference_condition_says_what_to_give_and_to_declare_once_per_other_condition(tmp_path):
    def none(raw):
        two_conditions(raw)
        raw["defaults"].pop("reference_condition")

    ws = toy_workspace(tmp_path, none)
    matrix = matrix_file(tmp_path, ["gene_id", "230_Unstim", "230_TNF"], [["ENSG7", "2", "6"]])
    _, page = draft_of(ws, declarations(tmp_path, matrix))
    assert ("compared against the reference condition: this dataset declares no reference condition; give "
            "reference_condition=<one of: TNF, Unstimulated> and declare the sheet once for each other condition):") in page
    assert "the call's reference_condition" not in page


def test_a_gene_column_that_had_to_be_guessed_is_named_with_its_label(tmp_path):
    ws = toy_workspace(tmp_path, two_conditions)
    matrix = matrix_file(tmp_path, ["symbol", "230_Unstim", "230_TNF"], [["G7", "2", "6"], ["G9", "4", "1"]])
    _, page = draft_of(ws, declarations(tmp_path, matrix))
    assert ("Gene ids: no column matches the ids of a registered gene set and none is named gene_id; column symbol "
            "(the first that is not a count) is taken: check it.") in page


def test_the_describe_page_of_a_measure_with_a_count_matrix_parameter_says_how_to_declare_one(tmp_path):
    ws = toy_workspace(tmp_path)
    assert HINT in json.dumps(ws.describe([MEASURE]), ensure_ascii=False).replace('\\"', '"')
    assert 'Have a count matrix' not in json.dumps(ws.describe(["compartment_switching"]))   # a measure without such a parameter


def test_the_not_run_page_says_it_when_the_gene_tables_or_the_count_matrix_are_what_is_missing(tmp_path):
    ws = toy_workspace(tmp_path)
    page = needs_page(ws.compose([MEASURE], plan_only=True))
    assert HINT in page and page.index(HINT) < page.index("Nothing ran.")
    other = needs_page(ws.compose(["compartment_switching"], params={"between_conditions": ["enabled"]}, plan_only=True))
    assert "Have a count matrix" not in other
