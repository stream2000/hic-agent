"""A fork whose base is a reading with `where:` (two readings of one column, rows apart): `of: {column:, where:}`
names it, the fork is set against those rows and not the main reading's, and where one side gives no spread the
action names the reading that does, not the fork itself. Synthetic rows only."""
import csv
from types import SimpleNamespace

import pytest

from hicrun import result as rs


def _record(beside):
    return {'name': 'm', 'per': 'sample', 'outputs': {'contrast': {'file': 'contrast.tsv', 'columns': {}}},
            'summary': {'table': 'summary', 'columns': []},
            'readings': {'change': True,
                         'main': {'column': 'change', 'table': 'contrast', 'where': {'reading': 'vs_flanks'},
                                  'answers': 'against the flanks'},
                         'beside': beside}}


CENTER = {'column': 'change', 'table': 'contrast', 'where': {'reading': 'center'}, 'answers': 'at the sites',
          'differs_by': 'background'}
WEIGHTED = {'column': 'change', 'table': 'contrast', 'where': {'reading': 'center_weighted'},
            'answers': 'at the sites, weighted by length', 'differs_by': 'weight of an interval',
            'of': {'column': 'change', 'where': {'reading': 'center'}}}


def _jobs(tmp_path, rows):
    head = ['set', 'condition', 'reading', 'change', 'change_block_low', 'change_block_high']
    path = tmp_path / 'contrast.tsv'
    with open(path, 'w', newline='') as h:
        w = csv.writer(h, delimiter='\t')
        w.writerow(head)
        w.writerows(rows)
    return [SimpleNamespace(label='s', error='', tables={'contrast': str(path)}, facts={})]


def test_of_names_a_reading_with_where_and_a_name_that_names_nothing_is_refused():
    rs.check_record(_record([CENTER, WEIGHTED]))
    with pytest.raises(rs.AssetError, match=r'beside\[1\]\.of'):
        rs.check_record(_record([CENTER, {**WEIGHTED, 'of': {'column': 'change', 'where': {'reading': 'nowhere'}}}]))
    spec = _record([CENTER, WEIGHTED])['readings']
    assert rs.fork_base(spec, spec['beside'][1]) is spec['beside'][0]
    assert rs.fork_base(spec, spec['beside'][0]) is spec['main']


def test_the_fork_is_set_against_its_base_rows_and_the_action_names_the_reading_with_an_interval(tmp_path):
    # vs_flanks and center are apart from 0 the same way; center_weighted has no interval and the other sign:
    # set against center (its base), and the reading that would settle it is center, the one with an interval
    rows = [('a', 'ko', 'vs_flanks', 0.3, 0.2, 0.4), ('a', 'ko', 'center', 0.003, 0.001, 0.004),
            ('a', 'ko', 'center_weighted', -0.004, '', '')]
    record = _record([CENTER, WEIGHTED])
    items = rs.readings(record, [], _jobs(tmp_path, rows))
    weighted = next(i for i in items if i['where'] == {'reading': 'center_weighted'})
    assert weighted['base_where'] == {'reading': 'center'} and weighted['unsettled'] and weighted['unknown'] == ['fork']
    problem = next(p for p in rs.flipped_problems(record, items) if 'center_weighted' in p['object'])
    assert 'The reading change rows reading=center' in problem['text']
    assert 'gives no spread for change rows reading=center_weighted' in problem['text']
    assert problem['action'].startswith('a reading with an interval (change rows reading=center) ')
    assert 'center_weighted' not in problem['action'].split(' or a call')[0]
