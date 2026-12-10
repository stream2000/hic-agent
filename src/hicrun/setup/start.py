"""Whether a headless agent (hic ask, hic serve) can start on this machine, and when it cannot, what the person does.
One blocker, one fix: who acts, the exact command, and what happens after. `hic doctor`, `hic ask`, the Submit page,
a job's page and the MCP tools all say these texts as they are written here.

  check(agent, profile=None, max_age=0)   the blockers of a run of `agent` (under a hic serve profile) here; [] when it
                                          starts. It asks the agent whether it is logged in and starts it once in the
                                          way the run would (`--version`, in the Apptainer sandbox when the run uses
                                          one); a result is reused for `max_age` seconds
  after_failure(agent, text, code)        the blocker a run that ended at its start shows (the agent's own words), or None
  Blocker.say(then)                       the paragraph: the reason, the fix, then what happens after

A permission only the person or the server's administrator can give (own_code: host: no sandbox) is offered as a
choice with what it means, never switched on here."""
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

LABEL = {'claude': 'Claude Code', 'codex': 'Codex', 'agy': 'Antigravity', 'gemini': 'Gemini CLI'}
ON_SERVER = 'On the server, as the account that runs hic'

# What happens after the fix, where the person meets the blocker
THEN_DOCTOR = 'run hic doctor again'
THEN_ASK = 'run the same hic ask again'
THEN_SUBMIT = 'submit again'
THEN_RUN_AGAIN = 'press Run again'
THEN_RELOAD = 'reload this page'
RELAY = ('Tell the user this as it is, and do not submit again until they say it is done.')

HOST_CHOICE = ('ask the server\'s administrator to set own_code: host for this profile (the agent then runs with that '
               'account\'s rights and no sandbox)')


@dataclass(frozen=True)
class Blocker:
    """Why an agent cannot start here (`reason`) and the step that fixes it (`fix`: who acts and the exact command)."""
    kind: str
    reason: str
    fix: str

    def say(self, then=''):
        return f'{self.reason} {self.fix}' + (f'; then {then}.' if then else '.')

    def record(self):
        return {'kind': self.kind, 'reason': self.reason, 'fix': self.fix}


def not_installed(agent):
    from hicrun.setup.doctor import CLAUDE_INSTALL
    how = CLAUDE_INSTALL if agent == 'claude' else 'npm install -g @openai/codex, or its installer'
    return Blocker('installed', f'{LABEL.get(agent, agent)} is not installed on this server.',
                   f'{ON_SERVER}, install it ({how}) and run hic setup agents')


def logged_out(agent, refused=False):
    """The login blocker: not logged in (the agent says so), or `refused` when the run's start was refused by the
    provider although the login file is there (an expired login)."""
    reason = (f'{LABEL[agent]}\'s login on this server was refused when the run started (it has expired).' if refused
              else f'{LABEL[agent]} is not logged in on this server (its login has expired, or was never made).')
    if agent == 'claude':
        fix = (f'{ON_SERVER}, run claude auth login (for a service that runs unattended: claude setup-token, and set '
               'CLAUDE_CODE_OAUTH_TOKEN in the profile\'s environment)')
    elif agent == 'codex':
        fix = f'{ON_SERVER}, run codex login (or set OPENAI_API_KEY in the profile\'s environment)'
    else:
        fix = f'{ON_SERVER}, start {agent} once and sign in'
    return Blocker('login', reason, fix)


def no_engine():
    from hicrun.setup.doctor import APPTAINER_INSTALL
    return Blocker('engine', 'No container engine is usable on this machine, and every hic analysis runs in one.',
                   f'Install Apptainer on it ({APPTAINER_INSTALL}), or ask its administrator to; hic doctor says what '
                   'is missing')


def codex_without_sandbox(asked, own_sandbox_starts, cli=False):
    """Codex cannot run here as asked: with own code off it runs in its own sandbox, which cannot start on a machine
    without user namespaces, and inside which Apptainer (every hic analysis) cannot start anyway; with the default it
    needs the Apptainer sandbox, which does not start here."""
    if asked == 'off':
        reason = ('Codex cannot run its own sandbox on this machine (it needs user namespaces, which this machine does '
                  'not allow).' if own_sandbox_starts is False else
                  'Codex with own code off runs in its own sandbox, and Apptainer, which runs every hic analysis, '
                  'cannot start inside it.')
        fix = 'Choose own code in the sandbox (the default) or Claude Code; or ' + HOST_CHOICE
    else:
        reason = 'Codex runs here only in the Apptainer sandbox, and that sandbox does not start on this machine.'
        fix = ('Use hic ask --agent claude; hic doctor (Own code) says why the sandbox does not start' if cli else
               'Choose Claude Code; or ' + HOST_CHOICE + '; hic doctor (Own code) says why the sandbox does not start')
    return Blocker('sandbox', reason, fix)


def does_not_start(agent, where, said):
    words = (said or '').strip().splitlines()
    return Blocker('start', f'{LABEL[agent]} does not start {where} ({words[-1][:200] if words else "no output"}).',
                   f'{ON_SERVER}, run hic doctor and give its Own code line to the server\'s administrator; meanwhile '
                   'choose another agent')


class Blocked(SystemExit):
    """A run that cannot start: its blockers, said with what happens after (`then`)."""

    def __init__(self, blockers, then, prefix=''):
        super().__init__(prefix + ' '.join(b.say(then) for b in blockers))
        self.blockers = list(blockers)


def records(blockers):
    return [b.record() for b in blockers]


def said(entries, then=''):
    """The paragraph of a session's recorded blockers (its `needs_action`)."""
    return ' '.join(Blocker(**e).say(then) for e in entries or [])


# ---- the check ------------------------------------------------------------------------------------------------------

_CACHE = {}


def check(agent, profile=None, *, max_age=0, cli=False):
    """The blockers of a headless run of `agent` (claude, codex) under `profile` here, [] when it starts."""
    key = (agent, (profile or {}).get('own_code') or '', tuple(sorted((profile or {}).get('env') or {})), cli)
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] <= max_age:
        return hit[1]
    found = _check(agent, profile, cli)
    _CACHE[key] = (time.time(), found)
    return found


def _check(agent, profile, cli):
    from hicrun.setup import agents, ask
    here = {a['name']: a for a in agents.detect()}.get(agent)
    if here is None:
        return [not_installed(agent)]
    found = []
    if not here['logged_in'] and not (profile or {}).get('env'):
        found.append(logged_out(agent))
    access = ask.decide(agent, ask.engine_name(), profile, cli=cli)
    if access.blocker:
        return found + [access.blocker]
    if access.mode == 'sandbox':
        said = _start_in_sandbox(agent, dict((profile or {}).get('env') or {}))
        if said:
            found.append(does_not_start(agent, 'in the Apptainer sandbox', said))
    elif 'version' in here and not here['version']:          # agents.detect started it: --version said nothing
        found.append(does_not_start(agent, 'on this server', f'{here.get("path", agent)} --version printed nothing'))
    return found


def _start_in_sandbox(agent, extra_env):
    """'' when the agent starts in the run's sandbox (`--version`, as hic ask would start it), else what it said."""
    from hicrun import config, sandbox
    from hicrun.setup import ask
    work = config.work().expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='.start-check-', dir=work))
    box = None
    try:
        inside = sandbox.agent_launch(agent)[1]
        wrap, host, box = ask.sandbox_command(folder, work, {**os.environ, **extra_env}, keep=list(extra_env),
                                              agent=agent)
        done = subprocess.run(wrap + inside + ['--version'], env=host, capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL)
        return '' if done.returncode == 0 else (done.stderr + done.stdout).strip() or f'exit {done.returncode}'
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return str(exc) or type(exc).__name__
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        if box:
            shutil.rmtree(box, ignore_errors=True)


# ---- after a run that ended at its start ------------------------------------------------------------------------------

LOGIN_REFUSED = ('Failed to authenticate', 'Invalid API key', 'OAuth token has expired', 'Please run /login',
                 'authentication_error', 'Not logged in', '401 Unauthorized', 'invalid_api_key')


def after_failure(agent, text, code, profile=None):
    """The blocker of a run that failed before any hic call: the provider refused the login (the agent's own words), the
    agent's program did not start (exit 126 or 127), or what a fresh check finds; None when none of these says why."""
    text = text or ''
    if agent in ('claude', 'codex') and any(words in text for words in LOGIN_REFUSED):
        return logged_out(agent, refused=True)
    if code in (126, 127):
        return does_not_start(agent, 'here', text or f'exit {code}')
    found = check(agent, profile) if agent in ('claude', 'codex') else []
    return found[0] if found else None


# ---- the models an agent can use here -------------------------------------------------------------------------------

_MODELS = {}
GATEWAY_ENV = {'claude': ('ANTHROPIC_BASE_URL', ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN')),
               'codex': ('OPENAI_BASE_URL', ('OPENAI_API_KEY',))}


def models(agent, profile=None, *, max_age=0):
    """The model ids `agent` can use here under `profile`, the profile's own model first, read from the agent and its
    configuration (no list is kept here): a profile's own gateway (a base URL in its env) when it answers /v1/models
    within seconds (when it does not, the profile's model only); else Codex's catalog (`codex debug models`: its config's model_catalog_json, or the models it
    ships with; the config's `model` first) and Claude Code's aliases as its --help names them. [] when nothing says;
    a full model id is always accepted besides."""
    profile = profile or {}
    key = (agent, profile.get('model') or '', tuple(sorted((profile.get('env') or {}).items())))
    hit = _MODELS.get(key)
    if hit and time.time() - hit[0] <= max_age:
        return hit[1]
    env = {**os.environ, **(profile.get('env') or {})}
    if (profile.get('env') or {}).get(GATEWAY_ENV.get(agent, ('',))[0]):     # its own gateway: its list, else its model
        found = _gateway_models(agent, profile['env']) or []
    else:
        found = _codex_models(env) if agent == 'codex' else _claude_aliases(env) if agent == 'claude' else []
    found = list(dict.fromkeys(([profile['model']] if profile.get('model') else []) + found))
    _MODELS[key] = (time.time(), found)
    return found


def _run(argv, env):
    try:
        done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ''
    return done.stdout if done.returncode == 0 else ''


def _codex_models(env):
    import json
    import re
    path = shutil.which('codex', path=env.get('PATH'))
    if not path:
        return []
    try:
        catalog = json.loads(_run([path, 'debug', 'models'], env) or '{}').get('models') or []
    except ValueError:
        catalog = []
    listed = [m['slug'] for m in catalog if isinstance(m, dict) and m.get('slug') and m.get('visibility', 'list') == 'list']
    conf = Path(env.get('CODEX_HOME') or Path.home() / '.codex') / 'config.toml'
    chosen = re.search(r'^model\s*=\s*"([^"]+)"', conf.read_text(errors='replace'), re.M) if conf.is_file() else None
    return list(dict.fromkeys(([chosen[1]] if chosen else []) + listed))


def _claude_aliases(env):
    """The aliases Claude Code's --help names for --model ('fable', 'opus', 'sonnet', ...): it has no listing command."""
    import re
    path = shutil.which('claude', path=env.get('PATH'))
    text = _run([path, '--help'], env) if path else ''
    part = re.search(r'--model <model>(.*?)(?=\n\s+-)', text, re.S)
    return re.findall(r"'([A-Za-z0-9][\w.\-\[\]]*)'", part[1]) if part else []


def _gateway_models(agent, env):
    """The ids a profile's own gateway lists at /v1/models (within 3 s), or None when the profile names none or it does
    not answer."""
    import json
    import urllib.request
    base_name, keys = GATEWAY_ENV.get(agent, ('', ()))
    base = (env.get(base_name) or '').rstrip('/')
    if not base:
        return None
    url = base + ('/models' if base.endswith('/v1') else '/v1/models')
    key = next((env[k] for k in keys if env.get(k)), '')
    headers = {'Authorization': f'Bearer {key}', 'x-api-key': key, 'anthropic-version': '2023-06-01'} if key else {}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=3) as reply:
            data = json.load(reply).get('data') or []
    except (OSError, ValueError, AttributeError):
        return None
    return [m['id'] for m in data if isinstance(m, dict) and m.get('id')] or None
