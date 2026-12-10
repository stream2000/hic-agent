"""Coming back to the calls of a work folder: the record a call keeps while it runs and `hic wait` reads, the one
line per session or call of `hic history` and of a bare `hic`, the ledger as a table."""
import json
import os

from hicrun import api, calls, cli, config, run, runlog

from test_given_sets import _two_maps


def test_a_call_keeps_a_record_that_ends_with_its_run_log_line(tmp_path, monkeypatch, capsys):
    ds, _ = _two_maps(tmp_path, monkeypatch, {'a': 100, 'b': 100})
    result = api.measure('calls', ds, samples=['a', 'b'])
    [rec] = calls.records()
    assert rec['state'] == 'ended' and rec['kind'] == 'measure' and rec['name'] == 'calls'
    assert rec['number'] == result.entry and rec['result'] == str(result.result_path)
    assert rec['pid'] == os.getpid() and rec['started'][-6] in '+-'          # local time with its offset
    lines = []
    assert calls.wait(rec['id'], out=lines.append) == 0
    assert lines[0].endswith(str(result.result_path)) and lines[1] == f'Read it whole: {result.result_path}'
    lines.clear()
    assert calls.wait(str(result.entry), out=lines.append) == 0 and 'ok' in lines[0] or 'problem' in lines[0]
    lines.clear()
    assert calls.wait(out=lines.append) == 0 and 'no call is running' in lines[0]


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
        assert 'jobs done 3/3' in calls.heartbeat(rec)
    assert calls.records()[0]['state'] == 'stopped'      # no run log line was written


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
    beats = [x for x in lines if x.startswith('hic wait: [abc123]')]
    assert code == 3 and len(beats) == 3 and all('still running' in x for x in beats[1:])   # nothing changed after 0 s
    assert 'step measure m' in lines[0] and 'jobs done 1/4' in lines[0] and '`hic wait abc123`' in lines[-1]
    rec['pid'] = 2 ** 22 + 12345                                            # no such process
    (folder / 'abc123.json').write_text(json.dumps(rec))
    lines.clear()
    assert calls.wait('abc123', out=lines.append) == 1 and 'without a result' in lines[-1]
    assert calls.wait(out=lines.append) == 0                                # a gone call is not running


def test_history_names_a_running_call_before_any_has_ended(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    (tmp_path / runlog.CALLS).mkdir()
    rec = {'id': 'abc123', 'pid': os.getpid(), 'host': os.uname().nodename, 'kind': 'query', 'name': 'q',
           'label': None, 'started': '2026-12-08T05:00:00+09:00', 'state': 'running'}
    (tmp_path / runlog.CALLS / 'abc123.json').write_text(json.dumps(rec))
    text = calls.history_text()
    assert 'No session' not in text and 'running now: [abc123] query q' in text and 'hic wait abc123' in text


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
    lines = calls.history_text().splitlines()
    assert 'call 1: measure calls' in lines[0] and str(result.result_path) in lines[0]
    assert 'session s1 (claude, done, 0 calls): "Do they differ?"' in lines[1] and lines[-1].endswith('hic ui')
    capsys.readouterr()
    assert cli.main([]) == 0
    out = capsys.readouterr().out
    assert 'Last: ' in out and 'session s1' in out and '`hic ui`' in out
    rows = calls.ledger_rows()
    assert [r['kind'] for r in rows] == ['measure'] and rows[0]['name'] == 'calls' and rows[0]['time']
    assert cli.main(['ledger']) == 0 and json.loads(capsys.readouterr().out.splitlines()[0])['id']   # piped: JSON lines
    assert cli.main(['ledger', '--json']) == 0 and json.loads(capsys.readouterr().out.splitlines()[0])['id']
    import sys
    monkeypatch.setattr(sys.stdout, 'isatty', lambda: True, raising=False)
    assert cli.main(['ledger']) == 0 and 'kind' in capsys.readouterr().out.splitlines()[0]    # a terminal: a table


def test_the_skill_lets_claude_run_hic_and_says_where_scripts_go():
    from hicrun.setup import agents
    text = agents.skill_text()
    import yaml
    head = yaml.safe_load(text.split('---')[1])
    rules = [r.strip() for r in head['allowed-tools'].split(',')]
    assert rules == agents.CLAUDE_RULES and 'Bash(hic query *)' in rules and 'Bash(hic list)' in rules
    assert '`hic wait`' in text and 'hic python <script>' in text and 'not in /tmp' in text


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


def test_the_demo_is_a_session_with_its_question_and_a_one_line_conclusion(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from hicrun.setup import demo
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    got = SimpleNamespace(status='1 problem', gates=[{'kind': 'design'}], readings=[
        {'label': 'switched, all bins', 'value': '4.4% (133 of 3,026)'},
        {'label': 'saddle strength, own E1 classes (log2 change)', 'value': '+1.06 (A +0.547, B +0.516)'}])
    line = demo.conclusion(got)
    assert line.startswith('After cohesin loss (IAA) 4.4% of bins switch between A and B and A and B segregate more '
                           '(saddle strength +1.06 log2); one map per condition') and line.endswith('.')
    assert 'read the page' in demo.conclusion(SimpleNamespace(status='ok', gates=[], readings=[]))
    # a default the data put in question (the maps' depth) goes into the sentence, as on the page's Choices line
    got.choices = [{'param': 'depth_draws', 'value': 0, 'how': 'data',
                    'fact': 'maps differ in depth: 3.8× (median cis contacts of UT and IAA); rerun with depth_draws=1 '
                            'to read at equal depth'},
                   {'param': 'class_set', 'value': 'both', 'how': 'default'}]
    assert demo.conclusion(got).endswith('not yet between conditions; read at depth_draws=0, though maps differ in '
                                         'depth: 3.8× (median cis contacts of UT and IAA); rerun with depth_draws=1 to '
                                         'read at equal depth.')
    session = demo.Session()
    with runlog.in_session(session.id), runlog.call('query', 'compartment_comparison'):
        runlog.write('query', 'compartment_comparison', 'ok', tmp_path / 'q' / 'RESULT.md', work=tmp_path)
    session.end('done', line + '\n')
    rec = json.loads((session.folder / 'session.json').read_text())
    assert rec['question'] == demo.QUESTION and rec['agent'] == 'hic demo' and rec['status'] == 'done'
    assert rec['calls'] == ['q'] and rec['call_attribution'] == 'session_id'
    assert 'session ' in calls.last_text(tmp_path) and 'cohesin' in calls.last_text(tmp_path)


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
    assert text.startswith('# Methods: call 1 (query q)')
    assert 'hicrun 0.9 (HiCAgent; commit cccccccccc)' in text and 'asset set (commit aaaaaaaaaa)' in text
    assert 'query q ran with reference=UT, condition=IAA.' in text and '2 jobs (1 computed, 1 reused' in text
    assert '- **m** (recipe m.py): window=500000|1000000*' in text and '_x' not in text
    assert 'image img: sha256:' + 'd' * 64 + '; from docker.io/x@sha256:d; run with apptainer; holds cooler' in text
    assert text.count('Crane E. et al. 2015') == 1 and '2. Tool T. 2020' in text
    assert 'doi = {10.1234/abc.5}' in text and 'installed now' in text


def test_the_first_call_after_an_image_change_says_why_jobs_recompute(tmp_path, monkeypatch):
    import io
    from hicrun import catalog, fetch
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    monkeypatch.setattr(run, '_IMAGES_SAID', set())
    registry = {'img': {'sha256': 'b' * 64, 'source': {'docker': 'quay.io/x/img@sha256:' + 'c' * 64}}}
    monkeypatch.setattr(catalog, 'images', lambda: registry)
    rows = [{'id': f'j{i}', 'kind': 'job', 'image': 'img', 'image_digest': 'a' * 64, 'reused': False}
            for i in range(3)]
    (tmp_path / 'ledger.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    err = io.StringIO()
    [line] = run.image_changes([{'image_name': 'img'}], out=err)        # an upgrade: a, then b registered
    assert 'the 3 earlier job(s)' in line and 'aaaaaaaaaaaa -> bbbbbbbbbbbb' in line and 'recomputed' in line
    assert run.image_changes([{'image_name': 'img'}], out=err) == []        # once per process
    monkeypatch.setattr(run, '_IMAGES_SAID', set())
    rows = [dict(r, image_digest='sha256:' + 'c' * 64) for r in rows]     # run by another engine, same image
    (tmp_path / 'ledger.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    assert run.image_changes([{'image_name': 'img'}], out=err) == []        # the same content: nothing to say


def test_ledger_times_with_an_offset_without_colon_are_read():
    from hicrun.ui.history import when
    assert when('2026-12-08T06:21:03+0900') == when('2026-12-08T06:21:03+09:00') is not None


def test_a_source_splits_into_its_work_and_note():
    from hicrun.methods import _citation
    assert _citation('Crane E. et al. 2015, Nature 523:240-244 (insulation square)') == \
        ('Crane E. et al. 2015, Nature 523:240-244', 'insulation square')
    assert _citation({'Abdennur N. et al. 2024, PLoS Comput Biol 20:e1012067 (cooltools': 'eigs_cis, saddle)'}) == \
        ('Abdennur N. et al. 2024, PLoS Comput Biol 20:e1012067', 'cooltools: eigs_cis, saddle')
    assert _citation('Johnstone S.E. et al. 2020, Cell 182:1474-1489, Fig. 2A')[1] == 'Fig. 2A'


def test_the_demo_plan_names_the_downloads_it_still_needs(tmp_path, monkeypatch):
    from hicrun.setup import demo
    monkeypatch.setattr(config, 'images', lambda: tmp_path)
    monkeypatch.setattr(demo, 'folder', lambda: tmp_path)
    line = demo.plan_text()
    assert line.startswith('hic demo: about 10 min the first time') and 'GB of maps' in line and ' image (' in line
