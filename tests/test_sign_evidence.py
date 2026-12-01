"""A fork's sign counts as a direction only where the call's own spread keeps it apart from 0 (its interval excludes
0; for a compare row, the values per unit of the two sides do not overlap), with no threshold of its own: two readings
near 0 of opposite signs are no 'depends on choice'; one apart and one not is a change under one choice and none under
the other; no spread at all is reported, saying so. A p declared as a reading is read on the Result line, not raised
as a design problem; a method note's flag points to the column that holds the number to report; a reading's `where`
pattern is shown by the value its rows matched; a main reading of failed jobs says so."""
import csv
import json
from types import SimpleNamespace

import hicrun
import yaml

from hicrun import api, catalog, config, result as rs

from test_result_file import _fake, _fake_compare_job, _record, _registry


def _items(rows, change=True, **beside):
    record = {'name': 'm', 'summary': {'table': 'tests', 'columns': list(rows[0])},
              'readings': {'change': change, 'main': {'column': 'md', 'answers': 'main'},
                           'beside': [{'column': 'alt', 'answers': 'other', 'differs_by': 'unit', **beside}]}}
    items = rs.readings(record, rows, [])
    return items, rs.flipped_problems(record, items)


def test_the_interval_of_a_reading_is_found_by_its_column_its_initials_or_the_row():
    row = {'median_difference': 0.1, 'md_block_low': -0.2, 'md_block_high': 0.3, 'spearman': 0.5,
           'spearman_low': 0.1, 'spearman_high': 0.9, 'perm_low': -1, 'perm_high': 1}
    assert rs.intervals(row, 'median_difference') == [(-0.2, 0.3)] and rs.separated(row, 'median_difference') is False
    assert rs.separated(row, 'spearman') is True
    assert rs.separated(row, 'pearson') is None                     # perm_low/high is a null, not its interval
    contrast = {'change': 0.04, 'block_low': 0.01, 'block_high': 0.06, 'pair_min': -0.001, 'pair_max': 0.05}
    assert rs.separated(contrast, 'change') is False                # every interval must exclude 0
    three = {'effect': 0.1, 'values': json.dumps({'reference': [1.0, 1.1, 1.05], 'condition': [1.2, 1.3, 1.25]})}
    assert rs.separated(three, 'effect') is True
    assert rs.separated(dict(three, values=json.dumps({'reference': [1.0, 1.25, 1.1], 'condition': [1.2, 1.3, 1.4]})),
                        'effect') is False
    assert rs.separated(dict(three, values=json.dumps({'reference': [1.0], 'condition': [1.2]})), 'effect') is None


def test_opposite_signs_near_zero_are_no_fork_of_direction():
    rows = [{'md': 0.0052, 'md_low': -0.03, 'md_high': 0.04, 'alt': -0.0041}]       # spearman, pearson
    items, problems = _items(rows)
    assert not problems and items[1]['agree'] == 0 and items[1]['of'] == 1       # still counted on the Beside line
    both = [{'md': 0.01, 'md_low': -0.01, 'md_high': 0.04, 'alt': -0.004, 'alt_low': -0.02, 'alt_high': 0.01}]
    assert not _items(both)[1]


def test_one_apart_from_zero_is_a_change_under_one_choice_only():
    rows = [{'class': 'S4', 'md': -0.3, 'md_low': -0.5, 'md_high': -0.1, 'alt': 0.9, 'alt_low': -0.2,
             'alt_high': 2.0}]
    _, problems = _items(rows)
    (p,) = problems
    assert p['kind'] == 'depends on choice' and (p['n'], p['of']) == (1, 1)
    assert 'a change apart from 0 under one of them only' in p['text'] and 'opposite signs' not in p['text']
    assert '-0.3 (interval -0.5 to -0.1, apart from 0) against 0.9 (interval -0.2 to 2 holds 0)' in p['text']
    assert p['means'].startswith('a claim of a change there holds under one of the two choices only (unit)')


def test_the_main_reading_carries_the_interval_its_row_gives():
    rows = [{'class': 'A', 'md': -0.256, 'md_block_low': -0.69, 'md_block_high': -0.01, 'alt': -0.2,
             'alt_low': -0.3, 'alt_high': -0.1}]
    items, _ = _items(rows)
    assert rs.reading_line(items[0]).startswith('md (values.tsv): row -0.256 (block interval -0.69 to -0.01)')
    assert 'interval' not in rs.reading_line(items[1]).split('. Answers')[0]       # beside: values only


def test_both_apart_with_opposite_signs_or_no_spread_at_all_is_a_flip():
    apart = [{'md': 0.3, 'md_low': 0.1, 'md_high': 0.5, 'alt': -0.4, 'alt_low': -0.6, 'alt_high': -0.2}]
    (p,) = _items(apart)[1]
    assert 'opposite signs in 1 of 1' in p['text'] and 'no spread' not in p['text']
    (q,) = _items([{'md': 0.3, 'alt': -0.4}])[1]
    assert 'no spread for md and alt (no interval, no values per unit)' in q['text']
    assert _items([{'md': 0.3, 'md_low': 0.1, 'md_high': 0.5, 'alt': -0.4}])[1]       # alt unknown: still reported
    assert not _items([{'md': 0.3, 'md_low': -0.1, 'md_high': 0.5, 'alt': -0.4}])[1]  # md holds 0, alt unknown


def test_compare_judges_a_fork_on_the_interval_of_each_contrast(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=3)
    record = _record('frac', ['A', 'B'], readings={'main': {'column': 'A', 'answers': 'a'},
                                                   'beside': [{'column': 'B', 'answers': 'b', 'differs_by': 'x'}]})
    _fake(tmp_path, monkeypatch, {'frac': record},
          lambda m, l: {'A': 1.0 if l.startswith('ko') else 0.0, 'B': 0.0 if l.startswith('ko') else 0.01})
    values = hicrun.measure('frac', ds)
    ci = {'A': (0.5, 1.5), 'B': (-0.03, 0.01)}
    _fake_compare_job(tmp_path, monkeypatch, ci=ci)
    out = api.compare(values, ds, reference='wt')
    (p,) = [x for x in out.problems if x['kind'] == 'depends on choice']
    assert 'a change apart from 0 under one of them only in 1 of 1 contrasts' in p['text'] and 'holds 0' in p['text']
    assert 'holds 0, holds 0' not in p['text']
    ci['A'] = (-0.5, 1.5)                                       # neither apart from 0: no problem
    again = api.compare(values, ds, reference='wt', label='again')
    assert not [x for x in again.problems if x['kind'] == 'depends on choice']


def test_a_where_pattern_is_shown_by_the_value_its_rows_matched(tmp_path):
    table = tmp_path / 'contrast.tsv'
    with table.open('w', newline='') as h:
        w = csv.DictWriter(h, fieldnames=['set', 'reading', 'change', 'block_low', 'block_high'], delimiter='\t')
        w.writeheader()
        w.writerows([{'set': 'rt', 'reading': 'vs_flanks', 'change': 0.02, 'block_low': 0.01, 'block_high': 0.03},
                     {'set': 'rt', 'reading': 'vs matched', 'change': -0.01, 'block_low': -0.02, 'block_high': 0.001}])
    record = {'name': 'site', 'summary': {'table': 'values', 'columns': []}, 'outputs': {'contrast': {'file': 'c.tsv'}},
              'readings': {'main': {'column': 'change', 'table': 'contrast', 'where': {'reading': 'vs_flanks'}},
                           'beside': [{'column': 'change', 'table': 'contrast', 'where': {'reading': 'vs *'},
                                       'differs_by': 'background'}]}}
    job = SimpleNamespace(label='j', error='', tables={'contrast': str(table)})
    items = rs.readings(record, [], [job])
    line = rs.reading_line(items[1])
    assert 'rows reading=vs matched' in line and 'vs *' not in line
    assert items[1]['agree'] == 0 and not items[1]['flipped']   # beside holds 0: no direction to set against


def test_a_p_declared_as_a_reading_is_read_beside_not_raised_as_a_design_problem(tmp_path, monkeypatch):
    ds = _registry(tmp_path)
    record = _record('genes', ['p', 'effect'], p_counts={'p': 'genes'},
                     readings={'main': {'column': 'effect', 'answers': 'e'},
                               'beside': [{'column': 'p', 'answers': 'genes of one comparison, not the conditions'}]})
    _fake(tmp_path, monkeypatch, {'genes': record}, lambda m, l: {'p': 0.01, 'effect': 0.3})
    r = hicrun.measure('genes', ds)
    assert not [x for x in r.problems if x['kind'] == 'design']
    assert 'Beside: p (values.tsv)' in r.text and 'not the conditions' in r.text


def test_a_method_flag_points_to_the_column_that_holds_the_number(tmp_path, monkeypatch):
    root = tmp_path / 'set'
    (root / 'methods').mkdir(parents=True)
    (root / 'methods' / 'note.yaml').write_text(yaml.safe_dump(
        {'name': 'note', 'title': 'Objects are not independent',
         'flag_report': {'columns': ['perm_z_mean', 'z'], 'says': 'the part whole chromosomes give'}}))
    monkeypatch.setenv('HICRUN_ASSETS', str(root))
    for f in (config.config, catalog.methods):
        f.cache_clear()
    try:
        rows = [{'perm_z_mean': '-1.6', 'z': '-4'}]
        assert api._flag_action('note', rows) == 'give perm_z_mean, z of these rows together (values.tsv); hic describe note'
        assert api._flag_means('note') == 'the part whole chromosomes give'
        assert api._flag_action('note', [{'p': 0.1}]) == 'hic describe note says how to read it'
    finally:
        for f in (config.config, catalog.methods):
            f.cache_clear()


def test_a_main_reading_of_failed_jobs_says_so():
    item = {'role': 'main', 'column': 'distal_percent', 'file': 'values.tsv', 'where': {}, 'rows': [], 'answers': ''}
    assert rs.reading_line(item, failed=True).endswith('no value: the jobs failed (Problems: failed jobs)')
    assert 'no row of values.tsv holds it' in rs.reading_line(item)


def test_a_main_reading_with_only_empty_cells_says_why_it_was_not_made():
    # interval_mark_change with no x: the row is there, its cell empty; the line said "H3K4me1 ." before
    item = {'role': 'main', 'column': 'spearman_events', 'file': 'values.tsv', 'where': {}, 'answers': '',
            'rows': [((('sample', 'H3K4me1'),), '')], 'spread': [''],
            'absent': 'no x given: join intervals.tsv to x in feature_association'}
    assert rs.reading_line(item) == ('spearman_events (values.tsv): no value: no x given: join intervals.tsv to x in '
                                      'feature_association')
    assert rs.reading_line({**item, 'absent': ''}).endswith('no value: no row of values.tsv holds it in this call')
    assert 'absent' in rs.READING_KEYS
    # with no value its absent text stands for the answer; with a value, or without absent, the answer is printed
    said = {**item, 'answers': 'what share of boundaries fails to recover'}
    assert 'Answers' not in rs.reading_line(said)
    assert rs.reading_line({**said, 'absent': ''}).endswith('Answers: what share of boundaries fails to recover')
    assert rs.reading_line({**said, 'rows': [((('sample', 'H3K4me1'),), '0.5')]}).endswith(
        'Answers: what share of boundaries fails to recover')


def test_two_values_a_side_are_no_evidence_of_spread():
    """vs_flanks_bp_weighted: a range over two library pairs, both of one sign, is not 'apart from 0'; nor are
    two values a side of a compare row (replicates_are_the_unit: fewer than three units a side, no test)."""
    two_pairs = {'change': 0.0364, 'pair_min': 0.0175, 'pair_max': 0.0553, 'n_pairs': 2}
    assert rs.intervals(two_pairs, 'change') == [] and rs.separated(two_pairs, 'change') is None
    assert rs.separated(dict(two_pairs, n_pairs=3), 'change') is True
    two = {'effect': 0.1, 'values': json.dumps({'reference': [1.0, 1.1], 'condition': [1.2, 1.3]})}
    assert rs.separated(two, 'effect') is None and rs.spread_text(two, 'effect') == ''
    # the main reading's block interval holds 0, the fork has only two library pairs: no change to set against
    rows = [{'set': 'readthrough', 'md': -0.00206, 'md_block_low': -0.0244, 'md_block_high': 0.0175,
             'alt': 0.0364, 'pair_min': 0.0175, 'pair_max': 0.0553, 'n_pairs': 2}]
    assert not _items(rows)[1]


def test_the_block_interval_comes_first_and_each_interval_stays_with_its_row():
    """matched_culture_E1: two rows with one label; the second row's object-bootstrap interval was printed for
    both. The block interval is read first, and each row prints its own."""
    rows = [{'sample': 'm', 'md': 0.0501, 'md_low': 0.0321, 'md_high': 0.0672, 'md_block_low': 0.0336,
             'md_block_high': 0.0646, 'alt': 0.0449},
            {'sample': 'm', 'md': 0.0853, 'md_low': 0.0687, 'md_high': 0.104, 'md_block_low': 0.0613,
             'md_block_high': 0.109, 'alt': 0.0915}]
    assert rs.intervals(rows[0], 'md', named=True)[0] == (0.0336, 0.0646, 'block interval')
    items, _ = _items(rows)
    line = rs.reading_line(items[0])
    assert 'm #1 0.0501 (block interval 0.0336 to 0.0646), m #2 0.0853 (block interval 0.0613 to 0.109)' in line, line


def test_a_flip_prints_the_interval_of_each_side():
    rows = [{'md': 0.0087, 'md_block_low': 0.002, 'md_block_high': 0.015, 'alt': -0.0154, 'alt_block_low': -0.025,
             'alt_block_high': -0.006}]
    (p,) = _items(rows)[1]
    assert ('0.0087 (block interval 0.002 to 0.015) against -0.0154 (block interval -0.025 to -0.006)'
            in p['text']), p['text']
