"""The run log: <work>/RUNLOG.md, the index of the calls the agent makes (a measure, a comparison or a query), one line
per call, appended when the call ends:

    <number>. <HH:MM:SS> <kind> <name>[ (label <label>)]: <status>[ (<problems>)] — <the call's RESULT.md>

The status is `ok`, `<k> problem(s)` or `failed`. After `<k> problems` the line names each problem by kind and object
(`depends on choice: regions 4/6 samples; design: units`), one carried from an input marked `from call <n>` (the run
log line of the call that found it; its result file holds it in full), cut with `+N more` when long. What the call
found is in its result file (RESULT.md in its folder), which the call also prints whole on stdout when it ends; a call
that raised has no result file and its line gives the error.

A call made inside another call writes no line of its own: a measure inside a query (ledger caller = the query), the
equal-depth branch, a conversion or a remade input inside a measure. The outermost call's result covers them.

The run log is written after the call's jobs and its ledger entry: nothing here enters a job key, a result folder's
name or a cached result."""
import contextlib
import contextvars
import fcntl
import re
import sys
import time
from pathlib import Path

from hicrun import config, ledger, result

_ACTIVE = contextvars.ContextVar('hicrun_runlog_active', default=False)
LINE = re.compile(r'^(\d+)\. (\d\d:\d\d:\d\d) (\S+) (\S+)(?: \(label ([^)]*)\))?: (.*?)(?: — (.*))?$')
STATUS = re.compile(r'^(ok|failed|\d+ problems?)(?: \((.*)\))?$')
HEADER = ('# Run log\n\nOne line per call (measure, compare, query), appended when the call ends (time UTC): number, '
          'time, kind, name, status with each problem\'s kind and object (`from call <n>`: carried from the input made '
          'by that call), and the call\'s result file. Read that file whole; the call also printed it.\n\n')


def path(work=None):
    return Path(work or config.work()) / 'RUNLOG.md'


@contextlib.contextmanager
def call():
    """Yields True for the agent's own outermost call (it writes the line and prints its result), False for a call
    made inside another call or inside a query."""
    top = not _ACTIVE.get() and ledger.caller() == 'direct'
    if top:
        _start(path())                    # the file is there from the first call on, before any line
    token = _ACTIVE.set(True)
    try:
        yield top
    finally:
        _ACTIVE.reset(token)


def _start(p):
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            if handle.tell() == 0:
                handle.write(HEADER)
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


def write(kind, name, status, where, work=None, label=None, problems=None):
    """Append one line (`where`: the call's RESULT.md, or the error of a call that raised; `problems`: the call's
    problems, named after the status); returns its number."""
    if problems:
        status = f'{status} ({result.runlog_problems(problems)})'
    p = path(work)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a+') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            handle.seek(0)
            numbers = [int(m.group(1)) for m in map(LINE.match, handle.read().splitlines()) if m]
            number = (numbers[-1] if numbers else 0) + 1
            if handle.tell() == 0:
                handle.write(HEADER)
            handle.write(f'{number}. {time.strftime("%H:%M:%S", time.gmtime())} {kind} {name}'
                         + (f' (label {label})' if label else '') + f': {status} — {where}\n')
            handle.flush()
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    return number


def failed(kind, name, exc, work=None, label=None):
    """The line of a call that raised: the error, so a call run in the background still ends with a line."""
    text = ' '.join(str(exc).split())
    return write(kind, name, 'failed', f'{type(exc).__name__}: {text[:600]}', work, label=label)


def show(text, out=None):
    """Print a call's result file whole (stdout), when the agent's own call ends."""
    print(text.rstrip('\n'), file=out or sys.stdout, flush=True)
