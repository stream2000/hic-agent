"""Evidence for a direction or an order comes from independent units. Items of one chromosome (boundaries, bin
pairs, sites) are not: their counts are set against each other by chromosome draws (test.blocks), and the exact
binomial or Fisher test is a description. Nested sets are not ordered; a set nested under `nested: rest` is set
against the rest. A censored cell (lower_bound) is not "not found". A depth-dependent measure reads its main at equal
depth. A decision parameter given at its default is still printed. One map a condition: the order pairs the
chromosomes of the maps, said as within-map; two units a condition: values, ranges and unit pairs; three or more:
nothing here. A declared p and an interval must agree. Synthetic tables only."""
import csv
import time
from types import SimpleNamespace

from hicrun import blocks as bl, result as rs, runlog


def _table(path, header, rows):
    with open(path, 'w', newline='') as h:
        w = csv.writer(h, delimiter='\t')
        w.writerow(header)
        w.writerows(rows)
    return str(path)


def _jobs(**tables):
    return [SimpleNamespace(label='group', error='', tables=tables)]


def _record(main, beside=(), methods=(), change=True, tables=('summary', 'items')):
    return {'name': 'm', 'per': 'group', 'methods': list(methods),
            'outputs': {t: {'file': f'{t}.tsv', 'columns': {}} for t in tables},
            'summary': {'table': 'summary', 'columns': []},
            'readings': {'change': change, 'main': {'answers': 'main', **main},
                         'beside': [{'answers': 'other', 'differs_by': 'the choice', **b} for b in beside]}}


COUNTS = {'column': 'd', 'test': {'binomial': ['n_a', 'n_b'],
                                  'blocks': {'table': 'items', 'block': 'chrom', 'a': {'cls': 'a'}, 'b': {'cls': 'b'}}}}


# ------------------------------------------------------------------------------------- counts: blocks decide

def test_two_counts_have_a_direction_only_where_chromosome_draws_set_them_apart(tmp_path):
    even = [(f'chr{i}', c) for i in range(10) for c in 'aaaaaaabbb']                  # 0.7 on every chromosome
    jobs = _jobs(items=_table(tmp_path / 'even.tsv', ['chrom', 'cls'], even))
    apart, text = rs.row_evidence(_record(COUNTS), {'d': 40, 'n_a': 70, 'n_b': 30}, jobs)
    assert apart is True and 'n_a 70 against n_b 30, binomial p=' in text and 'over 10 chromosomes' in text
    # the exact test is necessary: 5 against 2 over five chromosomes is not apart even where the draws leave out 0.5
    few = [('chr1', 'a'), ('chr1', 'b'), ('chr2', 'a'), ('chr2', 'b'), ('chr3', 'a'), ('chr4', 'a'), ('chr5', 'a')]
    jobs = _jobs(items=_table(tmp_path / 'few.tsv', ['chrom', 'cls'], few))
    apart, text = rs.row_evidence(_record(COUNTS), {'d': 3, 'n_a': 5, 'n_b': 2}, jobs)
    assert apart is False and 'not under 0.05 even with the items as independent' in text
    # one chromosome carries every a: the binomial says p < 0.05, the chromosomes do not
    lumpy = [('chr0', 'a')] * 60 + [(f'chr{i}', 'b') for i in range(1, 10) for _ in range(4)]
    jobs = _jobs(items=_table(tmp_path / 'lumpy.tsv', ['chrom', 'cls'], lumpy))
    apart, text = rs.row_evidence(_record(COUNTS), {'d': 24, 'n_a': 60, 'n_b': 36}, jobs)
    assert apart is False and 'holds 0.5' in text and rs.binomial_p(60, 36) < 0.05


def test_fewer_than_three_chromosomes_give_no_direction(tmp_path):
    two = [('chr1', 'a')] * 30 + [('chr2', 'b')] * 3
    jobs = _jobs(items=_table(tmp_path / 'two.tsv', ['chrom', 'cls'], two))
    apart, text = rs.row_evidence(_record(COUNTS), {'d': 27, 'n_a': 30, 'n_b': 3}, jobs)
    assert apart is None and 'fewer than 3 chromosomes' in text


def test_the_binomial_of_a_large_count_is_computed_in_log_space_and_fast():
    start = time.perf_counter()
    p = rs.binomial_p(41130, 20920)
    assert p is not None and p < 1e-100 and time.perf_counter() - start < 1.0
    assert rs.binomial_p(30000, 30010) > 0.9


# ----------------------------------------------------------------------------------- shares: sets and nesting

SHARES = {'column': 'share', 'ranks': 'site_set',
          'test': {'rows': {'count': 'n_at', 'total': 'n'},
                   'blocks': {'table': 'items', 'block': 'chrom', 'item': ['chrom', 'start'],
                              'count': {'at': 'True'}}}}


def _share_rows(items):
    out = []
    for s in dict.fromkeys(r[0] for r in items):
        mine = [r for r in items if r[0] == s]
        n_at = sum(r[3] == 'True' for r in mine)
        out.append({'site_set': s, 'share': n_at / len(mine), 'n_at': n_at, 'n': len(mine)})
    return out


def test_disjoint_sets_are_ordered_by_chromosome_draws_of_the_share_difference(tmp_path):
    items = ([('HC', f'chr{i}', 1000 * k, 'True' if k < 6 else 'False') for i in range(8) for k in range(10)]
             + [('LC', f'chr{i}', 500 + 1000 * k, 'True' if k < 2 else 'False') for i in range(8) for k in range(10)])
    jobs = _jobs(items=_table(tmp_path / 'i.tsv', ['site_set', 'chrom', 'start', 'at'], items))
    record = _record(SHARES, change=False)
    (item,) = rs.readings(record, _share_rows(items), jobs)
    line = rs.reading_line(item)
    assert 'site_set=HC above site_set=LC (Fisher p=' in line and 'share difference' in line
    assert 'over 8 chromosomes' in line


def test_nested_sets_are_not_ordered_unless_set_against_the_rest(tmp_path):
    every = [('All', f'chr{i}', 1000 * k, 'True' if k < 5 else 'False') for i in range(6) for k in range(10)]
    inner = [('Top', c, s, a) for _, c, s, a in every if s < 3000]                     # 3 of 10 per chromosome, all at
    items = every + inner
    jobs = _jobs(items=_table(tmp_path / 'n.tsv', ['site_set', 'chrom', 'start', 'at'], items))
    record = _record(SHARES, change=False)
    (item,) = rs.readings(record, _share_rows(items), jobs)
    assert 'every pair of sets shares items' in rs.reading_line(item)
    nested = {**SHARES, 'test': {**SHARES['test'], 'blocks': {**SHARES['test']['blocks'], 'nested': 'rest'}}}
    (item,) = rs.readings(_record(nested, change=False), _share_rows(items), jobs)
    line = rs.reading_line(item)
    assert 'set against the rest of the first set' in line and 'site_set=All below site_set=Top' in line


def test_overlapping_sets_are_set_against_each_other_on_the_items_each_holds_alone(tmp_path):
    # two screens that share a few items, neither inside the other (RAD21 shares 1 of 222 segments with the
    # control): read on the items each holds alone, the shared ones left out of both and counted
    hc = [('HC', f'chr{i}', 1000 * k, 'True' if k < 6 else 'False') for i in range(8) for k in range(10)]
    lc = [('LC', f'chr{i}', 500 + 1000 * k, 'True' if k < 2 else 'False') for i in range(8) for k in range(10)]
    lc += [('LC', 'chr0', 0, 'True'), ('LC', 'chr1', 0, 'True')]                     # two of HC's items
    items = hc + lc
    jobs = _jobs(items=_table(tmp_path / 'o.tsv', ['site_set', 'chrom', 'start', 'at'], items))
    (item,) = rs.readings(_record(SHARES, change=False), _share_rows(items), jobs)
    line = rs.reading_line(item)
    assert 'site_set=HC above site_set=LC' in line and 'shares items' not in line
    assert 'on the items each holds alone (2 shared left out: 2 of 80, 2 of 82)' in line
    assert 'share difference' in line and 'over 8 chromosomes' in line
    # two sets of the same items are still not ordered
    same = hc + [('HC2', c, s, a) for _, c, s, a in hc]
    jobs = _jobs(items=_table(tmp_path / 's.tsv', ['site_set', 'chrom', 'start', 'at'], same))
    (item,) = rs.readings(_record(SHARES, change=False), _share_rows(same), jobs)
    assert 'every pair of sets shares items' in rs.reading_line(item)


# -------------------------------------------------------------------------------------- one map a condition

VALUES = {'column': 'variance', 'ranks': 'condition',
          'test': {'blocks': {'table': 'by_chrom', 'block': 'chrom', 'value': 'variance'}}}


def _by_chrom(path, per):
    rows = [(s, c, f'chr{i}', v) for (s, c), vals in per.items() for i, v in enumerate(vals)]
    return _table(path, ['sample', 'condition', 'chrom', 'variance'], rows)


def _rows(per):
    return [{'sample': s, 'condition': c, 'variance': sum(v) / len(v)} for (s, c), v in per.items()]


def test_one_map_a_condition_orders_by_paired_chromosomes_said_as_within_map(tmp_path):
    per = {('pd', 'PD'): [0.12 + 0.001 * i for i in range(19)], ('rs', 'RS'): [0.08 + 0.002 * i for i in range(19)]}
    jobs = _jobs(by_chrom=_by_chrom(tmp_path / 'b.tsv', per))
    record = _record(VALUES, change=False, tables=('summary', 'by_chrom'))
    items = rs.readings(record, _rows(per), jobs)
    line = rs.reading_line(items[0])
    assert ('Order by condition (within-map: chromosomes of one map paired, not biological replicates): '
            'condition=PD above condition=RS (19 of 19 chromosomes the same way; block interval of the mean difference')
    assert 'within-map: chromosomes of one map paired' in line and 'condition=PD above condition=RS (19 of 19' in line
    choices, problems = rs.unit_kind(record, items, 'm')
    assert choices[0]['text'].startswith('units: chromosomes of one map (1 map a condition)')
    assert '(19 chromosomes)' in choices[0]['text']
    (p,) = problems
    assert p['kind'] == 'design' and 'there is no test over biological units' in p['text']
    assert 'runs through the genome' in p['means'] and 'another sample or library' in p['means']
    # chromosomes that go both ways: no direction, said as such
    mixed = {('pd', 'PD'): [0.1 + (0.02 if i % 2 else -0.02) for i in range(19)], ('rs', 'RS'): [0.1] * 19}
    jobs = _jobs(by_chrom=_by_chrom(tmp_path / 'm.tsv', mixed))
    line = rs.reading_line(rs.readings(record, _rows(mixed), jobs)[0])
    assert 'no direction over chromosomes' in line and 'holds 0' in line


def test_two_units_a_condition_give_values_ranges_and_unit_pairs_not_a_test(tmp_path):
    per = {('pd1', 'PD'): [0.12] * 5, ('pd2', 'PD'): [0.13] * 5, ('rs1', 'RS'): [0.08] * 5, ('rs2', 'RS'): [0.09] * 5}
    jobs = _jobs(by_chrom=_by_chrom(tmp_path / 'b.tsv', per))
    record = _record(VALUES, change=False, tables=('summary', 'by_chrom'))
    items = rs.readings(record, _rows(per), jobs)
    line = rs.reading_line(items[0])
    assert 'Order by condition (2 units a condition: no test): condition=PD above condition=RS' in line
    assert '4 of 4 unit pairs the same way' in line and 'ranges apart' in line and 'within-map' not in line
    choices, problems = rs.unit_kind(record, items, 'm')
    assert choices[0]['text'].startswith('units: 2 a condition') and not problems


def test_three_units_a_condition_are_not_ordered_here(tmp_path):
    per = {(f'pd{i}', 'PD'): [0.12] * 5 for i in range(3)}
    per.update({(f'rs{i}', 'RS'): [0.08] * 5 for i in range(3)})
    jobs = _jobs(by_chrom=_by_chrom(tmp_path / 'b.tsv', per))
    record = _record(VALUES, change=False, tables=('summary', 'by_chrom'))
    items = rs.readings(record, _rows(per), jobs)
    assert 'Order by' not in rs.reading_line(items[0])            # compare tests over the units
    assert rs.unit_kind(record, items, 'm') == ([], [])


# ------------------------------------------------------------------------------------- forks and their words

def _fork(rows, main=None, beside=None):
    record = _record(main or {'column': 'md'}, [beside or {'column': 'alt'}])
    items = rs.readings(record, rows, [])
    return items, rs.flipped_problems(record, items)


def test_the_same_sign_apart_under_one_choice_only_is_a_change_under_one_choice_only():
    _, (p,) = _fork([{'md': 0.3, 'md_block_low': 0.1, 'md_block_high': 0.5, 'alt': 0.05, 'alt_block_low': -0.1,
                      'alt_block_high': 0.5}])
    assert 'a change apart from 0 under one of them only' in p['text'] and 'differ' not in p['text'].split('(')[0]
    assert 'block interval -0.1 to 0.5 holds 0' in p['text']              # the interval that decided, by name
    assert not _fork([{'md': 0.3, 'md_block_low': 0.1, 'md_block_high': 0.5, 'alt': 0.2, 'alt_block_low': 0.05,
                       'alt_block_high': 0.5}])[1]


def test_readings_without_spread_that_differ_in_sign_are_not_called_flipped():
    _, (p,) = _fork([{'md': 0.3, 'alt': -0.2}])
    assert 'cannot tell whether either sign is beyond noise' in p['text'] and 'opposite signs' not in p['text']
    assert p['means'].startswith('whether the direction depends on')
    _, (q,) = _fork([{'md': 0.3, 'md_low': 0.1, 'md_high': 0.5, 'alt': -0.2, 'alt_low': -0.4, 'alt_high': -0.1}])
    assert 'opposite signs in 1 of 1' in q['text']


def test_a_declared_p_and_the_interval_must_agree():
    main = {'column': 'rho', 'test': {'p': 'p_perm'}}
    sparse = {'rho': 0.039, 'rho_block_low': 0.035, 'rho_block_high': 0.073, 'p_perm': 0.53}    # B_to_A
    assert rs.separated(sparse, 'rho', main) is False
    assert 'p_perm=0.53 not under 0.05' in rs.spread_text(sparse, 'rho', main)
    assert rs.separated(dict(sparse, p_perm=0.001), 'rho', main) is True
    assert rs.separated(dict(sparse, rho_block_low=-0.01, p_perm=0.001), 'rho', main) is False


def test_a_censored_cell_is_not_counted_as_none_found():
    beside = {'column': 'reach_raw', 'lower_bound': 'reach_raw_lower_bound_bp'}
    other = {'sample': 't', 'md': 40000, 'reach_raw': 45000, 'reach_raw_lower_bound_bp': 0}
    rows = [{'sample': 's', 'md': 50000, 'reach_raw': '', 'reach_raw_lower_bound_bp': 2000000}, other]
    items, problems = _fork(rows, {'column': 'md'}, beside)
    assert not [p for p in problems if 'a value under one and none under the other' in p['text']]
    found = [{'sample': 's', 'md': 50000, 'reach_raw': '', 'reach_raw_lower_bound_bp': 0}, other]
    assert [p for p in _fork(found, {'column': 'md'}, beside)[1] if 'a value under one and none under the other' in p['text']]
    evidence = rs.spread_text(rows[0], 'reach_raw', beside)
    assert 'beyond the window: at least 2e+06 (reach_raw_lower_bound_bp)' in evidence


# ------------------------------------------------------------------------------------------- depth, choices

def test_a_depth_dependent_measure_reads_its_main_at_equal_depth_with_full_depth_beside():
    full = [{'sample': 'group', 'contrast': 'k vs w', 'd': 190, 'd_low': 150, 'd_high': 230}]
    drawn = [{'sample': 'x-equal-depth-s0', 'contrast': 'k vs w', 'd': 120, 'd_low': 90, 'd_high': 150}]
    jobs = [SimpleNamespace(label='group', error='', tables={})]
    eq = [SimpleNamespace(label='x-equal-depth-s0', error='', tables={})]
    record = _record({'column': 'd'}, methods=[rs.DEPTH_NOTE])
    items = rs.readings(record, full, jobs, equal=(drawn, eq))
    assert items[0]['rows'][0][1] == 120 and items[0]['depth'] == 'equal'
    assert items[-1]['name'] == 'd at full depth' and items[-1]['depth'] == 'full'
    plain = rs.readings(_record({'column': 'd'}), full, jobs, equal=(drawn, eq))
    assert plain[0]['rows'][0][1] == 190 and plain[-1]['name'] == 'd at equal depth'


def test_a_decision_parameter_given_at_its_default_is_still_printed():
    record = {'name': 'm', 'parameters': {'window': {'default': 500000, 'decision': 'which square'},
                                          'other': {'default': 1}}}
    out = rs.param_choices(record, {'window': 500000, 'other': 1}, {}, {'window': 500000, 'other': 1}, [])
    assert [c['text'] for c in out] == ['window = 500000 (your value, the default; a decision: hic describe m --detail)']
    out = rs.param_choices(record, {'window': 500000, 'other': 1}, {}, {}, [])
    assert [c['text'] for c in out] == ['window = 500000 (default; a decision: hic describe m --detail)']


def test_the_run_log_header_is_written_once(tmp_path):
    p = tmp_path / 'RUNLOG.md'
    runlog._start(p)
    with p.open('a') as h:            # a second call opened before the first wrote: its position is 0, the file is not
        runlog._start(p)
        h.write('1 line\n')
    runlog._start(p)
    assert p.read_text().count('# Run log') == 1


def test_block_draws_are_seeded_and_the_same_on_every_call():
    blocks = {f'c{i}': (i % 3 + 1, 2) for i in range(12)}
    assert bl.share_interval(blocks) == bl.share_interval(dict(blocks))
    assert bl.share_interval({'a': (1, 1), 'b': (2, 0)}) is None


# ------------------------------------------------------------------ one apart, the other within its interval

def test_one_apart_is_a_problem_only_where_the_two_values_differ():
    # CTCFKD AB_switch a: rho 0.065 apart from 0, given the baseline 0.0013 (p 0.53), outside the first's interval
    _, (p,) = _fork([{'md': 0.0652, 'md_block_low': 0.0164, 'md_block_high': 0.114, 'alt': 0.00129,
                      'alt_block_low': -0.021, 'alt_block_high': 0.0375}])
    assert 'a change apart from 0 under one of them only' in p['text'] and (p['n'], p['of']) == (1, 1)


def test_one_apart_with_each_value_inside_the_other_interval_is_said_on_the_fork_line_not_a_problem():
    # dlr_25000 HC-DIC: 0.054 by library pairs 0.030 to 0.079 against 0.057 by -0.32 to 0.44 (Gelman & Stern 2006)
    rows = [{'set': 'HC-DIC', 'md': 0.0543, 'md_low': 0.0299, 'md_high': 0.0787, 'alt': 0.057, 'alt_low': -0.322,
             'alt_high': 0.436}]
    items, problems = _fork(rows)
    assert not problems
    line = rs.reading_line(items[1])
    assert ('In 1 of 1 rows (set=HC-DIC) apart from 0 under the main reading only, the two agree within their intervals '
            '(not a difference between the readings)') in line, line
    # a true flip and a fork with no spread are unchanged
    assert _fork([dict(rows[0], alt=-0.2, alt_low=-0.3, alt_high=-0.1)])[1]
