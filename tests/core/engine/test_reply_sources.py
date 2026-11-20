"""What the first screen says about the positions a run measured (core-set B, R4/R5 11-19): where they come from (a call
in this run, a call reused from an earlier run, a registered set), what a parameter left out before measuring, and only
the limits whose condition the run meets."""
import csv
import importlib.util
import re
from statistics import mean

import pytest

from hicagent.delivery_summary import run_readme

from tests.helpers.library import SET  # the library tree: core + lab + the test set


def load_cards():
    spec = importlib.util.spec_from_file_location('cards_reply_sources', SET / 'tools' / 'cards.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cards = load_cards()


@pytest.mark.parametrize('measure', ['compartment_strength', 'loop_strength'])
def test_delivery_headline_and_readme_point_to_the_tables_behind_the_numbers(tmp_path, measure):
    readings = cards._render().registry()[measure]['readings']
    primary, secondary = readings['primary'], readings['secondary']
    specs = [primary, *(secondary if isinstance(secondary, list) else [secondary])]
    conditions = {'a': 'Control', 'b': 'Control', 'c': 'Treated', 'd': 'Treated'}
    folder = 'result/contrast'
    tables = {}
    for i, spec in enumerate(specs):
        tables.setdefault(spec['table'], []).extend(
            dict(sample=sample, condition=condition, **spec['where'], value=10 * i + j)
            for j, (sample, condition) in enumerate(conditions.items(), start=1)
        )
    delivers = []
    for table, rows in tables.items():
        path = tmp_path / folder / table
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('w', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]), delimiter='\t')
            writer.writeheader()
            writer.writerows(rows)
        delivers.append(dict(measure=measure, table=table, path=f'{folder}/{table}', quantity=table))
    query = {'name': 'contrast', 'measures': [{'measure': measure, 'primary': True}]}
    receipt = dict(run_id='run-1', dataset='toy', query=query, delivery_folder=folder, delivers=delivers,
                   steps=[], expanded=[], checks=[], outputs=[],
                   how={'params': [{'name': 'reference_condition', 'value': 'Control'}]})
    rendered = cards.cards(receipt, query, conditions, tmp_path)
    receipt['card_details'] = rendered
    readme = run_readme(receipt, tmp_path, None, query, cards.HERE.parent)
    opening = next(line for line in rendered['page'].splitlines() if f' ({measure}): ' in line)
    card_table = opening.rsplit('; table ', 1)[1]
    readme_table = next(line.partition(': ')[2] for line in readme.splitlines() if line.startswith('Main table: '))
    shown = tuple(float(number) for number in re.search(r'Treated ([\d.]+) \(control ([\d.]+)\)', opening).groups())
    for table in (card_table, readme_table):
        with (tmp_path / folder / table).open(newline='') as handle:
            rows = list(csv.DictReader(handle, delimiter='\t'))
        metric = next(spec['where']['metric'] for spec in specs if spec['table'] == table)
        assert shown == tuple(mean(float(row['value']) for row in rows
                                   if row['condition'] == condition and row['metric'] == metric)
                              for condition in ('Treated', 'Control'))
    for table in tables:
        assert table in rendered['measures'][measure]


def test_a_card_states_the_registered_calls_limit_only_when_the_registered_calls_were_taken():
    """R4: the card said each sample's loops are its registered loop calls while cooltools dots had called them."""
    render = cards._render()
    m = render.registry()['loop_count_per_sample']
    registered = [x['text'] for x in m['limits'] if (x.get('when') or {}).get('registered_sample_loops') == ['enabled']]
    assert registered
    limits = lambda value: set(cards._card_limits(m, {'registered_sample_loops': value, 'sample_loop_calls': ['enabled']},
                                                  {1}, [], None, render))
    assert not set(registered) & limits([])
    assert set(registered) <= limits(['enabled'])
    standing = {x['text'] for x in m['limits'] if not x.get('when')}
    assert standing <= limits([]) and standing <= limits(['enabled'])            # unconditioned limits stay on the card


def test_the_first_screen_says_what_a_parameter_left_out_and_where_the_positions_come_from():
    """R5: 127 fixed positions were measured as "120 candidates", and the call reused from R4 read as a new one."""
    kept = {'what': 'loops', 'before': 127, 'after': 120,
            'by': [{'rule': 'shorter than', 'parameter': 'min_distance', 'value': 100000, 'removed': 0},
                   {'rule': 'longer than', 'parameter': 'max_distance', 'value': 2000000, 'removed': 7}]}
    none = {'what': 'loops', 'before': 22, 'after': 22, 'by': [{'rule': 'longer than', 'parameter': 'max_distance',
                                                               'value': 2000000, 'removed': 0}]}
    receipt = {'run_id': 'run-2', 'steps': [{'id': 'measure', 'filtered': kept}, {'id': 'measure', 'filtered': kept},
                                            {'id': 'union', 'filtered': none}, {'id': 'calls'}],
               'position_sources': [{'step': 'calls', 'operator': 'call_loops', 'named': 'cooltools dots',
                                     'samples': ['untreated'], 'reused_from': ['run-1']},
                                    {'step': 'own', 'operator': 'call_loops', 'named': 'cooltools dots',
                                     'samples': ['treated'], 'reused_from': []},
                                    {'set': 'untreated_loops', 'type': 'loop_set', 'read_by': ['positions']}]}
    [left] = [line for line in cards._filter_lines(receipt) if line.startswith('- ')]   # one per step and outcome
    assert all(str(n) in left for n in (127, 7, 120, 2000000)) and 'min_distance' not in left
    sources = [line for line in cards._source_lines(receipt) if line.startswith('- ')]
    assert len(sources) == 3 and 'run-1' in sources[0] and 'run-' not in sources[1] and 'untreated_loops' in sources[2]
    assert cards._filter_lines({'steps': [{'id': 'union', 'filtered': none}]}) == []
    assert cards._source_lines({'steps': []}) == []


def test_a_call_made_in_one_run_and_reused_in_the_next_is_recorded_with_the_run_it_came_from(project):
    ws, flow, _, _ = project
    first = ws.run(flow=str(flow))
    again = ws.run(flow=str(flow))
    assert first['status'] == again['status'] == 'completed', (first.get('errors'), again.get('errors'))
    rows = lambda run: {r['step']: r for r in ws.store.read_receipt(run['run_id'])['position_sources'] if 'step' in r}
    made, reused = rows(first)['boundaries'], rows(again)['boundaries']
    assert made['operator'] == reused['operator'] == 'call_boundaries' and made['samples'] == reused['samples']
    assert made['reused_from'] == [] and reused['reused_from'] == [first['run_id']]


def test_a_verdict_line_gives_the_replicate_pairs_own_values_beside_their_spread():
    """N4 (11-19): "replicate-pair range 0.00113" alone was read as "the replicates are almost identical"; they differed
    by 0.0599 and 0.061 and 0.00113 is the spread between those two pair values (contrast.tsv noise)."""
    row = {'margin': '-0.0417', 'noise': '0.00113', 'within_reference_min': '0.0599', 'within_reference_max': '0.0599',
           'within_condition_min': '0.0610', 'within_condition_max': '0.0610', 'verdict': 'within_replicate_variation'}
    text = cards._margin_text(row)
    assert all(value in text for value in ('-0.0417', '0.0599', '0.061', '0.00113'))
    assert cards._margin_text(dict(row, margin='')) == ''


def test_index_keeps_the_answering_cards_verdict_when_the_doubt_above_takes_the_room():
    """B21 (asset test W1, 11-20): three long labels in doubt above the index left no room, and the one card that answers
    the request lost its verdict (`- name:…`) while the optional cards kept their names."""
    direct = ('compartment_domain_contact_change', 'not judged', 'a reading of the contact change by class')
    optional = [(f'optional_measure_{k} (optional)', 'not judged', 'reading') for k in range(4)]
    listed = [direct, *optional]
    for reserve in (1500, 1650, 1700, 1800, 5000):
        index = cards._index(listed, 'result/x/cards.md', 13715, reserve=reserve)
        lines = [x for x in index if x.startswith('- ')]
        assert lines[0].startswith('- compartment_domain_contact_change: not judged')   # the verdict, whole
        if reserve >= 1650:   # no room for the reading: the line ends with the verdict
            assert lines[0] == '- compartment_domain_contact_change: not judged'
            assert index[-2].startswith('… and ')   # the optional names that did not fit collapse into a count
        if reserve <= 1700:   # the doubt leaves some room: the whole index fits in the first 2,000
            assert len('\n'.join(index)) + reserve <= cards.INDEX_LIMIT
    # with room to spare, every card keeps a line and the answering card its reading
    index = cards._index(listed, 'result/x/cards.md', 13715)
    assert len([x for x in index if x.startswith('- ')]) == 5 and ' | a reading' in index[1]
    # a verdict longer than the room is cut inside, its first word stays
    long = [('answering', 'moves strongly toward the active compartment ' * 40, ''), *optional]
    line = cards._index(long, 'result/x/cards.md', 13715, reserve=1500)[1]
    assert line.startswith('- answering: moves') and line.endswith('…')
