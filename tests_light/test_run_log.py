"""The run log (<work>/RUNLOG.md): one entry per call the agent makes, appended when the call ends; none for a call
made inside a query or inside another call; the call prints one pointer line; nothing of it enters a job or a result
folder's name."""
import io
import threading
import time

import pytest

from hicrun import api, config, ledger, run, runlog

from test_registered_inputs import _two_maps


def _calls(seen):
    return [j for j in seen if j['measure'] == 'calls']


def test_one_entry_per_direct_call_and_a_pointer_line(tmp_path, monkeypatch, capsys):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 50})
    result = api.measure('calls', ds, samples=['a', 'b'])     # with its equal-depth branch and the registered reading
    assert len(_calls(seen)) == 6 and result.equal_depth and result.beside
    assert [(n, kind, name) for n, kind, name in runlog.entries()] == [(1, 'measure', 'calls')]
    assert result.entry == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert err == [runlog.pointer(1, 'calls')]                  # the call prints the pointer, not the entry
    text = runlog.path().read_text()
    assert 'depth ratio 2' in text and 'redone at equal depth' in text
    assert str(result.values_path) in text and 'Registered reading beside' in text
    api.measure('calls', ds, samples=['a', 'b'])               # asked again (reused): its own entry
    assert [n for n, _, _ in runlog.entries()] == [1, 2]


def test_no_entry_inside_a_query_and_the_jobs_are_the_same(tmp_path, monkeypatch, capsys):
    # same depth: no branch whose inputs name the fake's job folders
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    direct = api.measure('calls', ds, samples=['a', 'b'])
    jobs_direct, n = [dict(j) for j in seen], len(seen)
    with ledger.inside_query('some_query', 'q1'):
        inner = api.measure('calls', ds, samples=['a', 'b'])
    assert [n for n, _, _ in runlog.entries()] == [1] and inner.entry is None
    assert [dict(j) for j in seen[n:]] == jobs_direct          # the run log changes no job
    assert inner.folder == direct.folder                       # nor the result folder's name
    assert 'RUNLOG' not in repr(jobs_direct) and not any(k.startswith('_log') for k in direct.params)


def test_a_query_writes_one_entry_with_its_answer_block(tmp_path, monkeypatch, capsys):
    ds, seen = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    code = tmp_path / 'q.py'
    code.write_text('def run(hic, ds, params, folder):\n'
                    "    m = hic.measure('calls', ds, samples=['a', 'b'])\n"
                    "    return hic.QueryResult('q', folder, {'calls': m}, answer='## For your answer\\nPart one: 3.')\n")
    record = {'name': 'q', 'code': 'q.py', 'parameters': {}}
    get = api.catalog.get
    monkeypatch.setattr(api.catalog, 'get', lambda name: ('query', record) if name == 'q' else get(name))
    monkeypatch.setattr(api.catalog, 'query_code', lambda r: code)
    out = api.query('q', ds)
    assert [(kind, name) for _, kind, name in runlog.entries()] == [('query', 'q')] and out.entry == 1
    text = runlog.path().read_text()
    assert '## For your answer\nPart one: 3.' in text and 'no failed jobs' in text
    assert capsys.readouterr().err.strip().splitlines() == [runlog.pointer(1, 'q')]


def test_a_failed_call_ends_with_an_entry(tmp_path, monkeypatch):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    with pytest.raises(api.MeasureError):
        api.measure('calls', ds, samples=['a', 'b'], nonsense=1)
    assert [(kind, name) for _, kind, name in runlog.entries()] == [('measure', 'calls')]
    assert 'FAILED' in runlog.path().read_text()


def test_facts_merge_across_samples_and_the_odd_one_comes_first():
    facts = [(f's{i}', f'5 regions have no track values and are left out: chr13_p, chr21_p') for i in range(14)]
    facts.insert(3, ('s9', 'the registry records balancing as not converged at 100000 bp'))
    facts += [('s1', 'map read at 120 kb'), ('s2', 'map read at 80 kb')]
    merged = runlog.merge_facts(facts, [f's{i}' for i in range(14)])
    assert merged[0] == 's9: the registry records balancing as not converged at 100000 bp'
    assert '14 samples (s0, s1, s2, s3, +10 more): 5 regions have no track values and are left out: chr13_p, chr21_p' in merged
    assert '2 samples (s1, s2): map read at 80-120 kb' in merged and len(merged) == 3


def test_a_method_flag_reaches_the_entry(tmp_path):
    class Job:
        label, notes = 'a', []
        facts = {'method_flags': {'objects_not_independent': ['off-centre null for A-to-B -1.72']}}

    record = {'name': 'm', 'summary': {'columns': ['p']}, 'p_counts': {'p': 'genes'}}
    params = {'_p_line': api._p_line(record, ['p'])}
    result = api.MeasureResult('m', record, params, {}, {'a': Job()}, tmp_path)
    result.log = api._log_info(result, record, [], {}, None, [], 0, {}, False, '')
    text = '\n'.join(runlog.measure_entry(result))
    assert 'method note objects_not_independent: off-centre null for A-to-B -1.72' in text
    assert 'p and q count: p = genes' in text


def test_hic_wait_returns_when_a_call_ends(tmp_path):
    jobs = tmp_path / 'jobs' / 'm' / 'a-k'
    jobs.mkdir(parents=True)
    (jobs / '.lock').write_text('')
    import fcntl
    lock = open(jobs / '.lock')
    fcntl.flock(lock, fcntl.LOCK_EX)                           # a job still running

    def end_call():
        time.sleep(0.2)
        runlog.write('query', 'q', ['Status: fine.'], work=tmp_path, out=io.StringIO())

    threading.Thread(target=end_call).start()
    out = io.StringIO()
    assert run.wait(timeout=10, poll=0.05, work=tmp_path, out=out) == 0
    assert out.getvalue().splitlines()[-1] == runlog.pointer(1, 'q', tmp_path)
    assert 'Status: fine.' not in out.getvalue()               # the pointer, not the entry
    lock.close()


def test_pointer_names_the_entry_lines(tmp_path):
    runlog.write('measure', 'first', ['Status: fine.'], work=tmp_path)
    runlog.write('query', 'second', ['Status: fine.', '## For your answer', '- part'], work=tmp_path, label='x')
    lines = runlog.path(tmp_path).read_text().splitlines()
    first, last = runlog.spans(tmp_path)[2]
    assert lines[first - 1].startswith('## 2. query second (label x), ') and lines[first - 1].endswith(' UTC')
    assert lines[last - 1] == '- part'
    assert runlog.pointer(2, 'second', tmp_path).endswith(f'entry 2 (second), lines {first}-{last}')
