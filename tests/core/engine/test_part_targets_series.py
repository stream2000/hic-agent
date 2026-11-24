"""A series target, stage 2.3b-i: the registry's `series: {by, time, source}` fact (Dataset.series, checked at load), the target's
resolution (one series named, or the only one) and its binding into `condition_order`; a registry with no time at all has no
series (`not_available`). Toy registry with two time courses."""
import pytest

from hicagent import contract
from hicagent.dataset import RegistryError
from hicagent.planner import coverage, part_targets
from tests.helpers.engine import toy_workspace

FACT = {'by': 'batch', 'time': 'minutes', 'source': 'GSE000000: the toy time courses, minutes after release'}


def two_series(raw, **fact):
    for name, batch, t in (('C1', 'A', 0), ('T1', 'A', 30), ('C2', 'B', 0), ('T2', 'B', 60)):
        raw['samples'][name].update(batch=batch, minutes=t)
    raw['series'] = {**FACT, **fact}


def resolved(ws, target):
    [row] = part_targets.resolve([{'part': 'over time', 'measures': [], 'target': target}], ws.dataset)
    return row


def test_a_registry_series_groups_the_samples_of_one_by_value_in_time_order(tmp_path):
    ws = toy_workspace(tmp_path, two_series)
    assert ws.dataset.series() == {
        'A': {'by': 'batch', 'time': 'minutes', 'unit': None, 'conditions': ['Control', 'Treatment'], 'times': [0, 30]},
        'B': {'by': 'batch', 'time': 'minutes', 'unit': None, 'conditions': ['Control', 'Treatment'], 'times': [0, 60]}}
    solo = (tmp_path / 'solo').mkdir() or toy_workspace(tmp_path / 'solo', lambda raw: (two_series(raw), raw['samples']['T2'].update(batch='A', minutes=90)))
    assert list(solo.dataset.series()) == ['A'] and solo.dataset.series()['A']['times'] == [0, 30, 90]


@pytest.mark.parametrize('change, problem', [
    ({'source': ''}, 'series must be'), ({'time': 'batch'}, 'both batch'), ({'time': 'nothing'}, 'no sample has the field nothing')])
def test_a_series_that_is_not_how_the_samples_were_made_is_refused_at_load(tmp_path, change, problem):
    with pytest.raises(RegistryError, match=problem):
        toy_workspace(tmp_path, lambda raw: two_series(raw, **change))


def test_a_sample_without_the_time_in_a_timed_group_is_refused_and_an_untimed_group_is_no_series(tmp_path):
    with pytest.raises(RegistryError, match='sample T1 has no minutes'):
        toy_workspace(tmp_path, lambda raw: (two_series(raw), raw['samples']['T1'].pop('minutes')))
    ws = (tmp_path / 'two').mkdir() or toy_workspace(tmp_path / 'two', lambda raw: (two_series(raw), [raw['samples'][n].pop('minutes') for n in ('C2', 'T2')]))
    assert list(ws.dataset.series()) == ['A']


def test_a_series_target_names_one_series_or_is_the_only_one_and_the_others_are_said(tmp_path):
    ws = toy_workspace(tmp_path, two_series)
    both = resolved(ws, {'type': 'series'})
    assert both['status'] == 'unresolved' and 'name one' in both['reason'] and [g['value'] for g in both['give']] == ['A', 'B']
    one = resolved(ws, {'type': 'series', 'name': 'B'})
    assert one['status'] == 'resolved' and one['resolved']['conditions'] == ['Control', 'Treatment']
    assert one['resolved']['series']['times'] == [0, 60] and 'A' in one['note']
    assert resolved(ws, {'type': 'series', 'name': 'C'})['status'] == 'unresolved'


def test_no_time_at_all_is_not_available_and_a_time_axis_without_a_series_is_only_unresolved(tmp_path):
    bare = toy_workspace(tmp_path)
    row = resolved(bare, {'type': 'series'})
    assert row['status'] == 'unresolved' and row['unavailable']
    timed = (tmp_path / 'timed').mkdir() or toy_workspace(tmp_path / 'timed', lambda raw: (two_series(raw), raw.pop('series'), raw.update(time_axis={'field': 'minutes', 'unit': 'min'})))
    row = resolved(timed, {'type': 'series'})
    assert row['status'] == 'unresolved' and not row.get('unavailable') and 'declares no series' in row['reason']


def planned(ws, target, measures=('decay_slope',), **params):
    result = ws.compose(['decay_slope'], params=params, plan_only=True, parts=[{'part': 'over time', 'measures': list(measures), 'target': target}])
    return ws.store.read_receipt(result['run_id'])


def test_a_named_series_binds_its_conditions_in_time_order_into_condition_order_and_the_caller_wins(tmp_path):
    ws = toy_workspace(tmp_path, two_series)
    receipt = planned(ws, {'type': 'series', 'name': 'A'})
    [row] = receipt['how']['targets']
    assert row['status'] == 'bound' and {b['param'] for b in row['bound']} == {'conditions', 'condition_order'}
    order = [p for p in receipt['how']['params'] if p['name'] == 'condition_order'][0]
    assert order['value'] == ['Control', 'Treatment'] and order['origin'] == 'rule:part_targets'
    given = planned(ws, {'type': 'series', 'name': 'A'}, condition_order=['Treatment', 'Control'])
    [row] = given['how']['targets']
    assert {b['param'] for b in row['bound']} == {'conditions'}      # the caller's own order stays; the part still gives the conditions
    assert [p for p in given['how']['params'] if p['name'] == 'condition_order'][0]['value'] == ['Treatment', 'Control']


def test_a_target_the_data_cannot_have_makes_the_part_not_available(tmp_path):
    ws = toy_workspace(tmp_path)
    receipt = planned(ws, {'type': 'series'}, measures=())
    [row] = [r for r in receipt['coverage'] if r['part'] == 'over time']
    assert row['status'] == 'not_available' and 'series target' in row['reason']
