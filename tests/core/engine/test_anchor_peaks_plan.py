"""E1 (4b): the anchor-peak readings and the gained-loop and distance-class switches compile on the toy workspace.
Plan only, nothing runs; synthetic registry (a Control and a Treatment condition, fixed loops and two peak sets)."""
import os

import pytest

from hicagent.schema import sha256_file
from tests.helpers.engine import toy_workspace
from tests.helpers.synthetic import corner_loops, dots_grid


def external(path, kind, adapter, condition, role, **declare):
    return dict(path=str(path), type=kind, adapter=adapter, options={'header': False},
                declare=dict(assembly='synth1', coordinate_system='0-based half-open', condition=condition, cell='toy',
                             source='provided BED', role=role, **declare))


def peak_set(tmp, name, condition, factor=None, start=100_000):
    path = tmp / f'{name}.bed'
    path.write_text(''.join(f'{c}\t{s}\t{s + 500}\n' for c, n in (('chrA', 19_000_000), ('chrB', 15_000_000))
                            for s in range(start, n, 400_000)))
    return external(path, 'peak_set', 'peak_bed', condition, f'{factor or "CTCF"} peaks', **({'factor': factor} if factor else {}))


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('anchor-peaks')
    before = os.getcwd()
    path = corner_loops(tmp / 'fixed.bedpe')
    supported = dots_grid(tmp / 'supported.mcool')

    def registered(raw):
        supported(raw)
        raw['external_sets'] = {'toy_loops': {
            'adapter': 'loop_bedpe', 'options': {'header': False},
            'file': {'path': str(path), 'sha256': sha256_file(path), 'size': path.stat().st_size, 'mtime_ns': path.stat().st_mtime_ns},
            'declare': {'assembly': 'synth1', 'coordinate_system': '0-based half-open', 'condition': 'Control',
                        'cell': 'toy', 'source': 'fixture', 'role': 'fixed loops'}}}

    ws = toy_workspace(tmp, registered)
    yield ws, tmp
    os.chdir(before)


def rows(plan):
    return {p['name']: p for p in plan['how']['params']}


def compose(ws_tmp, factors=('CTCF',), **params):
    ws, tmp = ws_tmp
    sets = {name.lower(): peak_set(tmp, name.lower(), 'Control', name) for name in factors}
    plan = ws.compose(['anchor_motif_orientation'], plan_only=True, external_sets=sets,
                      params={'peak_sets': list(sets), 'chroms': ['chrA'], 'anchor_sets': ['toy_loops'], **params})
    assert plan['status'] == 'completed', plan.get('errors')
    return plan


def motif_step_params(ws_tmp, plan):
    steps = [x for x in ws_tmp[0].store.read_receipt(plan['run_id'])['expanded'] if x['operator'] == 'loop_anchor_motifs']
    assert steps, 'the plan has a loop_anchor_motifs step'
    return steps


def test_any_is_primary_and_all_is_computed_beside_by_default(ws):
    plan = compose(ws)
    assert rows(plan)['anchor_peak_rules']['value'] == ['any', 'all']
    for step in motif_step_params(ws, plan):
        print(step['params'])
        assert step['params']['peak_rules'] == ['any', 'all']


def test_union_peaks_gained_loops_and_distance_classes_are_values_the_caller_gives(ws):
    plan = compose(ws, anchor_peaks_from='union', sample_loop_calls=['enabled'], registered_sample_loops=[],
                   gained_loops=['enabled'], loop_distance_classes=[300000, 600000])
    [step] = motif_step_params(ws, plan)
    assert step['params']['peaks_from'] == 'union' and step['params']['distance_classes'] == [300000, 600000]
    expanded = ws[0].store.read_receipt(plan['run_id'])['expanded']
    [gained] = [x for x in expanded if x['operator'] == 'fixed_loops' and x['params'].get('result_key') == 'gained']
    assert gained['params']['include_conditions'] == [] and gained['params']['leave_out_condition'] == 'Control'
    assert len(motif_step_params(ws, plan)) == 1


def test_without_the_switches_nothing_of_the_gained_or_class_machinery_is_planned(ws):
    plan = compose(ws)
    expanded = ws[0].store.read_receipt(plan['run_id'])['expanded']
    assert not [x for x in expanded if x['operator'] == 'fixed_loops' and x['params'].get('result_key') == 'gained']
    [step] = motif_step_params(ws, plan)
    assert step['params']['distance_classes'] == [] and step['params']['peaks_from'] == 'reference'


def test_nl3a_with_a_ctcf_and_a_cohesin_peak_set_all_is_the_primary_and_any_is_beside(ws):
    plan = compose(ws, factors=('CTCF', 'SMC3'))
    row = rows(plan)['anchor_peak_rules']
    assert row['value'] == ['all', 'any'] and 'peaks.anchor_rules' in str(row)
    [step] = motif_step_params(ws, plan)
    assert step['params']['peak_rules'] == ['all', 'any']


def test_nl3a_with_two_peak_sets_that_are_not_ctcf_and_cohesin_any_stays_the_primary(ws):
    plan = compose(ws, factors=('CTCF', 'H3K27ac'))
    assert rows(plan)['anchor_peak_rules']['value'] == ['any', 'all']


def test_nl3a_a_caller_who_names_the_rules_is_never_changed(ws):
    plan = compose(ws, factors=('CTCF', 'SMC3'), anchor_peak_rules=['any'])
    assert rows(plan)['anchor_peak_rules']['value'] == ['any']
