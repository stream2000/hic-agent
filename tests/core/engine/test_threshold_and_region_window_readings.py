"""4B-C2 and 4B-C3: the threshold_rule axis of the boundary family's measures (the Crane delta rule is a listed option, the
default stays Li) and the region_window axis of region_contact_counts (the regions one bin wider and narrower, beside)."""
from tests.core.engine.test_readings_rule import CHROMS, readings_of, rows_of
from tests.helpers.engine import toy_workspace


def test_the_crane_delta_rule_is_a_listed_option_beside_the_li_default(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(['boundary_count_change'], plan_only=True, params={**CHROMS, 'bin_size': 50000})
    assert plan['status'] == 'completed', plan['errors']
    axis = readings_of(plan)['boundary_count_change', 'threshold_rule']
    assert (axis['primary'], axis['kind'], axis['chosen_by']) == ('li', 'school', 'default')
    assert axis['companions'] == [{'name': 'crane_delta', 'cost': 'cheap', 'computed': False, 'why_not': 'listed'}]
    row = rows_of(plan)['threshold']
    assert row['value'] == 'Li'
    alternatives = {a['value']: a for a in row['alternatives']}
    assert alternatives['crane_delta']['source']['paper'] == 'crane2015'
    assert alternatives['crane_delta']['reading']['axis'] == 'threshold_rule'
    assert "Crane's delta rule is the `crane_delta` option" in str(row['source'])


def test_a_caller_who_names_the_crane_rule_has_chosen_it(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(['boundary_count_change'], plan_only=True, params={**CHROMS, 'bin_size': 50000, 'threshold': 'crane_delta'})
    assert plan['status'] == 'completed', plan['errors']
    axis = readings_of(plan)['boundary_count_change', 'threshold_rule']
    assert (axis['primary'], axis['chosen_by']) == ('crane_delta', 'caller')


def test_the_region_window_is_read_one_bin_wider_and_narrower_beside_unless_the_caller_pinned_it(tmp_path):
    ws = toy_workspace(tmp_path)
    params = {'bin_size': 50000, 'contact_regions': ['chrA:0-200000']}
    free = ws.compose(['region_contact_counts'], plan_only=True, params=params)
    assert free['status'] == 'completed', free['errors']
    row = rows_of(free)['region_windows']
    assert row['value'] == ['midpoint', 'plus1', 'minus1'] and row['changed_from']['by'] == 'rule:readings'
    axis = readings_of(free)['region_contact_counts', 'region_window']
    assert axis['primary'] == 'midpoint' and axis['kind'] == 'sensitivity'
    assert [(c['name'], c['computed']) for c in axis['companions']] == [('plus1', True), ('minus1', True)]
    pinned = ws.compose(['region_contact_counts'], plan_only=True, params={**params, 'region_windows': ['midpoint']})
    assert pinned['status'] == 'completed', pinned['errors']
    assert [c['why_not'] for c in readings_of(pinned)['region_contact_counts', 'region_window']['companions']] == ['pinned by caller'] * 2
