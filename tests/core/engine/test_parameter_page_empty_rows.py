"""The parameter page leaves out a row whose value is empty and is the template's empty default (no_contrast: '', an empty
list slot); the plan record keeps every row and the page names the ones it left out (mcp_server detail parameters)."""
from hicagent.mcp_server import empty_default


def test_an_empty_value_that_is_the_template_default_is_left_out_and_a_chosen_empty_value_is_not():
    assert empty_default({'name': 'groups', 'value': {}, 'from': 'query', 'origin': 'template'})
    assert empty_default({'name': 'no_contrast', 'value': '', 'from': 'library', 'equals_default': 'measure:m'})
    # a rule or the data chose the empty value: the page shows it (it is a decision, not a default)
    assert not empty_default({'name': 'boundary_depth_seeds', 'value': [], 'from': 'depth_rule', 'origin': 'rule:depth_seeds'})
    assert not empty_default({'name': 'exclude_samples', 'value': [], 'from': 'caller'})
    # a value that is not empty is always shown
    assert not empty_default({'name': 'windows', 'value': [200000], 'from': 'query', 'origin': 'template'})
    assert not empty_default({'name': 'alpha', 'value': 0, 'from': 'query', 'origin': 'template'})
