"""A reading may declare the value its own spread sets it apart from (`neutral`): an observed/expected ratio is no
enrichment at 1, not at 0. Its intervals, its direction against a fork and the 'apart from' count of its Result line
use that value; a reading that declares none is read against 0 as before."""
from hicrun import result as rs


def _items(rows, null=1, fork_null=1):  # null: the declared neutral value
    main = {'column': 'oe', 'answers': 'main', **({'neutral': null} if null is not None else {})}
    fork = {'column': 'alt', 'answers': 'other', 'differs_by': 'expected',
            **({'neutral': fork_null} if fork_null is not None else {})}
    record = {'name': 'm', 'summary': {'table': 'pairs', 'columns': list(rows[0])},
              'readings': {'main': main, 'beside': [fork]}}
    items = rs.readings(record, rows, [])
    return items, rs.flipped_problems(record, items)


def test_an_interval_is_read_against_the_declared_null():
    spec = {'column': 'oe', 'neutral': 1}
    above = {'oe': 1.5, 'oe_low': 1.2, 'oe_high': 1.8}
    holds = {'oe': 1.1, 'oe_low': 0.9, 'oe_high': 1.3}
    assert rs.separated(above, 'oe', spec) is True and rs.separated(holds, 'oe', spec) is False
    assert rs.spread_text(holds, 'oe', spec) == 'interval 0.9 to 1.3 holds 1'
    assert rs.separated(holds, 'oe') is True                    # no null declared: against 0, as before
    assert rs.direction(spec, 0.8, {}) < 0 < rs.direction(spec, 1.2, {})
    assert rs.direction({'column': 'oe'}, 0.8, {}) == 0.8


def test_the_result_line_counts_rows_apart_from_the_null():
    rows = [{'pair': p, 'oe': v, 'oe_low': lo, 'oe_high': hi, 'alt': v, 'alt_low': lo, 'alt_high': hi}
            for p, v, lo, hi in (('a', 1.5, 1.2, 1.8), ('b', 1.1, 0.9, 1.3), ('c', 0.7, 0.6, 0.8),
                                 ('d', 1.3, 1.1, 1.4), ('e', 1.0, 0.8, 1.2))]
    items, problems = _items(rows)
    line = rs.reading_line(items[0])
    assert '5 rows, 3 apart from 1, 2 not' in line and 'apart from 0' not in line
    assert 'holds 1' in rs.reading_line(_items(rows[:2])[0][0])         # rows listed one by one say it too
    assert not problems                                         # both readings agree on every row


def test_a_fork_apart_from_the_null_under_one_reading_only_is_said_with_that_null():
    rows = [{'pair': 'a', 'oe': 1.3, 'oe_low': 1.1, 'oe_high': 1.5, 'alt': 1.05, 'alt_low': 0.9, 'alt_high': 1.2}]
    _, problems = _items(rows)
    (p,) = problems
    assert p['kind'] == 'depends on choice'
    assert 'apart from 1' in p['text'] and 'holds 1' in p['text'] and 'apart from 0' not in p['text']
    flipped = [{'pair': 'a', 'oe': 1.3, 'oe_low': 1.1, 'oe_high': 1.5, 'alt': 0.8, 'alt_low': 0.7, 'alt_high': 0.9}]
    (q,) = _items(flipped)[1]
    assert 'opposite signs in 1 of 1 rows, both apart from 1' in q['text']


def test_a_fork_sentence_names_its_first_rows_and_counts_the_rest():
    rows = [{'pair': f'p{i:02d}', 'oe': 1.3, 'oe_low': 1.1, 'oe_high': 1.5, 'alt': 1.05, 'alt_low': 0.9,
             'alt_high': 1.2} for i in range(20)]
    (p,) = _items(rows)[1]
    assert 'under one of them only in 20 of 20 rows' in p['text'] and '+8 more' in p['text']
    assert 'pair=p11' in p['text'] and 'pair=p12' not in p['text']
