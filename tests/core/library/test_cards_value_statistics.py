"""A loop card says native .hic HiCCUPS supplied the calls only when it did."""

from hicagent.library import module_at
from tests.helpers.library_tree import REPO


def test_card_confirms_native_hiccups_only_when_it_supplied_calls(tmp_path):
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    name = 'loop_count_per_sample'
    table = 'loop_pair_retention/summary.tsv'
    (tmp_path / table).parent.mkdir()
    (tmp_path / table).write_text('sample\tcondition\tmetric\tvalue\nC1\tControl\tloop_count\t3\n')
    query = dict(name='synthetic', measures=[dict(measure=name)])
    receipt = dict(delivers=[dict(measure=name, table=table, path=table)], run_id='synthetic',
                   delivery_folder='result/synthetic', query=query,
                   how={'params': [{'name': 'hiccups_cooler_loops', 'value': [], 'from': 'data',
                                    'basis': 'Per-sample cooler HiCCUPS is off.'}]})
    note = 'Native .hic HiCCUPS supplied loop calls.'
    for status, inputs, supplied in [('completed', {'matrix': ['mat-1']}, False),
                                     ('unavailable', {'hic': ['hic-1']}, False),
                                     ('completed', {'hic': ['hic-1']}, True)]:
        receipt['steps'] = [dict(operator='hiccups_loops', status=status, inputs=inputs)]
        page = cards.cards(receipt, query, {'C1': 'Control'}, tmp_path)['page']
        assert 'Per-sample cooler HiCCUPS is off.' in page
        assert (note in page) is supplied
