"""Mock library, dataset and store for compile tests: operators are deliberately unusable (nothing runs)."""
from types import SimpleNamespace

import pytest

from hicagent import checks
from hicagent.library.load import Operator


def forbidden(*args, **kwargs):
    pytest.fail("compilation invoked an operator")


class Store:
    def __init__(self):
        self.identities, self.hits, self.lookups = {}, {}, []

    def add(self, name, kind, sample=None, condition=None, **facts):
        facts.update({k: v for k, v in {"sample": sample, "condition": condition}.items() if v is not None})
        self.identities[name] = {"object_id": name, "type": kind, "content": {"hash": "hash-" + name},
                                 "facts": {k: {"value": v, "source": "data"} for k, v in facts.items()}}
        return name

    def get(self, name):
        return self.identities[name]

    def resolve(self, name):
        return SimpleNamespace(internal=self.get(name).get("internal"))

    def reuse(self, key):
        self.lookups.append(key)
        return self.hits.get(key)


class Dataset:
    raw = {"assembly": "hg38"}
    name = "toy"
    conditions = {"Control": {"aliases": ["mock"]}, "KD": {"aliases": ["depleted"]}}
    samples = {"c1": {"condition": "Control"}, "c2": {"condition": "Control"}, "k1": {"condition": "KD"}}
    defaults = {"reference_condition": "Control", "reference_samples": ["c1"], "bin_size": 25_000}

    def __init__(self):
        self.selected, self.statted = [], []
        self.changed = []

    time_axis = None

    def usable_sizes(self):
        return [50_000, 100_000]

    def group_times(self, groups):
        return {}

    def members(self, condition):
        return [name for name, row in self.samples.items() if row["condition"] == condition]

    def derived_only(self, condition):
        return False

    def time_groups(self, exclude=()):
        return None

    def options(self, kind):
        return {"condition": list(self.conditions), "sample": list(self.samples),
                "shared_bin_sizes": [25_000]}.get(kind, [])

    def select(self, spec, params, store):
        self.selected.append(spec)
        select = spec["select"]
        samples = select.get("samples")
        if samples is None:
            conditions = select.get("conditions", list(self.conditions))
            conditions = [v for group in conditions for v in (group if isinstance(group, list) else [group])]
            samples = [name for name, row in self.samples.items() if row["condition"] in conditions]
        roles = set(select.get('feature_roles', []))
        if roles:
            samples = [name for name in samples if
                       (roles <= store.get('mat-' + name)['facts'].get('features', {}).get('value', {}).keys())
                       == select.get('registered_features', True)]
        return ["mat-" + name for name in samples if name not in params.get("exclude_samples", [])]

    def file_errors(self, ids, store):
        self.statted.append(ids)
        return self.changed


def operator(inputs, outputs, params=None, checks=None, reads=None):
    return Operator(spec={"inputs": inputs, "outputs": outputs, "params": params or {},
                          "checks": checks or [], "reads_facts": reads or {}}, run=forbidden, version="v1")


_RULES = []


def shipped_rules():
    """The rules of the shipped set's `rules/` directory as a library holds them (`library.rules`), for the toy libraries
    of tests that compile or call parameter_default without loading the whole set."""
    if not _RULES:
        import yaml
        from hicagent.library import module_at
        from tests.helpers.library_tree import library_tree
        root = library_tree()
        directory = root / yaml.safe_load((root / 'assetset.yaml').read_text())['rules']
        _RULES.append({name: dict(entry, file=path.name) for path in sorted(directory.glob('*.py'))
                       for name, entry in module_at(path).RULES.items()})
    return _RULES[0]


@pytest.fixture
def env(tmp_path, monkeypatch):
    library = SimpleNamespace(runtime_digest=lambda: 'runtime-1', rules=shipped_rules(), 
        root=tmp_path, types={name: {} for name in ("matrix", "track", "boundary", "delta")},
        operators={
            "score": operator({"matrix": {"type": "matrix", "count": 1}}, {"track": {"type": "track"}},
                              {"window": {"type": "int", "default": 500_000}}, reads={"matrix": ["sample"]}),
            "call": operator({"track": {"type": "track", "count": 1}}, {"set": {"type": "boundary"}}),
            "compare": operator({"tracks": {"type": "track", "count": {"min": 2}},
                                  "reference": {"type": "boundary", "count": 1}}, {"delta": {"type": "delta"}},
                                 {"threshold": {"type": "float"}}, [{"check": "origin", "on": ["reference", "tracks"]}]),
        }, checks={name: SimpleNamespace() for name in ("origin", "bins", "post")}, references={}, queries={})
    library.query_dir = lambda name: tmp_path / name
    store, dataset = Store(), Dataset()
    for sample, row in dataset.samples.items():
        store.add("mat-" + sample, "matrix", sample, row["condition"])
        store.add("track-" + sample, "track", sample, row["condition"])
    store.add("bnd-control", "boundary")
    library.queries["small"] = {
        "name": "small", "parameters": {}, "inputs": {"matrices": {"type": "matrix", "count": {"min": 1}}},
        "steps": [{"id": "score", "operator": "score", "in": ["matrices"], "for_each": "matrices"},
                  {"id": "call", "operator": "call", "in": ["score"], "for_each": "score"}],
        "outputs": {"boundary": {"type": "boundary", "from": "call"}},
    }
    library.queries["full"] = {
        "name": "full", "parameters": {
            "conditions": {"type": "list[condition]"}, "reference_condition": {"type": "condition"},
            "reference_samples": {"type": "list[sample]"}, "bin_size": {"type": "int", "suggest": "shared_bin_sizes"},
            "threshold": {"type": "float", "default": 0.1, "enum": [0.1]},
            "exclude_samples": {"type": "list[sample]", "default": []}},
        "inputs": {
            "matrices": {"type": "matrix", "select": {"conditions": ["$reference_condition", "$conditions"], "bin_size": "$bin_size"}},
            "references": {"type": "matrix", "select": {"samples": "$reference_samples", "bin_size": "$bin_size"}},
            "tracks": {"type": "track", "count": {"min": 2}, "replaces": "score"},
            "reference": {"type": "boundary", "count": 1, "replaces": "ref.call"}},
        "steps": [{"id": "score", "operator": "score", "in": ["matrices"], "for_each": "matrices"},
                  {"include": "small", "as": "ref", "bind": {"matrices": "references"}, "params": {}},
                  {"id": "compare", "operator": "compare", "in": ["score", "ref.call"], "params": {"threshold": "$threshold"}}],
        "outputs": {"delta": {"type": "delta", "from": "compare"}}, "requires": [{"conditions": {"min": 2}}]}
    calls = []

    def run_check(library, name, objects, params, store):
        calls.append((name, objects, params))
        return {"check": name, "result": "pass", "line": "passed", "verdicts": [], "hint": "", "accepted": False}

    monkeypatch.setattr(checks, "run_check", run_check, raising=False)
    return library, dataset, store, calls


# ---- a workspace on the synthetic toy registry, changed per test ------------------------------------------------

def toy_registry(tmp_path, change=None):
    """The toy registry directory with `change(raw)` applied to its YAML."""
    import yaml
    from tests.helpers.synthetic import synthetic_registry
    path = synthetic_registry(tmp_path) / 'toy.yaml'
    if change:
        raw = yaml.safe_load(path.read_text())
        change(raw)
        path.write_text(yaml.safe_dump(raw))
    return path.parent


def one_sample(raw):
    raw['samples'] = {'C1': raw['samples']['C1']}
    raw['conditions'] = {'Control': {'aliases': []}}


def no_conditions(raw):
    for sample in raw['samples'].values():
        del sample['condition']
    del raw['conditions']
    del raw['defaults']['reference_condition']


def toy_workspace(tmp_path, change=None, **kwargs):
    """A workspace on the toy registry with `change(raw)` applied; the working directory is tmp_path."""
    import os
    from hicagent import open_workspace
    os.chdir(tmp_path)
    return open_workspace('toy', tmp_path / 'ws', registry_dir=toy_registry(tmp_path, change), **kwargs)


def external_set_workspace(tmp_path, **kwargs):
    """The interval import flow on a private copy of the asset repository (the synthetic assembly is the test set synth)."""
    from tests.helpers.external_sets import prepare

    return prepare(tmp_path, **kwargs)


def render_module():
    """The engine's composer (planner/compose) over the assembled test library (core, lab and the test set merged in one tree, as
    the library of a workspace is): compose, registry, load_vocabulary, depth_declared and the helpers the tests read."""
    from hicagent.library import load
    from hicagent.planner.compose import Composer
    from tests.helpers.library_tree import library_tree
    return Composer(load(library_tree()))


def timed(raw):
    """`change` for toy_registry: a time axis, T1 at 24 h and T2 at 48 h (one sample each)."""
    raw['time_axis'] = {'field': 'treatment_duration_hours', 'unit': 'h'}
    raw['samples']['T1']['treatment_duration_hours'] = 24
    raw['samples']['T2']['treatment_duration_hours'] = 48


def one_control(raw):
    """`change` for toy_registry: the control condition has a single sample."""
    del raw['samples']['C2']


def mcp_server(tmp_path, change=None, **kwargs):
    """The MCP server over the toy registry (working directory tmp_path) and `call(tool, **arguments)` returning a reply's text."""
    import asyncio
    import os
    from pathlib import Path
    from hicagent.mcp_server import create_server
    os.chdir(tmp_path)
    server = create_server('toy', str(tmp_path / 'ws'), str(Path(__file__).resolve().parents[2] / 'assets'),
                           str(toy_registry(tmp_path, change)), **kwargs)

    def call(tool, **arguments):
        result = asyncio.run(server.call_tool(tool, arguments))
        blocks = result.content if hasattr(result, 'content') else result[0] if isinstance(result, tuple) else result
        return blocks[0].text
    return server, call


def whole(reply):
    """The whole page of an MCP reply: the file a long reply names (mcp_server.to_file), else the reply itself."""
    import re
    found = re.search(r' in (/\S+/pages/\S+\.md) ', reply.split('\n', 1)[0])
    return open(found.group(1)).read() if found else reply


def question_rows(page):
    """{name: row} of a question or measure list page (each row is `- name | field: ... | ...`)."""
    return {line[2:].split(' | ', 1)[0]: line for line in page.splitlines() if line.startswith('- ')}
