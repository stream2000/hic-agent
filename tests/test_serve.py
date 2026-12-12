"""`hic serve` and the results page of a session: what a session's answer rests on (hicrun.ui.blocks), the report
(hicrun.report), the run mode, the queue (hicrun.serve.jobs) and its MCP endpoint (hicrun.serve.mcp_http). Synthetic
records only; no agent, engine or network: the queue's child process and the agent's detection are faked."""
import json
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.parse
import urllib.request

import pytest

from hicrun import config, ledger, report, runlog, session_folder, ui
from hicrun.serve import jobs, mcp_http, profiles, remote
from hicrun.ui import blocks, build
from hicrun.ui.history import History


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    monkeypatch.setenv('HICRUN_CONFIG', str(tmp_path / 'config.yaml'))
    (tmp_path / 'config.yaml').write_text('cores: 2\n')
    config.config.cache_clear()
    monkeypatch.delenv(runlog.SESSION_ENV, raising=False)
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
    assert len(problems) == 1 and problems[0]['calls'] == [1, 2]


def test_the_session_page_uses_the_answer_html_the_run_wrote_without_its_scripts(work, monkeypatch):
    folder = _two_calls(work, monkeypatch)
    site = work / 'site'
    site.mkdir()
    (folder / 'answer.html').write_text('<html><body><p class="x">HTML answer</p><script>alert(1)</script></body></html>')
    build(History(work), site, datasets={}, catalog_groups=[])
    page = (site / 'sessions' / '20261209-000000-abcd' / 'index.html').read_text()
    assert 'HTML answer' in page and 'Boundaries weaken.' not in page and 'alert(1)' not in page
    assert 'calls/1/index.html' in page and not (site / 'sessions' / '20261209-000000-abcd' / 'calls' / 'index.html').exists()


def test_the_overview_says_each_choice_and_problem_once_with_who_set_it(work, monkeypatch):
    _two_calls(work, monkeypatch)
    site = work / 'site'
    site.mkdir()
    build(History(work), site, datasets={}, catalog_groups=[])
    page = (site / 'sessions' / '20261209-000000-abcd' / 'index.html').read_text()
    keep = page.split('id="keep"')[1].split('</section>')[0]
    assert keep.count('<li>') == 1 and 'href="#call-1"' in keep and 'href="#call-2"' in keep   # once, both calls
    choices = page.split('id="choices"')[1].split('</section>')[0]
    rows = re.findall(r'<tr[^>]*><td><span class="meta">q</span> <code>(\w+)</code></td><td>([^<]*)</td>'
                      r'<td class="nowrap">([^<]*)</td>', choices)
    # what the agent set comes first; window is read from the call's record (the agent set 3), not its default
    assert rows == [('callers', 'insulation', 'the agent'), ('window', '3', 'the agent'), ('flank', '5', 'lab default')]
    assert "at the library's default" not in choices and 'Which square.' in choices
    assert ('>Problems</span><span class="v"><a class="warn" href="../../sessions/20261209-000000-abcd/index.html#keep">'
            '1</a>') in page                                         # a copy for elsewhere: relative


def test_the_conclusion_has_its_values_marked_and_nothing_else():
    html = ('<p>The slope is \u22121.12 in UT, 0.7% pass, 2.5e7 bp, call 3, between 0.1\u20131 Mb, gpt-6.2-astra, 0.9.0 '
            '<code>-1.5</code> <a href="x">0.5</a></p>')
    marks = [part.split('</mark>')[0] for part in ui.highlight(html).split('<mark class="n">')[1:]]
    assert marks == ['\u22121.12', '0.7%', '2.5e7']


def test_the_log_is_the_thread_each_command_with_what_it_printed(work, monkeypatch):
    folder = _two_calls(work, monkeypatch)
    claude = [{'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 't1', 'name': 'Bash',
                                                             'input': {'command': 'hic query q d'}}]}},
              {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1',
                                                        'content': [{'type': 'text', 'text': 'the result page'}]}]}},
              {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'Boundaries weaken.'}]}}]
    (folder / 'transcript.jsonl').write_text('\n'.join(json.dumps(e) for e in claude))
    site = work / 'site'
    site.mkdir()
    build(History(work), site, datasets={}, catalog_groups=[])
    log = (site / 'sessions' / '20261209-000000-abcd' / 'log' / 'index.html').read_text()
    assert '<section class="thread-page">' in log and 'Do boundaries weaken?' in log
    assert '<details class="work" data-key="wg-1"><summary><span class="work-label">Ran 1 command' in log
    assert 'hic query q d' in log and 'the result page' in log and 'href="../../../calls/1/index.html"' in log   # the call it ran
    assert 'read it on the overview' in log and 'Boundaries weaken.</p>' not in log   # the answer is read there


def test_a_result_html_beside_result_md_is_used_as_it_is(work, monkeypatch):
    _two_calls(work, monkeypatch)
    result = sorted((work / 'queries').glob('q-*'))[0] / 'RESULT.html'
    result.write_text('<body><h2>Our own result page</h2></body>')
    site = work / 'site'
    site.mkdir()
    build(History(work), site, datasets={}, catalog_groups=[])
    assert 'Our own result page' in (site / 'calls' / '1' / 'index.html').read_text()
    assert 'Our own result page' not in (site / 'calls' / '2' / 'index.html').read_text()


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
    assert 'Boundaries weaken.' in (site / 'sessions' / '20261209-000000-abcd' / 'index.html').read_text()


def test_the_report_is_one_standalone_page_and_the_public_one_leaves_out_the_agents_steps(work, monkeypatch):
    folder = _two_calls(work, monkeypatch)
    (folder / 'transcript.jsonl').write_text(json.dumps(
        {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'id': 'a',
                                                       'input': {'command': 'hic secret-step'}}]}}) + '\n')
    record = json.loads((folder / 'session.json').read_text())
    (folder / 'session.json').write_text(json.dumps({**record, 'question': 'Do boundaries weaken in /home/u/data/WT.mcool?'}))
    (folder / 'answer.md').write_text('Boundaries weaken.\n\nThe log is /home/u/work/jobs/q/abc/log.txt.\n')
    path = report.build(work, '20261209-0000', 'public')
    page = path.read_text()
    assert path == folder / 'report' / 'report.html'
    assert 'Boundaries weaken.' in page and 'hic secret-step' not in page
    assert '/home/u' not in page and '…/WT.mcool?' in page and '…/log.txt' in page      # paths: their names only
    assert '/home/u/data/WT.mcool' in report.build(work, '20261209-0000').read_text()      # the lab's own report keeps them
    assert 'href="call-' not in page and 'index.html' not in page          # nothing to link to: it stands alone
    with pytest.raises(ValueError, match='no session'):
        report.build(work, 'nope')


@pytest.fixture
def queue_env(work, monkeypatch):
    monkeypatch.setattr(profiles, 'load', lambda: [{'name': 'Claude Code', 'harness': 'claude', 'model': '', 'env': {},
                                                    'note': ''}])
    monkeypatch.setattr(jobs.agent_setup, 'detect', lambda: [{'name': 'claude', 'logged_in': 'yes', 'login_command': 'x'}])
    monkeypatch.setattr(jobs.ask_setup, 'engine_name', lambda: 'docker')
    monkeypatch.setattr(jobs.data, 'datasets', lambda: {'demo': 'x.yaml'})
    from hicrun.setup import start
    monkeypatch.setattr(start, 'check', lambda *a, **k: [])      # the agent starts: logic, not this host's agents
    return work


def test_submit_records_a_queued_session_with_its_spec_and_refuses_what_cannot_run(queue_env):
    sid = jobs.submit('Do boundaries weaken?', ['demo'], 'Claude Code', via='web', user='lab')
    record = json.loads((queue_env / 'sessions' / sid / 'session.json').read_text())
    assert record['status'] == 'queued' and 'mode' not in record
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


def test_no_limit_unless_the_owner_sets_one_and_a_queued_job_says_what_it_waits_behind(queue_env, monkeypatch):
    monkeypatch.delenv('HICRUN_SERVE_MAX_JOBS', raising=False)
    monkeypatch.setattr(jobs.config, 'cores', lambda: 40)
    assert jobs.max_jobs() is None                               # unset: every question starts when submitted
    monkeypatch.setenv('HICRUN_SERVE_MAX_JOBS', '1')            # a setting the person gives wins
    assert jobs.max_jobs() == 1
    first, second = jobs.submit('q1', [], None), jobs.submit('q2', [], None)
    assert jobs.waiting(first) is None                           # the place is free: it starts at once
    assert jobs.waiting(second)['ahead'] == 1
    assert jobs.waiting_text(jobs.waiting(second)).startswith('Waiting in the queue: 1 queued question(s) before it')
    monkeypatch.setenv('HICRUN_SERVE_MAX_JOBS', '3')
    assert jobs.waiting(second) is None                          # a place is free: it starts at once
    monkeypatch.delenv('HICRUN_SERVE_MAX_JOBS')
    assert jobs.waiting(second) is None                          # no limit: nothing waits
    with pytest.raises(ValueError, match='whole number from 1'):
        jobs.submit('q3', [], None, cores=10 ** 6)
    sid = jobs.submit('q4', [], None, cores='4')
    assert json.loads((queue_env / 'sessions' / sid / 'session.json').read_text())['spec']['cores'] == 4


def test_links_follow_the_address_the_request_came_to(monkeypatch):
    from hicrun import serve, settings
    monkeypatch.setattr(settings, 'get', lambda key: '')
    monkeypatch.setitem(serve.PORT, 'value', 8790)
    assert serve.base_url() == 'http://127.0.0.1:8790'
    with serve.request_host('127.0.0.1:18791'):                  # an ssh tunnel on another local port
        assert serve.base_url() == 'http://127.0.0.1:18791'
    with serve.request_host('evil/"><script>'):                  # not a host[:port]: ignored
        assert serve.base_url() == 'http://127.0.0.1:8790'
    monkeypatch.setattr(settings, 'get', lambda key: 'https://lab.example.org/hic/')
    with serve.request_host('127.0.0.1:18791'):                  # serve_public_url wins
        assert serve.base_url() == 'https://lab.example.org/hic'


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
    assert {'hic_submit', 'hic_job', 'hic_cancel', 'hic_profiles', 'hic_list'} <= set(names)
    assert not {'hic_jobs', 'hic_settings'} & set(names)        # hic_history lists the jobs; settings are not the remote agent's

    def call(name, **args):
        reply = mcp_http.handle_body(json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                                                 'params': {'name': name, 'arguments': args}}))
        return reply['result']['content'][0]['text'], reply['result']['isError']
    text, failed = call('hic_submit', question='Do boundaries weaken?', data='demo')
    assert not failed and 'queued' in text
    sid = jobs.listing()[0]['id']
    assert json.loads((queue_env / 'sessions' / sid / 'session.json').read_text())['spec']['via'] == 'mcp'
    text, failed = call('hic_job', id=sid)
    assert not failed and 'queued' in text and 'weaken' in text
    text, failed = call('hic_submit', question='')
    assert failed and 'give the question' in text
    assert mcp_http.handle_body(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/initialized'})) is None
    text, _ = call('hic_cancel', id=sid)
    assert 'cancelled' in text


def test_a_finished_job_reads_back_with_its_answer_and_what_it_rests_on(queue_env, monkeypatch):
    _two_calls(queue_env, monkeypatch)
    text = mcp_http.job_text('20261209-000000-abcd')
    assert 'Boundaries weaken.' in text and 'Set by the agent: window 3 (1, 2)' in text
    assert '/sessions/20261209-000000-abcd\n' in text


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
    assert 'action="/submit"' in page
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
    choice = next(c for c in result.choices if c['param'] == 'flank')
    session = {'agent': 'claude'}
    assert blocks.provenance(choice, {'record': {'changed': result.changed}}, session)[0] == 'job'
    seen.clear()
    api.measure('calls', ds, samples=['a', 'b'], flank=7)           # a value on the call still wins
    assert all(j['params']['flank'] == 7 for j in seen if j['measure'] == 'calls')


from hicrun import settings  # noqa: E402


@pytest.mark.skipif(shutil.which('git') is None, reason='needs git: it exports an asset version from git')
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


def test_a_figure_takes_only_the_parameters_it_declares(work):
    from hicrun import figures
    figure = figures.catalog()['decay_curve']
    assert figures.parameters(figure, {'max_series': '3'})['max_series'] == 3
    with pytest.raises(ValueError, match='no parameter'):
        figures.parameters(figure, {'colour': 'red'})


def test_a_figure_of_several_measures_gets_its_tracks_from_the_session_and_render_reads_the_job_folder(tmp_path,
                                                                                                         monkeypatch):
    pytest.importorskip('matplotlib')
    from hicrun import figures
    assets = tmp_path / 'assets'
    (assets / 'figures').mkdir(parents=True)
    (assets / 'figures' / 'both.yaml').write_text(
        'name: both\ntitle: Both\nmeasure: [m1, m2]\nreads: {m1: [a.tsv], m2: [b.tsv]}\nlook_for: x\n'
        'tracks: {t1: {file: t.tsv, column: v, label: T}}\nparameters: {}\n')
    (assets / 'figures' / 'both.py').write_text(
        'def draw(jobs, params, plt, read, tracks):\n'
        '    fig, axis = plt.subplots()\n'
        '    axis.set_title(";".join([j.measure + ":" + j.label + ":" + str(j.condition) + ":" + str(j.params) for j in jobs]'
        ' + [m + ":" + s["column"] + ":" + ",".join(j.label for j in s["jobs"]) for m, s in tracks.items()]))\n'
        '    return fig, 0\n')

    def made(measure, label, files, condition=None):
        out = tmp_path / 'work' / 'jobs' / measure / f'{label}-0' / 'out'
        out.mkdir(parents=True)
        for name in files:
            (out / name).write_text('x\n1\n')
        (out.parent / 'job.json').write_text(json.dumps({'measure': measure, 'label': label, 'params': {'r': 1},
                                                         'inputs': {'maps': [{'label': 's1', 'group': 'A'}]}}))
        return figures.Job(label, out, {'r': 1}, condition, 1, measure)
    session = {'m2': [made('m2', 'g', ['b.tsv'])], 't1': [made('t1', 's1', ['t.tsv'], 'A')], 'm1': []}
    monkeypatch.setattr(figures, 'jobs_of', lambda history, calls, work: session)
    (figure, jobs, tracks), = figures.plan(None, [], None, assets)
    assert [j.label for j in jobs] == ['g'] and [j.label for j in tracks['t1']['jobs']] == ['s1']
    entry = figures.render(figure, jobs, tmp_path / 'both.png', tracks=tracks)
    assert entry['calls'] == [1] and (tmp_path / 'both.png').stat().st_size > 0
    # hic figure render on job folders: the figure's own job and a track job, split by the measure in job.json; the
    # condition comes from the ledger of the work folder the job sits in
    (tmp_path / 'work' / 'ledger.jsonl').write_text(json.dumps({
        'kind': 'job', 'measure': 't1', 'folder': str(tmp_path / 'work' / 'jobs' / 't1' / 's1-0'),
        'context': {'condition': 'A'}}) + '\n')
    track = figures.job_of_folder(tmp_path / 'work' / 'jobs' / 't1' / 's1-0')
    assert (track.label, track.condition, track.measure, track.params, track.conditions) == ('s1', 'A', 't1', {'r': 1},
                                                                                            {'s1': 'A'})
    monkeypatch.setattr(config, 'assets', lambda: assets)
    assert figures.main(['render', 'both', str(tmp_path / 'work' / 'jobs' / 'm2' / 'g-0'),
                         str(tmp_path / 'work' / 'jobs' / 't1' / 's1-0'), '--out', str(tmp_path / 'cli')]) == 0
    made('x9', 'other', ['b.tsv'])                    # a job of a measure the figure does not draw is refused
    with pytest.raises(SystemExit, match='not these: other'):
        figures.main(['render', 'both', str(tmp_path / 'work' / 'jobs' / 'm2' / 'g-0'),
                      str(tmp_path / 'work' / 'jobs' / 'x9' / 'other-0'), '--out', str(tmp_path)])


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
    _fake_hic(monkeypatch, 'import os, sys; print("ran", sys.argv[1:], os.environ["HICRUN_SESSION_ID"])')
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
    _fake_hic(monkeypatch, 'import sys; print("registered", sys.argv[1:])')      # register runs as from a shell
    text, error = mcp_http.call('hic_run', {'question': 'Do loops change?',
                                            'argv': ['register', 'mine', '/data/a/UT_rep1.mcool', '/data/b/IAA_rep1.mcool']})
    assert not error and "registered ['register', 'mine'" in text


def test_hic_run_a_long_call_says_so_and_is_waited_for(work, monkeypatch):
    _fake_hic(monkeypatch, 'import time; time.sleep(2); print("done")')
    text, _ = mcp_http.call('hic_run', {'question': 'q', 'argv': ['query', 'x'], 'wait': 0})
    assert 'still running' in text and 'run=1' in text and remote.LONG in text      # no time estimate, no silence
    sid = text.split('Session ')[1].split(',')[0]
    final, _ = mcp_http.call('hic_run', {'session': sid, 'run': 1, 'wait': 50})
    assert 'finished' in final and 'done' in final


def test_a_failed_call_says_so(work, monkeypatch):
    _fake_hic(monkeypatch, 'import sys; print("no such query"); sys.exit(3)')
    text, error = mcp_http.call('hic_run', {'question': 'q', 'argv': ['query', 'x']})
    assert not error and 'failed (exit 3)' in text and 'no such query' in text


def test_a_chat_session_is_named_by_its_command_and_is_not_a_failed_job(work, monkeypatch):
    assert 'hic_run' in {t['name'] for t in mcp_http.TOOLS}
    _fake_hic(monkeypatch, 'print("ok")')
    text, error = mcp_http.call('hic_run', {'argv': ['query', 'boundary_comparison', 'd']})
    assert not error and 'finished' in text
    sid = text.split('Session ')[1].split(',')[0]
    assert json.loads((work / 'sessions' / sid / 'session.json').read_text())['question'] == 'hic query boundary_comparison d'
    assert jobs.status(sid)['status'] == 'done'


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
    """hic serve answers in threads: while hic_run waits, hic_datasets answers (one command's stdout at a time)."""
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
    with ThreadPoolExecutor(4) as pool:                       # several at once: their captured output must not mix
        texts = list(pool.map(lambda _: post('hic_datasets', {}), range(4)))
    assert len(set(texts)) == 1 and "registered" in texts[0], texts
    assert waiting.is_alive()                                 # answered while the other call still waits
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
    assert 'values.tsv' in files and 'plot.png' in files
    page = mcp.result_text(1, 'result', 'values.tsv')
    assert page.startswith('sample\tvalue\ns1\t1.5x') and 'rows 1 to ' in page
    last = int(page.rsplit('rows 1 to ', 1)[1].split(' of ')[0])
    assert last < 1200 and len(page) < mcp.PAGE_CHARS + 200
    second = mcp.result_text(1, 'result', 'values.tsv', last + 1)
    assert second.startswith(f'sample\tvalue\ns{last + 1}\t') and 's1200\t' in mcp.result_text(1, 'result', 'values.tsv', 1190)
    assert 'line one\nline two' in mcp.result_text(1, 'result', 'note.md')


def test_hic_result_returns_a_figure_as_an_image_and_reads_nothing_outside_the_work_folder(work, monkeypatch):
    from hicrun import mcp
    _call_with_files(work, monkeypatch)
    (work.parent / 'secret.tsv').write_text('a\tb\n1\t2\n')
    content = mcp.result_text(1, 'result', 'plot.png')
    assert content[0]['type'] == 'image' and content[0]['mimeType'] == 'image/png'
    reply = mcp_http.handle_body(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                             'params': {'name': 'hic_result', 'arguments': {'call': 1, 'file': 'plot.png'}}}))
    assert reply['result']['content'][0]['type'] == 'image'
    for name in ('../../../secret.tsv', str(work.parent / 'secret.tsv')):
        with pytest.raises(mcp.ToolError, match='no file'):
            mcp.result_text(1, 'result', name)
    with pytest.raises(mcp.ToolError, match='only tables, text and figures'):
        mcp.result_text(1, 'result', 'matrix.cool')
    with pytest.raises(mcp.ToolError, match='no file'):
        mcp.result_text(1, 'result', 'nosuch.tsv')


def test_a_job_lists_its_figures_and_returns_one_as_an_image_and_links_the_download(queue_env, monkeypatch):
    folder = _two_calls(queue_env, monkeypatch)
    (folder / 'figures').mkdir()
    (folder / 'figures' / 'call-1-decay_curve.png').write_bytes(b'\x89PNG\r\n\x1a\n')
    text = mcp_http.job_text('20261209-000000-abcd')
    assert '/sessions/20261209-000000-abcd.zip' in text and 'figures/call-1-decay_curve.png' in text
    content, error = mcp_http.call('hic_job', {'id': '20261209-000000-abcd', 'figure': 1})
    assert not error and content[0]['type'] == 'image'
    assert mcp_http.call('hic_job', {'id': '20261209-000000-abcd', 'figure': 2})[1]       # no second figure: an error


def test_the_server_gives_a_session_as_a_zip_of_its_folder(queue_env, monkeypatch):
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
    assert reply.headers['Content-Type'] == 'application/zip' and 'hic-session-20261209-000000-abcd.zip' in reply.headers['Content-Disposition']
    names = zipfile.ZipFile(io.BytesIO(reply.read())).namelist()     # the session folder and its calls' result pages
    sid = '20261209-000000-abcd'
    assert {f'{sid}/session.json', f'{sid}/answer.md', f'{sid}/calls/call-1-RESULT.md', f'{sid}/calls/call-2-RESULT.md'} <= set(names)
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
        more = re.search(r'hic_job session=\S+ from=(\d+)', text)
        start = int(more.group(1)) if more else None
    assert [p.split('.')[0] for p in seen] == [f'Paragraph {i}' for i in range(60)]      # every paragraph once, in order
    assert 'the answer goes on' not in mcp_http.job_text('20261209-000000-abcd', start=0).split('Answer:')[0]


# ---- an agent on a laptop: the address is all it is given

def test_the_laptop_route_tunnels_to_the_address_the_server_listens_on(monkeypatch):
    import getpass, socket
    from hicrun import serve
    monkeypatch.setattr(getpass, 'getuser', lambda: 'ana')
    monkeypatch.setattr(socket, 'gethostname', lambda: 'labserver')
    text = serve.laptop_text(8791)
    assert 'ssh -N -L 8791:127.0.0.1:8791 ana@labserver' in text and 'http://127.0.0.1:8791/mcp' in text
    assert 'http://labserver:8791/mcp' not in text
    opened = serve.laptop_text(8791, '10.0.0.5')
    assert 'ssh -N -L 8791:10.0.0.5:8791' in opened and 'http://labserver:8791/mcp' in opened
    assert '0.0.0.0' not in serve.laptop_text(8791, '0.0.0.0').split('ssh')[1].split('\n')[0]


def test_the_remote_agent_gets_the_skills_guide_and_each_profiles_own_code_rule(work, monkeypatch):
    """The guide (the skill's own USAGE.md after a preface that maps its commands to the tools) when the agent asks
    for it, opening no session; the own-code clause on each profile."""
    from hicrun.setup import usage_path
    reply = mcp_http.handle_body(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}}))
    assert 'argv=["guide"]' in reply['result']['instructions']
    text, error = mcp_http.call('hic_run', {'argv': ['guide']})
    assert not error and text.endswith(usage_path().read_text())
    from hicrun import serve
    from hicrun.serve import profiles
    from hicrun.setup import ask
    monkeypatch.setattr(profiles, 'load', lambda: [{'name': 'Boxed', 'harness': 'claude', 'model': '', 'env': {},
                                                    'note': ''},
                                                   {'name': 'Kept', 'harness': 'claude', 'model': '', 'env': {},
                                                    'note': '', 'own_code': 'off'}])
    monkeypatch.setattr(ask, 'engine_name', lambda: 'apptainer')
    from hicrun.setup import start
    monkeypatch.setattr(start, 'check', lambda *a, **k: [])      # the agent starts: logic, not this host's agents
    monkeypatch.setattr(serve.assets, 'refs', lambda: [], raising=False)
    text, _ = mcp_http.call('hic_profiles', {})            # full access; a profile with the retired own_code: unavailable
    assert '- Boxed (claude); full access' in text and '- Kept (claude); unavailable: Kept: own_code is gone' in text
    assert not (config.work() / 'sessions').exists() or not any((config.work() / 'sessions').iterdir())


def test_a_finished_hic_run_gives_the_session_page_and_its_download(work, monkeypatch, tmp_path):
    _fake_hic(monkeypatch, 'print("ok")')
    text, _ = mcp_http.call('hic_run', {'question': 'q', 'argv': ['query', 'x', 'd']})
    sid = text.split('Session ')[1].split(',')[0]
    assert f'/sessions/{sid}\n' in text
    assert f'/sessions/{sid}.zip' in text
    _fake_hic(monkeypatch, 'import time; time.sleep(2)')
    still, _ = mcp_http.call('hic_run', {'session': sid, 'argv': ['query', 'x', 'd'], 'wait': 0})
    assert 'still running' in still and 'export-' not in still
    done, _ = mcp_http.call('hic_run', {'session': sid, 'answer': 'An answer.'})
    assert f'/sessions/{sid}.zip' in done and 'its report is made' in done             # as hic session answer does
    assert (config.work() / 'sessions' / sid / 'report' / 'report.html').is_file()
    reply = mcp_http.handle_body(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                             'params': {'name': 'hic_job', 'arguments': {'id': sid}}}))
    said = reply['result']['content'][0]['text']           # the tools' paths are relative; the user's folder is whole
    assert f'Folder on the server (for the user, over ssh): {config.work().resolve()}/sessions/{sid}' in said
    from hicrun import export
    assert export.create(sid, str(tmp_path / 'bundle'), zipped=True, quiet=True).is_file()     # the link's zip


def test_hic_result_reads_the_tables_of_a_calls_jobs_and_gives_no_server_path(work, monkeypatch):
    """The tables a page names are in its jobs' out/ folders (jobs.tsv) and its steps' (steps.tsv); a remote agent
    reads them by name, sees paths relative to the work folder, and reads no other call's or session's file."""
    from hicrun import mcp
    folder = _call_with_files(work, monkeypatch)
    out = work / 'jobs' / 'loop_strength' / 'group-0001' / 'out'
    out.mkdir(parents=True)
    (out / 'objects.tsv').write_text('chrom\tstart\nchr1\t100\n')
    step = work / 'loop_strength' / 'abc'
    step.mkdir(parents=True)
    (step / 'RESULT.md').write_text(f'# measure loop_strength\nMore: objects.tsv ({out / "objects.tsv"})\n')
    (step / 'jobs.tsv').write_text(f'label\tfolder\ngroup\t{out.parent}\n')
    (folder / 'steps.tsv').write_text(f'step\tmeasure\tstatus\tproblems\tresult\nloops\tloop_strength\tok\t0\t{step / "RESULT.md"}\n')
    (work / 'sessions' / 'other').mkdir(parents=True)
    (work / 'sessions' / 'other' / 'answer.md').write_text('private\n')
    files = mcp.result_text(1, 'files')
    assert 'jobs/loop_strength/group-0001/out/objects.tsv' in files and 'loop_strength/abc/RESULT.md' in files
    assert str(work) not in files
    assert mcp.result_text(1, 'result', 'objects.tsv').startswith('chrom\tstart\nchr1\t100')
    assert 'chr1' in mcp.result_text(1, 'result', 'jobs/loop_strength/group-0001/out/objects.tsv')
    for name in ('sessions/other/answer.md', str(work / 'sessions' / 'other' / 'answer.md'), 'answer.md'):
        with pytest.raises(mcp.ToolError, match='no file'):
            mcp.result_text(1, 'result', name)
    reply = mcp_http.handle_body(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {
        'name': 'hic_result', 'arguments': {'call': 1, 'file': 'loop_strength/abc/RESULT.md'}}}))
    text = reply['result']['content'][0]['text']
    assert 'More: objects.tsv (jobs/loop_strength/group-0001/out/objects.tsv)' in text and str(work) not in text
    store = work.parent / 'store'                   # a job reused from the heavy store is answered in its folder there
    stored = store / 'loop_calls' / 'chr-abc' / 'out'
    stored.mkdir(parents=True)
    (stored / 'dots.tsv').write_text('chrom1\tstart1\nchr1\t5\n')
    outside = work.parent / 'elsewhere'
    outside.mkdir()
    (outside / 'x.tsv').write_text('a\n')
    (step / 'jobs.tsv').write_text(f'label\tfolder\ngroup\t{out.parent}\nchr\t{stored.parent}\nodd\t{outside}\n')
    monkeypatch.setenv('HICRUN_HEAVY_STORE', str(store))
    files = mcp.result_text(1, 'files')
    assert 'heavy_store/loop_calls/chr-abc/out/dots.tsv' in files and str(store) not in files and 'x.tsv' not in files
    assert mcp.result_text(1, 'result', 'dots.tsv').startswith('chrom1')


def test_a_hic_run_call_is_followed_after_a_restart_and_can_be_cancelled(work):
    """A call lives in a process of its own: after the server restarts (no process of its own for the run), hic_run
    reads the call's record and says it still runs; hic_cancel with the session (and run) stops it."""
    import os
    import subprocess
    import sys
    from hicrun import runlog
    from hicrun.serve import remote
    sid = remote.open_session('Do loops change?', ['query', 'q', 'd'])
    runs = work / 'sessions' / sid / 'runs'
    runs.mkdir()
    (runs / '1.log').write_text('hic: query q started 10:00:00 UTC (call abc123; `hic wait` waits for it): ...\n')
    # once it says it runs: a SIGINT that reaches Python while it starts ends it with exit 1, not -SIGINT
    call = subprocess.Popen([sys.executable, '-c', 'import time; print("ready", flush=True); time.sleep(60)'],
                            start_new_session=True, stdout=subprocess.PIPE, text=True)
    assert call.stdout.readline() == 'ready\n'
    folder = work / runlog.CALLS
    folder.mkdir()
    (folder / 'abc123.json').write_text(json.dumps({
        'id': 'abc123', 'pid': call.pid, 'pid_start': runlog.process_start(call.pid), 'host': os.uname().nodename,
        'kind': 'query', 'name': 'q', 'started': '2026-12-10T10:00:00+09:00', 'state': 'running', 'session_id': sid}))
    text, error = mcp_http.call('hic_run', {'session': sid, 'run': 1, 'wait': 0})
    assert not error and 'still running (this server was restarted since it started; the call goes on)' in text
    text, error = mcp_http.call('hic_cancel', {'id': sid, 'run': 1})
    assert not error and f'Session {sid}: stopped run 1 (abc123)' in text
    assert call.wait(10) == -2                                        # SIGINT, as Ctrl-C
    text, _ = mcp_http.call('hic_cancel', {'id': sid})
    assert 'nothing running' in text


def test_a_page_is_reached_by_its_address_and_a_session_by_its_id_or_the_end_of_it():
    from hicrun.ui import links
    sid = '20261212-121712-8757'
    ids = [sid, '20261212-110243-1c2d', '20261212-120000-ab57']
    assert links.route(f'/sessions/{sid}', ids) == (f'/sessions/{sid}', None)
    assert links.route('/8757', ids)[1] == f'/sessions/{sid}' and links.route(f'/{sid}', ids)[1] == f'/sessions/{sid}'
    assert links.route('/57', ids) == ('/57', None)                    # too short to name one
    assert links.route(f'/sessions/{sid}.zip', ids) == (f'/export-{sid}.zip', None)
    assert links.route('/calls/9/files?path=a', ids) == ('/files?call=9&path=a', None)
    assert links.route('/datasets', ids) == ('/datasets', None)


def test_a_copy_for_elsewhere_links_its_pages_relatively_and_opens_from_the_disk():
    from hicrun.ui import links
    html = '<a href="/">S</a><a href="/calls/9#r">c</a><img src="/files/a.png"><a href="https://x.org/">e</a>'
    assert links.relative(html, '/sessions/abc/figures') == (
        '<a href="../../../index.html">S</a><a href="../../../calls/9/index.html#r">c</a>'
        '<img src="../../../files/a.png"><a href="https://x.org/">e</a>')
    assert links.relative('<a href="/datasets">d</a>', '/') == '<a href="datasets/index.html">d</a>'


def test_the_server_sends_a_file_of_a_session_a_call_or_a_job_at_its_path_and_nothing_else(tmp_path):
    for rel in ('sessions/s1/figures/a.png', 'loop_strength/abc/RESULT.md', 'jobs/m/x-1/out/t.tsv', 'RUNLOG.md',
                'jobs/m/x-1/log.txt', 'secrets.txt', '.calls/c.json', 'other/z.tsv'):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text('x')
    calls = lambda: [{'path': tmp_path / 'loop_strength' / 'abc' / 'RESULT.md'}]
    sent = [rel for rel in ('sessions/s1/figures/a.png', 'loop_strength/abc/RESULT.md', 'jobs/m/x-1/out/t.tsv',
                            'RUNLOG.md', 'jobs/m/x-1/log.txt', 'secrets.txt', '.calls/c.json', 'other/z.tsv',
                            'sessions/../secrets.txt', 'sessions/s1/none.png') if ui.served(tmp_path, rel, calls)]
    assert sent == ['sessions/s1/figures/a.png', 'loop_strength/abc/RESULT.md', 'jobs/m/x-1/out/t.tsv', 'RUNLOG.md']
