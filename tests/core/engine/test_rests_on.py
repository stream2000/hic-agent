"""The "Rests on" line (DESIGN-READINGS §4.3, commit R-d): one line on the plan page, beside the Coverage line, from the plan's
`how.readings`; one on a measure's card, from the same rows plus what the card already compares between the delivered readings.
The planner says which reading each axis used, who chose it and what the companions are; it never says whether they agree."""
from hicagent.mcp_server import plan_page
from hicagent.readings_text import rests_on_line
from tests.helpers.engine import toy_workspace
from tests.helpers.library import SET

import importlib.util

CHROMS = {'chroms': ['chrA']}


def load_cards():
    spec = importlib.util.spec_from_file_location('cards_rests_on', SET / 'tools' / 'cards.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cards = load_cards()


def row(axis='e1_grouping', kind='school', primary='shared', chosen_by='default', companions=None, measure='m', **extra):
    companions = [{'name': 'own', 'cost': 'moderate', 'computed': False, 'why_not': 'listed'}] if companions is None else companions
    return {'measure': measure, 'axis': axis, 'kind': kind, 'primary': primary, 'chosen_by': chosen_by, 'params': [axis],
            'companions': companions, **extra}


# ---- the text ----

def test_a_school_the_question_should_name_is_always_said_and_says_the_question_did_not_name_it():
    line = rests_on_line([row(question_names=True)])
    assert line == ('Rests on: e1 grouping = shared (school; library default; the question did not name the school) — '
                    'own: not computed (listed).')
    named = rests_on_line([row(question_names=True, chosen_by='caller', primary='own',
                               companions=[{'name': 'shared', 'cost': 'none', 'computed': True, 'computed_by': 'caller'}])])
    assert 'e1 grouping = own (school; set in this call)' in named and 'shared: computed beside' in named


def test_a_scenario_or_school_axis_the_default_chose_is_said_and_one_a_context_rule_or_a_pin_chose_is_not_unless_it_disagrees():
    assert 'library default, no rule for this data' in rests_on_line([row('orientation_track', 'scenario', 'gc')])
    for chose in ('caller', 'verify', 'rule:resolution_merge'):
        assert rests_on_line([row('orientation_track', 'scenario', 'gc', chose)]) is None
    compared = {('orientation_track', 'own'): {'status': 'direction changes', 'detail': 'E70→6M: down under gc, up under gene density',
                                                'disagrees': True}}
    said = rests_on_line([row('orientation_track', 'scenario', 'gc', 'caller',
                              companions=[{'name': 'own', 'cost': 'cheap', 'computed': True}])], compared)
    assert said == 'Rests on: orientation track = gc (scenario; set in this call) — own: direction changes (E70→6M: down under gc, up under gene density).'


def test_a_sensitivity_axis_is_one_clause_even_when_pinned_and_says_what_was_computed():
    line = rests_on_line([row('window', 'sensitivity', 'w200k', 'caller',
                              companions=[{'name': 'w500k', 'cost': 'moderate', 'computed': True, 'computed_by': 'default'}])])
    assert line == 'Rests on: window = w200k (sensitivity; set in this call) — w500k: computed beside.'


def test_a_companion_that_was_not_computed_says_why_and_a_value_outside_the_declared_readings_is_said():
    for why in ('listed', 'expensive', 'pinned by caller'):
        line = rests_on_line([row(companions=[{'name': 'own', 'cost': 'moderate', 'computed': False, 'why_not': why}],
                                  question_names=True)])
        assert f'own: not computed ({why})' in line
    outside = rests_on_line([row('window', 'sensitivity', None, 'caller', value=[300000], companions=[])])
    assert outside == 'Rests on: window = a value outside the declared readings ([300000]).'


def test_a_companion_computed_at_snapped_bins_says_that_value_and_a_card_comparison_keeps_it():
    snapped = {'name': 'w500k', 'cost': 'moderate', 'computed': True, 'computed_by': 'default', 'snapped_to': 480000, 'bin_size': 40000}
    page = rests_on_line([row('window', 'sensitivity', 'w200k', companions=[snapped])])
    assert page == 'Rests on: window = w200k (sensitivity; library default) — w500k: 480 kb at 40 kb bins (snapped to a multiple of the bin).'
    card = rests_on_line([row('window', 'sensitivity', 'w200k', companions=[snapped])],
                         {('window', 'w500k'): {'status': 'same direction'}}, {'window': {'w500k': '500 kb window'}})
    assert '500 kb' not in card and 'w500k (480 kb at 40 kb bins, snapped to a multiple of the bin): same direction' in card
    onto = {'name': 'w500k', 'cost': 'moderate', 'computed': False, 'why_not': 'snaps onto the primary at this bin',
            'snapped_to': 1000000, 'bin_size': 1000000}
    assert 'w500k: not computed (snaps onto the primary at this bin)' in rests_on_line([row('window', 'sensitivity', 'w200k', companions=[onto])])


def test_the_plan_page_groups_measures_with_the_same_reading_and_a_card_names_none():
    rows = [row('orientation_track', 'scenario', 'gc', measure=name) for name in ('b_measure', 'a_measure')]
    assert 'for a_measure, b_measure' in rests_on_line(rows, by_measure=True)
    assert ' for a_measure' not in rests_on_line(rows[:1]) and ' for b_measure' not in rests_on_line(rows[:1])


# ---- on a plan page ----

def test_the_plan_page_says_what_the_conclusions_rest_on_beside_the_coverage_line(tmp_path):
    ws = toy_workspace(tmp_path)
    plan = ws.compose(['compartment_strength', 'boundary_count_change'], plan_only=True, params=CHROMS)
    assert plan['status'] == 'completed', plan.get('errors')
    lines = plan_page(plan).splitlines()
    assert lines[1].startswith('Coverage: ') and lines[2].startswith('Rests on: ')
    said = lines[2]
    assert ('e1 grouping = shared (school; library default; the question did not name the school) for compartment_strength '
            '— own: computed beside') in said      # the own-E1 reading is computed beside (4b A1)
    assert 'orientation track = gc (scenario; library default, no rule for this data) for compartment_strength' in said
    assert 'window = w200k (sensitivity; library default) for boundary_count_change — w500k: computed beside' in said
    # a caller who names the reading is said as having chosen it; nothing else about the plan moves
    named = ws.compose(['compartment_strength'], plan_only=True, params={**CHROMS, 'saddle_groupings': ['own']})
    assert 'e1 grouping = own (school; set in this call)' in next(
        line for line in plan_page(named).splitlines() if line.startswith('Rests on: '))


# ---- on a card ----

def strength_card(tmp_path, own):
    """The card of compartment_strength over its summary with two readings: the shared reading raises Treated above Control
    (10 -> 20); `own` is the own-E1 reading's Treated value (Control 10). The summary flags the primary contrast row when the
    companion moves the other way (operators/measure_summary.py); the card says what the flag says."""
    from tests.core.library.test_card_validity_flags import CONTRASTS, LEVELS, _write
    conditions = {'a': 'Control', 'b': 'Control', 'c': 'Treated', 'd': 'Treated'}
    folder, kind = 'result/contrast', 'metric=compartment_strength'
    levels, contrasts = [], []
    for reading, treated in (('primary', 20), ('e1_grouping:own', own)):
        for condition, value in (('Control', 10), ('Treated', treated)):
            levels.append(dict(measure='compartment_strength', reading=reading, row_kind=kind, quantity='value',
                               condition=condition, n=2, value=value, units_ok=2, units_total=2))
        flags = 'reading_direction_differs:e1_grouping:own' if reading == 'primary' and own < 10 else ''
        contrasts.append(dict(measure='compartment_strength', reading=reading, row_kind=kind, quantity='value',
                              reference='Control', condition='Treated', design='replicated', effect=treated - 10,
                              effect_kind='difference', test='none', unit='replicates', n_ref=2, n_cond=2, flags=flags))
    _write(tmp_path / folder / 'compartment_strength_summary_levels/levels.tsv', LEVELS, levels)
    _write(tmp_path / folder / 'compartment_strength_summary_contrasts/contrasts.tsv', CONTRASTS, contrasts)
    # the summary tables are among the run's delivered tables (api.summary_delivers)
    delivers = [dict(measure='compartment_strength', table=f'summary/{k}.tsv', quantity=k,
                     path=f'{folder}/compartment_strength_summary_{k}/{k}.tsv') for k in ('levels', 'contrasts')]
    query = {'name': 'contrast', 'measures': [{'measure': 'compartment_strength', 'primary': True}]}
    axis = {'measure': 'compartment_strength', 'axis': 'e1_grouping', 'kind': 'school', 'question_names': True,
            'primary': 'shared', 'chosen_by': 'default', 'params': ['saddle_groupings'],
            'companions': [{'name': 'own', 'cost': 'moderate', 'computed': True, 'computed_by': 'default'}]}
    receipt = dict(run_id='run-1', dataset='toy', query=query, delivery_folder=folder, delivers=delivers, steps=[], expanded=[],
                   checks=[], outputs=[], how={'params': [{'name': 'reference_condition', 'value': 'Control'}], 'readings': [axis]})
    return cards.cards(receipt, query, conditions, tmp_path)['measures']['compartment_strength']


def line_of(text, prefix):
    return next(line for line in (text if isinstance(text, list) else text.splitlines()) if line.startswith(prefix))


def test_a_card_whose_two_readings_move_opposite_ways_says_the_direction_changes_under_the_other_reading(tmp_path):
    card = strength_card(tmp_path, own=5)
    said = line_of(card, 'Rests on: ')
    assert said.startswith('Rests on: e1 grouping = ') and 'the question did not name the school' in said
    assert 'direction changes' in said and 'Treated' in said


def test_a_card_whose_readings_agree_says_no_disagreement(tmp_path):
    said = line_of(strength_card(tmp_path, own=15), 'Rests on: ')
    assert 'own' in said and 'direction changes' not in said
