"""F1 items 6 and 7 on cards. Item 7: the skipped-chromosome note of a step (a chromosome with no balanceable bin, left out with a
data note) goes on every card whose numbers come from that step, downstream steps included, next to the number lines:
`(chr16, chr30–32 skipped: no balanceable bins)`. Item 6: a card says a step by its measure, never by its internal path."""
import re

from hicagent.library import module_at
from tests.helpers.library_tree import REPO

cards = module_at(REPO / 'sets/core/tools/cards.py')
MEASURE, OTHER = 'trans_fraction', 'reference_pc1'
STEP_ID = re.compile(r'\b(?:reference_track|pooled|steps)\.[\w.]*\w')


def receipt_of(tmp_path, steps, owners, unavailable=()):
    table = 'toy/table.tsv'
    (tmp_path / table).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / table).write_text('sample\tcondition\tvalue\nC1\tControl\t1\n')
    query = dict(name='synthetic', measures=[dict(measure=MEASURE)])
    return query, dict(delivers=[dict(measure=MEASURE, table=table, path=table)], run_id='synthetic', delivery_folder='result/synthetic',
                       query=query, steps=steps, step_owners=owners, unavailable=list(unavailable),
                       how={'params': [], 'samples': {'matrices': ['C1']}})


SKIP = {'chroms': ['chr16', 'chr30', 'chr31', 'chr32'], 'why': 'no balanceable bins'}


def test_the_note_of_step_one_is_on_the_card_of_the_measure_read_through_step_two(tmp_path):
    steps = [dict(id='pooled.balance', operator='rebalance_matrix', status='completed', skipped_chroms=SKIP),
             dict(id='pooled.track', operator='eigs_cis', status='completed')]
    query, receipt = receipt_of(tmp_path, steps, {'pooled.balance': [MEASURE], 'pooled.track': [MEASURE]})
    page = cards.cards(receipt, query, {'C1': 'Control'}, tmp_path)
    assert '(chr16, chr30–32 skipped: no balanceable bins)' in page['measures'][MEASURE]
    assert '(chr16, chr30–32 skipped: no balanceable bins)' in page['page']          # the first screen too


def test_a_card_of_a_measure_that_does_not_read_the_step_carries_no_note(tmp_path):
    steps = [dict(id='pooled.balance', operator='rebalance_matrix', status='completed', skipped_chroms=SKIP)]
    query, receipt = receipt_of(tmp_path, steps, {'pooled.balance': [OTHER]})
    assert 'skipped:' not in cards.cards(receipt, query, {'C1': 'Control'}, tmp_path)['measures'][MEASURE]


def test_chromosome_runs_are_said_as_ranges_only_from_three(tmp_path):
    assert cards._compact(['chr16', 'chr30', 'chr31', 'chr32']) == 'chr16, chr30–32'
    assert cards._compact(['chr30', 'chr31']) == 'chr30, chr31' and cards._compact(['chrM', 'chrY']) == 'chrM, chrY'


def test_a_card_page_says_a_step_that_the_data_could_not_give_by_its_measure_not_its_path(tmp_path):
    steps = [dict(id='reference_track.pooled.balance', operator='rebalance_matrix', status='unavailable',
                  skipped_chroms=SKIP)]
    gone = [dict(step='reference_track.pooled.balance', reason='pooled_reference cannot be balanced: every bin of chr16 was filtered out')]
    query, receipt = receipt_of(tmp_path, steps, {'reference_track.pooled.balance': [MEASURE]}, gone)
    page = cards.cards(receipt, query, {'C1': 'Control'}, tmp_path)
    assert 'reference_track.pooled.balance' not in page['page'] and f'- {MEASURE}: pooled_reference cannot be balanced' in page['page']
    assert not STEP_ID.search(page['page']) and not STEP_ID.search(page['measures'][MEASURE])
