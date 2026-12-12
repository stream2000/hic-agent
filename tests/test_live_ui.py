"""The live page of a session still going (hicrun.ui.live) and its `/live?session=<id>` endpoint."""
import json
import os
import threading
import time
import urllib.error
import urllib.request

from hicrun import config, ledger, runlog, ui
from hicrun.ui import build, live, shell
from hicrun.ui.history import History


def _call_record(work, call_id, sid, name='boundary_comparison', running=True, jobs_done=2, jobs_total=4):
    folder = work / runlog.CALLS
    folder.mkdir(exist_ok=True)
    rec = {'id': call_id, 'pid': os.getpid(), 'host': os.uname().nodename, 'kind': 'query', 'name': name,
           'started': '2026-12-12T10:38:00+09:00', 'state': 'running' if running else 'ended',
           'session_id': sid, 'jobs_done': jobs_done, 'jobs_total': jobs_total}
    (folder / f'{call_id}.json').write_text(json.dumps(rec))
    return rec


def _finished_call(work, sid, name='boundary_comparison'):
    folder = work / 'queries' / f'{name}-0'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'RESULT.md').write_text(f'# query {name}\n\n## Result\n| reading | value |\n|---|---|\n| n | 10 |\n')
    os.environ[runlog.SESSION_ENV] = sid
    try:
        with runlog.call('query', name):
            ledger.append(kind='query', query=name, folder=str(folder))
            runlog.write('query', name, 'ok', folder / 'RESULT.md')
    finally:
        os.environ.pop(runlog.SESSION_ENV, None)


def _session(work, sid, status='running', **extra):
    folder = work / 'sessions' / sid
    (folder / 'log').mkdir(parents=True, exist_ok=True)
    record = {'id': sid, 'question': 'Do loops change after TNF-alpha?', 'agent': 'codex', 'model': '',
              'status': status, 'started': '2026-12-12T10:38:00+09:00', 'ended': None, 'pid': os.getpid(),
              'host': os.uname().nodename, 'answer': 'answer.md', 'transcript': 'log/transcript.jsonl',
              'call_attribution': 'session_id', 'calls': [], 'data': ['GSE121520'],
              'spec': {'question': 'Do loops change after TNF-alpha?', 'data': ['GSE121520'],
                       'profile': {'name': 'Codex', 'harness': 'codex', 'model': ''}, 'submitted_by': 'me'},
              **extra}
    (folder / 'session.json').write_text(json.dumps(record))
    return folder


def test_events_parses_codex_and_claude_streams_including_running_tools_and_ask(tmp_path):
    codex_dir = tmp_path / 'codex'
    codex_dir.mkdir()
    codex_events = [
        {'type': 'thread.started', 'thread_id': 't1'},
        {'type': 'item.completed', 'item': {'id': 'r1', 'type': 'reasoning', 'text': 'Check dataset first'}},
        {'type': 'item.completed', 'item': {'id': 'm1', 'type': 'agent_message', 'text': 'Inspecting libraries.'}},
        {'type': 'item.started', 'item': {'id': 'c1', 'type': 'command_execution',
                                          'command': "/bin/bash -lc 'hic samples GSE121520'"}},
        {'type': 'item.completed', 'item': {'id': 'c1', 'type': 'command_execution',
                                            'command': "/bin/bash -lc 'hic samples GSE121520'",
                                            'aggregated_output': 'rep1\nrep2\n', 'exit_code': 0}},
        {'type': 'item.completed', 'item': {'id': 'f1', 'type': 'file_change',
                                            'changes': [{'path': '/tmp/scripts/plot.py', 'kind': 'add'}],
                                            'status': 'completed'}},
        {'type': 'item.started', 'item': {'id': 'c2', 'type': 'command_execution',
                                          'command': "/bin/bash -lc 'hic query loop_comparison GSE121520'"}},
        {'type': 'item.completed', 'item': {'id': 't1', 'type': 'todo_list',
                                            'items': [{'text': 'Check samples', 'completed': True},
                                                      {'text': 'Run loops', 'completed': False}]}},
        {'type': 'item.completed', 'item': {'id': 'm2', 'type': 'agent_message',
                                            'text': 'Question for you: Are rep1 and rep2 biological replicates?'}},
    ]
    (codex_dir / 'transcript.jsonl').write_text('\n'.join(json.dumps(e) for e in codex_events))
    parsed = live.events({'directory': codex_dir, 'status': 'running'})
    assert [e['kind'] for e in parsed] == ['thought', 'agent', 'command', 'tool', 'command', 'plan', 'ask']
    assert parsed[2]['command'] == 'hic samples GSE121520' and parsed[2]['state'] == 'ok'
    assert parsed[4]['state'] == 'running'            # started without completed while session runs
    assert parsed[6]['text'] == 'Are rep1 and rep2 biological replicates?'

    claude_dir = tmp_path / 'claude'
    claude_dir.mkdir()
    claude_events = [
        {'type': 'system', 'subtype': 'init', 'model': 'claude-opus-4-6'},
        {'type': 'assistant', 'message': {'content': [
            {'type': 'thinking', 'thinking': ''},
            {'type': 'thinking', 'thinking': 'Let me inspect the dataset.'},
            {'type': 'tool_use', 'id': 'u1', 'name': 'Bash', 'input': {'command': 'hic wait abc123'}},
            {'type': 'tool_use', 'id': 'u2', 'name': 'Read', 'input': {'file_path': '/tmp/sessions/s1/README.md'}},
        ]}},
        {'type': 'user', 'message': {'content': [
            {'type': 'tool_result', 'tool_use_id': 'u1', 'content': 'still running', 'is_error': True},
            {'type': 'tool_result', 'tool_use_id': 'u2', 'content': 'readme text', 'is_error': False},
        ]}},
        {'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'id': 'u3', 'name': 'Bash', 'input': {'command': 'hic measure loop_strength x',
                                                                       'run_in_background': True}}]}},
        {'type': 'system', 'subtype': 'task_started', 'task_id': 'bg1', 'tool_use_id': 'u3', 'description': 'x'},
        {'type': 'user', 'message': {'content': [
            {'type': 'tool_result', 'tool_use_id': 'u3', 'content': 'Command running in background'}]}},
        {'type': 'system', 'subtype': 'task_started', 'task_id': 'tk1', 'description': 'Background check'},
        {'type': 'system', 'subtype': 'task_notification', 'task_id': 'tk1', 'status': 'completed',
         'summary': 'Background check done', 'duration_ms': 4000},
        {'type': 'system', 'subtype': 'permission_denied', 'tool_name': 'Bash', 'decision_reason': 'denied'},
        {'type': 'result', 'subtype': 'success', 'duration_api_ms': 2500, 'usage': {'output_tokens': 300}},
    ]
    (claude_dir / 'transcript.jsonl').write_text('\n'.join(json.dumps(e) for e in claude_events))
    got = live.events({'directory': claude_dir, 'status': 'running'})
    assert [e['kind'] for e in got] == ['thought', 'command', 'tool', 'command', 'event', 'event']
    assert got[1]['state'] == 'ok'                    # hic wait exit 3 is not a failure
    assert got[2]['tool'] == 'Read' and got[2]['summary'] == 's1/README.md'
    assert got[3]['state'] == 'running'               # a command sent to the background is one row, going on
    assert got[4]['text'] == 'Background check done (4s)' and got[5]['state'] == 'failed'


def test_a_session_still_going_opens_as_its_thread_with_the_dock_and_a_finished_one_as_its_overview(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    # 1) Asking session with prior steps and a linked hic call
    sid_ask = '20261212-103833-ask1'
    f_ask = _session(tmp_path, sid_ask, status='asking', pid=None,
                     asks='Are `rep1` and `rep2` biological replicates?', asked_at='2026-12-12T10:39:00+09:00')
    _finished_call(tmp_path, sid_ask, 'boundary_comparison')
    (f_ask / 'log' / 'transcript.jsonl').write_text('\n'.join(json.dumps(e) for e in [
        {'type': 'item.completed', 'item': {'id': 'm1', 'type': 'agent_message', 'text': 'Checking the dataset.'}},
        {'type': 'item.completed', 'item': {'id': 'c1', 'type': 'command_execution',
                                            'command': "/bin/bash -lc 'hic query boundary_comparison GSE121520'",
                                            'aggregated_output': 'done', 'exit_code': 0}},
        {'type': 'item.completed', 'item': {'id': 'm2', 'type': 'agent_message',
                                            'text': 'Question for you: Are `rep1` and `rep2` biological replicates?'}},
    ]))

    # 2) Paused session waiting on a detached hic call with progress
    sid_pause = '20261212-104000-pau1'
    _session(tmp_path, sid_pause, status='paused', pid=None, waiting_on=['call99'],
             exchanges=[{'asks': 'Use hg38?', 'reply': 'Yes, hg38.', 'by': 'me'}])
    _call_record(tmp_path, 'call99', sid_pause, name='loop_comparison', running=True, jobs_done=3, jobs_total=6)

    # 3) Done session keeps standard Overview reading page
    sid_done = '20261212-100000-don1'
    f_done = _session(tmp_path, sid_done, status='done', pid=None, ended='2026-12-12T10:05:00+09:00')
    (f_done / 'answer.md').write_text('Loops are unchanged.\n')

    site = tmp_path / 'site'
    site.mkdir()
    build(History(tmp_path), site, datasets={}, catalog_groups=[], submit=True, live=True)

    ask_page = (site / 'sessions' / sid_ask / 'index.html').read_text()
    assert 'data-live-session="' + sid_ask + '"' in ask_page
    assert 'class="card summary"' not in ask_page                # the facts are one line under the title
    assert '<div class="attrs"><b>Codex, its default model</b> · <b>GSE121520</b>' in ask_page
    assert '<details class="work" data-key="wg-1">' in ask_page  # a finished stretch of work is one closed line
    assert 'class="dock dock-ask"' in ask_page and '<dialog' not in ask_page   # the question and reply box in the dock
    assert ask_page.count('biological replicates?') == 1                  # once: in the dock, not again in the thread
    assert '<code>rep1</code>' in ask_page and 'href="/calls/1"' in ask_page
    assert 'Checking the dataset.' in ask_page
    assert '<meta http-equiv="refresh"' not in ask_page          # never wipes an asking reply box
    assert "connect-src 'self'" in ask_page

    pause_page = (site / 'sessions' / sid_pause / 'index.html').read_text()
    assert 'hic serve resumes the agent when this call ends' in pause_page   # the dock: what it waits on
    assert '3/6 jobs' in pause_page and 'Yes, hg38.' in pause_page
    assert '<noscript><meta http-equiv="refresh" content="2"></noscript>' in pause_page and 'data-refresh="2"' in pause_page

    done_page = (site / 'sessions' / sid_done / 'index.html').read_text()
    assert 'data-live-session=' not in done_page and 'Loops are unchanged.' in done_page
    assert 'class="card summary"' in done_page                   # finished Overview keeps full summary card


def test_the_server_draws_a_page_when_asked_so_a_session_going_is_current_without_a_rebuild(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'work', lambda: tmp_path)
    sid = '20261212-104500-run1'
    folder = _session(tmp_path, sid, status='running')
    transcript = folder / 'log' / 'transcript.jsonl'
    transcript.write_text(json.dumps(
        {'type': 'item.started', 'item': {'id': 'c1', 'type': 'command_execution', 'command': 'hic guide'}}) + '\n')
    server = {}

    class Server(ui.HTTPServer):
        def __init__(self, address, handler):
            super().__init__(('127.0.0.1', 0), handler)
            server['it'] = self

    monkeypatch.setattr(ui, 'HTTPServer', Server)
    thread = threading.Thread(target=ui.serve, args=(tmp_path, 0), daemon=True)
    thread.start()
    while 'it' not in server:
        time.sleep(0.01)
    port = server['it'].server_port
    try:
        page = urllib.request.urlopen(f'http://127.0.0.1:{port}/sessions/{sid}').read().decode()
        assert 'hic guide' in page and 'data-refresh="2"' in page and "connect-src 'self'" in page
        with transcript.open('a') as handle:          # the transcript grows: the next request reads it
            handle.write(json.dumps({'type': 'item.completed', 'item': {'id': 'm1', 'type': 'agent_message',
                                                                        'text': 'Reading the guide now.'}}) + '\n')
        assert 'Reading the guide now.' in urllib.request.urlopen(f'http://127.0.0.1:{port}/sessions/{sid}').read().decode()
        short = urllib.request.urlopen(f'http://127.0.0.1:{port}/run1')          # the end of its id: sent on
        assert short.url.endswith(f'/sessions/{sid}')
        try:
            urllib.request.urlopen(f'http://127.0.0.1:{port}/sessions/no-such')
            raise AssertionError('expected 404')
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
    finally:
        server['it'].shutdown()
