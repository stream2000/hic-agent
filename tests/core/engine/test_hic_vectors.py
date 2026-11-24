"""Two compile-time refusals on the native .hic route, so a plan that would stop when it reads the file is refused
before anything runs (coverage wave, theme hic-norm). Synthetic compile fixture only.

1. A step parameter declared `stored_in: [<slot>]` names a Juicer normalization vector: every registered .hic bound to
   that slot must hold it (its `normalizations` inventory). NONE is always there; a null value reads `null_reads`.
2. A step that reads the samples' .hic (a hic_file slot, not an optional per-sample match) on a selection where some
   samples register no .hic is refused, naming those samples."""
from copy import deepcopy

from hicagent.compiler import compile_query
from tests.helpers.engine import env, operator  # noqa: F401  (the compile-test fixture)
from tests.helpers.engine import shipped_rules


def native(library, store, slot_type="matrix"):
    """An operator that dumps a .hic with a Juicer vector, and a template that hands it hic_normalization."""
    dump = operator({"matrix": {"type": slot_type, "count": 1}}, {"track": {"type": "track"}},
                    {"normalization": {"type": ["string", "null"], "default": None, "stored_in": ["matrix"],
                                       "null_reads": "SCALE"}}, reads={"matrix": ["sample", "normalizations"]})
    dump.spec["matrix_formats"] = ["juicer_hic"]
    library.operators["dump"] = dump
    library.queries["native"] = {
        "name": "native", "inputs": {"matrices": {"type": "matrix", "count": {"min": 1}}},
        "parameters": {"hic_normalization": {"type": ["string", "null"], "default": None}},
        "steps": [{"id": "dump", "operator": "dump", "in": ["matrices"], "for_each": "matrices",
                   "params": {"normalization": "$hic_normalization"}}],
        "outputs": {"track": {"type": "track", "from": "dump"}}}
    store.add("mat-h1", "matrix", "h1", "Control", matrix_format="juicer_hic", normalizations=["KR", "VC", "VC_SQRT"])
    store.add("mat-h2", "matrix", "h2", "Control", matrix_format="juicer_hic", normalizations=["KR"])


def refusals(result):
    return [e for e in result["errors"] if e.get("what") == "normalization not stored in the .hic"]


def test_a_vector_the_hic_does_not_hold_is_refused_at_compile_and_named_with_what_each_file_has(env):
    library, dataset, store, _ = env
    native(library, store)
    provide = {"matrices": ["mat-h1", "mat-h2"]}
    # given by the call: SCALE, which neither file holds, is refused, naming what each file has
    [error] = refusals(compile_query(library, dataset, store, "native", params={"hic_normalization": "SCALE"},
                                     provide=provide))
    assert error["where"] == "params.hic_normalization" and error["got"] == "SCALE"
    assert error["stored"] == {"h1": ["KR", "VC", "VC_SQRT"], "h2": ["KR"]}
    # a vector only one file holds is refused for the other only
    [error] = refusals(compile_query(library, dataset, store, "native", params={"hic_normalization": "VC"}, provide=provide))
    assert error["samples"] == ["h2"]
    for held in ("KR", "NONE"):   # held by both, or raw counts
        assert not refusals(compile_query(library, dataset, store, "native", params={"hic_normalization": held},
                                          provide=provide))


def test_a_vector_the_call_did_not_give_falls_back_by_the_native_order_and_the_plan_says_so(env):
    """A1 for every native step: the template's or operator's vector (here null, read as SCALE; or a literal) that the
    files lack is replaced by the first of SCALE, KR every file holds, and the plan names the change; with no vector of
    the order in common the step is refused as before."""
    library, dataset, store, _ = env
    native(library, store)
    provide = {"matrices": ["mat-h1", "mat-h2"]}
    for fixed in ("$hic_normalization", "SCALE"):
        library.queries["native"]["steps"][0]["params"]["normalization"] = fixed
        result = compile_query(library, dataset, store, "native", provide=provide)
        assert not refusals(result)
        assert {s["params"]["normalization"] for s in result["steps"] if s["operator"] == "dump"} == {"KR"}
        [row] = result["vector_choices"]
        assert (row["value"], row["instead_of"], row["samples"]) == ("KR", "SCALE", ["h1", "h2"])
    store.add("mat-h3", "matrix", "h3", "Control", matrix_format="juicer_hic", normalizations=[])
    assert refusals(compile_query(library, dataset, store, "native", provide={"matrices": ["mat-h1", "mat-h3"]}))


def test_a_vector_held_at_another_resolution_only_is_refused_at_the_resolution_the_step_reads(env, tmp_path):
    """The registry lists vectors per file; the file holds them per resolution (its footer). KR at 25 kb only passes a
    file-level check and would stop the step at 5 kb: the plan reads the table at the step's own bin size."""
    from tests.helpers.hic_file import write_hic
    library, dataset, store, _ = env
    native(library, store)
    hic = write_hic(tmp_path / 'k.hic', chroms=[('1', 100)], resolutions=[5000, 25000],
                    vectors={5000: ['VC'], 25000: ['KR', 'VC']})
    for size in (5000, 25000):
        store.add(f'mat-k{size}', 'matrix', f'k{size}', 'Control', matrix_format='juicer_hic', normalizations=['KR', 'VC'],
                  binning={'bin_size': size})
        store.identities[f'mat-k{size}']['content']['external'] = {'path': str(hic)}
    [error] = refusals(compile_query(library, dataset, store, 'native', params={'hic_normalization': 'KR'},
                                     provide={'matrices': ['mat-k5000']}))
    assert error['samples'] == ['k5000']
    assert not refusals(compile_query(library, dataset, store, 'native', params={'hic_normalization': 'KR'},
                                      provide={'matrices': ['mat-k25000']}))


def test_a_registered_hic_is_read_at_the_resolutions_the_step_reads_not_at_every_registered_one(env, tmp_path):
    """A registered .hic object carries no binning. KR at 5, 10 and 25 kb but not at the 1 kb the registry also lists is a
    file that holds KR where HiCCUPS reads it: the step keeps KR (it is not swapped for another vector or refused). The
    same file with KR missing at one of the step's resolutions is refused."""
    from tests.helpers.hic_file import write_hic
    library, dataset, store, _ = env
    native(library, store, slot_type="hic_file")
    library.types["hic_file"] = {}
    library.operators["dump"].spec["params"]["resolutions"] = {"type": "list[int]", "default": [5000, 10000, 25000]}
    res = [1000, 5000, 10000, 25000]
    files = {"ok": {1000: ["VC"], 5000: ["KR"], 10000: ["KR", "VC"], 25000: ["KR"]},
             "gap": {1000: ["VC"], 5000: ["KR"], 10000: ["VC"], 25000: ["KR"]}}
    for name, vectors in files.items():
        hic = write_hic(tmp_path / f"{name}.hic", chroms=[("1", 100)], resolutions=res, vectors=vectors)
        store.add(f"hic-{name}", "hic_file", name, "Control", normalizations=["KR", "VC"], resolutions=res)
        store.identities[f"hic-{name}"]["content"]["external"] = {"path": str(hic)}
    kr = {"hic_normalization": "KR"}
    ok = compile_query(library, dataset, store, "native", params=kr, provide={"matrices": ["hic-ok"]})
    assert not refusals(ok) and not ok.get("vector_choices")
    assert {s["params"]["normalization"] for s in ok["steps"] if s["operator"] == "dump"} == {"KR"}
    [error] = refusals(compile_query(library, dataset, store, "native", params=kr, provide={"matrices": ["hic-gap"]}))
    assert error["samples"] == ["gap"]


def test_a_cooler_bound_to_the_same_slot_is_not_checked(env):
    library, dataset, store, _ = env
    native(library, store)
    library.operators["dump"].spec["matrix_formats"] = ["cooler", "juicer_hic"]
    result = compile_query(library, dataset, store, "native", params={"hic_normalization": "KR"},
                           provide={"matrices": ["mat-c1"]})
    assert not refusals(result)


def test_the_hic_route_on_samples_without_a_hic_is_refused_naming_them(env):
    library, dataset, store, _ = env
    library.types["hic_file"] = {}
    library.operators["read_hic"] = operator({"hic": {"type": "hic_file", "count": 1}}, {"track": {"type": "track"}},
                                             reads={"hic": ["sample"]})
    library.queries["route"] = {
        "name": "route", "parameters": {},
        "inputs": {"hics": {"type": "hic_file", "count": {"min": 0}}},
        "steps": [{"id": "read", "operator": "read_hic", "in": {"hic": "hics"}, "for_each": "hics"}],
        "outputs": {"track": {"type": "track", "from": "read"}}}
    dataset.samples = deepcopy(dataset.samples)
    for name, row in dataset.samples.items():
        row["files"] = {"mcool": {}}
    dataset.samples["c1"]["files"]["hic"] = {}
    store.add("hic-c1", "hic_file", "c1", "Control", normalizations=["KR"])

    def missing(result):
        return [e for e in result["errors"] if e.get("what") == "samples without a registered .hic"]
    [error] = missing(compile_query(library, dataset, store, "route", provide={"hics": ["hic-c1"]}))
    assert error["got"] == ["c2", "k1"]
    for row in dataset.samples.values():
        row["files"]["hic"] = {}
    assert not missing(compile_query(library, dataset, store, "route", provide={"hics": ["hic-c1"]}))


# ---- A1: the native default vector follows what the selected files hold ---------------------------------------------

def test_the_native_default_is_the_first_vector_every_selected_hic_holds(tmp_path):
    from types import SimpleNamespace
    from tests.core.engine.test_hic_default import dataset as registry
    from hicagent.compiler import parameter_default
    from tests.helpers.engine import shipped_rules
    data = registry(tmp_path, with_hic={'H01', 'H02', 'H03', 'H04'})
    held = {'H01': ['KR', 'SCALE'], 'H02': ['KR', 'SCALE', 'VC'], 'H03': ['KR', 'VC'], 'H04': ['VC']}
    for sample, vectors in held.items():
        data.samples[sample]['files']['hic']['normalizations'] = vectors
    spec = {'type': 'string', 'default_from': 'dataset.hic_vector:SCALE,KR'}

    def default(conditions):
        basis = {}
        value = parameter_default(SimpleNamespace(rules=shipped_rules()), data, 'hic_normalization', spec,
                                  {'reference_condition': 'C0', 'conditions': conditions}, basis=basis)
        return value, basis['hic_normalization']
    assert default([])[0] == ('SCALE', 'data')            # H01, H02: both hold SCALE
    assert default(['C1'])[0] == ('KR', 'data')           # H03 has no SCALE, all three hold KR
    value, why = default(['C1', 'C2'])                     # H04 holds neither: the first is kept, its reader refuses
    assert value == ('SCALE', 'data') and 'none of' in why


# ---- H1: a vector given for a native read that the plan does not make ------------------------------------------------

def test_a_hic_normalization_no_step_reads_is_refused_not_marked_unused(tmp_path):
    from tests.helpers.engine import toy_workspace
    ws = toy_workspace(tmp_path)
    plan = ws.compose(['contact_map'], plan_only=True, params={'region': 'chr1', 'hic_normalization': 'KR'})
    assert [e for e in plan.get('errors') or [] if e['where'] == 'params.hic_normalization'
            and e['what'] == 'given but not read'], plan.get('errors')
    plan = ws.compose(['contact_map'], plan_only=True, params={'region': 'chr1'})
    assert not [e for e in plan.get('errors') or [] if e['where'] == 'params.hic_normalization']


def test_a_refused_step_under_a_switch_names_the_switch_as_the_way_out(env):
    """A .hic without the vector is common (files with raw counts only): when the refused step runs under a switch, the
    refusal names turning it off, the call's other route, not only a vector the files lack."""
    library, dataset, store, _ = env
    native(library, store)
    query = library.queries["native"]
    query["parameters"]["juicer_route"] = {"type": "list[string]", "default": ["enabled"]}
    query["steps"][0]["when"] = "$juicer_route"
    store.add("mat-h3", "matrix", "h3", "Control", matrix_format="juicer_hic", normalizations=[])   # raw counts only
    [error] = refusals(compile_query(library, dataset, store, "native", provide={"matrices": ["mat-h1", "mat-h3"]}))
    assert "params.juicer_route=[]" in error["hint"]
    assert not refusals(compile_query(library, dataset, store, "native", params={"juicer_route": []},
                                      provide={"matrices": ["mat-h1", "mat-h3"]}))


def hic_only_registry(tmp_path):
    import yaml
    from hicagent.dataset import Dataset
    from tests.core.engine.test_hic_default import dataset

    registry = dataset(tmp_path, with_hic={'H01', 'H02', 'H03', 'H04'})
    document = yaml.safe_load(registry.path.read_text())
    for sample in document['samples'].values():
        del sample['files']['mcool']
    registry.path.write_text(yaml.safe_dump(document))
    return Dataset('toy', tmp_path)


def test_contact_map_with_hic_input_and_equal_depth_uses_cooler_counts(tmp_path):
    from hicagent import composing
    from hicagent.workspace.store import Store
    from tests.helpers.library import shipped

    data = hic_only_registry(tmp_path)
    lib = shipped()
    flow = composing.generate(lib, composing.request_of(['contact_map']))['flow']
    store = Store(tmp_path / 'work')
    params = {'region': 'chr1', 'bin_size': 25000, 'hic_maps': ['enabled'],
              'reference_condition': 'C0', 'conditions': ['C1', 'C2']}
    for depth, expected in [(['enabled'], {'hic_to_cooler'}), ([], {'hic_region_matrix'})]:
        plan = compile_query(lib, data, store, flow, params={**params, 'map_equal_depth': depth})
        assert not plan['errors'] and not plan['needs'], (plan['errors'], plan['needs'])
        assert {s['operator'] for s in plan['steps']} & {'hic_to_cooler', 'hic_region_matrix'} == expected



def test_switching_verdict_reads_halves_only_for_a_matching_recipe(tmp_path):
    from hicagent import composing
    from hicagent.workspace.store import Store
    from tests.helpers.library import shipped

    data = hic_only_registry(tmp_path)
    lib = shipped()
    flow = composing.generate(lib, composing.request_of(['compartment_switching']))['flow']
    store = Store(tmp_path / 'work')
    params = {'bin_size': 25000, 'view': 'chrom', 'chroms': ['chr1'], 'reference_condition': 'C0', 'conditions': ['C2'],
              'split_half_samples': ['H04']}
    # N4: the default recipe is cooltools whatever the format, so a .hic-only selection reads halves as a cooler selection does
    for choice, matches in [({}, True), ({'compartment_method': 'custardpy_juicer'}, False),
                            ({'compartment_method': 'cooltools'}, True)]:
        plan = compile_query(lib, data, store, flow, params={**params, **choice})
        assert not plan['errors'] and not plan['needs'], (plan['errors'], plan['needs'])
        [verdict] = [s for s in plan['steps'] if s['operator'] == 'pair_contrast']
        assert bool(verdict['in'].get('halves')) is matches
        assert any(s['operator'] == 'split_half' for s in plan['steps']) is matches


def test_native_fallback_names_the_blocking_sample_on_preview_and_card(tmp_path):
    from hicagent import composing
    from hicagent.library.load import module_at
    from hicagent.mcp_server import plan_page
    from hicagent.workspace.store import Store
    from tests.helpers.library import REPO, shipped

    data = hic_only_registry(tmp_path)
    for name, sample in data.samples.items():
        sample['files']['hic']['normalizations'] = ['KR'] if name == 'H04' else ['SCALE', 'KR']
    lib = shipped()
    measure = 'contact_map'
    flow = composing.generate(lib, composing.request_of([measure]))['flow']
    store = Store(tmp_path / 'work')
    params = {'region': 'chr1', 'bin_size': 25000, 'hic_maps': ['enabled'], 'map_equal_depth': [],
              'reference_condition': 'C0', 'conditions': ['C1', 'C2']}
    plan = compile_query(lib, data, store, flow, params=params)
    assert not plan['errors'] and not plan['needs'], (plan['errors'], plan['needs'])
    assert {s['params']['normalization'] for s in plan['steps'] if s['operator'] == 'hic_region_matrix'} == {'KR'}
    page = plan_page({**plan, 'query': {'name': 'contact-map', 'status': 'test'}, 'plan': [], 'run_id': 'preview'})
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    card = cards.cards({**plan, 'run_id': 'result', 'skipped': [{'unavailable': [measure], 'item': measure, 'needs': 'map',
                                          'has': 'no delivered map', 'fix': 'supply a map', 'switches': []}]},
                       {'measures': [{'measure': measure}]}, {}, tmp_path)['page']
    for rendered in (page, card):
        reason = next(line for line in rendered.splitlines() if 'SCALE' in line and 'H04' in line)
        assert 'KR for every sample' in reason and 'exclude_samples' in reason
        assert 'H01' not in reason and 'H02' not in reason and 'H03' not in reason

    restored = compile_query(lib, data, store, flow, params={**params, 'exclude_samples': ['H04']})
    assert {s['params']['normalization'] for s in restored['steps'] if s['operator'] == 'hic_region_matrix'} == {'SCALE'}
