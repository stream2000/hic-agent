"""insulation_differential is read beside the boundary family: the plan holds the test step next to the family's own
steps, and the family's other measures compile as before (J: per-position differential insulation)."""
from tests.core.engine.test_readings_rule import CHROMS
from tests.helpers.engine import toy_workspace

PARAMS = {**CHROMS, 'bin_size': 50000}


def operators(ws, plan):
    return [step['operator'] for step in ws.store.read_receipt(plan['run_id'])['expanded']]


def test_the_test_step_is_planned_beside_the_boundary_family_on_its_tracks_and_control_boundaries(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(['insulation_differential'], plan_only=True, params=PARAMS)
    assert plan['status'] == 'completed', plan['errors']
    ops = operators(ws, plan)
    assert ops.count('insulation_differential') >= 1 and 'insulation' in ops and 'measure_boundaries' in ops
    # the class and the test of the control boundaries are not computed unasked
    assert 'boundary_classes' not in ops


def test_the_per_boundary_class_and_the_per_position_test_compile_together_and_the_class_steps_are_unchanged(tmp_path):
    ws = toy_workspace(tmp_path)
    alone = ws.compose(['boundary_per_boundary_change'], plan_only=True, params=PARAMS)
    both = ws.compose(['boundary_per_boundary_change', 'insulation_differential'], plan_only=True, params=PARAMS)
    assert alone['status'] == 'completed' and both['status'] == 'completed', (alone['errors'], both['errors'])
    a, b = operators(ws, alone), operators(ws, both)
    assert 'insulation_differential' not in a and b.count('insulation_differential') >= 1
    # the class steps and the family steps are the same with and without the new reading
    # (each named measure adds its own summary step)
    new = {'insulation_differential', 'measure_summary'}
    assert [o for o in b if o not in new] == [o for o in a if o not in new]
    assert b.count('measure_summary') == a.count('measure_summary') + 1
