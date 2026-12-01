"""A fork reads otherwise than its base not only by sign: one finds a value where the other finds none (presence); the
rows of a `ranks` reading come in the other order, each order set apart by the call's own evidence (intervals that do
not overlap, or the reading's declared test); a fork whose sign reads the other way (`sense: opposite`) is set against
its base after turning its sign; a difference under the reading's `least_difference` is no direction. The main
reading on maps drawn to equal depth is one more fork, by depth. An input made by an earlier call says which call it
comes from. Synthetic rows only; nothing here enters a job."""
from types import SimpleNamespace

import hicrun
from hicrun import api, config, result as rs

from test_problems_runlog import _up_down


def _record(main, beside, change=False, per='sample'):
    return {'name': 'm', 'per': per, 'summary': {'table': 'summary', 'columns': []},
            'readings': {'change': change, 'main': {'answers': 'main', **main},
                         'beside': [{'answers': 'other', 'differs_by': 'the choice', **b} for b in beside]}}


def _run(record, rows, equal=None):
    items = rs.readings(record, rows, [], equal=equal)
    return items, rs.flipped_problems(record, items)


# ------------------------------------------------------------------------------------------------------- presence

def test_one_reading_finds_a_value_where_the_other_finds_none():
    record = _record({'column': 'ps_max_balanced_bp'},
                     [{'column': 'ps_max_raw_bp', 'differs_by': 'balanced or raw counts'}])
    rows = [{'sample': 't15', 'ps_max_balanced_bp': '', 'ps_max_raw_bp': 3550000},
            {'sample': 't60', 'ps_max_balanced_bp': 8400000, 'ps_max_raw_bp': 8430000}]
    items, (p,) = _run(record, rows)
    assert p['kind'] == 'depends on choice' and (p['n'], p['of'], p['items']) == (1, 2, ['t15'])
    assert 'a value under one and none under the other in 1 of 2 rows' in p['text']
    assert 't15 no value (empty in values.tsv) against 3.55e+06' in p['text']
    assert p['means'].startswith('whether a value is found there depends on balanced or raw counts')


def test_a_reading_with_no_value_on_any_row_was_not_made_and_is_no_presence_fork():
    record = _record({'column': 'A'}, [{'column': 'B'}])
    rows = [{'sample': 's1', 'A': 0.4, 'B': ''}, {'sample': 's2', 'A': 0.5, 'B': ''}]
    assert not _run(record, rows)[1]
    # both found, or a row missing from one table (a failed job): no fork either
    assert not _run(record, [{'sample': 's1', 'A': 0.4, 'B': 0.3}, {'sample': 's2', 'A': 0.5}])[1]


# ----------------------------------------------------------------------------------------------------------- rank

def _ranked(alt, test=None, alt_spread=0.05):
    main = {'column': 'share', 'ranks': 'set', **({'test': test} if test else {})}
    record = _record(main, [{'column': 'alt'}])
    rows = [{'set': 'HC', 'share': 0.5, 'share_low': 0.45, 'share_high': 0.55,
             'alt': alt[0], 'alt_low': alt[0] - alt_spread, 'alt_high': alt[0] + alt_spread},
            {'set': 'LC', 'share': 0.2, 'share_low': 0.15, 'share_high': 0.25,
             'alt': alt[1], 'alt_low': alt[1] - alt_spread, 'alt_high': alt[1] + alt_spread}]
    return _run(record, rows)


def test_rows_in_the_other_order_with_both_orders_apart_is_a_fork_of_order():
    items, (p,) = _ranked((0.1, 0.4))
    assert 'the rows ordered by set the other way in 1 of 1 pairs, both apart' in p['text']
    assert 'set=HC above set=LC under share (0.5 against 0.2; intervals apart, apart) and below under alt' in p['text']
    assert p['unit'] == 'pairs' and p['means'].startswith('the order depends on the choice')
    assert 'Order by set: set=HC above set=LC (intervals apart)' in rs.reading_line(items[0])


def test_an_order_under_one_choice_and_none_under_the_other_and_none_under_both():
    _, (p,) = _ranked((0.25, 0.3), alt_spread=0.1)              # alt: the other way, intervals overlap
    # the side not apart is named with its values, not read as ordered the other way
    assert 'pairs ordered under one choice only' in p['text'] and 'the other way' not in p['text']
    assert 'set=HC above set=LC under share' in p['text'] and 'not apart under alt (0.25 against 0.3' in p['text']
    assert not _ranked((0.5, 0.2))[1]                          # same order: no fork
    record = _record({'column': 'share', 'ranks': 'set'}, [{'column': 'alt'}])
    rows = [{'set': 'HC', 'share': 0.3, 'share_low': 0.1, 'share_high': 0.5, 'alt': 0.1, 'alt_low': 0, 'alt_high': 0.5},
            {'set': 'LC', 'share': 0.2, 'share_low': 0.1, 'share_high': 0.4, 'alt': 0.3, 'alt_low': 0, 'alt_high': 0.5}]
    assert not _run(record, rows)[1]                           # apart under neither: no fork, no order


def test_a_declared_test_of_rows_is_a_description_without_blocks():
    # Fisher of two shares counts the items as independent units; without test.blocks it orders nothing
    record = _record({'column': 'share', 'ranks': 'site_set', 'test': {'rows': {'count': 'n_at', 'total': 'n'}}}, [])
    rows = [{'site_set': 'HC', 'share': 0.5, 'n_at': 1, 'n': 2}, {'site_set': 'LC', 'share': 0.0, 'n_at': 0, 'n': 2}]
    items, problems = _run(record, rows)
    line = rs.reading_line(items[0])
    assert not problems and 'Order by site_set: site_set=HC, site_set=LC not apart (Fisher p=1 not under 0.05 even with the items as independent)' in line
    many = [dict(rows[0], share=0.5, n_at=50, n=100), dict(rows[1], share=0.1, n_at=10, n=100)]
    assert 'site_set=HC, site_set=LC not apart (Fisher p=5.55e-10)' in rs.reading_line(_run(record, many)[0][0])
    counts = _record({'column': 'n_only', 'ranks': 'class', 'test': {'rows': {'count': 'n_only'}}}, [])
    near = [{'class': 'A', 'n_only': 7}, {'class': 'B', 'n_only': 3}]
    assert 'not apart (binomial p=0.344 not under 0.05 even' in rs.reading_line(_run(counts, near)[0][0])


def test_rows_that_only_follow_the_ranked_column_do_not_split_the_pairs():
    # one sample per stage: the sample follows the stage; two samples of one stage are replicates, not ranked here
    record = _record({'column': 'v', 'ranks': 'condition'}, [])
    rows = [{'sample': 'g2', 'condition': 'G2', 'v': 2.0, 'v_low': 1.9, 'v_high': 2.1},
            {'sample': 'm5', 'condition': 'M5', 'v': 1.0, 'v_low': 0.9, 'v_high': 1.1}]
    assert 'condition=G2 above condition=M5' in rs.reading_line(_run(record, rows)[0][0])
    reps = rows + [{'sample': 'm5b', 'condition': 'M5', 'v': 1.2, 'v_low': 1.1, 'v_high': 1.3}]
    assert 'Order by' not in rs.reading_line(_run(record, reps)[0][0])


# ---------------------------------------------------------------------------------------------------------- sense

def test_a_fork_whose_sign_reads_the_other_way_is_aligned_before_its_direction_is_set_against():
    def run(alt, sense='opposite'):
        record = _record({'column': 'slope_change'}, [{'column': 'ratio_change', 'sense': sense}], change=True)
        rows = [{'sample': 'm10', 'slope_change': 0.8, 'slope_change_low': 0.6, 'slope_change_high': 1.0,
                 'ratio_change': alt, 'ratio_change_low': alt - 0.05, 'ratio_change_high': alt + 0.05}]
        return _run(record, rows)
    items, problems = run(-0.12)                       # flatter near slope, lower far/near ratio: the same direction
    assert not problems and (items[1]['agree'], items[1]['of']) == (1, 1)
    assert 'Same direction as the main reading in 1 of 1 (its sign reads the other way)' in rs.reading_line(items[1])
    (p,) = run(0.12)[1]
    assert 'point opposite ways (the sign of ratio_change reads the other way' in p['text']
    assert run(-0.12, sense='same')[1]                 # undeclared: read as it is, a flip of sign


def test_compare_turns_the_sign_of_a_fork_that_reads_the_other_way(tmp_path, monkeypatch):
    from test_result_file import _fake, _fake_compare_job, _record as record_of, _registry
    ds = _registry(tmp_path, n=3)
    record = record_of('frac', ['A', 'B'], readings={'main': {'column': 'A', 'answers': 'a'},
                                                     'beside': [{'column': 'B', 'answers': 'b', 'differs_by': 'x',
                                                                 'sense': 'opposite'}]})
    _fake(tmp_path, monkeypatch, {'frac': record},
          lambda m, l: {'A': 1.0 if l.startswith('ko') else 0.0, 'B': -1.0 if l.startswith('ko') else 0.0})
    values = hicrun.measure('frac', ds)
    ci = {'A': (0.5, 1.5), 'B': (-1.5, -0.5)}
    _fake_compare_job(tmp_path, monkeypatch, ci=ci)
    out = api.compare(values, ds, reference='wt')
    assert not [x for x in out.problems if x['kind'] == 'depends on choice']
    record['readings']['beside'][0]['sense'] = 'same'
    again = api.compare(values, ds, reference='wt', label='again')
    assert [x for x in again.problems if x['kind'] == 'depends on choice']


# ---------------------------------------------------------------------------------------------- least difference

def test_a_difference_under_the_least_difference_is_no_direction():
    def run(main, alt, least='bin_size'):
        record = _record({'column': 'd', 'least_difference': least}, [{'column': 'e', 'least_difference': least}],
                         change=True)
        rows = [{'sample': 's', 'bin_size': 25000, 'd': main, 'd_low': main - 5000, 'd_high': main + 5000,
                 'e': alt, 'e_low': alt - 5000, 'e_high': alt + 5000}]
        return _run(record, rows)
    assert not run(10000, -10000)[1]                   # both apart from 0 by interval, both under one bin
    assert run(10000, -10000, least=None)[1]           # undeclared: a flip
    (p,) = run(50000, -10000)[1]                       # one bin and more against under one bin
    assert 'a change apart from 0 under one of them only' in p['text']
    assert 'within the least difference 2.5e+04 (bin_size)' in p['text']
    assert run(50000, -30000, least=25000)[1][0]['text'].count('opposite signs') == 1
    # two rows nearer than the least difference are not apart
    record = _record({'column': 'v', 'ranks': 'set', 'least_difference': 25000}, [])
    rows = [{'set': 'a', 'v': 100000, 'v_low': 99000, 'v_high': 101000}, {'set': 'b', 'v': 90000, 'v_low': 89000,
                                                                          'v_high': 91000}]
    assert 'not apart (difference within the least difference 2.5e+04)' in rs.reading_line(_run(record, rows)[0][0])


def test_a_declared_p_sets_a_count_difference_apart_from_0_and_a_binomial_only_describes():
    row = {'d': 4, 'a': 5, 'b': 1, 'p': 0.2}
    # the exact binomial takes the items as independent units: a description, no verdict without blocks
    # the exact binomial takes the items as independent units: above 0.05 not apart even so, under it a
    # description that sets nothing apart without blocks
    assert rs.separated(row, 'd', {'test': {'binomial': ['a', 'b']}}) is False
    assert rs.separated(dict(row, a=12, b=1), 'd', {'test': {'binomial': ['a', 'b']}}) is None
    assert rs.separated(row, 'd', {'test': {'p': 'p'}}) is False and rs.separated(dict(row, p=0.01), 'd', {'test': {'p': 'p'}})
    assert 'binomial p=0.219' in rs.spread_text(row, 'd', {'test': {'binomial': ['a', 'b']}})
    assert rs.separated(row, 'd', {'test': {'binomial': ['x', 'b']}}) is None           # no counts: no evidence


# ---------------------------------------------------------------------------------------------------- equal depth

def test_the_main_reading_at_equal_depth_is_set_against_it_as_a_fork_by_depth():
    record = _record({'column': 'only_A_minus_only_B'}, [], per='group')
    full = [{'sample': 'group', 'contrast': 'TNF vs Unst', 'only_A_minus_only_B': 7, 'block_low': 2, 'block_high': 12}]
    drawn = [{'sample': 'x-equal-depth-s0', 'contrast': 'TNF vs Unst', 'only_A_minus_only_B': -19, 'block_low': -30,
              'block_high': -8}]
    jobs = [SimpleNamespace(label='group', error='', tables={})]
    eq_jobs = [SimpleNamespace(label='x-equal-depth-s0', error='', tables={})]
    items = rs.readings(record, full, jobs, equal=(drawn, eq_jobs))
    (p,) = rs.flipped_problems(record, items)
    assert items[-1]['equal'] and p['object'] == 'only_A_minus_only_B at equal depth'
    assert 'opposite signs in 1 of 1' in p['text'] and p['means'].startswith('the direction depends on depth')
    same = [dict(drawn[0], only_A_minus_only_B=5, block_low=1, block_high=9)]
    assert not rs.flipped_problems(record, rs.readings(record, full, jobs, equal=(same, eq_jobs)))
    # a group job's one row is named by what it is, not by its tag
    assert rs.reading_line(items[0]).startswith('only_A_minus_only_B (values.tsv): contrast=TNF vs Unst 7')


# ---------------------------------------------------------------------------------------------- input from a call

def test_an_input_made_by_an_earlier_call_says_which_call(tmp_path, monkeypatch):
    ds = _up_down(tmp_path, monkeypatch, lambda m, l: 0)
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    e1 = hicrun.measure('up', ds, resolution=10000)
    s = hicrun.measure('down', ds, track=e1)
    assert "- track from call 1 (up; resolution=10000)" in s.text
    table = str(e1.tables('summary')['wt0'])                 # a table of that call's jobs, given as a path
    t = hicrun.measure('down', ds, track=table, label='by_path')
    assert "- track from call 1 (up; resolution=10000)" in t.text
    other = tmp_path / 'mine.tsv'
    other.write_text('x\n')
    u = hicrun.measure('down', ds, track=str(other), label='own')
    assert 'track from' not in u.text


# ------------------------------------------------------------------------------------------- definition fields

def test_the_definition_accepts_the_fields_that_set_readings_against_each_other():
    import pytest
    record = {'name': 'm', '_path': 'm.yaml', 'summary': {'table': 'summary', 'columns': ['share', 'alt']},
              'outputs': {'summary': {'file': 'summary.tsv'}},
              'readings': {'main': {'column': 'share', 'answers': 'a', 'ranks': 'set', 'least_difference': 'bin_size',
                                    'test': {'rows': {'count': 'n_at', 'total': 'n'}}},
                           'beside': [{'column': 'alt', 'answers': 'b', 'differs_by': 'x', 'sense': 'opposite',
                                       'test': {'binomial': ['n_a', 'n_b']}}]}}
    rs.check_record(record)
    record['readings']['beside'][0]['ranked'] = 'set'          # a misspelt key is still refused
    with pytest.raises(rs.AssetError, match='unknown keys'):
        rs.check_record(record)


def test_compare_reads_the_main_reading_at_equal_depth_as_the_measure_does_with_full_depth_beside(tmp_path, monkeypatch):
    import csv as _csv
    from test_result_file import _fake_compare_job, _registry
    ds = _registry(tmp_path, n=3)
    monkeypatch.setattr(config, 'work', lambda: tmp_path / 'work')
    calls = _fake_compare_job(tmp_path, monkeypatch, ci={'n_equal_depth': (-30, -10), 'n': (5, 15)})

    def result(methods, label):
        record = {'name': 'counts', 'per': 'sample', 'methods': methods, 'summary': {'table': 'summary', 'columns': []},
                  'readings': {'main': {'column': 'n', 'answers': 'calls'},
                               'beside': [{'column': 'm', 'answers': 'per Mb', 'differs_by': 'the span'}]}}
        folder = tmp_path / label
        folder.mkdir()
        with (folder / 'values.tsv').open('w', newline='') as h:     # ko calls more at full depth, fewer when drawn
            w = _csv.writer(h, delimiter='\t')
            w.writerow(['sample', 'condition', 'n', 'm', 'n_equal_depth', 'm_equal_depth'])
            for s in ds.samples():
                ko = s.condition == 'ko'
                w.writerow([s.name, s.condition, 110 if ko else 100, 2, 80 if ko else 100, 1 if ko else 2])
        return api.MeasureResult('counts', record, {}, {}, {}, folder, ds)

    out = api.compare(result([rs.DEPTH_NOTE], 'drawn'), ds, reference='wt')
    assert out.design['value'] == 'n_equal_depth' and calls == ['n_equal_depth', 'm_equal_depth', 'n']
    assert set(out.beside) == {'m at equal depth', 'n at full depth'}
    assert "value = 'n_equal_depth' (the main reading of counts, on the maps drawn to equal depth" in out.text
    # the flip by depth is the beside line's fact, not a problem (the measure's own depth fork is carried)
    assert not [p for p in out.problems if p['kind'] == 'depends on choice']
    assert ('beside n at full depth (differs by depth: full-depth maps or maps drawn to equal depth (depth_draws)): '
            'effect 10' in out.text and 'opposite sign' in out.text.split('beside n at full depth')[1].splitlines()[0])
    del calls[:]
    full = api.compare(result([rs.DEPTH_NOTE], 'full'), ds, value='n', reference='wt', label='full')
    assert calls == ['n', 'm', 'n_equal_depth'] and set(full.beside) == {'m', 'n at equal depth'}
    del calls[:]
    ratio = api.compare(result([], 'ratio'), ds, reference='wt', label='ratio')    # no depth note: full depth main
    assert ratio.design['value'] == 'n' and 'n at equal depth' in ratio.beside


def test_a_beside_line_sets_no_sign_against_a_contrast_with_no_effect(tmp_path, monkeypatch):
    import csv as _csv
    from test_result_file import _fake_compare_job, _registry
    ds = _registry(tmp_path, n=3)
    monkeypatch.setattr(config, 'work', lambda: tmp_path / 'work')
    _fake_compare_job(tmp_path, monkeypatch)
    record = {'name': 'counts', 'per': 'sample', 'methods': [rs.DEPTH_NOTE], 'summary': {'table': 'summary', 'columns': []},
              'readings': {'main': {'column': 'n', 'answers': 'calls'}}}
    folder = tmp_path / 'r'
    folder.mkdir()
    with (folder / 'values.tsv').open('w', newline='') as h:        # the drawn ko maps called nothing usable
        w = _csv.writer(h, delimiter='\t')
        w.writerow(['sample', 'condition', 'n', 'n_equal_depth'])
        for s in ds.samples():
            w.writerow([s.name, s.condition, 110 if s.condition == 'ko' else 100, '' if s.condition == 'ko' else 90])
    monkeypatch.setattr(api, 'run_job', _no_effect_job(tmp_path))
    out = api.compare(api.MeasureResult('counts', record, {}, {}, {}, folder, ds), ds, reference='wt')
    line = next(l for l in out.text.splitlines() if l.startswith('  beside n at full depth'))
    assert 'sign' not in line, line


def _no_effect_job(tmp_path):
    from hicrun.run import JobResult
    n = []

    def job(measure, label, recipe, inputs, params, refs, cores=1, context=None):
        rows = [r for r in inputs['rows'] if r['value'] == r['value']]
        effect = '' if {r['condition'] for r in rows} != {'wt', 'ko'} else 10
        n.append(1)
        folder = tmp_path / 'cmp-none' / str(len(n))
        folder.mkdir(parents=True)
        (folder / 'comparison.tsv').write_text('contrast\ttest\tprimary\teffect\tp\tp_floor\tq_bh\n'
                                               f'ko vs wt\trank_sum\tTrue\t{effect}\t\t\t\n')
        (folder / 'units.tsv').write_text('unit\tvalue\n')
        return JobResult(label, folder, {'comparison': str(folder / 'comparison.tsv'),
                                         'units': str(folder / 'units.tsv')}, {}, {}, [], 0, False)
    return job
