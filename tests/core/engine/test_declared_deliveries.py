"""C-DELIV-2: every declared delivery is really delivered or said missing. `delivers:` field checks list every error at once,
includes pass their items up (and `compile_query` keeps the merged list), the shipped templates' paths match the committed
manifest, a real run delivers each declared table or reports it, a failed delivery is said, and result tables are cut to a budget
without losing rows or answers."""
import difflib
import json
import re
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
import yaml

from hicagent.api import has_rows, missing_delivers, public_receipt, record_declared_deliveries
from hicagent.compiler import compile_query
from hicagent.delivery_summary import run_readme
from hicagent.delivers import expand, expand_library, held, merge_measure_delivers
from hicagent.executor import _outputs
from hicagent.library import load
from hicagent.mcp_server import wire
from hicagent.result_rows import ROW_BUDGET, library_settings, method_cards, method_summaries
from hicagent.schema import sha256_file
from tests.helpers.delivery import script_flow
from tests.helpers.engine import env, operator, toy_workspace
from tests.helpers.library import SET


ROOT = Path(__file__).resolve().parents[3]
MANIFEST = Path(__file__).parent / 'fixtures' / 'delivers_paths.yaml'

CHILD = {
    "kind": "fragment", "name": "child", "does": "one measured quantity",
    "inputs": {"matrices": {"type": "matrix"}},
    "parameters": {"extra": {"type": "list[string]", "default": []}},
    "steps": [{"id": "score", "operator": "score", "in": {"matrix": "matrices"}, "for_each": "matrices", "params": {"window": 1}}],
    "outputs": {"tracks": {"type": "track", "from": "score"}},
    "delivers": [
        {"quantity": "per-sample strength", "table": "score/summary.tsv", "columns": ["sample", "value"], "where": {"metric": "s"}},
        {"quantity": "extra detail", "table": "score/extra.tsv", "columns": ["sample"], "when": "extra"},
    ],
}


def parent(steps, delivers=None):
    q = {"name": "request", "kind": "query", "parameters": {"part": {"type": "list[string]", "default": ["on"]}},
         "inputs": {"matrices": {"type": "matrix", "select": {"conditions": ["Control", "KD"]}}},
         "steps": steps, "outputs": {"t": {"type": "track", "from": steps[0]["as"] + ".tracks"}}}
    if delivers is not None:
        q["delivers"] = delivers
    return q


def include(**extra):
    return {"include": "child", "as": "c", "bind": {"matrices": "matrices"}, **extra}


def compiled(env, q, *fragments, params=None):
    library, dataset, store, _ = env
    library.queries.update({f["name"]: deepcopy(f) for f in fragments})
    return compile_query(library, dataset, store, q, params or {})


def switches(item):
    return set(filter(None, re.split(r"[,\u3001]\s*", str(item.get("when") or ""))))


# ---- the field checks and what includes pass up ------------------------------------------------------------------

SHARED_DELIVERY = {"quantity": "per-sample value", "table": "score/summary.tsv", "columns": ["sample", "value"],
                   "measure": "first", "when": "first_enabled"}


@pytest.mark.parametrize("columns", [["sample", "value"], ["sample"], ["sample", "value", "count"]])
def test_measure_deliveries_share_one_declaration_with_the_superset_of_columns(columns):
    second = dict(SHARED_DELIVERY, measure="second", columns=columns, when="second_enabled")
    [merged] = merge_measure_delivers([SHARED_DELIVERY, second])
    assert merged["table"] == SHARED_DELIVERY["table"]
    assert merged["columns"] == max((SHARED_DELIVERY["columns"], columns), key=len)
    assert held(merged, {"first_enabled": [], "second_enabled": ["on"]})
    assert not held(merged, {"first_enabled": [], "second_enabled": []})
    assert not held(merged, {"first_enabled": [], "second_enabled": ["on"]}, measures={"first"})


@pytest.mark.parametrize("change", [{"table": "score/other.tsv"}, {"columns": ["sample", "count"]}])
def test_incompatible_measure_deliveries_name_both_sources(change):
    second = dict(SHARED_DELIVERY, measure="second", **change)
    with pytest.raises(ValueError) as exc:
        merge_measure_delivers([SHARED_DELIVERY, second])
    assert all(name in str(exc.value) for name in ("first", "second"))


def test_different_quantities_of_one_table_stay_separate_items():
    # compartment_sign and compartment_switching both read compartment_orientation/orientation.tsv under their own names
    second = dict(SHARED_DELIVERY, measure="second", quantity="a different value")
    assert merge_measure_delivers([SHARED_DELIVERY, second]) == [SHARED_DELIVERY, second]


def test_different_measures_can_select_different_rows_of_one_table():
    first = dict(SHARED_DELIVERY, where={"analysis": "a"})
    second = dict(first, measure="second", quantity="a different value", where={"analysis": "b"})
    assert merge_measure_delivers([first, second]) == [first, second]


def test_every_field_error_of_the_delivers_list_is_listed_at_once_and_a_childs_come_up_in_the_including_template(env):
    bad = [{"quantity": "a", "table": "x/t.tsv", "columns": ["value"], "colums": ["x"]},
           {"table": "t.tsv", "columns": ["v"], "when": "no_such_switch"},
           {"quantity": "a", "table": "t.tsv", "columns": ["v"]},
           {"quantity": "b", "drop": True, "note": "x"}]
    result = compiled(env, parent([include()], bad), CHILD)
    assert {e["where"] for e in result["errors"]} == {
        "delivers[0]", "delivers[1]", "delivers[1].when", "delivers[2].quantity", "delivers[3]", "delivers"}
    for shape in ({"quantity": "a"}, 5, ["a"], [{"quantity": 1, "table": "t.tsv", "columns": ["v"]}],
                  [{"quantity": ["a"], "table": "t.tsv", "columns": ["v"]}], [{"quantity": "a", "table": 5, "columns": ["v"]}],
                  [{"quantity": "a", "table": "t.tsv", "columns": ["v"], "when": ["x"]}], [{"drop": True}],
                  [{"quantity": ["a"], "drop": True}]):   # each one a named error, not a crash
        assert compiled(env, parent([include()], shape), CHILD)["errors"], shape
        for queries in ({"request": parent([include()], shape), "child": deepcopy(CHILD)},   # own, then included
                        {"request": parent([include()]), "child": dict(deepcopy(CHILD), delivers=shape)}):
            library = SimpleNamespace(queries=queries)
            expand_library(library)
            assert any(library.delivers_errors.values()), shape
    child = dict(CHILD, delivers=[{"quantity": "x", "table": "t.tsv"}])           # an included item missing its columns
    errors = compiled(env, parent([include()]), child)["errors"]
    assert [e["missing"] for e in errors if e["where"].startswith("include c") and e["where"].endswith("delivers[0]")] == [["columns"]]


def test_included_items_come_up_with_their_switches_own_items_override_and_a_drop_removes_by_quantity(env):
    q = parent([include(when="$part")], [{"quantity": "own", "table": "own/t.tsv", "columns": ["v"], "measure": "own_measure"}])
    child = deepcopy(CHILD)
    child["delivers"][0]["measure"] = "score_strength"
    result = compiled(env, q, child)
    assert not result["errors"] and result["switch_scopes"] == {"c": [{"extra": []}]}      # the include's values this run, by alias
    items = q["delivers"]                                                                   # written back to the template
    assert [i["quantity"] for i in items] == ["own", "per-sample strength", "extra detail"]
    assert [i.get("measure") for i in items] == ["own_measure", "score_strength", None]
    assert [switches(i) for i in items] == [set(), {"part"}, {"part", "c.extra"}] and items[1]["table"] == "score/summary.tsv"
    q = parent([include()], [{"quantity": "per-sample strength", "table": "score/summary.tsv", "columns": ["sample", "value"],
                             "where": {"metric": "s", "branch": "main"}, "note": "own wording"},
                            {"quantity": "extra detail", "drop": True}])
    assert not compiled(env, q, CHILD)["errors"]
    assert q["delivers"] == [{"quantity": "per-sample strength", "table": "score/summary.tsv", "columns": ["sample", "value"],
                              "where": {"metric": "s", "branch": "main"}, "note": "own wording"}]
    q = parent([include()], [{"quantity": "nothing delivers this", "drop": True}])
    assert any(e["where"] == "delivers" and e.get("got") == "nothing delivers this" for e in compiled(env, q)["errors"])
    both = parent([include(when={"not": "$part"}), include(when="$part")])      # the two arms of a when/not pair: one item each
    items, errors = expand(env[0], both, None)
    assert not errors and [(i["quantity"], switches(i)) for i in items] == [("per-sample strength", set()), ("extra detail", {"c.extra"})]


def test_a_loaded_template_compiles_with_its_own_list_and_the_shipped_library_merges_without_errors(env):
    library = env[0]
    library.queries.update({"child": deepcopy(CHILD), "request": parent([include()])})
    expand_library(library)
    merged = deepcopy(library.queries["request"]["delivers"])
    assert merged and not compiled(env, "request")["errors"] and library.queries["request"]["delivers"] == merged
    shipped = load(SET)
    assert {name: errors for name, errors in shipped.delivers_errors.items() if errors} == {}
    for name in shipped.requests():                                                        # every include's items reach its parent
        query = shipped.queries[name]
        own = {i["quantity"] for i in shipped.own_delivers[name] or []}
        dropped = {i["quantity"] for i in shipped.own_delivers[name] or [] if i.get("drop")}
        for step in query.get("steps") or []:
            if step.get("include") in shipped.queries:
                child = {i["quantity"] for i in shipped.own_delivers[step["include"]] or []}
                assert child <= {i["quantity"] for i in query["delivers"]} | dropped | own, (name, step["include"])
    version = shipped.query_version("compartment-stratified-domains")          # `delivers:` is metadata: it is not part of the version
    bare = {k: v for k, v in shipped.queries["compartment-stratified-domains"].items() if k != "delivers"}
    assert shipped.query_version(bare, base=shipped.query_dir("compartment-stratified-domains")) == version


def manifest(assets=SET):
    lib = load(assets)
    out = {}
    for name in sorted(lib.requests()):
        groups = {}
        for item in lib.queries[name].get("delivers") or []:
            where = item.get("where") or {}
            entry = item["table"] + (" | " + ", ".join(f"{k}={v}" for k, v in where.items()) if where else "")
            paths = groups.setdefault(item.get("when") or "always", [])
            if entry not in paths:
                paths.append(entry)
        out[name] = {key: groups[key] for key in sorted(groups, key=lambda k: (k != "always", k))}
    return out


def render(data):
    header = "# Delivery paths by query and switch. The always group needs no switch.\n# Regenerate with python -m tests.core.engine.test_declared_deliveries --write.\n"
    return header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=200)


def test_delivery_paths_of_every_shipped_template_match_the_committed_manifest():
    expected, actual = MANIFEST.read_text(), render(manifest())
    diff = "".join(difflib.unified_diff(expected.splitlines(True), actual.splitlines(True), "committed", "from assets/ now"))
    assert not diff, "Delivery paths changed. Regenerate the manifest (python -m tests.core.engine.test_declared_deliveries --write).\n" + diff


# ---- declared tables not delivered are said so ---------------------------------------------------------------------

def receipt(scopes=None, **params):
    return {"delivery_folder": "run", "how": {"params": [{"name": k, "value": v} for k, v in params.items()]},
            "not_produced": {"run/b/gone.tsv": "not produced this run"},
            "switch_scopes": scopes if scopes is not None else
            {"positions": [{"anchor_sets": ["x"]}], "qc": [{"ps_distances": []}, {"ps_distances": [200000]}]}}


def write(root, name, text):
    path = root / "run" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


ITEMS = [
    {"quantity": "present", "table": "a/summary.tsv", "columns": ["value"], "where": {"branch": "main"}},
    {"quantity": "no row selected", "table": "a/summary.tsv", "columns": ["value"], "where": {"branch": "depth"}, "measure": "x_change"},
    {"quantity": "not delivered", "table": "b/gone.tsv", "columns": ["value"]},
    {"quantity": "switch off", "table": "c/off.tsv", "columns": ["value"], "when": "peak_sets"},
    {"quantity": "switch on", "table": "d/on.tsv", "columns": ["value"], "when": "random_baseline"},
    {"quantity": "only when off", "table": "e/not.tsv", "columns": ["value"], "when": "not random_baseline"},
    # an include's switch is read from the run's switch_scopes: on in any instance of that include
    {"quantity": "include switch, negated", "table": "f/inc.tsv", "columns": ["value"], "when": "not positions.anchor_sets"},
    {"quantity": "include switch on", "table": "g/inc.tsv", "columns": ["value"], "when": "qc.ps_distances"},
    {"quantity": "include not expanded", "table": "h/inc.tsv", "columns": ["value"], "when": "loops.depth_seeds"},
]


def test_declared_tables_not_delivered_are_reported_by_quantity_and_only_when_their_switches_are_on(tmp_path):
    write(tmp_path, "a/summary.tsv", "branch\tvalue\nmain\t1\n")
    rows = missing_delivers(ITEMS, receipt(peak_sets=[], random_baseline=True), tmp_path)
    assert {r["check"] for r in rows} == {"delivered_tables"} and {r["result"] for r in rows} == {"missing"}
    named = [next(q for q in (i["quantity"] for i in ITEMS) if f'"{q}"' in r["line"]) for r in rows]
    assert named == ["no row selected", "not delivered", "switch on", "include switch on"]     # off / negated / not expanded: not expected
    assert "x_change" in rows[0]["line"] and "not produced this run" in rows[1]["line"] and len({r["key"] for r in rows}) == 4
    off = missing_delivers(ITEMS, receipt({"qc": [{"ps_distances": []}]}, peak_sets=[], random_baseline=True), tmp_path)
    assert '"include switch on"' not in "".join(r["line"] for r in off)                       # every instance of qc with it off
    for name, text in (("a/summary.tsv", "branch\tvalue\nmain\t1\ndepth\t2\n"), ("b/gone.tsv", "value\n1\n"), ("d/on.tsv", "value\n1\n"),
                       ("g/inc.tsv", "value\n1\n")):
        write(tmp_path, name, text)
    assert missing_delivers(ITEMS[:5] + ITEMS[6:], receipt(random_baseline=True), tmp_path) == []
    shown = public_receipt({"checks": missing_delivers(ITEMS, receipt(random_baseline=False), tmp_path / "empty")})["checks"]
    assert len(shown) == 1 and shown[0]["result"] == "missing" and all(i["quantity"] in shown[0]["line"] for i in ITEMS[:3])


def test_a_declared_table_no_step_of_the_plan_writes_is_kept_in_the_receipt_and_left_out_of_the_reply(tmp_path):
    """N6 (11-19): a boundary request listed four missing checks for loop tables the measure selection left out."""
    plan = dict(receipt(random_baseline=True), expanded=[
        {"id": "kept", "operator": "kept_op", "spec": {"outputs": {"t": {"files": ["result/a/summary.tsv"]}}}},
        {"id": "pair", "operator": "d", "spec": {"outputs": {}}}])
    rows = {r["table"]: r for r in missing_delivers(ITEMS, plan, tmp_path)}
    assert {t: r["in_selection"] for t, r in rows.items()} == {"a/summary.tsv": True, "b/gone.tsv": True,
                                                                      "d/on.tsv": True, "g/inc.tsv": False}
    loops = [{"quantity": "Loop strength", "table": "measure_loops/summary.tsv", "columns": ["value"]}]
    [left] = missing_delivers(loops, plan, tmp_path)
    assert left["result"] == "missing" and left["in_selection"] is False          # kept for detail, flagged for the reply
    track = [{"quantity": "Reference E1", "table": "reference_track/pc1.tsv", "columns": ["E1"]}]
    [kept] = missing_delivers(track, dict(plan, outputs=[{"name": "reference_track"}]), tmp_path)
    assert kept["in_selection"] is True                  # a table in the folder of a kept output is still said when missing
    # an operator method that writes its own result/ folder (loop_pileup juicer_apa) leaves the other method's
    # measure_loops/ tables out of the reply; its own folder's tables are still said when missing
    apa = dict(plan, expanded=[{"id": "apa", "operator": "loop_pileup",
                                "spec": {"outputs": {"summary": {"files": ["result/juicer_apa/*/*/summary.tsv"]}}}}])
    rows = {r["table"]: r["in_selection"] for r in missing_delivers(
        loops + [{"quantity": "APA", "table": "juicer_apa/summary.tsv", "columns": ["value"]}], apa, tmp_path)}
    assert rows == {"measure_loops/summary.tsv": False, "juicer_apa/summary.tsv": True}


def test_missing_table_reports_the_runtime_root_instead_of_advice_for_an_optional_output(tmp_path):
    loss = "the reference track has no usable values"
    table = "comparison/pairs.tsv"
    query = {"name": "contrast", "delivers": [
        {"quantity": "paired difference", "table": table, "measure": "difference", "columns": ["value"]},
    ]}
    run = dict(
        run_id="run-1", dataset="toy", query=query, delivery_folder="result/contrast",
        how={"params": []}, steps=[], outputs=[],
        expanded=[
            {"id": name, "operator": "compare",
             "spec": {"outputs": {"pairs": {"files": [f"result/{table}"]}}}}
            for name in ("full.compare", "depth.compare", "another.compare")
        ],
        unavailable=[
            {"step": "prepare.reference", "reason": loss},
            {"step": "normalize.reference", "reason": "requires the reference", "because": "prepare.reference"},
            {"step": "full.compare", "reason": "requires normalization", "because": "normalize.reference"},
            {"step": "depth.compare", "reason": "requires normalization", "because": "normalize.reference"},
        ],
        failed_steps=[
            {"step": "prepare.other", "reason": "the other reference failed", "left_out": ["another.compare"]},
        ],
        will_not_produce=[
            {"measure": "difference", "kind": "switch off", "why": ["switch off (plots)", "switch off (course)"],
             "give": ["plots", "course"]},
        ],
    )
    run["checks"] = missing_delivers(query["delivers"], run, tmp_path)
    [row] = run["checks"]
    assert row["in_selection"] and row["result"] == "missing"
    assert row["why"], row
    assert row["why"].count(loss) == 1 and "prepare.reference" in row["why"]
    assert "the other reference failed" in row["why"] and "prepare.other" in row["why"]
    readme = run_readme(run, tmp_path, None, query, SET)
    section = readme.split("## Not answered")[1].split("## How far to trust it")[0]
    assert row["why"] in section and "plots" not in section
    # a table switched off at compile time (its reason recorded for the table) keeps the switch advice
    off = dict(run, unavailable=[], failed_steps=[], not_produced={f"result/contrast/{table}": "switch off (plots), not computed"})
    off["checks"] = missing_delivers(query["delivers"], off, tmp_path)
    section = run_readme(off, tmp_path, None, query, SET).split("## Not answered")[1].split("## How far to trust it")[0]
    assert "switch off (plots)" in section and "set plots" in section
    assert "course" not in section


def test_a_real_run_delivers_every_declared_table_with_the_rows_its_where_selects(tmp_path):
    ws = toy_workspace(tmp_path)
    result = ws.run(query="time-course-endpoints", params={"chroms": ["chrA"], "condition_order": ["Control", "Treatment"],
                                                           "measures": ["decay_slope"]})
    assert result["status"] == "completed", result.get("errors")
    assert result["delivers"]
    receipt_ = ws.store.read_receipt(result["run_id"])
    for item in result["delivers"]:
        assert has_rows(tmp_path / item["path"], item.get("where")), item["quantity"]        # the declared count table is really there
        table = pd.read_csv(tmp_path / item["path"], sep="\t")
        assert set(item["columns"]) <= set(table.columns) | {"depth_seed"}, item["quantity"]
    folder = tmp_path / result["delivery_folder"]
    said = [c for c in receipt_["checks"] if c.get("check") == "delivered_tables"]          # what was not delivered is said, and truly absent
    for row in said:
        table, where = row["key"].split(":", 2)[1:]
        assert row["result"] == "missing" and not has_rows(folder / table, json.loads(where) or None), row["key"]
    assert not {(i["table"], json.dumps(i.get("where") or {}, sort_keys=True)) for i in result["delivers"]} & \
        {tuple(r["key"].split(":", 2)[1:]) for r in said}                                    # nothing is both delivered and missing


# ---- a failed delivery is said; the caller's own scripts and files ------------------------------------------------

def test_a_failed_run_is_an_error_on_the_wire_and_carries_its_errors_with_where_and_path():
    error = {"where": "delivery", "what": "FileExistsError: [Errno 17] File exists", "path": "/w/result/x", "hint": "delivery step failed"}
    value = {"status": "failed", "query": {"name": "q"}, "run_id": "run-1", "errors": [error], "hint": error["hint"],
             "deliverables": [{"file": "result/x/a.tsv", "text": "card"}], "methodology": {"title": "m", "text": "t"},
             "judgment": {"text": "j"}, "basis": []}
    result = wire(value)
    assert result.is_error and all(part in result.content[0].text for part in ("FileExistsError", "/w/result/x", "delivery"))
    plain = wire({"status": "failed", "run_id": "run-2", "query": {"name": "q"}, "outputs": [], "how": {},
                  "errors": [{"where": "steps.a", "what": "AssertionError: "}], "hint": "h"})
    assert plain.is_error and "AssertionError" in plain.content[0].text and "run-2" in plain.content[0].text
    assert not wire(dict(value, status="completed")).is_error



def test_a_run_whose_cards_failed_replies_with_the_error_and_where_to_read_not_the_inlined_delivery():
    value = {"status": "completed", "query": {"name": "q"}, "run_id": "run-1", "cards_error": "KeyError: 'verdict'",
             "deliverables": [{"file": "result/q/a.tsv", "text": "card body of a.tsv"}], "methodology": {"title": "Methods", "text": "methods body"},
             "judgment": {"text": "judgment body"}, "basis": [{"file": "result/q/a.tsv", "object_ids": ["o1"], "sha256": "abc", "provenance": "p.json"}]}
    result = wire(value)
    text = result.content[0].text
    assert not result.is_error and "KeyError: 'verdict'" in text and "run-1" in text
    assert not any(body in text for body in ("card body of a.tsv", "methods body", "judgment body", "abc"))

OWN = '''import json
from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    dest = ctx.staging / 'result/own'
    dest.mkdir(parents=True)
    (dest / 'conclusions.json').write_text(json.dumps({'scope': 'chr18', 'claims': [{'id': 'a', 'text': 'up'}]}))
    (dest / 'scc.tsv').write_text('pair\\tvalue\\nC1-C2\\t0.9\\n')
    (dest / 'notes.md').write_text('script notes')
    (dest / 'provenance.json').write_text(json.dumps({'script': 'own provenance'}))
    path = dest / 'table.tsv'
    path.write_text('metric\\tvalue\\nx\\t1\\n')
    return StepOutput(files={'result': path}, facts={'result': {}}, stats={})
'''


def test_the_scripts_own_files_are_kept_beside_the_engines_records_and_the_callers_text_is_attached(project, tmp_path, monkeypatch):
    ws, flow, _, _ = project
    script_flow(flow, "own-delivery", OWN, outputs={"result": "metric_table"})
    work = tmp_path / "work"
    (work / "result").mkdir(parents=True)
    (work / "result/README.md").write_text("plan for the next comparison")
    (work / "result/extra.tsv").write_text("metric\tvalue\nhand\t3\n")
    monkeypatch.chdir(work)
    result = ws.run(flow=str(flow))
    assert result["status"] == "completed", result
    own = result["delivery_folder"] + "/own"
    assert json.loads((work / own / "conclusions.json").read_text())["claims"][0]["text"] == "up"
    assert (work / own / "notes.md").read_text() == "script notes"                      # not rewritten by the engine
    assert json.loads((work / own / "provenance.json").read_text()) == {"script": "own provenance"}
    assert sha256_file(work / own / "notes.md") in (work / own / "engine-notes.md").read_text()
    top = work / result["delivery_folder"]
    assert (work / own / "index.json").is_file() and (top / "receipt.json").is_file() and (top / "provenance.json").is_file()
    cards = {c["file"]: c["text"] for c in result["deliverables"]}                       # a card per script table, read from its content
    assert "C1-C2" in cards[own + "/scc.tsv"] and own + "/engine-notes.md" not in cards
    records = set(result["delivery_info"]["engine_records"])
    assert {own + "/index.json", own + "/engine-notes.md", result["delivery_folder"] + "/receipt.json"} <= records
    assert not records & {own + "/notes.md", own + "/conclusions.json", own + "/scc.tsv"}
    basis = {b["file"]: b for b in result["basis"]}
    assert basis["README.md"]["source"] == "caller_attachment" and basis["README.md"]["sha256"] == sha256_file(work / "result/README.md")
    assert ws.store.get(basis["README.md"]["object_ids"][0])["provenance"]["kind"] == "caller_attachment"
    assert result["asset_coverage"]["attachments"] == ["result/README.md"]
    assert result["asset_coverage"]["untracked_files"] == ["result/extra.tsv"]


def test_partial_delivery_keeps_independent_files_and_puts_the_cause_on_each_first_screen(project, monkeypatch):
    from tests.helpers.delivery import delivery_flow

    ws, flow, assets, _ = project
    monkeypatch.setenv("HICAGENT_MAX_JOBS", "1")
    delivery_flow(flow, value=17)
    query = yaml.safe_load(flow.read_text())
    query["steps"].insert(0, {"id": "read_counts", "operator": "matrix_qc", "in": {"matrix": "source"}})
    query["outputs"]["counts_qc"] = {"type": "matrix_qc_metrics", "from": "read_counts.metrics"}
    flow.write_text(yaml.safe_dump(query))

    # Leave compiler, workers, and delivery in place. The test asset's reader refuses the input at execution.
    reader = assets / "sets/core/operators/matrix_qc.py"
    with reader.open("a") as source:
        source.write('\n\ndef run(ctx, inputs, params):\n    raise ValueError("corrupt counts in test input")\n')

    result = ws.run(flow=str(flow))
    assert result["status"] == "partial", result["errors"]
    top = flow.parent / result["delivery_folder"]
    assert json.loads((top / "analysis/measurement.json").read_text()) == {"value": 17}
    delivered = json.loads((top / "receipt.json").read_text())
    [failure] = delivered["failed_steps"]
    assert failure["step"] == "read_counts" and "corrupt counts in test input" in failure["error"]
    banner = result["hint"].split(" See failed_steps", 1)[0]
    assert "PARTIAL" in banner and "read_counts" in banner and "corrupt counts in test input" in banner
    for name in ("README.md", "cards.md"):
        assert banner in (top / name).read_text().splitlines()[0]
    assert banner in wire(result).content[0].text


@pytest.mark.parametrize("body, line, kind", [
    ("def run(ctx, inputs, params):\n    recovered = 0.5\n    assert recovered == 1\n", 3, "AssertionError"),
    ('def run(ctx, inputs, params):\n    return {}["missing"]\n', 2, "KeyError")])
def test_a_fault_in_the_callers_own_script_is_failed_not_an_engine_fault_and_names_its_file_and_line(project, tmp_path, monkeypatch, body, line, kind):
    ws, flow, _, _ = project
    script_flow(flow, "own-script", body, outputs={"result": "metric_table"})
    monkeypatch.chdir(tmp_path)
    result = ws.run(flow=str(flow))
    assert result["status"] == "failed" and not result.get("failed_steps")              # failed, not partial
    [error] = result["errors"]
    assert error["where"] == "steps.measure" and error["source"] == "caller_script" and "fault" not in error
    assert error["what"].startswith(kind) and f"{flow.parent / 'own-script.py'}:{line}" in error["what"]


def test_a_flows_default_selects_its_sample_over_the_dataset_default_on_run_and_redo(project, tmp_path):
    ws, flow, _, _ = project
    script = r'''from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    path = ctx.staging / 'result' / 'selection' / 'samples.tsv'
    path.parent.mkdir(parents=True)
    samples = inputs['source']
    path.write_text('sample\tcount\n' + ''.join(f"{obj.facts['sample']}\t1\n" for obj in samples))
    return StepOutput(files={'result': path}, facts={'result': {}}, stats={})
'''
    script_flow(flow, "flow-default", script, outputs={"result": "metric_table"},
                parameters={"reference_samples": {"type": "list[sample]", "default": ["C2"]}})
    query = yaml.safe_load(flow.read_text())
    query["inputs"]["source"]["select"]["samples"] = "$reference_samples"
    flow.write_text(yaml.safe_dump(query))
    first = ws.run(flow=flow)
    assert first["status"] == "completed", first
    frozen = ws.store.read_receipt(first["run_id"])["call"]["flow"]
    flow.unlink()
    again = ws.run(flow=frozen)
    for result in (first, again):
        assert result["status"] == "completed", result
        row = next(r for r in result["how"]["params"] if r["name"] == "reference_samples")
        assert (row["value"], row["from"], row.get("unused", False)) == (["C2"], "query", False)
        delivered = tmp_path / result["delivery_folder"] / "selection/samples.tsv"
        assert pd.read_csv(delivered, sep="\t").to_dict("records") == [{"sample": "C2", "count": 1}]


# ---- compile errors that point back at the parameters ---------------------------------------------------------------

def pool_library(library):
    library.operators["pool"] = operator({"matrices": {"type": "matrix", "count": {"min": 2}}}, {"track": {"type": "track"}},
                                         {"order": {"type": "list[sample]", "default": []}})
    library.operators["pairs"] = operator({"tracks": {"type": "track", "count": {"min": 2}}}, {"delta": {"type": "delta"}})


def test_a_list_parameter_inside_a_list_is_flattened_and_a_sample_in_two_roles_names_both_parameters(env):
    pool_library(env[0])
    query = dict(name="roles", parameters={"samples": {"type": "list[sample]"}, "reference_samples": {"type": "list[sample]"},
                                           "comparison_samples": {"type": "list[sample]"}},
                 inputs={"refs": {"type": "matrix", "select": {"samples": "$reference_samples"}},
                         "comps": {"type": "matrix", "select": {"samples": "$comparison_samples"}}},
                 steps=[{"id": "pool", "operator": "pool", "in": {"matrices": ["refs", "comps"]}, "params": {"order": ["$samples", "k1"]}}],
                 outputs={"t": {"type": "track", "from": "pool"}})
    ok = compiled(env, query, params={"samples": ["c1", "c2"], "reference_samples": ["c1", "c2"], "comparison_samples": ["k1"]})
    assert not ok["errors"] and ok["steps"][0]["params"]["order"] == ["c1", "c2", "k1"]
    result = compiled(env, query, params={"samples": ["c1"], "reference_samples": ["c1", "c2"], "comparison_samples": ["c1", "k1"]})
    [error] = [e for e in result["errors"] if e["where"] == "steps.pool.in.matrices"]
    assert error["objects"] == [{"object_id": "mat-c1", "sample": "c1", "refs": ["refs", "comps"]}]
    assert "reference_samples" in error["hint"] and "comparison_samples" in error["hint"]


def test_a_count_error_downstream_points_back_to_the_selecting_parameters_and_an_include_can_bind_an_optional_input_to_empty(env):
    library = env[0]
    pool_library(library)
    query = dict(name="pairs", parameters={"reference_condition": {"type": "condition"}, "exclude_samples": {"type": "list[sample]", "default": []}},
                 inputs={"controls": {"type": "matrix", "select": {"conditions": ["$reference_condition"]}}},
                 steps=[{"id": "score", "operator": "score", "in": ["controls"], "for_each": "controls"},
                        {"id": "pairs", "operator": "pairs", "in": ["score.track"]}], outputs={"d": {"type": "delta", "from": "pairs"}})
    [error] = [e for e in compiled(env, query, params={"exclude_samples": ["c2"]})["errors"] if e["where"] == "steps.pairs.in.tracks"]
    assert all(part in error["hint"] for part in ("inputs.controls", "reference_condition", "exclude_samples", "c2"))
    library.operators["call2"] = operator({"track": {"type": "track", "count": 1}, "reference": {"type": "boundary", "count": {"min": 0, "max": 1}}},
                                          {"set": {"type": "boundary"}})
    optional = dict(name="optional", parameters={"names": {"type": "list"}, "window": {"type": "int"}},
                    inputs={"matrices": {"type": "matrix", "count": {"min": 1}},
                            "extra": {"type": "boundary", "count": {"min": 0, "max": 1}, "select": {"external_sets": "$names"}}},
                    steps=[{"id": "score", "operator": "score", "in": ["matrices"], "for_each": "matrices", "params": {"window": "$window"}},
                           {"id": "call", "operator": "call2", "in": {"track": "score", "reference": "extra"}, "for_each": "score"}],
                    outputs={"set": {"type": "boundary", "from": "call"}})
    outer = dict(name="outer", parameters={"samples": {"type": "list[sample]"}},
                 inputs={"m": {"type": "matrix", "select": {"samples": "$samples"}}},
                 steps=[{"include": "optional", "as": "part", "bind": {"matrices": "m", "extra": []}, "params": {"window": 5}}],
                 outputs={"set": {"type": "boundary", "from": "part.call"}})
    result = compiled(env, outer, optional, params={"samples": ["c1"]})
    assert not result["errors"] and result["steps"][1]["in"] == {"track": "part.score", "reference": []}
    outer["steps"][0]["params"] = {}                                                      # a parameter the included steps use is still required
    errors = compiled(env, outer, params={"samples": ["c1"]})["errors"]
    assert [e["missing"] for e in errors if e["where"] == "steps.part.params"] == [["window"]]


# ---- result tables: rows within a budget, answers first ----------------------------------------------------------------

def make_output(root, suffix, frame):
    data = root / "objects" / "object1" / "data"
    data.mkdir(parents=True)
    path = data / f"answer.{suffix}"
    if suffix == "parquet":
        frame.to_parquet(path)
    elif suffix == "tsv":
        frame.to_csv(path, sep="\t", index=False)
    else:
        path.write_text(frame.to_json(orient="records"))
    identity = {"type": "table", "content": {"files": [{"path": f"data/answer.{suffix}"}]}, "label": {}}
    store = SimpleNamespace(root=root, get=lambda oid: identity)
    return store, {"outputs": {"answer": {"type": "table", "from": "final"}}}, {"final": ["object1"], "intermediate": ["ignored"]}


@pytest.mark.parametrize("suffix", ["parquet", "tsv", "json"])
def test_only_declared_outputs_reach_the_receipt_with_their_rows_and_the_wire_keeps_them(tmp_path, suffix):
    store, compiled_, bindings = make_output(tmp_path, suffix, pd.DataFrame({"sample": ["C1", "T1"], "score": [1.25, 2.5]}))
    receipt_ = {"outputs": [], "summary": {}, "status": "completed"}
    _outputs(SimpleNamespace(types={"table": {"storage": suffix}}), store, compiled_, bindings, tmp_path / "run", receipt_)
    assert [o["name"] for o in receipt_["outputs"]] == ["answer"]
    table = receipt_["outputs"][0]["table"]
    frame = pd.read_csv(pd.io.common.StringIO(table["text"]), sep="\t")
    assert frame.to_dict("list") == {"sample": ["C1", "T1"], "score": [1.25, 2.5]}
    assert table["total_rows"] == table["shown_rows"] == 2 and not table["truncated"]
    assert json.loads(wire(receipt_).content[0].text) == receipt_


def test_rows_are_cut_to_one_shared_budget_with_the_full_path_and_several_objects_are_counted(tmp_path):
    store, compiled_, bindings = make_output(tmp_path, "parquet", pd.DataFrame({"sample": ["x" * 100] * 200}))
    compiled_["outputs"]["other"] = dict(compiled_["outputs"]["answer"])
    library, receipt_ = SimpleNamespace(types={"table": {"storage": "parquet"}}), {"outputs": [], "summary": {}, "status": "stopped"}
    _outputs(library, store, compiled_, bindings, tmp_path / "run", receipt_)
    assert sum(len(o["table"]["text"]) for o in receipt_["outputs"]) <= ROW_BUDGET
    for output in receipt_["outputs"]:
        table = output["table"]
        assert table["total_rows"] == 200 and 0 < table["shown_rows"] < 200 and table["truncated"] and Path(table["path"]).exists()
        assert pd.read_parquet(table["path"]).shape == (200, 1)                           # the full table is on disk
    import shutil
    shutil.copytree(tmp_path / "objects/object1", tmp_path / "objects/object2")
    bindings["final"], receipt_["outputs"] = ["object1", "object2"], []
    _outputs(library, store, compiled_, bindings, tmp_path / "run", receipt_)
    assert receipt_["outputs"][0]["count"] == 2
    shown = pd.read_csv(pd.io.common.StringIO(receipt_["outputs"][0]["table"]["text"]), sep="\t", comment="[")
    assert set(shown.iloc[:, 0]) >= {"object1", "object2"}


def test_method_notes_cover_only_completed_jobs_with_their_resolved_values_and_recorded_library_settings():
    specs = [{"id": "a", "operator": "score", "spec": {"does": "log2; NaN retained", "reference": {"same": ["formula"], "differs": ["NaN"]},
                                                      "params": {"window": {"default": 500000}, "optional": {"default": None}, "group": {}}}},
             {"id": "b", "operator": "never", "spec": {"does": "not reached"}}]
    jobs = [{"id": "a", "status": "completed", "params": {"window": 500000, "optional": None, "group": "KD"}},
            {"id": "a", "status": "completed", "params": {"window": 250000, "optional": None, "group": "KD"}},
            {"id": "b", "status": "failed", "params": {}}]
    [card] = method_cards(specs, jobs)
    assert "500000" in card and "250000" in card and "never" not in card
    [line] = method_summaries(specs, jobs)                                                 # only what differs from the default, required kept
    assert "250000" in line and "500000" not in line and "optional" not in line and "KD" in line
    assert method_summaries([{"id": "a", "operator": "a", "spec": {"params": {"window": {"default": 500000}}}}],
                            [{"id": "a", "status": "completed", "params": {"window": 500000}}])
    declared = {"cooltools.saddle min_diag": {"value": "registered with the weight column", "default": 3, "basis": "Matches the balancing mask."},
                "never recorded": {"value": "x", "default": "y", "basis": "Never shown."}}
    steps = [{"id": "saddle", "operator": "saddle", "params": {}, "spec": {"does": "Bins by strength.", "settings": declared}}]
    done = [{"id": "saddle", "status": "completed", "params": {}, "inputs": {}, "settings": {"cooltools.saddle min_diag": 2}}] * 2
    [(key, jobs_)] = library_settings(steps, done).items()
    assert key[0] == "saddle" and "min_diag=2" in key[1] and "3" in key[1] and jobs_ == ["saddle"]
    assert not any("never recorded" in k[1] for k in library_settings(steps, done))


if __name__ == "__main__":
    if sys.argv[1:] == ["--write"]:
        MANIFEST.write_text(render(manifest()))
    else:
        sys.stdout.write(render(manifest()))


def test_fixed_loop_count_delivery_belongs_to_the_selected_pooled_or_per_sample_measure(tmp_path):
    from hicagent.api import asked_delivers
    from hicagent.compiler import measure_registry

    registry = measure_registry(load(SET))
    tables = {'reference_loops': 'call_loops/summary.tsv',
              'loop_count_per_sample': 'loop_pair_retention/summary.tsv'}
    declarations = [dict(next(item for item in registry[measure]['delivers'] if item['table'] == path),
                         measure=measure) for measure, path in tables.items()]
    query = {'delivers': declarations}
    for measure, path in tables.items():
        plan = dict(receipt(anchor_sets=[], registered_positions=[]), checks=[],
                    left_out_measures=[{'measure': other} for other in tables if other != measure],
                    delivery_info={'files': {f'run/{path}': {}}})
        write(tmp_path, path, 'sample\tcondition\tmetric\tvalue\nC1\tControl\tloop_count\t7\n')
        assert [(item['measure'], item['table']) for item in asked_delivers(query, plan)] == [(measure, path)]
        record_declared_deliveries(query, plan, tmp_path, None)
        assert [(item['measure'], item['path']) for item in plan['delivers']] == [(measure, f'run/{path}')]
        assert plan['checks'] == []


def test_an_unkept_conditional_delivery_is_not_reported_missing_for_a_same_folder_table(tmp_path):
    from hicagent.api import record_declared_deliveries

    table = 'call_loops/summary.tsv'
    item = {'measure': 'loop_count_per_sample', 'quantity': 'Pooled loop counts', 'table': table,
            'columns': ['view', 'metric', 'value'], 'where': {'view': 'chrom', 'metric': 'loop_count'}}
    run = receipt()
    path = f"{run['delivery_folder']}/{table}"
    write(tmp_path, table, 'sample\tmetric\tvalue\nc1\tloop_count\t7\n')
    run.update(checks=[], delivery_info={'files': {path: {}}},
               coverage_ledger=[{'kind': 'table', 'state': 'not_applicable', 'measure': None, 'output': None, 'step': None,
                                 'facts': {'table': table, 'line': 'not applicable: no conditional delivery producer was kept'}}])
    record_declared_deliveries({'delivers': [item]}, run, tmp_path, None)
    assert run['delivers'] == []
    assert run['checks'] == []


def test_composed_measure_finds_tables_delivered_under_its_output_ports(tmp_path):
    ws = toy_workspace(tmp_path)
    result = ws.compose(["region_contact_counts"], params={"contact_regions": ["chrA:0-20000"]})
    assert result["status"] == "completed", result.get("errors")
    receipt_ = ws.store.read_receipt(result["run_id"])
    regional = [item for item in receipt_["delivers"] if item["measure"] == "region_contact_counts"]
    assert {item["path"].removeprefix(result["delivery_folder"] + "/") for item in regional} == {
        "samples/samples.tsv", "conditions/conditions.tsv",
        # the regions one bin wider and narrower are computed beside the regions as given (4B-C3, axis region_window)
        "samples_shifted/samples_shifted.tsv", "conditions_shifted/conditions_shifted.tsv",
        # the summary step delivers the levels table of the readings (dev cards S3-16..S3-20: summaries among the delivered tables)
        "region_contact_counts_summary_levels/levels.tsv",
    }
    assert all(has_rows(tmp_path / item["path"], item.get("where")) for item in regional)
    assert "region_contact_counts" in receipt_["card_details"]["measures"]


def test_declared_pair_table_resolves_every_matching_split_file(tmp_path):
    from hicagent.api import record_declared_deliveries

    item = {"measure": "domain_strength", "quantity": "Domain pairs", "table": "compare/pairs.tsv",
            "columns": ["analysis", "left", "right"], "where": {"analysis": "strength"}}
    run = receipt()
    run["checks"] = []
    paths = [f"compare/strength/w{window}/pairs.tsv" for window in (200, 500)]
    texts = {path: f"analysis\tleft\tright\twindow\nstrength\t1\t2\t{window}\n"
             for path, window in zip(paths, (200, 500))}
    texts["compare/count/pairs.tsv"] = "analysis\tleft\tright\ncount\t1\t2\n"
    run["delivery_info"] = {"files": {
        f"{run['delivery_folder']}/{path}": {"operator": "compare", "step": path.split("/")[1]}
        for path in texts}}
    for path, table in texts.items():
        write(tmp_path, path, table)
    record_declared_deliveries({"delivers": [item]}, run, tmp_path, None)

    assert run["checks"] == []
    assert run["delivers"][0]["paths"] == [f"{run['delivery_folder']}/{path}" for path in paths]


def test_completed_export_missing_its_advertised_table_is_a_delivery_error(tmp_path):
    from hicagent.api import record_declared_deliveries
    from hicagent.delivery import DeliveryDeclarationError

    run = receipt()
    run.update(checks=[], outputs=[{"name": "value", "object_id": "met-1"}],
               steps=[{"id": "score", "status": "completed", "outputs": ["met-1"]}],
               expanded=[{"id": "score", "operator": "score",
                          "spec": {"outputs": {"value": {"files": ["result/score/summary.parquet"]}}}}])
    query = {"delivers": [{"quantity": "Sample strength", "table": "score/summary.tsv", "columns": ["value"]}]}
    with pytest.raises(DeliveryDeclarationError, match="score/summary.tsv"):
        record_declared_deliveries(query, run, tmp_path, None)


@pytest.mark.parametrize("recorded_switch", [False, True])
def test_a_produced_table_with_no_matching_rows_does_not_get_switch_advice(tmp_path, recorded_switch):
    from hicagent.api import record_declared_deliveries

    item = {"quantity": "paired difference", "table": "compare/pairs.tsv", "measure": "difference",
            "columns": ["value"], "where": {"branch": "main"}}
    query = {"name": "contrast", "delivers": [item]}
    write(tmp_path, "compare/primary/pairs.tsv", "branch\tvalue\ndepth\t3\n")
    run = dict(receipt(), run_id="run-1", dataset="toy", query=query, checks=[], outputs=[],
               steps=[{"id": "compare", "status": "completed", "inputs": {}}],
               expanded=[{"id": "compare", "operator": "compare", "spec": {}}],
               delivery_info={"files": {"run/compare/primary/pairs.tsv": {
                   "operator": "compare", "step": "compare", "source": "asset"}}},
               will_not_produce=[{"measure": "difference", "kind": "switch off", "whole": False,
                                  "why": ["switch off (plots)"], "give": ["plots"]}])
    if recorded_switch:
        run["not_produced"]["run/compare/pairs.tsv"] = "switch off (plots), not computed"
    record_declared_deliveries(query, run, tmp_path, None)

    [check] = run["checks"]
    assert check["result"] == "missing"
    assert check["why"] == "the table has no row that where selects"
    section = run_readme(run, tmp_path, None, query, SET).split("## Not answered")[1].split("## How far to trust it")[0]
    assert "plots" not in section


def test_nested_delivery_keeps_its_rows_separate_from_a_shared_table(tmp_path):
    ws = toy_workspace(tmp_path)
    flow = tmp_path / 'associations.yaml'
    nested = 'association/first/values.tsv'
    flat = 'association/values.tsv'
    items = [{'quantity': label, 'table': table, 'columns': ['analysis']}
             for label, table in [('first', nested), ('second', flat)]]
    script_flow(flow, 'associations', """
from hicagent.schema import StepOutput

def run(ctx, inputs, params):
    path = ctx.staging / 'result' / 'association' / params['key'] / 'values.tsv'
    path.parent.mkdir(parents=True)
    path.write_text('analysis\\n' + params['key'] + '\\n')
    return StepOutput(files={'values': path}, facts={}, stats={})
""", delivers=items)
    query = yaml.safe_load(flow.read_text())
    step = query['steps'][0]
    query['steps'] = [dict(step, id=label, params={'key': label}) for label in ('first', 'second')]
    query['outputs'] = {label: {'from': label, 'type': 'metric_table'} for label in ('first', 'second')}
    flow.write_text(yaml.safe_dump(query))

    result = ws.run(flow=str(flow))
    assert result['status'] == 'completed', (result.get('errors'), result.get('failed_steps'))
    tables = {item['table']: item for item in result['delivers']}
    assert tables.keys() == {nested, flat}
    for path, label in [(nested, 'first'), (flat, 'second')]:
        item = tables[path]
        assert item.get('paths', [item['path']]) == [item['path']]
        assert pd.read_csv(tmp_path / item['path'], sep='\t')['analysis'].tolist() == [label]


def test_split_compose_checks_only_the_current_delivery(tmp_path):
    query = {"delivers": [
        {"table": "strength/summary.tsv", "quantity": "Strength"},
        {"table": "motifs/summary.tsv", "quantity": "Orientation", "measure": "orientation"},
        {"table": "motifs/loops.tsv", "quantity": "Per-loop orientation", "measure": "orientation"},
    ]}
    plan = dict(receipt(), composed={"measures": ["orientation"]}, checks=[], expanded=[
        {"id": "motifs", "operator": "motifs", "spec": {"outputs": {}}}])
    write(tmp_path, "motifs/summary.tsv", "value\n1\n")
    plan["delivery_info"] = {"files": {f"{plan['delivery_folder']}/motifs/summary.tsv": {"step": "motifs"}}}

    record_declared_deliveries(query, plan, tmp_path, None)

    assert [row["table"] for row in plan["delivers"]] == ["motifs/summary.tsv"]
    assert [row["table"] for row in plan["checks"]] == ["motifs/loops.tsv"]
