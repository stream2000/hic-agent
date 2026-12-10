"""The calls of a work folder, for coming back to them: the ones running (`hic wait`), the ones done (`hic history`,
the last line of a bare `hic`) and the ledger as a table (`hic ledger`).

  hic wait [<call id>|<run log number>] [--max 9m] [--every 1m]
      wait for a call started elsewhere (in the background, another shell): a line every minute (its step, the time
      since it started, its jobs done of those handed out so far), then its run log line and the RESULT.md to read.
      It stops after --max (default 9 minutes, under a coding agent's longest shell call) and says to run it again.
      Without an id: every call running in the work folder now.
  hic history [-n 20]   one line per `hic ask` session and per call made outside one, oldest first, in local time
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


def records(work=None):
    """Every call record in <work>/.calls/, oldest first."""
    folder = Path(work or config.work()) / runlog.CALLS
    out = []
    for p in sorted(folder.glob('*.json')):
        try:
            out.append(json.loads(p.read_text()))
        except (OSError, ValueError):
            continue
    return sorted(out, key=lambda r: r.get('started', ''))


def _alive(rec):
    """False when the call's process is gone on this host (it was killed before it could write its line)."""
    if rec.get('host') != os.uname().nodename:
        return True
    try:
        os.kill(int(rec['pid']), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, TypeError, ValueError, KeyError):
        return True
    return True


def _state(rec):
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


def end_line(rec):
    state = _state(rec)
    if state == 'ended':
        return (f'hic wait: [{rec["id"]}] {_who(rec)}: {rec.get("status")} (run log line {rec.get("number")}) — '
                f'{rec.get("result")}')
    if state == 'gone':
        return (f'hic wait: [{rec["id"]}] {_who(rec)}: its process ({rec.get("pid")}) ended without a result (killed '
                'or out of memory?); its finished jobs are kept and a rerun of the same call reuses them')
    return f'hic wait: [{rec["id"]}] {_who(rec)}: stopped before it ended; a rerun of the same call reuses its jobs'


def _find(key, work):
    """The call records `hic wait` waits for: those running now (no key), one by id (or its start), or the record
    of a run log number. Returns (records, line): line is a run log line for a number with no record."""
    recs = records(work)
    if key is None:
        return [r for r in recs if _state(r) == 'running'], None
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
    """Wait for the call(s), printing heartbeat() every `every` seconds and end_line() when each ends; returns 0 when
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
        last = records(work)
        out('hic wait: no call is running in ' + str(Path(work or config.work())) +
            (f'; the last one: {end_line(last[-1])[len("hic wait: "):]}' if last else ''))
        return 0
    ids = [r['id'] for r in recs]
    folder = Path(work or config.work()) / runlog.CALLS
    t0, said, code = clock(), clock(), 0
    if all(_state(r) == 'running' for r in recs):
        for r in recs:
            out(heartbeat(r))
    while ids:
        for i in list(ids):
            try:
                rec = json.loads((folder / f'{i}.json').read_text())
            except (OSError, ValueError):
                continue
            if _state(rec) != 'running':
                ids.remove(i)
                out(end_line(rec))
                if rec.get('state') == 'ended' and rec.get('status') != 'failed':
                    if str(rec.get('result', '')).endswith('.md'):
                        out(f'Read it whole: {rec["result"]}')
                else:
                    code = 1
        if not ids:
            break
        if clock() - t0 >= most:
            out(f'hic wait: still running after {_span(clock() - t0)} of waiting; run `hic wait {" ".join(ids)}` '
                'again (the calls go on without it)')
            return 3
        if clock() - said >= every:
            said = clock()
            for i in ids:
                try:
                    out(heartbeat(json.loads((folder / f'{i}.json').read_text())))
                except (OSError, ValueError):
                    pass
        sleep(min(5, every))
    return code


# ---- coming back: sessions and calls, one line each ----------------------------------------------------------------

def _local(moment):
    return moment.astimezone().strftime('%Y-%m-%d %H:%M') if moment else '????-??-?? ??:??'


def _short(text, n=70):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= n else text[:n - 1] + '…'


def items(work=None):
    """[(moment, line)] oldest first: each session of `hic ask` (and of `hic demo`) and each call made outside one."""
    from hicrun.ui.history import History, last_activity, when
    h = History(Path(work or config.work()))
    out = []
    for s in h.sessions:
        answer = s['directory'] / (s.get('answer') or 'answer.md')
        last = s['items'][-1]['result'] if s.get('items') else ''
        where = answer if answer.is_file() else (last or s['directory'])
        calls = len(s.get('items') or [])
        out.append((last_activity(s),
                    f'{_local(when(s.get("started")))}  session {s["id"]} ({s.get("agent") or "?"}, '
                    f'{s.get("status")}, {calls} call{"s" * (calls != 1)}): "{_short(s.get("question"))}" — {where}'))
    for group in h.outside:
        for c in group:
            data = (c.get('record') or {}).get('dataset')
            out.append((c.get('when'),
                        f'{_local(c.get("when"))}  call {c["number"]}: {c["kind"]} {c["name"]}'
                        + (f' {data}' if data else '') + f': {c["status"]} — {c.get("result")}'))
    floor = datetime.min.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return sorted(out, key=lambda x: x[0] or floor)


def history_text(n=20, work=None):
    found = items(work)
    running = [r for r in records(work) if _state(r) == 'running']
    now = [f'running now: [{r.get("id")}] {_who(r)}, {_span(_elapsed(r))} (hic wait {r.get("id")})' for r in running]
    if not found:
        return '\n'.join(now) if now else \
            f'No session or call in {Path(work or config.work())} yet: `hic demo` makes a first one.'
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
            return wait(args.call or None, seconds(args.max), seconds(args.every))
        except ValueError as exc:
            print(f'hic wait: {exc}', file=sys.stderr)
            return 2
    from hicrun import settings
    lines = settings.get('history_lines')
    p.add_argument('-n', type=int, default=lines, help=f'the last N (default {lines}: the history_lines setting, hic '
                   'settings; 0: all)')
    args = p.parse_args(rest)
    print(history_text(args.n))
    return 0
