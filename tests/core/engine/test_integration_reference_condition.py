"""The control of the integration family beside another family (blocking asset bug E1, Q12): composed with the compartment
measures, the integration family's reference_condition is renamed integration_reference_condition, and its literal default
null (the family allows a measure without a control) used to win over the dataset's declared control, so
expression-change-by-switch inside it got None for its `condition` parameter ("Cannot run yet ... wrong parameter type").
A renamed optional condition reads the dataset's convention of its own name like the other families' controls; a dataset
that declares none leaves it null."""
from tests.helpers.engine import toy_workspace

SWITCH = ['compartment_switching', 'expression_change_by_compartment_switch']


def no_default_control(raw):
    raw['defaults'].pop('reference_condition')


def row(plan, name):
    return next(p for p in plan['how']['params'] if p['name'] == name)


def control_errors(plan):
    return [e for e in plan.get('errors') or [] if 'reference_condition' in e['where']]


def test_the_integration_control_beside_the_compartment_family_is_the_datasets_control(tmp_path):
    plan = toy_workspace(tmp_path).compose(SWITCH, plan_only=True)
    assert not control_errors(plan), control_errors(plan)
    found = row(plan, 'integration_reference_condition')
    assert found['value'] == 'Control' and found['origin'] == 'dataset:reference_condition', found
    assert row(plan, 'compartment_reference_condition')['origin'] == found['origin']   # as every other family's


def test_without_a_declared_control_the_optional_integration_control_stays_null(tmp_path):
    # association-only: no measure of the call compares with a control; the dataset names none and the call gives none
    plan = toy_workspace(tmp_path, no_default_control).compose(['compartment_strength', 'feature_association'], plan_only=True)
    assert not control_errors(plan), control_errors(plan)
    found = row(plan, 'integration_reference_condition')
    assert found['value'] is None and found['origin'] == 'template', found
