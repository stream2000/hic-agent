"""What the first screen says about the positions a run measured (core-set B, R4/R5 11-19): where they come from (a call
in this run, a call reused from an earlier run, a registered set), what a parameter left out before measuring, and only
the limits whose condition the run meets."""
import importlib.util

from hicagent.delivery_summary import depth_lines

from tests.helpers.engine import render_module
from tests.helpers.library import SET


def load_cards():
    spec = importlib.util.spec_from_file_location('cards_reply_sources', SET / 'tools' / 'cards.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cards = load_cards()


def test_readme_uses_completed_draws_and_depth_reads_when_the_generic_switch_is_empty():
    receipt = {
        'sample_contacts': {'a': 100, 'b': 900},
        'how': {'params': [{'name': 'depth_seeds', 'value': []}]},
        'depth_switches': ['depth_seeds'],
        'depth_reads': {'compartment_strength': {'branch': 'depth', 'reason': 'automatic depth match'}},
        'depth_plan': {'compartment_depth_seeds': {'seeds': [0, 1, 2], 'why': 'automatic depth match'}},
        'steps': [
            {'operator': 'downsample_matrix', 'status': status, 'params': {'seed': seed}}
            for seed, status in [(0, 'completed'), (1, 'unavailable'), (2, 'completed')]
        ],
    }
    text = '\n'.join(depth_lines(receipt, None))
    assert 'seeds [0, 2]' in text and 'compartment_strength' in text
    assert 'off)' not in text and 'seeds [0, 1, 2]' not in text


def test_the_saddle_limit_points_to_the_callable_cis_distance_band_option():
    out = render_module().compose({'name': 'test-saddle-bands', 'question': 'What does the saddle measure?',
                          'measures': ['compartment_strength', 'compartment_contact_classes']})
    query = out['query']
    assert 'distance_bands' in query['parameters']
    limits = [line for line in query['limits'] if 'strength ratio uses' in line]
    assert any('distance_bands' in line and 'compartment_contact_classes' in line and '-1' in line for line in limits)


def test_a_card_states_the_registered_calls_limit_only_when_the_registered_calls_were_taken():
    """R4: the card said each sample's loops are its registered loop calls while cooltools dots had called them."""
    render = cards._catalog()
    m = render.registry()['loop_count_per_sample']
    registered = [x['text'] for x in m['limits'] if (x.get('when') or {}).get('registered_sample_loops') == ['enabled']]
    assert registered
    limits = lambda value: set(cards._card_limits(m, {'registered_sample_loops': value, 'sample_loop_calls': ['enabled']},
                                                  {1}, [], None, render))
    assert not set(registered) & limits([])
    assert set(registered) <= limits(['enabled'])
    standing = {x['text'] for x in m['limits'] if not x.get('when')}
    assert standing <= limits([]) and standing <= limits(['enabled'])            # unconditioned limits stay on the card


def test_a_compartment_card_names_the_orientation_track_the_run_took():
    """A3 pig run: the card of an E1 oriented by gene density still said no other track than GC could orient it."""
    render = cards._catalog()
    for name in ('compartment_sign', 'reference_pc1', 'compartment_strength', 'expression_by_compartment'):
        m = render.registry()[name]
        limits = lambda track: ' '.join(cards._card_limits(m, {'orientation_track': track}, {1}, [], None, render))
        assert 'oriented by the gene density' in limits('gene_density') and 'oriented by the gene density' not in limits('gc')
    m = render.registry()['compartment_sign']
    gc_only = lambda track: 'cannot be set by GC' in ' '.join(cards._card_limits(m, {'orientation_track': track}, {1}, [], None, render))
    assert gc_only('gc') and not gc_only('gene_density')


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


def test_the_card_surfaces_failed_half_jobs_even_when_one_job_in_the_step_succeeds():
    reason = ('Split-half ruler not available: halves did not converge at 5 kb '
              '(C1~half1: 1,234,567 contacts per half, after 2,000 ICE iterations on the whole genome).')
    job = {'id': 'draw.split', 'operator': 'split_half', 'status': 'unavailable', 'unavailable': reason}
    lines = cards._split_half_ruler_notes([job, job, {'id': job['id'], 'operator': 'split_half', 'status': 'completed'}])
    assert len(lines) == 1 and '5 kb' in lines[0] and '1,234,567' in lines[0]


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


def test_card_for_a_skipped_measure_points_to_a_delivered_input(tmp_path):
    measure = 'loop_strength'
    folder = 'result/contrast'
    table = f'{folder}/upstream.tsv'
    (tmp_path / folder).mkdir(parents=True)
    (tmp_path / table).write_text('value\n1\n')
    query = {'name': 'contrast', 'measures': [{'measure': measure}]}
    receipt = dict(run_id='run-1', query=query, delivery_folder=folder, checks=[],
                   delivery_info={'files': {table: {'source': 'ran_query', 'source_object_id': 'met-upstream'}}},
                   skipped=[{'unavailable': [measure], 'item': 'strength', 'needs': 2, 'has': 1,
                             'fix': 'give a second group'}])
    rendered = cards.cards(receipt, query, {}, tmp_path)
    for page in (rendered['page'], rendered['measures'][measure]):
        assert any('describe(names=["script"])' in line and table in line for line in page.splitlines())


def test_the_enrichment_card_names_the_de_background_the_run_took():
    """Q07 (11-22): NIPBL-up read 1.55x on one run and 1.07x on another and nothing on the card said that one drew
    gene sets (the authors' null) and the other boundary sets."""
    render = cards._catalog()
    m = render.registry()['custard_boundary_class_annotation_enrichment']
    limits = lambda mode: ' '.join(cards._card_limits(m, {'de_background_mode': mode}, {1}, [], None, render))
    assert 'random gene sets' in limits('gene_subset') and 'random boundary sets' not in limits('gene_subset')
    assert 'random boundary sets' in limits('boundary_subset') and 'random gene sets' not in limits('boundary_subset')
    assert 'n_background_pool' in limits('gene_subset') and 'n_background_pool' in limits('boundary_subset')
