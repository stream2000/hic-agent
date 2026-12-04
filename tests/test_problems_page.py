"""The run's problems in one place: <work>/PROBLEMS.md, rendered from <work>/.problems.json when each of the
agent's own calls ends, under the run log's lock. Every problem of the run once (a carried copy is not another one),
in four sections (to handle; signs this run cannot tell; facts of the maps; the decisions the calls used), nothing cut,
each naming its calls and the result file that holds it in full. `hic problems` prints it."""
import json
import multiprocessing

import hicrun
from hicrun import api, cli, config, result as rs, runlog

from test_problems_runlog import _compare_job, _no_unit_registry, _up_down
from test_registered_inputs import _two_maps
from test_result_file import _fake, _record


def _fork(reading, kinds, text='The main reading x and y are two ways to read one question.', measure='m'):
    return rs.problem('depends on choice', reading, text, 'the direction depends on the choice', 'give both',
                      n=1, of=1, unit='rows', items=['row1'], measure=measure,
                      fork={'base': 'x', 'reading': reading, 'kinds': kinds})


def _page(work=None):
    return runlog.problems_path(work).read_text()


def _section(page, title):
    return page.split(f'## {title}', 1)[1].split('\n## ', 1)[0]


def test_a_problem_carried_from_an_input_is_one_problem_naming_both_calls(tmp_path, monkeypatch, capsys):
    ds = _up_down(tmp_path, monkeypatch, lambda m, l: 1 if m == 'up' else 0)
    e1 = hicrun.measure('up', ds)
    hicrun.measure('down', ds, track=e1)
    page = _page()
    assert page.startswith('# Problems of this run (1; updated after call 2)')
    maps = _section(page, 'Holds for the maps, whatever reads them')
    assert maps.count('Left out (arms') == 1                        # the copy carried to call 2 is not another one
    assert 'call 1 (carried to call 2)' in maps and f'Full text: call 1, {e1.result_path}.' in maps
    assert 'axis=gc' in maps                                         # in full, from the call that found it
    store = json.loads((config.work() / runlog.PROBLEMS_STORE).read_text())
    assert [c['call'] for c in store['calls']] == [1, 2]
    assert store['calls'][1]['problems'][0]['carried'] is True and store['calls'][0]['problems'][0]['carried'] is False
    capsys.readouterr()
    assert cli.main(['problems']) == 0 and capsys.readouterr().out == page


def _write_one(work, i):
    runlog.write('measure', f'm{i}', '1 problem', f'/w/m{i}/RESULT.md', work=work,
                 problems=[rs.problem('validity', f'note{i}', f'Found {i}.', measure=f'm{i}')])


def test_calls_ended_side_by_side_are_all_in_the_page(tmp_path):
    work = tmp_path / 'hic'
    ctx = multiprocessing.get_context('fork')
    procs = [ctx.Process(target=_write_one, args=(work, i)) for i in range(8)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()
    assert all(p.exitcode == 0 for p in procs)
    page = _page(work)
    assert page.startswith('# Problems of this run (8;')
    assert all(f'Validity (note{i} in m{i}' in page for i in range(8))
    assert sorted(c['call'] for c in runlog.calls_of(work)) == list(range(1, 9))
    assert [e['number'] for e in runlog.entries(work)] == list(range(1, 9))


def test_signs_with_no_spread_are_in_the_second_section_and_a_fork_with_evidence_to_handle(tmp_path):
    work = tmp_path / 'hic'
    runlog.write('measure', 'm', '2 problems', '/w/m/RESULT.md', work=work, problems=[
        _fork('pearson', [('signs differ, no spread', 1, 1, 'rows')], 'pearson: -0.289 against 0.0075, no interval.'),
        _fork('given_span', [('opposite signs', 1, 1, 'rows')])])
    page = _page(work)
    cannot = _section(page, 'This run cannot tell')
    assert 'Depends on choice (x vs pearson in m, 1 of 1 rows: row1; call 1).' in cannot and '-0.289' in cannot
    handle = _section(page, 'To handle')
    assert handle.startswith(' (1)') and '1. Depends on choice (x vs given_span in m' in handle
    assert 'pearson' not in handle
    # the same fork with evidence in another call: one problem, to handle, each call with its own rows and numbers
    runlog.write('measure', 'm', '1 problem', '/w/m2/RESULT.md', work=work, problems=[
        _fork('pearson', [('apart under one only', 1, 1, 'rows')], 'pearson: 0.4 (apart) against 0.1.')])
    page = _page(work)
    assert 'pearson' not in _section(page, 'This run cannot tell')
    handle = _section(page, 'To handle')
    assert '(x vs pearson in m, 1 of 1 rows: row1; calls 1, 2). The calls say it with their own rows' in handle
    assert '   - call 1: pearson: -0.289' in handle and '(full text: /w/m/RESULT.md)' in handle
    assert '   - call 2: pearson: 0.4' in handle and '(full text: /w/m2/RESULT.md)' in handle


def test_a_decision_at_its_default_is_listed_and_a_plain_default_is_not(tmp_path):
    work = tmp_path / 'hic'
    record = {'name': 'fa', 'parameters': {
        'baseline_column': {'default': 'reference_mean', 'decision': 'When x is a change, objects that start high '
                            'change more. The line given the baseline stands beside the raw one.'},
        'share_bins': {'default': 5},
        'y_column': {'default': None, 'decision': 'Which y is read.'}}}
    params = {'baseline_column': 'reference_mean', 'share_bins': 5, 'y_column': 'y', 'strata': 'auto'}
    choices = rs.param_choices(record, params, {'y_column': {'value': 'y', 'default': None}}, {'y_column': 'y'},
                               ['strata = auto -> stratum'])
    runlog.write('measure', 'fa', 'ok', '/w/fa/RESULT.md', work=work, choices=choices)
    runlog.write('measure', 'fa', 'ok', '/w/fa2/RESULT.md', work=work, choices=choices)
    dec = _section(_page(work), 'Decisions your claims rest on')
    assert ("- fa: baseline_column = 'reference_mean' (default; a decision: hic describe fa --detail); calls 1, 2. "
            'Decision: When x is a change, objects that start high change more.') in dec
    assert "- fa: y_column = 'y' (your value; default None); calls 1, 2. Decision: Which y is read." in dec
    assert 'share_bins' not in dec and 'strata' not in dec
    assert _section(_page(work), 'To handle').strip().endswith('(none)')


def test_nothing_is_cut(tmp_path):
    work = tmp_path / 'hic'
    many = [rs.problem('validity', f'note{i:02d}', f'Found {i}.', items=[f'r{i}_{j}' for j in range(12)],
                       measure='m') for i in range(20)]
    runlog.write('measure', 'm', '20 problems', '/w/m/RESULT.md', work=work, problems=many)
    page = _page(work)
    assert page.startswith('# Problems of this run (20;')
    assert all(f'Validity (note{i:02d} in m' in page and f'Found {i}.' in page for i in range(20))
    assert all(f'r{i}_11' in page for i in range(20)) and 'more' not in page      # every object, no +N more


def test_no_page_before_a_call_ends(tmp_path, capsys):
    assert cli.main(['problems']) == 0
    assert 'No call has ended' in capsys.readouterr().out


# ------------------------------------------------------------------------- the source fixes that came with the page

def test_the_resolution_at_full_and_at_equal_depth_is_one_problem(tmp_path, monkeypatch, capsys):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 50})
    r = api.measure('calls', ds, samples=['a', 'b'], resolution=1000)
    assert r.equal_depth
    res = [p for p in r.problems if p['kind'] == 'resolution']
    assert len(res) == 1 and 'the equal-depth branch' not in res[0]['from']     # no copy carried from the branch
    text = res[0]['text']
    assert text.startswith('The read layer 1 kb at full depth is finer than the map resolution of 2 of 2 maps (')
    assert '; at equal depth (the maps drawn to the lowest cis contacts, sparser) it is finer than' in text
    assert res[0]['n'] == 2 and res[0]['of'] == 2
    assert _page().count('Resolution (map resolution') == 1


def test_compare_units_says_libraries_are_counted_once_a_run(tmp_path, monkeypatch):
    ds = _no_unit_registry(tmp_path, 2)
    record = _record('frac', ['A'], readings={'main': {'column': 'A', 'answers': 'a'}})
    _fake(tmp_path, monkeypatch, {'frac': record}, lambda m, l: {'A': 2 if l.startswith('ko') else 1})
    frac = hicrun.measure('frac', ds)
    _compare_job(tmp_path, monkeypatch, with_p=True)
    units = lambda r: [p for p in r.problems if p['object'] == 'units']
    first = hicrun.compare(frac, ds, reference='wt')
    (p,) = units(first)
    assert not rs.pointer(p) and 'libraries are counted as units, so n is the number of libraries' in p['text']
    # a later comparison of the run carries it from the first one's result; its card keeps it whole
    later = hicrun.compare(frac, ds, reference='wt', label='later')
    (q,) = units(later)
    assert rs.pointer(q) and q['via'][0]['result'] == str(first.result_path) and str(first.result_path) in later.text
    assert 'libraries are counted as units' not in later.text
    assert 'libraries are counted as units' in (later.folder / 'CARD.md').read_text()
    # the same comparison again writes the same file: in full, never pointing to itself
    (r,) = units(hicrun.compare(frac, ds, reference='wt'))
    assert not rs.pointer(r)


def test_evidence_that_disagrees_says_which_part_decided():
    spec = {'column': 'pearson', 'test': {'p': 'p_perm_pearson'}}
    row = {'pearson': -0.172, 'pearson_block_low': -0.409, 'pearson_block_high': 0.0849, 'p_perm_pearson': 0.002}
    assert rs.separated(row, 'pearson', spec) is False
    assert rs.spread_text(row, 'pearson', spec) == (
        'block interval -0.409 to 0.0849 holds 0; p_perm_pearson=0.002 (not apart: p_perm_pearson sets it apart and '
        'block interval does not; a value is apart only where every one does)')
    agree = {**row, 'pearson_block_high': -0.01}
    assert 'not apart' not in rs.spread_text(agree, 'pearson', spec) and rs.separated(agree, 'pearson', spec)


def test_pairs_of_rows_are_told_apart_in_the_head(tmp_path):
    work = tmp_path / 'hic'
    p = rs.problem('depends on choice', 'v', 'Pairs.', n=2, of=6, unit='pairs', items=['a, b', 'a, c'], measure='m')
    runlog.write('measure', 'm', '1 problem', '/w/m/RESULT.md', work=work, problems=[p])
    assert '2 of 6 pairs: a, b; a, c; call 1).' in _page(work)
