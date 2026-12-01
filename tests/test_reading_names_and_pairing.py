"""The reason an empty cell is empty (a declared why_empty column) does not name a row; a fork read on some rows of its
base (`where` on the fork only) is paired with those rows by name."""
from hicrun import result as rs


def test_a_why_empty_reason_does_not_name_the_row():
    rows = [{'sample': s, 'condition': c, 'contact': k, 'oe': v,
             'oe_why_empty': '', 'oe_pooled_why_empty': 'trans: the pooled expected is a cis distance expected'
             if k == 'trans' else ''}
            for (s, c), v0 in ((('a1', 'A'), 1.0), (('a2', 'A'), 2.0), (('b1', 'B'), 3.0))
            for k, v in (('cis', v0), ('trans', v0 / 4))]
    record = {'name': 'm', 'summary': {'table': 't', 'columns': ['oe']},
              'readings': {'main': {'column': 'oe', 'answers': 'o/e', 'why_empty': 'oe_why_empty'},
                           'beside': [{'column': 'oe_pooled', 'answers': 'pooled', 'why_empty': 'oe_pooled_why_empty'}]}}
    line = rs.reading_line(rs.readings(record, rows, [])[0])        # the declared reason columns (_why_columns)
    assert 'why_empty' not in line and '#1' not in line and 'a2' in line, line


def test_a_fork_on_some_rows_of_its_base_is_paired_with_those_rows():
    rows = [{'sample': s, 'class': c, 'oe': v, 'strength': (w if c.endswith(':across') else None)}
            for s, v0, w in (('wt', 2.0, 0.5), ('mut', 1.5, 0.6))
            for c, v in (('blk:across', v0), ('blk:left', v0 / 2), ('blk:core', v0 / 3))]
    record = {'name': 'm', 'summary': {'table': 't', 'columns': ['oe', 'strength']},
              'readings': {'main': {'column': 'oe', 'answers': 'o/e'},
                           'beside': [{'column': 'strength', 'where': {'class': '*:across'}, 'answers': 's',
                                       'differs_by': 'background'}]}}
    items = rs.readings(record, rows, [])
    assert items[1]['unpaired'] == 0
    assert 'hold more than one row' not in rs.reading_line(items[1])
