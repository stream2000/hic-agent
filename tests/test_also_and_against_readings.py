"""A comparison that answers another question (each stratum alone, every map against every other, the rows against
a negative control or the background set the question names) is a row of a main reading, not a fork beside it.
`also:` readings print as Main lines and are set against nothing; `against: <parameter>` sets every row of a `ranks`
reading against the one the parameter names, all of them, before the other pairs. A sex chromosome whose counts lean
against the autosomes' direction is a problem with the counts of each part (kind 3: exposed, not decided).
Synthetic tables only."""
import csv
from types import SimpleNamespace

import pytest

from hicrun import result as rs
from hicrun.result import AssetError


def _table(path, header, rows):
    with open(path, 'w', newline='') as h:
        w = csv.writer(h, delimiter='\t')
        w.writerow(header)
        w.writerows(rows)
    return str(path)


def _jobs(**tables):
    return [SimpleNamespace(label='group', error='', tables=tables)]


def _record(main, also=(), beside=(), params=(), tables=('summary', 'items', 'strata'), change=False):
    return {'name': 'm', 'per': 'group', 'outputs': {t: {'file': f'{t}.tsv', 'columns': {}} for t in tables},
            'summary': {'table': 'summary', 'columns': []}, 'parameters': {p: {'default': None} for p in params},
            'readings': {'change': change, 'main': {'answers': 'main', **main},
                         'also': [{'answers': 'another comparison', **a} for a in also],
                         'beside': [{'answers': 'a fork', 'differs_by': 'the choice', **b} for b in beside]}}


# ------------------------------------------------------------------------------------------------- also readings

def test_an_also_reading_is_a_main_line_and_is_set_against_nothing(tmp_path):
    strata = _table(tmp_path / 'strata.tsv', ['x', 'stratum', 'rho', 'rho_block_low', 'rho_block_high'],
                    [('k', 'DpnII', 0.02, -0.05, 0.09), ('k', 'NlaIII', -0.24, -0.3, -0.18)])
    record = _record({'column': 'rho'}, also=[{'column': 'rho', 'table': 'strata'}], change=True)
    values = [{'x': 'k', 'rho': -0.12, 'rho_block_low': -0.2, 'rho_block_high': -0.05}]
    items = rs.readings(record, values, _jobs(strata=strata))
    assert [i['role'] for i in items] == ['main', 'main'] and items[1]['also'] and not items[0]['also']
    line = rs.reading_line(items[1])
    assert 'stratum=DpnII 0.02 (block interval -0.05 to 0.09 holds 0)' in line
    assert 'stratum=NlaIII -0.24 (block interval -0.3 to -0.18)' in line
    # the strata read otherwise than the pooled line, and that is no fork: no problem, no "same sign as" count
    assert rs.flipped_problems(record, items) == [] and 'Same sign as' not in line


def test_a_fork_can_be_another_way_to_read_an_also_reading():
    record = _record({'column': 'mean'}, also=[{'column': 'pearson', 'table': 'items'}],
                     beside=[{'column': 'spearman', 'table': 'items', 'of': 'pearson'}])
    assert rs.check_record(record) is record
    assert rs.fork_base(record['readings'], record['readings']['beside'][0])['column'] == 'pearson'


def test_an_also_reading_that_names_a_fork_is_refused():
    record = _record({'column': 'mean'}, also=[{'column': 'pearson', 'differs_by': 'ranks or values'}])
    with pytest.raises(AssetError, match=r'readings.also\[0\]: an also reading answers another comparison'):
        rs.check_record(record)


# ------------------------------------------------------------------------------------------------------ against

SHARES = {'column': 'share', 'ranks': 'set', 'against': 'control',
          'test': {'rows': {'count': 'n_at', 'total': 'n'},
                   'blocks': {'table': 'items', 'block': 'chrom', 'item': ['chrom', 'start'], 'count': {'at': 'True'}}}}


def _screen(tmp_path):
    """Five sets and a negative control on eight chromosomes: two sets far above the control, three at its level."""
    share = {'ctrl': 2, 'A': 7, 'B': 6, 'C': 2, 'D': 3, 'E': 2}
    items = [(s, f'chr{i}', 100 * j + 10 * i + 1000 * k, 'True' if k < share[s] else 'False')
             for j, s in enumerate(share) for i in range(8) for k in range(10)]
    rows = [{'set': s, 'share': share[s] / 10, 'n_at': 8 * share[s], 'n': 80} for s in share]
    return rows, _jobs(items=_table(tmp_path / 'i.tsv', ['set', 'chrom', 'start', 'at'], items))


def test_against_sets_every_row_against_the_named_one_first(tmp_path):
    rows, jobs = _screen(tmp_path)
    record = _record(SHARES, params=['control'])
    (item,) = rs.readings(record, rows, jobs, params={'control': 'ctrl'})
    line = rs.reading_line(item)
    head = 'Against set=ctrl (control), 5 rows (2 above, 3 not apart): set=A above ('
    assert head in line and 'set=B above (' in line
    assert 'set=C not apart (' in line and 'set=E not apart (' in line
    # the evidence reads the row against the one named: a set above the control has a positive difference
    a = line.split('set=A above (', 1)[1].split(')', 1)[0]
    low = float(a.split('share difference ', 1)[1].split(' to ')[0])
    assert low > 0, a
    # the other pairs follow, without the pairs against the control said twice
    rest = line.split('Order by set: ', 1)[1]
    assert 'set=ctrl' not in rest


def test_without_the_parameter_the_order_is_as_before(tmp_path):
    rows, jobs = _screen(tmp_path)
    record = _record(SHARES, params=['control'])
    (with_none,) = rs.readings(record, rows, jobs, params={'control': None})
    plain = {**SHARES}
    plain.pop('against')
    (before,) = rs.readings(_record(plain), rows, jobs)
    assert rs.reading_line(with_none) == rs.reading_line(before) and 'Against' not in rs.reading_line(before)


def test_against_a_row_the_call_does_not_have_says_so(tmp_path):
    rows, jobs = _screen(tmp_path)
    (item,) = rs.readings(_record(SHARES, params=['control']), rows, jobs, params={'control': 'All'})
    assert 'Against set=All (control): no row of this call has set=All (rows: A, B, C, D, E, ctrl)' in rs.reading_line(item)


def test_against_needs_ranks_and_a_parameter():
    with pytest.raises(AssetError, match='is not a parameter of this measure'):
        rs.check_record(_record(SHARES))
    with pytest.raises(AssetError, match='names ranks: too'):
        rs.check_record(_record({'column': 'share', 'against': 'control'}, params=['control']))


# ------------------------------------------------------------------------------------------ sex chromosomes

COUNTS = {'column': 'd', 'test': {'binomial': ['A_to_B', 'B_to_A'],
                                  'blocks': {'table': 'items', 'block': 'chrom', 'a': {'cls': 'ab'}, 'b': {'cls': 'ba'}}}}


def _switches(tmp_path, x):
    """A->B more on 19 autosomes (70 against 30 each); chrX with `x` = (A->B, B->A)."""
    items = [(f'chr{i}', c) for i in range(1, 20) for c in ['ab'] * 70 + ['ba'] * 30]
    items += [('chrX', 'ab')] * x[0] + [('chrX', 'ba')] * x[1]
    path = _table(tmp_path / f'x{x[0]}_{x[1]}.tsv', ['chrom', 'cls'], items)
    a, b = 19 * 70 + x[0], 19 * 30 + x[1]
    return [{'d': a - b, 'A_to_B': a, 'B_to_A': b}], _jobs(items=path)


def test_a_sex_chromosome_against_the_autosomes_is_a_problem_with_the_counts(tmp_path):
    values, jobs = _switches(tmp_path, (100, 900))
    record = _record(COUNTS, params=['chroms'])
    items = rs.readings(record, values, jobs)
    (p,) = rs.sex_problems(record, items)
    assert p['kind'] == 'depends on choice' and p['object'] == 'sex chromosomes in d'
    assert 'chrX A_to_B 100 against B_to_A 900 (the other way; one chromosome, no interval)' in p['text']
    assert 'autosomes 1330 against 570 (share of A_to_B 0.7 to 0.7 over 19 chromosomes)' in p['text']
    assert 'with the sex chromosomes in' in p['text'] and '% of the items' in p['text']
    assert 'chroms=autosomes' in p['action'] and 'the main reading keeps every chromosome given' in p['means']


def test_a_sex_chromosome_the_same_way_or_within_noise_is_no_problem(tmp_path):
    record = _record(COUNTS, params=['chroms'])
    for x in ((700, 300), (48, 52)):           # the same way; the other way by a count the exact test cannot set apart
        values, jobs = _switches(tmp_path, x)
        assert rs.sex_problems(record, rs.readings(record, values, jobs)) == []


# ------------------------------------------------------------------------------------------------ why empty

def test_a_reading_with_no_value_says_why_from_its_row():
    record = _record({'column': 'rho'}, beside=[{'column': 'share', 'why_empty': 'why'}], change=True)
    values = [{'x': 'k', 'rho': 0.2, 'share': '', 'why': 'y is not a count: give share_column=<a count column of y>'}]
    items = rs.readings(record, values, _jobs())
    assert rs.reading_line(items[1]).startswith(
        'share (values.tsv): no value: y is not a count: give share_column=<a count column of y>')
    assert rs.flipped_problems(record, items) == []       # an empty reading with its reason is not "none found"


def test_a_reason_set_on_some_rows_only_is_not_a_name_of_the_rows():
    # a why_empty column holds text on the rows without a value and is empty on the others: it told the rows apart
    # before the sample did and stood in their labels on every reading of the call ('condition=30min deriv_why=no
    # maximum below 1 Mb #1' where the sample name belonged)
    record = _record({'column': 'peak'}, also=[{'column': 'shoulder', 'why_empty': 'deriv_why'}])
    rows = [('b1', 't30', 's1', ''), ('b1', 't30', 's2', ''), ('b2', 't30', 's3', 1.2e5), ('b2', 't60', 's4', 1.1e5)]
    values = [{'batch': b, 'condition': c, 'sample': n, 'peak': 5e6, 'shoulder': v,
               'deriv_why': '' if v else 'no maximum below 1 Mb'} for b, c, n, v in rows]
    main, also = rs.readings(record, values, _jobs())
    for item in (main, also):
        line = rs.reading_line(item)
        assert 'deriv_why' not in line and 'no maximum' not in line and '#1' not in line, line
        assert 'batch=b1 condition=t30 s1' in line, line
