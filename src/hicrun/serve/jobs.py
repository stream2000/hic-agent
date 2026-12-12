"""The jobs of `hic serve`: a job is a session. Submitting writes <work>/sessions/<id>/session.json with
`status: queued` and the `spec` (question, data, profile, assets version, fixed parameters, who and how it came);
the queue starts a queued session as `hic ask --run-session <id>` at once, or, when the owner set serve_max_jobs, when fewer run; that process
is the agent's own (its process group, its folder), and it ends the session record as `hic ask` does. A session
record is all the state there is: the queue keeps none of its own, so a restarted server finds its jobs again.

  submit(...)  -> id        validate, record as queued, wake the queue
  status(id)   -> dict      the record, with the calls so far
  cancel(id)                queued: cancelled; running: the agent is stopped as with Ctrl-C (status stopped)
  listing()    -> [dict]    newest first, one small dict each
  waiting(id)  -> dict|None  a queued job's place: the questions before it, those running, how many run at a time

With the serve_resume_on_wait setting (on by default): an agent whose `hic wait` handed a long call over ends its turn, and
its session is `paused` with the calls it waits on (`waiting_on`); the queue starts `hic ask --run-session` again when
they have all ended, and that run resumes the agent's conversation (hicrun.setup.ask).

`hic ask` itself (the command line) does not go through the queue."""
import getpass
import json
import re
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from hicrun import config, data, runlog, session_folder, settings
from hicrun.serve import assets as asset_versions
from hicrun.serve import profiles
from hicrun.setup import ask as ask_setup
from hicrun.setup import agents as agent_setup

ACTIVE = ('queued', 'running', 'paused')


def now():
    return ask_setup.now()


def sessions_dir():
    return config.work().expanduser().resolve() / 'sessions'


def _read(folder):
    try:
        return json.loads((folder / 'session.json').read_text())
    except (OSError, ValueError):
        return None


def read_record(session_id):
    """A session's record by id (None for an id that is no session folder here)."""
    if not re.fullmatch(r'[\w.-]+', session_id or ''):
        return None
    return _read(sessions_dir() / session_id)


def _alive(record):
    pid = record.get('pid')
    if not isinstance(pid, int) or record.get('host') != os.uname().nodename:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _unreadable_maps(name):
    """The first registered contact-map path of a dataset that does not exist, or ''. A remote or unreadable registration
    is left to the analysis to report."""
    try:
        for sample in data.dataset(name).samples():
            path = str((sample.map_files() or [{}])[0].get('path') or '')
            if path and '://' not in path and not Path(path).expanduser().exists():
                return path
    except Exception:
        return ''
    return ''


def as_chosen(profile, model=None):
    """The profile a submission runs: its harness and env, with the model the person chose (empty: the profile's)."""
    return {**profile, 'model': (model or '').strip() or profile['model']}


def validate(question, data_items, profile_name, model=None):
    """(profile as chosen, data items) of a submission, or ValueError saying what to change."""
    question = (question or '').strip()
    if not question:
        raise ValueError('give the question')
    items = [str(i).strip() for i in data_items if str(i).strip()]
    registered = data.datasets()
    for item in items:
        label, sep, file = item.partition('=')
        if item not in registered and not Path(file if sep else item).expanduser().exists():
            raise ValueError(f'{item!r} is not a registered dataset ({", ".join(registered) or "none"}) and not a '
                             'file or folder on this server')
    for item in items:
        if item in registered and (gone := _unreadable_maps(item)):
            raise ValueError(f'{item}: the registered map {gone} is not on this server (is its disk mounted, is the registry '
                             'path right?), so every analysis of it would fail')
    profile = as_chosen(profiles.get(profile_name), model)
    found = {a['name']: a for a in agent_setup.detect()}
    if profile['harness'] not in found:
        raise ValueError(f'{profile["name"]}: {profile["harness"]} is not on PATH of this server')
    found = blockers(profile)
    if found:
        raise Refused(found)
    return profile, items


class Refused(ValueError):
    """A submission whose profile cannot start here: its blockers (hicrun.setup.start), said with `then`."""

    def __init__(self, found, then=None):
        from hicrun.setup import start
        super().__init__(' '.join(b.say(then or start.THEN_SUBMIT) for b in found))
        self.blockers = found


def blockers(profile, max_age=300):
    """What keeps `profile` from starting here ([] when it starts): hicrun.setup.start.check, kept for some minutes."""
    from hicrun.setup import start
    if 'own_code' in profile:            # retired 12-11, any value (hicrun.setup.ask.decide)
        return [start.own_code_gone(profile)]
    if profile['harness'] not in ('claude', 'codex'):
        return []
    return start.check(profile['harness'], profile, max_age=max_age)


def parse_parameters(text):
    """[{target, param, value}] from lines `<measure or query>.<parameter>=<value>` (a list of such lines or of dicts
    also): each is checked as a laboratory default is (a `convention` parameter, a value inside its choices, not the
    definition's own default). ValueError names the line."""
    lines = text.splitlines() if isinstance(text, str) else list(text or [])
    out = []
    for line in lines:
        if isinstance(line, dict):
            target, param, raw = line['target'], line['param'], line['value']
        else:
            line = line.strip()
            if not line:
                continue
            key, sep, raw = line.partition('=')
            target, _, param = key.strip().partition('.')
            if not sep or not param:
                raise ValueError(f'{line!r}: write <measure or query>.<parameter>=<value>')
        try:
            value = settings.parameter_value(target, param, raw)
        except (settings.SettingError, KeyError) as exc:
            raise ValueError(f'{target}.{param}: {exc.args[0] if exc.args else exc}') from None
        out.append({'target': target, 'param': param, 'value': value})
    return out


def parse_cores(value):
    """The cores a question may use (`cores` of a submission), or None for the server's default (the `cores` setting,
    else every core). ValueError when it is not a whole number from 1 to this machine's cores."""
    if value in (None, ''):
        return None
    try:
        cores = int(str(value).strip())
    except ValueError:
        cores = 0
    if not 1 <= cores <= config.cores():
        raise ValueError(f'cores={value!r}: give a whole number from 1 to {config.cores()} (the cores this server may '
                         'use), or leave it empty for the server\'s default')
    return cores


def submit(question, data_items=(), profile_name=None, via='web', user=None, assets=None, parameters=(), model=None,
           cores=None, session=None, run=None):
    """Record a question as a queued session and return its id. `assets` is an offered ref name (or None: the version
    the server runs with); `parameters` the lines (or dicts) of parse_parameters; `model` replaces the
    profile's (as_chosen); `cores` the cores the run may use (parse_cores: its calls and the agent's own code).
    `session`: a finished job this question follows up (follow_up; the rest is that job's). `run`: 'interactive' (the
    default: the person comes back, the agent may ask) or 'headless' (it runs to the end; hicrun.setup.ask.RUNS)."""
    if session:         # the person's reply to what the job's agent asks, or a follow-up to a finished job
        if (read_record(session) or {}).get('status') == 'asking':
            return reply(session, question, via, user)
        return follow_up(session, question, via, user)
    cores = parse_cores(cores)
    run = ask_setup.check_run(run)
    profile, items = validate(question, data_items, profile_name, model)
    version = asset_versions.resolve(assets if isinstance(assets, str) or assets is None else assets.get('ref'))
    fixed = parse_parameters(parameters)
    sid = ask_setup.new_id()
    folder = sessions_dir() / sid
    folder.mkdir(parents=True)
    spec = {'question': question.strip(), 'data': items,
            'profile': {'name': profile['name'], 'harness': profile['harness'], 'model': profile['model']},
            'assets': version, 'parameters': fixed, 'cores': cores, 'run': run,
            'submitted_by': user or getpass.getuser(), 'via': via}
    record = {'id': sid, 'question': spec['question'], 'agent': profile['harness'], 'model': profile['model'],
              'status': 'queued', 'queued_at': now(), 'queued_seq': time.time_ns(), 'started': None, 'ended': None,
              'spec': spec, 'data': items, 'answer': 'answer.md', 'transcript': 'log/transcript.jsonl',
              'call_attribution': 'session_id', 'calls': [], 'run': run}
    ask_setup.write_session(folder, record)
    wake()
    return sid


def follow_up(sid, question, via='web', user=None):
    """Queue `question` as the next turn of the finished job `sid`: its run resumes the same agent conversation
    (hicrun.setup.ask), and its answer joins the session's answer.md as a chat session's follow-up does."""
    question = (question or '').strip()
    record = read_record(sid)
    if not question:
        raise ValueError('give the question')
    if record is None or not record.get('spec'):
        raise ValueError(f'no job {sid!r} on this server to follow up')
    if record.get('status') in ACTIVE:
        raise ValueError(f'job {sid} is {record["status"]}: a follow-up is asked when it has ended')
    if not record.get('agent_session'):
        raise ValueError(f'job {sid} did not keep its agent\'s conversation (it ran before follow-ups were kept, or '
                         'did not start): submit the question as a new job')
    folder = sessions_dir() / sid
    turns = record.get('turns') or []
    if not turns:          # the first question, and its answer kept as the chat sessions keep it
        first = folder / 'answer-1.md'
        if (folder / 'answer.md').is_file() and not first.exists():
            first.write_text((folder / 'answer.md').read_text())
        turns = [{'question': record.get('question') or record['spec'].get('question', ''),
                  'asked': record.get('started'), 'answered': record.get('ended'), 'answer': 'answer-1.md'}]
    turns.append({'question': question, 'asked': now(), 'answered': None, 'answer': f'answer-{len(turns) + 1}.md',
                  'by': user or getpass.getuser(), 'via': via})
    for key in ('error', 'needs_action', 'waiting_on'):
        record.pop(key, None)
    record.update(turns=turns, status='queued', queued_seq=time.time_ns(), ended=None)
    ask_setup.write_session(folder, record)
    wake()
    return sid


def reply(sid, text, via='web', user=None):
    """Queue the person's reply to the question job `sid`'s agent asked (status `asking`): its run resumes the same
    conversation with it (hicrun.setup.ask, REPLY). The question and the reply stay in the record's `exchanges`."""
    text = (text or '').strip()
    record = read_record(sid)
    if not text:
        raise ValueError('give the reply')
    if record is None or record.get('status') != 'asking':
        raise ValueError(f'job {sid} asks nothing now')
    record.setdefault('exchanges', []).append({'asks': record.pop('asks', ''), 'asked': record.pop('asked_at', None),
                                               'reply': text, 'replied': now(), 'by': user or getpass.getuser(),
                                               'via': via})
    record.update(status='queued', reply=text, queued_seq=time.time_ns())
    ask_setup.write_session(sessions_dir() / sid, record)
    wake()
    return sid


def asks_text(record):
    """The lines a job whose agent asks the person gives in hic_job: the question, and how to reply."""
    return [f'The agent asks: {record.get("asks")}',
            f'Ask the user and give their words back with hic_submit(session="{record["id"]}", question="<their reply>"); '
            'the same agent goes on from there.']


def run_queued(sid):
    """What `hic ask --run-session` does: run a queued session to its end."""
    folder = sessions_dir() / sid
    record = _read(folder)
    if record is None or record.get('status') not in ACTIVE:
        raise SystemExit(f'hic ask: no queued session {sid}')
    spec = record['spec']
    try:
        profile = as_chosen(profiles.get(spec['profile']['name']), spec['profile'].get('model'))
        env = profiles.resolved_env(profile)
    except ValueError as exc:            # the profile changed since the submission
        return _fail(folder, record, str(exc))
    except OSError as exc:
        return _fail(folder, record, f'the profile\'s key file cannot be read: {exc}')
    profile = {**profile, 'env': env}
    try:
        return ask_setup.ask(spec['question'], profile['harness'], spec['data'], profile['model'] or None,
                             session=sid, profile=profile, via=spec.get('via', 'web'))
    except SystemExit as exc:
        return _fail(folder, record, str(exc), getattr(exc, 'blockers', None))


def _fail(folder, record, message, blockers=None):
    record.update(status='failed', ended=now(), error=message)
    if blockers:            # it could not start: what the person does (hicrun.setup.start), shown as Needs action
        from hicrun.setup import start
        record['needs_action'] = start.records(blockers)
    ask_setup.write_session(folder, record)
    return record


def max_jobs():
    """Questions that run at the same time: serve_max_jobs when the server's owner set one (above 0), else None: no
    limit, every question starts when it is submitted. A question's cores are its own (`cores` on hic_submit)."""
    given = int(settings.get('serve_max_jobs'))
    return given if given > 0 else None


def _records(folder=None):
    folder = folder or sessions_dir()
    return [r for r in (_read(f) for f in folder.glob('*/')) if r] if folder.is_dir() else []


def _order(record):
    return record.get('queued_seq') or 0, record.get('queued_at') or ''


def waiting(sid, folder=None):
    """{ahead, running, limit} of a queued job (the queued questions before it, the questions running now, how many run
    at a time), or None when it is not queued or starts at once (a place is free for it). `folder` is the sessions
    folder (default this work folder's)."""
    records = _records(folder)
    mine = next((r for r in records if r.get('id') == sid), None)
    if not mine or mine.get('status') != 'queued':
        return None
    ahead = sum(1 for r in records if r.get('status') == 'queued' and _order(r) < _order(mine))
    running = sum(1 for r in records if r.get('status') == 'running' and _alive(r))
    limit = max_jobs()
    if limit is None:
        return None
    return {'ahead': ahead, 'running': running, 'limit': limit} if ahead + running >= limit else None


def waiting_text(place):
    """The sentence a queued job's reply and its page give: what it waits behind."""
    ahead = f'{place["ahead"]} queued question(s) before it' if place['ahead'] else 'it is next'
    return (f'Waiting in the queue: {ahead}; {place["running"]} running now, and this server runs {place["limit"]} '
            'at a time.')


def first_reading(result):
    """The first row of the Result table of a call's page (RESULT.md), as `reading: value`, or ''."""
    try:
        lines = Path(result).read_text(errors='replace').splitlines()
    except (OSError, TypeError):
        return ''
    rows = [l for l in lines[next((i for i, l in enumerate(lines) if l.strip() == '## Result'), len(lines)):]
            if l.startswith('|')]
    if len(rows) < 3 or not set(rows[1]) <= set('|-: '):
        return ''
    cells = [c.strip() for c in rows[2].strip('|').split('|')]
    if len(cells) < 2:
        return ''
    said = f'{cells[0].split(" (")[0]}: {cells[1]}'          # the value column (a third column is its basis)
    return said if len(said) <= 160 else said[:160].rsplit(' ', 1)[0] + ' …'      # cut at a word, not in a number


def finished(sid, work=None):
    """One line per call of job `sid` that has ended, from the run log: its number, analysis and status, and the first
    reading of its page; so a long run shows what it has found so far."""
    return [f'{c["call"]}. {c["kind"]} {c["name"]}: {c["status"]}'
            + (f' — {reading}' if (reading := first_reading(c.get('result'))) else '')
            for c in runlog.calls_of(work) if c.get('session_id') == sid]


def paused_text(record):
    """The sentence a paused job's page and hic_job give: what the agent waits on, and the calls' progress."""
    from hicrun import calls
    on = []
    for i in record.get('waiting_on') or []:
        rec = calls.record(i)
        jobs_ = f', jobs {rec.get("jobs_done", 0)}/{rec["jobs_total"]}' if rec and rec.get('jobs_total') else ''
        on.append(f'call {i}' + (f' ({rec.get("name")}{jobs_})' if rec else ''))
    return (f'Paused until {"the first of " if len(on) > 1 else ""}{", ".join(on) or "its calls"} ends: the agent '
            'handed its wait to this server, which resumes it with the result.')


SETTLE = 30          # seconds: calls that end this close together wake the agent once


def _woken(record, now=None):
    """True when a paused session's agent is to be resumed: every call it waits on has ended, or the first of them
    ended SETTLE seconds ago (12-11, Q40: waiting for a whole batch held a quick follow-up 25 minutes; calls ending
    within SETTLE of each other give one resume)."""
    from hicrun import calls, runlog
    ended = []
    for i in record.get('waiting_on') or []:
        rec = calls.record(i)
        if rec and calls.state(rec) == 'running':
            continue
        try:        # when it ended: its record's last write (gone: at once)
            ended.append((runlog.calls_dir() / f'{i}.json').stat().st_mtime if rec else 0)
        except OSError:
            ended.append(0)
    if not ended:
        return False
    return len(ended) == len(record.get('waiting_on') or []) or (now or time.time()) - min(ended) >= SETTLE


def status(sid):
    folder = sessions_dir() / sid
    record = _read(folder)
    if record is None:
        raise ValueError(f'no session {sid!r}')
    if record.get('status') == 'running' and record.get('mode') != 'chat' and not _alive(record):
        record = {**record, 'status': 'failed', 'error': record.get('error') or 'its process ended without recording an end'}
    mine = [row for row in runlog.calls_of() if row.get('session_id') == sid]
    record['calls_so_far'] = [{'number': c['call'], 'name': c['name'], 'status': c['status']} for c in mine]
    return record


def listing(limit=30):
    out = []
    for folder in sessions_dir().glob('*/') if sessions_dir().is_dir() else []:
        record = _read(folder)
        if record is None:
            continue
        spec = record.get('spec') or {}
        state = record.get('status')
        if state == 'running' and not _alive(record):
            state = 'failed'
        out.append({'id': record.get('id') or folder.name, 'status': state, 'question': record.get('question') or '',
                    'profile': (spec.get('profile') or {}).get('name') or record.get('agent') or '',
                    'by': spec.get('submitted_by') or '', 'when': record.get('queued_at') or record.get('started') or '',
                    'error': record.get('error') or ''})
    out.sort(key=lambda r: r['when'], reverse=True)
    return out[:limit]


def cancel(sid):
    folder = sessions_dir() / sid
    record = _read(folder)
    if record is None:
        raise ValueError(f'no session {sid!r}')
    state = record.get('status')
    if state == 'queued':
        record.update(status='cancelled', ended=now())
        ask_setup.write_session(folder, record)
        return 'cancelled'
    if state == 'running' and _alive(record):
        os.kill(record['pid'], signal.SIGTERM)      # hic ask treats it as Ctrl-C: the agent stops, status stopped
        return 'stopping'
    if state in ('paused', 'asking'):       # no agent runs: its calls are stopped and the run ends here
        from hicrun import detach
        record.update(status='stopped', ended=now(), stopped_calls=detach.stop(sid, config.work().expanduser().resolve()))
        ask_setup.write_session(folder, record)
        session_folder.finish(config.work().expanduser().resolve(), sid, tidy_up=True, report=True, out=lambda *a: None)
        return 'stopped'
    return state or 'unknown'


# ------------------------------------------------------------------------------------------------------ the queue

class Queue(threading.Thread):
    """Starts queued sessions, oldest first, while fewer than the limit run. It reads the session records each time."""

    def __init__(self, interval=2.0):
        super().__init__(daemon=True, name='hic-serve-queue')
        self.interval = interval
        self.children = {}
        self.stop_flag = threading.Event()

    def limit(self):
        return max_jobs()

    def tick(self):
        ended = set()
        for sid, proc in list(self.children.items()):
            if proc.poll() is not None:
                del self.children[sid]
                ended.add(sid)
        here = os.uname().nodename
        for record in _records():
            # a run that ended without recording its end: one this queue started, or one running on this host that
            # no child of this queue holds (a server restarted while it ran: the agent runs on in its own session)
            orphan = (record.get('status') == 'running' and record['id'] not in self.children
                      and record.get('host') == here and isinstance(record.get('pid'), int))
            if (record['id'] in ended and record.get('status') in ('queued', 'running') or orphan) and not _alive(record):
                folder = sessions_dir() / record['id']
                log = session_folder.found(folder, 'hic-ask.log')
                tail = log.read_text(errors='replace').strip().splitlines()[-3:] if log.is_file() else []
                _fail(folder, record, 'the run ended without recording an end' + (': ' + ' / '.join(tail) if tail else ''))
        records = _records()
        # a child this queue started counts as running until its own record says so (it writes it a moment after it starts)
        running = {r['id'] for r in records if r.get('status') == 'running' and _alive(r)} | set(self.children)
        queued = sorted((r for r in records if r.get('status') == 'queued' and r['id'] not in self.children), key=_order)
        for record in records:          # a paused agent resumes when its calls have ended, past any limit (it had a place)
            if record.get('status') == 'paused' and record['id'] not in self.children and _woken(record):
                self.launch(record)
        for record in queued:
            if self.limit() is not None and len(running) >= self.limit():
                break
            self.launch(record)
            running.add(record['id'])

    def launch(self, record):
        sid = record['id']
        folder = sessions_dir() / sid
        env = {**os.environ, 'HICRUN_WORK': str(config.work().expanduser().resolve())}
        log = open(session_folder.log(folder, 'hic-ask.log'), 'a' if record.get('agent_session') else 'w')
        proc = subprocess.Popen([sys.executable, '-m', 'hicrun.setup.ask', '--run-session', sid], env=env, cwd=folder,
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        self.children[sid] = proc

    def run(self):
        while not self.stop_flag.is_set():
            try:
                self.tick()
            except Exception as exc:        # a bad record must not stop the queue
                print(f'hic serve: queue: {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
            _WAKE.wait(self.interval)
            _WAKE.clear()


_WAKE = threading.Event()


def wake():
    _WAKE.set()
