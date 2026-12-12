"""The calls of a work folder, for coming back to them: the ones running (`hic wait`), the ones done (`hic history`,
the last line of a bare `hic`) and the ledger as a table (`hic ledger`).

  hic wait [<call id>|<run log number>] [--max 9m] [--every 1m]
      wait for a call started elsewhere (in the background, another shell, a shell that was closed: the call runs in
      a process of its own, hicrun.detach): a line when its step or its jobs done change (looked at every minute; the
      time since it started, its jobs done of those handed out so far), then its run log line and the RESULT.md to read.
      It stops after --max (default 9 minutes, under a coding agent's longest shell call) and says to run it again.
      Without an id: calls running in this session, or standalone calls when outside a session.
  hic history [-n 20]   one line per `hic ask` session and per call made outside one, oldest first, in local time; a
                        session counts its calls (with a result, failed, stopped without a result) and names each call
                        that was killed or stopped under it
  hic ledger [kind] [--json]

Everything is read from what the calls already write: <work>/.calls/<id>.json (runlog.Running), RUNLOG.md, the
sessions' session.json and ledger.jsonl. Nothing here writes."""
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from hicrun import config, runlog

WAIT_MAX = 9 * 60          # under the 10-minute ceiling of Claude Code's and Codex's shell calls
WAIT_EVERY = 60


def seconds(text):
    """'9m', '90s', '1h', '1.5m' or a number of seconds."""
    m = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*([smh]?)\s*', str(text))
    if not m:
        raise ValueError(f'not a duration: {text!r} (e.g. 9m, 90s, 1h)')
    return float(m.group(1)) * {'': 1, 's': 1, 'm': 60, 'h': 3600}[m.group(2)]


def _span(s):
    s = int(s)
    return f'{s // 3600}h{s // 60 % 60:02d}m' if s >= 3600 else f'{s // 60}m{s % 60:02d}s'


def record(call_id, work=None):
    """The record of call `call_id`, or None."""
    try:
        return json.loads((runlog.calls_dir(work) / f'{call_id}.json').read_text())
    except (OSError, ValueError):
        return None


def records(work=None):
    """Every call record in <work>/.calls/, oldest first."""
    folder = runlog.calls_dir(work)
    out = []
    for p in sorted(folder.glob('*.json')):
        try:
            out.append(json.loads(p.read_text()))
        except (OSError, ValueError):
            continue
    return sorted(out, key=lambda r: r.get('started', ''))


def _alive(rec):
    """False when the call's process is gone on this host (it was killed before it could write its line)."""
    if rec.get('host') != os.uname().nodename or rec.get('pid') is None:
        return True
    if rec.get('pid_ns') and rec['pid_ns'] != runlog.pid_namespace():
        return True             # started in another pid namespace (outside Codex's sandbox, read inside it): not seen
    return runlog.alive(rec['pid'], rec.get('pid_start'))


def state(rec):
    return 'gone' if rec.get('state') == 'running' and not _alive(rec) else rec.get('state')


def _who(rec):
    return f'{rec.get("kind")} {rec.get("name")}' + (f' (label {rec["label"]})' if rec.get('label') else '')


def _elapsed(rec):
    try:
        return time.time() - datetime.fromisoformat(rec['started']).timestamp()
    except (KeyError, ValueError):
        return 0


def heartbeat(rec):
    """One line on a running call: what, since when, its step, its jobs."""
    jobs = (f'; jobs done {rec.get("jobs_done", 0)}/{rec["jobs_total"]} so far (a later step adds its own)'
            if rec.get('jobs_total') else '; no job started yet')
    step = f'; step {rec["step"]}' if rec.get('step') else ''
    return f'hic wait: [{rec["id"]}] {_who(rec)} running {_span(_elapsed(rec))}{step}{jobs}'


def still(rec):
    """The short line of a minute in which nothing moved (one long job): the time so far and what it waits on."""
    on = str(rec.get('step') or '').split(' started ')[0] or _who(rec)
    return f'hic wait: [{rec["id"]}] still running, {_span(_elapsed(rec))}; waiting on {on[:100]}'


def _progress(rec):
    return rec.get('step'), rec.get('jobs_done'), rec.get('jobs_total')


def end_line(rec):
    now = state(rec)
    if now == 'ended':
        return (f'hic wait: [{rec["id"]}] {_who(rec)}: {rec.get("status")} (run log line {rec.get("number")}) — '
                f'{rec.get("result")}')
    if now == 'gone':
        log = runlog.calls_dir() / f'{rec["id"]}.err'
        return (f'hic wait: [{rec["id"]}] {_who(rec)}: its process ({rec.get("pid")}) ended without a result (killed '
                'or out of memory?); its finished jobs are kept and a rerun of the same call reuses them'
                + (f'; what it printed: {log}' if log.is_file() else ''))
    return f'hic wait: [{rec["id"]}] {_who(rec)}: stopped before it ended; a rerun of the same call reuses its jobs'


def call_of(key, work=None):
    """The record of the call that `key` names: its folder or a file in it (RESULT.md, values.tsv), its run log number
    or its id (or the start of it); None when no record names it (a table of your own, a call made in Python)."""
    key = str(key)
    recs = [r for r in records(work) if r.get('state') == 'ended']
    path = Path(key).expanduser()
    if path.exists():
        folder = (path if path.is_dir() else path.parent).resolve()
        found = [r for r in recs if r.get('result') and Path(str(r['result'])).parent.resolve() == folder]
    elif key.isdigit():
        found = [r for r in recs if str(r.get('number')) == key]
    else:
        found = [r for r in recs if len(key) >= 4 and r['id'].startswith(key)]
        if len({r['id'] for r in found}) > 1:
            raise ValueError(f'{key!r} names {len(found)} calls ({", ".join(r["id"] for r in found)}): give more of the '
                             'call id')
    return found[-1] if found else None


def _own_records(work):
    session = runlog.session_id(work)
    return [r for r in records(work) if r.get('session_id') == session]


def _find(key, work):
    """The call records `hic wait` waits for: those running now (no key), one by id (or its start), or the record
    of a run log number. Returns (records, line): line is a run log line for a number with no record."""
    if key is None:
        return [r for r in _own_records(work) if state(r) == 'running'], None
    recs = records(work)
    found = [r for r in recs if r['id'].startswith(key)]
    if found:
        return found[-1:], None
    if key.isdigit():
        found = [r for r in recs if str(r.get('number')) == key]
        if found:
            return found[-1:], None
        line = next((e for e in runlog.entries(work) if e['number'] == int(key)), None)
        if line:
            return [], line
    raise ValueError(f'no call {key!r} in {Path(work or config.work())}: `hic wait` alone waits for the calls running '
                     'now; `hic history` lists the calls')


def wait(key=None, most=WAIT_MAX, every=WAIT_EVERY, work=None, out=None, sleep=time.sleep, clock=time.monotonic):
    """Wait for the call(s), printing heartbeat() when a call moves on (its step or job counts) and still() for a minute
    in which nothing moved (so a single long job is not silence), and end_line() when each ends, said again as the
    last lines when another line came after it (several calls, or the wait's own end); returns 0 when
    all ended with a result, 1 when one failed or stopped, 3 when one still runs after `most` seconds. `key` is one
    call (id or run log number), several (a list: each is waited for), or None (the calls running now)."""
    out = out or (lambda line: print(line, flush=True))
    keys = list(key) if isinstance(key, (list, tuple)) else [] if key is None else [key]
    if len(keys) > 1:
        recs, line = [], None
        for one in keys:
            found, said = _find(one, work)
            if said:
                out(f'hic wait: run log line {said["number"]}, {said["kind"]} {said["name"]}: {said["status"]} — '
                    f'{said["result"]}')
            recs += [r for r in found if r['id'] not in {x['id'] for x in recs}]
        if not recs:
            return 0
    else:
        recs, line = _find(keys[0] if keys else None, work)
    if line:
        out(f'hic wait: run log line {line["number"]}, {line["kind"]} {line["name"]}: {line["status"]} — '
            f'{line["result"]}')
        return 1 if line['status'] == 'failed' else 0
    if not recs:
        last = _own_records(work)
        out('hic wait: no call is running in ' + str(Path(work or config.work())) +
            (f'; the last one: {end_line(last[-1])[len("hic wait: "):]}' if last else ''))
        return 0
    ids = [r['id'] for r in recs]
    t0, said, code = clock(), clock(), 0
    last = {}                  # what each call's last heartbeat said: a line is printed again only when it changed
    ended, later = [], [0]     # the end lines said, and the lines said since the last of them

    def finish():
        """Each ended call's end line again as the last output, when another line came after it: a `tail` of the
        output gives every call's status and page."""
        if len(ended) > 1 or (ended and later[0]):
            for text in ended:
                out(text)

    def say(text):
        out(text)
        later[0] += 1
    if all(state(r) == 'running' for r in recs):
        for r in recs:
            out(heartbeat(r))
            last[r['id']] = _progress(r)
    while ids:
        for i in list(ids):
            rec = record(i, work)
            if rec is None:
                continue
            if state(rec) != 'running':
                ids.remove(i)
                ended.append(end_line(rec))
                out(ended[-1])
                later[0] = 0
                if rec.get('state') == 'ended' and rec.get('status') != 'failed':
                    if str(rec.get('result', '')).endswith('.md'):
                        out(f'Read it whole: {rec["result"]}')
                else:
                    code = 1
        if not ids:
            break
        if clock() - t0 >= most:
            say(f'hic wait: still running after {_span(clock() - t0)} of waiting; run `hic wait {" ".join(ids)}` '
                'again (the calls go on without it)')
            finish()
            return 3
        if clock() - said >= every:
            said = clock()
            for i in ids:
                rec = record(i, work)
                if rec is None:
                    continue
                say(heartbeat(rec) if _progress(rec) != last.get(i) else still(rec))   # a line every minute
                last[i] = _progress(rec)
        sleep(min(5, every))
    finish()
    return code


# ---- coming back: sessions and calls, one line each ----------------------------------------------------------------

def _local(moment):
    return moment.astimezone().strftime('%Y-%m-%d %H:%M') if moment else '????-??-?? ??:??'


def _short(text, n=70):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= n else text[:n - 1] + '…'


def lost(work=None):
    """The call records of calls that ended without a run log line: killed (their process gone) or stopped by a
    signal; oldest first."""
    return [r for r in records(work) if state(r) in ('gone', 'stopped')]


def lost_text(rec, work=None):
    """What happened to a call that ended without a result, and that a rerun reuses its finished jobs."""
    try:
        heard = os.path.getmtime(runlog.calls_dir(work) / f'{rec["id"]}.json')
        after = f' after {_span(heard - datetime.fromisoformat(rec["started"]).timestamp())}'
    except (OSError, KeyError, ValueError):
        after = ''
    why = ('killed (its process ended without a result)' if state(rec) == 'gone'
           else 'stopped (Ctrl-C or a signal)')
    return (f'[{rec["id"]}] {_who(rec)}: {why}{after}; the same command reuses its finished jobs')


def count_text(ended, failed, lost_calls):
    """'<n> calls: <k> with a result, <f> failed, <s> stopped without a result' (the parts that are not 0), the one
    count of a session's calls (hic history, hic session)."""
    total = ended + len(lost_calls)
    parts = [f'{ended - failed} with a result'] if failed or lost_calls else []
    parts += [f'{failed} failed'] if failed else []
    parts += [f'{len(lost_calls)} stopped without a result'] if lost_calls else []
    return f'{total} call{"s" * (total != 1)}' + (f': {", ".join(parts)}' if parts else '')


def session_count(work, session_id):
    """count_text of a session from its calls in the run log (.problems.json) and its call records: what `hic
    session` says, the same number `hic history` gives."""
    rows = [r for r in runlog.calls_of(work) if r.get('session_id') == session_id]
    return count_text(len(rows), sum(r.get('status') == 'failed' for r in rows),
                      [r for r in lost(work) if r.get('session_id') == session_id])


def items(work=None):
    """[(moment, line)] oldest first: each session (of `hic ask`, `hic serve` or a chat), with the calls of it that ended
    without a result on lines of their own under it, and each call made outside one (a call killed outside a session
    too)."""
    from hicrun.ui.history import History, last_activity, when
    h = History(Path(work or config.work()))
    out = []
    gone = lost(work)
    sessions = {s['id'] for s in h.sessions}
    for s in h.sessions:
        answer = s['directory'] / (s.get('answer') or 'answer.md')
        last = s['items'][-1]['result'] if s.get('items') else ''
        where = answer if answer.is_file() else (last or s['directory'])
        mine = [r for r in gone if r.get('session_id') == s['id']]
        counted = count_text(len(s.get('items') or []), sum(c.get('status') == 'failed' for c in s.get('items') or []),
                             mine)
        # a session continued later (hic session ask): each later question under the first, with its answer
        later = [f'\n    then {_local(when(t.get("asked")))}: "{_short(t.get("question"))}"'
                 + (f' — {s["directory"] / t["answer"]}' if t.get('answer') else '')
                 for t in (s.get('turns') or [])[1:] if isinstance(t, dict)]
        out.append((last_activity(s),
                    f'{_local(when(s.get("started")))}  session {s["id"]} ({s.get("agent") or "?"}, '
                    f'{s.get("status")}, {counted}): "{_short(s.get("question"))}" — {where}'
                    + ''.join(later) + ''.join(f'\n    {lost_text(r, work)}' for r in mine)))
    for r in gone:
        if r.get('session_id') not in sessions:
            moment = when(r.get('started'))
            out.append((moment, f'{_local(moment)}  call {lost_text(r, work)}'))
    for group in h.outside:
        for c in group:
            data = (c.get('record') or {}).get('dataset')
            out.append((c.get('when'),
                        f'{_local(c.get("when"))}  call {c["number"]}: {c["kind"]} {c["name"]}'
                        + (f' {data}' if data else '') + f': {c["status"]} — {c.get("result")}'))
    floor = datetime.min.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return sorted(out, key=lambda x: x[0] or floor)


def scope(session=None, everything=False):
    """The session `hic history` and `hic problems` show: the one given; else, unless everything is asked for, the
    caller's own (HICRUN_SESSION_ID in a run of hic ask or hic serve, else the open question of a chat); else None,
    which is every session and call of the work folder."""
    if everything:
        return None
    return session or runlog.session_id()


def session_history_text(session_id, work=None):
    """One session's line, then one line per call of it (the numbers hic_result takes) and its calls running now."""
    from hicrun.ui.history import History
    h = History(Path(work or config.work()))
    found = next((s for s in h.sessions if s['id'] == session_id), None)
    if not found:
        return (f'No session {session_id} in {Path(work or config.work())}: hic history --all (hic_history all=true) '
                'lists every session.')
    head = [line for _, line in items(work) if f'  session {session_id} (' in line]
    lines = []
    for c in found['items']:
        data = (c.get('record') or {}).get('dataset')
        lines.append(f'  call {c["number"]}: {c["kind"]} {c["name"]}' + (f' {data}' if data else '')
                     + f': {c["status"]} — {c.get("result")}')
    now = [f'running now: [{r.get("id")}] {_who(r)}, {_span(_elapsed(r))} (hic wait {r.get("id")})'
           for r in records(work) if state(r) == 'running' and r.get('session_id') == session_id]
    return '\n'.join(head + lines + now + ['Every session of this work folder: hic history --all'])


def history_text(n=20, work=None, session=None):
    if session:
        return session_history_text(session, work)
    found = items(work)
    running = [r for r in records(work) if state(r) == 'running']
    now = [f'running now: [{r.get("id")}] {_who(r)}, {_span(_elapsed(r))} (hic wait {r.get("id")})' for r in running]
    if not found:
        return '\n'.join(now) if now else \
            f'No session or call in {Path(work or config.work())} yet: ask your agent a question here and its calls appear.'
    shown = found[-n:] if n else found
    head = [f'{len(found) - len(shown)} earlier not shown (hic history -n 0 shows all)'] if len(shown) < len(found) else []
    return '\n'.join(head + [line for _, line in shown] + now +
                      ['All of it, with the pages, figures and problems: hic ui'])


def last_text(work=None):
    """The last lines of a bare `hic`: the last session or call, or '' when there is none (or it cannot be read)."""
    try:
        found = items(work)
    except Exception:          # a damaged record must not break the start menu
        return ''
    if not found:
        return ''
    return f'Last: {found[-1][1]}\n  all of it in `hic ui`; `hic history` lists every session and call'


# ---- the ledger as a table ------------------------------------------------------------------------------------------

def ledger_rows(kind=None, work=None):
    """One dict per ledger entry, for a table: time (local), kind, name, label, by (the query that made it, or
    direct), state (reused, seconds, failed), id."""
    from hicrun.ui.history import ledger_rows as raw, when
    rows = []
    for r in raw(Path(work or config.work())):
        if kind and r.get('kind') != kind:
            continue
        caller = r.get('caller')
        state = ('failed' if r.get('error') else 'reused' if r.get('reused')
                 else f'{r["seconds"]:.0f} s' if isinstance(r.get('seconds'), (int, float)) else '')
        moment = when(r.get('time'))
        rows.append({'time': moment.astimezone().strftime('%m-%d %H:%M:%S') if moment else '', 'kind': r.get('kind'),
                     'name': r.get('measure') or r.get('query') or r.get('name') or '', 'label': r.get('label') or '',
                     'by': caller.get('query') if isinstance(caller, dict) else 'direct', 'state': state,
                     'id': r.get('id', '')})
    return rows


# ---- serve_resume_on_wait (on by default): an agent under hic serve hands its wait over to the server

HAND_OVER_ENV = 'HICRUN_HAND_OVER_WAIT'      # set by hic ask for a question hic serve runs with the setting on
HAND_OVER_AFTER = 60                          # hic wait waits this long itself first: a short call costs no resume
HANDED_OVER = 'hic serve takes this wait over'   # the words of the line that hands a wait over (hic ask watches for them)


def waiting_file(session_id, work=None):
    """<work>/sessions/<id>/log/waiting.json: the calls a session's agent handed over (hic wait writes it, hic ask reads it)."""
    from hicrun import session_folder
    return session_folder.log(Path(work or config.work()) / 'sessions' / session_id, 'waiting.json')


def hand_over(key=None, every=WAIT_EVERY, work=None, out=None, most=HAND_OVER_AFTER, **kw):
    """`hic wait` in a question hic serve runs (HAND_OVER_ENV): wait up to HAND_OVER_AFTER as usual. When a call still
    runs then and it is the only call the agent has running, the agent is first told to start the other calls it needs
    that do not depend on it (12-11: a hand-over made two independent 43-minute queries run one after the other), and
    the next `hic wait` hands over at once. Otherwise every running call of the session is handed over: their ids go to
    waiting_file() and the agent is told that this completes the step and to end its turn, as hic serve resumes the
    conversation when they have all ended. A wait in which a call ended is not handed over: the agent has its page to
    act on first (12-11, Q40: Sol went on with the new results after such a hand-over line), and the next `hic wait`
    hands over at once. `most`: a shorter --max (a shell call's limit) is kept. Returns wait()'s code (3 when handed
    over or told to act first)."""
    out = out or (lambda line: print(line, flush=True))
    session = os.environ[runlog.SESSION_ENV]
    path = waiting_file(session, work)
    try:
        nudged = set(json.loads(path.read_text()).get('nudged') or [])
    except (OSError, ValueError, AttributeError):
        nudged = set()
    # the minute's lines are held: when the wait is handed over, its closing "still running ... run hic wait again"
    # line is left out, as it told the agent the opposite of the hand-over line that follows (12-11 replays)
    held = []
    keys = list(key) if isinstance(key, (list, tuple)) else [] if key is None else [key]
    # calls the resume message said still run that have ended since: their pages first (a wait on the running calls
    # alone would not print them)
    late = [i for i in sorted(nudged) if (rec := record(i, work)) and state(rec) != 'running' and i not in keys]
    for i in late:
        rec = record(i, work)
        out(end_line(rec))
        if state(rec) == 'ended' and rec.get('status') != 'failed' and str(rec.get('result', '')).endswith('.md'):
            out(f'Read it whole: {rec["result"]}')
    try:
        before = [r['id'] for k in keys or [None] for r in _find(k, work)[0] if state(r) == 'running']
    except ValueError:
        before = []
    code = wait(key, 0 if nudged else min(most, HAND_OVER_AFTER), every, work, held.append, **kw)
    if code != 3:
        for line in held:
            out(line)
        return code
    ids = sorted(r['id'] for r in records(work) if r.get('session_id') == session and state(r) == 'running')
    if not ids:
        for line in held:
            out(line)
        return wait(key, HAND_OVER_AFTER, every, work, out, **kw)
    if any(not detached(record(i, work) or {}) for i in ids):
        # a call that runs in the agent's own process (the Python API, `hic python`) ends with the agent's turn: the
        # wait is not handed over, and hic wait answers as it does without hic serve (12-11 replay, Q27)
        for line in held:
            out(line)
        return 3
    for line in held:
        if not line.startswith('hic wait: still running after'):
            out(line)
    said = ' '.join(ids)
    ended = [i for i in before if (rec := record(i, work)) and state(rec) != 'running']
    ended += late
    if ended:                   # results came in: the agent acts on them first, then hands the rest over
        path.write_text(json.dumps({'nudged': ids, 'at': time.time()}) + '\n')
        out(f'hic wait: call {" ".join(ended)} ended while {said} run on. Read the pages above and start now any calls '
            'that follow from them, as `hic query`, `hic measure` or `hic compare` in your shell\'s background mode; '
            'then run `hic wait` again, and hic serve takes the wait over.')
        return 3
    if len(ids) == 1 and not nudged & set(ids):       # the agent has started no other call: it may need some
        path.write_text(json.dumps({'nudged': ids, 'at': time.time()}) + '\n')
        out(f'hic wait: call {said} runs on, and it is the only call you have started. If the question needs other calls '
            'that do not depend on its result, start them now as `hic query`, `hic measure` or `hic compare` in your shell\'s '
            'background mode; then run `hic wait` once more, and hic serve takes the wait over.')
        return 3
    path.write_text(json.dumps({'calls': ids, 'at': time.time()}) + '\n')
    out(f'hic wait: {HANDED_OVER} (call {said}). That completes this step: end your turn now with one line saying you '
        'wait on these calls, and run nothing else. The task goes on in this conversation: hic serve resumes it as soon '
        'as one of them ends, with the status and the RESULT.md of those that ended; go on from there, without starting '
        'them again.')
    return 3


def detached(rec):
    """Whether a running call runs in a process of its own (hicrun.detach: `hic query`, `hic measure`, `hic compare`)
    and so outlives the agent's turn; False for one in the agent's own process (the Python API, `hic python`). A call
    whose process this one cannot see (another pid namespace or host) counts as detached."""
    if rec.get('host', os.uname().nodename) != os.uname().nodename or rec.get('pid_ns') != runlog.pid_namespace():
        return True
    try:
        command = Path(f'/proc/{int(rec["pid"])}/cmdline').read_bytes()
    except (OSError, KeyError, TypeError, ValueError):
        return True
    return b'hicrun.detach' in command


def woken_text(ids, work=None, session=None, since=None):
    """The message that resumes an agent that handed its wait over: each call's end line and its page; with `session`
    and `since` (the hand-over's time), also the session's calls started after it, which it did not wait on."""
    if session and since:
        later = [r['id'] for r in records(work) if r.get('session_id') == session and r['id'] not in ids
                 and str(r.get('started') or '') >= since]
        ids = list(ids) + later
    running = [i for i in ids if (rec := record(i, work)) and state(rec) == 'running']
    ended = [i for i in ids if i not in running]
    lines = [f'hic serve: call {" ".join(ended)} ended' + (f'; {" ".join(running)} still run.' if running else '.')]
    for i in ended:
        rec = record(i, work)
        if rec is None:
            lines.append(f'[{i}]: no record of it is left; `hic history` lists the calls')
            continue
        lines.append(end_line(rec)[len('hic wait: '):])
        if state(rec) == 'ended' and rec.get('status') != 'failed' and str(rec.get('result', '')).endswith('.md'):
            lines.append(f'Read it whole: {rec["result"]}')
    lines.append('Go on with the question from here: start what follows from these results'
                 + (', then run one `hic wait` for the calls still running and those you start: it hands the wait over '
                    'again at once.' if running else '.'))
    return '\n'.join(lines)


def main(argv):
    """`hic wait` and `hic history` (cli.py hands them over)."""
    import argparse
    cmd, rest = argv[0], argv[1:]
    p = argparse.ArgumentParser(prog=f'hic {cmd}', description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    if cmd == 'wait':
        p.add_argument('call', nargs='*', help='call ids (from each call\'s start line) or run log numbers; default: '
                                               'every call running now')
        from hicrun import settings
        most, every = settings.get('wait_max'), settings.get('wait_every')
        p.add_argument('--max', default=most, help=f'stop waiting after this long (default {most}: the wait_max '
                       'setting, hic settings); the call goes on')
        p.add_argument('--every', default=every, help=f'a line this often (default {every}: wait_every)')
        args = p.parse_args(rest)
        try:
            if os.environ.get(HAND_OVER_ENV) and os.environ.get(runlog.SESSION_ENV):
                return hand_over(args.call or None, seconds(args.every), most=seconds(args.max))
            return wait(args.call or None, seconds(args.max), seconds(args.every))
        except ValueError as exc:
            print(f'hic wait: {exc}', file=sys.stderr)
            return 2
    from hicrun import settings
    lines = settings.get('history_lines')
    p.add_argument('-n', type=int, default=lines, help=f'the last N (default {lines}: the history_lines setting, hic '
                   'settings; 0: all)')
    p.add_argument('--session', help='this session only (default: your own session, when you are in one)')
    p.add_argument('--all', action='store_true', help='every session and call of the work folder')
    args = p.parse_args(rest)
    print(history_text(args.n, session=scope(args.session, args.all)))
    return 0
