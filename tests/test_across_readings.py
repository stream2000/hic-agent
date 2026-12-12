"""A reading along the values of one choice (`readings.across`): one section of the page, a row at each value of the
table's `by` column, the value the main reading uses marked; a row whose sign differs from the row at that value says so
in its third column, a fact and no fork. compare runs its design at every value and says the same. Synthetic rows only;
nothing here enters a job."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from hicrun import compare_page, comparison, maps, result as rs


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


@pytest.mark.parametrize('identifier', ['set', 'loop_set', 'site_set', 'class', 'homolog', 'part'])
def test_condition_ranges_keep_each_declared_set_separate(identifier):
    record = _record({})
    record['outputs']['summary']['id_columns'] = [identifier]
    record['summary']['columns'] += [identifier, 'unused_set']
    rows = [{'condition': c, 'sample': f'{c}{i}', identifier: group, 'change': base + i, 'unused_set': f'fact{i}'}
            for c in ['WT', 'KO'] for group, base in [('A', 1), ('B', 21)] for i in range(4)]
    item = rs.readings(record, rows, [])[0]
    text = rs.reading_value(item)[0]
    for c in ['WT', 'KO']:
        assert f'{c} {identifier}=A: 1 to 4 (4 rows' in text
        assert f'{c} {identifier}=B: 21 to 24 (4 rows' in text
    assert 'unused_set' not in text


def test_numeric_class_ids_also_partition_a_condition():
    record = _record({})
    record['outputs']['summary']['id_columns'] = ['class']
    record['summary']['columns'].append('class')
    rows = [{'condition': c, 'sample': f'{c}{i}', 'class': group, 'change': group * 10 + i}
            for c in ('WT', 'KO') for group in (1, 2) for i in range(4)]
    text = rs.reading_value(rs.readings(record, rows, [])[0])[0]
    assert 'WT class=1: 10 to 13' in text and 'KO class=2: 20 to 23' in text


def _marks(item):
    """For each row of an across reading: (its value, marked main, said to be of the other sign)."""
    return [(label.split('=')[-1].split(' ')[0], '(main)' in label, 'opposite' in third)
            for label, _, third in rs.across_rows(item)]


@pytest.mark.parametrize('values, change, params, want', [
    # no turn: rows and no fact
    ({10000: 0.08, 20000: 0.1, 50000: 0.12}, True, {},
     [('10000', False, False), ('20000', True, False), ('50000', False, False)]),
    # a row of the other sign says so
    ({10000: 0.08, 20000: 0.1, 200000: -0.09}, True, {},
     [('10000', False, False), ('20000', True, False), ('200000', False, True)]),
    # a level (no change: true) has a sign that is no direction: nothing is said
    ({10000: 0.08, 20000: 0.1, 200000: -0.09}, False, {},
     [('10000', False, False), ('20000', True, False), ('200000', False, False)]),
    # the call's value of the parameter picks the reference row
    ({10000: 0.08, 20000: 0.1, 200000: -0.09}, True, {'flank': 200000},
     [('10000', False, True), ('20000', False, True), ('200000', True, False)])])
def test_the_row_at_the_calls_value_is_main_and_a_change_of_the_other_sign_is_said(tmp_path, values, change, params,
                                                                                   want):
    assert _marks(_run(tmp_path, _record({}, change=change), _rows(values), params=params)) == want


def test_no_row_at_the_main_value_sets_nothing_against_it(tmp_path):
    item = _run(tmp_path, _record({}), _rows({10000: 0.08, 200000: -0.09}))
    assert item['ref'] is None and not any('opposite' in third for _, _, third in rs.across_rows(item))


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
    assert len(rows) == 3 and '(main)' in rows[1][0]
    assert all(f'A1 {a}' in v and f'B1 {b}' in v and 'no strengths below the calls' in v
               for (_, v, _), a, b in zip(rows, (5, 3, 2), (7, 4, 1)))


def test_empty_across_row_keeps_each_observation_and_shares_its_explanation(tmp_path):
    rows = [dict(flank=20000, change='', reason=f'treatment fell, time {t} gain +{t}: no fraction')
            for t in (1, 2, 3, 4)]
    item = _run(tmp_path, _record({'why_empty': 'reason'}), rows)
    text = rs.across_rows(item)[0][1]
    assert text.count('treatment fell') == text.count('no fraction') == 1
    assert all(text.count(f'time {t} gain +{t}') == 1 for t in (1, 2, 3, 4))


def test_side_table_uses_each_samples_condition_and_its_declared_classes(tmp_path):
    record = _record({'value_notes': {'20000': 'its own complete windows'}}, per='sample')
    record['outputs']['by_flank']['id_columns'] = ['class', 'flank']
    values = [{'sample': f'{c}{i}', 'condition': c, 'change': 1} for c in ('wt', 'ko') for i in (1, 2)]
    jobs = [_job(tmp_path, row['sample'], [{'class': category, 'flank': w, 'change': 1}
                                         for category in ('A', 'B') for w in (20000, 50000)]) for row in values]
    item = next(r for r in rs.readings(record, values, jobs) if r['role'] == 'across')
    first, second = rs.across_rows(item)
    assert 'its own complete windows' in first[2] and 'its own complete windows' not in second[2]
    for c in ('wt', 'ko'):
        for category in ('A', 'B'):
            assert f'{c} class={category}:' in first[1] and f'{c} class={category}:' in second[1]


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
    _fake_compare_job(tmp_path, monkeypatch, ci={'A': (0.5, 1.5)})
    out = api.compare(values, ds, reference='wt')
    assert not out.problems
    section = out.text.split('### A across corner_fraction (by_extent.tsv)\n', 1)[1].split('\n\n', 1)[0]
    rows = {x.split(' | ')[0][2:]: x for x in section.splitlines()[2:]}
    assert set(rows) == {'ko vs wt at corner_fraction=0.1', 'ko vs wt at corner_fraction=0.2 (main)',
                         'ko vs wt at corner_fraction=0.4'}
    assert 'opposite sign' in rows['ko vs wt at corner_fraction=0.4']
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
    assert out.not_compared.get('A across corner_fraction at corner_fraction=0.4') == 'empty in every row'
    assert '0.4' not in str(out.across.get('A across corner_fraction', {}).get('subs', {}).keys())
    assert 'not available at 0.4' in out.text


def test_skipped_source_is_named_in_the_main_comparison(tmp_path, monkeypatch):
    from test_result_file import _fake_compare_job
    from hicrun import api
    hicrun, ds = _strength(tmp_path, monkeypatch, at_wide=2)
    values = hicrun.measure('cs', ds)
    original = comparison._reading_by_sample
    monkeypatch.setattr(comparison, '_reading_by_sample',
                        lambda data, r: (None, 'several rows per sample')
                        if r.get('where', {}).get('corner_fraction') == '0.4' else original(data, r))
    _fake_compare_job(tmp_path, monkeypatch)
    out = api.compare(values, ds, reference='wt')
    assert 'A across corner_fraction at 0.4' in out.not_compared
    assert 'not available at 0.4' in out.text


def test_across_reports_unresolved_intervals_and_missing_contrasts_separately():
    def sub(effect, low, high):
        return SimpleNamespace(rows=[dict(contrast='x', primary=True, effect=effect, ci_low=low, ci_high=high)])

    subs = {'first': sub(1, -1, 2), 'other': sub(-1, -2, 1), 'absent': SimpleNamespace(rows=[])}
    series = dict(choice='set', ref='first', values=list(subs), subs=subs)
    facts = compare_page._across_facts(series)
    assert 'not resolved at first, other' in facts['x', 'first']
    assert 'not available at absent' in facts['x', 'first']
    assert 'not resolved at other' in facts['x', 'other']
    assert not any('sign' in x or 'agree' in x or 'depends' in x for x in facts.values())
    subs['first'] = sub(1, .5, 2)
    subs['third'] = sub(4, 3, 5)
    series['values'].append('third')
    facts = compare_page._across_facts(series)
    assert 'same sign' in facts['x', 'first'] and 'agree within' not in facts['x', 'first']
    assert 'not resolved at other' in facts['x', 'first'] and 'depends' not in facts['x', 'first']


def test_keyed_main_row_keeps_across_summary_even_when_the_main_effect_is_shown_once(tmp_path):
    from hicrun import api
    design = dict(conditions=['ko'], reference='wt', family_size=1, units={'wt': ['a'], 'ko': ['b']},
                  strata_field=None, pairs=[])
    out = api.CompareResult(tmp_path, [], design)
    row = dict(contrast='ko vs wt', primary=True, effect=1, ci_low=.5, ci_high=1.5)
    main = out.by_key[(('class', 'X'),)] = api.CompareResult(tmp_path, [row], design)
    other = dict(row, effect=-1, ci_low=-1.5, ci_high=.1)
    main.across['A across width'] = dict(choice='width', ref='narrow', column='A', file='widths.tsv',
                                         values=['narrow', 'wide'],
                                         subs={'narrow': SimpleNamespace(rows=[row]), 'wide': SimpleNamespace(rows=[other])})
    compare_page.write(out, 'A', None)
    page = out.text
    assert 'direction resolved only at narrow' in page and 'not resolved at wide' in page
    assert 'opposite sign' not in page


def test_across_keeps_all_zero_estimates_and_names_all_sets():
    values = [f'set{i}' for i in range(7)]
    subs = {v: SimpleNamespace(rows=[dict(contrast='x', primary=True, effect=0)]) for v in values}
    series = dict(choice='set', ref=values[0], values=values, subs=subs)
    facts = compare_page._across_facts(series)
    assert facts['x', 'set0'] == 'unchanged at ' + ', '.join(values)


def test_an_empty_main_value_keeps_the_other_values(tmp_path, monkeypatch):
    """The main reading's value empty in every row (Q47: between_oe at band=all): the other values are still
    compared and printed, with no sign fact against the missing main value, and the empty one is said."""
    from test_result_file import _fake_compare_job
    from hicrun import api
    hicrun, ds = _strength(tmp_path, monkeypatch, at_wide=0, main='', wt_main='')
    values = hicrun.measure('cs', ds)
    _fake_compare_job(tmp_path, monkeypatch, ci={'A': (0.5, 1.5)})
    out = api.compare(values, ds, reference='wt')
    assert 'A across corner_fraction at corner_fraction=0.2' in ' '.join(out.not_compared)
    section = out.text.split('### A across corner_fraction (by_extent.tsv)\n', 1)[1].split('\n\n', 1)[0]
    assert 'ko vs wt at corner_fraction=0.1' in section and 'ko vs wt at corner_fraction=0.4' in section
    assert 'opposite' not in section


@pytest.mark.parametrize('ko_on_set_b, want_state, want_opposite', [
    (2.5, 'same sign, agree within intervals across loop_set', False),
    (0.5, 'direction depends on loop_set', True),
])
def test_compare_across_reads_per_group_table_with_sample_column(tmp_path, monkeypatch, ko_on_set_b, want_state,
                                                                 want_opposite):
    """A per-group measure whose across table has one row per sample (loop_strength by_set.tsv) is compared at each
    value of the choice, and the main row says whether the contrast's direction agrees or depends on the choice."""
    import hicrun
    from hicrun import api
    from test_result_file import _fake, _fake_compare_job, _record as record_of, _registry
    ds = _registry(tmp_path, n=3)
    names = [s.name for s in ds.samples()]
    record = record_of('ls', ['center_oe'], per='group', inputs={'maps': 'the maps'},
                       outputs={'summary': {'file': 'summary.tsv'},
                                'by_set': {'file': 'by_set.tsv', 'columns': {'loop_set': 'x', 'sample': 's', 'center_oe': 'y'}}},
                       readings={'main': {'column': 'center_oe', 'answers': 'the strength'},
                                 'across': [{'table': 'by_set', 'column': 'center_oe', 'by': 'loop_set', 'at': 'all',
                                             'answers': 'the strength on each set'}]})
    ko = lambda s: s.startswith('ko')
    summary_rows = [{'sample': s, 'condition': 'ko' if ko(s) else 'wt', 'center_oe': 2.0 if ko(s) else 1.0} for s in names]
    by_set_rows = [
        {'loop_set': ls, 'sample': s, 'condition': 'ko' if ko(s) else 'wt',
         'center_oe': (2.0 if ls == 'all' else 2.2 if ls == 'set_a' else ko_on_set_b) if ko(s) else 1.0}
        for ls in ('all', 'set_a', 'set_b') for s in names
    ]
    _fake(tmp_path, monkeypatch, {'ls': record}, lambda m, l: {},
          tables=lambda m, l: {'summary': summary_rows, 'by_set': by_set_rows})
    values = hicrun.measure('ls', ds)
    _fake_compare_job(tmp_path, monkeypatch, ci={'center_oe': (0.5, 1.5)})
    out = api.compare(values, ds, reference='wt')
    section = out.text.split('### center_oe across loop_set (by_set.tsv)\n', 1)[1].split('\n\n', 1)[0]
    rows = {x.split(' | ')[0][2:]: x for x in section.splitlines()[2:]}
    assert want_state in rows['ko vs wt at loop_set=all (main)']
    assert ('opposite sign' in rows['ko vs wt at loop_set=set_b']) is want_opposite


# ---------------------------------------------------------------------------------------------- resolution problem

def _depth(res, share=None, size=None):
    return {'map_resolution_bp': res, 'fraction_enough_at_finest_examined': share, 'finest_examined_bp': size}


def test_a_map_with_no_size_that_passes_is_finer_not_unknown():
    depth = {f'h{i}': _depth('', share, 40000) for i, share in enumerate((0.786, 0.706))}
    depth['m'] = _depth(100000, 0.9, 100000)
    finer, _ = maps.depth_status(depth, 40000, list(depth))
    p = maps.resolution_problem(depth, finer, 40000, 'd')
    assert (p['n'], p['of']) == (3, 3) and 'not known' not in p['text'] and set(p['items']) == {'m', 'h0', 'h1'}
    # a layer coarser than the size examined: not known (a coarser layer may pass)
    p = maps.resolution_problem({'h0': _depth('', 0.786, 40000)}, ['h0'], 100000, 'd')
    assert 'not known' in p['text'] and p['n'] == 1


def test_the_resolution_problem_counts_only_the_maps_known_to_be_coarser():
    depth = {'a': _depth(100000), 'b': _depth(5000), 'c': _depth('')}
    p = maps.resolution_problem(depth, ['a', 'c'], 10000, 'd')
    assert (p['n'], p['items']) == (1, ['a'])          # c has no map resolution: not counted as finer


def test_windows_pooled_names_just_the_reported_support():
    assert maps.pooled_windows('n_eligible', ['3000', '3200']) == '3,000 to 3,200 windows per row (n_eligible).'
    assert not maps.pooled_windows('n_eligible', [''])


def test_merged_problems_keep_the_text_of_the_larger_count():
    two = rs.problem('resolution', 'map resolution', 'finer than 2 of 14', n=2, of=14, unit='maps', items=['a', 'b'])
    all14 = rs.problem('resolution', 'map resolution', 'finer than 14 of 14', n=14, of=14, unit='maps',
                       items=list('abcdefghijklmn'), source='the equal-depth branch')
    (m,) = rs.merge([two, all14])
    assert m['n'] == 14 and m['text'] == 'finer than 14 of 14'
