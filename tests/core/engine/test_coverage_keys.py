"""Pin tests for the plan's "not done" keys, written before stage 2.3 moves them (planner/coverage.py): synthetic plans
that produce each key which no other test reaches, and assert outcomes only (which measure, which switch, which kind of
need), never wording. Toy libraries; nothing runs."""
from types import SimpleNamespace

import pytest
import yaml

from hicagent.compiler import compile_query
from tests.helpers.engine import env, operator  # noqa: F401

SWITCH = {'type': 'list[string]', 'default': []}
ON = ['enabled']
BASIS = 'Switch: given ["enabled"]. Computes the extra table.'


def registry(library, **measures):
    """measures/<name>.yaml of the toy asset set: {name: {needs: ...}}."""
    folder = library.root / 'measures'
    folder.mkdir(exist_ok=True)
    for name, entry in measures.items():
        (folder / f'{name}.yaml').write_text(yaml.safe_dump({'measure': name, **entry}))


def switch_concept(library, name):
    """vocabulary/concepts/<name>.yaml of the toy asset set: a switch (unit switch: given ["enabled"] it is on)."""
    folder = library.root / 'vocabulary' / 'concepts'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f'{name}.yaml').write_text(yaml.safe_dump({'name': name, 'type': 'list[string]', 'unit': 'switch', 'means': BASIS}))


def toy_query(library, entries, parameters=None, outputs=None):
    """One step per measure on the toy matrices; `entries` = [(measure, when)]; every measure has its own output."""
    library.operators['pairs'] = operator({'matrices': {'type': 'matrix', 'count': {'min': 1}}}, {'table': {'type': 'track'}},
                                          {'result_key': {'type': 'string', 'default': ''}})
    entries = [(m, w) for m, w in entries]
    steps = [{'id': m, 'operator': 'pairs', 'in': {'matrices': 'matrices'}, 'params': {'result_key': m}} for m, _ in entries]
    outs = {f'{m}_table': {'type': 'track', 'from': m, **({'when': '$' + w} if w else {})} for m, w in entries}
    return {'name': 'coverage-toy',
            'parameters': {'measures': {'type': 'list[string]', 'default': []}, **(parameters or {})},
            'inputs': {'matrices': {'type': 'matrix', 'select': {'conditions': ['Control', 'KD'], 'bin_size': 25_000}}},
            'measures': [{'measure': m, **({'when': w} if w else {})} for m, w in entries],
            'measure_outputs': {m: [f'{m}_table'] for m, _ in entries},
            'steps': steps, 'outputs': outputs or outs}


def compile_toy(env, query, measures=None, **params):
    library, dataset, store, _ = env
    return compile_query(library, dataset, store, query, params={'measures': measures or [], **params})


# ---- off_measures and switched_off_outputs: a measure's own switch is off ----------------------------------------------

def test_a_measure_under_a_switch_that_is_off_is_listed_with_the_value_that_turns_it_on_or_none(env):
    library = env[0]
    switch_concept(library, 'plots')
    query = toy_query(library, [('plain', None), ('valued', 'plots'), ('supplied', 'sites')],
                      {'plots': {**SWITCH, 'basis': BASIS}, 'sites': dict(SWITCH)})
    result = compile_toy(env, query)
    rows = {r['measure']: r for r in result['off_measures']}
    assert set(rows) == {'valued', 'supplied'}
    assert [(s['parameter'], s['on']) for s in rows['valued']['switches']] == [('plots', '[enabled]')]
    assert [(s['parameter'], s['on']) for s in rows['supplied']['switches']] == [('sites', None)]
    # the receipt's switched-off outputs say the same measures' tables are not produced, by their switch
    assert set(result['not_produced']) == {'valued_table', 'supplied_table'}
    assert 'plain_table' in result['outputs'] and not result['errors']


def test_a_switch_turned_on_leaves_the_measure_out_of_off_measures(env):
    library = env[0]
    query = toy_query(library, [('plain', None), ('valued', 'plots')], {'plots': {**SWITCH, 'basis': BASIS}})
    result = compile_toy(env, query, plots=ON)
    assert result['off_measures'] == [] and result['not_produced'] == {}
    assert {'plain_table', 'valued_table'} <= set(result['outputs'])


def test_naming_measures_lists_only_the_named_ones_that_are_off(env):
    library = env[0]
    query = toy_query(library, [('plain', None), ('valued', 'plots'), ('supplied', 'sites')],
                      {'plots': {**SWITCH, 'basis': BASIS}, 'sites': dict(SWITCH)})
    result = compile_toy(env, query, ['plain', 'valued'])
    assert [r['measure'] for r in result['off_measures']] == ['valued']
    assert [r['measure'] for r in result['left_out_measures']] == ['supplied']


# ---- unmet_needs: kinds samples, conditions and files ------------------------------------------------------------------

def test_a_delivered_measure_that_needs_more_samples_is_an_unmet_need_of_kind_samples(env):
    library = env[0]
    registry(library, pair_m={'needs': {'samples': 9, 'why': 'compares samples'}})
    result = compile_toy(env, toy_query(library, [('plain', None), ('pair_m', None)]))
    [row] = result['unmet_needs']
    assert (row['item'], row['kind']) == ('pair_m', 'samples')
    assert row['has'] == 3 and row['samples'] == ['c1', 'c2', 'k1']
    assert not result['errors']          # `plain` can still be computed: the plan does not stop


def test_a_measure_needing_annotated_conditions_is_an_unmet_need_of_kind_conditions(env):
    library, dataset = env[0], env[1]
    dataset.condition_annotated = False
    registry(library, grouped_m={'needs': {'conditions': 'annotated'}})
    result = compile_toy(env, toy_query(library, [('plain', None), ('grouped_m', None)]))
    [row] = result['unmet_needs']
    assert (row['item'], row['kind']) == ('grouped_m', 'conditions')


def test_a_measure_whose_files_are_missing_is_an_unmet_need_of_kind_files_and_total_stops_the_plan(env, tmp_path):
    library, dataset = env[0], env[1]
    for name in dataset.samples:
        dataset.samples[name]['hic_path'] = str(tmp_path / f'{name}-gone.hic')
    registry(library, hic_m={'needs': {'files': 'hic_path', 'why': 'reads the .hic files'}})
    result = compile_toy(env, toy_query(library, [('plain', None), ('hic_m', None)]))
    [row] = result['unmet_needs']
    assert (row['item'], row['kind'], row['total']) == ('hic_m', 'files', True)
    assert row['samples'] == ['c1', 'c2', 'k1']


# ---- single_sample / switched_single -----------------------------------------------------------------------------------

def one_sample(env):
    dataset = env[1]
    dataset.conditions = {'KD': {'aliases': []}}
    dataset.samples = {'k1': {'condition': 'KD'}}
    dataset.defaults = {'bin_size': 25_000}


def test_one_selected_sample_turns_off_a_same_depth_switch_and_says_the_selection_is_one_sample(env):
    library = env[0]
    one_sample(env)
    query = toy_query(library, [('plain', None), ('depth_m', 'same_depth')],
                      {'same_depth': {**SWITCH, 'default': ON, 'depth_match': True}})
    query['inputs']['matrices']['select']['conditions'] = ['KD']
    result = compile_toy(env, query)
    [row] = result['switched_single']
    assert row['param'] == 'same_depth' and row['was'] == ON
    assert result['single_sample']['sample'] == 'k1'
    assert [r['measure'] for r in result['off_measures']] == ['depth_m']


# ---- unavailable_components: a switch whose operator needs a reference track the assembly lacks ------------------------

def test_a_component_switch_without_its_reference_track_is_unavailable_and_switched_off(env):
    library = env[0]
    library.operators['pairs'] = operator({'matrices': {'type': 'matrix', 'count': {'min': 1}}}, {'table': {'type': 'track'}},
                                          {'result_key': {'type': 'string', 'default': ''}})
    library.operators['pairs'].spec['references'] = ['gc']
    query = toy_query(library, [('plain', None), ('gc_m', 'gc_part')],
                      {'gc_part': {**SWITCH, 'default': ON, 'requires': {'bin_size': 25_000, 'operators': ['pairs']}}})
    # toy_query re-registers `pairs` without the reference declaration; put it back
    library.operators['pairs'].spec['references'] = ['gc']
    result = compile_toy(env, query)
    [row] = result['unavailable_components']
    assert (row['component'], row['operator'], row['track']) == ('gc_part', 'pairs', 'gc')
    assert result['params']['gc_part'] == [] and result['param_sources']['gc_part'] == 'unavailable_reference'
    assert [r['measure'] for r in result['off_measures']] == ['gc_m']


# ---- skipped_tables: a conditional delivery table no kept producer writes is "not applicable" -----------------------------

def test_a_conditional_delivery_table_without_a_kept_producer_is_not_applicable_in_skipped_tables(env):
    library = env[0]
    query = toy_query(library, [('plain', None), ('extra', None)])
    # the table is delivered with `plain` when a step that writes it is kept; the only producer is `extra`'s step, which
    # a call asking for `plain` alone leaves out
    query['outputs']['extra_table'] = {'type': 'track', 'from': 'extra.table', 'deliver_if_kept': 'pairs/extra.tsv'}
    query['delivers'] = [{'quantity': 'extra table', 'table': 'pairs/extra.tsv', 'columns': [], 'measure': 'plain'}]
    result = compile_toy(env, query, ['plain'])
    assert list(result['skipped_tables']) == ['pairs/extra']
    assert result['skipped_tables']['pairs/extra'].startswith('not applicable')
    assert 'extra_table' not in result['outputs']


# ---- empty_inputs: steps that run without any of the caller's files (and steps fed only by them) -------------------------

def test_empty_inputs_names_the_step_that_runs_without_the_callers_peaks_and_will_not_produce_agrees(tmp_path):
    from tests.core.engine.test_not_produced import QUESTION, flow
    from tests.helpers.engine import toy_workspace
    ws = toy_workspace(tmp_path)
    plan = ws.run(flow=str(flow(tmp_path)), plan_only=True, question=QUESTION)
    receipt = ws.store.read_receipt(plan['run_id'])
    # `overlap` runs on its matrix without the peaks; `tally` reads only the peaks and is left out (skipped)
    assert set(receipt['empty_inputs']) == {'overlap'}
    row = receipt['empty_inputs']['overlap']
    assert row['params'] == ['peak_sets'] and row['via'] == [] and row['slots'] == ['peaks']
    assert {o for r in receipt['will_not_produce'] for o in r['outputs']} == {'result', 'counts'}
    assert [s['id'] for s in receipt['expanded']] == ['overlap']
