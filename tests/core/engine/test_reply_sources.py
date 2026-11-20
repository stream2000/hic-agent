"""What the first screen says about the positions a run measured (core-set B, R4/R5 11-19): where they come from (a call
in this run, a call reused from an earlier run, a registered set), what a parameter left out before measuring, and only
the limits whose condition the run meets."""
import importlib.util

from tests.helpers.library import SET  # the library tree: core + lab + the test set


def load_cards():
    spec = importlib.util.spec_from_file_location('cards_reply_sources', SET / 'tools' / 'cards.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cards = load_cards()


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
