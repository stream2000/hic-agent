"""C-COMP-5: composing by measure names builds the template those measures need.

Switches turn on only what a named measure sits under, presets apply with the caller's values winning, wrong names are
reported, plots are off by default, a measure's fixed parameters are what runs, switch order does not depend on the
hash seed, and the lab-standard chromosome defaults apply. Synthetic toy registry; plan only, nothing runs."""
import copy
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from hicagent.chrom_scope import chrom_scope_lines, records, standard_default_lines
from hicagent.compiler import compile_query, parameter_default
from hicagent.composing import generate, request_of
from tests.helpers.engine import render_module, toy_workspace


ROOT = Path(__file__).resolve().parents[3]
from tests.helpers.library import SET as ASSETS  # the library tree: core + lab + the test set
render = render_module()

# a legacy measure's fixed_params, and a D95 measure's locked operator parameters (<operator>.<parameter>: value)
FIXED = {name: fixed for name, m in render.registry().items()
         if (fixed := m.get('fixed_params') or {k: e['default'] for k, e in (m.get('parameters') or {}).items()
                                                 if '.' in k and e.get('level') == 'locked' and 'default' in e})}


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('compose')
    before = os.getcwd()
    ws = toy_workspace(tmp)
    yield ws
    os.chdir(before)


def values(plan):
    return {v['name']: v for v in plan['how']['params']}


def measures(plan):
    return plan['composed']['measures']


def test_composing_adds_what_the_named_measure_needs_and_asks_only_for_what_was_named():
    out = render.compose({'name': 'c1', 'question': 'loop count', 'measures': ['loop_count_change']})
    asked = out['query']['parameters']['measures']['default']
    assert out['added'] == ['reference_loops']
    assert 'loop_count_change' in asked and 'reference_loops' not in asked


def test_a_named_measure_turns_on_only_the_switch_it_sits_under(ws):
    plan = ws.compose(['loop_count_change'], plan_only=True)
    assert plan['status'] == 'completed' and plan['plan_id'], plan['errors']
    named = {m['measure']: m for m in measures(plan)}
    assert named['loop_count_change']['when'] == 'sample_loop_calls' and not named['loop_count_change']['added']
    assert named['reference_loops']['added'] is True
    assert values(plan)['plots']['value'] in ([], None, {}) or 'enabled' not in values(plan)['plots']['value']
    off = ws.compose(['decay_slope'], plan_only=True)
    assert 'loop_count_change' not in {m['measure'] for m in measures(off)}


def test_wrong_measure_names_are_reported_together_with_the_composition_not_started(ws):
    out = ws.compose(['no_such_measure', 'loop_count_change', 'also_missing'], plan_only=True)
    assert out['status'] == 'needs_input'
    assert {e['measure'] for e in out['errors']} == {'no_such_measure', 'also_missing'}


def test_a_preset_applies_and_the_callers_values_win(ws):
    plain = values(ws.compose(['compartment_strength'], plan_only=True))
    preset = values(ws.compose(['compartment_strength'], plan_only=True, preset='custardpy_defaults'))
    assert plain['saddle_groups']['value'] != preset['saddle_groups']['value'] == 38
    own = values(ws.compose(['compartment_strength'], plan_only=True, preset='custardpy_defaults',
                            params={'saddle_groups': 20}))
    assert own['saddle_groups']['value'] == 20 and own['saddle_groups']['from'] == 'caller'


def test_plots_are_off_by_default_and_on_adds_only_plot_steps(ws):
    off = ws.run('treatment-factor-comparison', plan_only=True)['plan']
    on = ws.run('treatment-factor-comparison', params={'plots': ['enabled']}, plan_only=True)['plan']
    added = [line for line in on if line not in off]
    assert not any('plot_' in line for line in off)
    assert added and all('plot_' in line for line in added), added
    assert [line for line in on if 'plot_' not in line] == off


def test_every_composition_of_a_family_compiles(ws):
    for measure in ('compartment_strength', 'decay_slope', 'domain_strength', 'sample_grouping'):
        plan = ws.compose([measure], plan_only=True)
        assert plan['status'] == 'completed' and plan['how']['steps']['total'], (measure, plan['errors'])


def _steps(steps):
    for s in steps:
        if s.get('operator'):
            yield s
        yield from _steps(s.get('steps') or [])


def _compiled(ws, lib, query):
    c = compile_query(lib, ws.dataset, ws.store, copy.deepcopy(query), {})
    return None if c['errors'] else list(_steps(c['steps']))


def _templates(ws, lib, measure, cache):
    """(label, compiled steps) of the composition of the measure alone and of every shipped query listing it."""
    out = generate(lib, request_of([measure]))
    q = out.get('flow')
    if q is not None:
        yield 'compose:' + measure, _compiled(ws, lib, q)
    for name in sorted(lib.requests()):
        listed = [m if isinstance(m, str) else m.get('measure') for m in lib.queries[name].get('measures') or []]
        if measure in listed:
            if name not in cache:
                cache[name] = _compiled(ws, lib, lib.queries[name])
            yield name, cache[name]


def test_every_template_computing_a_measure_passes_its_fixed_params(ws):
    """A measure's fixed_params (<operator>.<parameter>: value) are what every template computing it passes."""
    lib = ws.library()
    assert 'loop_strength' in FIXED and FIXED['loop_strength']['measure_loops.common_support'] == 'center'
    differ, missing, cache = [], [], {}
    for measure, entries in FIXED.items():
        fixed = {tuple(k.split('.')): v for k, v in entries.items()}
        operators, seen, composes = {op for op, _ in fixed}, set(), True
        for label, steps in _templates(ws, lib, measure, cache):
            composes = composes and not (label.startswith('compose:') and steps is None)
            for s in steps or []:
                for (op, param), value in fixed.items():
                    if s['operator'] == op and param in s.get('params', {}):
                        seen.add((op, param))
                        # a step that writes the value itself, with its reason, is that step's reviewed choice (the
                        # lab multifactor chain: cooltools insulation for its reference boundaries, the image score
                        # for the tracks its measures read)
                        if s['params'][param] != value and not (s.get('why') and param not in s.get('param_refs', {})):
                            differ.append((label, s['id'], f'{op}.{param}', s['params'][param], value))
        missing += [(measure, k) for k in set(fixed) - seen if composes]   # a measure the toy data cannot compose carries none
    assert not differ, differ
    assert not missing, missing   # a fixed_params entry no compiled step carries checks nothing


def test_switch_order_does_not_depend_on_string_hashing():
    script = ("import json; from hicagent.library import load; from hicagent.finding import switches;"
              f"lib = load({str(ASSETS)!r});"
              "print(json.dumps({n: switches(q) for n, q in sorted(lib.queries.items())}))")
    orders = [subprocess.run([sys.executable, '-c', script], check=True, capture_output=True, text=True,
                             env=dict(os.environ, PYTHONHASHSEED=str(seed))).stdout for seed in (1, 2)]
    assert json.loads(orders[0]) == json.loads(orders[1])


def toy(chroms, defaults=None):
    sizes = {c: 1000 for c in chroms}
    sample = {'condition': 'A', 'files': {'mcool': {'resolutions': {25000: {'chromsizes': sizes}}}}}
    return SimpleNamespace(samples={'A': sample, 'B': dict(sample)}, defaults=defaults or {}, raw={'assembly': 'hg38'})


def spec_of(query, name='chroms'):
    return yaml.safe_load((ASSETS / 'queries' / query / 'query.yaml').read_text())['parameters'][name]


def test_the_domain_question_takes_every_registered_chromosome_but_chrY_and_chrM():
    spec = spec_of('compartment-stratified-domains')
    got = parameter_default(SimpleNamespace(references={}), toy(['chr1', 'chr2', 'chrX', 'chrY', 'chrM']), 'chroms', spec, {})
    assert got == (['chr1', 'chr2', 'chrX'], 'data')
    # the registry spells them 1, X, Y, MT: the same chromosomes are left out
    assert parameter_default(SimpleNamespace(references={}), toy(['1', '2', 'X', 'Y', 'MT']), 'chroms', spec, {})[0] == ['1', '2', 'X']


def test_composing_on_a_question_keeps_what_it_gives_beyond_its_measures_and_composing_its_measures_by_name_loses_it(tmp_path):
    from tests.helpers.engine import timed
    ws = toy_workspace(tmp_path, timed)
    order = {'condition_order': ['Control', 'Treatment_24h', 'Treatment_48h']}
    base = ws.library().queries['time-course-endpoints']['parameters']['measures']['default']
    tables = lambda plan: {t.split(' ')[0] for m in measures(plan) for t in m['tables']}  # noqa: E731
    by_name = ws.compose(base + ['loop_retention'], params=order, plan_only=True)
    kept = ws.compose(base='time-course-endpoints', add=['loop_retention'], params=order, plan_only=True)
    assert by_name['status'] == kept['status'] == 'completed'
    assert {m['measure'] for m in measures(kept)} >= set(base) | {'loop_retention'}
    assert tables(kept) > tables(by_name) and 'trajectory_steps/endpoints.tsv' in tables(kept) - tables(by_name)
    dropped = ws.compose(base='time-course-endpoints', drop=['decay_slope'], params=order, plan_only=True)
    assert 'decay_slope' not in {m['measure'] for m in measures(dropped)} and 'trajectory_steps/endpoints.tsv' in tables(dropped)
    assert not [n for n in ws.library().queries if n.startswith('composed-')]               # a composition in memory is no question
    for bad in ({'base': 'time-course-endpoints', 'drop': ['loop_retention']}, {'base': 'no-such'}, {'add': ['loop_retention']},
                {'base': 'time-course-endpoints', 'measures': ['decay_slope']}):
        with pytest.raises(ValueError):
            ws.compose(plan_only=True, **bad)


def test_unplaced_and_alternative_contigs_are_not_chromosomes_of_an_all_but_chrY_chrM_default():
    spec = spec_of('compartment-stratified-domains')
    names = ['chr1', 'chr2', 'chrX', 'chrY', 'chrM', 'chrUn_gl000220', 'chr6_ssto_hap7', 'chr1_KI270706v1_random']
    assert parameter_default(SimpleNamespace(references={}), toy(names), 'chroms', spec, {})[0] == ['chr1', 'chr2', 'chrX']
    # with the assembly's own table the primary chromosomes are those it lists (chrEBV, a decoy sequence, is not one)
    library = SimpleNamespace(references={'hg38': {'chroms': ['chr1', 'chr2', 'chrX', 'chrY', 'chrM']}})
    assert parameter_default(library, toy([*names, 'chrEBV']), 'chroms', spec, {})[0] == ['chr1', 'chr2', 'chrX']


def test_the_boundary_classes_and_the_drf_regions_take_the_autosomes_as_the_authors_did():
    for name in ('boundary-multifactor-enrichment', 'reference-drf-segments'):
        got = parameter_default(SimpleNamespace(references={}), toy(['chr1', 'chr19', 'chrX', 'chrY', 'chrM', 'chrUn_gl000220']), 'chroms',
                                spec_of(name), {})
        assert got == (['chr1', 'chr19'], 'data')


def test_the_datasets_own_chroms_still_win():
    spec = spec_of('compartment-stratified-domains')
    assert parameter_default(SimpleNamespace(references={}), toy(['chr1', 'chrX'], {'chroms': ['chr1']}), 'chroms', spec, {}) == (['chr1'], 'dataset')


def test_the_default_is_said_with_its_rule_and_a_narrower_call_keeps_the_excluded_note():
    line, = standard_default_lines([{'param': 'chroms', 'value': ['chr1', 'chr2', 'chrX'], 'name': 'Published CustardPy standard (Nakato et al. 2023 Fig. 6)',
                                     'rule': 'every chromosome but chrY and chrM', 'source': 'the authors saved chrX classes'}])
    assert 'chr1, chr2, chrX' in line
    sets = [{'input': 'fixed_tads', 'set': 'tads', 'type': 'tad_set', 'counts': {'chr1': 4, 'chrX': 3}}]
    row, = records({'chroms': ['chr1']}, sets, ['chr1', 'chrX'])
    assert 'excluded_by_chroms' in chrom_scope_lines([row])[0]
    assert records({'chroms': ['chr1', 'chrX']}, sets, ['chr1', 'chrX']) == []


def test_the_dots_view_can_be_set_and_requires_a_registered_arm_table(ws, monkeypatch):
    measure = 'loop_count_per_sample'
    lib = ws.library()
    flow = generate(lib, request_of([measure]))['flow']
    call = {'registered_sample_loops': [], 'hiccups_sample_loops': []}
    for params, want in [({}, 'chrom'), ({'view': 'arms'}, 'arms')]:
        plan = compile_query(lib, ws.dataset, ws.store, copy.deepcopy(flow), {**call, **params})
        assert not plan['errors'], plan['errors']
        steps = list(_steps(plan['steps']))
        for operator in ('expected', 'call_loops'):
            selected = [s for s in steps if s['operator'] == operator]
            assert selected and {s['params']['view'] for s in selected} == {want}
        assert any(r['id'] == f'{measure}[view="{want}"]' for r in plan['how']['measure_recipes'])

    monkeypatch.delitem(lib.references['synth1'], 'arms')
    refused = compile_query(lib, ws.dataset, ws.store, flow, {**call, 'view': 'arms'})
    assert any(e.get('assembly') == 'synth1' and e.get('track') == 'arms'
               and 'arm table' in e['what'] for e in refused['errors']), refused['errors']


def test_the_domain_overlap_threshold_is_forwarded_and_names_the_recipe(ws):
    measure = 'domain_retention_overlap'
    lib = ws.library()
    flow = generate(lib, request_of([measure]))['flow']
    for params, want in [({}, 0.9), ({'overlap_fraction': 0.8}, 0.8)]:
        plan = compile_query(lib, ws.dataset, ws.store, copy.deepcopy(flow), params)
        assert not plan['errors'], plan['errors']
        steps = [s for s in _steps(plan['steps']) if s['operator'] == 'domain_pair_retention']
        assert steps and {s['params']['overlap_fraction'] for s in steps} == {want}
        ids = [r['id'] for r in plan['how']['measure_recipes'] if r['measure'] == measure]
        assert ids and all(f'overlap_fraction={want}' in i for i in ids)


def test_a_mixed_composition_records_the_dots_view_under_the_loop_recipe(ws):
    measure = 'loop_count_per_sample'
    plan = ws.compose([measure, 'compartment_strength'], plan_only=True,
                      params={'loop_view': 'arms', 'compartment_view': 'chrom'})
    assert plan['status'] == 'completed', plan.get('errors')
    assert any(r['id'] == f'{measure}[view="arms"]' for r in plan['how']['measure_recipes'])


def test_site_pair_shift_controls_can_override_the_default(ws, tmp_path):
    from tests.helpers.external_sets import declaration

    sites = tmp_path / 'sites.bed'
    sites.write_text('chrA\t200000\t200100\nchrA\t400000\t400100\n')
    external = {'toy_sites': declaration(sites, type_='peak_set', adapter='peak_bed', assembly='synth1')}
    measure = 'site_pair_contacts'
    for params, want in [({}, 10), ({'shift_controls': 3}, 3)]:
        plan = ws.compose([measure], plan_only=True, params={'site_pair_sets': ['toy_sites'], **params},
                          external_sets=external)
        assert plan['status'] == 'completed', plan.get('errors')
        assert values(plan)['shift_controls']['value'] == want
        assert any(r['id'] == f'{measure}[shift_controls={want}]' for r in plan['how']['measure_recipes'])
