"""How a problem is worded. A fork of two readings says what each answers and that
they are two ways to read one question, then only what this call's evidence shows (both apart and opposite: the
direction depends on the choice; no spread: not known from this call), with no closing sentence that settles the
choice for the agent; both readings giving a value with only one's evidence at the threshold is 'evidence across the
cut', with the threshold's level and source; a reading with found_when counts found, under it and none on its Result
line; one row a condition lists every condition in the call's order; a row with its own p prints the p. The generic
problems carry their facts (each map's resolution, unconverged chromosome counts) and an action the agent can take.
Each change has one case where it holds and one where it does not. Synthetic rows only; nothing here enters a job."""
from types import SimpleNamespace

import hicrun
from hicrun import api, result as rs

from test_result_file import _fake, _fake_compare_job, _record, _registry


def _fork(rows, main=None, beside=None, change=True, parameters=None):
    record = {'name': 'm', 'summary': {'table': 'summary', 'columns': list(rows[0])}, 'parameters': parameters or {},
              'readings': {'change': change,
                           'main': {'column': 'md', 'answers': 'the median change: per object; its caution', **(main or {})},
                           'beside': [{'column': 'alt', 'answers': 'the same change weighted by size; more',
                                       'differs_by': 'weighted or not', **(beside or {})}]}}
    items = rs.readings(record, rows, [], params={k: v['default'] for k, v in (parameters or {}).items()})
    return items, rs.flipped_problems(record, items)


# -------------------------------------------------------------------------------------- 1-4: a fork's wording

def test_a_fork_with_both_apart_says_what_each_answers_and_no_closing_sentence():
    rows = [{'sample': 's', 'md': 0.3, 'md_low': 0.1, 'md_high': 0.5, 'alt': -0.4, 'alt_low': -0.6, 'alt_high': -0.2}]
    (p,) = _fork(rows)[1]
    assert p['text'].startswith('The main reading md (the median change) and alt (the same change weighted by size) are '
                                'two ways to read one question, differing by weighted or not: opposite signs in 1 of 1')
    assert p['means'] == 'the direction depends on weighted or not'
    assert 'neither is an error' not in p['means'] and 'report both' not in p['action']
    assert p['action'].startswith('give the reading the question asks for and say why, or both where the question '
                                  'does not settle it')
    # the same sign under both: no fork, no problem
    same = [dict(rows[0], alt=0.4, alt_low=0.2, alt_high=0.6)]
    assert not _fork(same)[1]


def test_the_first_clause_of_answers_stops_outside_parentheses():
    assert rs.first_clause('where P(s) peaks (prominence beside it: near 1 is noise). The curve moves') == \
        'where P(s) peaks (prominence beside it: near 1 is noise)'
    assert rs.first_clause('share of objects; with the rest') == 'share of objects'
    assert rs.first_clause('') == '' and rs.first_clause('one sentence.') == 'one sentence'
    # no answers: read beside it, as before
    assert '(read beside it)' in rs.fork_head('a', '', 'b', None, 'x')


def test_signs_with_no_spread_are_not_known_from_this_call():
    (p,) = _fork([{'sample': 's', 'md': 0.3, 'alt': -0.4}])[1]
    assert p['means'] == 'whether the direction depends on weighted or not is not known from this call'
    assert 'the direction depends' not in p['means'].replace('whether the direction depends', '')
    assert p['action'].startswith('a reading with an interval or a call with units per condition settles it; until '
                                  'then a sign here is no direction under either reading')
    # md has an interval apart from 0, alt none: the action names the reading that has one
    (q,) = _fork([{'sample': 's', 'md': 0.3, 'md_low': 0.1, 'md_high': 0.5, 'alt': -0.4}])[1]
    assert 'a reading with an interval (md)' in q['action']


def test_one_side_apart_holds_under_one_choice_only_without_closing_sentence():
    rows = [{'sample': 's', 'md': -0.3, 'md_low': -0.5, 'md_high': -0.1, 'alt': 0.2, 'alt_low': -0.2, 'alt_high': 0.6}]
    (p,) = _fork(rows)[1]
    assert p['means'] == ('a claim of a change there holds under one of the two choices only (weighted or not); not '
                          'apart is not evidence of no change')
    # both hold 0: no direction on either side, no problem
    assert not _fork([dict(rows[0], md_high=0.2)])[1]


def test_compare_with_no_spread_does_not_say_the_direction_depends(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=1)        # one unit a side: no values per unit set B apart, only an interval
    record = _record('frac', ['A', 'B'], readings={'main': {'column': 'A', 'answers': 'a: more'},
                                                   'beside': [{'column': 'B', 'answers': 'b', 'differs_by': 'x'}]})
    _fake(tmp_path, monkeypatch, {'frac': record},
          lambda m, l: {'A': 1.0 if l.startswith('ko') else 0.0, 'B': -1.0 if l.startswith('ko') else 0.0})
    values = hicrun.measure('frac', ds)
    ci = {'A': (0.5, 1.5)}                     # B: no interval in this call
    _fake_compare_job(tmp_path, monkeypatch, ci=ci)
    out = api.compare(values, ds, reference='wt')
    (p,) = [x for x in out.problems if x['kind'] == 'depends on choice']
    assert 'where this call gives no spread for B' in p['text'] and 'neither is an error' not in p['means']
    assert p['means'] == 'whether the direction depends on x is not known from this call'
    assert 'until then a sign here is no direction under either reading' in p['action']
    # both apart with opposite signs: the direction depends on x, and the head says what each answers
    ci['B'] = (-1.5, -0.5)
    again = api.compare(values, ds, reference='wt', label='apart')
    (p,) = [x for x in again.problems if x['kind'] == 'depends on choice']
    assert p['means'] == 'the direction depends on x'
    assert p['text'].startswith('The effect on A (a) and on B (b) are two ways to read one question, differing by x')


# ------------------------------------------------------------------------------------ 5: across the threshold

PARAMS = {'reliability_factor': {'default': 3.0, 'level': 'convention',
                                 'source': 'library (no field standard): the multiple of the noise'}}


def _found(rows):
    return _fork(rows, main={'column': 'ps', 'found_when': {'column': 'prom', 'at_least': 'reliability_factor'}},
                 beside={'column': 'raw', 'found_when': {'column': 'raw_prom', 'at_least': 'reliability_factor'},
                         'differs_by': 'balanced or raw counts'}, change=False, parameters=PARAMS)


def test_both_with_a_value_and_one_under_the_threshold_is_evidence_across_the_cut():
    items, (p,) = _found([{'sample': 'GSM50', 'ps': 7.61e6, 'prom': 0.2, 'raw': 8.43e6, 'raw_prom': 3.27}])
    assert p['fork']['kinds'] == [('evidence across the cut', 1, 1, 'rows')]
    assert 'both give a value and only one\'s evidence reaches reliability_factor 3' in p['text']
    assert 'reliability_factor: level convention, source library (no field standard)' in p['text']
    assert '7.61e+06 (prom 0.2, under it) against 8.43e+06 (raw_prom 3.27, reaches it)' in p['text']
    assert p['means'].startswith('the two readings differ in how far the value stands above its noise')
    assert 'reliability_factor= changes it' in p['means']
    assert 'depends on choice: ps vs raw, evidence across the cut 1/1' in rs.runlog_problems([p])


def test_an_empty_cell_under_one_reading_stays_found_under_one_only():
    _, (p,) = _found([{'sample': 'GSM48', 'ps': '', 'prom': '', 'raw': 3.55e6, 'raw_prom': 3.67},
                      {'sample': 'GSM45', 'ps': 8.8e6, 'prom': 4.0, 'raw': 8.9e6, 'raw_prom': 4.2}])
    assert p['fork']['kinds'] == [('found under one only', 1, 2, 'rows')]
    assert 'a value under one and none under the other' in p['text'] and 'raw_prom 3.67' in p['text']
    assert 'reliability_factor: level convention' in p['text']
    assert p['means'] == 'whether a value is found there depends on balanced or raw counts and on the threshold'


# ------------------------------------------------------------------------------- 6: found_when on the Result line

def test_a_reading_with_found_when_counts_found_under_and_none_on_its_line():
    rows = [{'sample': f's{i}', 'ps': v, 'prom': e, 'raw': v, 'raw_prom': e}
            for i, (v, e) in enumerate([(7.6e6, 0.2), (8.8e6, 4.0), ('', ''), (5e6, 3.5)])]
    rows += [{'sample': 's9', 'ps': '', 'prom': '', 'raw': '', 'raw_prom': ''}]
    items, _ = _found(rows)
    line = rs.reading_line(items[0])
    assert '5 rows, 2 found (prom at least reliability_factor 3), 1 with a value under it, 2 with no value' in line
    assert 's0 7.6e+06 (prom 0.2, under it); s1 8.8e+06 (prom 4)' in line
    # a reading without found_when: no such counts
    plain = rs.readings({'name': 'm', 'readings': {'main': {'column': 'ps', 'answers': 'x'}}}, rows, [])
    assert 'found (' not in rs.reading_line(plain[0])


# --------------------------------------------------------------------------- 12, 13: conditions, p on each row

def _ranked(rows, record=None):
    record = record or {'name': 'm', 'readings': {'main': {'column': 'v', 'answers': 'x'}}}
    return rs.reading_line(rs.readings(record, rows, [])[0])


def test_one_row_a_condition_lists_every_condition_in_the_calls_order():
    stages = ['Fib', 'Spg', 'LZ', 'PD', 'RS', 'Sperm']
    rows = [{'condition': c, 'v': v} for c, v in zip(stages, [0.194, 0.15, 0.09, 0.118, 0.0659, 0.0362])]
    line = _ranked(rows)
    assert "by condition in the call's order: condition=Fib 0.194, condition=Spg 0.15, condition=LZ 0.09" in line
    assert 'condition=Sperm 0.0362' in line and 'highest' not in line
    # rows that are not one a condition (two rows of one condition): the two ends, as before
    twice = [{'condition': c, 'chrom': k, 'v': v} for c in stages[:3] for k, v in (('chr1', 0.1), ('chr2', 0.2))]
    assert 'highest' in _ranked(twice) and "call's order" not in _ranked(twice)


def test_a_row_with_its_own_p_prints_the_p_not_no_spread():
    record = {'name': 'm', 'p_counts': {'p_edge': 'circular shifts'},
              'readings': {'main': {'column': 'edge_fold', 'answers': 'x'}}}
    rows = [{'set': f's{i}', 'edge_fold': 1 + i / 10, 'p_edge': p} for i, p in enumerate([0.002, 0.5, 0.04, 0.9, 0.3])]
    line = _ranked(rows, record)
    assert 'no interval on any row, p_edge on each' in line and 'no spread on any row' not in line
    assert '(p_edge 0.002)' in line
    # no p column: no spread, as before
    plain = [{k: v for k, v in r.items() if k != 'p_edge'} for r in rows]
    assert 'no spread on any row' in _ranked(plain, {'name': 'm', 'readings': record['readings']})


# ------------------------------------------------------------------------------------------- 7-11: generic problems

def test_the_design_problem_names_within_map_evidence_and_no_order():
    samples = [SimpleNamespace(condition=c, name=f'{c}{i}', unit=f'{c}{i}', record={}) for c in ('wt', 'ko')
               for i in range(2)]
    record = {'summary': {'columns': ['p_genes']}, 'p_counts': {'p_genes': 'genes'}}
    (p,) = api._design_problems(record, 'm', samples, 'registry')
    assert 'lead with' not in p['action'] and 'do not give this p' not in p['action']
    assert 'within-map evidence' in p['action'] and 'replicates_are_the_unit' in p['action']
    # three units a side: no design problem
    three = [SimpleNamespace(condition=c, name=f'{c}{i}', unit=f'{c}{i}', record={}) for c in ('wt', 'ko')
             for i in range(3)]
    assert api._design_problems(record, 'm', three, 'registry') == []


def test_the_resolution_problem_names_each_maps_resolution_and_the_unknown(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=1)
    record = _record('frac', ['A'], readings={'main': {'column': 'A', 'answers': 'a'}})
    _fake(tmp_path, monkeypatch, {'frac': record}, lambda m, l: {'A': 1.0})
    r = hicrun.measure('frac', ds, resolution=1000)
    (p,) = [x for x in r.problems if x['kind'] == 'resolution']
    assert 'finer than the map resolution of 2 of 2 maps (' in p['text'] and '5 kb' in p['text']
    assert p['action'].startswith('a coarser resolution= at or above 5 kb reads every map within it')
    # at the map resolution itself: no problem
    assert not [x for x in hicrun.measure('frac', ds, resolution=5000).problems if x['kind'] == 'resolution']
    finer, _ = api._depth_status({'a': {'map_resolution_bp': ''}, 'b': {'map_resolution_bp': 5000}}, 1000, ['a', 'b'])
    assert finer == ['a', 'b']        # an unknown resolution is listed (and said not known, not finer)


def test_cis_only_weights_are_a_choice_for_a_cis_measure_and_a_problem_for_a_trans_one(tmp_path, monkeypatch):
    ds = _registry(tmp_path, n=1)
    cis = _record('frac', ['A'], readings={'main': {'column': 'A', 'answers': 'a'}})
    trans = _record('tr', ['trans_share'], readings={'main': {'column': 'trans_share', 'answers': 'trans over all'}})
    _fake(tmp_path, monkeypatch, {'frac': cis, 'tr': trans}, lambda m, l: {'A': 1.0, 'trans_share': 0.2})
    weight = rs.problem('balance', 'genome-wide balancing', 'Genome-wide ICE did not converge for wt0, ko1 at 5 kb.',
                        'cis readings are balanced', 'another resolution= may converge', items=['wt0', 'ko1'])
    monkeypatch.setattr(api, '_map_uris', lambda ds, samples, res, draw=None, carried=False: (
        {s.name: f'{tmp_path}/{s.name}.mcool::/resolutions/5000' for s in samples}, [], [dict(weight)]))
    assert not api._reads_trans(cis) and api._reads_trans(trans)
    r = hicrun.measure('frac', ds, resolution=5000)
    assert not [p for p in r.problems if p['object'] == 'genome-wide balancing']
    assert any('weights: cis-only ICE for wt0, ko1' in c['text'] and 'cis readings unaffected' in c['text']
               for c in r.choices)
    t = hicrun.measure('tr', ds, resolution=5000)
    assert [p for p in t.problems if p['object'] == 'genome-wide balancing']


def test_a_units_field_problem_asks_for_what_the_agent_can_give():
    src = ' '.join(open(api.__file__).read().replace('"\n', '').split())
    assert "units='pooled'; say which unit each p counts" in src
    assert "'fill the field in the '" not in open(api.__file__).read()


def test_a_declared_problem_with_no_count_is_said_in_words_with_its_source():
    record = {'name': 'm', 'problems': [{'kind': 'validity', 'object': 'reach', 'when': 'band_high_bp > 1000000',
                                         'means': 'x', 'action': 'y', 'when_source': '1 Mb: no source'}]}
    rs.check_record(record)
    (p,) = rs.declared_problems(record, [{'sample': 'a', 'band_high_bp': 2e6}, {'sample': 'b', 'band_high_bp': 5}])
    assert p['text'].startswith('reach: band_high_bp above 1000000 (1 Mb: no source) in 1 of 2 samples')
    # no when_source: the words alone; an empty when_source is refused
    del record['problems'][0]['when_source']
    (q,) = rs.declared_problems(record, [{'sample': 'a', 'band_high_bp': 2e6}])
    assert q['text'].startswith('reach: band_high_bp above 1000000 in 1 of 1 samples')
    record['problems'][0]['when_source'] = ' '
    try:
        rs.check_record(record)
        raise AssertionError('an empty when_source was accepted')
    except rs.AssetError as e:
        assert 'when_source' in str(e)


WORD_FACT_RECORD = {'name': 'm', 'problems': [{'kind': 'design', 'when': 'n_with_p == 0', 'object': 'contrasts',
                                     'facts': ['test', 'n_boundaries'], 'means': 'no boundary was tested',
                                     'action': 'give design='}]}


def test_a_word_fact_prints_its_words_and_a_number_fact_its_range():
    rows = [{'condition': 'A', 'test': 'none (units unknown)', 'n_with_p': 0, 'n_boundaries': 2000},
            {'condition': 'B', 'test': 'none (units unknown)', 'n_with_p': 0, 'n_boundaries': 2370},
            {'condition': 'C', 'test': 'rank_sum_units', 'n_with_p': 2370, 'n_boundaries': 2370}]
    (p,) = rs.declared_problems(WORD_FACT_RECORD, rows)
    line = '\n'.join(rs.problem_lines([p]))
    assert 'contrasts: n_with_p is 0 in 2 of 3 rows' in line          # the when said in words
    assert 'test none (units unknown);' in line and 'n_boundaries 2e+03 to 2.37e+03' in line
    assert 'no value' not in line
