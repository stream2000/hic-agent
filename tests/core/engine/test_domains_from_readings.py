"""domains_from and adjacent_domains_from are lists of readings (4B-C4, P01): [control] (the default), [control, each_condition]
(the control rows as they are, the each_condition rows beside them under their own analysis names), [each_condition] (the
older single value, the primary reading). Plan-only on the toy workspace (two conditions)."""
import pytest

from tests.helpers.engine import toy_workspace

MEASURES = ['domain_strength', 'domain_score', 'adjacent_domain_contacts']
BASE = {'chroms': ['chrA'], 'domain_scores': ['enabled'], 'adjacent_domains': ['enabled']}


def steps_of(ws, plan):
    return ws.store.read_receipt(plan['run_id'])['expanded']


def lines_of(plan):
    return list(plan['plan'])


@pytest.fixture(scope='module')
def plans(tmp_path_factory):
    ws = toy_workspace(tmp_path_factory.mktemp('domains_from'))
    out = {}
    for name, extra in [('default', {}), ('control', {'domains_from': ['control']}),
                        ('both', {'domains_from': ['control', 'each_condition']}),
                        ('each', {'domains_from': ['each_condition']}), ('scalar', {'domains_from': 'each_condition'}),
                        ('adjacent_both', {'adjacent_domains_from': ['control', 'each_condition']})]:
        out[name] = ws.compose(MEASURES, plan_only=True, params={**BASE, **extra}), ws
    return out


def plan(plans, name):
    assert plans[name][0]['status'] == 'completed', plans[name][0].get('errors')
    return plans[name][0], plans[name][1]


def analyses(plans, name):
    p, ws = plan(plans, name)
    return sorted({step['params'].get('result_key') for step in steps_of(ws, p)
                   if step['operator'] in ('measure_domains', 'sample_pair_difference', 'pooled_feature_mean')})


def test_the_default_and_a_control_list_read_the_control_domains_only(plans):
    assert analyses(plans, 'default') == analyses(plans, 'control')
    assert not any('_each_condition' in a for a in analyses(plans, 'default'))
    p, ws = plan(plans, 'default')
    assert not any(step['operator'] == 'condition_boundaries' for step in steps_of(ws, p))
    assert all('reference.boundaries' in line for line in lines_of(p) if '.values = measure_domains(' in line)


def test_the_each_condition_rows_come_beside_the_control_rows_which_stay_as_they_are(plans):
    both, ws = plan(plans, 'both')
    default, _ = plan(plans, 'default')
    control = [a for a in analyses(plans, 'both') if not a.endswith('_each_condition') and not a.endswith('_each_condition_pooled')]
    assert control == analyses(plans, 'default')
    each = [a for a in analyses(plans, 'both') if a not in control]
    assert 'domain_strength_each_condition' in each and 'domain_score_each_condition' in each
    # the steps of the control reading are the default's, step for step
    lines = lines_of(both)
    # (the summary step only reads more tables: the each_condition rows)
    for line in lines_of(default):
        if 'measure_summary(' not in line:
            assert line in lines, line
    assert any(step['operator'] == 'condition_boundaries' for step in steps_of(ws, both))
    assert any('strength_each.values = measure_domains(' in line and 'conditions.boundaries' in line for line in lines)
    assert any('.strength.values = measure_domains(' in line and 'reference.boundaries' in line for line in lines)


def test_the_single_value_each_condition_is_still_taken_and_is_the_primary_reading(plans):
    for name in ('each', 'scalar'):
        p, ws = plan(plans, name)
        assert not any('_each_condition' in a for a in analyses(plans, name)), name
        assert any('.strength.values = measure_domains(' in line and 'conditions.boundaries' in line for line in lines_of(p))
        assert not any('strength_each' in line for line in lines_of(p))


def test_adjacent_domains_follow_their_own_list_and_default_to_domains_from(plans):
    p, ws = plan(plans, 'adjacent_both')
    each = analyses(plans, 'adjacent_both')
    assert 'adjacent_domain_contacts_each_condition' in each and 'domain_strength_each_condition' not in each
    both = analyses(plans, 'both')
    assert 'adjacent_domain_contacts_each_condition' in both        # domains_from also sets the source of the adjacent reading


def test_the_each_condition_reading_is_declared_listed_with_its_cost_and_never_added_unasked(plans):
    from tests.core.engine.test_readings_rule import readings_of
    p, _ = plan(plans, 'default')
    axes = readings_of(p)
    for measure in MEASURES:
        axis = axes[measure, 'domain_map']
        assert (axis['primary'], axis['kind']) == ('control', 'school')
        assert axis['companions'] == [{'name': 'each_condition', 'cost': 'moderate', 'computed': False, 'why_not': 'listed'}]
    both, _ = plan(plans, 'both')
    assert readings_of(both)['domain_strength', 'domain_map']['companions'][0]['computed'] is True
