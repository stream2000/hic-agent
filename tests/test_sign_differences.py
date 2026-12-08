"""How two signed readings are set side by side (result.sign_differences), the one rule the runtime keeps: rows pair
on their keys, bin by bin at positions, and rows a key does not tell apart are not paired; each value is set against its
own neutral point (0 for a change, the declared `neutral` otherwise, 1 for a ratio); a missing value or one exactly at
its neutral point is not counted; a reading with no sign (a level, no `change` and no `neutral`) is not paired. The
result is a fact on the beside row (opposite sign to <main>, in k of N rows with sign_differs.tsv), never a judgement.
A contrast over two batches reads its within-stratum row. Synthetic rows only."""
from hicrun import result as rs


def _record(main, beside=(), change=True):
    return {'name': 'm', 'per': 'sample', 'outputs': {'summary': {'file': 'summary.tsv', 'columns': {}}},
            'summary': {'table': 'summary', 'columns': []},
            'readings': {'change': change, 'main': {'answers': 'main', **main},
                         'beside': [{'answers': 'other', 'differs_by': 'the choice', **b} for b in beside]}}


def test_rows_at_positions_pair_bin_by_bin_and_rows_the_key_cannot_tell_apart_are_not_paired():
    # insulation_track: without start in the key every bin of a chromosome paired with its first bin
    bins = [{'chrom': 'chr1', 'start': s, 'end': s + 10, 'v': v, 'alt': v + 0.01} for s, v in ((0, 0.5), (10, -0.5), (20, 0.4))]
    record = _record({'column': 'v'}, [{'column': 'alt'}])
    item = rs.readings(record, bins, [])[1]
    assert (item['paired'], item['opposite']) == (3, []) and not rs.reading_value(item)[1]
    flipped = [dict(b, alt=-b['alt']) if b['start'] == 10 else b for b in bins]
    item = rs.readings(record, flipped, [])[1]
    assert item['paired'] == 3 and [dict(k)['start'] for k, *_ in item['opposite']] == ['10']
    assert rs.reading_value(item)[1] == 'opposite sign to v in 1 of 3 rows: chr1:10-20 (sign_differs.tsv)'
    # rows with no position the key does not tell apart: none is paired, so no fact
    same = [{'chrom': 'chr1', 'v': 0.5, 'alt': -0.5}, {'chrom': 'chr1', 'v': -0.5, 'alt': 0.5}]
    item = rs.readings(record, same, [])[1]
    assert (item['paired'], item['opposite']) == (0, []) and not rs.reading_value(item)[1]


def test_each_reading_is_set_against_its_own_neutral_point():
    # a ratio (neutral 1) beside a change (0): 1.2 and +0.26 agree, 0.8 and +0.1 do not
    record = _record({'column': 'log2'}, [{'column': 'oe', 'neutral': 1}])
    rows = [{'sample': 'a', 'log2': 0.26, 'oe': 1.2}, {'sample': 'b', 'log2': 0.1, 'oe': 0.8}]
    item = rs.readings(record, rows, [])[1]
    assert item['paired'] == 2 and [dict(k)['sample'] for k, *_ in item['opposite']] == ['b']
    assert rs.reading_value(item)[1].startswith('opposite sign to log2 in 1 of 2 rows: b')


def test_a_missing_value_or_one_at_its_neutral_point_is_not_counted():
    record = _record({'column': 'v'}, [{'column': 'alt'}])
    rows = [{'sample': 'a', 'v': 0.3, 'alt': -0.2}, {'sample': 'b', 'v': 0.3, 'alt': ''},
            {'sample': 'c', 'v': 0, 'alt': -0.2}, {'sample': 'd', 'v': 0.3, 'alt': 0.0}]
    item = rs.readings(record, rows, [])[1]
    assert item['paired'] == 1 and len(item['opposite']) == 1
    assert rs.reading_value(item)[1] == 'opposite sign to v'          # one row set side by side: no count


def test_a_reading_with_no_sign_is_not_paired():
    # a level on its own scale (no change: true, no neutral:): its sign is no direction, so nothing is set against
    record = _record({'column': 'v'}, [{'column': 'alt'}], change=False)
    rows = [{'sample': 'a', 'v': 0.3, 'alt': -0.2}, {'sample': 'b', 'v': -0.3, 'alt': 0.2}]
    item = rs.readings(record, rows, [])[1]
    assert (item['paired'], item['opposite']) == (0, []) and not rs.reading_value(item)[1]
    # one side declares its neutral point, the other not: still not paired
    half = _record({'column': 'v', 'neutral': 0}, [{'column': 'alt'}], change=False)
    assert rs.readings(half, rows, [])[1]['paired'] == 0


def test_a_beside_reading_with_no_differs_by_is_not_set_against_the_main_one():
    record = _record({'column': 'v'})
    record['readings']['beside'] = [{'column': 'alt', 'answers': 'something else'}]
    rows = [{'sample': 'a', 'v': 0.3, 'alt': -0.2}]
    item = rs.readings(record, rows, [])[1]
    assert item['base'] is None and (item['paired'], item['opposite']) == (0, [])


TWO_BATCHES = [
    {'contrast': '5 vs 0', 'scope': 'all strata', 'test': 'van Elteren stratified rank-sum', 'effect': '',
     'design': 'strata', 'primary': 'False', 'note': '2 vs 2: n <= 2 on a side has no p-value; use describe_small'},
    {'contrast': '5 vs 0', 'scope': 'stratum 2015-06-09', 'test': 'no test (n <= 2 on a side)', 'effect': '-0.181929',
     'design': 'stratum', 'primary': 'False'},
    {'contrast': '5 vs 0', 'scope': 'within batch (2 strata)', 'test': 'no test (2 batch strata; n <= 2)',
     'n_reference': '2', 'n_condition': '2', 'effect': '-0.375149', 'design': 'within_stratum', 'primary': 'False',
     'stratum_effects': '{"2015-06-09": -0.181929, "2015-10-09": -0.568368}', 'n_strata': '2', 'n_same_sign': '2'}]


def test_a_contrast_over_two_batches_reads_its_within_stratum_row():
    (r,) = rs.result_rows(TWO_BATCHES)
    text = rs.test_row_text(r)
    assert text.startswith('5 vs 0: no test (2 batch strata; n <= 2); n 2/2, effect -0.375')
    assert 'per stratum 2015-06-09 -0.182, 2015-10-09 -0.568; 2 of 2 share the sign of the mean' in text
    # a primary row is read as before
    primary = [dict(TWO_BATCHES[0], primary='True', effect='0.3'), *TWO_BATCHES[1:]]
    assert rs.result_rows(primary)[0]['scope'] == 'all strata'
    assert rs.primary_rows(TWO_BATCHES)[0]['scope'] == 'all strata'
