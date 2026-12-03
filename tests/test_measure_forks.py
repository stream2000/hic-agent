"""A measure and a comparison are read as a query's decision page is (hicrun.page): Problems hold the gates only (the
hard kinds), each 'depends on choice' they find is an open fork F1..Fk under their Result lines, a beside reading
that agrees with its base is one agree line, and the status line, the run log and PROBLEMS.md count both. A fork whose
branches reach other conclusions is never 'agree': it is open, or 'settled' with the branch the data choose and why.
A step's order that turns along a choice with no spread opens a query fork only between the compared conditions and
when it is no tie. Synthetic rows and faked jobs only."""
from pathlib import Path

import pytest

import hicrun
from hicrun import api, page, result as rs, runlog

from test_across_readings import _per_sample
from test_result_file import _fake, _record, _registry


def _profile(tmp_path, monkeypatch, beside):
    ds = _registry(tmp_path, n=1)
    record = _record('profile', ['center'], per='sample',
                     outputs={'summary': {'file': 'summary.tsv'}, 'contrast': {'file': 'contrast.tsv'}},
                     readings={'change': True,
                               'main': {'table': 'contrast', 'column': 'change', 'where': {'reading': 'vs_flanks'}},
                               'beside': [{'table': 'contrast', 'column': 'change', 'where': {'reading': 'center'},
                                           'answers': 'against the genome', 'differs_by': 'background'}]})
    _fake(tmp_path, monkeypatch, {'profile': record}, lambda m, l: {'center': 1},
          tables=lambda m, l: {'contrast': [{'set': 's', 'reading': 'vs_flanks', 'change': 0.09},
                                            {'set': 's', 'reading': 'center', 'change': beside}]})
    return ds


def test_a_beside_flip_of_a_measure_is_an_open_fork_under_its_result_not_a_problem(tmp_path, monkeypatch):
    ds = _profile(tmp_path, monkeypatch, beside=-0.05)
    r = hicrun.measure('profile', ds)
    # the Python attribute keeps every problem as found; the page reads the gates and the forks
    assert [p['kind'] for p in r.problems] == ['depends on choice'] and r.gates == []
    (f,) = r.forks
    assert f['status'] == 'open' and f['id'] == 'F1' and 'vs' in f['by']
    assert r.status == '0 problems, 1 open fork' and r.text.splitlines()[0].endswith(': 0 problems, 1 open fork')
    assert '## Problems' not in r.text
    result = r.text.split('## Result\n', 1)[1].split('## Files', 1)[0]
    assert result.index('Main: ') < result.index('F1 open: ') < result.index(page.FORK_ACTION)
    line = runlog.entries()[0]
    assert line['status'] == '0 problems, 1 open fork' and 'open forks: F1' in line['problems']
    problems = runlog.problems_text()
    assert '## Open forks of this run (1)' in problems and 'call 1 F1:' in problems


def test_a_beside_reading_that_agrees_is_one_agree_line(tmp_path, monkeypatch):
    ds = _profile(tmp_path, monkeypatch, beside=0.05)
    r = hicrun.measure('profile', ds)
    assert r.status == 'ok' and r.gates == [] and [f['status'] for f in r.forks] == ['agree']
    assert page.AGREE_HEAD in r.text and 'same sign in 2 of 2 rows' in r.text, r.text


def test_a_comparison_fork_is_an_open_fork_under_its_result(tmp_path, monkeypatch):
    from test_across_readings import _strength
    from test_result_file import _fake_compare_job
    hicrun_, ds = _strength(tmp_path, monkeypatch, at_wide=0)
    values = hicrun_.measure('cs', ds)
    _fake_compare_job(tmp_path, monkeypatch, ci={'A': (0.5, 1.5)})
    out = api.compare(values, ds, reference='wt')
    assert [f['id'] for f in out.forks if f['status'] == 'open'] == ['F1'] and 'A across corner_fraction' in out.forks[0]['by']
    assert out.status.endswith('1 open fork') and 'Depends on choice' not in out.text
    assert 'differs at 0.4' in out.text and out.text.index('differs at 0.4') < out.text.index('F1 open: A at corner_fraction 0.2 vs A across')


def test_an_agree_fork_whose_branches_reach_other_conclusions_is_refused():
    with pytest.raises(ValueError, match='other conclusions'):
        page.fork('A/B axis', 'switch direction', [('E1', '3,261 / 986', 'B->A more'),
                                                   ('gene axis', '1,690 / 1,702', 'no direction')], status='agree')
    # the same conclusion on both branches stays agree
    f = page.fork('A/B axis', 'switch direction', [('E1', '3,261 / 986', 'B->A more'),
                                                   ('gene axis', '2,990 / 1,001', 'B->A more')], status='agree')
    assert f['status'] == 'agree'
    with pytest.raises(ValueError, match='settled fork names'):
        page.fork('x', 'y', [('a', '1'), ('b', '2')], status='settled', chosen='c', why='because')


def test_a_settled_fork_has_its_own_section_with_the_branch_the_data_choose():
    f = page.fork('A/B axis', 'switch direction', [('E1', '3,261 / 986', 'B->A more'),
                                                   ('gene axis', '1,690 / 1,702', 'no direction')],
                  status='settled', chosen='E1', why='the gene axis sets orthogonal vectors against each other there '
                  '(r 0.02-0.37 against 0.88-0.97 on E1)', key='axis', section='s')
    g = page.gate('validity', 'x', 'read {F:axis}')
    text = page.page('query', 'q', 'b vs a', [g], [], 'd', [page.reading('a', '1', section='s')], [f], [])
    assert text.splitlines()[0] == '# query q: 1 problem, 0 open forks'
    assert page.SETTLED_HEAD in text and page.AGREE_HEAD not in text and page.FORK_ACTION not in text
    line = next(x for x in text.splitlines() if x.startswith('- A/B axis: settled: E1 — '))
    assert 'gene axis 1,690 / 1,702 [no direction]' in line and 'E1 3,261 / 986 [B->A more]' in line
    assert 'read settled' in text


def _turning(tmp_path, at_main, at_other):
    """A level per sample read along a mask (no spread): KO and WT trans at each mask, KO below WT at the main one."""
    item, problems = _per_sample(tmp_path, {
        'w': {('trans', 'each'): at_main[1], ('trans', 'common'): at_other[1]},
        'k': {('trans', 'each'): at_main[0], ('trans', 'common'): at_other[0]}}, {'w': 'WT', 'k': 'KO'})
    assert not problems
    step = api.MeasureResult('m', {}, {}, {}, {}, Path(tmp_path), readings=[item])
    return item, step


def test_a_turn_with_no_spread_opens_a_query_fork_only_between_the_compared_conditions_and_beyond_a_tie(tmp_path):
    item, step = _turning(tmp_path, (9.5, 9.9), (10.4, 10.0))
    forks, facts = api._turn_forks([('own', step)], compared=('WT', 'KO'))
    assert len(forks) == 1 and not facts and forks[0]['status'] == 'open'
    # conditions the question does not compare: a fact of the report, no fork
    forks, facts = api._turn_forks([('own', step)], compared=('WT', 'other'))
    assert not forks and len(facts) == 1 and 'no fork' in facts[0]
    # a tie on one side (2.95 against 2.96: under 2 % of the value) is no turn
    (tmp_path / 'tie').mkdir()
    item, step = _turning(tmp_path / 'tie', (2.95, 2.96), (2.99, 2.90))
    forks, facts = api._turn_forks([('own', step)], compared=('WT', 'KO'))
    assert not forks and len(facts) == 1
    assert api._tie(5.16, 5.18) and api._tie(1.3645, 1.3635) and not api._tie(9.5, 9.9)
