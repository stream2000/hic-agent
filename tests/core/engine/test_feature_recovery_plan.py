"""4b E3 feature_recovery plan only (nothing runs): the measure is read beside the domain family on the toy registry, the
caller's recovery conditions reach the operator, the circular-shift null of the peak overlap is planned exactly when a peak
set is given (and then reads the groups the operator wrote), and the maps are bound at full depth only."""
import os

import pytest

from tests.core.engine.test_plan_time_failures import peak_set
from tests.helpers.engine import toy_workspace

PARAMS = {'chroms': ['chrA'], 'reference_condition': 'Control', 'treated_condition': 'Treatment',
          'recovery_conditions': ['Treatment'], 'rank_conditions': [], 'recovery_tail_fraction': 0.1}


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('feature-recovery-plan')
    before = os.getcwd()
    yield toy_workspace(tmp), tmp
    os.chdir(before)


def lines(plan):
    return plan['plan']


def rows(plan):
    return {p['name']: p for p in plan['how']['params']}


def test_the_measure_plans_beside_the_domain_family_and_carries_the_callers_conditions(ws):
    ws, _ = ws
    plan = ws.compose(['feature_recovery'], params=PARAMS, plan_only=True)
    assert plan['status'] == 'completed', plan['errors']
    [step] = [x for x in lines(plan) if x.startswith('full_feature_recovery.recovery = feature_recovery(')]
    assert 'values<-full.strength.values.values' in step and ' = measure_domains(' in ' '.join(lines(plan))
    assert 'matrices' in step                                   # the maps are read at full depth, for the depth ratio
    got = rows(plan)
    assert got['recovery_conditions']['value'] == ['Treatment'] and got['recovery_tail_fraction']['value'] == 0.1
    assert got['treated_condition']['value'] == 'Treatment' and got['recovery_value_kind']['value'] == 'ratio'
    assert got['recovery_depth_scaling']['value'] == 'shallowest'
    assert not [x for x in lines(plan) if 'peak_null' in x]     # no peak set named: no peak overlap, no null


def test_a_peak_set_plans_the_null_of_the_group_overlap_and_no_peak_set_plans_none(ws):
    ws, tmp = ws
    given = ws.compose(['feature_recovery'], params={**PARAMS, 'peak_sets': ['ctl']},
                       external_sets={'ctl': peak_set(tmp, 'ctl', 'Control')}, plan_only=True)
    assert given['status'] == 'completed', given['errors']
    [null] = [x for x in lines(given) if x.startswith('full_feature_recovery.peak_null = association_null')]
    assert 'circular_shift' in null and 'observed<-full_feature_recovery.recovery.groups_set' in null
