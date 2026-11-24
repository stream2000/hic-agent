"""Use the caller-facing input recipe to plan a converted expression contrast."""

from hicagent.schema import sha256_file
from tests.helpers.engine import toy_workspace
from tests.helpers.external_sets import declaration


def test_count_archive_recipe_binds_both_converted_expression_measures(tmp_path):
    ws = toy_workspace(tmp_path)
    annotation = tmp_path / "genes.bed"
    annotation.write_text("chrA\t0\t1000\tgene1\t0\t+\n")
    genes = declaration(annotation, "gene_set", "gene_bed", assembly="synth1")
    recipe = ws.describe("count_archive")["declaration"]
    sets = {"genes": genes}
    for name, condition in (("reference", "Control"), ("changed", "Treatment")):
        sheet = tmp_path / f"{name}.tsv"
        sheet.write_text(f"sample\n{name}\n")
        archive = tmp_path / f"{name}.tar.gz"
        archive.write_bytes(b"plan_only checks the file record without reading the archive")
        sets[name] = {**recipe, "path": str(sheet), "declare": {
            **recipe["declare"], "condition": condition, "cell": "toy",
            "sample": name, "source": "fixture", "role": "expression",
            "count_archive": {"path": str(archive), "sha256": sha256_file(archive)},
        }}
    for measure, selected in (
        ("expression_change_by_compartment_switch", {
            "expression_change_counts": ["changed"], "expression_reference_counts": ["reference"],
        }),
        ("expression_by_compartment", {"expression_counts": ["changed"]}),
    ):
        inputs = ws.describe(measure)["external_inputs"]
        params = {inputs[slot]["parameter"]: names for slot, names in selected.items()}
        params[inputs["expression_annotation"]["parameter"]] = ["genes"]
        result = ws.compose([measure], params=params, external_sets=sets, plan_only=True)
        assert result["status"] == "completed", result.get("errors")
        assert any("count_table_to_gene_table" in step for step in result["plan"])
