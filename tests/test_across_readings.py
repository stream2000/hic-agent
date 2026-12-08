"""A reading along the values of one choice (`readings.across`): one section of the page, a row at each value of the
table's `by` column, the value the main reading uses marked; a row whose sign differs from the row at that value says so
in its third column, a fact and no fork. compare runs its design at every value and says the same. Synthetic rows only;
nothing here enters a job."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from hicrun import maps, result as rs


def _job(tmp_path, label, rows, table='by_flank'):
    path = Path(tmp_path) / f'{label}-{table}.tsv'
    cols = list(dict.fromkeys(c for r in rows for c in r))
    path.write_text('\t'.join(cols) + '\n' + ''.join('\t'.join(str(r.get(c, '')) for c in cols) + '\n' for r in rows))
    return SimpleNamespace(label=label, error='', tables={table: str(path)})


def _record(across, change=True, flank=20000, per='group'):
    return {'name': 'm', 'per': per, 'summary': {'table': 'summary', 'columns': ['change']},
            'outputs': {'summary': {}, 'by_flank': {}},
            'parameters': {'flank': {'default': flank, 'type': 'int', 'level': 'question', 'source': 's'}},
            'readings': {'change': change, 'main': {'column': 'change', 'answers': 'the change against the flanks'},
                         'across': [{'table': 'by_flank', 'column': 'change', 'by': 'flank', 'param': 'flank',
                                     'answers': 'the same change with the flanks at each width', **across}]}}


def _rows(values, spread=0.02):
    """One contrast row per flank width: {flank: change}."""
    return [{'contrast': 'KO vs WT', 'flank': f, 'change': v, 'change_low': v - spread, 'change_high': v + spread}
            for f, v in values.items()]


def _run(tmp_path, record, rows, params=None):
    jobs = [_job(tmp_path, 'group', rows)]
    items = rs.readings(record, [{'contrast': 'KO vs WT', 'change': 0.1}], jobs, params=params or {})
    return next(i for i in items if i['role'] == 'across')


def test_a_table_that_does_not_turn_gives_its_rows_and_no_fact(tmp_path):
    item = _run(tmp_path, _record({}), _rows({10000: 0.08, 20000: 0.1, 50000: 0.12}))
    assert rs.across_rows(item) == [('change at flank=10000', '0.08', 'interval 0.06 to 0.1'),
                                    ('change at flank=20000 (main)', '0.1', 'interval 0.08 to 0.12'),
                                    ('change at flank=50000', '0.12', 'interval 0.1 to 0.14')]


def test_a_row_of_the_other_sign_says_so_in_its_third_column(tmp_path):
    item = _run(tmp_path, _record({}), _rows({10000: 0.08, 20000: 0.1, 200000: -0.09}))
    rows = rs.across_rows(item)
    assert rows[2] == ('change at flank=200000', '-0.09', 'interval -0.11 to -0.07; opposite sign to flank=20000')
    assert 'opposite' not in rows[0][2] and 'opposite' not in rows[1][2]
    # a level (no change: true, no neutral:) has a sign that is no direction: nothing is said
    level = _run(tmp_path, _record({}, change=False), _rows({10000: 0.08, 20000: 0.1, 200000: -0.09}))
    assert not any('opposite' in third for _, _, third in rs.across_rows(level))


def test_the_call_value_of_the_parameter_picks_the_reference_rows(tmp_path):
    item = _run(tmp_path, _record({}), _rows({10000: 0.08, 20000: 0.1, 200000: -0.09}), params={'flank': 200000})
    assert item['ref'] == '200000'
    rows = rs.across_rows(item)
    assert rows[2][0] == 'change at flank=200000 (main)'
    assert [third.endswith('opposite sign to flank=200000') for _, _, third in rows] == [True, True, False]


def test_no_row_at_the_main_value_sets_nothing_against_it(tmp_path):
    item = _run(tmp_path, _record({}), _rows({10000: 0.08, 200000: -0.09}))
    rows = rs.across_rows(item)
    assert item['ref'] is None and not any('opposite' in third for _, _, third in rows)
    assert rows[-1][:2] == ("change at the main reading's value", 'no row at flank 20000 in by_flank table')


def test_a_per_sample_reading_gives_each_sample_at_each_value(tmp_path):
    """Rows of several samples at one value are read as the main reading reads them, each sample by name with its
    basis, not merged into a range; a sample with no value gives its reason (why_empty)."""
    record = {'name': 'm', 'per': 'sample', 'summary': {'table': 'counts', 'columns': ['n']},
              'outputs': {'counts': {}, 'by_cutoff': {}},
              'parameters': {'cut': {'default': None, 'type': 'float_or_null', 'level': 'question', 'source': 's'}},
              'readings': {'main': {'column': 'n', 'table': 'counts', 'answers': 'the count'},
                           'across': [{'table': 'by_cutoff', 'column': 'n', 'by': 'cut', 'param': 'cut',
                                       'basis': ['of'], 'why_empty': 'n_why_empty', 'answers': 'the count at each cut'}]}}
    counts = {'A1': ((0.2, 5), (0.4, 3), (0.8, 2)), 'B1': ((0.2, 7), (0.4, 4), (0.8, 1))}
    jobs = [_job(tmp_path, s, [{'cut': c, 'n': n, 'of': 6} for c, n in rows], 'by_cutoff') for s, rows in counts.items()]
    jobs.append(_job(tmp_path, 'C1', [{'cut': c, 'n': '', 'of': '', 'n_why_empty': 'no strengths below the calls'}
                                      for c in (0.2, 0.4, 0.8)], 'by_cutoff'))
    items = rs.readings(record, [{'sample': j.label, 'n': 1} for j in jobs], jobs, params={'cut': 0.4})
    rows = rs.across_rows(next(i for i in items if i['role'] == 'across'))
    assert rows == [('n at cut=0.2', 'A1 5 (of 6), B1 7 (of 6), C1 no value (no strengths below the calls)', ''),
                    ('n at cut=0.4 (main)', 'A1 3 (of 6), B1 4 (of 6), C1 no value (no strengths below the calls)', ''),
                    ('n at cut=0.8', 'A1 2 (of 6), B1 1 (of 6), C1 no value (no strengths below the calls)', '')]


def test_check_record_reads_across():
    record = _record({})
    record['_path'] = 'm.yaml'
    rs.check_record(record)
    bad = _record({'at': 1})
    with pytest.raises(rs.AssetError, match='one of param'):
        rs.check_record(bad)
    bad = _record({'param': 'nope'})
    with pytest.raises(rs.AssetError, match='not a parameter'):
        rs.check_record(bad)


# --------------------------------------------------------------------------------------------------------- compare

def _strength(tmp_path, monkeypatch, at_wide, wt_wide=1, main=None, wt_main=None):
    import hicrun
    from test_result_file import _fake, _record as record_of, _registry
    ds = _registry(tmp_path, n=3)
    record = record_of('cs', ['A'], parameters={'corner_fraction': {'default': 0.2, 'type': 'float',
                                                                    'level': 'convention', 'source': 's'}},
                       outputs={'summary': {'file': 'summary.tsv'},
                                'by_extent': {'file': 'by_extent.tsv', 'columns': {'corner_fraction': 'x', 'A': 'y'}}},
                       readings={'main': {'column': 'A', 'answers': 'the strength'},
                                 'across': [{'table': 'by_extent', 'column': 'A', 'by': 'corner_fraction',
                                             'param': 'corner_fraction', 'answers': 'the strength at each extent'}]})
    ko = lambda l: l.startswith('ko')
    _fake(tmp_path, monkeypatch, {'cs': record}, lambda m, l: {'A': 2 if ko(l) else 1},
          tables=lambda m, l: {'by_extent': [{'sample': l, 'corner_fraction': f, 'A': v}
                                             for f, v in ((0.1, 2 if ko(l) else 1), (0.2, (2 if main is None else main) if ko(l) else (1 if wt_main is None else wt_main)),
                                                          (0.4, at_wide if ko(l) else wt_wide))]})
    return hicrun, ds


def test_compare_runs_the_design_at_every_value_and_says_a_turn(tmp_path, monkeypatch):
    from test_result_file import _fake_compare_job
    from hicrun import api
    hicrun, ds = _strength(tmp_path, monkeypatch, at_wide=0)
    values = hicrun.measure('cs', ds)
    section = values.text.split('### A across corner_fraction (by_extent.tsv)\n', 1)[1].split('\n\n', 1)[0]
    assert '| A at corner_fraction=0.2 (main) |' in section and 'opposite' not in section     # levels: no sign
    _fake_compare_job(tmp_path, monkeypatch, ci={'A': (0.5, 1.5)})
    out = api.compare(values, ds, reference='wt')
    assert not out.problems and out.text.startswith('# compare A: ok')
    section = out.text.split('### A across corner_fraction (by_extent.tsv)\n', 1)[1].split('\n\n', 1)[0]
    rows = {x.split(' | ')[0][2:]: x for x in section.splitlines()[2:]}
    assert set(rows) == {'ko vs wt at corner_fraction=0.1', 'ko vs wt at corner_fraction=0.2 (main)',
                         'ko vs wt at corner_fraction=0.4'}
    assert rows['ko vs wt at corner_fraction=0.4'].endswith('| opposite sign to corner_fraction=0.2 |')
    assert 'opposite' not in rows['ko vs wt at corner_fraction=0.1']

def test_an_across_value_with_no_value_in_any_row_is_not_compared(tmp_path, monkeypatch):
    """A value of an across reading empty in every row (Q47: between_oe at band=all) is listed as not compared; the
    compare of the main reading still runs."""
    from test_result_file import _fake_compare_job
    from hicrun import api
    hicrun, ds = _strength(tmp_path, monkeypatch, at_wide='', wt_wide='')
    values = hicrun.measure('cs', ds)
    _fake_compare_job(tmp_path, monkeypatch, ci={'A': (0.5, 1.5)})
    out = api.compare(values, ds, reference='wt')
    assert out.text.startswith('# compare A:')
    assert out.not_compared.get('A across corner_fraction at corner_fraction=0.4') == 'empty in every row'
    assert '| A across corner_fraction at corner_fraction=0.4 | not compared: empty in every row |' in out.text
    assert '0.4' not in str(out.across.get('A across corner_fraction', {}).get('subs', {}).keys())


def test_an_empty_main_value_keeps_the_other_values(tmp_path, monkeypatch):
    """The main reading's value empty in every row (Q47: between_oe at band=all): the other values are still
    compared and printed, with no sign fact against the missing main value, and the empty one is said."""
    from test_result_file import _fake_compare_job
    from hicrun import api
    hicrun, ds = _strength(tmp_path, monkeypatch, at_wide=0, main='', wt_main='')
    values = hicrun.measure('cs', ds)
    _fake_compare_job(tmp_path, monkeypatch, ci={'A': (0.5, 1.5)})
    out = api.compare(values, ds, reference='wt')
    assert '| A across corner_fraction at corner_fraction=0.2 (main) | not compared: empty in every row |' in out.text
    section = out.text.split('### A across corner_fraction (by_extent.tsv)\n', 1)[1].split('\n\n', 1)[0]
    assert 'ko vs wt at corner_fraction=0.1' in section and 'ko vs wt at corner_fraction=0.4' in section
    assert 'opposite' not in section


# ---------------------------------------------------------------------------------------------- resolution problem

def _depth(res, share=None, size=None):
    return {'map_resolution_bp': res, 'fraction_enough_at_finest_examined': share, 'finest_examined_bp': size}


def test_a_map_with_no_size_that_passes_is_finer_not_unknown():
    from hicrun import api
    depth = {f'h{i}': _depth('', share, 40000) for i, share in enumerate((0.786, 0.706))}
    depth['m'] = _depth(100000, 0.9, 100000)
    finer, _ = maps.depth_status(depth, 40000, list(depth))
    p = maps.resolution_problem(depth, finer, 40000, 'd')
    assert (p['n'], p['of']) == (3, 3) and 'not known' not in p['text'] and set(p['items']) == {'m', 'h0', 'h1'}
    # a layer coarser than the size examined: not known (a coarser layer may pass)
    p = maps.resolution_problem({'h0': _depth('', 0.786, 40000)}, ['h0'], 100000, 'd')
    assert 'not known' in p['text'] and p['n'] == 1


def test_the_head_counts_the_maps_the_text_names_and_a_pile_up_says_it_pools():
    from hicrun import api
    depth = {'a': _depth(100000), 'b': _depth(5000), 'c': _depth('')}
    p = maps.resolution_problem(depth, ['a', 'c'], 10000, 'd', pooled=('n_eligible', ['3000', '3200']))
    assert (p['n'], p['items']) == (1, ['a']) and 'set against no map resolution for c' in p['text']
    assert 'This measure averages 3,000 to 3,200 windows a row (n_eligible)' in p['text']
    assert p['action'].startswith('compare over the replicate maps gives the range of the averaged value')
    assert 'at bins coarser than the features read at 10 kb' in p['action']


def test_merged_problems_keep_the_text_of_the_larger_count():
    two = rs.problem('resolution', 'map resolution', 'finer than 2 of 14', n=2, of=14, unit='maps', items=['a', 'b'])
    all14 = rs.problem('resolution', 'map resolution', 'finer than 14 of 14', n=14, of=14, unit='maps',
                       items=list('abcdefghijklmn'), source='the equal-depth branch')
    (m,) = rs.merge([two, all14])
    assert m['n'] == 14 and m['text'] == 'finer than 14 of 14'


def test_the_definition_page_prints_an_across_reading():
    import importlib
    describe = importlib.import_module('hicrun.describe')
    record = _record({'where': {'reading': 'vs_flanks'}})
    record['outputs']['by_flank'] = {'file': 'by_flank.tsv'}
    text = ' '.join(' '.join(describe.reading_lines(record)).split())
    assert "Read along flank: change in by_flank.tsv (rows reading=vs_flanks): the same change" in text \
        and "one row per value of the choice in its table, the call's value marked" in text
