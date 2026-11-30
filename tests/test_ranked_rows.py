"""A reading of many rows is ranked on its Result line, both ends named with their own spread (and the BH q of each
row when every row has the p of the reading's declared test), the main reading's rows also ranked within each group of
its by columns (peak_Mau2 heads its contrast while the ends of all 348 rows are WAPL rows); and a 'depends on
choice' between two readings names on the run log line the two readings and how they differ. Synthetic rows only."""
from hicrun import result as rs


def _record(test=None, beside=()):
    main = {'column': 'rho', 'answers': 'main', **({'test': test} if test else {})}
    return {'name': 'm', 'per': 'sample', 'summary': {'table': 'summary', 'columns': []},
            'readings': {'main': main, 'beside': [{'answers': 'other', 'differs_by': 'the choice', **b} for b in beside]}}


def _row(by, v, p=None, half=0.02):
    return {'sample': 'basic', 'by_value': by, 'rho': v, 'rho_block_low': v - half, 'rho_block_high': v + half,
            **({'p_perm': p} if p is not None else {})}


# two contrasts, five features each; the WAPL rows hold both global ends, Mau2 heads NIPBL's rows only
ROWS = ([_row(f'contrast=WAPLKD; feature={f}', v, p) for f, v, p in
         (('peak_Rad21', 0.225, 0.001), ('peak_CTCF', 0.201, 0.001), ('peak_Mau2', 0.01, 0.6), ('peak_Pol2', -0.18, 0.001),
          ('peak_Ser2', -0.2, 0.001))]
        + [_row(f'contrast=NIPBLKD; feature={f}', v, p) for f, v, p in
           (('peak_Mau2', 0.101, 0.001), ('peak_CTCF', 0.05, 0.01), ('peak_Rad21', 0.005, 0.8), ('peak_Pol2', -0.07, 0.002),
            ('ChIP_Rad21', -0.149, 0.001))])


def test_many_rows_are_ranked_with_both_ends_their_spread_bh_q_and_each_group_of_the_by_columns():
    items = rs.readings(_record(test={'p': 'p_perm'}), ROWS, [])
    line = rs.reading_line(items[0])
    head, *groups = line.split('\n')
    assert head.startswith('rho (values.tsv): 10 rows, 8 apart from 0, 2 not; highest contrast=WAPLKD '
                           'feature=peak_Rad21 0.225 (block interval 0.205 to 0.245; q ')
    assert 'lowest contrast=WAPLKD feature=peak_Ser2 -0.2 (block interval -0.22 to -0.18; q ' in head
    assert 'BH q <= 0.05 in 8 of 10 (p_perm, Benjamini & Hochberg 1995' in head
    assert 'By contrast (2 groups)' in head and 'peak_Mau2' not in head          # not at either end of all rows
    assert len(groups) == 2 and groups[1].startswith('  contrast=NIPBLKD: 5 rows, 4 apart from 0, 1 not; highest '
                                                     'peak_Mau2 0.101 (block interval 0.081 to 0.121; q ')
    assert 'lowest ChIP_Rad21 -0.149' in groups[1]
    # BH: the step-up q over the p values given (Benjamini & Hochberg 1995): p * m / rank, the least from the top down
    assert [None if q is None else round(q, 4) for q in rs.bh_q([0.01, 0.04, 0.03, None, 0.5])] == \
        [0.04, 0.0533, 0.0533, None, 0.5]


def test_few_rows_rows_the_key_does_not_tell_apart_and_a_reading_without_a_test_keep_their_line():
    few = rs.readings(_record(), ROWS[:4], [])
    # in table order, the by cell read as its columns (contrast is the same on all four: it names no row)
    assert rs.reading_line(few[0]).startswith('rho (values.tsv): feature=peak_Rad21 0.225 (block interval 0.205 to '
                                              '0.245), feature=peak_CTCF 0.201')
    bins = [{'chrom': 'chr1', 'rho': i / 10} for i in range(8)]            # a track's bins: no key tells them apart
    assert rs.reading_line(rs.readings(_record(), bins, [])[0]).startswith('rho (values.tsv): 0 to 0.7 over 8 rows')
    plain = rs.reading_line(rs.readings(_record(), ROWS, [])[0])         # no declared p: no q
    assert 'BH q' not in plain and '; q ' not in plain and 'highest' in plain
    # a beside reading is ranked as well, without the group lines
    rows = [dict(r, alt=r['rho'] + 0.01) for r in ROWS]
    alt = rs.readings(_record(beside=[{'column': 'alt'}]), rows, [])[1]
    assert '\n' not in rs.reading_line(alt) and 'highest contrast=WAPLKD feature=peak_Rad21 0.235' in rs.reading_line(alt)


# --------------------------------------------------------------------------------------- the run log names the fork

def _fork(rows, **beside):
    record = _record(beside=[{'column': 'alt', **beside}])
    record['readings']['change'] = True
    items = rs.readings(record, rows, [])
    return rs.flipped_problems(record, items)


def test_the_run_log_names_the_two_readings_and_how_they_differ():
    rows = [{'sample': 's1', 'rho': 0.3, 'rho_low': 0.2, 'rho_high': 0.4, 'alt': -0.3, 'alt_low': -0.4, 'alt_high': -0.2},
            {'sample': 's2', 'rho': 0.3, 'rho_low': 0.2, 'rho_high': 0.4, 'alt': 0.01, 'alt_low': -0.1, 'alt_high': 0.12},
            {'sample': 's3', 'rho': 0.3, 'rho_low': 0.2, 'rho_high': 0.4, 'alt': 0.3, 'alt_low': 0.2, 'alt_high': 0.4}]
    (p,) = _fork(rows)
    assert rs.runlog_problems([p]) == 'depends on choice: rho vs alt, opposite signs 1/3, apart under one only 1/3'
    # carried from an input, and merged with the same fork found by a step with more rows
    q = {**p, 'from': ['step x (m)'], 'via': [{'result': 'r', 'entry': 4}],
         'fork': {**p['fork'], 'kinds': [('opposite signs', 2, 5, 'rows')]}}
    (merged,) = rs.merge([p, q])
    assert rs.fork_text(merged['fork']) == 'rho vs alt, opposite signs 2/5, apart under one only 1/3'
    assert rs.runlog_problems([q]) == 'depends on choice: rho vs alt, opposite signs 2/5, from call 4'


def test_a_fork_within_the_intervals_and_a_declared_problem_keep_out_of_the_fork_text():
    # dlr_25000 HC-DIC: apart under one only, each value within the other's interval: no problem, no run log text
    rows = [{'set': 'HC-DIC', 'rho': 0.0543, 'rho_low': 0.0299, 'rho_high': 0.0787, 'alt': 0.057, 'alt_low': -0.322,
             'alt_high': 0.436}]
    assert not _fork(rows)
    declared = rs.problem('depends on choice', 'regions', 'another vector follows genes', n=21, of=27, unit='samples')
    assert 'fork' not in declared
    assert rs.runlog_problems([declared]) == 'depends on choice: regions 21/27 samples'
