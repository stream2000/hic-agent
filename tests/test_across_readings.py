"""A reading along the values of one choice (`readings.across`): the rows at each value of the table's
`by` column are set against the rows at the value the main reading uses, as a fork is set against its base; a table
that turns at one value raises one 'depends on choice' with every value's numbers, a table that does not turn gives
one Result line. The four rules of what enters Problems as a fork (`admit`): a sign turn between values that hold 0,
a cell empty by definition, a pair of conditions of no common registered batch, a declared problem met by a
parameter's value (a decision not set). Synthetic rows only; nothing here enters a job."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from hicrun import result as rs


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


def _run(tmp_path, record, rows, params=None, batch_of=None):
    jobs = [_job(tmp_path, 'group', rows)]
    items = rs.readings(record, [{'contrast': 'KO vs WT', 'change': 0.1}], jobs, params=params or {}, batch_of=batch_of)
    across = next(i for i in items if i['role'] == 'across')
    return across, rs.across_problems(record, items)


def test_a_table_that_does_not_turn_gives_one_result_line_and_no_problem(tmp_path):
    item, problems = _run(tmp_path, _record({}), _rows({10000: 0.08, 20000: 0.1, 50000: 0.12}))
    assert not problems
    line = rs.across_line(item)
    assert line.startswith('change across flank (by_flank table, change; the main reading uses flank 20000): 10000 0.08')
    assert '20000 (main) 0.1' in line and 'Same sign as at flank 20000 in every row at 2 of 2 values' in line
    assert 'differs at' not in line


def test_a_table_that_turns_at_one_value_raises_one_fork_with_every_value(tmp_path):
    item, (p,) = _run(tmp_path, _record({}), _rows({10000: 0.08, 20000: 0.1, 200000: -0.09}))
    assert p['kind'] == 'depends on choice' and p['object'] == 'change across flank'
    assert (p['n'], p['of'], p['unit'], p['items']) == (1, 2, 'values', ['flank=200000'])
    assert 'opposite signs, both apart from 0 against flank 20000 at 1 of 2 values (200000: 1 of 1 rows)' in p['text']
    # every value of the row that turns, the main one marked, with its interval
    assert 'KO vs WT at 10000 0.08 (interval 0.06 to 0.1), at 20000 (main) 0.1' in p['text'] and 'at 200000 -0.09' in p['text']
    assert p['means'].startswith('the direction depends on flank')
    assert 'give the value of flank the question asks for' in p['action']
    assert p['fork']['reading'] == 'change across flank' and ('opposite signs', 1, 2, 'values') in p['fork']['kinds']
    assert 'differs at 200000 (a fork below)' in rs.across_line(item)


def test_the_call_value_of_the_parameter_picks_the_reference_rows(tmp_path):
    item, (p,) = _run(tmp_path, _record({}), _rows({10000: 0.08, 20000: 0.1, 200000: -0.09}), params={'flank': 200000})
    assert item['ref'] == '200000'
    assert p['n'] == 2 and 'against flank 200000 at 2 of 2 values' in p['text']


def test_no_row_at_the_main_value_sets_nothing_against_it(tmp_path):
    item, problems = _run(tmp_path, _record({}), _rows({10000: 0.08, 200000: -0.09}))
    assert not problems and item['ref'] is None
    assert "No row at the main reading's value (flank 20000)" in rs.across_line(item)


def test_a_sign_turn_where_neither_value_is_apart_from_0_is_no_fork(tmp_path):
    rows = _rows({10000: 0.01, 20000: 0.01, 200000: -0.01}, spread=0.05)
    assert not _run(tmp_path, _record({}), rows)[1]


def test_a_level_with_no_spread_is_set_against_by_presence_only(tmp_path):
    rows = [{'sample': s, 'flank': f, 'change': v} for s in ('a', 'b') for f, v in ((10000, 1.2), (20000, 1.1))]
    item, problems = _run(tmp_path, _record({}, change=False, per='sample'), rows)
    assert not problems and not item['signed']
    line = rs.across_line(item)
    assert 'compare sets the effect at each value' in line
    # the order of the rows is not set against without ranks: the line does not claim it (per group the same)
    assert 'in presence;' in line and 'presence or order' not in line
    item, _ = _run(tmp_path, _record({}, change=False, per='group'), rows)
    assert 'in presence; a level per sample has no direction here and no order of conditions' in rs.across_line(item)


def _per_sample(tmp_path, by_sample, conditions):
    """A level read per sample (no direction, no spread): one job a sample, rows {class, mask: level}."""
    record = {'name': 'm', 'per': 'sample', 'summary': {'table': 'summary', 'columns': ['oe']},
              'outputs': {'summary': {}, 'by_mask': {}},
              'parameters': {'mask': {'default': 'each', 'type': 'str', 'level': 'question', 'source': 's'}},
              'readings': {'main': {'column': 'oe', 'answers': 'the level of each class'},
                           'across': [{'table': 'by_mask', 'column': 'oe', 'by': 'mask', 'param': 'mask',
                                       'answers': 'the level with the mask at each choice'}]}}
    jobs = [_job(tmp_path, s, [{'mask': m, 'class': c, 'oe': v} for (c, m), v in rows.items()], 'by_mask')
            for s, rows in by_sample.items()]
    values = [{'sample': s, 'condition': conditions[s], 'class': c, 'oe': v}
              for s, rows in by_sample.items() for (c, m), v in rows.items() if m == 'each']
    items = rs.readings(record, values, jobs, params={})
    return next(i for i in items if i['role'] == 'across'), rs.across_problems(record, items)


def test_a_level_per_sample_is_set_against_by_the_order_of_its_conditions_within_each_group(tmp_path):
    # trans: KO below WT with the mask each, above with the mask common; cis keeps its order. Neither side has a spread
    # (one sample a condition): the turn is a fact of the Result line with both numbers, no problem
    item, problems = _per_sample(tmp_path, {
        'w': {('trans', 'each'): 9.9, ('trans', 'common'): 10.0, ('cis', 'each'): 1.05, ('cis', 'common'): 1.06},
        'k': {('trans', 'each'): 9.5, ('trans', 'common'): 10.4, ('cis', 'each'): 0.95, ('cis', 'common'): 0.96}},
        {'w': 'WT', 'k': 'KO'})
    assert not item['signed'] and item['rank_by'] == 'condition' and problems == []
    line = rs.across_line(item)
    assert 'Order of condition within each group as at mask each: common in 1 of 2 pairs' in line
    assert '(a fork below)' not in line and 'No value differs' not in line
    assert ('turns at common of 1 values against mask each where this call gives no spread on either side: the order '
            'of condition: class=trans: condition=KO below condition=WT at each (main) (9.5, 9.9), above at common '
            '(10.4, 10)') in line, line
    assert 'cis' not in line.split('the order of condition:')[1]


def test_a_level_per_sample_whose_order_holds_says_presence_or_order(tmp_path):
    item, problems = _per_sample(tmp_path, {
        'w': {('trans', 'each'): 9.9, ('trans', 'common'): 10.0},
        'k': {('trans', 'each'): 9.5, ('trans', 'common'): 9.6}}, {'w': 'WT', 'k': 'KO'})
    assert not problems
    line = rs.across_line(item)
    assert 'Order of condition within each group as at mask each: common in 1 of 1 pairs' in line and 'No value differs from mask each in presence or order' in line


def test_a_level_per_sample_of_one_condition_is_set_against_by_presence_only(tmp_path):
    item, problems = _per_sample(tmp_path, {
        'w': {('trans', 'each'): 9.9, ('trans', 'common'): 10.0},
        'k': {('trans', 'each'): 9.5, ('trans', 'common'): 10.4}}, {'w': 'WT', 'k': 'WT'})
    assert not problems and not item['ranked']
    assert 'in presence; a level per sample has no direction here' in rs.across_line(item)


def test_a_cell_empty_by_definition_is_no_value_not_found(tmp_path):
    rows = [{'contrast': 'cis', 'kind': 'cis', 'flank': 20000, 'change': 0.1},
            {'contrast': 'trans', 'kind': 'trans', 'flank': 20000, 'change': 0.2},
            {'contrast': 'cis', 'kind': 'cis', 'flank': 50000, 'change': 0.1},
            {'contrast': 'trans', 'kind': 'trans', 'flank': 50000, 'change': ''}]
    assert _run(tmp_path, _record({}, change=False), rows)[1]          # found under one only
    assert not _run(tmp_path, _record({'defined_where': {'kind': 'cis'}}, change=False), rows)[1]


# ------------------------------------------------------------------------------------------------------- admission

def test_admit_sign():
    assert rs.admit('sign', values=[(0.2, True), (-0.3, True)]) == 'opposite signs'
    assert rs.admit('sign', values=[(0.2, True), (0.1, False)]) == 'apart under one only'
    assert rs.admit('sign', values=[(0.2, None), (-0.1, None)]) == 'signs differ, no spread'
    assert rs.admit('sign', values=[(0.02, False), (-0.01, False)]) is None          # both hold 0
    assert rs.admit('sign', values=[(0.02, False), (-0.01, None)]) is None
    assert rs.admit('sign', values=[(0.2, True), (0.3, True)]) is None
    assert rs.admit('sign', values=[(0.2, True), (0.1, True), (-0.4, True)]) == 'opposite signs'
    with pytest.raises(ValueError):
        rs.admit('other')


def test_admit_empty():
    reading = {'defined_where': {'kind': 'cis'}, 'why_empty': 'why'}
    assert rs.admit('empty', row={'kind': 'cis'}, reading=reading)
    assert not rs.admit('empty', row={'kind': 'trans'}, reading=reading)
    assert not rs.admit('empty', row={'kind': 'cis', 'why': 'no pixels'}, reading=reading)
    assert not rs.admit('empty', row={'kind': 'cis', 'not_evaluable': 'edge'}, reading=reading)


def test_admit_order_within_registered_batches():
    batch_of = {'t0': {'b1'}, 't15': {'b1'}, 'sorted': {'b2'}, 'mixed': {'b1', 'b2'}}
    assert rs.admit('order', x='t0', y='t15', batch_of=batch_of)
    assert not rs.admit('order', x='t15', y='sorted', batch_of=batch_of)
    assert rs.admit('order', x='mixed', y='sorted', batch_of=batch_of)
    assert rs.admit('order', x='t15', y='unregistered', batch_of=batch_of)
    assert rs.admit('order', x='t15', y='sorted', batch_of=None)


def test_batches_of_needs_two_batches():
    s = lambda name, cond, b: SimpleNamespace(name=name, condition=cond, stratum=lambda f, b=b: b)
    assert rs.batches_of([s('a', 'x', 'b1'), s('b', 'y', 'b1')]) == {}
    got = rs.batches_of([s('a', 'x', 'b1'), s('b', 'y', 'b2')])
    assert got['x'] == {'b1'} and got['b'] == {'b2'}


def test_pairs_of_ranked_conditions_across_batches_are_not_ordered():
    record = {'name': 'm', 'per': 'group', 'summary': {'table': 'summary', 'columns': []},
              'readings': {'main': {'column': 'v', 'ranks': 'condition', 'answers': 'a level'}}}
    rows = [{'condition': c, 'v': v, 'v_low': v - 0.01, 'v_high': v + 0.01}
            for c, v in (('t0', 0.1), ('t15', 0.3), ('sorted', 0.5))]
    (item,) = rs.readings(record, rows, [], batch_of={'t0': {'b1'}, 't15': {'b1'}, 'sorted': {'b2'}})
    assert [(x, y) for _, x, y, *_ in item['order']] == [('t0', 't15')] and item['cross_batch'] == 2
    assert '2 pairs of rows in no common registered batch are not ordered' in rs.reading_line(item)
    (item,) = rs.readings(record, rows, [])
    assert len(item['order']) == 3


def test_a_declared_fork_met_by_a_parameter_value_is_a_decision_not_set():
    record = {'name': 'm', 'parameters': {'band': {'default': None}},
              'problems': [{'kind': 'depends on choice', 'when': 'band == None and band_high_bp > 1000000',
                            'object': 'amplitude band', 'facts': ['band_high_bp'], 'means': 'the band averages far bins.',
                            'action': 'give band=[low, high]'},
                           {'kind': 'validity', 'when': 'band_high_bp > 1000000', 'object': 'wide',
                            'means': 'm', 'action': 'a'}]}
    choices = []
    problems = rs.declared_problems(record, [{'sample': 's', 'band_high_bp': 3000000}], {'band': None},
                                    choices=choices)
    assert [p['kind'] for p in problems] == ['validity']
    (c,) = choices
    assert c['param'] == 'band' and c['text'].startswith('band = None, a decision not set: amplitude band')
    assert 'band_high_bp 3e+06' in c['text'] and c['text'].endswith('-> give band=[low, high]')
    merged = rs.with_unset([{'param': 'band', 'text': 'band = None (default; a decision)'}], choices)
    assert merged[0]['text'].startswith('band = None (default; a decision); a decision not set: amplitude band')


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

def _strength(tmp_path, monkeypatch, at_wide):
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
                                             for f, v in ((0.1, 2 if ko(l) else 1), (0.2, 2 if ko(l) else 1),
                                                          (0.4, at_wide if ko(l) else 1))]})
    return hicrun, ds


def test_compare_runs_the_design_at_every_value_and_says_a_turn(tmp_path, monkeypatch):
    from test_result_file import _fake_compare_job
    from hicrun import api
    hicrun, ds = _strength(tmp_path, monkeypatch, at_wide=0)
    values = hicrun.measure('cs', ds)
    (line,) = [x for x in values.text.splitlines() if x.startswith('Across: ')]
    # the measure orders the conditions within each value (no spread); compare reads the effect with its interval
    assert 'Order of condition within each group as at corner_fraction 0.2: 0.1 in 1 of 1 pairs; 0.4 in 0 of 1 pairs' in line
    assert ('turns at 0.4 of 2 values against corner_fraction 0.2 where this call gives no spread on either side'
            in line) and '(a fork below)' not in line, line
    _fake_compare_job(tmp_path, monkeypatch, ci={'A': (0.5, 1.5)})
    out = api.compare(values, ds, reference='wt')
    (p,) = [x for x in out.problems if x['kind'] == 'depends on choice']
    assert p['object'] == 'A across corner_fraction' and (p['n'], p['of'], p['items']) == (1, 2, ['corner_fraction=0.4'])
    assert 'opposite signs, both apart from 0 against corner_fraction 0.2 at 1 of 2 values (0.4: ko vs wt)' in p['text']
    assert 'ko vs wt at 0.1 1 (CI 0.5 to 1.5, p 0.1), at 0.2 (main) 1' in p['text'] and 'at 0.4 -1' in p['text']
    assert '  across corner_fraction (by_extent.tsv): 0.1 effect 1; 0.2 (main) effect 1; 0.4 effect -1; differs at 0.4' \
        in out.text


def test_compare_across_values_that_agree_gives_a_line_and_no_problem(tmp_path, monkeypatch):
    from test_result_file import _fake_compare_job
    from hicrun import api
    hicrun, ds = _strength(tmp_path, monkeypatch, at_wide=3)
    values = hicrun.measure('cs', ds)
    _fake_compare_job(tmp_path, monkeypatch, ci={'A': (0.5, 1.5)})
    out = api.compare(values, ds, reference='wt')
    assert not [x for x in out.problems if x['kind'] == 'depends on choice']
    assert 'effect 2; same sign as at 0.2 at every value' in out.text


def test_compare_across_other_sign_without_a_fork_is_not_called_the_same_sign(tmp_path, monkeypatch):
    # the effect at 0.4 has the other sign, but the interval holds 0 at every value: no fork, and no "same sign" either
    from test_result_file import _fake_compare_job
    from hicrun import api
    hicrun, ds = _strength(tmp_path, monkeypatch, at_wide=0)
    values = hicrun.measure('cs', ds)
    _fake_compare_job(tmp_path, monkeypatch, ci={'A': (-2, 2)})
    out = api.compare(values, ds, reference='wt')
    assert not [x for x in out.problems if x['kind'] == 'depends on choice']
    (line,) = [x for x in out.text.splitlines() if x.startswith('  across corner_fraction')]
    assert line.endswith('0.4 effect -1; the other sign at 0.4, no fork: neither effect is set apart from 0 '
                         "by this call's spread")
    assert 'same sign' not in line


# ---------------------------------------------------------------------------------------------- resolution problem

def _depth(res, share=None, size=None):
    return {'map_resolution_bp': res, 'fraction_enough_at_finest_examined': share, 'finest_examined_bp': size}


def test_a_map_with_no_size_that_passes_is_finer_not_unknown():
    from hicrun import api
    depth = {f'h{i}': _depth('', share, 40000) for i, share in enumerate((0.786, 0.706))}
    depth['m'] = _depth(100000, 0.9, 100000)
    finer, _ = api._depth_status(depth, 40000, list(depth))
    p = api._resolution_problem(depth, finer, 40000, 'd')
    assert (p['n'], p['of']) == (3, 3) and 'not known' not in p['text']
    assert 'finer than the map resolution of 3 of 3 maps (m 100 kb, h1 coarser than 40 kb (70.6 % of its 40 kb bins' \
        in p['text']
    assert 'no stored size of h0, h1 passes the rule' in p['action']
    # a layer coarser than the size examined: not known (a coarser layer may pass)
    p = api._resolution_problem({'h0': _depth('', 0.786, 40000)}, ['h0'], 100000, 'd')
    assert 'not known' in p['text'] and p['n'] == 1


def test_the_head_counts_the_maps_the_text_names_and_a_pile_up_says_it_pools():
    from hicrun import api
    depth = {'a': _depth(100000), 'b': _depth(5000), 'c': _depth('')}
    p = api._resolution_problem(depth, ['a', 'c'], 10000, 'd', pooled=('n_eligible', ['3000', '3200']))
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
        and "at every value of the choice in its table, set against the rows at the call's value" in text


def test_a_cell_its_row_says_cannot_be_read_is_no_fork_and_the_line_counts_rows_with_a_value(tmp_path):
    # a saddle band with no A-B corner pixel has no strength: its row says why (not_evaluable), no 'found under one only'
    rows = [{'sample': s, 'band': b, 'strength': v, 'not_evaluable': '' if v != '' else 'no A-B corner pixels'}
            for s, vals in (('a', (3.3, '')), ('b', (3.3, 2.35)), ('c', (3.1, 2.37)))
            for b, v in zip(('all', '0-1Mb'), vals)]
    record = _record({}, change=False, per='sample')
    record['readings']['across'] = [{'table': 'by_flank', 'column': 'strength', 'by': 'band', 'at': 'all',
                                     'answers': 'each band'}]
    record['readings']['main']['column'] = 'strength'
    item, problems = _run(tmp_path, record, rows)
    assert not problems
    line = rs.across_line(item)
    assert '0-1Mb 2.35 to 2.37 over 2 rows' in line and 'all (main) 3.1 to 3.3 over 3 rows' in line
    unsaid = [dict(r, not_evaluable='') for r in rows]               # an empty cell with no reason is still one
    assert _run(tmp_path, record, unsaid)[1]


def test_two_samples_a_condition_turn_by_their_means(tmp_path):
    level = lambda t_each, t_common: {('trans', 'each'): t_each, ('trans', 'common'): t_common}
    item, problems = _per_sample(tmp_path, {'w1': level(9.9, 10.0), 'w2': level(9.7, 10.0),
                                            'k1': level(9.5, 10.4), 'k2': level(9.3, 10.2)},
                                 {'w1': 'WT', 'w2': 'WT', 'k1': 'KO', 'k2': 'KO'})
    line = rs.across_line(item)
    assert not problems and 'condition=KO below condition=WT at each (main) (9.4, 9.8), above at common (10.3, 10)' in line
    assert '(a condition of several samples: their mean)' in line


def test_one_sample_against_two_turns_by_the_mean(tmp_path):
    level = lambda t_each, t_common: {('trans', 'each'): t_each, ('trans', 'common'): t_common}
    item, problems = _per_sample(tmp_path, {'w': level(9.9, 10.0), 'k1': level(9.5, 10.4), 'k2': level(9.3, 10.2)},
                                 {'w': 'WT', 'k1': 'KO', 'k2': 'KO'})
    assert not problems and 'condition=KO below condition=WT at each (main) (9.4, 9.9)' in rs.across_line(item)


def test_ranks_false_declares_the_values_scales_and_sets_no_order_against(tmp_path):
    item, problems = _per_sample(tmp_path, {
        'w': {('trans', 'each'): 9.9, ('trans', 'common'): 10.0},
        'k': {('trans', 'each'): 9.5, ('trans', 'common'): 10.4}}, {'w': 'WT', 'k': 'KO'})
    assert not problems and 'turns at common' in rs.across_line(item)   # the default: the turned order, said both ways
    record_rows = {'w': {('trans', 'each'): 9.9, ('trans', 'common'): 10.0},
                   'k': {('trans', 'each'): 9.5, ('trans', 'common'): 10.4}}
    record = {'name': 'm', 'per': 'sample', 'summary': {'table': 'summary', 'columns': ['oe']},
              'outputs': {'summary': {}, 'by_mask': {}},
              'parameters': {'mask': {'default': 'each', 'type': 'str', 'level': 'question', 'source': 's'}},
              'readings': {'main': {'column': 'oe', 'answers': 'the level'},
                           'across': [{'table': 'by_mask', 'column': 'oe', 'by': 'mask', 'param': 'mask',
                                       'ranks': False, 'answers': 'the level at each scale'}]}}
    jobs = [_job(tmp_path, s, [{'mask': m, 'class': c, 'oe': v} for (c, m), v in rows.items()], 'by_mask')
            for s, rows in record_rows.items()]
    values = [{'sample': s, 'condition': {'w': 'WT', 'k': 'KO'}[s], 'class': c, 'oe': v}
              for s, rows in record_rows.items() for (c, m), v in rows.items() if m == 'each']
    items = rs.readings(record, values, jobs, params={})
    item = next(i for i in items if i['role'] == 'across')
    assert not rs.across_problems(record, items) and not item['ranked']
    assert 'no order of conditions was set against (the values are other scales, not choices)' in rs.across_line(item)


def test_a_query_gives_a_steps_turns_without_spread_as_one_fact_line(tmp_path):
    # a step reading whose order turns only where neither side has a spread is no problem of the step, so the query
    # that runs it says it in its Result: one line per measure and reading, the first step's numbers, the others named
    item, problems = _per_sample(tmp_path, {
        'w': {('trans', 'each'): 9.9, ('trans', 'common'): 10.0},
        'k': {('trans', 'each'): 9.5, ('trans', 'common'): 10.4}}, {'w': 'WT', 'k': 'KO'})
    assert not problems
    lines = rs.turn_lines([('own', 'm', [item]), ('pooled', 'm', [item]), ('other', 'n', [])])
    assert lines[0].startswith('**turns without spread**') and len(lines) == 2, lines
    assert lines[1].startswith(f'- {item["name"]} (m, step own; step pooled turns too; {item["file"]}): turns at '
                               'common of 1 values against mask each'), lines
    assert 'condition=KO below condition=WT at each (main) (9.5, 9.9), above at common (10.4, 10)' in lines[1]
    assert rs.turn_lines([('own', 'm', [])]) == []
