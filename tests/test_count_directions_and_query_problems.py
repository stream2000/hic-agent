"""The readings and problems a call prints. A reading that declares `test: {binomial: [a, b]}` has the
direction of which count is larger (calls up against calls down), so two such readings are set against each other on
that; a fork's line names the reading it is set against; the definition page names only the readings it sets
against each other by direction; a query's own problems come before its answer with its steps' ones; a declared
problem can read the units of each condition in this call and a parameter's value; compare reads the compared
reading's least difference. Synthetic rows and faked jobs only; nothing here enters a job."""
import importlib

import pytest

import hicrun
from hicrun import api, result as rs

from test_fork_kinds import _record as _fork_record, _run
from test_result_file import _fake, _fake_compare_job, _record, _registry

describe_mod = importlib.import_module('hicrun.describe')


# ------------------------------------------------------------------------------- the direction of two counts

def _offsets(main, other):
    record = _fork_record({'column': 'n_up', 'test': {'binomial': ['n_up', 'n_down']}},
                          [{'column': 'n_up_other', 'differs_by': 'offsets',
                            'test': {'binomial': ['n_up_other', 'n_down_other']}}], change=True, per='group')
    rows = [{'sample': 'group', 'condition': 'ko', 'n_up': main[0], 'n_down': main[1],
             'n_up_other': other[0], 'n_down_other': other[1]}]
    return _run(record, rows)


def test_a_count_reading_with_a_binomial_test_reads_which_count_is_larger():
    # more up than down under both fits, both apart: the same direction, no problem
    items, problems = _offsets((33432, 32621), (48964, 666))
    assert not problems and items[1]['agree'] == 1
    assert 'Same direction as the main reading in 1 of 1 (which of the two counts is larger)' in rs.reading_line(items[1])
    assert 'n_up 3.34e+04 against n_down 3.26e+04, binomial p=' in rs.reading_line(items[0])
    # balanced and a little down under one fit, almost all up under the other: a change under one choice only
    # an exact binomial under 0.05 is a description (bin pairs are not independent units) and one above it keeps
    # the counts not apart: 100 against 104 has no direction, 500 against 10 no spread without blocks, so no problem
    items, problems = _offsets((100, 104), (500, 10))
    assert not problems
    assert 'binomial p=0.834 not under 0.05 even with the items as independent' in rs.reading_line(items[0])
    # more down under one, more up under the other, both apart: the direction depends on the offsets
    items, (p,) = _offsets((100, 300), (500, 10))
    assert 'signs that differ in 1 of 1 rows where this call gives no spread' in p['text']   # no blocks: not known


def test_counts_without_a_test_are_set_against_each_other_by_their_own_sign():
    record = _fork_record({'column': 'n_up'}, [{'column': 'n_up_other', 'differs_by': 'offsets'}], change=True)
    items, problems = _run(record, [{'sample': 's', 'n_up': 100, 'n_down': 300, 'n_up_other': 500, 'n_down_other': 10}])
    assert not problems and 'Same sign as the main reading in 1 of 1' in rs.reading_line(items[1])


def test_a_test_that_does_not_set_a_value_apart_is_not_said_as_an_interval():
    record = _fork_record({'column': 'd', 'test': {'binomial': ['a', 'b']}},
                          [{'column': 'e', 'test': {'binomial': ['c', 'f']}}], change=True)
    row = {'sample': 's', 'd': 5, 'a': 149, 'b': 144, 'e': -76, 'c': 189, 'f': 265}
    assert not _run(record, [row])[1]          # d not apart, e no spread without blocks: no fork of direction
    text = rs.spread_text(row, 'd', record['readings']['main'])
    assert text == 'a 149 against b 144, binomial p=0.815 not under 0.05 even with the items as independent'
    # an interval that holds 0 is still said so
    record = _fork_record({'column': 'd'}, [{'column': 'e'}], change=True)
    _, (p,) = _run(record, [{'sample': 's', 'd': 0.3, 'd_low': 0.1, 'd_high': 0.5, 'e': -0.2, 'e_low': -0.5,
                             'e_high': 0.1}])
    assert '(interval -0.5 to 0.1 holds 0)' in p['text']


# ------------------------------------------------------------------------------------- the base of a fork

def test_a_fork_of_another_reading_names_that_reading_on_its_line():
    record = {'name': 'm', 'per': 'group', 'summary': {'table': 'summary', 'columns': []},
              'readings': {'change': True, 'main': {'column': 'n', 'answers': 'calls'},
                           'beside': [{'column': 'bcv_pooled', 'answers': 'pooled'},
                                      {'column': 'bcv_fixed', 'answers': 'fixed', 'of': 'bcv_pooled',
                                       'differs_by': 'distance'},
                                      {'column': 'n_other', 'answers': 'other', 'differs_by': 'offsets'}]}}
    items, _ = _run(record, [{'sample': 'group', 'n': 5, 'bcv_pooled': 0.015, 'bcv_fixed': -0.015, 'n_other': 7}])
    assert rs.reading_line(items[2]).endswith('Same sign as bcv_pooled in 0 of 1')
    assert rs.reading_line(items[3]).endswith('Same sign as the main reading in 1 of 1')


# --------------------------------------------------------------------------------- the definition page

def test_the_definition_names_only_the_readings_set_against_each_other_by_direction():
    record = {'name': 'm', 'summary': {'table': 'summary', 'columns': []},
              'readings': {'change': True,
                           'main': {'column': 'n_up', 'answers': 'calls up', 'test': {'binomial': ['n_up', 'n_down']}},
                           'beside': [{'column': 'n_down', 'answers': 'calls down'},
                                      {'column': 'n_up_other', 'answers': 'other offsets', 'differs_by': 'offsets',
                                       'test': {'binomial': ['n_up_other', 'n_down_other']}},
                                      {'column': 'bcv_pooled', 'answers': 'pooled'},
                                      {'column': 'bcv_fixed', 'answers': 'fixed', 'of': 'bcv_pooled',
                                       'differs_by': 'distance'}]}}
    page = ' '.join(' '.join(describe_mod.reading_lines(record)).split())
    assert 'These readings are changes' not in page
    assert ('Set against each other by direction: n_up_other against n_up (which of the two counts is larger); '
            'bcv_fixed against bcv_pooled (sign).') in page
    assert 'n_down against' not in page                          # a beside reading with no fork is not set against
    record['readings']['beside'] = [record['readings']['beside'][0]]
    assert 'Set against' not in ' '.join(describe_mod.reading_lines(record))     # change: true and no fork: no sentence


# --------------------------------------------------------------------------------- a query's own problems

def _query(tmp_path, monkeypatch, body):
    ds = _registry(tmp_path)
    _fake(tmp_path, monkeypatch, {'up': _record('up', ['s'])}, lambda m, l: {'s': 1})
    code = tmp_path / 'q.py'
    code.write_text('def run(hic, ds, params, folder):\n'
                    "    e1 = hic.measure('up', ds)\n" + body)
    get = api.catalog.get
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('query', {'name': 'q', 'code': 'q.py', 'parameters': {}})
                        if name == 'q' else get(name))
    monkeypatch.setattr(api.catalog, 'query_code', lambda r: code)
    return api.query('q', ds)


def test_a_query_gives_its_own_problem_before_its_answer(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch,
                 "    own = hic.problem('validity', 'switching on one map a side', 'Halves disagree on 30% of bins.',\n"
                 "                      'the fractions are sign noise', 'read noise_floor', n=1, of=1, unit='contrasts',\n"
                 "                      items=['ko vs wt'], measure='q')\n"
                 "    return hic.QueryResult('q', folder, {'e1': e1}, answer='Part one.', problems=[own])\n")
    (p,) = [x for x in out.problems if x['object'] == 'switching on one map a side']
    assert p['from'] == [] and out.status == '1 problem, 0 open forks'
    problems = out.text.split('## Problems\n', 1)[1].split('## ', 1)[0]
    assert '1. Validity (switching on one map a side, 1 of 1 contrasts: ko vs wt). Halves disagree on 30% of bins.' \
        in problems and '   -> read noise_floor' in problems and 'From step' not in problems
    assert out.text.index('Halves disagree') < out.text.index('Part one.')


def test_a_query_with_no_problem_of_its_own_gives_its_steps_ones_only(tmp_path, monkeypatch):
    out = _query(tmp_path, monkeypatch, "    return hic.QueryResult('q', folder, {'e1': e1}, answer='Part one.')\n")
    assert out.problems == [] and out.status == 'ok'


# ------------------------------------------------------------------- units per condition and a parameter in when

def _strength(tmp_path, monkeypatch, n, grouping):
    ds = _registry(tmp_path, n=n)
    record = _record('strength', ['strength'],
                     parameters={'grouping': {'default': 'baseline', 'choices': ['baseline', 'own'], 'level': 'question',
                                              'source': 's'}},
                     problems=[{'kind': 'design', 'when': 'grouping == own and units_per_condition <= 1',
                                'object': 'corners chosen on the map they are read on', 'means': 'no replicate shows it',
                                'action': 'read heldout_strength'}])
    _fake(tmp_path, monkeypatch, {'strength': record}, lambda m, l: {'strength': 1.2})
    return hicrun.measure('strength', ds, grouping=grouping)


def test_a_declared_problem_reads_the_units_of_each_condition_and_a_parameter(tmp_path, monkeypatch):
    r = _strength(tmp_path, monkeypatch, 1, 'own')
    (p,) = [x for x in r.problems if x['kind'] == 'design']
    assert (p['n'], p['of']) == (2, 2) and 'Units per condition in this call: ko 1; wt 1.' in p['text']


@pytest.mark.parametrize('n, grouping', [(1, 'baseline'), (2, 'own')])
def test_no_declared_problem_with_another_value_or_more_units(tmp_path, monkeypatch, n, grouping):
    r = _strength(tmp_path, monkeypatch, n, grouping)
    assert not [x for x in r.problems if x['kind'] == 'design']


def test_a_when_word_must_name_a_parameter():
    record = _record('m', ['v'], problems=[{'kind': 'design', 'when': 'grouping == own', 'object': 'o',
                                            'means': 'x', 'action': 'y'}])
    with pytest.raises(rs.AssetError, match='is not a parameter of this measure'):
        rs.check_record(record)
    record['parameters']['grouping'] = {'default': 'own', 'level': 'question', 'source': 's'}
    rs.check_record(record)


# --------------------------------------------------------------------------- compare and the least difference

@pytest.mark.parametrize('ko, said', [(110000, True), (125000, True), (160000, False)])
def test_compare_reads_the_least_difference_of_the_compared_reading(tmp_path, monkeypatch, ko, said):
    ds = _registry(tmp_path, n=3)
    record = _record('loops', ['n', 'length', 'bin'],
                     readings={'main': {'column': 'n', 'answers': 'calls'},
                               'beside': [{'column': 'length', 'answers': 'median length', 'least_difference': 'bin'}]})
    _fake(tmp_path, monkeypatch, {'loops': record},
          lambda m, l: {'n': 10, 'length': 100000 if l.startswith('wt') else ko, 'bin': 25000})
    _fake_compare_job(tmp_path, monkeypatch)
    out = hicrun.compare(hicrun.measure('loops', ds), ds, value='length', reference='wt')
    line = 'no direction: the effect is within the least difference 2.5e+04 (bin) of length'
    assert (line in out.text) is said
    # a reading that declares none: no such line
    out = hicrun.compare(hicrun.measure('loops', ds, label='n'), ds, value='n', reference='wt')
    assert 'least difference' not in out.text


# ------------------------------------------------------------------------------------------- orders said

def test_the_hidden_pairs_say_how_many_are_apart_and_a_fork_says_its_own_order():
    main = {'column': 'v', 'ranks': 'set'}
    record = _fork_record(main, [{'column': 'w', 'ranks': 'set'}])
    rows = [{'set': s, 'v': v, 'v_low': v - 0.01, 'v_high': v + 0.01, 'w': v, 'w_low': 0, 'w_high': 1}
            for s, v in zip('ABCDE', (0.1, 0.2, 0.3, 0.4, 0.5))]
    items, problems = _run(record, rows)
    assert not problems
    assert '; +7 more pairs (7 apart, 0 not apart)' in rs.reading_line(items[0])
    assert 'Order by set: set=A, set=B not apart (intervals overlap)' in rs.reading_line(items[1])
    assert '; +7 more pairs (0 apart, 7 not apart)' in rs.reading_line(items[1])
