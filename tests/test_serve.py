"""`hic serve` and the results page of a session: what a session's answer rests on (hicrun.ui.blocks), the report
(hicrun.report), the run mode, the queue (hicrun.serve.jobs) and its MCP endpoint (hicrun.serve.mcp_http). Synthetic
records only; no agent, engine or network: the queue's child process and the agent's detection are faked."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.parse
import urllib.request

import pytest

from hicrun import config, ledger, report, runlog, ui
from hicrun.serve import jobs, mcp_http, profiles
from hicrun.setup import ask
from hicrun.ui import blocks, build
from hicrun.ui.history import History


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    monkeypatch.setenv('HICRUN_CONFIG', str(tmp_path / 'config.yaml'))
    (tmp_path / 'config.yaml').write_text('cores: 2\n')
    config.config.cache_clear()
    monkeypatch.delenv(runlog.SESSION_ENV, raising=False)
    monkeypatch.delenv('HICRUN_MODE', raising=False)
    yield tmp_path
    config.config.cache_clear()


PROBLEM = {'kind': 'design', 'object': 'contrasts', 'measure': 'm', 'n': 1, 'of': 1, 'unit': 'samples', 'items': ['g'],
           'text': 'one unit a condition.', 'means': 'no test is possible', 'action': 'register units'}


def _choice(param, value, how, text, decision='Which square.'):
    return {'param': param, 'value': value, 'how': how, 'text': text, 'decision': decision, 'of': 'q'}


def _call(work, name, sid, choices=(), problems=()):
    folder = work / 'queries' / f'{name}-{len(list((work / "queries").glob("*"))) if (work / "queries").is_dir() else 0}'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'RESULT.md').write_text(f'# query {name}\n\n## Result\nrows\n')
    with runlog.call('query', name):
        ledger.append(kind='query', query=name, folder=str(folder), changed={'window': {'default': 5, 'value': 3}})
        runlog.write('query', name, 'ok', folder / 'RESULT.md', problems=list(problems), choices=list(choices))


def _session(work, sid='20261209-000000-abcd', **extra):
    folder = work / 'sessions' / sid
    folder.mkdir(parents=True, exist_ok=True)
    record = {'id': sid, 'question': 'Do boundaries weaken?', 'agent': 'claude', 'model': '', 'status': 'done',
              'started': '2026-12-09T10:00:00+09:00', 'ended': '2026-12-09T10:05:00+09:00', 'answer': 'answer.md',
              'transcript': 'transcript.jsonl', 'call_attribution': 'session_id', 'calls': [], 'mode': 'interactive',
              'spec': {'submitted_by': 'me', 'profile': {'name': 'Claude Code'}, 'assets': {'ref': 'main', 'sha': 'abc1234def'},
                       'data': ['d']}, **extra}
    (folder / 'session.json').write_text(json.dumps(record))
    (folder / 'answer.md').write_text('Boundaries weaken.\n')
    return folder


def _two_calls(work, monkeypatch, sid='20261209-000000-abcd'):
    folder = _session(work, sid)
    monkeypatch.setenv(runlog.SESSION_ENV, sid)
    choices1 = [_choice('window', 500000, 'default', 'window = 500000 (default)'),
                _choice('callers', 'insulation', 'changed', "callers = 'insulation' (your change; default 'insulation+dihmm')")]
    _call(work, 'q', sid, choices1, [PROBLEM])
    _call(work, 'q', sid, [_choice('window', 500000, 'default', 'window = 500000 (default)'),
                           _choice('flank', 5, 'lab', 'flank = 5 (laboratory default)')], [PROBLEM])
    monkeypatch.delenv(runlog.SESSION_ENV)
    return folder


def test_what_the_answer_rests_on_lists_each_choice_once_with_who_set_it_and_each_problem_once(work, monkeypatch):
    _two_calls(work, monkeypatch)
    session = History(work).sessions[0]
    calls = session['items']
    assert len(calls) == 2
    who = {(g['param'], g['who']) for g in blocks.decisions(calls, session)}
    assert who == {('window', 'default'), ('callers', 'agent'), ('flank', 'lab')}
    window = next(g for g in blocks.decisions(calls, session) if g['param'] == 'window')
    assert window['calls'] == [1, 2]
    problems = blocks.care(calls)
    assert len(problems) == 1 and problems[0]['calls'] == [1, 2] and problems[0]['title'].startswith('Design: contrasts')
    summary = ' | '.join(blocks.summary(session, calls))
    assert 'set by the agent: callers=insulation' in summary and 'fixed beforehand: flank=5' in summary
    assert '1 thing to handle' in summary


def test_the_session_page_shows_the_answer_then_folded_blocks_and_uses_html_where_the_run_wrote_it(work, monkeypatch):
    folder = _two_calls(work, monkeypatch)
    site = work / 'site'
    site.mkdir()
    build(History(work), site, datasets={}, catalog_groups=[])
    page = (site / 'session-20261209-000000-abcd.html').read_text()
    assert page.index('Boundaries weaken.') < page.index('What this answer rests on') < page.index('Call timeline')
    assert page.count('<details>') >= 5 and '<details open' not in page
    assert 'submitted by me' in page and 'Claude Code' in page and 'assets main abc1234' in page
    (folder / 'answer.html').write_text('<html><body><p class="x">HTML answer</p><script>alert(1)</script></body></html>')
    build(History(work), site, datasets={}, catalog_groups=[])
    page = (site / 'session-20261209-000000-abcd.html').read_text()
    assert 'HTML answer' in page and 'Boundaries weaken.' not in page and 'alert(1)' not in page


def test_a_result_html_beside_result_md_is_used_as_it_is(work, monkeypatch):
    _two_calls(work, monkeypatch)
    result = sorted((work / 'queries').glob('q-*'))[0] / 'RESULT.html'
    result.write_text('<body><h2>Our own result page</h2></body>')
    site = work / 'site'
    site.mkdir()
    build(History(work), site, datasets={}, catalog_groups=[])
    assert 'Our own result page' in (site / 'call-1.html').read_text()
    assert 'Our own result page' not in (site / 'call-2.html').read_text()


def test_a_session_without_spec_or_mode_still_has_a_page(work, monkeypatch):
    _two_calls(work, monkeypatch)
    path = work / 'sessions' / '20261209-000000-abcd' / 'session.json'
    record = json.loads(path.read_text())
    for key in ('spec', 'mode'):
        record.pop(key)
    path.write_text(json.dumps(record))
    site = work / 'site'
    site.mkdir()
    build(History(work), site, datasets={}, catalog_groups=[])
    assert 'What this answer rests on' in (site / 'session-20261209-000000-abcd.html').read_text()


def test_the_report_is_one_standalone_page_and_the_public_one_leaves_out_the_agents_steps(work, monkeypatch):
    folder = _two_calls(work, monkeypatch)
    (folder / 'transcript.jsonl').write_text(json.dumps(
        {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'id': 'a',
                                                       'input': {'command': 'hic secret-step'}}]}}) + '\n')
    path = report.build(work, '20261209-0000', 'public')
    page = path.read_text()
    assert path == folder / 'report' / 'report.html'
    assert 'Boundaries weaken.' in page and 'Choices the answer depends on' in page and 'hic secret-step' not in page
    assert 'href="call-' not in page and 'index.html' not in page          # nothing to link to: it stands alone
    with pytest.raises(ValueError, match='no session'):
        report.build(work, 'nope')


def test_the_run_mode_is_batch_unless_said_and_a_batch_session_gets_no_report(work, monkeypatch):
    assert report.mode() == 'batch'
    monkeypatch.setenv('HICRUN_MODE', 'interactive')
    assert report.mode() == 'interactive'
    monkeypatch.setenv('HICRUN_MODE', 'bogus')
    with pytest.raises(ValueError, match='one of batch, interactive'):
        report.mode()
    folder = _session(work, mode='batch')
    ask._report(work, '20261209-000000-abcd', folder, json.loads((folder / 'session.json').read_text()), lambda *_: None)
    assert not (folder / 'report').exists()


@pytest.fixture
def queue_env(work, monkeypatch):
    monkeypatch.setattr(profiles, 'load', lambda: [{'name': 'Claude Code', 'harness': 'claude', 'model': '', 'env': {},
                                                    'note': ''}])
    monkeypatch.setattr(jobs.agent_setup, 'detect', lambda: [{'name': 'claude', 'logged_in': 'yes', 'login_command': 'x'}])
    monkeypatch.setattr(jobs.ask_setup, 'check_access', lambda *_: 'docker')
    monkeypatch.setattr(jobs.data, 'datasets', lambda: {'demo': 'x.yaml'})
    return work


def test_submit_records_a_queued_session_with_its_spec_and_refuses_what_cannot_run(queue_env):
    sid = jobs.submit('Do boundaries weaken?', ['demo'], 'Claude Code', via='web', user='lab')
    record = json.loads((queue_env / 'sessions' / sid / 'session.json').read_text())
    assert record['status'] == 'queued' and record['mode'] == 'interactive'
    assert record['spec']['submitted_by'] == 'lab' and record['spec']['via'] == 'web'
    assert record['spec']['profile'] == {'name': 'Claude Code', 'harness': 'claude', 'model': ''}
    assert 'env' not in json.dumps(record)
    with pytest.raises(ValueError, match='give the question'):
        jobs.submit(' ', [], None)
    with pytest.raises(ValueError, match='not a registered dataset'):
        jobs.submit('q', ['nope'], None)
    with pytest.raises(ValueError, match='no profile'):
        jobs.submit('q', [], 'Other')
    assert jobs.cancel(sid) == 'cancelled'
    assert jobs.listing()[0]['status'] == 'cancelled'


def test_the_queue_starts_the_oldest_first_and_no_more_than_the_limit(queue_env, monkeypatch):
    ids = [jobs.submit(f'q{i}', [], None) for i in range(3)]
    started = []

    class Child:
        def poll(self):
            return None
    monkeypatch.setattr(jobs.subprocess, 'Popen', lambda argv, **kw: started.append(argv[-1]) or Child())
    monkeypatch.setenv('HICRUN_SERVE_MAX_JOBS', '2')
    queue = jobs.Queue()
    queue.tick()
    assert started == ids[:2]
    queue.tick()
    assert started == ids[:2]            # the two children count as running although their records say queued
    monkeypatch.setenv('HICRUN_SERVE_MAX_JOBS', '3')
    queue.tick()
    assert started == ids


def test_a_child_that_ends_without_a_record_fails_its_session(queue_env, monkeypatch):
    sid = jobs.submit('q', [], None)

    class Dead:
        def poll(self):
            return 1
    queue = jobs.Queue()
    queue.children[sid] = Dead()
    (queue_env / 'sessions' / sid / 'hic-ask.log').write_text('Traceback\nImportError: boom\n')
    queue.tick()
    record = json.loads((queue_env / 'sessions' / sid / 'session.json').read_text())
    assert record['status'] == 'failed' and 'ImportError: boom' in record['error']


def test_a_profile_never_shows_its_env_and_reads_a_key_from_its_file(work, tmp_path):
    key = tmp_path / 'key'
    key.write_text('secret-token\n')
    profile = {'name': 'Local', 'harness': 'claude', 'model': 'qwen', 'note': 'local',
               'env': {'ANTHROPIC_BASE_URL': 'http://127.0.0.1:8001', 'ANTHROPIC_AUTH_TOKEN': f'file:{key}'}}
    assert 'env' not in profiles.public(profile)
    assert profiles.resolved_env(profile)['ANTHROPIC_AUTH_TOKEN'] == 'secret-token'
    (tmp_path / 'profiles.yaml').write_text('profiles:\n  - {name: A, harness: claude}\n  - {name: A, harness: codex}\n')
    from hicrun import settings
    import unittest.mock as mock
    with mock.patch.object(settings, 'db_path', return_value=tmp_path / 'settings.db'):
        with pytest.raises(ValueError, match='names must differ'):
            profiles.load()


def test_the_mcp_endpoint_adds_the_job_tools_and_a_submitted_question_can_be_read_back(queue_env):
    listed = mcp_http.handle_body(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}))
    names = [t['name'] for t in listed['result']['tools']]
    assert {'hic_submit', 'hic_job', 'hic_cancel', 'hic_jobs', 'hic_profiles', 'hic_list'} <= set(names)

    def call(name, **args):
        reply = mcp_http.handle_body(json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                                                 'params': {'name': name, 'arguments': args}}))
        return reply['result']['content'][0]['text'], reply['result']['isError']
    text, failed = call('hic_submit', question='Do boundaries weaken?', data='demo')
    assert not failed and 'queued' in text
    sid = jobs.listing()[0]['id']
    assert json.loads((queue_env / 'sessions' / sid / 'session.json').read_text())['spec']['via'] == 'mcp'
    text, failed = call('hic_job', id=sid)
    assert not failed and 'queued' in text and 'Not finished' in text and 'weaken' in text
    text, failed = call('hic_submit', question='')
    assert failed and 'give the question' in text
    assert mcp_http.handle_body(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/initialized'})) is None
    text, _ = call('hic_cancel', id=sid)
    assert 'cancelled' in text


def test_a_finished_job_reads_back_with_its_answer_and_what_it_rests_on(queue_env, monkeypatch):
    _two_calls(queue_env, monkeypatch)
    text = mcp_http.job_text('20261209-000000-abcd')
    assert 'Answer:\nBoundaries weaken.' in text and 'What it rests on:' in text
    assert 'set by the agent: callers=insulation' in text and 'Page: http://127.0.0.1:8765/session-' in text


def test_the_server_serves_the_submit_page_and_refuses_a_bad_submission(queue_env, monkeypatch):
    monkeypatch.setattr(ui, 'build', lambda *a, **k: None)
    server = {}
    real_server = ui.ThreadingHTTPServer

    class Server(real_server):
        def __init__(self, address, handler):
            super().__init__(('127.0.0.1', 0), handler)
            server['it'] = self
    monkeypatch.setattr(ui, 'ThreadingHTTPServer', Server)
    threading.Thread(target=ui.serve, args=(queue_env, 0), kwargs={'serving': True}, daemon=True).start()
    while 'it' not in server:
        pass
    port = server['it'].server_port
    page = urllib.request.urlopen(f'http://127.0.0.1:{port}/submit').read().decode()
    assert 'Ask a question' in page and 'action="/submit"' in page and 'Claude Code' in page
    request = urllib.request.Request(f'http://127.0.0.1:{port}/submit', urllib.parse.urlencode({'question': ' '}).encode())
    with pytest.raises(urllib.error.HTTPError) as stop:
        urllib.request.urlopen(request)
    assert stop.value.code == 400 and 'give the question' in stop.value.read().decode()
    foreign = urllib.request.Request(f'http://127.0.0.1:{port}/submit', b'question=x', headers={'Origin': 'http://evil.example'})
    with pytest.raises(urllib.error.HTTPError) as stop:
        urllib.request.urlopen(foreign)
    assert stop.value.code == 403
    server['it'].shutdown()


from test_settings_mcp import _lab_measure, lab_config  # noqa: E402,F401  (the faked measure and the config of a lab)


def test_a_parameter_fixed_for_the_run_is_read_as_a_laboratory_default_that_says_so(tmp_path, monkeypatch, lab_config):
    from hicrun import api
    ds, seen = _lab_measure(tmp_path, monkeypatch)
    assert jobs.parse_parameters('calls.flank=5\n\n') == [{'target': 'calls', 'param': 'flank', 'value': 5}]
    with pytest.raises(ValueError, match='locked'):
        jobs.parse_parameters('calls.bins=20')
    with pytest.raises(ValueError, match='write <measure or query>.<parameter>=<value>'):
        jobs.parse_parameters('flank 5')
    with pytest.raises(ValueError, match="definition's default"):
        jobs.parse_parameters('calls.flank=3')
    result = api.measure('calls', ds, samples=['a', 'b'])
    assert all(j['params']['flank'] == 3 for j in seen if j['measure'] == 'calls')      # nothing fixed: the default
    monkeypatch.setenv('HICRUN_JOB_PARAMS', json.dumps([{'target': 'calls', 'param': 'flank', 'value': 5, 'by': 'me',
                                                         'at': '2026-12-09'}]))
    seen.clear()
    result = api.measure('calls', ds, samples=['a', 'b'])
    assert all(j['params']['flank'] == 5 for j in seen if j['measure'] == 'calls')
    assert settings.JOB_REASON in result.text and 'set by me' in result.text
    choice = next(c for c in result.choices if c['param'] == 'flank')
    session = {'agent': 'claude'}
    assert blocks.provenance(choice, {'record': {'changed': result.changed}}, session)[0] == 'job'
    seen.clear()
    api.measure('calls', ds, samples=['a', 'b'], flank=7)           # a value on the call still wins
    assert all(j['params']['flank'] == 7 for j in seen if j['measure'] == 'calls')


from hicrun import settings  # noqa: E402


def test_an_offered_asset_version_is_exported_once_from_git_and_an_unoffered_one_is_refused(tmp_path, monkeypatch, lab_config):
    import subprocess
    from hicrun.serve import assets as versions
    repo = tmp_path / 'assets'
    repo.mkdir()
    git = lambda *a: subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', *a],
                                    check=True, capture_output=True, text=True).stdout.strip()
    git('init', '-q', '-b', 'main')
    (repo / 'images.yaml').write_text('v: 1\n')
    git('add', '.')
    git('commit', '-q', '-m', 'one')
    first = git('rev-parse', 'HEAD')
    (repo / 'images.yaml').write_text('v: 2\n')
    git('commit', '-q', '-am', 'two')
    git('tag', 'old', first)
    monkeypatch.setattr(config, 'assets', lambda: repo)
    assert versions.refs() == []                                    # nothing offered until the laboratory says so
    settings.change('serve_asset_refs', 'old,missing', 'offer the old set')
    assert [r['ref'] for r in versions.refs()] == ['old']
    assert versions.resolve('old')['sha'] == first and versions.resolve('default')['sha'] == git('rev-parse', 'HEAD')
    with pytest.raises(ValueError, match='not offered'):
        versions.resolve('main')
    folder = versions.snapshot(first)
    assert (folder / 'images.yaml').read_text() == 'v: 1\n' and versions.snapshot(first) == folder


def _job_tables(work, label, measure, files):
    folder = work / 'jobs' / measure / label
    (folder / 'out').mkdir(parents=True)
    for name, text in files.items():
        (folder / 'out' / name).write_text(text)
    ledger.append(kind='job', measure=measure, label=label, folder=str(folder), params={'resolution': 10000},
                  context={'condition': 'c-' + label})


def test_the_report_draws_the_figures_the_session_has_tables_for_and_puts_them_last(work, monkeypatch):
    pytest.importorskip('matplotlib')
    sid = '20261209-111111-cccc'
    folder = _session(work, sid)
    monkeypatch.setenv(runlog.SESSION_ENV, sid)
    with runlog.call('query', 'curves'):
        folder_q = work / 'queries' / 'curves-1'
        folder_q.mkdir(parents=True)
        entry = ledger.append(kind='query', query='curves', folder=str(folder_q))
        for label, scale in (('s1', 1.0), ('s2', 0.8)):
            xs = [1e4 * 10 ** (i / 5) for i in range(15)]
            with ledger.inside_query('curves', entry['id']):
                _job_tables(work, label, 'decay_curve', {
                    'curve.tsv': 'distance_bp\tps\n' + ''.join(f'{x}\t{scale * (x / 1e4) ** -1}\n' for x in xs),
                    'derivative.tsv': 'distance_bp\tslope\n' + ''.join(f'{x}\t{-1 + 0.1 * (i % 3)}\n' for i, x in enumerate(xs)),
                    'summary.tsv': 'deriv_max_below_1mb_bp\n250000\n'})
        (folder_q / 'RESULT.md').write_text('# query curves\n\n## Result\nrows\n')
        runlog.write('query', 'curves', 'ok', folder_q / 'RESULT.md', problems=[], choices=[])
    monkeypatch.delenv(runlog.SESSION_ENV)
    page = report.build(work, sid).read_text()
    assert '<h2>Figures worth looking at</h2>' in page and 'Look for: Whether the curves keep the same shape' in page
    assert page.index('Figures worth looking at') > page.index('What this answer rests on')
    assert (folder / 'report' / 'figures' / '01-decay_curve.png').stat().st_size > 1000
    assert 'figures/01-decay_curve.png' in page


def test_a_figure_takes_only_the_parameters_it_declares(work):
    from hicrun import figures
    figure = figures.catalog()['decay_curve']
    assert figures.parameters(figure, {'max_series': '3'})['max_series'] == 3
    with pytest.raises(ValueError, match='no parameter'):
        figures.parameters(figure, {'colour': 'red'})


def test_run_again_fills_the_submit_form_from_the_earlier_session(queue_env):
    from hicrun.serve import web
    sid = jobs.submit('Do boundaries weaken?', [], None, user='me', parameters=[])
    form = web.form_from(sid)
    assert form['question'] == 'Do boundaries weaken?' and form['profile'] and form['parameters'] == ''
    assert web.form_from('../etc') == {} and web.form_from('nope') == {}


def test_a_registered_dataset_whose_map_is_not_on_the_server_is_refused_at_submit(queue_env, monkeypatch, tmp_path):
    reg = tmp_path / 'reg'
    reg.mkdir()
    (reg / 'demo.yaml').write_text('name: demo\nsamples:\n  A: {condition: c, files: {cool: {path: /nowhere/a.cool}}}\n')
    monkeypatch.setenv('HICRUN_REGISTRY', str(reg))
    config.config.cache_clear()
    monkeypatch.setattr(jobs.data, 'datasets', lambda: {'demo': reg / 'demo.yaml'})
    with pytest.raises(ValueError, match='/nowhere/a.cool'):
        jobs.submit('q?', ['demo'], 'Claude Code', user='me')


# ---- hic_run: a remote agent runs hic query, measure and compare on the server

def _fake_hic(monkeypatch, body):
    import sys
    from hicrun.serve import remote
    monkeypatch.setattr(remote, 'COMMAND', [sys.executable, '-c', body])
    return remote


def test_hic_run_opens_a_chat_session_and_returns_what_the_call_printed(work, monkeypatch):
    remote = _fake_hic(monkeypatch, 'import os, sys; print("ran", sys.argv[1:], os.environ["HICRUN_SESSION_ID"])')
    text, error = mcp_http.call('hic_run', {'question': 'Do boundaries weaken?', 'argv': ['query', 'tad', '--data', 'd']})
    assert not error and 'finished' in text and "ran ['query', 'tad', '--data', 'd']" in text
    sid = text.split('Session ')[1].split(',')[0]
    record = json.loads((work / 'sessions' / sid / 'session.json').read_text())
    assert record['mode'] == 'chat' and record['question'] == 'Do boundaries weaken?' and sid in text.split('ran')[1]
    again, _ = mcp_http.call('hic_run', {'session': sid, 'argv': ['measure', 'm']})     # the same session, the next run
    assert f'Session {sid}, run 2: finished' in again


def test_hic_run_runs_only_the_computing_commands(work, monkeypatch):
    _fake_hic(monkeypatch, 'print(1)')
    text, error = mcp_http.call('hic_run', {'question': 'q', 'argv': ['settings', 'set', 'x', '1']})
    assert error and 'query, measure, compare' in text
    text, error = mcp_http.call('hic_run', {'session': 'no-such', 'argv': ['query', 'x']})
    assert error and 'no session' in text
    text, error = mcp_http.call('hic_run', {'argv': []})
    assert error and 'query, measure, compare' in text
    assert not list((work / 'sessions').glob('*')) if (work / 'sessions').is_dir() else True       # a refusal opens no session


def test_hic_run_a_long_call_says_so_and_is_waited_for(work, monkeypatch):
    _fake_hic(monkeypatch, 'import time; time.sleep(2); print("done")')
    text, _ = mcp_http.call('hic_run', {'question': 'q', 'argv': ['query', 'x'], 'wait': 0})
    assert 'still running' in text and 'run=1' in text
    sid = text.split('Session ')[1].split(',')[0]
    final, _ = mcp_http.call('hic_run', {'session': sid, 'run': 1, 'wait': 50})
    assert 'finished' in final and 'done' in final


def test_a_failed_call_says_so(work, monkeypatch):
    _fake_hic(monkeypatch, 'import sys; print("no such query"); sys.exit(3)')
    text, error = mcp_http.call('hic_run', {'question': 'q', 'argv': ['query', 'x']})
    assert not error and 'failed (exit 3)' in text and 'no such query' in text


def test_the_text_is_cut_at_a_blank_line_not_in_the_middle_of_a_problem():
    from hicrun.serve import remote
    text = 'A' * 100 + '\n\n' + 'B' * 100 + '\n\n' + 'C' * 100
    cut = remote.cut(text, 250)
    assert 'C' not in cut and cut.count('B') == 100 and '(cut;' in cut
    assert remote.cut('short') == 'short'


def test_hic_run_is_one_of_the_tools_and_a_chat_session_is_not_a_failed_job(work, monkeypatch):
    assert 'hic_run' in {t['name'] for t in mcp_http.TOOLS}
    _fake_hic(monkeypatch, 'print(1)')
    text, _ = mcp_http.call('hic_run', {'question': 'q', 'argv': ['compare', 'x']})
    sid = text.split('Session ')[1].split(',')[0]
    assert jobs.status(sid)['status'] == 'done'


def test_hic_run_needs_no_question_the_command_names_the_session(work, monkeypatch):
    _fake_hic(monkeypatch, 'print("ok")')
    text, error = mcp_http.call('hic_run', {'argv': ['query', 'boundary_comparison', 'd']})
    assert not error and 'finished' in text
    sid = text.split('Session ')[1].split(',')[0]
    assert json.loads((work / 'sessions' / sid / 'session.json').read_text())['question'] == 'hic query boundary_comparison d'


def test_the_remote_agent_records_its_answer_and_the_session_shows_it(work, monkeypatch):
    _fake_hic(monkeypatch, 'print("ok")')
    text, _ = mcp_http.call('hic_run', {'question': 'Do boundaries weaken?', 'argv': ['query', 'x', 'd']})
    sid = text.split('Session ')[1].split(',')[0]
    done, error = mcp_http.call('hic_run', {'session': sid, 'answer': 'Yes: 315 to 175 boundaries.'})
    assert not error and done.startswith(f'Session {sid}: answer recorded')
    folder = work / 'sessions' / sid
    assert (folder / 'answer.md').read_text().strip() == 'Yes: 315 to 175 boundaries.'
    record = json.loads((folder / 'session.json').read_text())
    assert record['turns'][-1]['answered'] and record['status'] == 'done'
    assert mcp_http.call('hic_run', {'answer': 'x'})[1] and mcp_http.call('hic_run', {'session': sid, 'answer': ' '})[1]


def test_a_call_that_waits_does_not_hold_up_the_other_requests(queue_env, monkeypatch):
    """hic serve answers in threads: hic_run waiting 3 s, hic_datasets answers at once (one command's stdout at a time)."""
    import time
    monkeypatch.setattr(ui, 'build', lambda *a, **k: None)
    _fake_hic(monkeypatch, 'import time; time.sleep(4); print("late")')
    server = {}

    class Server(ui.ThreadingHTTPServer):
        def __init__(self, address, handler):
            super().__init__(('127.0.0.1', 0), handler)
            server['it'] = self
    monkeypatch.setattr(ui, 'ThreadingHTTPServer', Server)
    threading.Thread(target=ui.serve, args=(queue_env, 0), kwargs={'serving': True}, daemon=True).start()
    while 'it' not in server:
        time.sleep(0.01)
    port = server['it'].server_port

    def post(name, arguments):
        body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}})
        request = urllib.request.Request(f'http://127.0.0.1:{port}/mcp', body.encode(), {'Content-Type': 'application/json'})
        return json.loads(urllib.request.urlopen(request).read())['result']['content'][0]['text']

    waiting = threading.Thread(target=post, args=('hic_run', {'argv': ['query', 'x'], 'wait': 3}))
    waiting.start()
    time.sleep(0.7)
    started = time.time()
    with ThreadPoolExecutor(4) as pool:                       # several at once: their captured output must not mix
        texts = list(pool.map(lambda _: post('hic_datasets', {}), range(4)))
    assert time.time() - started < 2.5          # not queued behind the 3 s wait
    assert len(set(texts)) == 1 and 'registered' in texts[0]
    assert waiting.is_alive()                                 # the waiting call is still waiting
    waiting.join()
    server['it'].shutdown()


def test_hic_run_returns_the_result_page_not_the_progress_lines(work, monkeypatch):
    body = ('import sys\nfor i in range(80): print("hic:   step measure m of query q started: " + "x" * 60)\n'
            'print("# query q: 2 problems\\n\\n## Problems\\n- gate one\\n\\n## Choices\\n- depth_draws=0\\n\\n## Result\\nrows")\n')
    _fake_hic(monkeypatch, body)
    text, error = mcp_http.call('hic_run', {'argv': ['query', 'q', 'd']})
    assert not error and 'finished' in text and '## Problems\n- gate one' in text and '## Choices' in text
    assert 'step measure' not in text                                   # the progress lines are in the log, not in the reply
    _fake_hic(monkeypatch, 'print("hic query: error: unrecognized arguments: --data")')
    text, _ = mcp_http.call('hic_run', {'argv': ['query', 'q', '--data', 'd']})
    assert 'unrecognized arguments' in text                            # a failure shows its message


def _call_with_files(work, monkeypatch):
    _two_calls(work, monkeypatch)
    folder = sorted((work / 'queries').glob('q-*'))[0]
    (folder / 'values.tsv').write_text('sample\tvalue\n' + ''.join(f's{i}\t{i}.5' + 'x' * 40 + '\n' for i in range(1, 1201)))
    (folder / 'note.md').write_text('line one\nline two\n')
    (folder / 'plot.png').write_bytes(b'\x89PNG\r\n\x1a\n' + b'0' * 20)
    (folder / 'matrix.cool').write_bytes(b'0' * 10)
    return folder


def test_hic_result_lists_what_a_call_wrote_and_reads_a_table_a_page_at_a_time(work, monkeypatch):
    from hicrun import mcp
    _call_with_files(work, monkeypatch)
    files = mcp.result_text(1, 'files')
    assert '- values.tsv' in files and '1200 rows' in files and '- plot.png' in files
    page = mcp.result_text(1, 'result', 'values.tsv')
    assert page.startswith('sample\tvalue\ns1\t1.5x') and '[values.tsv: rows 1 to ' in page and 'from_row=' in page
    last = int(page.rsplit('rows 1 to ', 1)[1].split(' of ')[0])
    assert last < 1200 and len(page) < mcp.PAGE_CHARS + 200
    second = mcp.result_text(1, 'result', 'values.tsv', last + 1)
    assert second.startswith(f'sample\tvalue\ns{last + 1}\t') and 'the end]' in mcp.result_text(1, 'result', 'values.tsv', 1190)
    assert 'past the end' in mcp.result_text(1, 'result', 'values.tsv', 5000)
    assert 'line one\nline two' in mcp.result_text(1, 'result', 'note.md')


def test_hic_result_returns_a_figure_as_an_image_and_reads_nothing_outside_the_work_folder(work, monkeypatch):
    from hicrun import mcp
    _call_with_files(work, monkeypatch)
    (work.parent / 'secret.tsv').write_text('a\tb\n1\t2\n')
    content = mcp.result_text(1, 'result', 'plot.png')
    assert content[0]['type'] == 'image' and content[0]['mimeType'] == 'image/png'
    reply = mcp.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                        'params': {'name': 'hic_result', 'arguments': {'call': 1, 'file': 'plot.png'}}})
    assert reply['result']['content'][0]['type'] == 'image'
    for name in ('../../../secret.tsv', str(work.parent / 'secret.tsv')):
        with pytest.raises(mcp.ToolError, match='outside the work folder'):
            mcp.result_text(1, 'result', name)
    with pytest.raises(mcp.ToolError, match='only tables, text and figures'):
        mcp.result_text(1, 'result', 'matrix.cool')
    with pytest.raises(mcp.ToolError, match='no file'):
        mcp.result_text(1, 'result', 'nosuch.tsv')


def test_a_job_lists_its_figures_and_returns_one_as_an_image_and_links_the_download(queue_env, monkeypatch):
    folder = _two_calls(queue_env, monkeypatch)
    figures = folder / 'report' / 'figures'
    figures.mkdir(parents=True)
    (figures / '01-decay.png').write_bytes(b'\x89PNG\r\n\x1a\n')
    (figures / 'figures.json').write_text(json.dumps([{'name': 'decay', 'title': 'Decay curves', 'file': '01-decay.png'},
                                                     {'name': 'bad', 'title': 'x', 'error': 'no'}]))
    text = mcp_http.job_text('20261209-000000-abcd')
    assert '/export-20261209-000000-abcd.zip' in text and '1. Decay curves' in text and 'figure=N' in text
    content, error = mcp_http.call('hic_job', {'id': '20261209-000000-abcd', 'figure': 1})
    assert not error and content[0]['type'] == 'image'
    message, error = mcp_http.call('hic_job', {'id': '20261209-000000-abcd', 'figure': 2})
    assert error and 'has 1 figure(s)' in message


def test_the_server_gives_the_run_bundle_of_a_session_as_a_zip(queue_env, monkeypatch):
    import zipfile, io
    _two_calls(queue_env, monkeypatch)
    monkeypatch.setattr(ui, 'build', lambda *a, **k: None)
    server = {}
    real_server = ui.ThreadingHTTPServer

    class Server(real_server):
        def __init__(self, address, handler):
            super().__init__(('127.0.0.1', 0), handler)
            server['it'] = self
    monkeypatch.setattr(ui, 'ThreadingHTTPServer', Server)
    threading.Thread(target=ui.serve, args=(queue_env, 0), kwargs={'serving': True}, daemon=True).start()
    while 'it' not in server:
        pass
    port = server['it'].server_port
    reply = urllib.request.urlopen(f'http://127.0.0.1:{port}/export-20261209-000000-abcd.zip')
    assert reply.headers['Content-Type'] == 'application/zip' and 'hic-run-20261209-000000-abcd.zip' in reply.headers['Content-Disposition']
    names = zipfile.ZipFile(io.BytesIO(reply.read())).namelist()
    assert 'README.md' in names and 'replay.json' in names
    with pytest.raises(urllib.error.HTTPError) as stop:
        urllib.request.urlopen(f'http://127.0.0.1:{port}/export-nosuch.zip')
    assert stop.value.code == 404
    server['it'].shutdown()


def test_a_long_answer_is_read_in_parts_with_from(queue_env, monkeypatch):
    folder = _two_calls(queue_env, monkeypatch)
    paragraphs = [f'Paragraph {i}. ' + 'word ' * 150 for i in range(60)]
    (folder / 'answer.md').write_text('\n\n'.join(paragraphs))
    seen, start = [], 0
    while start is not None:
        text = mcp_http.job_text('20261209-000000-abcd', start=start)
        body = text.split('Answer:', 1)[-1] if not start else text.split(f'Answer, from character {start}:', 1)[1]
        body = body.split('\n\nWhat it rests on')[0]
        seen += [p.strip() for p in body.split('\n\n') if p.strip().startswith('Paragraph')]
        import re
        more = re.search(r'hic_job id=\S+ from=(\d+)', text)
        start = int(more.group(1)) if more else None
    assert [p.split('.')[0] for p in seen] == [f'Paragraph {i}' for i in range(60)]      # every paragraph once, in order
    assert 'the answer goes on' not in mcp_http.job_text('20261209-000000-abcd', start=0).split('Answer:')[0]
