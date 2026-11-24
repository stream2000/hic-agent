"""C-COMP-2: includes and fragments. Same-named parameters pass down and an explicit value wins, every parameter an
include reads reaches it, an alias parameter reaches every sweep copy, and slots bind (mock operators, nothing runs)."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from hicagent import open_workspace
from hicagent.compiler import _expand, _refs, compile_query, include_bindings
from hicagent.delivery import path_identity
from hicagent.library.load import Operator
from tests.helpers.synthetic import synthetic_registry


def forbidden(*args, **kwargs):
    pytest.fail("compilation invoked an operator")


class Store:
    def __init__(self):
        self.identities = {}

    def add(self, name, kind, sample=None, condition=None):
        facts = {k: {"value": v, "source": "data"} for k, v in {"sample": sample, "condition": condition}.items() if v}
        self.identities[name] = {"object_id": name, "type": kind, "content": {"hash": "hash-" + name}, "facts": facts}

    def get(self, name):
        return self.identities[name]

    def resolve(self, name):
        return SimpleNamespace(internal=None)

    def reuse(self, key):
        return None


class Dataset:
    raw = {"assembly": "hg38"}
    name = "toy"
    conditions = {"Control": {}, "KD": {}}
    samples = {"c1": {"condition": "Control"}, "k1": {"condition": "KD"}}
    defaults = {"reference_condition": "Control"}
    time_axis = None
    external_sets = {}

    def group_times(self, groups):
        return {}

    def members(self, condition):
        return [name for name, row in self.samples.items() if row["condition"] == condition]

    def derived_only(self, condition):
        return False

    def time_groups(self, exclude=()):
        return None

    def options(self, kind):
        return {"condition": list(self.conditions), "sample": list(self.samples)}.get(kind, [])

    def select(self, spec, params, store):
        return ["mat-" + s for s in self.samples]

    def file_errors(self, ids, store):
        return []


def operator(inputs, outputs, params=None):
    return Operator(spec={"inputs": inputs, "outputs": outputs, "params": params or {}, "checks": []},
                    run=forbidden, version="v1")


FRAGMENT = {
    "kind": "fragment", "name": "strength", "does": "Measure one quantity per sample.",
    "inputs": {"matrices": {"type": "matrix"}},
    "parameters": {"window": {"type": "int", "default": 100}, "chroms": {"type": "list[string]", "default": ["chr1"]},
                   "seed": {"type": "int", "default": 0}},
    "steps": [{"id": "score", "operator": "score", "in": {"matrix": "matrices"}, "for_each": "matrices",
               "params": {"window": "$window", "chroms": "$chroms", "seed": "$seed"}},
              {"id": "call", "operator": "call", "in": {"track": "score"}, "for_each": "score", "params": {"cutoff": 0.5}}],
    "outputs": {"tracks": {"type": "track", "from": "score"}, "calls": {"type": "track", "from": "call"}},
}


@pytest.fixture
def env(tmp_path):
    library = SimpleNamespace(
        root=tmp_path, types={k: {} for k in ("matrix", "track", "table")}, references={}, checks={},
        operators={"score": operator({"matrix": {"type": "matrix", "count": 1}}, {"out": {"type": "track"}},
                                     {"window": {"type": "int"}, "chroms": {"type": "list[string]"}, "seed": {"type": "int"},
                                      "smooth": {"type": "int", "default": 1}}),
                   "call": operator({"track": {"type": "track", "count": 1}}, {"out": {"type": "track"}},
                                    {"cutoff": {"type": "float"}, "min_size": {"type": "int", "default": 2}}),
                   "tabulate": operator({"values": {"type": ["track", "table"], "count": {"min": 1}}}, {"out": {"type": "table"}})},
        queries={"strength": FRAGMENT})
    library.query_dir = lambda name: tmp_path / name
    store = Store()
    for sample, row in Dataset.samples.items():
        store.add("mat-" + sample, "matrix", sample, row["condition"])
    return library, Dataset(), store


def template(steps, parameters=None):
    return {"name": "request", "kind": "query", "parameters": parameters or {},
            "inputs": {"matrices": {"type": "matrix", "select": {"conditions": ["Control", "KD"]}}},
            "steps": steps, "outputs": {"t": {"type": "track", "from": steps[-1].get("as", steps[-1].get("id")) + ".tracks"
                                              if "include" in steps[-1] else steps[-1]["id"]}}}


def params_of(result, step_id):
    return next(s for s in result["steps"] if s["id"] == step_id)["params"]


def test_same_named_parameters_pass_down_and_explicit_wins(env):
    library, dataset, store = env
    q = template([{"include": "strength", "as": "main", "bind": {"matrices": "matrices"}, "params": {"seed": 7}}],
                 {"window": {"type": "int", "default": 500}, "seed": {"type": "int", "default": 3}})
    result = compile_query(library, dataset, store, q, {})
    assert not result["errors"]
    # window: parent declares it -> inherited; seed: written in the include -> explicit; chroms: fragment default.
    assert params_of(result, "main.score") == {"window": 500, "chroms": ["chr1"], "seed": 7, "smooth": 1}
    assert result["includes"]["main"]["params"] == {"window": "inherited", "chroms": "default", "seed": "explicit"}
    caller = compile_query(library, dataset, store, q, {"window": 900})
    assert params_of(caller, "main.score")["window"] == 900


def test_include_bindings_is_the_one_rule():
    step = {"include": "strength", "as": "a", "params": {"seed": "$depth_seed"}}
    assert include_bindings(step, FRAGMENT, {"window": "$window", "seed": "$seed"}) == {
        "window": ("$window", "inherited"), "seed": ("$depth_seed", "explicit")}


def test_sweep_variable_passes_into_an_include_in_its_block(env):
    library, dataset, store = env
    q = template([{"id": "per_window", "for_values": {"window": "$windows"},
                   "steps": [{"include": "strength", "as": "main", "bind": {"matrices": "matrices"}}],
                   "outputs": {"tracks": "main.tracks"}},
                  {"id": "collect", "operator": "tabulate", "in": {"values": "per_window.tracks"}}],
                 {"windows": {"type": "list[int]", "default": [10, 20]}})
    q["outputs"] = {"t": {"type": "table", "from": "collect"}}
    result = compile_query(library, dataset, store, q, {})
    assert not result["errors"]
    assert params_of(result, "per_window.v0.main.score")["window"] == 10
    assert params_of(result, "per_window.v1.main.score")["window"] == 20
    assert result["includes"]["per_window.v1.main"]["params"]["window"] == "inherited"


def test_caller_sets_alias_parameter_and_unwritten_step_parameter(env):
    library, dataset, store = env
    q = template([{"include": "strength", "as": "main", "bind": {"matrices": "matrices"}}])
    result = compile_query(library, dataset, store, q, {"main.chroms": ["chr2"], "main.call.min_size": 5})
    assert not result["errors"]
    assert params_of(result, "main.score")["chroms"] == ["chr2"]
    assert params_of(result, "main.call") == {"cutoff": 0.5, "min_size": 5}
    assert result["includes"]["main"]["params"]["chroms"] == "caller"
    row = next(r for r in result["how"]["params"] if r["name"] == "main.chroms")
    assert {k: row[k] for k in ("value", "from", "level", "origin")} == dict(value=["chr2"], level="runtime_slot", **{"from": "caller", "origin": "caller"})
    assert next(s for s in result["steps"] if s["id"] == "main.score")["param_refs"]["chroms"] == "$main.chroms"


def test_alias_parameter_applies_to_every_sweep_copy(env):
    library, dataset, store = env
    q = template([{"id": "per_window", "for_values": {"window": [10, 20]},
                   "steps": [{"include": "strength", "as": "main", "bind": {"matrices": "matrices"}}],
                   "outputs": {"tracks": "main.tracks"}},
                  {"id": "collect", "operator": "tabulate", "in": {"values": "per_window.tracks"}}])
    q["outputs"] = {"t": {"type": "table", "from": "collect"}}
    result = compile_query(library, dataset, store, q, {"main.seed": 4})
    assert not result["errors"]
    assert [params_of(result, f"per_window.v{i}.main.score")["seed"] for i in (0, 1)] == [4, 4]


def test_fixed_values_and_unknown_names_are_errors_with_reasons(env):
    library, dataset, store = env
    q = template([{"include": "strength", "as": "main", "bind": {"matrices": "matrices"}, "params": {"window": 250}}])
    result = compile_query(library, dataset, store, q, {"main.window": 1, "main.call.cutoff": 0.9,
                                                         "main.nope": 1, "other.window": 2})
    got = {e["where"]: e for e in result["errors"]}
    assert got["params.main.window"]["what"] == "fixed by the template" and got["params.main.window"]["fixed"] == 250
    assert got["params.main.call.cutoff"]["what"] == "fixed by the template"
    assert got["params.main.nope"]["what"] == "unknown included parameter"
    assert got["params.other.window"]["what"] == "unknown include alias or step"


def test_named_group_is_one_copy_and_names_the_branch(env):
    """A block without for_values (redesign step 1: the depth-baseline measurements) expands once, keeps
    its id in the step ids, exports its outputs, and gives its steps that branch."""
    library, dataset, store = env
    q = template([{"id": "depth_baseline",
                   "steps": [{"include": "strength", "as": "base", "bind": {"matrices": "matrices"}},
                             {"id": "again", "operator": "call", "in": {"track": "base.tracks"}, "for_each": "base.tracks",
                              "params": {"cutoff": 0.1}}],
                   "outputs": {"calls": "again"}}])
    q["outputs"] = {"t": {"type": "track", "from": "depth_baseline.calls"}}
    result = compile_query(library, dataset, store, q, {})
    assert not result["errors"]
    assert [s["id"] for s in result["steps"]] == ["depth_baseline.base.score", "depth_baseline.base.call", "depth_baseline.again"]
    assert path_identity(result["labels"]["depth_baseline.again"]) == {"branch": "depth_baseline"}
    assert path_identity(result["labels"]["depth_baseline.base.score"]) == {"branch": "depth_baseline"}
    from hicagent.finding import outline
    assert outline(q)[:2] == ["depth_baseline:", "  base = include strength"]


def test_parameter_draws_expand_to_explicit_independent_steps_and_collect_refs():
    child = {'inputs': {'matrix': {'type':'matrix'}}, 'parameters': {'seed': {'type':'int'}},
             'steps':[{'id':'draw','operator':'sample','in':['matrix'],'params':{'seed':'$seed'},'for_each':'matrix'}]}
    lib = SimpleNamespace(queries={'sample-one':child}, query_dir=lambda _:Path('.'))
    query = {'steps':[
        {'id':'draws','for_values':{'seed':'$seeds'},'steps':[
            {'include':'sample-one','as':'sample','bind':{'matrix':'matrices'},'params':{'seed':'$seed'}}],
         'outputs':{'all':'sample.draw'}},
        {'id':'collect','operator':'collect','in':{'tables':'draws.all'}}]}
    before = deepcopy(query)
    errors = []
    flat = _expand(lib,query,Path('.'),errors,lambda v,k,w:v,parameters={'seeds':[19,3]})
    assert not errors and query == before
    assert [s['id'] for s in flat] == ['draws.v0.sample.draw','draws.v1.sample.draw','collect']
    assert [s['params']['seed'] for s in flat[:2]] == [19,3]
    assert flat[-1]['in']['tables'] == ['draws.v0.sample.draw','draws.v1.sample.draw']
    assert all(s['for_each']=='matrices' and s['in']==['matrices'] for s in flat[:2])


from tests.helpers.library import REPO, SET  # the library tree: core + lab + the test set


def _templates():
    out = {}
    for path in [*SET.glob('queries/*/query.yaml'), *SET.glob('fragments/*/fragment.yaml')]:
        record = yaml.safe_load(path.read_text())
        out[record.get('name', path.parent.name)] = record
    return out


def _includes(steps, swept=frozenset()):
    for step in steps:
        if 'include' in step:
            yield step, swept
        elif step.get('steps'):
            yield from _includes(step['steps'], swept | set(step.get('for_values') or {}))


def _own(steps):
    """What a template's own steps read: its operator steps and its blocks' keys (for_values, when), not includes."""
    for step in steps:
        if 'include' in step:
            continue
        if step.get('steps'):
            yield {k: v for k, v in step.items() if k != 'steps'}
            yield from _own(step['steps'])
        else:
            yield step


def _off(step, fixed):
    """An include switched off by a switch its parent wrote as a literal empty value ([], '' or false): its `when`
    is that switch or a list (all of) holding it."""
    when = step.get('when')
    conditions = when if isinstance(when, list) else [when]
    return any(isinstance(c, str) and c.startswith('$') and c[1:] in fixed and not fixed[c[1:]] for c in conditions)


def _needs(templates, name, fixed=None, seen=(), passed=None):
    """The parameters a template needs a value for: read in its steps, or inherited by an include that needs it
    (a middle template only passing a parameter on needs it as much as the one reading it). fixed: the literal
    values its parent wrote; an include they switch off needs nothing. passed: the names its parent gives it at all
    (written or inherited by name); a parameter outside them keeps the template's own default, so a switch whose
    default is off and that nobody passes down keeps its include off (render leaves such switches out)."""
    fixed = fixed or {}
    record = templates[name]
    state = dict(fixed)
    if passed is not None:
        state = {**{k: spec['default'] for k, spec in (record.get('parameters') or {}).items()
                    if 'default' in spec and k not in passed}, **fixed}
    needs = set(_refs(list(_own(record.get('steps') or []))))
    for step, swept in _includes(record.get('steps') or []):
        if step['include'] in seen or _off(step, state):
            continue
        given = step.get('params') or {}
        needs |= _refs(step.get('when')) | _refs(list(given.values()))
        literal = {k: v for k, v in given.items() if not _refs(v)}
        inherited = {k: v for k, v in fixed.items() if k not in given}
        names = set(given) | set(record.get('parameters') or {}) | set(swept)
        needs |= _needs(templates, step['include'], {**inherited, **literal}, (*seen, name), names) - set(given)
    return needs


def test_every_parameter_an_include_reads_is_passed_down():
    templates = _templates()
    unbound = []
    for name, record in templates.items():
        declared = set(record.get('parameters') or {})
        for step, swept in _includes(record.get('steps') or []):
            child = templates[step['include']]
            given = step.get('params') or {}
            read = _needs(templates, step['include'], {k: v for k, v in given.items() if not _refs(v)},
                          passed=set(given) | declared | set(swept))
            for param, spec in (child.get('parameters') or {}).items():
                if param not in read or 'default' in spec or 'default_from' in spec:
                    continue
                if param not in (step.get('params') or {}) and param not in declared and param not in swept:
                    unbound.append(f"{name} -> {step['include']} (as {step['as']}): {param}")
    assert not unbound, unbound


@pytest.fixture()
def no_default_control(tmp_path, monkeypatch):
    registry = synthetic_registry(tmp_path)
    raw = yaml.safe_load((registry / 'toy.yaml').read_text())
    del raw['defaults']['reference_condition']
    (registry / 'toy.yaml').write_text(yaml.safe_dump(raw))
    monkeypatch.chdir(tmp_path)
    return open_workspace('toy', root=tmp_path / 'ws', assets_dir=str(REPO), registry_dir=registry)


def test_a_shipped_query_compiles_with_the_control_given_by_the_caller(no_default_control):
    ws = no_default_control
    lib = ws.library()
    compiled = compile_query(lib, ws.dataset, ws.store, lib.queries['compartment-stratified-domains'],
                             {'reference_condition': 'Control'})
    assert not [e for e in compiled['errors'] if e.get('what') == 'include parameters not bound'], compiled['errors']
    assert compiled['params']['reference_condition'] == 'Control'


def test_one_given_object_does_not_stand_for_every_copy_of_a_sweep(env):
    """D77: provide of an alias.output a for_values block exports once per value would put one object in every copy;
    it is refused and names the copies, one of which can be given by its own step id."""
    library, dataset, store = env
    q = template([{"id": "per_window", "for_values": {"window": [10, 20]},
                   "steps": [{"include": "strength", "as": "main", "bind": {"matrices": "matrices"}}],
                   "outputs": {"tracks": "main.tracks"}},
                  {"id": "collect", "operator": "tabulate", "in": {"values": "per_window.tracks"}}])
    q["outputs"] = {"t": {"type": "table", "from": "collect"}}
    result = compile_query(library, dataset, store, q, {}, {"per_window.tracks": "trk-000000000000"})
    [error] = [e for e in result["errors"] if e.get("where") == "provide.per_window.tracks"]
    assert error["what"] == "one object for several steps" and len(error["got"]) == 2


def test_include_input_takes_a_switched_from_list(env):
    """An include input takes the same {from, when} list a step input takes: the child reads the references of the
    items whose switch is on (the domain family's fixed domains: boundaries called on the pooled control, or the
    control's pooled Arrowhead domains)."""
    library, dataset, store = env
    library.queries["caller"] = {
        "kind": "fragment", "name": "caller", "does": "Call on one set of tracks.",
        "inputs": {"tracks": {"type": "track"}}, "parameters": {},
        "steps": [{"id": "call", "operator": "call", "in": {"track": "tracks"}, "for_each": "tracks", "params": {"cutoff": 0.5}}],
        "outputs": {"calls": {"type": "track", "from": "call"}}}
    q = template([{"include": "strength", "as": "a", "bind": {"matrices": "matrices"}},
                  {"include": "strength", "as": "b", "when": "$alt", "bind": {"matrices": "matrices"}, "params": {"seed": 9}},
                  {"include": "caller", "as": "c", "bind": {"tracks": [{"from": "a.tracks", "when": {"not": "$alt"}},
                                                                     {"from": "b.tracks", "when": "$alt"}]}}],
                 {"alt": {"type": "list[string]", "default": []}})
    q["outputs"] = {"t": {"type": "track", "from": "c.calls"}}

    def read_by_call(params):
        result = compile_query(library, dataset, store, q, params)
        assert not result["errors"], result["errors"]
        step = next(s for s in result["steps"] if s["id"] == "c.call")
        return str(step["for_each"]), {s["id"] for s in result["steps"]}

    off, off_ids = read_by_call({})
    on, on_ids = read_by_call({"alt": ["enabled"]})
    assert "a.score" in off and "b.score" not in off and "b.score" not in off_ids
    assert "b.score" in on and "a.score" not in on
