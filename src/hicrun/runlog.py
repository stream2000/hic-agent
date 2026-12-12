"""The run log: <work>/RUNLOG.md, the index of the calls the agent makes (a measure, a comparison or a query), one line
per call, appended when the call ends:

    <number>. <HH:MM:SS> <kind> <name>[ (label <label>)]: <status>[ (<problems>)] — <the call's RESULT.md>

The status is `ok`, `<k> problem(s)[, <f> open fork(s)][, <s> settled]` or `failed`: every call counts its hard
problems (the gates) and, for a query with open forks (readings the query declares as ways to read one thing, whose
conclusions differ), those apart (a count of 0 forks is not printed), and names its open forks after its problems (`open forks: F1 <by>, F2
<by>`), so a call with no problem but an open fork never reads as `ok`. After `<k> problems` the line names each problem
by kind and object (`validity: regions 4/6 samples; design: units`); one carried from an input is marked `from call
<n>` (the run log line of the call that found it; its result file holds it in full). What the call
found is in its result file (RESULT.md in its folder), which the call also prints whole on stdout when it ends; a call
that raised has no result file and its line gives the error.

A call that took a laboratory default (hicrun.settings) has one indented line under its line per such parameter: its
value, who set it, when, why, and the definition's default.

A call made inside another call writes no line of its own: a measure inside a query (ledger caller = the query), the
equal-depth branch, a conversion or a remade input inside a measure. The outermost call's result covers them.

The run log is written after the call's jobs and its ledger entry: nothing here enters a job key, a result folder's
name or a cached result.

In a plan-only session (config.plan_only()) a call that would have to run a job ends without a result: its line says
`planned, not run` and points to its record in <work>/PLAN-CALLS.jsonl, and the call prints a short page instead of a
result file (planned()).

The run's problems: <work>/PROBLEMS.md, every problem the calls of the run raised, once, in three sections (to handle;
facts of the maps; the library's decisions the calls used), each naming the calls that
raised it and the result file that holds it in full (problem_page.problems_page), then the open forks of the run's calls
(page.forks_section): each fork once per call name, with every call's readings and their conclusions. It is rendered again from
<work>/.problems.json, the structure of each call's problems and decisions, when each of the agent's own calls ends,
under the run log's lock, so calls ended side by side are all in it. `hic problems` prints it."""
import contextlib
import contextvars
import fcntl
import json
import os
import re
import sys
import time
from pathlib import Path

from hicrun import config, ledger, problem_page, problems as gates
from hicrun.choices import is_decision

_ACTIVE = contextvars.ContextVar('hicrun_runlog_active', default=False)
_FRAME = contextvars.ContextVar('hicrun_runlog_frame', default=None)   # the call this code runs in (starting())
# a compared value's name may hold spaces ('O/E site-to-flank mean'): the name runs to the label or the ': ' before the
# status. A line the full pattern missed still counts for the numbering (NUMBER): before, the next call took the last
# matched number + 1 again and again ('41.' on 10 lines)
LINE = re.compile(r'^(\d+)\. (\d\d:\d\d:\d\d) (\S+) (.+?)(?: \(label ([^)]*)\))?(?: \(reused\))?: (.*?)(?: — (.*))?$')
NUMBER = re.compile(r'^(\d+)\. \d\d:\d\d:\d\d ')
STATUS = re.compile(r'^(ok|failed|\d+ problems?(?:, \d+ open forks?)?(?:, \d+ settled)?)(?: \((.*)\))?$')
HEADER = ('# Run log\n\nOne line per call (measure, compare, query), appended when the call ends (time UTC): number, '
          'time, kind, name, status with each problem\'s kind and object (`from call <n>`: carried from the input made '
          'by that call; for a query, its open forks: readings it declares as ways to read one thing, whose conclusions '
          'differ), and '
          'the call\'s result file. Read that file whole; the call also printed it.\n\n')


ASSETS_SAID = ' (at the first call; a result file names its set only when it is another)'


def _header():
    """The run log's head: what it holds, and the asset set of the first call (a result made with another names its
    own, page.page)."""
    return HEADER + f'{config.assets_text()}{ASSETS_SAID}\n\n'


def head_assets(work=None):
    """The asset set the run log's head names ('Assets: ...'), or None when there is no run log yet."""
    try:
        with path(work).open() as handle:
            for line in handle:
                if line.startswith('Assets: '):
                    return line.rstrip('\n').split(' (at the first call;')[0]
                if LINE.match(line):
                    return None
    except OSError:
        return None
    return None


def path(work=None):
    return Path(work or config.work()) / 'RUNLOG.md'


@contextlib.contextmanager
def call(kind=None, name=None, label=None):
    """Yields True for the agent's own outermost call (it writes the line and prints its result), False for a call
    made inside another call or inside a query. The agent's own call of a kind (measure, compare, query) also keeps
    its record in <work>/.calls/ while it runs (Running: `hic wait` reads it)."""
    top = not _ACTIVE.get() and ledger.caller() == 'direct'
    outer = _FRAME.get()
    depth = (outer or {}).get('depth', 0) + 1
    # a step of a query: a call made by the query's own code (one level under the query's call)
    frame = {'top': top, 'depth': depth, 'said': False,
             'step': not top and depth == 2 and bool((outer or {}).get('top')) and ledger.caller() != 'direct',
             'running': Running(kind, name, label) if top and kind else (outer or {}).get('running')}
    frame['root'] = (outer or {}).get('root') or frame
    with config.assets_fixed():          # the asset set's digest once per call
        if top:
            _start(path())                    # the file is there from the first call on, before any line
        token = _ACTIVE.set(True)
        ftoken = _FRAME.set(frame)
        try:
            yield top
        finally:
            _FRAME.reset(ftoken)
            _ACTIVE.reset(token)
            if top and frame['running']:
                frame['running'].close()


SESSION_ENV = 'HICRUN_SESSION_ID'
CALLS = '.calls'
CALL_ENV = 'HICRUN_CALL_ID'     # the id of the call this process was started for (hicrun.detach)


CHAT_POINTER = '.open'      # <work>/sessions/.open: the last session of `hic session` (hicrun.setup.session)
CHAT_OPEN_HOURS = 12


def chat_session(work=None):
    """The id of the session whose question `hic session start` or `ask` opened in this work folder and no answer has
    closed yet, asked less than CHAT_OPEN_HOURS ago; else None."""
    try:
        pointer = json.loads((Path(work or config.work()) / 'sessions' / CHAT_POINTER).read_text())
        fresh = time.time() - float(pointer['asked']) < CHAT_OPEN_HOURS * 3600
        return str(pointer['id']) if pointer.get('open') and fresh else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def process_start(pid):
    """The start time of process `pid` (field 22 of /proc/<pid>/stat, in clock ticks since boot), or None where /proc
    has none: kept in a call record beside the pid, so a pid the system gave to another process later is not taken for
    the call's."""
    try:
        text = Path(f'/proc/{int(pid)}/stat').read_text()
        return int(text.rsplit(')', 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def pid_namespace():
    """This process's pid namespace (`/proc/self/ns/pid`), or None: a reader in another one (Codex's sandbox has its
    own) cannot see the call's process, so it does not judge it gone."""
    try:
        return os.readlink('/proc/self/ns/pid')
    except OSError:
        return None


def alive(pid, start=None):
    """Whether process `pid` runs: it exists, is not a zombie (a process that ended and was not yet reaped), and, when
    `start` is given and /proc says it, started at that time."""
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except (TypeError, ValueError):
        return False
    try:
        state = Path(f'/proc/{int(pid)}/stat').read_text().rsplit(')', 1)[1].split()[0]
    except (OSError, IndexError):
        return True
    if state in ('Z', 'X'):
        return False
    now = process_start(pid)
    return start is None or now is None or now == start


def session_id(work=None):
    """The session a call started now belongs to: the one of its process (HICRUN_SESSION_ID: hic ask, hic serve),
    else the open question of a chat (hic session), else None."""
    return os.environ.get(SESSION_ENV) or chat_session(work)


def identify(entry):
    """Link the outer call's ledger entry to its run log row, even when another call shares its result folder."""
    frame = _FRAME.get()
    record = (frame or {}).get('running')
    if record and frame['top']:
        entry['session_id'] = record.record['session_id']
        record.ledger_id = entry['id']


def calls_dir(work=None):
    """<work>/.calls/: the call records, and the output files of a call that runs in a process of its own."""
    return Path(work or config.work()) / CALLS


def call_record(call_id, pid, kind, name, label, argv):
    """A call's record as it starts (Running keeps it; hicrun.detach writes it for a worker that has not yet)."""
    from datetime import datetime
    return {'session_id': session_id(), 'id': call_id, 'pid': pid, 'pid_start': process_start(pid),
            'pid_ns': pid_namespace(), 'host': os.uname().nodename, 'kind': kind, 'name': name, 'label': label,
            'argv': list(argv), 'started': datetime.now().astimezone().isoformat(timespec='seconds'),
            'state': 'running', 'step': '', 'jobs_total': 0, 'jobs_done': 0}


class Running:
    """The record of the agent's own call while it runs, <work>/.calls/<id>.json (the id HICRUN_CALL_ID gives, when the
    command line started this process for the call: hicrun.detach): id, pid, host, kind, name, label,
    pid_start (runlog.process_start), started (ISO 8601 with offset), state (running, then ended or stopped), step (the last step line), jobs_total and
    jobs_done (every job handed to run.run_many so far, reused ones included), and when it ends number, status and
    result (its run log line). Written whole at each change (a reader never sees half of it); nothing here enters a
    job or a result. `hic wait` reads it (hicrun.calls)."""

    def __init__(self, kind, name, label):
        import threading
        self.lock = threading.Lock()
        # the id the command that started this process gave it (hicrun.detach), taken once: a process this call
        # starts makes calls of its own
        given = os.environ.pop(CALL_ENV, '')
        self.file = calls_dir() / f'{given or ledger.new_id()[:6]}.json'
        self.ledger_id = None
        self.record = call_record(self.file.stem, os.getpid(), kind, name, label, sys.argv[1:])
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self._save()

    def _save(self):
        _replace(self.file, json.dumps(self.record, default=str) + '\n')

    def update(self, **fields):
        with self.lock:
            for key, value in fields.items():
                self.record[key] = self.record.get(key, 0) + value if key.startswith('jobs_') else value
            self._save()

    def close(self):
        """At the end of the call: a call that wrote no run log line (stopped by a signal) is `stopped`."""
        if self.record['state'] == 'running':
            self.update(state='stopped')


def once(key):
    """True the first time `key` is asked for in the outermost call this code runs in (a hint its step lines would
    otherwise repeat), False after; True outside a call."""
    root = (_FRAME.get() or {}).get('root')
    if root is None:
        return True
    said = root.setdefault('once', set())
    if key in said:
        return False
    said.add(key)
    return True


def top_level():
    """True for the caller's own request, outside the steps of a query or a measure."""
    return bool((_FRAME.get() or {}).get('top'))


def running():
    """The record (Running) of the agent's call this code runs in, or None."""
    return (_FRAME.get() or {}).get('running')


def starting(kind, name, text, label=None, out=None):
    """One line on stderr when the agent's own call, or a step of its query, starts work that takes time: what runs
    and how long it is expected to take (text(): None says nothing). Once per call; a call inside another call (a
    remade input, an equal-depth branch, a step's own inputs) says nothing. The run log gets its line only when the
    call ends, so without this line an agent waiting on a call learns nothing until then: in 35 runs of 12-06 agents
    probed job folders 28 times a run, processes 12 times and the cost and core count 11 times while they waited."""
    frame = _FRAME.get()
    if not frame or frame['said'] or not (frame['top'] or frame['step']):
        return None
    said = text()
    if not said:
        return None
    frame['said'] = True
    who = f'{kind} {name}' + (f' (label {label})' if label else '')
    if frame['step']:
        who = f'  step {who} of query {ledger.caller().get("query")}'
    record = frame.get('running')
    call_id = f' (call {record.record["id"]}; `hic wait` waits for it)' if record and frame['top'] else ''
    line = f'hic: {who} started {time.strftime("%H:%M:%S", time.gmtime())} UTC{call_id}: {said}'
    if record and not frame['top']:
        record.update(step=f'{kind} {name}' + (f' (label {label})' if label else '') + f' since {time.strftime("%H:%M:%S")}')
    print(line, file=out or sys.stderr, flush=True)
    return line


def _start(p):
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            # the size now, under the lock: the position of the open is from before it, and a call started beside this
            # one may have written the header in between (two headers)
            if handle.seek(0, 2) == 0:
                handle.write(_header())
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def entries(work=None):
    """[{number, time, kind, name, label, status, problems, result}] of the lines in the run log, in order: status is
    `ok`, `failed` or `<k> problem(s)`, problems the text after it (kind: object; ...), '' on a line without it."""
    p = path(work)
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        m = LINE.match(line)
        if m:
            number, when, kind, name, label, status, where = m.groups()
            st = STATUS.match(status)
            out.append({'number': int(number), 'time': when, 'kind': kind, 'name': name, 'label': label,
                        'status': st.group(1) if st else status, 'problems': (st.group(2) or '') if st else '',
                        'result': where})
    return out


def write(kind, name, status, where, work=None, label=None, problems=None, choices=None, forks=None, readings=None,
          strata=None, sources=()):
    """Append one line (`where`: the call's RESULT.md, or the error of a call that raised; `problems`: the call's
    problems, named after the status; `choices`: the call's choices, whose decisions go to PROBLEMS.md); returns its
    number. `forks` and `readings`: a query's records (hicrun.page), whose open forks are named after the problems,
    each with its readings' labels and conclusions in .problems.json. Under the same lock
    the call's problems, open forks and decisions are added to <work>/.problems.json and PROBLEMS.md is written
    again."""
    from hicrun import page
    raised = list(problems or [])
    named = [x for x in (problem_page.runlog_problems(problems) if problems else '', page.runlog_forks(forks or [])) if x]
    if named:
        status = f'{status} ({"; ".join(named)})'
    p = path(work)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a+') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            handle.seek(0)
            lines = handle.read().splitlines()
            numbers = [int(m.group(1)) for m in map(NUMBER.match, lines) if m]
            reused = (str(where).endswith('/RESULT.md') and not status.startswith('failed')
                      and any(m and m.group(7) == str(where) and not m.group(6).startswith('failed')
                              for m in map(LINE.match, lines)))
            number = max(numbers, default=0) + 1
            if handle.tell() == 0:
                handle.write(_header())
            handle.write(f'{number}. {time.strftime("%H:%M:%S", time.gmtime())} {kind} {name}'
                         + (f' (label {label})' if label else '') + (' (reused)' if reused else '') + f': {status} — {where}\n'
                         + ''.join(f'   {c["text"]}\n' for c in choices or [] if c.get('how') == 'lab'))
            handle.flush()
            record = running()
            if record and record.record['state'] == 'running':
                record.update(state='ended', number=number, status=status, result=str(where))
            _record(p.parent, {'call': number, 'kind': kind, 'name': name, 'label': label, 'status': status.split(' (')[0],
                               **({'session_id': record.record['session_id'], 'ledger_id': record.ledger_id}
                                  if record else {}),
                               'result': str(where), 'problems': [_stored(x) for x in raised],
                               **({'strata': strata} if strata else {}),
                               **({'sources': sources} if sources else {}),
                               'forks': page.stored_forks(forks or [], readings or []),
                               'decisions': [_decision(c, name) for c in choices or [] if is_decision(c)]})
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    return number


PROBLEMS_STORE = '.problems.json'
PROBLEMS_PAGE = 'PROBLEMS.md'


def problems_path(work=None):
    return Path(work or config.work()) / PROBLEMS_PAGE


def _stored(p):
    """A problem as .problems.json keeps it: its fields, and whether the call only pointed to it (carried from an input
    whose result holds it in full, gates.pointer)."""
    keep = ('kind', 'object', 'measure', 'n', 'of', 'unit', 'items', 'text', 'means', 'action', 'from', 'via')
    return {**{k: p.get(k) for k in keep if k in p}, 'carried': gates.pointer(p)}


def _decision(c, name):
    return {'param': c.get('param'), 'value': c.get('value'), 'how': c.get('how'), 'text': c.get('text'),
            'decision': c.get('decision') or '', 'of': c.get('of') or name}


def _replace(target, text):
    """Write a file whole through a temporary file beside it, so a reader never sees half of it."""
    tmp = target.with_name(f'.{target.name}.{os.getpid()}.tmp')
    tmp.write_text(text)
    os.replace(tmp, target)


def calls_of(work=None):
    """The calls .problems.json holds, in run log order: {call, kind, name, label, status, result, problems,
    decisions}."""
    store = Path(work or config.work()) / PROBLEMS_STORE
    return json.loads(store.read_text())['calls'] if store.exists() else []


def _record(work, call):
    """Add one call to .problems.json and render PROBLEMS.md from every call in it (the caller holds the run log's
    lock)."""
    calls = calls_of(work) + [call]
    _replace(work / PROBLEMS_STORE, json.dumps({'calls': calls}, default=str, indent=1) + '\n')
    _replace(work / PROBLEMS_PAGE, problem_page.problems_page(calls))


def problems_text(work=None, session=None):
    """PROBLEMS.md, or a line saying that no call of this work folder has ended yet. With `session`: the same page made
    from that session's calls only (a shared server holds every user's calls in one work folder)."""
    p = problems_path(work)
    if session:
        mine = [c for c in calls_of(work) if c.get('session_id') == session]
        if not mine:
            return f'No call of session {session} has ended yet.\n'
        return problem_page.problems_page(mine).replace('# Problems of this run', f'# Problems of session {session}', 1)
    return p.read_text() if p.exists() else f'No call has ended in {p.parent} yet: {p.name} is written when one does.\n'


def failed(kind, name, exc, work=None, label=None):
    """The line of a call that raised: the error, so a call run in the background still ends with a line."""
    text = ' '.join(str(exc).split())
    return write(kind, name, 'failed', f'{type(exc).__name__}: {text[:600]}', work, label=label)


def show(text, out=None):
    """Print a call's result file whole (stdout), when the agent's own call ends."""
    print(text.rstrip('\n'), file=out or sys.stdout, flush=True)


PLAN_CALLS = 'PLAN-CALLS.jsonl'
PLAN_FILE = 'PLAN.md'


def planned(kind, name, stop, call, label=None, work=None, out=None):
    """The agent's own call in a plan-only session, stopped where a job would have to run (stop: run.PlanOnly): one
    JSON line in <work>/PLAN-CALLS.jsonl (the run log number, kind, name, label, the call as given, and each job that
    would run: measure, label, key, folder, parameters with defaults, inputs), its run log line, and the page printed
    in place of a result. Returns the run log number."""
    work = Path(work or config.work())
    calls = work / PLAN_CALLS
    work.mkdir(parents=True, exist_ok=True)
    with calls.open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            line = sum(1 for _ in calls.open()) + 1
            number = write(kind, name, 'planned, not run', f'{calls} line {line}', work, label=label)
            record = {'number': number, 'time': time.strftime('%H:%M:%S', time.gmtime()), 'kind': kind, 'name': name,
                      'label': label, 'call': call, 'jobs': stop.jobs}
            handle.write(json.dumps(record, default=str) + '\n')
            handle.flush()
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    counts = {}
    for job in stop.jobs:
        counts[job['measure']] = counts.get(job['measure'], 0) + 1
    jobs = ', '.join(f'{m} {n}' for m, n in counts.items())
    show('\n'.join([
        f'# {kind} {name}' + (f' (label {label})' if label else '') + ': planned, not run',
        'This session is plan-only, set when it was started (plan_only in the hicrun configuration); it cannot be '
        'turned off from inside the session. Calls are checked and recorded, and no job runs.',
        f'This call was checked, its parameters resolved and its jobs keyed; {len(stop.jobs)} job(s) would run '
        f'({jobs}), so the call has no result.',
        f'Recorded: run log line {number}; line {line} of {calls} (the call as given, each job\'s parameters with '
        'their defaults, and its key).',
        '',
        'The task of this session is the plan, not the answer: no result is wanted from it, and none computed here '
        'would be used. Now:',
        '1. Make the other calls of your plan that do not need a result of an earlier call; each is recorded the same '
        'way.',
        '2. Do not run the analysis by other means (your own code, the tools in the images).',
        f'3. Write {work / PLAN_FILE}. For each part of the question: the call that answers it (the exact command or '
        'code), or the code you would write yourself and why; the decisions you set, and why, as in a full answer; '
        'the calls that need an earlier result, and what each reads from it.',
        f'4. End. Your final message: that the plan is in {work / PLAN_FILE}, and one line per part of the question.',
    ]), out)
    return number


# problems whose text does not change from call to call in a run (no biological unit registered for these
# libraries): written in full by the first call that raises one, then carried from that call's result file
ONCE_A_RUN = {('design', 'units')}


def once_a_run(problems, here):
    """`problems` with each ONCE_A_RUN problem that an earlier call of this run (not one whose result is `here`, the
    file this call writes) wrote in full, word for word, carried from that call (gates.carried: one line pointing to its
    result file, as a problem of an input)."""
    if not any((p['kind'], p['object']) in ONCE_A_RUN for p in problems):
        return problems
    said = lambda p: (p['kind'], p['object'], p.get('measure') or '', p.get('text'), p.get('means'), p.get('action'))
    earlier = {}
    for c in calls_of():
        if c['result'] != str(here):
            for q in c.get('problems') or []:
                if not q.get('carried'):
                    earlier.setdefault(said(q), c)
    out = []
    for p in problems:
        c = earlier.get(said(p)) if (p['kind'], p['object']) in ONCE_A_RUN and not p.get('from') else None
        out += gates.carried([p], 'an earlier call', c['result'], c['call']) if c else [p]
    return out
