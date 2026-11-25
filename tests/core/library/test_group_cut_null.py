"""4b E3 class check: a measure whose groups are cut by a statistic carries a null for what the groups are compared with, and
names the cut. Members are found by the columns they deliver (a table that names the cut, or holds the cuts of a statistic);
each is either checked here or listed with why it is not a member. A new member without a null fails."""
import copy

import yaml

from tests.helpers.library_tree import REPO

CUT_COLUMNS = {'selected_by', 'top_cut', 'bottom_cut', 'score_high', 'score_low'}
# measures that deliver a cut, with why they carry no null of their own
NOT_MEMBERS = {
    'decay_curve': 'its selected_by column says which rule picked the derivative peak (highest or highest reliable), not a '
                   'statistic that cut groups of data: there are no groups and no selection to correct (4b DECAY)',
    'feature_association': 'the quantile contrast cuts on x and compares y, another quantity, with a Fisher or Mann-Whitney '
                           'test: the groups are not described by the statistic that cut them, so there is no selection '
                           'to correct (it is off unless asked and says its cut in the table)',
}


def measures():
    return {p.stem: yaml.safe_load(p.read_text()) for p in sorted((REPO / 'sets/core/measures').glob('*.yaml'))}


def members(all_measures):
    out = {}
    for name, m in all_measures.items():
        for item in m.get('delivers') or []:
            if CUT_COLUMNS & set(item.get('columns') or []):
                out.setdefault(name, []).append(item)
    return out


def problems(name, m, items):
    """Why a member breaks the class rule: no null table, or no table that names the cut."""
    found = []
    # The null is an association_null table, or a p_selected column beside the cut: a null that repeats the pick on shuffled
    # data (4b F3 chromosome_pair_blocks), so it counts the selection itself.
    if not any(str(i.get('table', '')).startswith('association_null/') or 'p_selected' in (i.get('columns') or [])
               for i in m.get('delivers') or []):
        found.append(f'{name}: groups are cut by a statistic but no association_null table (or p_selected null) is delivered')
    if not any('selected_by' in (i.get('columns') or []) for i in items):
        found.append(f'{name}: no delivered table names the statistic that cut the groups (a selected_by column)')
    return found


def test_every_measure_that_cuts_groups_by_a_statistic_carries_a_null_and_names_the_cut():
    everything = measures()
    found = members(everything)
    assert 'feature_recovery' in found, 'the class walk no longer finds the measure it was written for'
    for name, items in found.items():
        if name in NOT_MEMBERS:
            continue
        assert not problems(name, everything[name], items)


def test_a_new_member_without_a_null_is_found():
    fake = copy.deepcopy(measures()['feature_recovery'])
    fake['delivers'] = [i for i in fake['delivers'] if not str(i.get('table', '')).startswith('association_null/')]
    assert problems('fake', fake, members({'fake': fake})['fake'])
    nameless = copy.deepcopy(measures()['feature_recovery'])
    for item in nameless['delivers']:
        item['columns'] = [c for c in item.get('columns') or [] if c != 'selected_by']
    assert problems('nameless', nameless, members({'nameless': nameless})['nameless'])


def test_the_listed_non_members_still_deliver_a_cut():
    found = members(measures())
    for name in NOT_MEMBERS:
        assert name in found, f'{name} no longer delivers a cut column: take it off NOT_MEMBERS'
