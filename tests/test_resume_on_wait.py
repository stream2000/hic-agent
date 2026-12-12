"""serve_resume_on_wait (on by default): under hic serve, `hic wait` hands a long call over, the agent ends its turn, and the
queue resumes the agent's conversation when the call ends (hicrun.calls.hand_over, hicrun.setup.ask, jobs.Queue)."""
import json
import os
from pathlib import Path

from hicrun import calls, config, runlog, settings
from hicrun.serve import jobs
from hicrun.setup import ask

from test_serve import queue_env, work  # noqa: F401  (fixtures)


def _call(work, call_id, running=True, sid='s1'):
    folder = work / runlog.CALLS
    folder.mkdir(exist_ok=True)
    rec = {'id': call_id, 'pid': os.getpid(), 'host': os.uname().nodename, 'kind': 'measure', 'name': 'm',
           'label': None, 'started': '2026-12-11T05:00:00+09:00', 'state': 'running' if running else 'ended',
           'session_id': sid, 'jobs_total': 4, 'jobs_done': 1}
    if not running:
        result = work / 'm' / 'RESULT.md'
        result.parent.mkdir(exist_ok=True)
        result.write_text('page\n')
        rec.update(status='ok', number=3, result=str(result))
    (folder / f'{call_id}.json').write_text(json.dumps(rec))
    return rec


def test_the_setting_is_on_by_default_and_hic_wait_hands_over_only_under_its_variable(monkeypatch):
    assert settings.BY_KEY['serve_resume_on_wait'].default is True
    seen = []
    monkeypatch.setattr(calls, 'wait', lambda key, most, every: seen.append('wait') or 0)
    monkeypatch.setattr(calls, 'hand_over', lambda key, every, most: seen.append('hand_over') or 3)
    monkeypatch.delenv(calls.HAND_OVER_ENV, raising=False)
    monkeypatch.setenv(runlog.SESSION_ENV, 's1')
    assert calls.main(['wait', 'abc123']) == 0 and seen == ['wait']        # hic ask on the command line, an own agent
    monkeypatch.setenv(calls.HAND_OVER_ENV, '1')
    assert calls.main(['wait', 'abc123']) == 3 and seen == ['wait', 'hand_over']


def test_a_lone_call_first_asks_for_the_others_then_every_running_call_is_handed_over(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    monkeypatch.setenv(runlog.SESSION_ENV, 's1')
    (tmp_path / 'sessions' / 's1').mkdir(parents=True)
    _call(tmp_path, 'abc123')
    now, lines = [0.0], []
    clock = dict(sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    assert calls.hand_over('abc123', out=lines.append, **clock) == 3
    assert now[0] >= calls.HAND_OVER_AFTER                         # it waited its minute first
    assert 'the only call you have started' in lines[-1] and 'do not depend on its result' in lines[-1]
    assert ask.handed_over('s1', tmp_path) == []                   # not handed over yet: the agent starts the others
    _call(tmp_path, 'def456')                                      # it did: a second, independent call
    started = now[0]
    assert calls.hand_over('abc123', out=lines.append, **clock) == 3
    assert now[0] - started < calls.HAND_OVER_AFTER                # the second hic wait hands over at once
    assert lines[-1].startswith('hic wait: ' + calls.HANDED_OVER) and 'abc123 def456' in lines[-1]
    assert ask.handed_over('s1', tmp_path) == ['abc123', 'def456']  # every running call of the session
    _call(tmp_path, 'abc123', running=False)
    # a handed-over call that ends before the agent ends its turn is still waited on: the queue resumes the agent at
    # once (12-12, Q52: it was dropped, and the run ended with the agent's waiting line as its answer)
    assert ask.handed_over('s1', tmp_path) == ['abc123', 'def456']
    _call(tmp_path, 'def456', running=False)
    assert ask.handed_over('s1', tmp_path) == ['abc123', 'def456']
    assert jobs._woken({'id': 's1', 'waiting_on': ask.handed_over('s1', tmp_path)})
    text = calls.woken_text(['abc123'])
    assert '[abc123] measure m: ok (run log line 3)' in text and 'Read it whole:' in text
    calls.waiting_file('s1').unlink()
    assert calls.hand_over('abc123', out=lines.append, **clock) == 0 and not calls.waiting_file('s1').exists()


def test_the_agents_resume_a_conversation_by_its_id():
    first = ask.agent_command('claude', 'claude', Path('/s'), Path('/w'), None)
    again = ask.agent_command('claude', 'claude', Path('/s'), Path('/w'), None, 'u-1')
    assert '--resume' not in first and again == first + ['--resume', 'u-1']
    codex = ask.agent_command('codex', 'codex', Path('/s'), Path('/w'), 'm')
    resumed = ask.agent_command('codex', 'codex', Path('/s'), Path('/w'), 'm', 't-1')
    assert resumed == codex[:-1] + ['resume', 't-1', '-']           # exec's options, then `resume <id> -`


def test_a_paused_job_is_resumed_when_its_calls_end_and_a_cancel_stops_them(queue_env, monkeypatch):  # noqa: F811
    sid = jobs.submit('q', [], None)
    folder = queue_env / 'sessions' / sid
    record = json.loads((folder / 'session.json').read_text())
    record.update(status='paused', waiting_on=['abc123'], agent_session='u-1', pid=None)
    ask.write_session(folder, record)
    _call(queue_env, 'abc123', sid=sid)
    started = []

    class Child:
        def poll(self):
            return 1                     # it ended at once: a paused record is not a failure
    monkeypatch.setattr(jobs.subprocess, 'Popen', lambda argv, **kw: started.append(argv[-1]) or Child())
    queue = jobs.Queue()
    queue.tick()
    assert started == [] and jobs.status(sid)['status'] == 'paused'
    assert jobs.paused_text(jobs.status(sid)).startswith('Paused until call abc123 (m, jobs 1/4) ends')
    _call(queue_env, 'abc123', running=False, sid=sid)
    queue.tick()
    assert started == [sid]
    queue.tick()
    assert jobs.status(sid)['status'] == 'paused'                   # the child's end did not fail it
    _call(queue_env, 'abc123', sid=sid)
    stopped = []
    monkeypatch.setattr('hicrun.detach.stop', lambda s, w: stopped.append(s) or ['abc123'])
    monkeypatch.setattr(jobs.session_folder, 'finish', lambda *a, **k: None)
    assert jobs.cancel(sid) == 'stopped' and stopped == [sid]
    assert jobs.status(sid)['stopped_calls'] == ['abc123']


def test_a_running_job_lists_what_each_finished_call_found(queue_env, monkeypatch):  # noqa: F811
    page = queue_env / 'm' / 'RESULT.md'
    page.parent.mkdir()
    page.write_text('# measure m: ok\n\n## Result\n### readings\n| reading | value |\n|---|---|\n'
                    '| n_called (boundaries called) | UT 881, IAA 964 |\n| other | 1 |\n')
    rows = [{'call': 4, 'kind': 'measure', 'name': 'm', 'status': 'ok', 'session_id': 's1', 'result': str(page)},
            {'call': 5, 'kind': 'measure', 'name': 'x', 'status': 'failed', 'session_id': 's1', 'result': 'ValueError: no'},
            {'call': 6, 'kind': 'measure', 'name': 'm', 'status': 'ok', 'session_id': 's2', 'result': str(page)}]
    monkeypatch.setattr(jobs.runlog, 'calls_of', lambda work=None: rows)
    assert jobs.finished('s1') == ['4. measure m: ok — n_called: UT 881, IAA 964', '5. measure x: failed']


def test_a_follow_up_queues_the_next_turn_of_a_finished_job_and_keeps_the_first_answer(queue_env):  # noqa: F811
    sid = jobs.submit('Do boundaries weaken?', [], None)
    folder = queue_env / 'sessions' / sid
    record = json.loads((folder / 'session.json').read_text())
    try:
        jobs.submit('And at 10 kb?', session=sid)
        raise AssertionError('a queued job took a follow-up')
    except ValueError as exc:
        assert 'when it has ended' in str(exc)
    record.update(status='done', ended='2026-12-11T13:00:00+09:00')
    ask.write_session(folder, record)
    try:
        jobs.submit('And at 10 kb?', session=sid)
        raise AssertionError('a job without its conversation took a follow-up')
    except ValueError as exc:
        assert 'new job' in str(exc)
    record['agent_session'] = 'u-1'
    ask.write_session(folder, record)
    (folder / 'answer.md').write_text('They weaken.\n')
    assert jobs.submit('And at 10 kb?', session=sid) == sid
    record = json.loads((folder / 'session.json').read_text())
    assert record['status'] == 'queued' and [t['question'] for t in record['turns']] == ['Do boundaries weaken?',
                                                                                        'And at 10 kb?']
    assert (folder / 'answer-1.md').read_text() == 'They weaken.\n' and record['turns'][1]['answer'] == 'answer-2.md'


def test_a_job_whose_agent_asks_the_person_takes_their_reply_and_queues_it(queue_env):  # noqa: F811
    from hicrun.serve import mcp_http
    sid = jobs.submit('Do compartments change?', [], None)
    folder = queue_env / 'sessions' / sid
    record = json.loads((folder / 'session.json').read_text())
    record.update(status='asking', asks='Are the two replicates biological or technical?', agent_session='u-1', pid=None)
    ask.write_session(folder, record)
    text = mcp_http.job_text(sid)
    assert 'The agent asks: Are the two replicates biological or technical?' in text and f'session="{sid}"' in text
    assert jobs.submit('Biological: two cultures.', session=sid) == sid      # a reply, not a follow-up
    record = json.loads((folder / 'session.json').read_text())
    assert record['status'] == 'queued' and record['reply'] == 'Biological: two cultures.' and 'turns' not in record
    assert record['exchanges'][0]['asks'].startswith('Are the two') and 'asks' not in record
    try:
        jobs.reply(sid, 'again')
        raise AssertionError('a job that asks nothing took a reply')
    except ValueError as exc:
        assert 'asks nothing' in str(exc)


def test_the_prompt_says_to_end_the_turn_only_when_hic_serve_takes_waits_over():
    plain = ask.prompt_text('q', [], [], Path('/w'), Path('/s'))
    handing = ask.prompt_text('q', [], [], Path('/w'), Path('/s'), hand_over=True)
    for text in (plain, handing):
        assert 'does not depend on its result the same way, all at once; then run one `hic wait` for all of\nthem' in text
    assert 'run it again until the calls end' in plain and calls.HANDED_OVER not in plain
    assert 'takes this wait over, that completes' in handing and 'End your turn then' in handing
    assert 'run it again until' not in handing


def test_hic_waits_hand_over_line_carries_the_words_hic_ask_watches_for(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    monkeypatch.setenv(runlog.SESSION_ENV, 's1')
    (tmp_path / 'sessions' / 's1').mkdir(parents=True)
    _call(tmp_path, 'abc123')
    now, lines = [0.0], []
    for _ in range(2):       # a lone call: first the others are asked for, then the wait is handed over
        calls.hand_over('abc123', out=lines.append, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    assert calls.HANDED_OVER in lines[-1]


def test_a_handed_over_wait_does_not_also_say_to_run_hic_wait_again(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    monkeypatch.setenv(runlog.SESSION_ENV, 's1')
    (tmp_path / 'sessions' / 's1').mkdir(parents=True)
    _call(tmp_path, 'abc123')
    now, lines = [0.0], []
    for _ in range(2):       # a lone call: first the others are asked for, then the wait is handed over
        calls.hand_over('abc123', out=lines.append, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    assert not any('again' in line and 'still running after' in line for line in lines)
    assert calls.HANDED_OVER in lines[-1]


def test_a_call_in_the_agents_own_process_is_not_handed_over(tmp_path, monkeypatch):
    # 12-11 replay, Q27: the agent's own `hic python` scripts ran the calls; ending its turn would have stopped them
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    monkeypatch.setenv(runlog.SESSION_ENV, 's1')
    (tmp_path / 'sessions' / 's1').mkdir(parents=True)
    rec = _call(tmp_path, 'abc123')                     # pid: this test process, not hicrun.detach
    rec.update(pid_ns=runlog.pid_namespace())
    (tmp_path / runlog.CALLS / 'abc123.json').write_text(json.dumps(rec))
    assert not calls.detached(rec)
    now, lines = [0.0], []
    assert calls.hand_over('abc123', out=lines.append, sleep=lambda s: now.__setitem__(0, now[0] + s),
                           clock=lambda: now[0]) == 3
    assert not calls.waiting_file('s1').exists() and not any(calls.HANDED_OVER in line for line in lines)
    assert any('run `hic wait abc123` again' in line for line in lines)
    assert calls.detached({**rec, 'pid_ns': 'pid:[1]'}) and calls.detached({**rec, 'host': 'elsewhere'})



def test_a_wait_in_which_a_call_ended_lets_the_agent_act_first_then_hands_over_all_running(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    monkeypatch.setenv(runlog.SESSION_ENV, 's1')
    (tmp_path / 'sessions' / 's1').mkdir(parents=True)
    _call(tmp_path, 'aaa111')
    _call(tmp_path, 'bbb222')
    now, lines = [0.0], []

    def sleep(s):           # the first call ends during the wait
        now[0] += s
        _call(tmp_path, 'aaa111', running=False)
    assert calls.hand_over(['aaa111', 'bbb222'], out=lines.append, sleep=sleep, clock=lambda: now[0], most=45) == 3
    assert now[0] <= 50                                            # a shorter --max is kept
    assert 'Read it whole:' in '\n'.join(lines) and lines[-1].startswith('hic wait: call aaa111 ended while bbb222')
    assert ask.handed_over('s1', tmp_path) == []                   # not handed over: its page comes first
    _call(tmp_path, 'ccc333')                                      # started beside the next hic wait
    started = now[0]
    assert calls.hand_over(['bbb222'], out=lines.append, sleep=sleep, clock=lambda: now[0]) == 3
    assert now[0] - started < 10 and lines[-1].startswith('hic wait: ' + calls.HANDED_OVER)
    assert ask.handed_over('s1', tmp_path) == ['bbb222', 'ccc333']


def test_the_agent_is_woken_when_the_first_call_ends_and_its_next_wait_hands_the_rest_over_at_once(queue_env, monkeypatch):  # noqa: F811,E501
    import time as clock_module
    monkeypatch.setenv(runlog.SESSION_ENV, 's1')
    (queue_env / 'sessions' / 's1').mkdir(parents=True)
    _call(queue_env, 'long11')
    _call(queue_env, 'short2')
    record = {'id': 's1', 'waiting_on': ['long11', 'short2']}
    assert not jobs._woken(record)                                  # both run
    _call(queue_env, 'short2', running=False)
    ended_at = clock_module.time()
    assert not jobs._woken(record, now=ended_at + 5)                # a moment for others to end with it
    assert jobs._woken(record, now=ended_at + jobs.SETTLE + 1)      # then the first one wakes the agent
    text = calls.woken_text(['long11', 'short2'], queue_env)
    assert text.startswith('hic serve: call short2 ended; long11 still run.') and 'Read it whole:' in text
    assert 'then run one `hic wait` for the calls still running' in text
    calls.waiting_file('s1').write_text(json.dumps({'nudged': ['long11']}))      # as the resume writes it
    now, lines = [0.0], []
    assert calls.hand_over(None, out=lines.append, sleep=lambda s: now.__setitem__(0, now[0] + s),
                           clock=lambda: now[0]) == 3
    assert now[0] < 10 and lines[-1].startswith('hic wait: ' + calls.HANDED_OVER)  # at once: nothing new ended
    assert 'as soon as one of them ends' in lines[-1]
    calls.waiting_file('s1').write_text(json.dumps({'nudged': ['long11']}))
    _call(queue_env, 'long11', running=False)                        # it ended before the agent's next hic wait
    lines.clear()
    calls.hand_over(None, out=lines.append, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    assert any(line.startswith('hic wait: [long11]') for line in lines)            # its page is not lost


def test_tools_refuse_an_unknown_parameter_and_take_session_where_a_session_is_meant():
    from hicrun import mcp
    from hicrun.serve import mcp_http
    reply = mcp.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                        'params': {'name': 'hic_methods', 'arguments': {'run': 'x'}}}, mcp_http.TOOLS, None, '')
    assert reply['result']['isError'] and 'unknown parameter run; it takes session, call, bib' in \
        reply['result']['content'][0]['text']
    assert mcp._argv('hic_methods', {'session': 's1', 'bib': True}) == ['methods', 's1', '--bib']
    names = {t['name']: set(t['inputSchema']['properties']) for t in mcp.TOOLS + mcp_http.TOOLS}
    assert all('session' in names[t] for t in ('hic_history', 'hic_problems', 'hic_methods', 'hic_submit', 'hic_run',
                                               'hic_job', 'hic_cancel'))
    text, failed = mcp_http.call('hic_job', {})
    assert failed and 'give session=' in text


def test_the_agent_texts_give_cores_as_a_word(tmp_path):
    from hicrun import config
    from hicrun.setup import agents
    assert 'HICRUN_CORES' not in config.cores_text(4) and 'cores=<n>' in config.cores_text(4)
    assert 'figure' in agents.ANALYSIS_COMMANDS and 'Bash(hic figure *)' in agents.skill_text()


def test_a_server_started_again_keeps_the_runs_going_and_fails_one_that_ended_without_its_end(queue_env, monkeypatch):  # noqa: F811
    """The agents run in sessions of their own and the queue reads the records each time, so a queue started again
    (hic serve restarted) leaves a run that goes on as it is, and fails one on this host whose process is gone."""
    import subprocess
    gone = subprocess.Popen(['true'])
    gone.wait()
    states = {}
    for name, pid, host in (('going', os.getpid(), os.uname().nodename), ('gone', gone.pid, os.uname().nodename),
                            ('elsewhere', gone.pid, 'another-host')):
        sid = jobs.submit(name, [], None)
        folder = queue_env / 'sessions' / sid
        record = json.loads((folder / 'session.json').read_text())
        record.update(status='running', pid=pid, host=host)
        ask.write_session(folder, record)
        states[name] = sid
    monkeypatch.setattr(jobs.subprocess, 'Popen', lambda *a, **k: (_ for _ in ()).throw(AssertionError('no launch')))
    jobs.Queue().tick()                     # a new queue: no child of its own
    saved = {name: json.loads((queue_env / 'sessions' / sid / 'session.json').read_text()) for name, sid in states.items()}
    assert saved['going']['status'] == 'running'
    assert saved['gone']['status'] == 'failed' and 'without recording an end' in saved['gone']['error']
    assert saved['elsewhere']['status'] == 'running'          # another host's run is not judged here
