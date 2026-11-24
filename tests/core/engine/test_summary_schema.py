"""A measure's `summary:` is where its numbers are: one list of row specs {table, where, value, by} (measure_schema.summary_problems,
DESIGN-IMPL §2.2), checked by `row_spec_problems`; a reading option has no `rows` of its own and a measure no `card_value` (S3-20). The library refuses a
summary that names a table the measure does not deliver, a column it does not declare, a reading it does not have, or two lists
for one reading; synthetic measures only. Outcomes only (which field is refused), never wording."""
from copy import deepcopy

from hicagent.measure_schema import row_spec_problems, summary_problems

DELIVERS = [{'table': 'saddle/strength.tsv', 'columns': ['sample', 'condition', 'metric', 'value']},
            {'table': 'saddle/region_strength.tsv', 'columns': ['sample', 'condition', 'region', 'metric', 'value']},
            {'table': 'saddle_own_e1/strength.tsv', 'columns': ['sample', 'condition', 'metric', 'value']},
            {'table': 'positions.tsv', 'columns': ['chrom', 'start', 'condition', 'score']},
            {'table': 'tests.tsv', 'columns': ['condition', 'p_two_sided', 'q_bh', 'p_floor', 'log2_fold']},
            {'table': 'open.tsv'}]
SOURCE = {'library': 'a choice of the library'}
PRIMARY = {'table': 'saddle/strength.tsv', 'where': {'metric': 'compartment_strength', 'sample': {'not': ''}},
           'value': 'value', 'by': ['condition']}
OWN = {'reading': 'e1_grouping:own', 'table': 'saddle_own_e1/strength.tsv', 'where': {'metric': 'compartment_strength_own_e1'},
       'value': 'value', 'by': ['condition']}


def tables():
    return {item['table']: set(item.get('columns') or []) for item in DELIVERS}


def measure(**summary):
    """A measure with one reading axis (shared: default, sets nothing; own: beside) and a summary with the primary row."""
    options = [{'name': 'shared', 'says': 'the pooled control E1', 'sets': {}, 'source': SOURCE, 'cost': 'none', 'default': True},
               {'name': 'own', 'says': "each sample's own E1", 'sets': {'saddle_groupings': 'own'}, 'source': SOURCE,
                'cost': 'moderate', 'computed': 'beside'}]
    return {'delivers': deepcopy(DELIVERS), 'switches': ['saddle_groupings'],
            'readings': {'e1_grouping': {'kind': 'school', 'says': 'whose E1 groups the bins', 'options': options}},
            'summary': {'rows': [dict(PRIMARY), dict(OWN), {**dict(PRIMARY, table='saddle/region_strength.tsv'),
                                                            'by': ['region', 'condition']}], **summary}}


def problems(m):
    return summary_problems('measures/m', m)


def refused(m, field):
    return any(field in p for p in problems(m))


def test_a_well_formed_summary_has_no_problem_and_a_measure_without_one_has_none():
    assert problems(measure()) == []
    assert problems({'delivers': []}) == []


def test_every_optional_block_is_accepted_when_well_formed():
    m = measure(positions={'table': 'positions.tsv', 'value': 'score', 'by': ['condition']}, effect='log2_ratio',
                test={'pin': 'rank_sum_positions', 'source': {'library': 'the default'}},
                headline={'extremes': ['max', 'min']})
    m['summary']['from'] = {'table': 'tests.tsv', 'columns': {'p': 'p_two_sided', 'q': 'q_bh', 'p_floor': 'p_floor',
                                                              'effect': 'log2_fold'}, 'unit': 'random draws', 'test': 'permutation'}
    assert problems(m) == []
    assert problems(measure(headline={'order': 'levels'}, test={'pin': 'rank_sum_samples'})) == []


def test_a_summary_is_a_map_with_known_fields_and_a_list_of_rows():
    assert refused({**measure(), 'summary': ['rows']}, 'a map')
    assert refused(measure(extra=1), 'unknown fields')
    m = measure()
    m['summary']['rows'] = []
    assert refused(m, 'summary.rows')
    m['summary'].pop('rows')
    assert refused(m, 'summary.rows')


def test_a_row_spec_names_a_delivered_table_and_declared_columns():
    m = measure()
    m['summary']['rows'][0]['table'] = 'elsewhere.tsv'
    assert refused(m, 'rows[0]') and refused(m, 'not declared in this measure')
    m = measure()
    m['summary']['rows'][0]['value'] = 'nothing'
    assert refused(m, 'columns')
    m = measure()
    m['summary']['rows'][0]['by'] = ['condition', 'nope']
    assert refused(m, "['nope']")
    m = measure()
    m['summary']['rows'][0]['where'] = {'nope': 1}
    assert refused(m, "['nope']")
    m = measure()
    m['summary']['rows'][0]['by'] = 'condition'
    assert refused(m, 'by lists grouping columns')
    m = measure()
    del m['summary']['rows'][0]['value']
    assert refused(m, 'rows[0]')
    m = measure()
    m['summary']['rows'][0]['value'] = {'count': 'rows'}
    assert refused(m, 'value is the name of a column')


def test_a_table_that_declares_no_columns_is_not_column_checked():
    m = measure()
    m['summary']['rows'].append({'table': 'open.tsv', 'value': 'anything', 'by': ['whatever'], 'where': {'k': 1}})
    assert problems(m) == []


def test_the_analysis_column_of_a_shared_table_is_always_allowed_in_where():
    m = measure()
    m['summary']['rows'][0]['where'] = {'analysis': 'a'}
    assert problems(m) == []


def test_the_summary_blocks_are_checked_on_their_own_terms():
    assert refused(measure(effect='ratio'), 'effect')
    assert refused(measure(test={'pin': 'extreme_ruler'}), 'test')
    assert refused(measure(test={'pin': 'rank_sum_positions'}), 'needs `positions:`')
    assert refused(measure(positions={'table': 'nowhere.tsv', 'value': 'score'}), 'positions')
    assert refused(measure(positions={'table': 'positions.tsv', 'value': 'nope'}), 'positions')
    assert refused(measure(headline={'order': 'levels', 'extremes': ['max']}), 'headline')
    assert refused(measure(headline={'extremes': ['middle']}), 'headline')
    assert refused(measure(test={'pin': 'sign_flip', 'source': {'tool': 'x'}}), 'version')
    for bad in ({'table': 'tests.tsv', 'columns': {'q': 'q_bh'}},                 # no p
                {'table': 'tests.tsv', 'columns': {'p': 'p_two_sided', 'z': 'q_bh'}},   # unknown role
                {'table': 'nowhere.tsv', 'columns': {'p': 'p'}},                  # table not delivered
                {'table': 'tests.tsv', 'columns': {'p': 'no_such_column'}},       # column not declared
                {'table': 'tests.tsv', 'columns': {'p': 'p_two_sided'}, 'unit': 3},      # the words are text
                {'table': 'tests.tsv', 'columns': {'p': 'p_two_sided'}, 'how': 'x'}):    # no other key
        m = measure()
        m['summary']['from'] = bad
        assert refused(m, 'summary.from'), bad


def test_a_table_of_sample_pairs_declares_its_direction_and_orientation_and_the_verdict_agrees():
    assert problems(measure(direction='similarity', orientation='reference_to_condition')) == []
    assert refused(measure(direction='closer'), 'direction')
    assert refused(measure(orientation='both'), 'orientation')
    m = measure(direction='similarity', orientation='condition_to_reference')
    m['verdict'] = {'by': 'pair_contrast', 'direction': 'similarity', 'orientation': 'reference_to_condition'}
    assert refused(m, 'differs from the verdict')                      # one reading of the table, not two
    m['verdict']['orientation'] = 'condition_to_reference'
    assert problems(m) == []


def test_a_row_is_graded_by_a_named_verdict_or_by_none_and_nothing_else():
    for contrast in ('compartment_strength', False):
        m = measure()
        m['summary']['rows'][0]['contrast'] = contrast
        assert problems(m) == [], contrast
    for bad in (True, 3, ['a']):
        m = measure()
        m['summary']['rows'][0]['contrast'] = bad
        assert refused(m, 'contrast'), bad


def test_a_row_names_a_declared_reading_once():
    m = measure()
    m['summary']['rows'][1]['reading'] = 'e1_grouping:missing'
    assert refused(m, "no <axis>:<option>")
    m = measure()
    m['summary']['rows'].append(dict(OWN))
    assert refused(m, 'already has a row')


def test_an_option_the_summary_has_to_carry_has_a_row_tagged_with_it():
    m = measure()
    m['summary']['rows'].pop(1)
    assert refused(m, "reading 'e1_grouping:own' is computed beside")
    m = measure()
    m['summary']['rows'].pop(1)
    m['readings']['e1_grouping']['options'][1].update(computed='listed', sets={'saddle_groupings': 'own'})
    assert problems(m) == []                  # an option that sets a parameter and is only listed needs none


def test_a_row_spec_names_a_delivered_table():
    t = tables()
    assert row_spec_problems('r', dict(PRIMARY), t, fields=None) == []
    assert row_spec_problems('r', dict(PRIMARY, table='nowhere.tsv'), t)


def test_a_row_may_count_the_rows_of_a_column_be_beside_a_quantity_or_be_optional():
    m = measure()
    m['summary']['rows'] += [{'table': 'positions.tsv', 'count': 'chrom', 'by': ['condition']},
                             {'table': 'positions.tsv', 'value': 'score', 'beside': True, 'optional': True}]
    assert problems(m) == []
    m['summary']['rows'][-2] = {'table': 'positions.tsv', 'count': 'nope', 'by': ['condition']}
    assert refused(m, 'columns')
    m['summary']['rows'][-2] = {'table': 'positions.tsv', 'count': 'chrom', 'value': 'score'}
    assert refused(m, 'not both')
    m['summary']['rows'][-2] = {'table': 'positions.tsv', 'count': 3}
    assert refused(m, 'name of a column')
    m['summary']['rows'][-2] = {'table': 'positions.tsv', 'value': 'score', 'beside': 'yes'}
    assert refused(m, 'beside')


def test_an_unpaired_row_is_checked_against_the_pair_columns_it_maps_from_not_the_names_it_makes():
    pairs = {'sample_pair_difference/pairs.tsv': {'window_bp', 'sample_a', 'condition_a', 'sample_b', 'condition_b', 'value_a', 'value_b'}}
    unpair = {'sample': ['sample_a', 'sample_b'], 'condition': ['condition_a', 'condition_b'], 'value': ['value_a', 'value_b']}
    row = {'table': 'sample_pair_difference/pairs.tsv', 'where': {'analysis': 'boundary_count'}, 'value': 'value',
           'by': ['window_bp', 'condition'], 'unpair': unpair}
    assert row_spec_problems('r', row, pairs, fields={'table', 'where', 'value', 'by', 'unpair'}) == []
    bad = dict(row, unpair={**unpair, 'value': ['value_a', 'value_z']})
    assert any('value_z' in p for p in row_spec_problems('r', bad, pairs, fields={'table', 'where', 'value', 'by', 'unpair'}))
