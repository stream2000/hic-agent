"""TADCompare per donor pair is planned beside the pooled route: the design step reads the dataset's own pairing (the registry's
paired_control, else a shared batch), and an unpaired dataset still plans the same steps with an empty pairing, so the card says
the pooled route is the only reading (TADP)."""
from tests.core.engine.test_readings_rule import CHROMS
from tests.helpers.engine import toy_workspace

PARAMS = {**CHROMS, 'bin_size': 50000}


def steps(ws, plan):
    return ws.store.read_receipt(plan['run_id'])['expanded']


def design_pairs(ws, plan):
    (step,) = [s for s in steps(ws, plan) if s['operator'] == 'tadcompare_pair_design']
    return step['params'].get('pairs'), step['params'].get('pair_by')


def pair_the_samples(raw):
    for name, control in {'T1': 'C1', 'T2': 'C2'}.items():
        raw['samples'][name]['paired_control'] = control


def test_the_per_pair_steps_are_planned_beside_the_pooled_steps_and_read_the_registrys_pairs(tmp_path):
    ws = toy_workspace(tmp_path, change=pair_the_samples)
    plan = ws.compose(['tadcompare_boundary_classes'], plan_only=True, params=PARAMS)
    assert plan['status'] == 'completed', plan['errors']
    ops = [s['operator'] for s in steps(ws, plan)]
    assert ops.count('tadcompare_boundaries') == 1                       # the pooled route, as before
    assert ops.count('tadcompare_pair_design') == ops.count('tadcompare_pairs') == ops.count('tadcompare_pair_summary') == 1
    pairs, pair_by = design_pairs(ws, plan)
    assert pairs == {'T1': ['C1'], 'T2': ['C2']} and pair_by == 'registry'     # taken from the registry, no donor named in the library


def test_an_unpaired_dataset_plans_the_same_steps_with_no_pairs_and_the_pooled_route_stays(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(['tadcompare_boundary_classes'], plan_only=True, params=PARAMS)
    assert plan['status'] == 'completed', plan['errors']
    assert 'tadcompare_boundaries' in [s['operator'] for s in steps(ws, plan)]
    assert not design_pairs(ws, plan)[0]                                   # nothing declared: the design step writes not_paired rows


def test_the_caller_can_switch_the_per_pair_route_to_the_pooled_one_by_giving_no_pairs(tmp_path):
    ws = toy_workspace(tmp_path, change=pair_the_samples)
    plan = ws.compose(['tadcompare_boundary_classes'], plan_only=True, params={**PARAMS, 'paired_controls': {}})
    assert plan['status'] == 'completed', plan['errors']
    assert design_pairs(ws, plan)[0] == {}
