"""Coming back to the calls of a work folder: the record a call keeps while it runs and `hic wait` reads, the one
line per session or call of `hic history` and of a bare `hic`, the ledger as a table."""
import json
import os
from threading import Barrier

from hicrun import api, calls, cli, config, run, runlog, schedule

from test_given_sets import _two_maps


def test_a_call_keeps_a_record_that_ends_with_its_run_log_line(tmp_path, monkeypatch, capsys):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    result = api.measure('calls', ds, samples=['a', 'b'])
    [rec] = calls.records()
    assert rec['state'] == 'ended' and rec['kind'] == 'measure' and rec['name'] == 'calls'
    assert rec['number'] == result.entry and rec['result'] == str(result.result_path)
    assert rec['pid'] == os.getpid() and rec['started'][-6] in '+-'          # local time with its offset
    lines = []
    assert calls.wait(rec['id'], out=lines.append) == 0 and str(result.result_path) in '\n'.join(lines)
    assert calls.wait(str(result.entry), out=lambda _: 0) == 0
    assert calls.wait(out=lambda _: 0) == 0                                 # no call is running


def test_a_call_that_raises_ends_its_record_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)

    def boom():
        raise RuntimeError('no')
    try:
        api._logged('measure', 'x', None, boom, lambda stop: {})
    except RuntimeError:
        pass
    [rec] = calls.records()
    assert rec['state'] == 'ended' and rec['status'] == 'failed' and calls.wait(rec['id'], out=lambda _: 0) == 1


def test_run_many_counts_the_jobs_of_the_call_it_runs_in(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    monkeypatch.setattr(run, 'run_job', lambda cores=1, **job: job['n'])
    with runlog.call('query', 'q'):
        assert run.run_many([{'n': 1}, {'n': 2}, {'n': 3}], total_cores=2) == [1, 2, 3]
        rec = runlog.running().record
        assert (rec['jobs_total'], rec['jobs_done'], rec['state']) == (3, 3, 'running')
    assert calls.records()[0]['state'] == 'stopped'      # no run log line was written


def test_a_batch_that_fits_can_run_while_another_batch_waits_for_cores(monkeypatch):
    ready = Barrier(3)

    def job(cores, label):
        if label == 'large':
            ready.wait()
        with schedule.reserve(cores):
            return label

    def small():
        with schedule.reserve(1):
            ready.wait()
            return run.run_many([{'label': 'small'}])

    monkeypatch.setattr(run, 'run_job', job)
    with config.call_cores(2):
        large, small_result = schedule.parallel(
            lambda: run.run_many([{'label': 'large'}] * 2, cores_per_job=2), small)
    assert large == ['large', 'large'] and small_result == ['small']


def test_wait_stops_at_max_and_sees_a_killed_call(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    folder = tmp_path / runlog.CALLS
    folder.mkdir()
    rec = {'id': 'abc123', 'pid': os.getpid(), 'host': os.uname().nodename, 'kind': 'query', 'name': 'q',
           'label': None, 'started': '2026-12-08T05:00:00+09:00', 'state': 'running', 'step': 'measure m since 05:01',
           'jobs_total': 4, 'jobs_done': 1}
    (folder / 'abc123.json').write_text(json.dumps(rec))
    now = [0.0]
    lines = []
    code = calls.wait('abc', most=150, every=60, out=lines.append, sleep=lambda s: now.__setitem__(0, now[0] + s),
                      clock=lambda: now[0])
    assert code == 3 and now[0] >= 150                                      # gave up at --max, not before
    rec['pid'] = 2 ** 22 + 12345                                            # no such process
    (folder / 'abc123.json').write_text(json.dumps(rec))
    assert calls.wait('abc123', out=lambda _: 0) == 1
    assert calls.wait(out=lines.append) == 0                                # a gone call is not running


def test_history_names_a_running_call_before_any_has_ended(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    (tmp_path / runlog.CALLS).mkdir()
    rec = {'id': 'abc123', 'pid': os.getpid(), 'host': os.uname().nodename, 'kind': 'query', 'name': 'q',
           'label': None, 'started': '2026-12-08T05:00:00+09:00', 'state': 'running'}
    (tmp_path / runlog.CALLS / 'abc123.json').write_text(json.dumps(rec))
    text = calls.history_text()
    assert 'abc123' in text and 'query q' in text


def test_history_bare_hic_and_the_ledger_table(tmp_path, monkeypatch, capsys):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    assert calls.last_text() == ''
    result = api.measure('calls', ds, samples=['a', 'b'])
    work = config.work()
    session = work / 'sessions' / 's1'
    session.mkdir(parents=True)
    (session / 'answer.md').write_text('yes\n')
    (session / 'session.json').write_text(json.dumps({
        'id': 's1', 'question': 'Do they differ?', 'agent': 'claude', 'status': 'done',
        'started': '2099-01-01T10:00:00+00:00', 'ended': '2099-01-01T10:05:00+00:00', 'answer': 'answer.md',
        'runlog_from': 99, 'runlog_to': 98, 'calls': []}))
    text = calls.history_text()
    assert str(result.result_path) in text and 'session s1' in text and 'Do they differ?' in text
    capsys.readouterr()
    assert cli.main([]) == 0 and 'session s1' in capsys.readouterr().out
    rows = calls.ledger_rows()
    assert [r['kind'] for r in rows] == ['measure'] and rows[0]['name'] == 'calls' and rows[0]['time']
    assert cli.main(['ledger']) == 0 and json.loads(capsys.readouterr().out.splitlines()[0])['id']   # piped: JSON lines
    assert cli.main(['ledger', '--json']) == 0 and json.loads(capsys.readouterr().out.splitlines()[0])['id']
    import sys
    monkeypatch.setattr(sys.stdout, 'isatty', lambda: True, raising=False)
    assert cli.main(['ledger']) == 0 and 'kind' in capsys.readouterr().out.splitlines()[0]    # a terminal: a table


def test_the_skill_lets_claude_run_hic():
    from hicrun.setup import agents
    text = agents.skill_text()
    import yaml
    head = yaml.safe_load(text.split('---')[1])
    rules = [r.strip() for r in head['allowed-tools'].split(',')]
    assert rules == agents.CLAUDE_RULES and 'Bash(hic query *)' in rules and 'Bash(hic list)' in rules


def test_hic_python_runs_a_script_with_hicrun_importable(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    script = tmp_path / 'mine.py'
    script.write_text('import sys, hicrun\nprint(hicrun.__name__, sys.argv[1:])\n')
    src = Path(__file__).resolve().parents[1] / 'src'
    got = subprocess.run([sys.executable, '-m', 'hicrun', 'python', str(script), 'x'], capture_output=True, text=True,
                         env={'PATH': '/usr/bin:/bin', 'PYTHONPATH': str(src)}, cwd=tmp_path)
    assert got.returncode == 0 and got.stdout.strip() == "hicrun ['x']"


def test_methods_come_from_the_ledger_of_the_run(tmp_path, monkeypatch):
    from hicrun import catalog, methods
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    prov = {'core_commit': 'c' * 40, 'hicrun_version': '0.9', 'assets_commit': 'a' * 40}
    folder = tmp_path / 'queries' / 'q-1'
    rows = [
        {'id': 'j1', 'time': '2026-12-08T05:00:00+0900', 'caller': {'query': 'q', 'id': 'q1'}, 'kind': 'job',
         'measure': 'm', 'label': 'a', 'key': 'k1', 'reused': False, 'params': {'window': 500000, '_x': 1},
         'recipe': 'm.py', 'image': 'img', 'image_digest': 'sha256:' + 'd' * 64, 'image_source': 'docker.io/x@sha256:d',
         'engine': 'apptainer'},
        {'id': 'j2', 'time': '2026-12-08T05:00:01+0900', 'caller': {'query': 'q', 'id': 'q1'}, 'kind': 'job',
         'measure': 'm', 'label': 'b', 'key': 'k1', 'reused': True, 'params': {'window': 1000000}},
        {'id': 'm1', 'time': '2026-12-08T05:00:02+0900', 'caller': {'query': 'q', 'id': 'q1'}, 'kind': 'measure',
         'measure': 'm', 'jobs': ['j1', 'j2'], 'changed': {'window': 1}, 'provenance': prov},
        {'id': 'q1', 'time': '2026-12-08T05:00:03+0900', 'caller': 'direct', 'kind': 'query', 'query': 'q',
         'folder': str(folder), 'params': {'reference': 'UT', 'condition': 'IAA', 'genes': None}, 'dataset': 'gone',
         'provenance': prov},
    ]
    (tmp_path / 'ledger.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    (tmp_path / 'RUNLOG.md').write_text(f'# Run log\n\n1. 20:00:03 query q: ok — {folder / "RESULT.md"}\n')
    recs = {'q': {'sources': ['Crane E. et al. 2015, Nature 523:240-244']},
            'm': {'sources': ['Crane E. et al. 2015, Nature 523:240-244', 'Tool T. 2020, doi 10.1234/abc.5']}}
    monkeypatch.setattr(catalog, 'get', lambda name: ('x', recs[name]))
    monkeypatch.setattr(catalog, 'images', lambda: {'img': {'contains': 'cooler 0.9.3, cooltools 0.7.0 (note)'}})
    text = methods.methods(bib=True)                         # the last call
    assert 'cccccccccc' in text and 'aaaaaaaaaa' in text and 'reference=UT' in text
    assert '500000' in text and '1000000' in text and '_x' not in text     # each value a job ran with; no private one
    assert 'sha256:' + 'd' * 64 in text and 'docker.io/x@sha256:d' in text
    assert text.count('Crane E. et al. 2015') == 1 and '10.1234/abc.5' in text      # each source once
    # a paragraph a paper takes first: the run's date from its records, the settings it gave; the question not a heading
    head, paragraph, drafted = text.split('\n\n')[:3]
    assert head == '# Methods' and paragraph.startswith('Hi-C contact maps of dataset gone')
    assert 'Settings given in the run: q reference=UT, condition=IAA; m window=500000|1000000;' in paragraph
    assert drafted.startswith('Drafted from the records of call 1') and '2026-12-08' in drafted


def test_methods_leave_out_failed_jobs_and_the_parameters_a_given_input_was_not_made_with(tmp_path, monkeypatch):
    # reference_loops with calls= given: its calling settings were not read (api._made: _not_read); a job that failed
    # computed nothing
    from hicrun import catalog, methods
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    prov = {'core_commit': 'c' * 40, 'assets_commit': 'a' * 40}
    folder = tmp_path / 'reference_loops' / 'x-0123456789'
    rows = [
        {'id': 'j1', 'kind': 'job', 'caller': 'direct', 'measure': 'reference_loops', 'label': 'group', 'reused': False,
         'params': {'set': 'union', 'dots_resolutions': [10000, 25000], 'match_tolerance_bp': 20000}},
        {'id': 'j2', 'kind': 'job', 'caller': 'direct', 'measure': 'reference_loops', 'label': 'group', 'error': True,
         'params': {'set': 'union', 'dots_resolutions': [10000, 25000], 'match_tolerance_bp': 20000}},
        {'id': 'm1', 'time': '2026-12-08T05:00:02+0900', 'caller': 'direct', 'kind': 'measure', 'measure': 'reference_loops',
         'folder': str(folder), 'jobs': ['j1', 'j2'], 'errors': 1, 'provenance': prov,
         'params': {'set': 'union', 'dots_resolutions': [10000, 25000], '_not_read': ['dots_resolutions']}},
    ]
    (tmp_path / 'ledger.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    (tmp_path / 'RUNLOG.md').write_text(f'# Run log\n\n1. 20:00:02 measure reference_loops: ok — {folder / "RESULT.md"}\n')
    monkeypatch.setattr(catalog, 'get', lambda name: ('measure', {'sources': []}))
    monkeypatch.setattr(catalog, 'images', lambda: {})
    text = methods.methods()
    assert '1 computed' in text                                         # the failed job is not counted
    assert 'match_tolerance_bp=20000' in text and 'dots_resolutions' not in text


def test_the_first_call_after_an_image_change_says_why_jobs_recompute(tmp_path, monkeypatch):
    import io
    from hicrun import catalog
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    monkeypatch.setattr(run, '_IMAGES_SAID', set())
    registry = {'img': {'sha256': 'b' * 64, 'source': {'docker': 'quay.io/x/img@sha256:' + 'c' * 64}}}
    monkeypatch.setattr(catalog, 'images', lambda: registry)
    rows = [{'id': f'j{i}', 'kind': 'job', 'image': 'img', 'image_digest': 'a' * 64, 'reused': False}
            for i in range(3)]
    (tmp_path / 'ledger.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    err = io.StringIO()
    [line] = run.image_changes([{'image_name': 'img'}], out=err)        # an upgrade: a, then b registered
    assert 'aaaaaaaaaaaa' in line and 'bbbbbbbbbbbb' in line
    assert run.image_changes([{'image_name': 'img'}], out=err) == []        # once per process
    monkeypatch.setattr(run, '_IMAGES_SAID', set())
    rows = [dict(r, image_digest='sha256:' + 'c' * 64) for r in rows]     # run by another engine, same image
    (tmp_path / 'ledger.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    assert run.image_changes([{'image_name': 'img'}], out=err) == []        # the same content: nothing to say


def test_ledger_times_with_an_offset_without_colon_are_read():
    from hicrun.ui.history import when
    assert when('2026-12-08T06:21:03+0900') == when('2026-12-08T06:21:03+09:00') is not None


def test_wait_takes_several_calls_as_its_own_hint_names_them(tmp_path, monkeypatch):
    from hicrun import calls
    seen = []
    monkeypatch.setattr(calls, 'wait', lambda key, most, every: seen.append(key) or 0)
    assert calls.main(['wait', 'abc123', 'def456']) == 0 and seen == [['abc123', 'def456']]
    assert calls.main(['wait']) == 0 and seen[-1] is None


def test_wait_only_defaults_to_its_own_calls(tmp_path, monkeypatch):
    monkeypatch.setenv('HICRUN_SESSION_ID', 'mine')
    folder = tmp_path / runlog.CALLS
    folder.mkdir()
    rec = {'id': 'abc123', 'session_id': 'theirs', 'state': 'running', 'kind': 'query', 'name': 'q',
           'started': '2026-12-08T05:00:00+09:00'}
    (folder / 'abc123.json').write_text(json.dumps(rec))
    lines = []
    assert calls.wait(work=tmp_path, most=0, out=lines.append) == 0
    assert 'abc123' not in ''.join(lines)
    assert calls.wait('abc123', work=tmp_path, most=0, out=lines.append) == 3
