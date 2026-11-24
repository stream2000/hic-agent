"""C-COMP-1: the type system. What compiles and what is rejected, with every error of one call collected together.

The operators are deliberately unusable (`forbidden`): compiling never executes anything. One test per rule."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
import yaml

from hicagent import checks
from hicagent.compiler import bind_inputs, compile_query, reuse_key
from hicagent.library import load
from hicagent.schema import sha256_json
from tests.helpers.engine import env, operator, toy_workspace


def test_loading_rejects_a_query_with_an_unenforced_requirement(tmp_path):
    query = tmp_path / 'queries' / 'bad' / 'query.yaml'
    query.parent.mkdir(parents=True)
    (tmp_path / 'assetset.yaml').write_text('name: test\n')
    query.write_text(yaml.safe_dump({'name': 'bad', 'kind': 'query', 'requires': ['treated_condition']}))
    with pytest.raises(ValueError, match=r'requires\[0\]'):
        load(tmp_path)


def test_workspace_requirements_compile_with_parameter_references(tmp_path):
    workspace = toy_workspace(tmp_path)
    query = workspace.local / 'queries' / 'parameterized' / 'query.yaml'
    query.parent.mkdir(parents=True)
    query.write_text(yaml.safe_dump({
        'name': 'parameterized', 'kind': 'query', 'inputs': {}, 'steps': [], 'outputs': {},
        'parameters': {
            'resolution': {'type': 'int', 'default': 50_000},
            'resolutions': {'type': 'list[int]', 'default': [50_000]},
            'sample_count': {'type': 'int', 'default': 2},
        },
        'requires': [{'replicates': '$sample_count', 'resolutions': ['$resolution', '$resolutions']},
                     {'replicates': {'min': '$sample_count'}}, {'resolutions': '$resolutions'}],
    }))
    library = workspace.library()
    result = compile_query(library, workspace.dataset, workspace.store, 'parameterized')
    assert not result['errors'] and not result['needs']

    result = compile_query(library, workspace.dataset, workspace.store, 'parameterized',
                           params={'resolution': 12345, 'sample_count': 3})
    assert {error['where'] for error in result['errors']} >= {'requires.replicates.Control', 'requires.resolutions.C1'}
    assert any(error.get('missing') == [12345] for error in result['errors'])


def test_invalid_workspace_requirement_leaves_other_templates_available(tmp_path, caplog):
    workspace = toy_workspace(tmp_path)
    for name, requires in [('bad', ['treated_condition']), ('good', [{'conditions': 2}])]:
        query = workspace.local / 'queries' / name / 'query.yaml'
        query.parent.mkdir(parents=True)
        query.write_text(yaml.safe_dump({'name': name, 'kind': 'query', 'inputs': {}, 'steps': [], 'outputs': {},
                                        'requires': requires}))

    library = workspace.library()
    assert 'bad' not in library.requests()
    assert {'good', 'reference-drf-segments'} <= set(library.requests())
    result = compile_query(library, workspace.dataset, workspace.store, 'good')
    assert not result['errors'] and not result['needs']
    assert any("'bad'" in message and 'requires[0]' in message for message in caplog.messages)
    for operation in (lambda: workspace.run(query='bad'), lambda: workspace.describe('bad')):
        with pytest.raises(ValueError, match=r"Invalid workspace template 'bad'.*requires\[0\]"):
            operation()


def test_include_foreach_and_parameter_priority(env):
    library, dataset, store, _ = env
    dataset.defaults = {**dataset.defaults, "threshold": 0.2}
    result = compile_query(library, dataset, store, "full", {"conditions": ["depleted"], "threshold": 99})
    assert not result["errors"] and not result["needs"]
    assert result["query"] is library.queries["full"]
    assert [step["id"] for step in result["steps"]] == ["score", "ref.score", "ref.call", "compare"]
    assert result["steps"][1]["in"] == {"matrix": "references"}
    assert result["steps"][2]["for_each"] == "ref.score"
    assert result["params"]["conditions"] == ["KD"]
    assert result["param_sources"] == {"conditions": "caller", "reference_condition": "dataset",
                                        "reference_samples": "dataset", "bin_size": "dataset",
                                        "threshold": "caller", "exclude_samples": "query"}
    assert result["steps"][-1]["params"] == {"threshold": 99}
    assert result["how"]["steps"]["total"] == 6  # 3 score + 1 ref score + 1 ref call + compare
    assert result["how"]["samples"]["matrices"] == ["c1", "c2", "k1"]
    assert len(dataset.statted) == 1


def test_bare_multi_output_step_binds_the_track_and_walks_its_objects(env):
    library, dataset, store, _ = env
    library.operators["score"].spec["outputs"]["summary"] = {"type": "delta"}
    query = deepcopy(library.queries["small"])
    query["name"] = "bare-multi-output"
    query["outputs"]["track"] = {"type": "track", "from": "score"}
    query["outputs"]["summary"] = {"type": "delta", "from": "score.summary"}
    result = compile_query(library, dataset, store, query, provide={"matrices": ["mat-c1", "mat-c2"]})
    assert not result["errors"] and not result["needs"]
    score, call = result["steps"]
    assert result["outputs"]["track"]["from"] == "score.track"
    assert result["outputs"]["summary"]["from"] == "score.summary"
    assert call["for_each"] == "score.track"
    assert result["how"]["steps"]["total"] == 4
    bindings = {
        "score": ["track-c1", "summary-c1", "track-c2", "summary-c2"],
        "score.track": ["track-c1", "track-c2"],
        "score.summary": ["summary-c1", "summary-c2"],
    }
    assert bind_inputs(call, bindings, store, each="track-c2") == {"track": ["track-c2"]}


def test_unique_suggestion_and_pending_values(env):
    library, dataset, store, _ = env
    dataset.defaults = {}
    result = compile_query(library, dataset, store, "full")
    assert result["params"]["bin_size"] == 25_000
    assert result["param_sources"]["bin_size"] == "data"
    # the control only selects matrices here (no step reads it): not asked for (compiler.absent_control)
    assert {item["param"] for item in result["needs"]} == {"conditions", "reference_samples"}
    assert result["params"]["threshold"] == 0.1
    assert not result["errors"]


def test_provided_replacements_prune_inputs_and_entire_include(env):
    library, dataset, store, calls = env
    dataset.defaults = {}
    provided = {"tracks": ["track-c2", "track-k1"], "reference": "bnd-control"}
    result = compile_query(library, dataset, store, "full", provide=provided)
    assert not result["errors"] and not result["needs"]
    assert [s["id"] for s in result["steps"]] == ["compare"]
    assert result["steps"][0]["in"] == {"tracks": "tracks", "reference": "reference"}
    assert result["inputs"] == {"tracks": provided["tracks"], "reference": ["bnd-control"]}
    assert result["how"]["steps"] == {"total": 1, "reused": 0, "skipped_by_provided": 3}
    assert dataset.selected == []
    assert dataset.statted == [["track-c2", "track-k1", "bnd-control"]]
    assert calls[0][1] == {"reference": ["bnd-control"], "tracks": provided["tracks"]}


def test_pruning_preserves_shared_upstream_and_output_replacement(env):
    library, dataset, store, _ = env
    query = deepcopy(library.queries["small"])
    query["inputs"]["ready"] = {"type": "boundary", "replaces": "call"}
    query["outputs"]["track"] = {"type": "track", "from": "score"}
    result = compile_query(library, dataset, store, query, provide={"matrices": ["mat-c1"], "ready": "bnd-control"})
    assert [s["id"] for s in result["steps"]] == ["score"]
    assert result["outputs"]["boundary"]["from"] == "ready"
    assert not result["errors"]


def test_errors_needs_and_mismatch_are_collected_together(env, monkeypatch):
    library, dataset, store, _ = env
    query = deepcopy(library.queries["full"])
    query["steps"] += [{"id": "bad", "operator": "absent", "in": []},
                       {"id": "script", "script": "scripts/missing.py", "inputs": {"x": "absent_type"},
                        "outputs": {"x": "delta"}, "in": ["not_a_step"], "params": {}}]
    dataset.changed = [{"where": "dataset.c1", "what": "file changed", "registered": {"size": 1}, "now": {"size": 2}}]
    monkeypatch.setattr(checks, "run_check", lambda *args: {"check": "origin", "result": "mismatch", "line": "measured conflict"})
    query["inputs"]["pending"] = {"type": "boundary", "count": 1}
    query["steps"].append({"id": "static", "operator": "compare", "in": ["tracks", "reference"],
                            "params": {"threshold": 0.1}})
    query["steps"].append({"id": "need", "operator": "compare", "in": ["tracks", "pending"],
                            "params": {"threshold": 0.1}})
    query["outputs"].update({name: {"type": "delta", "from": name} for name in ("bad", "script", "static", "need")})
    result = compile_query(library, dataset, store, query, {"conditions": ["unknown"], "reference_samples": ["missing"], "extra": 1},
                           {"tracks": ["track-c2", "track-k1"], "reference": "bnd-control"})
    wheres = {item["where"] for item in result["errors"]}
    assert {"params.conditions", "params.reference_samples", "params.extra", "dataset.c1", "steps.bad.operator",
            "steps.script.script", "steps.script.inputs.x", "steps.script.in.x"} <= wheres
    assert all("where" in error and "what" in error for error in result["errors"])
    assert result["checks"][0]["result"] == "mismatch"
    assert result["needs"] == [{"input": "pending", "type": "boundary", "count": 1}]


@pytest.mark.parametrize("value,kind", [(True, "int"), ("1", "float")])
def test_bad_parameter_types(env, value, kind):
    library, dataset, store, _ = env
    query = deepcopy(library.queries["small"])
    query["parameters"] = {"p": {"type": kind}}
    result = compile_query(library, dataset, store, query, {"p": value}, {"matrices": ["mat-c1"]})
    error = next(e for e in result["errors"] if e["where"] == "params.p")
    assert error.items() >= {"where": "params.p", "what": "wrong parameter type", "got": value, "expected": kind}.items()
    assert error["got_type"] == type(value).__name__


@pytest.mark.parametrize("field", ["summary", "answer"])
def test_an_output_declaring_summary_or_answer_is_refused_at_compile(env, field):
    library, dataset, store, _ = env
    query = deepcopy(library.queries["small"])
    query["outputs"]["boundary"][field] = "summary.json"
    result = compile_query(library, dataset, store, query, provide={"matrices": ["mat-c1"]})
    assert [e["where"] for e in result["errors"]] == ["outputs.boundary"]


def test_wrong_objects_counts_and_reference_names(env):
    library, dataset, store, _ = env
    query = deepcopy(library.queries["small"])
    query["steps"][0]["in"] = ["typo"]
    result = compile_query(library, dataset, store, query, provide={"matrices": ["bnd-control"], "typo": "not-an-id"})
    assert any(e["where"] == "provide.typo" for e in result["errors"])
    assert any(e["what"] == "unknown or forward input reference" for e in result["errors"])
    query["steps"][0]["in"] = ["matrices"]
    result = compile_query(library, dataset, store, query, provide={"matrices": ["bnd-control"]})
    assert any(e["what"] == "wrong object type" for e in result["errors"])
    result = compile_query(library, dataset, store, query, provide={"matrices": []})
    assert any(e["what"] == "wrong object count" for e in result["errors"])
    result = compile_query(library, dataset, store, query, provide={"matrices": ["missing-id"]})
    assert any(e["what"] == "unknown object" for e in result["errors"])
    assert compile_query(library, dataset, store, "typo")["errors"][0]["what"] == "unknown query"


def test_script_method_errors_are_collected_before_execution(env, tmp_path):
    # Schwarzer receipts 113316-644c52 (final) and 113431-2512a3 (review).
    library, dataset, store, _ = env
    (tmp_path / "step.py").write_text("raise AssertionError('must not import while compiling')\n")
    query = {"name": "script-methods", "inputs": {"m": {"type": "matrix"}}, "steps": [
        {"id": name, "script": "step.py", "in": ["m"], "inputs": {"matrix": "matrix"},
         "outputs": {"track": "track"}, "method": method}
        for name, method in [("final", {"does": "scan", "reference": "cooler public API"}),
                             ("review", {"reference": "cooler / hicreppy"}),
                             ("bad_method", "provenance")]],
        "outputs": {"track": {"type": "track", "from": "final"}}}
    result = compile_query(library, dataset, store, query, base=tmp_path, provide={"m": "mat-c1"})
    assert {e["where"] for e in result["errors"]} == {
        "steps.final.method.reference", "steps.review.method.reference", "steps.bad_method.method"}
    assert all("mapping" in e["expected"] for e in result["errors"])
    for step in query["steps"]:
        step["method"] = {"does": "scan", "reference": {"source": "cooler public API"}, "limits": "QC only"}
    assert not compile_query(library, dataset, store, query, base=tmp_path, provide={"m": "mat-c1"})["errors"]


def test_script_signature_and_actual_params(env, tmp_path):
    library, dataset, store, _ = env
    script = tmp_path / "step.py"
    script.write_text("raise AssertionError('must not import a script while compiling')\n")
    query = {"name": "script", "inputs": {"m": {"type": "matrix"}}, "parameters": {"factor": {"type": "float", "default": 2.5}},
             "steps": [{"id": "script", "script": "step.py", "in": ["m"], "inputs": {"matrix": "matrix"},
                        "outputs": {"track": "track"}, "parameters": {"scale": {"type": "float"}},
                        "params": {"scale": "$factor"}}], "outputs": {"track": {"type": "track", "from": "script"}}}
    result = compile_query(library, dataset, store, query, provide={"m": "mat-c1"}, base=tmp_path)
    assert not result["errors"]
    step = result["steps"][0]
    assert step["script"] == str(script)
    assert step["spec"]["inputs"] == {"matrix": {"type": "matrix"}}
    assert step["spec"]["outputs"] == {"track": {"type": "track"}}
    assert step["params"] == {"scale": 2.5}


def test_checks_slots_dedup_after_and_accept(env, monkeypatch):
    library, dataset, store, calls = env
    library.types["track"]["combine_checks"] = ["bins"]
    library.types["boundary"]["combine_checks"] = ["bins"]
    spec = library.operators["compare"].spec
    spec["checks"] += [{"check": "bins", "on": ["tracks", "reference"]}, {"check": "post", "on": ["delta"], "after": True}]
    query = deepcopy(library.queries["full"])
    query["steps"].append({**query["steps"][-1], "id": "again"})
    monkeypatch.setattr(checks, "run_check", lambda library, name, objects, params, store:
                        calls.append((name, objects, params)) or {"check": name, "result": "mismatch", "line": "measured", "verdicts": []})
    result = compile_query(library, dataset, store, query, {"conditions": ["KD"]},
                           {"tracks": ["track-k1", "track-c2"], "reference": "bnd-control"}, accept=["origin"])
    assert not result["errors"]
    assert [call[0] for call in calls] == ["origin", "bins"]
    assert result["checks"][0]["accepted"] is True and result["checks"][1]["accepted"] is False
    assert result["checks"][0]["key"] == sha256_json({"check": "origin", "objects": {
        "reference": ["bnd-control"], "tracks": ["track-c2", "track-k1"]}})
    scheduled = result["steps"][-1]["checks_after"][0]
    assert {k: scheduled[k] for k in ("check", "on", "params")} == {"check": "post", "on": ["delta"], "params": result["params"]}
    assert scheduled["hint_bindings"]["reference"] == "reference"


def test_checker_error_is_unchecked_and_does_not_block_reuse_prediction(env, monkeypatch):
    library, dataset, store, _ = env
    monkeypatch.setattr(checks, "run_check", lambda *args: (_ for _ in ()).throw(RuntimeError("cannot read fact\ntraceback")))
    result = compile_query(library, dataset, store, "full", provide={"tracks": ["track-c2", "track-k1"], "reference": "bnd-control"})
    assert result["checks"][0]["result"] == "unchecked"
    assert result["checks"][0]["line"] == "cannot read fact"
    assert not result["errors"] and not result["needs"] and store.lookups


def test_reuse_tracks_only_step_dependencies_and_known_upstream(env):
    library, dataset, store, _ = env
    args = {"conditions": ["KD"]}
    first = compile_query(library, dataset, store, "full", args)
    step = first["steps"][0]
    for name in dataset.samples:
        key = reuse_key(library, store, step, {"matrix": ["mat-" + name]})
        store.hits[key] = {"objects": ["track-" + name], "run_id": "previous"}
    result = compile_query(library, dataset, store, "full", {**args, "threshold": 4})
    assert result["how"]["steps"]["reused"] == 4  # c1 also reused in the reference branch
    assert result["steps"][0]["reuse"] == {"status": "reuse", "reused": 3, "total": 3}
    assert result["steps"][2]["reuse"]["status"] == "compute"
    assert result["steps"][-1]["reuse"]["status"] == "runtime"
    key = reuse_key(library, store, step, {"matrix": ["mat-c1"]})
    store.identities["mat-c1"]["facts"]["unused"] = {"value": 10, "source": "declared"}
    assert reuse_key(library, store, step, {"matrix": ["mat-c1"]}) == key
    store.identities["mat-c1"]["facts"]["sample"]["value"] = "renamed"
    assert reuse_key(library, store, step, {"matrix": ["mat-c1"]}) != key


def test_include_binding_errors_and_undefined_params(env):
    library, dataset, store, _ = env
    library.queries["small"]["parameters"] = {"p": {"type": "int"}}
    # Only parameters the included steps use must be bound (select-only ones need not).
    library.queries["small"]["steps"][0]["params"] = {"window": "$p"}
    query = deepcopy(library.queries["full"])
    query["steps"][0]["params"] = {"window": "$undeclared"}
    query["steps"][1]["bind"] = {}
    result = compile_query(library, dataset, store, query)
    assert any(e["where"] == "steps.ref.params" and e["missing"] == ["p"] for e in result["errors"])
    assert not any(e["where"] == "steps.ref.bind.matrices" for e in result["errors"])  # same-name auto-bind
    assert any(e["what"] == "undefined query parameter" for e in result["errors"])


def test_include_parameter_values_are_bound_and_typed(env):
    library, dataset, store, _ = env
    child = library.queries["small"]
    child["parameters"] = {"size": {"type": "int"}}
    child["steps"][0]["params"] = {"window": "$size"}
    query = deepcopy(library.queries["full"])
    query["parameters"]["window"] = {"type": "int", "default": 123}
    query["steps"][1]["params"] = {"size": "$window"}
    result = compile_query(library, dataset, store, query, {"conditions": ["KD"]})
    assert not result["errors"]
    assert result["steps"][1]["params"] == {"window": 123}
    query["steps"][1]["params"] = {"size": "bad"}
    result = compile_query(library, dataset, store, query, {"conditions": ["KD"]})
    assert any(e["where"] == "steps.ref.params.size" and e["what"] == "wrong parameter type" for e in result["errors"])


def test_reuse_content_internal_path_and_reference_versions(env):
    library, dataset, store, _ = env
    result = compile_query(library, dataset, store, "small", provide={"matrices": "mat-c1"})
    step, original = result["steps"][0], store.identities["mat-c1"]
    original["facts"]["reference"] = {"value": {"assembly": "toy"}, "source": "data"}
    library.references["toy"] = {"content": {"fasta": {"sha256": "reference-v1", "size": 1}}}
    key = reuse_key(library, store, step, {"matrix": ["mat-c1"]})
    renamed = deepcopy(original)
    renamed["object_id"] = "same-content"
    store.identities["same-content"] = renamed
    assert reuse_key(library, store, step, {"matrix": ["same-content"]}) == key
    original["internal"] = "/resolutions/25000"
    assert reuse_key(library, store, step, {"matrix": ["mat-c1"]}) != key
    del original["internal"]
    library.references["toy"]["content"]["fasta"]["sha256"] = "reference-v2"
    assert reuse_key(library, store, step, {"matrix": ["mat-c1"]}) != key


def test_reuse_tells_apart_outputs_of_one_bundle(env):
    """Two outputs of one multi-output step share the bundle and its content hash; the primary file tells them apart,
    so a step run on each does not reuse the other's result."""
    library, dataset, store, _ = env
    result = compile_query(library, dataset, store, "small", provide={"matrices": "mat-c1"})
    step, original = result["steps"][0], store.identities["mat-c1"]
    original["content"]["files"] = [{"path": "data/result/a.parquet", "hash": "h1"},
                                    {"path": "data/result/b.parquet", "hash": "h2"}]
    other = deepcopy(original)
    other["object_id"] = "other-output"
    other["content"]["files"] = list(reversed(original["content"]["files"]))
    store.identities["other-output"] = other
    assert reuse_key(library, store, step, {"matrix": ["other-output"]}) != reuse_key(library, store, step,
                                                                                   {"matrix": ["mat-c1"]})


def test_reference_content_ignores_path_and_mtime():
    """Reuse keys take a registered reference file by sha256 and size; moving the code (path) changes nothing."""
    from hicagent.library.load import _content
    record = {"species": "toy", "gc": {25000: {"path": "/code-a/gc.parquet", "size": 3, "mtime_ns": 1, "sha256": "x"}},
              "chromsizes": {"path": "toy/chromsizes.tsv", "size": 2, "sha256": "y", "chromsizes": {"chr1": 10}}}
    moved = deepcopy(record)
    moved["gc"][25000].update(path="/code-b/gc.parquet", mtime_ns=2)
    moved["chromsizes"]["path"] = "/elsewhere/chromsizes.tsv"
    assert _content(moved) == _content(record)
    moved["gc"][25000]["sha256"] = "z"
    assert _content(moved) != _content(record)


def test_bad_selector_values_are_not_sent_to_dataset(env):
    library, dataset, store, _ = env
    result = compile_query(library, dataset, store, "full", {"conditions": 3, "bin_size": "bad"})
    assert len([e for e in result["errors"] if e["what"] == "wrong parameter type"]) == 2
    assert dataset.selected == []


def test_static_check_runs_for_each_registered_object(env):
    library, dataset, store, calls = env
    library.operators["score"].spec["checks"] = [{"check": "bins", "on": ["matrix"]}]
    result = compile_query(library, dataset, store, "small", provide={"matrices": ["mat-c1", "mat-c2"]})
    assert not result["errors"]
    assert [call[1] for call in calls] == [{"matrix": ["mat-c1"]}, {"matrix": ["mat-c2"]}]


def test_foreach_matching_uses_only_the_current_sample_and_union_slots(env):
    from hicagent.compiler import bind_inputs
    library, dataset, store, _ = env
    step = {'id': 'measure', 'for_each': 'matrices', 'in': {
        'matrix': 'matrices', 'track': {'from': 'tracks', 'match': 'sample'},
        'reference': 'reference'}}
    bindings = {'matrices': ['mat-c1', 'mat-k1'], 'tracks': ['track-k1', 'track-c1'],
                'reference': ['bnd-control']}
    c1 = bind_inputs(step, bindings, store, 'mat-c1')
    assert c1 == {'matrix': ['mat-c1'], 'track': ['track-c1'], 'reference': ['bnd-control']}
    step.update(operator='measure', version='source', code='source', runtime='r', params={}, spec={'reads_facts': {}})
    key = reuse_key(library, store, step, c1)
    bindings['tracks'].append('track-c2')
    assert reuse_key(library, store, step, bind_inputs(step, bindings, store, 'mat-c1')) == key
    union = {'id': 'union', 'in': {'tables': ['a', 'b']}}
    assert bind_inputs(union, {'a': ['track-c1'], 'b': ['track-k1']}, store) == {
        'tables': ['track-c1', 'track-k1']}
    bindings['tracks'].remove('track-c1')
    with pytest.raises(ValueError, match="selected 0 objects"):
        bind_inputs(step, bindings, store, 'mat-c1')


def test_groups_are_derived_from_selected_conditions_and_multires_requires(env):
    library, dataset, store, _ = env
    dataset.members = lambda c: [s for s, row in dataset.samples.items() if row['condition'] == c]
    dataset.groups = lambda params: {c: dataset.members(c) for c in [params['reference_condition'], *params['conditions']]}
    dataset.defaults = {**dataset.defaults, 'groups': {'irrelevant': ['absent']}}
    for sample in dataset.samples.values():
        sample['files'] = {'mcool': {'resolutions': {25_000: {}, 100_000: {}}}}
    query = deepcopy(library.queries['full'])
    query['parameters']['groups'] = {'type': 'mapping', 'suggest': 'condition_groups'}
    query['requires'] += [{'replicates': {'min': 1}}, {'resolutions': [25_000, 100_000]}]
    result = compile_query(library, dataset, store, query, {'conditions': ['depleted']})
    assert not result['errors'], result['errors']
    assert result['params']['groups'] == {'Control': ['c1', 'c2'], 'KD': ['k1']}
    assert result['param_sources']['groups'] == 'data'
    query['requires'][-1]['resolutions'].append(10_000)
    bad = compile_query(library, dataset, store, query, {'conditions': ['KD']})
    assert {e['where'] for e in bad['errors']} == {
        'requires.resolutions.c1', 'requires.resolutions.c2', 'requires.resolutions.k1'}


@pytest.mark.parametrize('reference,kind,error', [
    ('score.track', 'delta', 'output types do not match'),
    ('score.absent', 'track', 'unknown output reference'),
])
def test_multi_output_slot_type_checks(env, reference, kind, error):
    library, dataset, store, _ = env
    library.operators['score'].spec['outputs']['extra'] = {'type': 'delta'}
    query = {'name': 'multi', 'parameters': {}, 'inputs': {'matrices': {'type': 'matrix'}},
             'steps': [{'id': 'score', 'operator': 'score', 'in': ['matrices'], 'for_each': 'matrices'}],
             'outputs': {'result': {'type': kind, 'from': reference}}}
    result = compile_query(library, dataset, store, query, provide={'matrices': ['mat-c1']})
    assert [e['what'] for e in result['errors']] == ([error] if error else [])
    assert not result['needs']


def test_slot_references_in_include_survive_replacement_pruning(env):
    library, dataset, store, _ = env
    library.operators['score'].spec['outputs']['extra'] = {'type': 'delta'}
    child = library.queries['small']
    child['steps'][1]['in'] = ['score.track']
    child['steps'][1]['for_each'] = 'score.track'
    query = {'name': 'multi-include', 'parameters': {}, 'inputs': {
        'matrices': {'type': 'matrix'}, 'ready': {'type': 'track', 'replaces': 'unused'}},
        'steps': [{'id': 'unused', 'operator': 'score', 'in': ['matrices'], 'for_each': 'matrices'},
                  {'include': 'small', 'as': 'part', 'bind': {'matrices': 'matrices'}, 'params': {}}],
        'outputs': {'track': {'type': 'track', 'from': 'part.score.track'},
                    'boundary': {'type': 'boundary', 'from': 'part.call.set'}}}
    result = compile_query(library, dataset, store, query,
                           provide={'matrices': ['mat-c1', 'mat-c2'], 'ready': 'track-c1'})
    assert not result['errors'] and not result['needs']
    assert [s['id'] for s in result['steps']] == ['part.score', 'part.call']
    assert result['steps'][1]['in'] == {'track': 'part.score.track'}
    assert result['how']['steps'] == {'total': 4, 'reused': 0, 'skipped_by_provided': 1}
    library.operators['call'].spec['inputs']['track']['type'] = 'delta'
    bad = compile_query(library, dataset, store, query,
                        provide={'matrices': ['mat-c1', 'mat-c2'], 'ready': 'track-c1'})
    assert [e['what'] for e in bad['errors']] == ['input types do not match']


@pytest.mark.parametrize("count,after", [({"min": 0}, False), (1, True)])
def test_empty_binding_respects_count_and_keeps_check_hints(env, count, after):
    from hicagent.compiler import bind_inputs
    library, dataset, store, calls = env
    library.operators["join"] = operator(
        {"matrix": {"type": "matrix", "count": 1},
         "tracks": {"type": "track", "count": count}},
        {"delta": {"type": "delta"}},
        checks=[{"check": "post" if after else "bins",
                 "on": ["delta"] if after else ["matrix", "tracks"], "after": after}])
    query = {"name": "empty-binding", "parameters": {},
             "inputs": {"matrices": {"type": "matrix", "count": 1}},
             "steps": [{"id": "join", "operator": "join",
                        "in": {"matrix": "matrices", "tracks": []}}],
             "outputs": {"delta": {"type": "delta", "from": "join"}}}
    result = compile_query(library, dataset, store, query, provide={"matrices": ["mat-c1"]})
    expected = {"min": 1, "max": 1} if count == 1 else count
    # the error also carries a hint (what count is wanted); the fields below are the contract
    assert [{k: v for k, v in e.items() if k != "hint"} for e in result["errors"]] == ([] if count == {"min": 0} else [{
        "where": "steps.join.in.tracks", "what": "wrong object count",
        "got": 0, "expected": expected}])
    assert not result["needs"]
    step = result["steps"][0]
    check = step["checks_after" if after else "checks_before"][0]
    assert check["hint_bindings"] == {"matrix": "matrices", "tracks": "tracks"}
    assert bind_inputs(step, result["inputs"], store) == {"matrix": ["mat-c1"], "tracks": []}
    if not after:
        assert calls[0][1] == {"matrix": ["mat-c1"], "tracks": []}


@pytest.mark.parametrize('nested', [True])
def test_include_same_named_inputs_autobind(env, nested):
    library, dataset, store, _ = env
    child = 'small'
    if nested:
        library.queries['wrapper'] = {
            'inputs': {'matrices': {'type': 'matrix'}},
            'steps': [{'include': 'small', 'as': 'inner'}],
            'outputs': {'boundary': {'type': 'boundary', 'from': 'inner.boundary'}}}
        child = 'wrapper'
    query = {'name': 'flow', 'inputs': {'matrices': {'type': 'matrix'}},
             'steps': [{'include': child, 'as': 'bnd', 'bind': {'matrices': 'matrices'}}],
             'outputs': {}}
    explicit = compile_query(library, dataset, store, query, provide={'matrices': ['mat-c1']})
    keys = list(store.lookups)
    store.lookups.clear()
    del query['steps'][0]['bind']
    implicit = compile_query(library, dataset, store, query, provide={'matrices': ['mat-c1']})
    assert not implicit['errors'] and not implicit['needs']
    assert implicit['steps'] == explicit['steps'] and store.lookups == keys


@pytest.mark.parametrize('outer_type,minimum', [(None, 1)])
def test_include_missing_bind_names_alias_slot_and_example(env, outer_type, minimum):
    library, dataset, store, _ = env
    # A nominally optional template input is required by its enabled score step.
    library.queries['small']['inputs']['matrices']['count'] = {'min': minimum}
    del library.queries['small']['steps'][0]['for_each']
    query = {'name': 'flow', 'inputs': {} if outer_type is None else {'matrices': {'type': outer_type}},
             'steps': [{'include': 'small', 'as': 'bnd'}], 'outputs': {}}
    result = compile_query(library, dataset, store, query)
    error = next(e for e in result['errors'] if e['where'] == 'steps.bnd.bind.matrices')
    assert error['what'] == 'include input not bound'


@pytest.mark.parametrize('windows', [[500000, 1000000]])
def test_include_declared_outputs_resolve_sweeps_in_outputs_and_inputs(env, windows):
    library, dataset, store, _ = env
    child = deepcopy(library.queries['small'])
    child['steps'][1]['id'] = 'change'
    child['steps'] = [{'id': 'per_window', 'for_values': {'window': windows},
                       'steps': child['steps'], 'outputs': {'changes': 'change.set'}}]
    child['outputs'] = {'changes': {'type': 'boundary', 'from': 'per_window.changes'}}
    library.queries['boundary-change-peaks'] = child
    library.operators['collect'] = operator({'boundaries': {'type': 'boundary', 'count': {'min': 0}}},
                                             {'set': {'type': 'boundary'}})
    query = {'name': 'flow', 'inputs': {'matrices': {'type': 'matrix'}}, 'steps': [
        {'include': 'boundary-change-peaks', 'as': 'bnd', 'bind': {'matrices': 'matrices'}},
        {'id': 'collect', 'operator': 'collect', 'in': {'boundaries': ['bnd.changes']}}],
        'outputs': {'changes': {'type': 'boundary', 'from': 'bnd.changes'}}}
    result = compile_query(library, dataset, store, query, provide={'matrices': ['mat-c1']})
    assert not result['errors'] and not result['needs']
    refs = [f'bnd.per_window.v{i}.change.set' for i in range(len(windows))]
    assert result['steps'][-1]['in'] == {'boundaries': refs}
    assert [spec['from'] for spec in result['outputs'].values()] == refs
    query['steps'][-1]['in']['boundaries'] = refs
    query['outputs'] = {str(i): {'type': 'boundary', 'from': ref} for i, ref in enumerate(refs)}
    internal = compile_query(library, dataset, store, query, provide={'matrices': ['mat-c1']})
    assert internal['steps'] == result['steps']


@pytest.mark.parametrize('positional', [False])
def test_optional_operator_slots_default_to_empty(env, positional):
    from hicagent.compiler import bind_inputs
    library, dataset, store, _ = env
    optional = ['left_peaks', 'right_peaks', 'left_domains', 'right_domains', 'left_tads', 'right_tads']
    library.operators['interval_relations'] = operator(
        {name: {'type': 'boundary', 'count': {'min': 0} if name in optional else 1}
         for name in ['left', 'right', *optional]}, {'relations': {'type': 'delta'}})
    query = {'name': 'flow', 'inputs': {'left': {'type': 'boundary'}, 'right': {'type': 'boundary'}},
             'steps': [{'id': 'new_vs_transitions', 'operator': 'interval_relations',
                        'in': ['left', 'right'] if positional else {
                            'left': 'left', 'right': {'from': 'right', 'match': 'sample'}},
                        **({} if positional else {'for_each': 'left'})}], 'outputs': {}}
    store.add('bnd-query', 'boundary', sample='c1')
    store.identities['bnd-control']['facts']['sample'] = {'value': 'c1'}
    result = compile_query(library, dataset, store, query,
                           provide={'left': 'bnd-query', 'right': 'bnd-control'})
    assert not result['errors'] and not result['needs']
    step = result['steps'][0]
    assert all(step['in'][slot] == [] for slot in optional)
    inputs = bind_inputs(step, result['inputs'], store, None if positional else 'bnd-query')
    assert inputs == {'left': ['bnd-query'], 'right': ['bnd-control'], **dict.fromkeys(optional, [])}
    explicit = deepcopy(query)
    explicit['steps'][0]['in'] = step['in']
    again = compile_query(library, dataset, store, explicit,
                          provide={'left': 'bnd-query', 'right': 'bnd-control'})
    assert reuse_key(library, store, step, inputs) == reuse_key(library, store, again['steps'][0], inputs)


def test_negated_switch_runs_a_branch_only_while_the_switch_is_off():
    from hicagent.compiler import _when
    bind = lambda values: (lambda value, kind, where: values.get(value[1:], value))
    assert _when({'not': '$anchors'}, bind({'anchors': []}), 'w') is True
    assert _when({'not': '$anchors'}, bind({'anchors': ['set']}), 'w') is False
    assert _when(['$loops', {'not': '$anchors'}], bind({'loops': ['on'], 'anchors': []}), 'w') is True
    assert _when(['$loops', {'not': '$anchors'}], bind({'loops': [], 'anchors': []}), 'w') is False


def test_string_parameter_is_a_switch_on_when_not_empty(env):
    # A step that needs an endpoint condition runs once the caller names it (loop-timecourse's per-loop recovery).
    library, dataset, store, _ = env
    library.queries["ended"] = {
        "name": "ended", "parameters": {"endpoint": {"type": "string", "default": ""}},
        "inputs": {"matrices": {"type": "matrix", "count": {"min": 1}}},
        "steps": [{"id": "score", "operator": "score", "in": ["matrices"], "for_each": "matrices"},
                  {"id": "call", "operator": "call", "in": ["score"], "for_each": "score", "when": ["$endpoint"]}],
        "outputs": {"track": {"type": "track", "from": "score"},
                    "boundary": {"type": "boundary", "from": "call", "when": ["$endpoint"]}}}
    off = compile_query(library, dataset, store, "ended", {})
    assert not off["errors"] and [s["id"] for s in off["steps"]] == ["score"]
    on = compile_query(library, dataset, store, "ended", {"endpoint": "untreated"})
    assert not on["errors"] and [s["id"] for s in on["steps"]] == ["score", "call"]


def test_after_step_checks_and_unbound_optional_inputs(env):
    """after: step goes to checks_after_step (run once over every job of the step); an after-check on an optional
    input left unbound does not apply, while a before-check on it still runs with the empty binding."""
    library, dataset, store, calls = env
    library.checks["whole"] = SimpleNamespace()
    library.operators["join"] = operator(
        {"matrix": {"type": "matrix", "count": 1}, "tracks": {"type": "track", "count": {"min": 0}}},
        {"delta": {"type": "delta"}},
        checks=[{"check": "whole", "on": ["matrix"], "after": "step"},
                {"check": "post", "on": ["tracks", "delta"], "after": True},
                {"check": "bins", "on": ["matrix", "tracks"]}])
    query = {"name": "after-step", "parameters": {}, "inputs": {"matrices": {"type": "matrix", "count": {"min": 1}}},
             "steps": [{"id": "join", "operator": "join", "for_each": "matrices", "in": {"matrix": "matrices", "tracks": []}}],
             "outputs": {"delta": {"type": "delta", "from": "join"}}}
    result = compile_query(library, dataset, store, query, provide={"matrices": ["mat-c1", "mat-k1"]})
    assert not result["errors"]
    step = result["steps"][0]
    assert [c["check"] for c in step["checks_after_step"]] == ["whole"]
    assert step["checks_after"] == []
    assert [c["check"] for c in step["checks_before"]] == ["bins"]


def test_dataset_key_names_the_dataset_convention_a_parameter_reads():
    """A family's scale parameter named bin_size can read the dataset's compartment_bin_size; a parameter
    without dataset_key reads the convention of its own name, as before."""
    from hicagent.compiler import parameter_default
    dataset = SimpleNamespace(defaults={'bin_size': 50000, 'compartment_bin_size': 100000}, samples={})
    assert parameter_default(None, dataset, 'bin_size', {'type': 'int', 'dataset_key': 'compartment_bin_size'}, {}) \
        == (100000, 'dataset')
    assert parameter_default(None, dataset, 'bin_size', {'type': 'int'}, {}) == (50000, 'dataset')


def test_requested_reuse_candidates_cannot_create_a_dependency_cycle(env):
    library, dataset, store, _ = env
    library.operators['aggregate'] = operator(
        {'matrices': {'type': 'matrix', 'count': {'min': 1}}, 'cached': {'type': 'track', 'count': {'min': 0}}},
        {'matrix': {'type': 'matrix'}})
    library.operators['aggregate'].spec['reuse_inputs'] = {'cached': {'operator': 'score', 'output': 'track'}}
    query = dict(name='reuse', parameters={}, inputs={'matrices': {'type': 'matrix', 'select': {'samples': ['c1']}}},
                 steps=[{'id': 'before', 'operator': 'score', 'in': {'matrix': 'matrices'}},
                        {'id': 'aggregate', 'operator': 'aggregate', 'in': {'matrices': 'matrices'}},
                        {'id': 'after', 'operator': 'score', 'in': {'matrix': 'aggregate.matrix'}}],
                 outputs={'result': {'type': 'track', 'from': 'after.track'}})
    plan = compile_query(library, dataset, store, query)
    assert not plan['errors'], plan['errors']
    # The later score depends on this aggregation, so only the independently requested earlier result is a candidate.
    aggregate = next(s for s in plan['steps'] if s['id'] == 'aggregate')
    assert aggregate['in']['cached'] == ['before.track']
    assert len(plan['steps']) == 3
