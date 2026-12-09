"""hic_run: an agent that is not on this machine (Claude in an app on a laptop, through the MCP endpoint of `hic serve`)
runs `hic query`, `hic measure` and `hic compare` on the server, as an agent with a shell would, and reads what they
printed. The read-only tools (hic_list, hic_describe, hic_result, hic_problems, ...) already cover the rest.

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

from hicrun import config
from hicrun.setup import ask as asked

ALLOWED = ('query', 'measure', 'compare')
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


def start(sid, argv):
    """Start `hic <argv>` as a call of session `sid`; its run number."""
    if not argv or argv[0] not in ALLOWED:
        raise ValueError(f'hic_run runs {", ".join(ALLOWED)} (argv starts with one of them); the other tools read')
    folder = _folder(sid)
    if not (folder / 'session.json').is_file():
        raise ValueError(f'no session {sid!r}: leave session out and give question to open one')
    runs = folder / 'runs'
    runs.mkdir(exist_ok=True)
    with _LOCK:
        number = len(list(runs.glob('*.log'))) + 1
        env = {**os.environ, 'HICRUN_WORK': str(config.work().expanduser().resolve()), 'HICRUN_MODE': 'interactive',
               'HICRUN_SESSION_ID': sid}
        with open(runs / f'{number}.log', 'w') as log:
            proc = subprocess.Popen([*COMMAND, *argv], env=env, cwd=folder, stdout=log, stderr=subprocess.STDOUT,
                                    start_new_session=True)
        (runs / f'{number}.json').write_text(json.dumps({'argv': list(argv), 'started': asked.now()}))
        _RUNS[(sid, number)] = proc
    return number


def output(sid, number, wait=0):
    """The text of run `number`: what it printed when it has ended, else that it still goes."""
    folder = _folder(sid)
    log = folder / 'runs' / f'{number}.log'
    if not log.is_file():
        raise ValueError(f'session {sid} has no run {number}')
    proc = _RUNS.get((sid, number))
    deadline = time.time() + min(max(int(wait or 0), 0), 50)
    while proc is not None and proc.poll() is None and time.time() < deadline:
        time.sleep(1)
    head = f'Session {sid}, run {number}'
    if proc is not None and proc.poll() is None:
        return f'{head}: still running. Wait with hic_run(session="{sid}", run={number}, wait=50).'
    text = log.read_text(errors='replace').strip()
    if proc is None:
        state = 'ended (this server was restarted since it started; if the output is incomplete, run the same call again: finished jobs are reused)'
    else:
        state = 'finished' if proc.returncode == 0 else f'failed (exit {proc.returncode})'
    ended = asked.now()
    session = json.loads((folder / 'session.json').read_text())
    session['ended'] = ended
    asked.write_session(folder, session)
    page = page_of(text)
    if page is not None:             # the steps' progress lines are in the log; the agent reads the page
        body = cut(page, PAGE_LIMIT, 'hic_result has the rest of the page')
    else:                            # a refusal or a failure: the end of the output says why
        body = text if len(text) <= LIMIT else '…' + text[-LIMIT:]
    return f'{head}: {state}\n\n{body}'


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
    turn = record['turns'][-1]
    (folder / turn['answer']).write_text(text + '\n')
    (folder / 'answer.md').write_text(text + '\n')
    turn['answered'] = asked.now()
    work = config.work().expanduser().resolve()
    record.update(status='done', ended=asked.now(), calls=asked.session_folders(work, sid))
    try:
        from hicrun import report
        record['report'] = str(report.build(work, sid).relative_to(folder))
    except Exception as exc:
        record['report_error'] = f'{type(exc).__name__}: {exc}'
    asked.write_session(folder, record)
    return f'Session {sid}: answer recorded ({len(record["calls"])} call(s))' + (
        f'; no report: {record["report_error"]}' if record.get('report_error') else '; its report is made')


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
    if not argv or argv[0] not in ALLOWED:           # refused before a session is opened for it
        raise ValueError(f'hic_run runs {", ".join(ALLOWED)} (argv starts with one of them); the other tools read')
    if not sid:
        sid = open_session(args.get('question'), argv)
    number = start(sid, argv)
    return output(sid, number, 50 if args.get('wait') is None else args.get('wait'))
