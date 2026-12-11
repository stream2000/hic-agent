"""`hic session`: record a conversation in an agent's own chat (Claude Code, Codex, any agent with a shell) as a session
of the work folder, as `hic ask` records its headless run, so `hic ui`, `hic history`, `hic methods` and `hic export`
show the question, every call and the answer.

  hic session start "<question>"      the user's question, word for word: opens a session; the calls after it are its own
  hic session ask "<question>"        a follow-up in the same conversation: a new turn of that session
  hic session answer [TEXT | --file F]   the answer to the open turn, as the person will read it (stdin when neither
                                      is given); --help says how to write it; refused when it cites a call or a file
                                      that is not there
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
import re
import os
import sys
import time

from pathlib import Path
from urllib.parse import unquote

from hicrun import calls, config, runlog, session_folder
from hicrun.setup import ask as asked

OPEN_HOURS = runlog.CHAT_OPEN_HOURS
# What `hic session answer --help` says: how to write the answer a person reads on the session's page and in the
# report they send on (ui.reading lays it out and joins it to the records). The agent reads it when it is about to
# record an answer, not before: `start` and `ask` point to it, and the `hic ask` prompt does.
WRITING = """Writing the answer (what `hic session answer` records)

Your answer is what a person reads on the session's page and sends on to their PI. The page shows it as you write it,
in your order; hic adds only a marker for each call you cite, a number for each figure, and one line per call (what it
read and how, its problems) below. Write it as you would brief a colleague in the lab, in Markdown:

# A title of a few words                       (first answer only)
## The question, in a few words
The conclusion in one to three plain sentences: what the data say, how strong, and the limit that matters most. No call
numbers, parameter names or abbreviations here: it is the summary a reader stops at.

![What the figure shows, in one sentence (call 9).](path/to/figure.png)
The figure the conclusion rests on: the library's (its path is on the call's RESULT.md) or your own, drawn from a call's
table. Add a small table of the numbers when the figure does not show them.

### What was done
Two to four sentences. Name each analysis by what it measures ("loop strength at the control loops"), and say on which
maps, chromosomes and resolution.

### What it depends on
A short list: the choices that would change the result (a resolution, a loop set, a depth), the limits of the data
(units per condition, a batch), and what was not tested or not run. Say what would settle each when you know.
When a result rests on data other than the person's maps (a paper's supplementary table, a downloaded annotation),
say so here, with the source, and say what it replaced.

Cite the call each number comes from: "(call 9)", "(calls 12-16)". On the page each becomes a link to that call's
line, which says what it computed on. Cite a file by its path: it becomes a link, and an image is shown (with its
number among the session's figures).
Write numbers as the result files give them (12,636, not 12,600 or 1.26e+04); "about half" goes beside 0.50x, not
instead of it. Every number you cite is in your text or a table, not only inside a figure. Write the conclusion from
the table you show: the reader checks one against the other.
Leave out what the calls' lines already show: every parameter, the library's defaults, failed calls and their retries.
A request for methods gets a "## Methods" section. A request for a page to send needs no page of your own: the
report is that page (hic report <session> --public).
When the user stopped a question before you answered, answer its replacement and say nothing of the stopped one.

In a headless run (it runs to the end and nobody reads until then), put the analysis process first: after the
conclusion write "### How the analysis went", the steps in order, each one what you did, why this choice and what it
gave, citing its calls; then "### What it depends on", with each assumption you made where nobody could answer. Cite
figures, but do not draw figures only to show the result.

hic checks that each call and file you cite exists. It does not check your numbers: you do."""
POINTER = 'record it as the person will read it: hic session answer --help says how'
LINK = re.compile(r'!?\[[^\]\n]*\]\(([^)\s]+)\)')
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
    out(f'hic session {sid}: open. Your hic calls from now on are its calls. When you have answered, {POINTER} '
        '(then hic session answer --file <file>, or the text on stdin)')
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
    out(f'hic session {record["id"]}: question {len(turns)} open. When you have answered, {POINTER} (then hic session '
        'answer --file <file>)')
    return record


def missing(text, work, folder, here=None):
    """What the answer cites that is not there: [call numbers not in the run log], [file paths that do not exist].
    A file is looked for as given, then from the current folder, the session folder, the work folder and the project
    folder (the work folder's parent). Nothing else is checked: the numbers are the agent's to check."""
    from hicrun.ui.reading import cited
    known = {e['number'] for e in runlog.entries(work)}
    calls_ = [n for n in cited(text) if n not in known]
    roots = [Path(here or Path.cwd()), folder, work, work.parent]
    files = []
    for target in dict.fromkeys(LINK.findall(text)):
        if re.match(r'[a-z][a-z0-9+.-]*:|#', target, re.I):         # a web address or a place on the page
            continue
        raw = Path(unquote(target.split('#')[0]))
        if not any((root / raw if not raw.is_absolute() else raw).exists() for root in roots):
            files.append(target)
    return calls_, files


def answer(text, out=print):
    """Record the answer to the open question and close it, after checking that what it cites is there."""
    work = _work()
    pointer, folder, record = _read(work)
    if not (pointer and pointer.get('open') and record):
        raise SystemExit('hic session answer: no open question in this work folder: hic session start "<question>" '
                         'first (hic session ask "<question>" for a follow-up)')
    text = text.strip()
    if not text:
        raise SystemExit('hic session answer: the answer is empty (give it as TEXT, --file or on stdin)')
    calls_, files = missing(text, work, folder)
    if calls_ or files:
        raise SystemExit('hic session answer: nothing recorded; the answer cites '
                         + '; '.join(filter(None, [f'call{"s" if len(calls_) > 1 else ""} {", ".join(map(str, calls_))} '
                                                   'that the run log does not have' if calls_ else '',
                                                   'files that are not there: ' + ', '.join(files) if files else '']))
                         + '. Correct them and record it again.')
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
    q = sub.add_parser('answer', description=WRITING, formatter_class=argparse.RawDescriptionHelpFormatter)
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
