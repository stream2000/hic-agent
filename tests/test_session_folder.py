"""The session folder's layout (hicrun.session_folder) and what reads it: the README, the Files view of the pages
(ui.files), the zip, hic_job; and the model and own-code choices made at submit (hicrun.serve.jobs)."""
import io
import json
import threading
import urllib.error
import urllib.request
import zipfile

import pytest

from hicrun import export, mcp, session_folder, ui
from hicrun.serve import jobs, mcp_http
from hicrun.ui import Pages, build, files
from hicrun.ui.history import History
from test_serve import _two_calls, queue_env, work  # noqa: F401  (the work folder, a session with two calls, the queue)

SID = '20261209-000000-abcd'
PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 16


def _own_files(folder):
    """What an agent leaves: a script, a picture and a table at the top, and some already in place."""
    (folder / 'plot_ma.py').write_text("import pandas\nt = pandas.read_csv('ma.tsv', sep='\\t')\n"
                                       "# draws ma.png from the call's table\nopen('queries/q-0/RESULT.md')\n")
    (folder / 'ma.png').write_bytes(PNG)
    (folder / 'ma.tsv').write_text('bin\tlog2\n' + ''.join(f'{i}\t0.{i}\n' for i in range(450)))
    (folder / 'figures').mkdir()
    (folder / 'figures' / 'ma.png').write_bytes(PNG)            # a name already there: the moved one gets -1
    (folder / 'scripts').mkdir()
    (folder / 'scripts' / 'helper.sh').write_text('echo one\necho two\n')
    (folder / 'notes.txt').write_text('kept at the top\n')
    (folder / 'log').mkdir()
    run = 'cat > scripts/helper.sh <<EOF\necho one\nEOF\napptainer exec x.sif /bin/bash -e scripts/helper.sh queries/q-1 x.tsv 2>&1 | tail'
    (folder / 'log' / 'transcript.jsonl').write_text(json.dumps({'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'name': 'Bash', 'id': 'r', 'input': {'command': run}}]}}) + '\n')
    record = json.loads((folder / 'session.json').read_text())
    (folder / 'session.json').write_text(json.dumps({**record, 'transcript': 'log/transcript.jsonl'}))


def test_the_folder_is_put_in_place_and_its_readme_says_what_is_where(work, monkeypatch):
    folder = _two_calls(work, monkeypatch)
    _own_files(folder)
    record = session_folder.finish(work, SID, tidy_up=True)
    assert sorted(map(tuple, record["moved"])) == [('ma.png', 'figures/ma-1.png'), ('ma.tsv', 'tables/ma.tsv'),
                                                   ('plot_ma.py', 'scripts/plot_ma.py')]
    assert (folder / 'notes.txt').is_file() and not (folder / 'ma.png').exists()
    assert list(session_folder.files(folder))[:2] == ['README.md', 'answer.md']
    readme = (folder / 'README.md').read_text()
    lines = readme.splitlines()
    assert lines[0] == '# Do boundaries weaken?' and 'agent: Claude Code' in lines[2] and 'data: d' in lines[2]
    assert '| The answer | `answer.md` |' in readme
    assert '| Call 1: query q, ok (design: contrasts 1/1 samples) | `queries/q-0/` |' in readme
    assert '| Script (reads queries/q-0/RESULT.md; writes tables/ma.tsv) | `scripts/plot_ma.py` |' in readme
    assert '| Figure | `figures/ma-1.png` |' in readme and '| Table | `tables/ma.tsv` |' in readme
    assert '| Script (reads queries/q-1/) | `scripts/helper.sh` |' in readme and 'transcript.jsonl | `log/` |' in readme
    assert 'Moved into place when the session ended: ma.png → figures/ma-1.png' in readme
    assert f'hic export {SID} ./run-bundle --zip' in readme
    again = session_folder.finish(work, SID, tidy_up=True)          # a second ending moves nothing and keeps the list
    assert again['moved'] == record['moved']


def test_an_older_session_with_its_logs_at_the_top_still_reads(work, monkeypatch):
    folder = _two_calls(work, monkeypatch)
    (folder / 'transcript.jsonl').write_text(json.dumps({'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'name': 'Bash', 'id': 'a', 'input': {'command': 'hic list'}}]}}) + '\n')
    (folder / 'hic-ask.log').write_text('started\n')
    assert session_folder.found(folder, 'hic-ask.log') == folder / 'hic-ask.log'
    assert session_folder.found(folder, 'agent.stderr') == folder / 'log' / 'agent.stderr'
    site = work / 'site'
    site.mkdir()
    build(History(work), site, datasets={}, catalog_groups=[])
    assert 'hic list' in (site / f'session-{SID}-log.html').read_text()
    overview = (site / f'session-{SID}.html').read_text()
    assert 'Boundaries weaken.' in overview and 'hic-ask.log' not in overview.split('<h2>Files</h2>')[1].split('</ul>')[0]


def test_the_files_view_lists_a_session_and_opens_each_kind_by_its_name_only(work, monkeypatch):
    folder = _two_calls(work, monkeypatch)
    _own_files(folder)
    session_folder.finish(work, SID, tidy_up=True)
    (folder / 'answer.md').write_text('See ![the plot](figures/ma.png).\n')
    (folder / 'data.bin').write_bytes(b'\0\1\2')
    other = work / 'sessions' / 'other'
    other.mkdir()
    (other / 'session.json').write_text(json.dumps({'id': 'other', 'status': 'done'}))
    (other / 'secret.txt').write_text('not yours')
    (work.parent / 'outside.txt').write_text('outside')
    pages = Pages(History(work), work, live=True)
    query = {'session': SID}
    listing = files.page(pages, query)
    assert 'figures/</a>' in listing and 'scripts/</a>' in listing and 'Call 1 · q' in listing
    assert 'On the server: cd ' + str(folder) in listing and 'aria-current="page">Files' in listing
    assert '<img loading="lazy"' in files.page(pages, {**query, 'path': 'figures'})        # a folder of pictures: thumbnails
    script = files.page(pages, {**query, 'path': 'scripts/helper.sh'})
    assert '<td class="no">2</td><td>echo two</td>' in script
    table = files.page(pages, {**query, 'path': 'tables/ma.tsv'})
    assert '450 rows, the first 200 shown' in table and '<td>199</td>' in table and '<td>200</td>' not in table
    assert 'download=1' in table
    assert '<img src="file?session=' in files.page(pages, {**query, 'path': 'answer.md'})
    assert 'is not shown here' in files.page(pages, {**query, 'path': 'data.bin'})
    kind, body, name = files.raw(pages.history, {**query, 'path': 'figures/ma.png'})
    assert kind == 'image/png' and body == PNG and name is None
    assert files.raw(pages.history, {**query, 'path': 'tables/ma.tsv'})[2] == 'ma.tsv'       # anything else: downloaded
    for wanted in ('../other/secret.txt', str(other / 'secret.txt'), '../../outside.txt', str(work.parent / 'outside.txt'),
                   'session.json/../../other/secret.txt'):
        with pytest.raises(files.Refused, match='no file'):
            files.page(pages, {**query, 'path': wanted})
        with pytest.raises(files.Refused):
            files.raw(pages.history, {**query, 'path': wanted})
    with pytest.raises(files.Refused, match='no session'):
        files.page(pages, {'session': '../sessions/other'})
    assert listing.index('README.md') < listing.index('answer.md') < listing.index('scripts/') < listing.index('log/')
    (folder / 'tables' / 'many').mkdir()
    for i in range(files.LIMIT + 5):
        (folder / 'tables' / 'many' / f'{i:04d}.tsv').write_text('a\n')
    many = files.page(Pages(History(work), work, live=True), {**query, 'path': 'tables/many'})
    assert f'The first {files.LIMIT} of {files.LIMIT + 5}' in many and '0299.tsv' in many and '0300.tsv' not in many
    call = files.page(pages, {'call': '1'})
    assert 'RESULT.md' in call and 'Call 1' in call
    with pytest.raises(files.Refused):
        files.raw(pages.history, {'call': '1', 'path': '../../sessions/other/secret.txt'})


def test_the_files_view_is_served_by_the_one_server_and_refuses_with_404(work, monkeypatch):
    folder = _two_calls(work, monkeypatch)
    _own_files(folder)
    session_folder.finish(work, SID, tidy_up=True)
    server = {}

    class Server(ui.HTTPServer):
        def __init__(self, address, handler):
            super().__init__(('127.0.0.1', 0), handler)
            server['it'] = self
    monkeypatch.setattr(ui, 'HTTPServer', Server)
    threading.Thread(target=ui.serve, args=(work, 0), daemon=True).start()
    while 'it' not in server:
        pass
    base = f'http://127.0.0.1:{server["it"].server_port}'
    page = urllib.request.urlopen(f'{base}/files?session={SID}&path=scripts/plot_ma.py').read().decode()
    assert 'read_csv' in page and 'Content-Security-Policy' not in page.split('</head>')[1]
    reply = urllib.request.urlopen(f'{base}/file?session={SID}&path=figures/ma.png')
    assert reply.headers['Content-Type'] == 'image/png' and 'script-src' in reply.headers['Content-Security-Policy']
    with pytest.raises(urllib.error.HTTPError) as stop:
        urllib.request.urlopen(f'{base}/file?session={SID}&path=../../../etc/passwd')
    assert stop.value.code == 404
    overview = urllib.request.urlopen(f'{base}/session-{SID}.html').read().decode()
    assert f'href="files?session={SID}"' in overview and 'files?session=' + SID + '&amp;path=scripts/plot_ma.py' in overview
    server['it'].shutdown()


def test_a_session_export_unpacks_to_the_same_layout_with_its_readme_on_top(work, monkeypatch, tmp_path):
    folder = _two_calls(work, monkeypatch)
    _own_files(folder)
    session_folder.finish(work, SID, tidy_up=True)
    archive = export.create(SID, str(tmp_path / 'bundle'), zipped=True, quiet=True)
    names = zipfile.ZipFile(archive).namelist()
    assert {'README.md', 'answer.md', 'scripts/plot_ma.py', 'figures/ma-1.png', 'tables/ma.tsv', 'log/transcript.jsonl',
            'results/index.html', 'replay.json'} <= set(names)
    readme = zipfile.ZipFile(archive).read('README.md').decode()
    assert readme.startswith('# Do boundaries weaken?') and '`results/call-1.html`' in readme and '## Replay' in readme
    assert str(work) not in readme


def test_a_job_counts_the_sessions_own_figures_with_the_reports_and_ends_with_its_folder(queue_env, monkeypatch):
    folder = _two_calls(queue_env, monkeypatch)
    _own_files(folder)
    session_folder.finish(queue_env, SID, tidy_up=True)
    shown = folder / 'report' / 'figures'
    shown.mkdir(parents=True)
    (shown / '01-decay.png').write_bytes(PNG)
    (shown / 'figures.json').write_text(json.dumps([{'name': 'decay', 'title': 'Decay curves', 'file': '01-decay.png'}]))
    text = mcp_http.job_text(SID)
    assert '1. Decay curves' in text and '2. figures/ma-1.png' in text and '3. figures/ma.png' in text
    assert text.rstrip().splitlines()[-1] == f'Folder on the server (for the user, over ssh): {folder}'
    content, error = mcp_http.call('hic_job', {'id': SID, 'figure': 3})
    assert not error and content[0]['type'] == 'image'


def test_a_running_job_names_its_call_and_says_one_short_line_when_nothing_moved(queue_env, monkeypatch):
    from hicrun import calls, runlog
    sid = jobs.submit('q', [], None)
    record = json.loads((queue_env / 'sessions' / sid / 'session.json').read_text())
    record.update(status='running', started=jobs.now())
    (queue_env / 'sessions' / sid / 'session.json').write_text(json.dumps(record))
    monkeypatch.setattr(jobs, '_alive', lambda r: True)
    folder = runlog.calls_dir(queue_env)
    folder.mkdir(parents=True)
    (folder / 'abc123.json').write_text(json.dumps({'id': 'abc123', 'session_id': sid, 'kind': 'query', 'name': 'loops',
                                                    'started': jobs.now(), 'state': 'running', 'step': 'calls'}))
    monkeypatch.setattr(calls, '_alive', lambda r: True)
    monkeypatch.setattr(mcp_http.remote, 'waited', lambda *a, **k: None)
    first = mcp_http.job_text(sid, wait=50)
    assert 'Running now: [abc123] query loops running 0m0' in first and 'step calls' in first
    second = mcp_http.job_text(sid, wait=50)
    assert second.count('\n') == 0 and 'still running' in second and 'waiting on calls' in second


def test_the_model_and_own_code_chosen_at_submit_are_recorded_and_a_mode_that_cannot_run_is_refused(queue_env, monkeypatch):
    monkeypatch.setattr(jobs.profiles, 'get', lambda name: {'name': 'Claude Code', 'harness': 'claude', 'model': 'opus',
                                                            'env': {}, 'note': ''})
    sid = jobs.submit('q', [], None, model='claude-sonnet-5-5', own_code='off')
    spec = json.loads((queue_env / 'sessions' / sid / 'session.json').read_text())['spec']
    assert spec['profile']['model'] == 'claude-sonnet-5-5' and spec['own_code'] == 'off'
    plain = json.loads((queue_env / 'sessions' / jobs.submit('q', [], None) / 'session.json').read_text())['spec']
    assert plain['profile']['model'] == 'opus' and plain['own_code'] is None
    assert json.loads((queue_env / 'sessions' / jobs.submit('q', [], None, own_code='host') / 'session.json')
                      .read_text())['spec']['own_code'] == 'host'
    with pytest.raises(ValueError, match='own_code sandbox cannot run here: own code off \\(no sandbox here\\)'):
        jobs.submit('q', [], None, own_code='sandbox')         # Docker here: no Apptainer sandbox
    with pytest.raises(ValueError, match='own_code is one of sandbox, off, host'):
        jobs.submit('q', [], None, own_code='root')
    assert [m for m, _ in jobs.own_code_choices(jobs.profiles.get(None))] == ['off', 'host']
    monkeypatch.setattr(jobs.profiles, 'get', lambda name: {'name': 'Fixed', 'harness': 'claude', 'model': '', 'env': {},
                                                            'note': '', 'own_code': 'off'})
    with pytest.raises(ValueError, match="fixed to off by the server's administrator"):
        jobs.submit('q', [], None, own_code='host')
    assert jobs.own_code_choices(jobs.profiles.get(None)) == [('off', jobs.ask_setup.decide('claude', 'docker', {
        'own_code': 'off'}).note)]
    from hicrun.serve import web
    again = web.form_from(sid)
    assert again['model'] == 'claude-sonnet-5-5' and again['own_code'] == 'off'
    facts = session_folder.about(json.loads((queue_env / 'sessions' / sid / 'session.json').read_text()))
    assert facts['agent'] == 'Claude Code, claude-sonnet-5-5' and facts['own code'] == "off (hic's analyses only)"


def test_hic_submit_passes_the_choices_and_hic_profiles_says_any_model_may_be_given(queue_env):
    def call(name, **args):
        reply = mcp_http.handle_body(json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                                                 'params': {'name': name, 'arguments': args}}))
        return reply['result']['content'][0]['text'], reply['result']['isError']
    text, failed = call('hic_submit', question='q', model='other-model', own_code='host')
    sid = text.split()[1]
    spec = json.loads((queue_env / 'sessions' / sid / 'session.json').read_text())['spec']
    assert not failed and spec['profile']['model'] == 'other-model' and spec['own_code'] == 'host'
    text, failed = call('hic_submit', question='q', own_code='sandbox')
    assert failed and 'cannot run here' in text
    assert "hic_submit model= takes any model the agent's login or gateway serves." in call('hic_profiles')[0]
    tools = {t['name']: t for t in mcp_http.TOOLS}
    assert all(len(t['description']) <= 300 for t in mcp_http.TOOLS)
    assert 'unless the user asks' in tools['hic_submit']['description']
