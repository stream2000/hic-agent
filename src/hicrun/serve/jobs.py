"""The jobs of `hic serve`: a job is a session. Submitting writes <work>/sessions/<id>/session.json with
`status: queued` and the `spec` (question, data, profile, assets version, fixed parameters, who and how it came);
the queue starts a queued session as `hic ask --run-session <id>` when fewer than `serve_max_jobs` run; that process
is the agent's own (its process group, its folder), and it ends the session record as `hic ask` does. A session
record is all the state there is: the queue keeps none of its own, so a restarted server finds its jobs again.

  submit(...)  -> id        validate, record as queued, wake the queue
  status(id)   -> dict      the record, with the calls so far
  cancel(id)                queued: cancelled; running: the agent is stopped as with Ctrl-C (status stopped)
  listing()    -> [dict]    newest first, one small dict each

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

ACTIVE = ('queued', 'running')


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


def as_chosen(profile, model=None, own_code=None):
    """The profile a submission runs: its harness and env, with the model and the own-code mode the person chose
    (empty: the profile's). A profile whose own_code profiles.yaml sets is fixed: another value is refused."""
    if own_code and own_code not in ask_setup.OWN_CODE:
        raise ValueError(f'own_code is one of {", ".join(ask_setup.OWN_CODE)}, not {own_code!r}')
    if own_code and profile.get('own_code') and own_code != profile['own_code']:
        raise ValueError(f'{profile["name"]}: own_code is fixed to {profile["own_code"]} by the server\'s administrator '
                         '(profiles.yaml)')
    return {**profile, 'model': (model or '').strip() or profile['model'],
            **({'own_code': own_code} if own_code else {})}


def own_code_choices(profile):
    """[(mode, the sentence decide() gives for it)] of the own-code modes `profile` can run here: a fixed profile has
    its one; a mode decide() refuses, or a sandbox that does not start here, is not offered."""
    eng = ask_setup.engine_name()
    out = []
    for mode in ([profile['own_code']] if profile.get('own_code') else ask_setup.OWN_CODE):
        access = ask_setup.decide(profile['harness'], eng, {**profile, 'own_code': mode})
        if not access.refusal and access.mode == mode:
            out.append((mode, access.note))
    return out


def validate(question, data_items, profile_name, model=None, own_code=None):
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
    profile = as_chosen(profiles.get(profile_name), model, own_code)
    found = {a['name']: a for a in agent_setup.detect()}
    if profile['harness'] not in found:
        raise ValueError(f'{profile["name"]}: {profile["harness"]} is not on PATH of this server')
    access = ask_setup.decide(profile['harness'], ask_setup.engine_name(), profile)
    if own_code and not access.blocker and access.mode != own_code:      # asked for a sandbox that does not start here
        raise ValueError(f'own_code {own_code} cannot run here: {access.note}')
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


def submit(question, data_items=(), profile_name=None, via='web', user=None, assets=None, parameters=(), model=None,
           own_code=None):
    """Record a question as a queued session and return its id. `assets` is an offered ref name (or None: the version
    the server runs with); `parameters` the lines (or dicts) of parse_parameters; `model` and `own_code` replace the
    profile's (as_chosen)."""
    profile, items = validate(question, data_items, profile_name, model, own_code)
    version = asset_versions.resolve(assets if isinstance(assets, str) or assets is None else assets.get('ref'))
    fixed = parse_parameters(parameters)
    sid = ask_setup.new_id()
    folder = sessions_dir() / sid
    folder.mkdir(parents=True)
    spec = {'question': question.strip(), 'data': items,
            'profile': {'name': profile['name'], 'harness': profile['harness'], 'model': profile['model']},
            'own_code': own_code or None, 'assets': version, 'parameters': fixed,
            'submitted_by': user or getpass.getuser(), 'via': via}
    record = {'id': sid, 'question': spec['question'], 'agent': profile['harness'], 'model': profile['model'],
              'mode': 'interactive', 'status': 'queued', 'queued_at': now(), 'queued_seq': time.time_ns(), 'started': None, 'ended': None,
              'spec': spec, 'data': items, 'answer': 'answer.md', 'transcript': 'log/transcript.jsonl',
              'call_attribution': 'session_id', 'calls': []}
    ask_setup.write_session(folder, record)
    wake()
    return sid


def run_queued(sid):
    """What `hic ask --run-session` does: run a queued session to its end."""
    folder = sessions_dir() / sid
    record = _read(folder)
    if record is None or record.get('status') not in ('queued', 'running'):
        raise SystemExit(f'hic ask: no queued session {sid}')
    spec = record['spec']
    try:
        profile = as_chosen(profiles.get(spec['profile']['name']), spec['profile'].get('model'), spec.get('own_code'))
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
        return max(1, int(settings.get('serve_max_jobs')))

    def tick(self):
        for sid, proc in list(self.children.items()):
            if proc.poll() is not None:
                del self.children[sid]
                folder = sessions_dir() / sid
                record = _read(folder)
                if record and record.get('status') in ACTIVE and not _alive(record):    # it ended without a record
                    log = session_folder.found(folder, 'hic-ask.log')
                    tail = log.read_text(errors='replace').strip().splitlines()[-3:] if log.is_file() else []
                    _fail(folder, record, 'the run ended without recording an end' + (': ' + ' / '.join(tail) if tail else ''))
        records = [r for r in (_read(f) for f in sessions_dir().glob('*/')) if r] if sessions_dir().is_dir() else []
        # a child this queue started counts as running until its own record says so (it writes it a moment after it starts)
        running = {r['id'] for r in records if r.get('status') == 'running' and _alive(r)} | set(self.children)
        queued = sorted((r for r in records if r.get('status') == 'queued' and r['id'] not in self.children),
                        key=lambda r: (r.get('queued_seq') or 0, r.get('queued_at') or ''))
        for record in queued:
            if len(running) >= self.limit():
                break
            self.launch(record)
            running.add(record['id'])

    def launch(self, record):
        sid = record['id']
        folder = sessions_dir() / sid
        env = {**os.environ, 'HICRUN_WORK': str(config.work().expanduser().resolve()), 'HICRUN_MODE': 'interactive'}
        log = open(session_folder.log(folder, 'hic-ask.log'), 'w')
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
