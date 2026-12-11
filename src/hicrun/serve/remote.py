"""hic_run: an agent that is not on this machine (Claude in an app on a laptop, through the MCP endpoint of `hic serve`)
runs `hic query`, `hic measure` and `hic compare` on the server, as an agent with a shell would, and reads what they
printed; `hic register` the same way, so that it registers the user's maps (server paths or public URLs) itself. The read-only tools (hic_list, hic_describe, hic_result, hic_problems, ...) already cover the rest.

A conversation is a chat session of the work folder (what `hic session start` records): its first hic_run may give the
user's question (the command line stands in for it), the id that comes back goes with the next calls to keep them together, and every call it makes is that session's call, so the
session page shows them as it shows a headless agent's. The server owns the process, so no shell timeout of the agent
ends a long call; hic_run waits at most 50 s and says how to wait again. When the agent has answered the user it records
the answer with hic_run(session, answer=...): the session page then shows the answer beside the calls, and the report
(`hic report`) is made as it is for a headless agent's session. What is recorded and can be rerun is each call
(its arguments, the asset version, the results); the thread between the calls (which to run, in what order, how to read
them) stays in the remote agent's own conversation, so the whole analysis is not reproducible from this side. That is
by design. A session whose answer is never recorded has its calls and no
report."""
import json
import os
import re
import subprocess
import sys
import threading
import time

from hicrun import config, session_folder
from hicrun.mcp import FOLDER
from hicrun.setup import ask as asked

ALLOWED = ('query', 'measure', 'compare', 'register', 'figure')
LIMIT = 3000
PAGE_LIMIT = 24000          # a result page is read whole: the length of a definition page (hicrun.describe.PAGES_BUDGET)
COMMAND = [sys.executable, '-m', 'hicrun']        # what runs `hic` here; a test swaps it
_RUNS = {}                                       # (session id, run number) -> Popen, of this server process
_LOCK = threading.Lock()


def cut(text, limit=LIMIT, rest='hic_result has the whole page'):
    """text up to `limit` characters, cut at a blank line (at a line, else) and saying so."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    for sep in ('\n\n', '\n'):
        at = head.rfind(sep)
        if at > limit // 2:
            head = head[:at]
            break
    return head.rstrip() + f'\n…(cut; {rest})'


def part(text, start=0, limit=PAGE_LIMIT):
    """(the part of `text` from character `start`, cut at a blank line when it is longer than `limit`, the character to
    go on from or None): a long answer is read in parts with `hic_job from=`."""
    chunk = text[start:start + limit]
    if start + limit >= len(text):
        return chunk, None
    for sep in ('\n\n', '\n'):
        at = chunk.rfind(sep)
        if at > limit // 2:
            chunk = chunk[:at]
            break
    end = start + len(chunk)
    while text[end:end + 1] in ('\n', ' '):          # the next part starts at its first word
        end += 1
    return chunk.rstrip(), end


def page_of(text):
    """The result page a call printed when it ended (it starts at its `# query|measure|compare ...` line, after the lines
    the steps printed as they started), or None."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if re.match(r'# (query|measure|compare) \S', line):
            return '\n'.join(lines[i:])
    return None


LONG = ('A first run on large maps takes tens of minutes (each job is computed once and reused after); the call goes '
        'on whether you wait or not.')


def running(rec):
    """The line on a running call (its record) that hic_run and hic_job give: its step and its jobs done so far."""
    from hicrun import calls
    return 'Running now: ' + calls.heartbeat(rec)[len('hic wait: '):]


def _folder(sid):
    return config.work().expanduser().resolve() / 'sessions' / sid


def open_session(question, argv=()):
    """A new chat session for `question` (the user's words; the command line when none is given); its id."""
    question = (question or '').strip() or 'hic ' + ' '.join(str(a) for a in argv)
    sid = asked.new_id()
    folder = _folder(sid)
    folder.mkdir(parents=True)
    asked.write_session(folder, {
        'id': sid, 'question': question, 'agent': 'remote agent', 'model': '', 'started': asked.now(), 'ended': asked.now(),
        'status': 'done', 'data': [], 'answer': 'answer.md', 'transcript': '', 'call_attribution': 'session_id',
        'calls': [], 'mode': 'chat', 'spec': {'via': 'mcp-run'},
        'turns': [{'question': question, 'asked': asked.now(), 'answered': None, 'answer': 'answer-1.md'}]})
    return sid


def waited(seconds, done, step=1):
    """Wait up to `seconds` (at most 50) until done() is true; done()'s last value."""
    deadline = time.time() + min(max(int(seconds or 0), 0), 50)
    while not done() and time.time() < deadline:
        time.sleep(step)
    return done()


def start(sid, argv):
    """Start `hic <argv>` as a call of session `sid` (run() checks the command); its run number."""
    folder = _folder(sid)
    if not (folder / 'session.json').is_file():
        raise ValueError(f'no session {sid!r}: leave session out and give question to open one')
    runs = session_folder.log(folder, 'runs')
    runs.mkdir(exist_ok=True)
    with _LOCK:
        number = len(list(runs.glob('*.log'))) + 1
        env = {**os.environ, 'HICRUN_WORK': str(config.work().expanduser().resolve()),
               'HICRUN_SESSION_ID': sid}
        with open(runs / f'{number}.log', 'w') as log:
            proc = subprocess.Popen([*COMMAND, *argv], env=env, cwd=folder, stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=subprocess.STDOUT, start_new_session=True)
        (runs / f'{number}.json').write_text(json.dumps({'argv': list(argv), 'started': asked.now()}))
        _RUNS[(sid, number)] = proc
    return number


def output(sid, number, wait=0):
    """The text of run `number`: what it printed when it has ended, else that it still goes."""
    folder = _folder(sid)
    log = session_folder.found(folder, 'runs') / f'{number}.log'
    if not log.is_file():
        raise ValueError(f'session {sid} has no run {number}')
    proc = _RUNS.get((sid, number))
    head = f'Session {sid}, run {number}'
    if proc is not None and not waited(wait, lambda: proc.poll() is not None):
        record = call_record(log.read_text(errors='replace'))
        return '\n'.join([f'{head}: still running. Wait with hic_run(session="{sid}", run={number}, wait=50).',
                          *([running(record)] if record else []), LONG])
    text = log.read_text(errors='replace').strip()
    if proc is None:       # this server was restarted since the run started: the call's own record says where it is
        from hicrun import calls
        found = [call_record(text)]

        def ended():
            found[0] = call_record(log.read_text(errors='replace'))
            return not found[0] or calls.state(found[0]) != 'running'
        waited(wait, ended)
        record = found[0]
        state = record and calls.state(record)
        if state == 'running':
            return '\n'.join([f'{head}: still running (this server was restarted since it started; the call goes on). '
                              f'Wait with hic_run(session="{sid}", run={number}, wait=50).', running(record), LONG])
        text = log.read_text(errors='replace').strip()
        state = {'ended': 'finished' if (record or {}).get('status') != 'failed' else 'failed',
                 'stopped': 'stopped', 'gone': 'ended without a result (its process was killed; run the same call '
                 'again: its finished jobs are reused)'}.get(state) or (
            'ended (this server was restarted since it started, and no record of the call is left; if the output is '
            'incomplete, run the same call again: finished jobs are reused)')
    else:
        state = 'finished' if proc.returncode == 0 else f'failed (exit {proc.returncode})'
    ended = asked.now()
    session = json.loads((folder / 'session.json').read_text())
    session['ended'] = ended
    asked.write_session(folder, session)
    page = page_of(text)
    if page is not None:             # the steps' progress lines are in the log; the agent reads the page
        body = cut(page, PAGE_LIMIT, 'hic_result has the rest of the page')
    elif proc is not None and proc.returncode == 0:      # a registration (the samples it read, to check) or a figure
        body = cut(text, PAGE_LIMIT, 'hic_samples has them all')
    else:                            # a refusal or a failure: the end of the output says why
        body = text if len(text) <= LIMIT else '…' + text[-LIMIT:]
    return f'{head}: {state}\n\n{body}\n\n' + links(sid)


def call_record(text):
    """The call record (<work>/.calls/<id>.json) of the call a run's output names in its start line, or None."""
    found = re.search(r'\(call ([0-9a-f]{6})', text or '')
    if not found:
        return None
    from hicrun import calls
    return next((r for r in calls.records() if r.get('id') == found[1]), None)


def stop(sid, number=None):
    """hic_cancel on a session of hic_run calls: stop its running calls, or the call of run `number` (hicrun.detach);
    the text that says what was stopped."""
    from hicrun import detach
    if not (_folder(sid) / 'session.json').is_file():
        raise ValueError(f'no session {sid!r}')
    only = None
    if number:
        log = session_folder.found(_folder(sid), 'runs') / f'{int(number)}.log'
        if not log.is_file():
            raise ValueError(f'session {sid} has no run {number}')
        record = call_record(log.read_text(errors='replace'))
        only = [record['id']] if record else []
    stopped = detach.stop(sid, only=only)
    what = f'run {number}' if number else 'its calls'
    return (f'Session {sid}: stopped {what} ({", ".join(stopped)}); a rerun of the same call reuses its finished jobs'
            if stopped else f'Session {sid}: {what}: nothing running')


def links(sid):
    """Where the remote agent and its user see a session and take it home: its page, its bundle as a zip (the session
    folder's layout with the calls' results and recorded inputs; the same download as a handed-over job's) and, last,
    its folder on the server, for the user who works there over ssh (the paths the tools take stay relative)."""
    from hicrun.serve import base_url
    return (f'Result page (give it to the user; it opens in their browser through the same tunnel): '
            f'{base_url()}/session-{sid}.html\n'
            f'The session as a zip (its folder: answer, scripts, figures, tables; its calls\' results and recorded '
            f'inputs), for your own code: '
            f'{base_url()}/export-{sid}.zip\n'
            f'{FOLDER}{_folder(sid)}')


GUIDE = """# HiCAgent through the MCP tools

You are not on the server: the guide below is written for an agent with a shell there. Each command it names is a tool:

| The guide says | Through these tools |
|---|---|
| `hic list`, `hic describe <names> [--detail]` | `hic_list`, `hic_describe names=[...] detail=true` (`code=true`: the code behind one) |
| `hic datasets`, `hic samples <dataset>` | `hic_datasets`, `hic_samples dataset=<name>` |
| `hic query`, `measure`, `compare`, `register` ... | `hic_run argv=["query", "<name>", "<dataset>", "key=value", ...]`; a first call takes `question=` (the user's words) and opens a session: give `session=<id>` with the next calls |
| `hic wait <call>` | `hic_run session=<id> run=<n> wait=50`, again until it ends |
| `RESULT.md`, `REPORT.md`, a call's tables and figures | `hic_result call=<n>` (`page=card`, `report` or `files`; `file=<name>`, `from_row=`; `file=figures/<figure>.png` the figure its page names) |
| `hic figure render <name> <call>...` | `hic_run argv=["figure", "render", "<name>", "<n>", ...]`; `hic_job id=<session> figure=N` shows it |
| `RUNLOG.md`, `PROBLEMS.md`, `hic methods` | `hic_history`, `hic_problems`, `hic_methods` |
| `hic session answer` | `hic_run session=<id> answer=<your answer>`: recorded beside the calls, with the session's report; `hic_run argv=["session", "answer", "--help"]` says how to write it |
| `hic export` | the zip link a finished call gives |

- Register the user's maps with the server's paths (or public URLs, downloaded on the server). Check the conditions and
  replicates it prints against what the user said. When it says the assembly is unknown, run the command it gives.
- The Python section and `hic python` are for an agent on the server: you cannot run code there. To work on the tables
  with your own code, download the session's zip.
- A whole question can go to the agent on the server: `hic_submit` (`hic_profiles` lists its agents and models, and
  whether each runs code of its own there), then `hic_job id=<id> wait=50`.
- Paths in the replies are relative to the server's work folder. Each finished call gives the link to its result
  page: give it to the user to open in their browser.
- When a tool fails and its reply does not settle it:
  https://hicagent.japaneast.cloudapp.azure.com/docs/faq.html#troubleshooting

"""


def guide():
    """hic_run argv=["guide"]: the guide the local skill reads (USAGE.md, `hic guide`), after a short preface that maps
    its commands to these tools. One guide, not two."""
    from hicrun.setup import usage_path
    return GUIDE + usage_path().read_text()


def record_answer(sid, text):
    """Record `text` as the answer of session `sid` and make its report (a failure to make it is recorded; the answer
    stands). The line it returns says where to see it."""
    text = (text or '').strip()
    if not text:
        raise ValueError('the answer is empty')
    folder = _folder(sid)
    if not (folder / 'session.json').is_file():
        raise ValueError(f'no session {sid!r}')
    record = json.loads((folder / 'session.json').read_text())
    work = config.work().expanduser().resolve()
    from hicrun.setup import session as chat
    cited_calls, files = chat.missing(text, work, folder, here=work.parent)
    if cited_calls or files:
        raise ValueError('nothing recorded; the answer cites ' + '; '.join(filter(None, [
            f'calls {", ".join(map(str, cited_calls))} that the run log does not have' if cited_calls else '',
            'files that are not there: ' + ', '.join(files) if files else ''])) + '. Correct them and record it again.')
    turn = record['turns'][-1]
    (folder / turn['answer']).write_text(text + '\n')
    (folder / 'answer.md').write_text(text + '\n')
    turn['answered'] = asked.now()
    record.update(status='done', ended=asked.now(), calls=asked.session_folders(work, sid))
    asked.write_session(folder, record)
    record = session_folder.finish(work, sid, report=True)
    return f'Session {sid}: answer recorded ({len(record["calls"])} call(s))' + (
        f'; no report: {record["report_error"]}' if record.get('report_error') else '; its report is made') + '\n' + links(sid)


def run(args):
    """The text of one hic_run call: start (opening a session if none is given), or wait for a run, and read it."""
    sid = str(args.get('session') or '')
    number = args.get('run')
    if args.get('answer') is not None:
        if not sid:
            raise ValueError('give the session the answer belongs to')
        return record_answer(sid, args.get('answer'))
    if number:
        return output(sid, int(number), args.get('wait') or 0)
    argv = [str(a) for a in args.get('argv') or []]
    if argv == ['guide']:
        return guide()
    if argv == ['session', 'answer', '--help']:
        from hicrun.setup.session import WRITING
        return WRITING
    if not argv or argv[0] not in ALLOWED:           # refused before a session is opened for it
        raise ValueError(f'hic_run runs {", ".join(ALLOWED)} (argv starts with one of them), or argv=["guide"]; '
                         'the other tools read')
    if not sid:
        sid = open_session(args.get('question'), argv)
    number = start(sid, argv)
    return output(sid, number, 50 if args.get('wait') is None else args.get('wait'))
