"""The run log (<work>/RUNLOG.md) is the index of the agent's calls: one line per call, appended when the call ends,
with its status and its result file; none for a call made inside a query or inside another call. The agent's own call
prints its result file whole on stdout. Nothing of it enters a job or a result folder's name."""
import pytest

from hicrun import api, config, ledger, runlog

from test_registered_inputs import _two_maps


def _calls(seen):
    return [j for j in seen if j['measure'] == 'calls']


def test_one_line_per_direct_call_and_the_result_printed(tmp_path, monkeypatch, capsys):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 50})
    result = api.measure('calls', ds, samples=['a', 'b'])     # with its equal-depth branch and the registered reading
    assert len(_calls(seen)) == 6 and result.equal_depth and result.beside
    lines = runlog.entries()
    assert [(x['number'], x['kind'], x['name']) for x in lines] == [(1, 'measure', 'calls')] and result.entry == 1
    assert lines[0]['status'] == result.status and lines[0]['result'] == str(result.result_path)
    out = capsys.readouterr().out
    assert out.strip() == result.text.strip() == result.result_path.read_text().strip()   # printed whole, kept as a file
    assert out.splitlines()[0].startswith('# measure calls') and str(result.folder) in out
    assert any(c['param'] == 'depth_draws' and c['how'] == 'hicrun' for c in result.choices)   # redone: a choice
    # the branch reads maps already drawn to equal depth: no depth problem there, none carried up
    assert not [p for b in result.equal_depth for p in b.problems if p['kind'] == 'depth']
    assert not [p for p in result.problems if p['kind'] == 'depth']
    api.measure('calls', ds, samples=['a', 'b'])               # asked again (reused): its own line
    assert [x['number'] for x in runlog.entries()] == [1, 2]


def test_no_line_inside_a_query_and_the_jobs_are_the_same(tmp_path, monkeypatch, capsys):
    # same depth: no branch whose inputs name the fake's job folders
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    direct = api.measure('calls', ds, samples=['a', 'b'])
    jobs_direct, n = [dict(j) for j in seen], len(seen)
    capsys.readouterr()
    with ledger.inside_query('some_query', 'q1'):
        inner = api.measure('calls', ds, samples=['a', 'b'])
    assert [x['number'] for x in runlog.entries()] == [1] and inner.entry is None
    assert capsys.readouterr().out == ''                       # an inner call prints nothing
    assert [dict(j) for j in seen[n:]] == jobs_direct          # the result file changes no job
    assert inner.folder == direct.folder                       # nor the result folder's name
    assert 'RUNLOG' not in repr(jobs_direct) and 'RESULT' not in repr(jobs_direct)


def test_a_query_writes_one_line_and_its_result_holds_the_answer_block(tmp_path, monkeypatch, capsys):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 50})
    code = tmp_path / 'q.py'
    code.write_text('def run(hic, ds, params, folder):\n'
                    "    m = hic.measure('calls', ds, samples=['a', 'b'], depth_draws=0)\n"
                    "    n = hic.measure('calls', ds, samples=['a', 'b'], depth_draws=0, label='again')\n"
                    "    return hic.QueryResult('q', folder, {'calls': m, 'again': n}, answer='## For your answer\\nPart one: 3.')\n")
    record = {'name': 'q', 'code': 'q.py', 'parameters': {
        'cutoff': {'default': 0.3, 'type': 'float', 'decision': 'how much of a bin may be missing'},
        'other': {'default': 1, 'type': 'int'}}}
    get = api.catalog.get
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('query', record) if name == 'q' else get(name))
    monkeypatch.setattr(api.catalog, 'query_code', lambda r: code)
    out = api.query('q', ds)
    assert [(x['kind'], x['name']) for x in runlog.entries()] == [('query', 'q')] and out.entry == 1
    # the block sits under Result without its own heading (REPORT.md keeps it)
    assert '## Result\nPart one: 3.' in out.text and 'For your answer' not in out.text
    assert out.result_path.read_text() == out.text
    # a decision parameter at its default is a choice of the call; a plain parameter at its default is not
    assert [c['param'] for c in out.choices] == ['cutoff'] and 'cutoff = 0.3 (default; a decision' in out.text
    # the depth problem of both steps (not redone at equal depth) is one problem naming both steps
    depth = [p for p in out.problems if p['kind'] == 'depth']
    assert len(depth) == 1 and len(depth[0]['from']) == 2
    assert capsys.readouterr().out.strip() == out.text.strip()


def test_the_asset_set_is_named_once_and_again_only_when_another(tmp_path, monkeypatch):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    first = api.measure('calls', ds, samples=['a', 'b'])
    assert runlog.head_assets() == config.assets_text() and 'Assets:' not in first.text
    monkeypatch.setattr(config, 'assets_text', lambda: 'Assets: /patched (content sha256 0)')
    other = api.measure('calls', ds, samples=['a', 'b'])
    assert other.text.rstrip().endswith('Assets: /patched (content sha256 0)')


def test_a_failed_call_ends_with_a_line(tmp_path, monkeypatch):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    with pytest.raises(api.MeasureError):
        api.measure('calls', ds, samples=['a', 'b'], nonsense=1)
    lines = runlog.entries()
    assert [(x['kind'], x['name'], x['status']) for x in lines] == [('measure', 'calls', 'failed')]
    assert 'MeasureError' in lines[0]['result']


def test_depth_not_redone_is_a_problem_with_its_action(tmp_path, monkeypatch, capsys):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 50})
    result = api.measure('calls', ds, samples=['a', 'b'], depth_draws=0)
    depth = [p for p in result.problems if p['kind'] == 'depth']
    assert len(depth) == 1 and 'depth_draws=1' in depth[0]['action'] and result.status == '1 problem, 0 open forks'
    assert runlog.entries()[0]['status'] == '1 problem, 0 open forks'


def test_a_method_flag_is_a_validity_problem(tmp_path):
    class Job:
        label, notes, error, tables = 'a', [], '', {}
        facts = {'method_flags': {'objects_not_independent': ['off-centre null for A-to-B -1.72']}}

    record = {'name': 'm', 'summary': {'columns': ['p']}, 'p_counts': {'p': 'genes'}}
    result = api.MeasureResult('m', record, {}, {}, {'a': Job()}, tmp_path)
    api._findings(result, [], [], [], {}, {}, {}, [], None, [], {}, 0, 'registry')
    flags = [p for p in result.problems if p['kind'] == 'validity']
    assert flags and flags[0]['object'] == 'objects_not_independent' and 'hic describe' in flags[0]['action']


def test_lines_are_numbered_in_order(tmp_path):
    runlog.write('measure', 'first', 'ok', tmp_path / 'a' / 'RESULT.md', work=tmp_path)
    runlog.write('query', 'second', '2 problems', tmp_path / 'b' / 'RESULT.md', work=tmp_path, label='x')
    lines = runlog.entries(tmp_path)
    assert [(x['number'], x['name'], x['label'], x['status']) for x in lines] == \
        [(1, 'first', None, 'ok'), (2, 'second', 'x', '2 problems')]
    assert lines[1]['result'] == str(tmp_path / 'b' / 'RESULT.md')


def test_numbers_stay_unique_when_a_compared_value_has_spaces_and_calls_end_side_by_side(tmp_path):
    """A compare whose value name holds spaces wrote a line the number pattern missed, so every later call
    took the same number; the numbers stay unique and increasing, and .problems.json carries the same ones."""
    import json
    from concurrent.futures import ThreadPoolExecutor
    runlog.write('measure', 'site_stripe_profile', 'ok', tmp_path / 'a' / 'RESULT.md', work=tmp_path, label='agg')
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda i: runlog.write('compare', 'O/E site-to-flank mean', 'ok',
                                                   tmp_path / f'c{i}' / 'RESULT.md', work=tmp_path, label=f'l{i}'),
                            range(12)))
    assert sorted(got) == list(range(2, 14))
    lines = runlog.entries(tmp_path)
    assert [x['number'] for x in lines] == list(range(1, 14))
    assert {x['name'] for x in lines[1:]} == {'O/E site-to-flank mean'}
    stored = json.loads((tmp_path / runlog.PROBLEMS_STORE).read_text())['calls']
    assert [c['call'] for c in stored] == list(range(1, 14))
