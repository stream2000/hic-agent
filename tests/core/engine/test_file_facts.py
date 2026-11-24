import hashlib
import json
from pathlib import Path

import pytest

from hicagent.importing import declare_sets
from hicagent.mcp_server import needs_page
from hicagent.runtime_protocol import ProtocolError
from hicagent.schema import sha256_file
from tests.helpers.engine import toy_workspace
from tests.core.library.test_count_table_to_gene_table import make_archive


@pytest.mark.parametrize("as_record", [True, False])
def test_count_archive_path_is_hashed_before_dispatch(tmp_path, as_record, monkeypatch):
    ws = toy_workspace(tmp_path)
    counts = make_archive(tmp_path, "counts", "Treatment", ["gene1", "other"], [[3, 2], [1, 4]])
    archive = counts.facts["count_archive"]["path"]
    digest = sha256_file(archive)
    hashed = []
    hash_file = hashlib.file_digest

    def record_hash(stream, *args, **kwargs):
        if stream.name == archive:
            hashed.append(stream.name)
        return hash_file(stream, *args, **kwargs)

    monkeypatch.setattr(hashlib, "file_digest", record_hash)
    sheet = tmp_path / "sample.tsv"
    sheet.write_text("sample\nT1\n")
    genes = tmp_path / "genes.bed"
    genes.write_text("chrA\t0\t1000\tgene1\t0\t+\n")
    common = {"condition": "Treatment", "cell": "toy", "source": "fixture", "role": "input"}
    sets = {
        "rna": {"path": str(sheet), "type": "metric_table", "adapter": "processed_table",
                "declare": {**common, "coordinate_system": "none",
                            "count_archive": {"path": archive} if as_record else archive}},
        "genes": {"path": str(genes), "type": "gene_set", "adapter": "gene_bed", "options": {"header": False},
                  "declare": {**common, "coordinate_system": "0-based half-open", "assembly": "synth1"}},
    }
    flow = {
        "format": 1, "kind": "query", "name": "count-archive", "parameters": {},
        "inputs": {"counts": {"type": "metric_table", "select": {"external_sets": ["rna"]}},
                   "annotation": {"type": "gene_set", "select": {"external_sets": ["genes"]}}},
        "steps": [{"id": "count", "operator": "count_table_to_gene_table", "in": ["counts", "annotation"]}],
        "outputs": {"genes": {"type": "gene_set", "from": "count.genes"}},
    }
    preview = ws.run(flow=flow, external_sets=sets, plan_only=True)
    assert preview["status"] == "completed", preview.get("errors")
    explained = ws.store.read_receipt(preview["run_id"])
    records = explained["expanded"][0]["input_file_records"]
    (files,) = records.values()
    assert files["count_archive"] == {"path": archive, "sha256": digest}
    result = ws.run_plan(preview["plan_id"])
    assert result["status"] == "completed", result
    assert ws.store.resolve(result["outputs"][0]["object_id"]).path.is_file()
    receipt = ws.store.read_receipt(result["run_id"])
    assert receipt["steps"][0]["input_file_records"] == records

    wrong = "0" * 64
    sets["rna"]["declare"]["count_archive"] = {"path": archive, "sha256": wrong}
    refused = ws.run(flow=flow, external_sets=sets, plan_only=True)
    assert refused["status"] == "needs_input"
    error = next(e for e in refused["errors"] if e["where"] == "external_sets.rna.declare.count_archive")
    assert error["expected"] == "sha256:" + wrong
    assert error["actual"] == digest
    assert not ws.store.read_receipt(refused["run_id"])["steps"]
    assert hashed == [archive]

    sets["rna"]["declare"]["count_archive"] = {"path": archive}
    preview = ws.run(flow=flow, external_sets=sets, plan_only=True)
    assert preview["status"] == "completed"
    Path(archive).write_bytes(b"replacement")
    with pytest.raises(ProtocolError) as error:
        ws.run_plan(preview["plan_id"])
    assert error.value.code == "stale_plan"


def test_unknown_condition_page_gives_the_choices_and_argument_form(tmp_path):
    ws = toy_workspace(tmp_path)
    conditions = list(ws.dataset.conditions)
    for name, value, example in [
        ("between_conditions", ["enabled"], conditions),
        ("reference_condition", "enabled", conditions[0]),
    ]:
        result = ws.compose(["compartment_switching"], params={name: value}, plan_only=True)
        assert result["status"] == "needs_input"
        error = next(e for e in result["errors"] if e["where"] == f"params.{name}")
        assert error["options"] == conditions
        page = needs_page(result)
        assert all(condition in page for condition in conditions)
        assert json.dumps({name: example}) in page


@pytest.mark.parametrize("fact", ["count_matrix", "any_declared_file"])
def test_a_declared_file_record_gets_its_digest_from_the_engine_and_a_wrong_one_is_refused(tmp_path, fact):
    # by form, not by name: any declared fact {path[, sha256]} is a file the engine hashes. An agent can write a sample
    # sheet but cannot hash a file, so no route may ask the caller for a digest.
    ws = toy_workspace(tmp_path)
    sheet = tmp_path / "samples.tsv"
    sheet.write_text("sample\tcondition\nbefore\tControl\nafter\tTreatment\n")
    matrix = tmp_path / "counts.tsv"
    matrix.write_text("gene_id\tbefore\tafter\nG7\t2\t6\n")
    declare = {"condition": "Treatment", "cell": "toy", "source": "fixture", "coordinate_system": "none",
               "role": "RNA design", fact: {"path": str(matrix)}}
    sets = {"bulk": {"path": str(sheet), "type": "metric_table", "adapter": "processed_table",
                     "options": {"header": True}, "declare": declare}}
    imported, errors = declare_sets(sets, ws.dataset, ws.store)
    assert not errors
    facts = ws.store.resolve(imported[0]["object_id"]).facts
    assert facts[fact] == {"path": str(matrix.resolve()), "sha256": sha256_file(matrix)}

    declare[fact] = {"path": str(matrix), "sha256": "0" * 64}
    imported, errors = declare_sets(sets, ws.dataset, ws.store)
    [error] = [e for e in errors if e["where"] == f"external_sets.bulk.declare.{fact}"]
    assert error["actual"] == sha256_file(matrix)


def test_no_operator_asks_the_caller_for_a_digest():
    # the engine computes and verifies every declared file's digest; an operator that stops for a missing one only
    # blocks a caller who gave the path (count_matrix_deseq2.R did, until assets 3430b36)
    import re
    sets = Path(__file__).resolve().parents[3] / "assets" / "sets"
    demand = re.compile(r"(stop|raise|abort|ValueError|RuntimeError)\b[^\n]*(SHA-?256|sha256|digest)", re.IGNORECASE)
    found = [f"{path.relative_to(sets)}:{n}: {line.strip()}"
             for path in sorted(sets.glob("*/operators/**/*")) if path.suffix in (".py", ".R", ".r")
             for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1) if demand.search(line)]
    assert not found, found
