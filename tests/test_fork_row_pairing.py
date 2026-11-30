"""How two readings are set against each other: rows at positions
pair bin by bin and rows a key does not tell apart are not paired; an empty cell on a row that cannot be read is
no value not found, and a level with no test and no interval has a sign that is no direction; a value counts as
found only where its declared evidence reaches its threshold; a block interval on the other side from the values
is no verdict; within-map is judged on the pairs of the order; a contrast over two batches reads its
within-stratum row; with no spread, the units' places against the reference range decide a fork; the run
log line lists the forks with evidence before the ones it cannot tell from noise. Synthetic rows only."""
import csv

import pytest

from hicrun import api, result as rs
from types import SimpleNamespace


def _record(main, beside=(), change=True, tables=('summary',), parameters=None):
    return {'name': 'm', 'per': 'sample', 'outputs': {t: {'file': f'{t}.tsv', 'columns': {}} for t in tables},
            'summary': {'table': 'summary', 'columns': []}, **({'parameters': parameters} if parameters else {}),
            'readings': {'change': change, 'main': {'answers': 'main', **main},
                         'beside': [{'answers': 'other', 'differs_by': 'the choice', **b} for b in beside]}}


# ------------------------------------------------------------------------------- pairing rows of two readings

def test_rows_at_positions_pair_bin_by_bin_and_rows_the_key_cannot_tell_apart_are_not_paired():
    # insulation_track: without start in the key every bin of a chromosome paired with its first bin
    bins = [{'chrom': 'chr1', 'start': s, 'end': s + 10, 'evaluable': 'True', 'v': v, 'alt': v + 0.01}
            for s, v in ((0, 0.5), (10, -0.5), (20, 0.4))]
    record = _record({'column': 'v'}, [{'column': 'alt'}])
    items = rs.readings(record, [dict(b, v_low=b['v'] - 0.1, v_high=b['v'] + 0.1, alt_low=b['alt'] - 0.1,
                                      alt_high=b['alt'] + 0.1) for b in bins], [])
    assert items[1]['of'] == 3 and items[1]['agree'] == 3 and not rs.flipped_problems(record, items)
    # rows with no position the key does not tell apart: no row is paired, no fork judged, the line says so
    same = [{'chrom': 'chr1', 'v': 0.5, 'v_low': 0.4, 'v_high': 0.6, 'alt': -0.5, 'alt_low': -0.6, 'alt_high': -0.4},
            {'chrom': 'chr1', 'v': -0.5, 'v_low': -0.6, 'v_high': -0.4, 'alt': 0.5, 'alt_low': 0.4, 'alt_high': 0.6}]
    items = rs.readings(record, same, [])
    assert items[1]['unpaired'] == 1 and not rs.flipped_problems(record, items)
    assert 'Not set against the main reading: 1 keys hold more than one row' in rs.reading_line(items[1])


def test_an_empty_cell_on_a_row_that_cannot_be_read_is_not_found_under_one_only():
    record = _record({'column': 'v'}, [{'column': 'alt'}], change=False)
    edge = [{'chrom': 'chr1', 'start': 0, 'end': 10, 'evaluable': 'False', 'v': '', 'alt': 0.2},
            {'chrom': 'chr1', 'start': 10, 'end': 20, 'evaluable': 'True', 'v': 0.3, 'alt': 0.2}]
    assert rs.readings(record, edge, [])[1]['presence'] == []
    readable = [dict(edge[0], evaluable='True'), edge[1]]       # an empty cell on a row read: found under one only
    assert len(rs.readings(record, readable, [])[1]['presence']) == 1


def test_a_level_with_no_test_and_no_interval_has_no_direction_to_set_against(tmp_path):
    # log2 insulation at two `where`s, one column: a sign relative to the chromosome's mean, not a direction
    record = _record({'column': 'v', 'where': {'depth': 'full'}}, [{'column': 'v', 'where': {'depth': 'equal'}}],
                     change=False)
    head = ['chrom', 'start', 'end', 'depth', 'v', 'v_low', 'v_high']

    def items(ci):
        rows = [('chr1', 0, 10, d, v, *((v - 0.1, v + 0.1) if ci else ('', ''))) for d, v in (('full', 0.3), ('equal', -0.3))]
        jobs = [SimpleNamespace(label='s', error='', tables={'summary': _table(tmp_path / f'{ci}.tsv', head, rows)})]
        return rs.readings(record, [], jobs)
    plain = items(False)
    assert plain[1]['of'] is None and plain[1]['present_of'] == 1 and not rs.flipped_problems(record, plain)
    # the same with an interval on its rows: a signed value, set against each other by sign
    ci = items(True)
    assert ci[1]['of'] == 1 and len(ci[1]['flipped']) == 1

# ------------------------------------------------------------------------------------- found by its evidence

def test_a_value_counts_as_found_only_where_its_evidence_reaches_the_threshold():
    # GSM2745850: ps_max with prominence 0.20 over noise, ps_max_raw with 3.27: found under raw only
    params = {'reliability_factor': {'default': 3.0, 'level': 'convention'}}
    record = _record({'column': 'ps', 'found_when': {'column': 'prom', 'at_least': 'reliability_factor'}},
                     [{'column': 'raw', 'found_when': {'column': 'raw_prom', 'at_least': 'reliability_factor'}}],
                     change=False, parameters=params)
    rs.check_record(record)                                     # a parameter of the measure: a valid threshold
    row = {'sample': 'GSM2745850', 'ps': 50000, 'prom': 0.2, 'raw': 40000, 'raw_prom': 3.27}
    # both give a value, only one's evidence reaches the threshold: evidence across the cut, not presence
    item = rs.readings(record, [row], [], params={'reliability_factor': 3.0})[1]
    (pair,) = item['cut']
    assert item['presence'] == [] and pair[2:4] == ('prom 0.2', False) and pair[5:] == ('raw_prom 3.27', True)
    # both reach it: no fork
    again = rs.readings(record, [dict(row, prom=4.0)], [], params={'reliability_factor': 3.0})[1]
    assert again['presence'] == [] and again['cut'] == []
    bad = _record({'column': 'ps', 'found_when': {'column': 'prom', 'at_least': 'no_such_parameter'}})
    with pytest.raises(rs.AssetError, match='found_when'):
        rs.check_record(bad)


# --------------------------------------------------------------------------------- orders by chromosome

VALUES = {'column': 'variance', 'ranks': 'condition',
          'test': {'blocks': {'table': 'by_chrom', 'block': 'chrom', 'value': 'variance'}}}


def _table(path, header, rows):
    with open(path, 'w', newline='') as h:
        w = csv.writer(h, delimiter='\t')
        w.writerow(header)
        w.writerows(rows)
    return str(path)


def _jobs(path, per):
    rows = [(s, c, f'chr{i}', v) for (s, c), vals in per.items() for i, v in enumerate(vals)]
    return [SimpleNamespace(label='group', error='', tables={'by_chrom': _table(path, ['sample', 'condition', 'chrom',
                                                                                      'variance'], rows)})]


def test_a_block_interval_on_the_other_side_from_the_values_gives_no_verdict(tmp_path):
    # the genome-wide values put PD below RS, the chromosome mean difference is above 0 on every draw
    per = {('pd', 'PD'): [0.13 + 0.001 * i for i in range(19)], ('rs', 'RS'): [0.08 + 0.001 * i for i in range(19)]}
    rows = [{'sample': 'pd', 'condition': 'PD', 'variance': 0.117}, {'sample': 'rs', 'condition': 'RS', 'variance': 0.121}]
    record = _record(VALUES, change=False, tables=('summary', 'by_chrom'))
    line = rs.reading_line(rs.readings(record, rows, _jobs(tmp_path / 'b.tsv', per))[0])
    assert 'the other way from the values: the chromosomes and the values disagree on the order' in line
    assert 'holds 0' not in line
    # the values and the chromosomes the same way: a direction, as before
    same = [dict(rows[0], variance=0.137), rows[1]]
    line = rs.reading_line(rs.readings(record, same, _jobs(tmp_path / 'c.tsv', per))[0])
    assert 'disagree on the order' not in line and 'holds 0' not in line and 'condition=PD above condition=RS' in line


def test_within_map_is_judged_on_the_pairs_of_the_order_not_the_whole_call(tmp_path):
    # two of 17 conditions with two maps left the other 15 read by chromosomes with no within-map head
    per = {('pd', 'PD'): [0.12 + 0.001 * i for i in range(10)], ('rs', 'RS'): [0.08 + 0.001 * i for i in range(10)],
           ('g1', 'G2'): [0.1] * 10, ('g2', 'G2'): [0.11] * 10}
    rows = [{'sample': s, 'condition': c, 'variance': sum(v) / len(v)} for (s, c), v in per.items()]
    record = _record(VALUES, change=False, tables=('summary', 'by_chrom'))
    items = rs.readings(record, rows, _jobs(tmp_path / 'b.tsv', per))
    assert items[0]['within_map'] == {'one': ['PD', 'RS'], 'more': ['G2']}
    assert 'within-map: chromosomes of one map paired' in rs.reading_line(items[0])
    choices, problems = rs.unit_kind(record, items, 'm')
    assert choices[0]['text'].startswith('units: chromosomes of one map (1 map a condition: 2 conditions; G2 with '
                                         'more than one map are not in that order (compare reads them)) for the order')
    assert problems[0]['text'].startswith('One map a condition (2 conditions; G2 with more than one map')
    assert len(problems) == 1
    # every condition with two maps: no pair within one map
    two = {(f'{c}{i}', c): [0.1 + 0.01 * i] * 10 for c in ('PD', 'RS') for i in range(2)}
    rows = [{'sample': s, 'condition': c, 'variance': sum(v) / len(v)} for (s, c), v in two.items()]
    assert rs.readings(record, rows, _jobs(tmp_path / 'c.tsv', two))[0]['within_map'] == {}


# ------------------------------------------------------------------------------ compare with no spread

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
    # a primary row is read as before, and the forks still read primary_rows
    primary = [dict(TWO_BATCHES[0], primary='True', effect='0.3'), *TWO_BATCHES[1:]]
    assert rs.result_rows(primary)[0]['scope'] == 'all strata'
    assert rs.primary_rows(TWO_BATCHES)[0]['scope'] == 'all strata'


def _units(ref, cond):
    import json
    return {'contrast': 'KO vs WT', 'effect': '0.1', 'values': json.dumps({'reference': ref, 'condition': cond})}


def test_with_no_spread_the_units_places_against_the_reference_range_decide_a_fork():
    # two WT libraries, one knockout library; outside the range on opposite sides under the two readings
    above, below, inside = _units([0.05, 0.075], [0.09]), _units([0.05, 0.075], [0.04]), _units([0.05, 0.075], [0.06])
    assert (rs.unit_side(above), rs.unit_side(below), rs.unit_side(inside)) == ('above', 'below', 'inside')
    assert api._units_text(('above', 'below', True), 'a', 'b') == \
        '; units above the reference range under a, below it under b: opposite directions'
    # inside the range under both readings: one sentence, no fork; one reference unit or a p: no range to read
    assert api._units_text(('inside', 'inside', False), 'a', 'b') == \
        '; within the reference range under both readings: no fork by the units'
    assert rs.unit_side(_units([0.05], [0.09])) is None and rs.unit_side(dict(above, p='0.2')) is None


# ------------------------------------------------------------------------------------- the run log line, its order

def test_the_run_log_lists_the_problems_in_the_order_of_the_result_file():
    # the line follows RESULT.md, so a cut line keeps the problem RESULT.md lists first
    weak = rs.problem('depends on choice', 'x', 't', fork={'base': 'a', 'reading': 'b',
                                                          'kinds': [('signs differ, no spread', 9, 14, 'contrasts')]})
    strong = rs.problem('depends on choice', 'y', 't', fork={'base': 'a', 'reading': 'c',
                                                            'kinds': [('units on opposite sides', 1, 14, 'contrasts')]})
    design = rs.problem('design', 'units of the order', 't')
    line = rs.runlog_problems([strong, weak, design])
    assert line.index('a vs c, units on opposite sides 1/14') < line.index('a vs b') < line.index('design')
    cut = rs.runlog_problems([strong, weak, design], width=len('depends on choice: a vs c, units on opposite sides '
                                                               '1/14 contrasts') + 12)
    assert 'a vs c' in cut and 'a vs b' not in cut and '+2 more' in cut


def test_a_fork_names_every_row_of_its_kind_not_only_three():
    """A fork that differs in 5 rows named 3 of them and dropped the rest with no mark."""
    from test_problem_wording import _fork
    rows = [{'sample': f's{i}', 'md': 0.3, 'md_low': 0.1, 'md_high': 0.5, 'alt': -0.4, 'alt_low': -0.6,
             'alt_high': -0.2} for i in range(5)]
    (p,) = _fork(rows)[1]
    assert 'in 5 of 5 rows' in p['text'] and all(f's{i}' in p['text'] for i in range(5)) and 'more' not in p['text']


def test_a_fork_of_two_counts_judged_by_their_block_share_names_0_5_as_their_null(tmp_path):
    """A share of 0.98 to 0.991 over chromosomes was printed 'apart from 0'; the share's null is 0.5."""
    from hicrun import result as rs
    from test_chromosome_block_evidence import _jobs, _record, _table
    count = lambda col, a, b, ca, cb: {'column': col, 'test': {'binomial': [a, b], 'blocks': {
        'table': 'items', 'block': 'chrom', 'a': {'cls': ca}, 'b': {'cls': cb}}}}
    record = _record(count('d', 'n_a', 'n_b', 'a', 'b'), [count('d2', 'n_c', 'n_d', 'c', 'd')])
    items = [(f'chr{i}', c) for i in range(10) for c in (['a'] * 8 + ['b'] * 2 if i % 2 else ['a'] * 3 + ['b'] * 7)]
    items += [(f'chr{i}', c) for i in range(10) for c in ['c'] * 49 + ['d']]
    jobs = _jobs(items=_table(tmp_path / 'items.tsv', ['chrom', 'cls'], items))
    rows = [{'d': 10, 'n_a': 55, 'n_b': 45, 'd2': 480, 'n_c': 490, 'n_d': 10}]
    (p,) = rs.flipped_problems(record, rs.readings(record, rows, jobs))
    assert 'a change apart from 0.5 under one of them only' in p['text'] and 'apart from 0 ' not in p['text']
    assert ', apart from 0.5)' in p['text']
    # a reading of a value with an interval keeps 0
    plain = _record({'column': 'md'}, [{'column': 'alt'}])
    (q,) = rs.flipped_problems(plain, rs.readings(plain, [{'md': 0.0652, 'md_block_low': 0.0164, 'md_block_high': 0.114,
                                                           'alt': 0.00129, 'alt_block_low': -0.021,
                                                           'alt_block_high': 0.0375}], []))
    assert 'a change apart from 0 under one of them only' in q['text']
