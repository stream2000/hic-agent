"""A composed plan carries the reference condition under each family's renamed parameter; the selected groups and the
paired-control notes read it from there (the plain name alone read None: every registered control was called "not
selected" on the Q12 I-full plan page)."""
from types import SimpleNamespace

from hicagent.compiler import reference_of, selected_groups


def dataset():
    members = {'Control': ['C1', 'C2'], 'Treated': ['T1', 'T2']}
    return SimpleNamespace(conditions=list(members), members=lambda c: members[c])


def test_the_plain_name_wins_and_a_renamed_one_is_read_when_it_is_alone():
    assert reference_of({'reference_condition': 'Control', 'loop_reference_condition': 'Treated'}) == 'Control'
    assert reference_of({'compartment_reference_condition': 'Control', 'integration_reference_condition': 'Control'}) == 'Control'
    assert reference_of({'compartment_reference_condition': 'Control', 'loop_reference_condition': 'Treated'}) is None
    assert reference_of({}) is None


def test_the_selected_groups_keep_the_controls_of_a_renamed_reference():
    groups = selected_groups(dataset(), {'compartment_reference_condition': 'Control', 'conditions': ['Treated']})
    assert groups == {'Control': ['C1', 'C2'], 'Treated': ['T1', 'T2']}
