"""Composition tests that compile or run many measures (60 s or more each alone): moved from
tests/core/engine/test_composing.py so the behaviour tier stays light. They share that module's workspace fixture
and helpers."""
import copy
import json
import os
import re
from pathlib import Path

import pytest
import yaml

from hicagent.compiler import compile_query, parameter_default
from hicagent.composing import generate, request_of
from tests.helpers.engine import render_module, toy_workspace
from tests.core.engine.test_composing import ASSETS, _steps, measures, render, values, ws  # noqa: F401

def _compiled(ws, lib, query):
    c = compile_query(lib, ws.dataset, ws.store, copy.deepcopy(query), {})
    return None if c['errors'] else list(_steps(c['steps']))


SWITCHES = {c['name'] for c in render.load_vocabulary()['concepts'] if c.get('switch') and c.get('unit') == 'switch'}


def lib_measure_params(measure):
    return (render.registry()[measure].get('parameters') or {})


# a legacy measure's fixed_params, and a D95 measure's locked operator parameters (<operator>.<parameter>: value)
FIXED = {name: fixed for name, m in render.registry().items()
         if (fixed := m.get('fixed_params') or {k: e['default'] for k, e in (m.get('parameters') or {}).items()
                                                 if '.' in k and e.get('level') == 'locked' and 'default' in e})}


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



def test_compose_maps_one_bin_size_to_the_family_slots(ws):
    asked = ['compartment_strength', 'decay_ratio']
    plan = ws.compose(asked, params={'bin_size': 100000}, plan_only=True)
    assert plan['status'] == 'completed', plan['errors']
    rows = values(plan)
    mapped = {name: row['value'] for name, row in rows.items() if row.get('given_as') == 'bin_size'}
    assert mapped.keys() >= {'decay_bin_size'}
    assert 'compartment_bin_size' not in mapped
    assert rows['compartment_bin_size']['value'] == 100000
    assert rows['compartment_bin_size']['from'] != 'caller'
    assert set(mapped.values()) == {100000}
    assert all(rows[name]['from'] == 'caller' for name in mapped)
    how = ws.store.read_receipt(plan['run_id'])['how']
    assert 'decay' in how['bin_size_mapping']['families']
    assert 'compartment' not in how['bin_size_mapping']['families']
    assert how['bin_size_mapping']['defaults']['compartment']['parameter'] == 'compartment_bin_size'
    explicit = ws.compose(asked, params=mapped, plan_only=True)
    assert explicit['status'] == 'completed', explicit['errors']
    assert plan['plan'] == explicit['plan'] and plan['plan_inputs'] == explicit['plan_inputs']


def test_compose_standalone_compartments_take_a_bare_bin_size_and_the_explicit_alias(ws):
    # compartment-only request: nothing else reads a bin size, so a bare bin_size is the compartment grid
    only_common = ws.compose(['compartment_sign'], params={'bin_size': 50000}, plan_only=True)
    assert only_common['status'] == 'completed', only_common['errors']
    row = values(only_common)['bin_size']
    assert row['value'] == 50000 and row['from'] == 'caller'
    assert row['given_as'] == 'bin_size (compartment-only request)'
    mapping = only_common['how']['bin_size_mapping']
    assert mapping['taken'] == {'compartment': 'compartment_bin_size'} and 'defaults' not in mapping
    from hicagent.mcp_server import plan_page
    assert 'bin_size taken as compartment_bin_size (compartment-only request).' in plan_page(only_common)
    explicit = ws.compose(['compartment_sign'], params={'bin_size': 100000, 'compartment_bin_size': 50000}, plan_only=True)
    assert explicit['status'] == 'completed', explicit['errors']
    assert values(explicit)['bin_size']['value'] == 50000
    assert values(explicit)['bin_size']['given_as'] == 'compartment_bin_size'


def test_a_named_measure_turns_on_only_the_switch_it_sits_under(ws):
    plan = ws.compose(['loop_count_change'], params={'registered_positions': ['enabled']}, plan_only=True)
    assert plan['status'] == 'completed' and plan['plan_id'], plan['errors']
    named = {m['measure']: m for m in measures(plan)}
    assert named['loop_count_change']['when'] == 'sample_loop_calls' and not named['loop_count_change']['added']
    assert named['reference_loops']['added'] is True
    assert values(plan)['plots']['value'] in ([], None, {}) or 'enabled' not in values(plan)['plots']['value']
    off = ws.compose(['decay_slope'], plan_only=True)
    assert 'loop_count_change' not in {m['measure'] for m in measures(off)}


def test_a_preset_applies_and_the_callers_values_win(ws):
    plain = values(ws.compose(['compartment_strength'], plan_only=True))
    preset = values(ws.compose(['compartment_strength'], plan_only=True, preset='custardpy_defaults'))
    assert plain['saddle_groups']['value'] != preset['saddle_groups']['value'] == 38
    own = values(ws.compose(['compartment_strength'], plan_only=True, preset='custardpy_defaults',
                            params={'saddle_groups': 20}))
    assert own['saddle_groups']['value'] == 20 and own['saddle_groups']['from'] == 'caller'


def test_every_composition_of_a_family_compiles(ws):
    for measure in ('compartment_strength', 'decay_slope', 'domain_strength', 'sample_grouping'):
        plan = ws.compose([measure], plan_only=True)
        assert plan['status'] == 'completed' and plan['how']['steps']['total'], (measure, plan['errors'])


def test_every_template_computing_a_measure_passes_its_fixed_params(ws):
    """A measure's fixed_params (<operator>.<parameter>: value) are what every template computing it passes."""
    lib = ws.library()
    assert 'loop_strength' in FIXED and FIXED['loop_strength']['loop_pileup.common_support'] == 'center'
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
        if composes and set(fixed) - seen:
            # an operator that runs only under one of the measure's own on/off switches (DI-HMM domain positions):
            # its fixed values are checked on the composition with that switch on
            q = generate(lib, request_of([measure])).get('flow')
            for switch in sorted(SWITCHES & set(lib_measure_params(measure))):
                c = compile_query(lib, ws.dataset, ws.store, copy.deepcopy(q), {switch: ['enabled']}) if q else None
                for s in ([] if c is None or c['errors'] else _steps(c['steps'])):
                    for (op, param), value in fixed.items():
                        if s['operator'] == op and param in s.get('params', {}):
                            seen.add((op, param))
                            if s['params'][param] != value and not (s.get('why') and param not in s.get('param_refs', {})):
                                differ.append((f'compose:{measure}+{switch}', s['id'], f'{op}.{param}',
                                               s['params'][param], value))
        missing += [(measure, k) for k in set(fixed) - seen if composes]   # a measure the toy data cannot compose carries none
    assert not differ, differ
    assert not missing, missing   # a fixed_params entry no compiled step carries checks nothing


def test_composing_on_a_question_keeps_what_it_gives_beyond_its_measures_and_composing_its_measures_by_name_loses_it(tmp_path):
    from tests.helpers.engine import timed
    ws = toy_workspace(tmp_path, timed)
    order = {'condition_order': ['Control', 'Treatment_24h', 'Treatment_48h'],
             'registered_positions': ['enabled']}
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


def test_feature_association_composes_with_tables_only(tmp_path, monkeypatch):
    import pandas as pd

    from tests.helpers.external_sets import declaration

    monkeypatch.chdir(tmp_path)
    ws = toy_workspace(tmp_path)
    x, y = tmp_path / 'x.tsv', tmp_path / 'y.tsv'
    x.write_text('feature_id\tsignal\na\t1\nb\t2\nc\t3\nd\t4\n')
    y.write_text('feature_id\tscore\nc\t10\na\t30\nb\t20\n')
    sets = {key: declaration(path, type_='metric_table', adapter='processed_table', assembly='synth1')
            for key, path in {'x': x, 'y': y}.items()}
    for record in sets.values():
        record['options']['header'] = True

    params = dict(association_x_sets=['x'], association_y_sets=['y'],
                  association_x_column='signal', association_y_column='score', bootstrap_reps=0)
    from hicagent import compiler
    original = compiler.compile_query
    calls = []

    def count(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(compiler, 'compile_query', count)
    plan = ws.compose(['feature_association'], params=params, external_sets=sets, plan_only=True)
    assert plan['status'] == 'completed', plan.get('errors')
    assert plan['how']['steps']['total'] == 1

    result = ws.run_plan(plan['plan_id'])
    assert result['status'] == 'completed', (result.get('errors'), result.get('failed_steps'))
    table, = Path(result['delivery_folder']).resolve().rglob('associations.tsv')
    row = pd.read_csv(table, sep='\t').iloc[0]
    assert len(calls) == 1
    assert row['n'] == 3 and row['n_missing'] == 1
    assert row['spearman'] == pytest.approx(-1)
    explained = ws.store.read_receipt(plan['run_id'])
    confirmed = ws.store.read_receipt(result['run_id'])
    assert confirmed['memory_plan'] == explained['memory_plan']

    direct_dir = tmp_path / 'direct'
    direct_dir.mkdir()
    direct_ws = toy_workspace(direct_dir)
    direct = direct_ws.compose(['feature_association'], params=params, external_sets=sets)
    assert direct['status'] == 'completed', direct['errors']
    direct_receipt = direct_ws.store.read_receipt(direct['run_id'])
    direct_table, = Path(direct['delivery_folder']).rglob('associations.tsv')
    assert table.read_bytes() == direct_table.read_bytes()
    assert confirmed['plan_identity'] == explained['plan_identity'] == direct_receipt['plan_identity']


def test_decay_ratio_runs_only_as_requested_evidence(ws):
    positions = {'registered_positions': ['enabled']}
    off = ws.compose(['loop_strength'], params=positions, plan_only=True)
    assert off['status'] == 'completed', off['errors']
    receipt = ws.store.read_receipt(off['run_id'])
    assert all(entry['measure'] != 'decay_ratio' for entry in receipt['composed']['entries'])
    assert not any(step['operator'] == 'contact_decay' for step in receipt['expanded'])
    assert receipt['switched_off_outputs']['decay_ratio'] == ['side_evidence']

    for requested, params in [
        (['loop_strength'], {'side_evidence': ['enabled']}),
        (['loop_strength', 'decay_ratio'], {'side_evidence': []}),
    ]:
        on = ws.compose(requested, params={**positions, **params}, plan_only=True)
        assert on['status'] == 'completed', on['errors']
        receipt = ws.store.read_receipt(on['run_id'])
        assert any(entry['measure'] == 'decay_ratio' for entry in receipt['composed']['entries'])
        assert any(step['operator'] == 'contact_decay' for step in receipt['expanded'])


def test_site_pair_pileups_share_motif_labels_and_select_each_requested_class(ws, tmp_path):
    from tests.helpers.external_sets import declaration

    sites = tmp_path / 'sites.bed'
    positions = range(2_000_000, 4_000_000, 500_000)
    sites.write_text(''.join(f'chrA\t{x}\t{x+100}\n' for x in positions))
    peaks = declaration(sites, type_='peak_set', adapter='peak_bed', assembly='synth1')
    peaks['declare']['condition'] = 'Control'
    motifs = tmp_path / 'motifs.bed'
    motifs.write_text('chrom\tstart\tend\tscore\tstrand\n' +
                      ''.join(f'chrA\t{x}\t{x+10}\t1\t{strand}\n'
                              for x, strand in zip(positions, '+-+-')))
    motif_set = declaration(motifs, type_='motif_set', adapter='motif_bed', assembly='synth1')
    motif_set['options']['header'] = True
    sets = {'toy_sites': peaks, 'toy_motifs': motif_set}
    params = {'site_pair_sets': ['toy_sites'], 'peak_sets': ['toy_sites'], 'motif_sets': ['toy_motifs']}
    for classes in ([], ['convergent', 'divergent', 'tandem', 'not_oriented', 'convergent']):
        call = {'site_pair_motif_classes': classes}
        plan = ws.compose(['site_pair_contacts'], params={**params, **call}, external_sets=sets, plan_only=True)
        assert plan['status'] == 'completed', plan['errors']
        expanded = ws.store.read_receipt(plan['run_id'])['expanded']
        pileups = [s for s in expanded if s.get('operator') == 'loop_pileup'
                   and s['params'].get('result_key') == 'site_pair_contacts']
        labels = [s['id'] for s in expanded if s.get('operator') == 'loop_anchor_motifs']
        if classes:
            assert len(labels) == 1
            assert [s['params']['motif_class'] for s in pileups] == ['convergent', 'divergent', 'tandem', 'not_oriented']
            assert all(s['in']['motif_labels'] == labels[0] + '.loops' for s in pileups)
            filtered_plan = plan
        else:
            assert labels == []
            assert len(pileups) == 1 and pileups[0]['id'].endswith('site_pairs.measure')
            assert not pileups[0]['in'].get('motif_labels')


    refused = ws.compose(['site_pair_contacts'], params={**params, 'site_pair_motif_classes': ['unknown']},
                         external_sets=sets, plan_only=True)
    assert refused['status'] == 'needs_input'
    assert any(error['where'] == 'params.site_pair_motif_classes' for error in refused['errors'])

    result = ws.run_plan(filtered_plan['plan_id'])
    assert result['status'] == 'completed', (result.get('errors'), result.get('failed_steps'))
    import pandas as pd

    folder = Path(result['delivery_folder'])
    summary, = folder.rglob('measure_loops/summary.tsv')
    table = pd.read_csv(summary, sep='\t')
    pooled = table.loc[table.metric.eq('pooled_observed_over_shifted_control')]
    counts = {'convergent': 3, 'divergent': 1, 'tandem': 2, 'not_oriented': 0}
    assert pooled.groupby('motif_class').n_features.unique().map(list).to_dict() == {
        group: [count] for group, count in counts.items()
    }
    assert pooled.loc[pooled.motif_class.eq('not_oriented'), 'value'].isna().all()
    anchors, = folder.rglob('measure_loops/anchors.tsv')
    pairs = pd.read_csv(anchors, sep='\t')
    assert set(zip(pairs.loc[pairs.motif_class.eq('convergent'), 'start1'],
                   pairs.loc[pairs.motif_class.eq('convergent'), 'start2'])) == {
        (2_000_000, 2_500_000), (2_000_000, 3_500_000), (3_000_000, 3_500_000)
    }
    assert 'convergent' in result['cards'] and '3 candidate features' in result['cards']
