"""`hic session`: record a conversation in an agent's own chat (Claude Code, Codex, any agent with a shell) as a session
of the work folder, as `hic ask` records its headless run, so `hic ui`, `hic history`, `hic methods` and `hic export`
show the question, every call and the answer.

  hic session start "<question>"      the user's question, word for word: opens a session; the calls after it are its own
  hic session ask "<question>"        a follow-up in the same conversation: a new turn of that session
  hic session answer [TEXT | --file F]   the answer you gave to the open turn (stdin when neither is given)
  hic session                         the open session, if any

The agent runs two commands per question, whatever agent it is: `start` (or `ask`) before its first call and `answer`
after it has answered. Between them every `hic query`, `hic measure` and `hic compare` started in this work folder is
recorded as the session's call (runlog.session_id reads <work>/sessions/.open); after the answer, calls belong to no
session until the next question. A question left open longer than OPEN_HOURS takes no more calls, and a new `start`
closes it as stopped. Under `hic ask` (HICRUN_SESSION_ID set) these commands do nothing: hic ask records its question
and answer itself.

The record is the one `hic ask` writes (<work>/sessions/<id>/session.json; see hicrun.setup.ask), with agent `<name>
chat` (the agent named by --agent or by its shell's environment, else `chat`) and `turns`: [{question, asked, answered,
answer}], one per question, each answer in answer-<n>.md. answer.md, which hic ui and hic export show, is the answer to
the first question followed by each follow-up and its answer."""
import argparse
import json
import os
import sys
import time

from hicrun import calls, config, runlog, session_folder
from hicrun.setup import ask as asked

OPEN_HOURS = runlog.CHAT_OPEN_HOURS
# the variable an agent's shell has, for the session's agent name (only a label: nothing depends on it)
AGENT_ENV = (('CLAUDECODE', 'claude'), ('CODEX_SANDBOX', 'codex'), ('CODEX_THREAD_ID', 'codex'),
             ('GEMINI_CLI', 'gemini'), ('ANTIGRAVITY_AGENT', 'agy'), ('OPENCODE', 'opencode'))


def _work():
    return config.work().expanduser().resolve()


def _pointer(work):
    return work / 'sessions' / runlog.CHAT_POINTER


def _read(work):
    """(pointer record, session folder, session record) of the last chat session, or (None, None, None)."""
    try:
        pointer = json.loads(_pointer(work).read_text())
        folder = work / 'sessions' / pointer['id']
        return pointer, folder, json.loads((folder / 'session.json').read_text())
    except (OSError, ValueError, KeyError, TypeError):
        return None, None, None


def _point(work, sid, is_open):
    path = _pointer(work)
    tmp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    tmp.write_text(json.dumps({'id': sid, 'open': is_open, 'asked': time.time()}) + '\n')
    os.replace(tmp, path)


def agent_name(given=None):
    if given:
        return given
    return next((name for var, name in AGENT_ENV if os.environ.get(var)), '')


def _compose(folder, record):
    """answer.md: the first answer, then each follow-up with its answer (what hic ui and hic export show)."""
    parts = []
    for n, turn in enumerate(record['turns'], 1):
        text = (folder / turn['answer']).read_text().strip() if (folder / turn['answer']).is_file() else ''
        if n > 1:
            parts.append(f'---\n\n**Follow-up:** {turn["question"]}')
        parts.append(text or '*(no answer recorded)*')
    (folder / 'answer.md').write_text('\n\n'.join(parts).rstrip() + '\n')


def _calls(work, record):
    record['calls'] = asked.session_folders(work, record['id'])


def start(question, agent=None, out=print):
    """Open a new session with `question`; an earlier one still open is closed as stopped."""
    work = _work()
    pointer, folder, record = _read(work)
    if pointer and pointer.get('open') and record and record.get('status') == 'running':
        record.update(status='stopped', ended=asked.now(), error='a new session started before this question was '
                      'answered')
        _calls(work, record)
        asked.write_session(folder, record)
    sid = asked.new_id()
    folder = work / 'sessions' / sid
    folder.mkdir(parents=True)
    name = agent_name(agent)
    record = {'id': sid, 'question': question, 'agent': f'{name} chat' if name else 'chat', 'model': '',
              'started': asked.now(), 'ended': None, 'status': 'running', 'data': [], 'answer': 'answer.md',
              'transcript': '', 'call_attribution': 'session_id', 'calls': [], 'mode': 'chat',
              'turns': [{'question': question, 'asked': asked.now(), 'answered': None, 'answer': 'answer-1.md'}]}
    asked.write_session(folder, record)
    _point(work, sid, True)
    out(f'hic session {sid}: open. Your hic calls from now on are its calls; when you have answered, record the answer: '
        'hic session answer --file <file> (or the text on stdin)')
    return record


def follow_up(question, agent=None, out=print):
    """A new turn of the last chat session (a new session when there is none)."""
    work = _work()
    pointer, folder, record = _read(work)
    if not record or record.get('mode') != 'chat':
        return start(question, agent, out)
    turns = record.setdefault('turns', [])
    turns.append({'question': question, 'asked': asked.now(), 'answered': None, 'answer': f'answer-{len(turns) + 1}.md'})
    record.update(status='running', ended=None)
    record.pop('error', None)
    _compose(folder, record)
    asked.write_session(folder, record)
    _point(work, record['id'], True)
    out(f'hic session {record["id"]}: question {len(turns)} open. When you have answered: hic session answer --file '
        '<file> (or the text on stdin)')
    return record


def answer(text, out=print):
    """Record the answer to the open question and close it."""
    work = _work()
    pointer, folder, record = _read(work)
    if not (pointer and pointer.get('open') and record):
        raise SystemExit('hic session answer: no open question in this work folder: hic session start "<question>" '
                         'first (hic session ask "<question>" for a follow-up)')
    text = text.strip()
    if not text:
        raise SystemExit('hic session answer: the answer is empty (give it as TEXT, --file or on stdin)')
    turn = record['turns'][-1]
    (folder / turn['answer']).write_text(text + '\n')
    turn['answered'] = asked.now()
    _compose(folder, record)
    _calls(work, record)
    record.update(status='done', ended=asked.now())
    asked.write_session(folder, record)
    # the session's report (its figures drawn from the calls' tables) is made here, as hic ask and hic serve make it
    # when their session ends: the session page shows it and hic report --public copies it to send
    record = session_folder.finish(work, record['id'], report=True, out=out)
    _point(work, record['id'], False)
    out(f'hic session {record["id"]}: answer recorded ({calls.session_count(work, record["id"])} in this session). '
        f'See it with its figures: hic ui; a copy to send without paths: hic report {record["id"]} --public; export '
        f'it: hic export {record["id"]} <folder>')
    return record


def show(out=print):
    work = _work()
    pointer, folder, record = _read(work)
    if not record:
        out('hic session: no chat session in this work folder yet')
        return
    state = 'open' if pointer.get('open') and runlog.chat_session(work) else 'closed'
    out(f'hic session {record["id"]} ({state}, {record.get("status")}): {len(record.get("turns") or [])} question(s), '
        f'{calls.session_count(work, record["id"])}; first: "{record.get("question")}"')


def main(argv=None):
    p = argparse.ArgumentParser(prog='hic session', description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd')
    for name, what in (('start', 'the user\'s question, word for word'), ('ask', 'the follow-up question')):
        q = sub.add_parser(name)
        q.add_argument('question', help=what)
        q.add_argument('--agent', help='the agent\'s name for the record (default: read from its shell\'s environment)')
    q = sub.add_parser('answer')
    q.add_argument('text', nargs='?', help='the answer (default: --file, else stdin)')
    q.add_argument('--file', help='a file holding the answer')
    args = p.parse_args(argv)
    if os.environ.get(runlog.SESSION_ENV) and args.cmd:
        print(f'hic session: this run is session {os.environ[runlog.SESSION_ENV]} (hic ask), which records the question '
              'and the answer itself; nothing to do')
        return 0
    if args.cmd == 'start':
        start(args.question, args.agent)
    elif args.cmd == 'ask':
        follow_up(args.question, args.agent)
    elif args.cmd == 'answer':
        if args.text is not None:
            text = args.text
        elif args.file:
            text = open(args.file, encoding='utf-8').read()
        elif not sys.stdin.isatty():
            text = sys.stdin.read()
        else:
            raise SystemExit('hic session answer: give the answer as TEXT, --file <file> or on stdin')
        answer(text)
    else:
        show()
    return 0


if __name__ == '__main__':
    sys.exit(main())
