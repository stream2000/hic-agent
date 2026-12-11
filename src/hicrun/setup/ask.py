"""`hic ask "<question>"`: answer a question with a coding agent on this machine (Claude Code or Codex), without
opening its chat.

  hic ask "Do the compartments of the two samples differ?" --data ctrl.mcool treated.mcool
  hic ask "..." --data mydataset --agent codex --model gpt-6.2

hic ask is a thin layer: it starts the agent once with the question and shows its hic calls; the agent does the
work with `hic` (no loop, retry or planning of hic ask's own).

The agent starts non-interactively in its own session folder, <work>/sessions/<id>/, with a short prompt: the question,
where the data are, and to use `hic` (run `hic guide` first). hic writes its results to the work folder as for any call
(HICRUN_WORK is set to it). The screen shows each `hic` call as it starts and the run log line when it ends, not the raw
transcript; Ctrl-C stops the agent and marks the session stopped. At the end the folder is put in order and its
README.md written (hicrun.session_folder, which sets the folder's layout), and the answer is printed, with the commands
that show the session (`hic ui`) and export it (`hic export`) and the folder.

The session record, <work>/sessions/<id>/session.json (read by `hic ui` and `hic export`): id, question, agent,
agent_version, model, started, ended, status (running, done, failed, stopped), error (why it failed, when hic
caught it), pid and host (of the hic process that runs it: a `running` session whose process is gone reads as failed),
data, answer (answer.md), transcript (log/transcript.jsonl), call_attribution (session_id), calls (the call folders,
relative to the work folder), command (the agent's argv; the prompt went on stdin and is log/prompt.md), access,
own_code (the mode that ran), usage, cost_usd, exit_code, moved (what was put in place at the end), report.

What the agent may do (decide; the same rule for Claude Code and Codex): where Apptainer runs the jobs, it runs
anything, code of its own included, inside an Apptainer sandbox, as the evaluation runs it (hicrun.sandbox; see
sandbox_command for what it sees): Claude Code with its permission prompts skipped, Codex with full access and no
approvals. Where there is no such sandbox (Docker, Podman, a Mac), Claude Code edits in its session and work folders
and runs hic's analysis commands (agents.ANALYSIS_COMMANDS) and the reading commands ls, cat, head, tail, wc and grep
(anything else, `hic python` and scripts of its own included, is refused, and the prompt says so); Codex runs in its
own workspace sandbox with network and the hic folders writable, which Docker or Podman jobs start from; on an
Apptainer host where no sandbox starts, Codex is refused. A hic serve profile can say otherwise (`own_code:`). The
first lines of the run say which mode ran, and the session's `access` records it. When the run ends, however it
ends, the hic calls the agent left running are stopped (a rerun reuses their finished jobs). With no usable container
engine hic ask refuses before the agent starts. The prompt tells the agent to write only in its session folder, each
file in its place, and never to change the input files."""
import argparse
import getpass
import json
import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from hicrun import config, runlog, session_folder
from hicrun.setup import agents as agent_setup
from hicrun.setup import repo, say

HEADLESS = ('claude', 'codex')
PROFILE_HARNESSES = ('claude', 'codex', 'agy')     # hic serve profiles may also name agy (not chosen by auto)
CLAUDE_TOOLS = [*agent_setup.CLAUDE_RULES, 'Bash(ls *)', 'Bash(cat *)', 'Bash(head *)', 'Bash(tail *)', 'Bash(wc *)',
                'Bash(grep *)', 'Read', 'Glob', 'Grep', 'Write', 'Edit', 'TodoWrite',
                'Skill(hicagent)']      # the skill has allowed-tools, so loading it asks for approval otherwise
HIC_CALL = re.compile(r'(?:^|[\s;&|(\'"])(hic\s+[a-z][^;&|\n\'"]*|python3?\s+-c\s+.{0,40}hicrun[^\n]*)')


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def new_id():
    return datetime.now().strftime('%Y%m%d-%H%M%S-') + os.urandom(2).hex()


# ---- choosing the agent ---------------------------------------------------------------------------------------------

def choose_agent(wanted='auto', allow_agy=False):
    """The agent to run: the one named, else `agent:` of the config file, else the first logged-in of claude, codex.
    Returns the detect() entry and why it was chosen; raises SystemExit with what to do when there is none."""
    found = {a['name']: a for a in agent_setup.detect()}
    if wanted and wanted != 'auto':
        if wanted not in HEADLESS + (('agy',) if allow_agy else ()):
            raise SystemExit(f'hic ask runs {" or ".join(HEADLESS)}; for {wanted}, ask in its own chat (`hic setup '
                             'agents` installed the skill there)')
        if wanted not in found:
            raise SystemExit(f'hic ask: {wanted} is not on PATH')
        return found[wanted], 'asked for'
    preferred = str(config.config().get('agent') or '')
    order = ([preferred] if preferred in HEADLESS else []) + [n for n in HEADLESS if n != preferred]
    for name in order:
        if name in found and found[name]['logged_in']:
            return found[name], ('the config file\'s agent' if name == preferred else 'the first logged in')
    if any(n in found for n in HEADLESS):
        hints = '; '.join(f'{n}: {found[n]["login_command"]}' for n in HEADLESS if n in found)
        raise SystemExit(f'hic ask: no agent is logged in ({hints}); or name one with --agent')
    raise SystemExit('hic ask: neither Claude Code (claude) nor Codex (codex) is on PATH; install one, then run '
                     '`hic setup agents`')


# ---- data -----------------------------------------------------------------------------------------------------------

def resolve_data(items, session_id, out=say):
    """(dataset names, [(label, path)], [path]) for the --data items: registered dataset names are used as they are;
    map files (path, or condition=path) and folders of them become one dataset, ask-<session id>, registered by hicrun.register (assembly
    and resolutions read from the files; a file without a condition gets its stem); any other file or folder (a sample
    sheet, a gene list, a folder of tables) is a side file, handed to the agent read-only and named in its prompt."""
    from hicrun import data
    from hicrun.register import MAP_SUFFIXES, maps_under
    names, files, side = [], [], []
    registered = data.datasets() if items else {}
    for item in items:
        if item in registered:
            names.append(item)
            continue
        label, sep, path = item.partition('=')
        label, p = (label, Path(path).expanduser()) if sep else ('', Path(item).expanduser())
        if not p.exists():
            raise SystemExit(f'hic ask: --data {item}: not a registered dataset ({", ".join(registered) or "none"}) '
                             'and not a file')
        if p.is_dir() and maps_under(p)[0]:           # a folder of maps: hic register takes it (the maps, one a sample)
            files.append(('', str(p.resolve())))
            continue
        if p.is_dir() or not p.name.endswith(MAP_SUFFIXES):
            side.append(str(p.resolve()))
            continue
        files.append((label, str(p.resolve())))
    if files:
        from hicrun import register
        name = f'ask-{session_id}'
        target = register.register(name, [f for _, f in files], None, {f: label for label, f in files if label})
        out(f'  registered {len(files)} file(s) as dataset {name}: {target}')
        names.append(name)
    return names, files, side


# ---- the prompt and the agent's command -----------------------------------------------------------------------------

NO_OWN_CODE = f'''
In this run only hic's analysis commands ({", ".join(agent_setup.ANALYSIS_COMMANDS)}) and ls, cat, head, tail, wc and
grep run; `hic python`, other programs and scripts of your own are refused.'''
SANDBOX_CODE = '''
Code of your own (a figure, a table) runs too: this run is a sandbox that sees this folder, the work folder, the
registered maps, the references and the analysis images. A file on this machine is visible here only when it is
registered or was given with the question; `hic register` works here for a public URL (downloaded once). Its own
Python has no numpy, pandas or matplotlib: run such a script in one of the images in {images}
(`apptainer exec <image>.sif <command>`).{python}'''


def image_python():
    """The sentence that names the image Python with numpy, pandas and matplotlib (the main analysis image, or its
    light stand-in, as images.yaml records its `python`), as the evaluation's prompt names it; '' when not here."""
    from hicrun import catalog, fetch
    name = fetch.substitute(None, 'custardpy-3.6.1')[0]
    record = catalog.images().get(name) or {}
    sif = config.images() / str(record.get('local') or '')
    if not record.get('python') or not record.get('local') or not sif.is_file():
        return ''
    return f' In {sif.name}, the Python with numpy, pandas and matplotlib is `{record["python"]}`.'


def prompt_text(question, datasets, files, work, folder, own_code='', side=()):
    """The agent's prompt; `own_code` is the paragraph of its access (Access.prompt); `side` the files the user gave
    that are not contact maps."""
    if datasets:
        listed = ', '.join(f'`{n}`' for n in datasets)
        where = f'The data: dataset {listed} (registered; `hic samples <dataset>` shows its samples and files).'
        if files:
            where += ' It holds the files the user gave: ' + ', '.join(p for _, p in files) + '.'
    else:
        where = 'No data were named: `hic datasets` lists the registered datasets.'
    if side:
        where += (' The user also gave these files, which are not contact maps (read them; they are read-only): '
                  + ', '.join(side) + '.')
    return f'''{question}

{where}

Use the `hic` command (HiCAgent: verified Hi-C analyses) for the analysis. Run `hic guide` first and read it whole;
then find the analysis: `hic list` → `hic describe <name>` → `hic describe <name> --detail`, and run it with
`hic query`, `hic measure` or `hic compare`. Read each call's page (its RESULT.md, which the call prints when it ends)
whole too: do not cut it or a hic command's output with head, tail or grep, as its problems, choices and readings
are spread over the whole page. A call that outlasts your shell call: start it with your shell tool's
background mode and its longest timeout (not a trailing `&`, which is refused here), then `hic wait` (a line when the
call moves on; run it again until the call ends).
hic writes its results and its run log to {work} (RUNLOG.md, PROBLEMS.md). Write files of your own only in this
folder ({folder}), each in its place: scripts in scripts/, figures in figures/, tables in tables/ (the folder's README.md,
which hic writes when the run ends, lists them); never change the input files.{
own_code.format(images=config.images(), python=image_python()) if '{python}' in own_code else own_code}

End with your answer to the question: the conclusion, the numbers it rests on (from the call pages, with the
problems the calls reported that touch it), and what the data cannot tell.
'''


def engine_name():
    from hicrun.setup import doctor
    return doctor.engine_info().get('name', '')


OWN_CODE = ('sandbox', 'off', 'host')      # a profile's own_code, and the mode a run records
NO_SANDBOX = 'no sandbox here'


@dataclass(frozen=True)
class Access:
    """How a headless run's agent runs code of its own: the mode, the run's `access:` line, the prompt's paragraph,
    and why it cannot start here (a hicrun.setup.start.Blocker, None when it can; `refusal` is its text)."""
    mode: str
    note: str
    prompt: str = ''
    blocker: object = None

    @property
    def refusal(self):
        return self.blocker.say() if self.blocker else ''


def decide(agent, eng, profile=None, cli=False):
    """The Access of a headless run, one rule for Claude Code and Codex (the module text): 'sandbox' where Apptainer
    runs the jobs and the sandbox starts; 'host' only when a profile says own_code: host; else 'off', with the reason
    (no sandbox here, or the profile's own_code: off). The run's first lines, `hic doctor` and hic serve read it."""
    from hicrun import sandbox
    from hicrun.setup import start
    asked = (profile or {}).get('own_code') or 'sandbox'
    if not eng:
        return Access('off', '', blocker=start.no_engine())
    if agent == 'agy':
        return Access('off', 'accept-edits mode in its own sandbox; hic calls under its own approval')
    if asked == 'sandbox' and eng == 'apptainer' and sandbox.available():
        return Access('sandbox', 'own code on, in an Apptainer sandbox (it sees the session and work folders, the '
                      'registered maps, the references and the images); no permission prompts or approvals inside it',
                      SANDBOX_CODE)
    if asked == 'host':
        return Access('host', 'own code on with no sandbox (own_code: host in the profile); no permission prompts')
    why = 'own_code: off in the profile' if asked == 'off' else NO_SANDBOX
    if agent == 'claude':
        return Access('off', f'own code off ({why}): hic\'s analysis and reading commands only, edits in the session and '
                      'work folders', NO_OWN_CODE)
    blocker = None
    if eng not in ('docker', 'podman'):
        from hicrun.setup.doctor import codex_sandbox_starts
        blocker = start.codex_without_sandbox(asked, codex_sandbox_starts() if asked == 'off' else None, cli)
    return Access('off', f'own code off ({why}): Codex in its own workspace sandbox, with network and the hic folders '
                  'writable', blocker=blocker)


def agent_command(agent, binary, folder, work, model=None, mode='off'):
    """The agent's argv from its binary (the prompt on stdin; agy's as -p): the harnesses differ only here. In a
    sandbox or on the host, as eval/run.py launches them; off, Claude Code's allowed tools or Codex's own sandbox."""
    free = mode in ('sandbox', 'host')
    binary = list(binary) if isinstance(binary, (list, tuple)) else [binary]     # a program, or node and its script
    if agent == 'claude':
        argv = [*binary, '-p', '--output-format', 'stream-json', '--verbose'] + (
            ['--dangerously-skip-permissions'] if free else
            ['--add-dir', str(work), '--permission-mode', 'acceptEdits', '--permission-prompts', 'none',
             '--allowedTools', *CLAUDE_TOOLS])
        return argv + (['--model', model] if model else [])
    if agent == 'agy':       # experimental: only the final result event is read (see Follower)
        return [*binary, '--output-format', 'stream-json', '--add-dir', str(work), '--mode', 'accept-edits',
                '--sandbox'] + (['--model', model] if model else [])
    argv = [*binary, 'exec', '--json', '--skip-git-repo-check', '--color', 'never', '-C', str(folder),
            '-o', str(folder / 'answer.md'), '-c', 'approval_policy="never"']
    if free:
        argv += ['--sandbox', 'danger-full-access']
    else:
        argv += ['--sandbox', 'workspace-write', '-c', 'sandbox_workspace_write.network_access=true']
        for f in (work, config.images(), config.references()):
            Path(f).mkdir(parents=True, exist_ok=True)
            argv += ['--add-dir', str(f)]
    return argv + (['-m', model] if model else []) + ['-']


# ---- the sandbox of the agent's own code -------------------------------------------------------------------------

PASS_ENV = ('HICRUN_', 'ANTHROPIC_', 'OPENAI_', 'BASH_')     # and the profile's own env keys (sandbox_command `keep`)
PROXIES = ('HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy', 'no_proxy')
CONFIG_INSIDE = '/opt/hicrun-config'


def _map_files(registry_file):
    """The files a registration names (maps, feature files, tables), as written there (absolute, or relative to the
    registration's folder) -> the file on disk."""
    import yaml
    found = {}

    def walk(value):
        if isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
        elif isinstance(value, str) and ('/' in value or '.' in value) and '\n' not in value and len(value) < 4096:
            path = Path(value).expanduser()
            path = path if path.is_absolute() else registry_file.parent / path
            try:
                if path.is_file():
                    found[str(path.absolute())] = path.resolve()
            except OSError:
                pass
    try:
        walk(yaml.safe_load(registry_file.read_text()))
    except (OSError, ValueError, yaml.YAMLError):
        pass
    return found


def sandbox_command(folder, work, env, keep=(), agent='claude', side=()):
    """(argv, host env, box) that run the agent (Claude Code or Codex) in an Apptainer sandbox (hicrun.sandbox, the evaluation's). It sees,
    read-write, the work folder (the session folder is in it), the images and the references (an image or a reference
    a job first needs is fetched or built there), the registry folders and the download folder (config.data()), so the
    agent registers maps as an agent with a shell does; read-only, hic's checkout and Python, the asset set, the
    heavy-job store and cache, every file a registration names and the side files given with the question (`side`:
    files and folders that are not contact maps). Its home and /tmp are folders of `box`, a private
    temporary folder (0700) removed when the run ends. The processes inside keep the host's process ids, so the run's
    calls can be stopped from outside (hicrun.detach). Its login and config files (sandbox.agent_binds; Codex's from
    the CODEX_HOME of `env`, a profile's own, else the user's) are bound in its home. `env`: the environment `hic ask`
    gives the agent; only its hic, provider (Anthropic, OpenAI) and shell-timeout variables, the proxies and the
    profile's own keys (`keep`) go in, with a config file of this run's settings (and a copy of the settings database)
    in place of the user's. Append the agent's argv (agent_command, mode 'sandbox')."""
    import tempfile
    box = Path(tempfile.mkdtemp(prefix='hic-sandbox-'))
    try:
        return _sandbox_in(box, folder, work, env, keep, agent, side)
    except BaseException:
        import shutil
        shutil.rmtree(box, ignore_errors=True)        # nothing is left in /tmp by a sandbox that could not be made
        raise


def _sandbox_in(box, folder, work, env, keep, agent, side=()):
    import yaml
    from hicrun import data, sandbox, settings
    home, tmp, var_tmp, root = box / 'home', box / 'tmp', box / 'var-tmp', box / 'rootfs'
    for place in (home, tmp, var_tmp):
        place.mkdir(parents=True, exist_ok=True)
    own, logins, _ = sandbox.agent_binds(agent, home, env=env)
    binds = sandbox.host_binds() + own + [(work, str(work), 'rw'), (home, '/home/agent', 'rw'), (tmp, '/tmp', 'rw'),
                                          (var_tmp, '/var/tmp', 'rw')]
    binds += logins + sandbox.engine_binds()
    seen = {str(work)}

    def add(target, source=None, mode='ro'):
        target = str(target)
        source = Path(source or target).resolve()
        if target in seen or any(target.startswith(t.rstrip('/') + '/') for t in seen):
            # under a folder already bound: reachable there, unless it is a link whose file lies outside that
            # folder (a map linked from another disk): that file is bound at its own path, where the link points
            if not source.exists() or any(str(source) == t or str(source).startswith(t.rstrip('/') + '/')
                                          for t in seen):
                return
            target = str(source)
        if source.exists():
            seen.add(target)
            binds.append((source, target, mode))
    add(repo())
    add('/etc/localtime')            # the records' times in the host's zone
    if not sys.prefix.startswith('/usr'):
        add(sys.prefix)
    paths = {'HICRUN_ASSETS': Path(env.get('HICRUN_ASSETS') or config.assets()).expanduser().absolute(),
             'HICRUN_IMAGES': config.images().expanduser().absolute(),
             'HICRUN_REFERENCES': config.references().expanduser().absolute()}
    paths['HICRUN_DATA'] = config.data().absolute()
    for value in (paths['HICRUN_IMAGES'], paths['HICRUN_REFERENCES'], paths['HICRUN_DATA']):
        value.mkdir(parents=True, exist_ok=True)       # written on first need: an image, a reference, a download
        add(value, mode='rw')
    folders = list(paths.values()) + [Path(v).expanduser().absolute() for v in (config.heavy_store(), config.cache()) if v]
    for value in folders:
        add(value)
    for value in folders:        # an image or a reference linked from another disk: its target, at its own path
        for place, dirs, files in os.walk(value):
            for name in dirs + files:
                link = Path(place) / name
                if link.is_symlink() and link.exists() and not link.resolve().is_relative_to(value.resolve()):
                    add(link.resolve())
                    pointed = Path(place) / os.readlink(link)     # a link to a link: its own target path too
                    if pointed != link.resolve():
                        add(pointed, link.resolve())
    roots = [r.expanduser().absolute() for r in config.registry_roots()]
    for root_path in roots:
        if root_path.suffix not in ('.yaml', '.yml'):
            root_path.mkdir(parents=True, exist_ok=True)     # hic register writes here
        add(root_path, mode='rw')
    for registry_file in data._registry_files():
        for target, source in _map_files(registry_file).items():
            add(target, source)
    for path in side:
        add(path)
    sandbox.build(root, binds)
    conf = root / CONFIG_INSIDE.lstrip('/')
    conf.mkdir(parents=True, exist_ok=True)
    values = {k: (str(v) if isinstance(v, Path) else v) for k, v in config.config().items()}
    (conf / 'config.yaml').write_text(yaml.safe_dump(values, sort_keys=True))
    if settings.db_path().is_file():
        import shutil
        shutil.copy2(settings.db_path(), conf / 'settings.db')
    data_roots = sorted({'/' + Path(t).parts[1] for _, t, _ in binds[len(sandbox.host_binds()):]
                         if t.startswith('/') and Path(t).parts[1] not in ('usr', 'etc', 'opt', 'dev', 'tmp', 'var')
                         and t != '/home/agent' and not t.startswith('/home/agent/')})
    inner = {k: v for k, v in env.items() if k.startswith(PASS_ENV) or k in PROXIES or k in keep}
    inner.update({k: str(v) for k, v in paths.items()})
    inner.update({'HICRUN_WORK': str(work), 'HICRUN_CONFIG': f'{CONFIG_INSIDE}/config.yaml',
                  'HICRUN_REGISTRY': os.pathsep.join(map(str, roots)), 'HICRUN_PYTHON': sys.executable,
                  **({'CODEX_HOME': '/home/agent/.codex'} if agent == 'codex' else {}),
                  'HOME': '/home/agent', 'USER': 'agent', 'SHELL': '/bin/bash', 'LANG': 'C.UTF-8', 'TMPDIR': '/tmp',
                  'PATH': f'/home/agent/.local/bin:/opt/agent:{repo() / "bin"}:/usr/bin:/bin',
                  'SSL_CERT_FILE': str(sandbox.CA_FILE), 'GIT_CONFIG_NOSYSTEM': '1',
                  'APPTAINER_NO_MOUNT': 'bind-paths', 'APPTAINER_CACHEDIR': '/tmp/apptainer-cache',
                  'APPTAINER_TMPDIR': '/tmp', 'APPTAINER_BIND': ','.join([str(work), *data_roots])})
    argv = sandbox.command(root, binds, [f'{k}={v}' for k, v in inner.items()], str(folder), gpu=bool(config.gpu()),
                           own_pids=False)
    host = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': os.environ.get('HOME', ''),
            'APPTAINER_TMPDIR': str(tmp), 'XDG_RUNTIME_DIR': os.environ.get('XDG_RUNTIME_DIR', ''),
            'DBUS_SESSION_BUS_ADDRESS': os.environ.get('DBUS_SESSION_BUS_ADDRESS', '')}
    return argv, host, box


# ---- following the agent --------------------------------------------------------------------------------------------

def hic_call(command):
    """The `hic ...` parts of a shell command ('; ' between them), or None."""
    found = [' '.join(m.split()) for m in HIC_CALL.findall(command or '')]
    return '; '.join(found)[:140] if found else None


class Follower:
    """Reads the agent's JSON event stream: keeps the transcript, prints each hic call as it starts and the run log
    lines added when it ends, and collects the final answer, usage, cost and model."""

    def __init__(self, agent, work, runlog_from, session_id, out=say):
        self.agent, self.work, self.out = agent, Path(work), out
        self.t0 = time.time()
        self.seen_lines = runlog_from - 1
        self.session_id = session_id
        self.open = {}          # tool call id -> (hic command, start time)
        self.hic_calls = 0
        self.final, self.usage, self.cost, self.model = '', {}, None, ''

    def _clock(self):
        s = int(time.time() - self.t0)
        return f'[{s // 60:02d}:{s % 60:02d}]'

    def runlog_news(self):
        lines = runlog_lines(self.work)
        news = lines[self.seen_lines:]
        self.seen_lines = len(lines)
        tagged = {row['call'] for row in session_calls(self.work, self.session_id)}
        return [line for line in news if (match := runlog.NUMBER.match(line)) and int(match[1]) in tagged]

    def started(self, key, command):
        call = hic_call(command)
        if call:
            self.hic_calls += 1
            self.open[key] = call
            self.out(f'  {self._clock()} {call}')

    def ended(self, key, ok=True):
        if self.open.pop(key, None) is None:
            return
        for line in self.runlog_news() or ([] if ok else ['failed']):
            self.out(f'           -> {line[:160]}')

    def event(self, ev):
        kind = ev.get('type')
        if self.agent == 'agy':
            if ev.get('event') == 'result':
                result = ev.get('result') or {}
                self.final = result.get('response') or self.final
                self.usage = result.get('usage') or {}
            return
        if self.agent == 'codex':
            item = ev.get('item') or {}
            if item.get('type') == 'command_execution':
                if kind == 'item.started':
                    self.started(item.get('id'), item.get('command', ''))
                elif kind == 'item.completed':
                    if item.get('id') not in self.open and item.get('id') is not None:
                        self.started(item.get('id'), item.get('command', ''))   # no started event was sent
                    code = item.get('exit_code')     # `hic wait` exits 3 while the call still runs: not a failure
                    self.ended(item.get('id'), code == 0 or code == 3 and 'hic wait' in self.open.get(item.get('id'), ''))
            elif kind == 'item.completed' and item.get('type') == 'agent_message':
                self.final = item.get('text', '') or self.final
            elif kind == 'turn.completed':
                self.usage = ev.get('usage') or self.usage
            return
        if kind == 'system' and ev.get('subtype') == 'init':
            self.model = ev.get('model', '')
        message = ev.get('message')     # a dict on assistant and user events; a plain string on some system events
        for block in (message.get('content') if isinstance(message, dict) else None) or []:
            if not isinstance(block, dict):
                continue
            if block.get('type') == 'tool_use' and block.get('name') == 'Bash':
                self.started(block.get('id'), (block.get('input') or {}).get('command', ''))
            elif block.get('type') == 'tool_result':
                self.ended(block.get('tool_use_id'), not block.get('is_error'))
        if kind == 'result':
            self.final = ev.get('result') or ''
            self.usage = ev.get('usage') or {}
            self.cost = ev.get('total_cost_usd')


def runlog_lines(work):
    p = runlog.path(work)
    return p.read_text().splitlines() if p.is_file() else []


def session_calls(work, session_id):
    return [row for row in runlog.calls_of(work) if row.get('session_id') == session_id]


def session_folders(work, session_id):
    return [str(Path(row['result']).parent.relative_to(work)) for row in session_calls(work, session_id)
            if Path(row['result']).name == 'RESULT.md' and Path(row['result']).is_relative_to(work)]


# ---- the session ----------------------------------------------------------------------------------------------------

def write_session(folder, record):
    tmp = folder / 'session.json.tmp'
    tmp.write_text(json.dumps(record, indent=2, ensure_ascii=False) + '\n')
    tmp.replace(folder / 'session.json')


def ask(question, agent='auto', data_items=(), model=None, out=say, *, session=None, profile=None,
        via='cli'):
    """Run one question to its end and return the session record. `session` is the id of a session hic serve queued (its
    folder and spec exist; the run takes it over); `profile` is the {name, harness, model, env} it runs under (env is
    handed to the agent and never recorded); `via` says where the question came from (cli, web, mcp)."""
    work = config.work().expanduser().resolve()
    chosen, why = choose_agent(agent, allow_agy=profile is not None)
    eng = engine_name()
    access = decide(chosen['name'], eng, profile, cli=profile is None)
    from hicrun.setup import start
    # before anything starts: what decide refuses, the agent's own login and one start of it as the run would start it
    blockers = [access.blocker] if access.blocker else start.check(
        chosen['name'], profile, max_age=300, cli=profile is None) if chosen['name'] in ('claude', 'codex') else []
    if blockers:
        raise start.Blocked(blockers, start.THEN_ASK if profile is None else start.THEN_RUN_AGAIN,
                            'hic ask: ' if profile is None else '')
    work.mkdir(parents=True, exist_ok=True)
    if session:
        sid = session
        folder = work / 'sessions' / sid
        prior = json.loads((folder / 'session.json').read_text())
    else:
        sid = new_id()
        folder = work / 'sessions' / sid
        folder.mkdir(parents=True)
        prior = {}
    out(f'hic ask: {chosen["name"]} {chosen["version"]} ({why}; {chosen["logged_in"] or "login not found"})')
    out(f'  session {sid}: {folder} (its README says what is where when the run ends)')
    datasets, files, side = resolve_data(list(data_items), sid, out=out)
    prompt = prompt_text(question, datasets, files, work, folder, access.prompt, side)
    fixed = (prior.get('spec') or {}).get('parameters') or []
    if fixed:       # only a run with parameters fixed at submit says so; every other prompt is unchanged
        prompt += ('\nFixed for this run by the person who asked (hic applies them to every call that does not give '
                   'the parameter; do not change them): '
                   + '; '.join(f'{p["target"]}.{p["param"]}={p["value"]}' for p in fixed) + '.\n')
    session_folder.log(folder, 'prompt.md').write_text(prompt)
    from hicrun import sandbox
    binary = sandbox.agent_launch(chosen['name'])[1] if access.mode == 'sandbox' else [chosen['path']]
    argv = agent_command(chosen['name'], binary, folder, work, model, access.mode)
    out(f'  access: {access.note}')
    first = len(runlog_lines(work)) + 1
    spec = prior.get('spec') or {
        'question': question, 'data': list(data_items),
        'profile': {'name': (profile or {}).get('name') or chosen['name'], 'harness': chosen['name'],
                    'model': model or ''},
        'assets': {'ref': 'default'}, 'parameters': [], 'submitted_by': getpass.getuser(), 'via': via}
    record = {'id': sid, 'question': question, 'agent': chosen['name'], 'agent_version': chosen['version'],
              'mode': 'interactive', 'spec': spec, 'queued_at': prior.get('queued_at'),
              'model': model or '', 'started': now(), 'ended': None, 'status': 'running',
              'pid': os.getpid(), 'host': os.uname().nodename,
              'data': datasets + [p for _, p in files] + side, 'answer': 'answer.md', 'transcript': 'log/transcript.jsonl',
              'call_attribution': 'session_id', 'calls': [], 'command': argv, 'access': access.note, 'own_code': access.mode,
              'usage': {}, 'cost_usd': None, 'exit_code': None}
    write_session(folder, record)
    # Claude Code stops a shell call at 2 minutes unless the agent asks for more, a call it put in the background too
    # (12-10: an analysis started in the background without a timeout was stopped at the 10 minutes this default once
    # was, and run again): 2 hours by default and at most; `hic wait` returns within its own --max (9 minutes)
    env = {'BASH_DEFAULT_TIMEOUT_MS': '7200000', 'BASH_MAX_TIMEOUT_MS': '7200000', **os.environ,
           **((profile or {}).get('env') or {}), 'HICRUN_MODE': 'interactive',
           'HICRUN_WORK': str(work), runlog.SESSION_ENV: sid, 'HICRUN_PYTHON': sys.executable,
           'PATH': f'{repo() / "bin"}{os.pathsep}{os.environ.get("PATH", "")}'}
    version = spec.get('assets') or {}
    if version.get('ref') not in (None, 'default') and version.get('sha'):
        from hicrun.serve import assets as asset_versions
        env['HICRUN_ASSETS'] = str(asset_versions.snapshot(version['sha']))
    if fixed:
        env['HICRUN_JOB_PARAMS'] = json.dumps([{**p, 'by': spec.get('submitted_by') or getpass.getuser(),
                                                'at': (record.get('queued_at') or now())[:10]} for p in fixed])
    box = None
    if access.mode == 'sandbox':        # the agent's argv runs inside; the agent's own environment goes in with it
        wrap, env, box = sandbox_command(folder, work, env, keep=list((profile or {}).get('env') or {}),
                                         agent=chosen['name'], side=side)
        argv = wrap + argv
    follower = Follower(chosen['name'], work, first, sid, out=out)
    out('  working (Ctrl-C stops the agent); each hic call is shown as it starts:')
    status = 'failed'
    # a closed terminal (SIGHUP) or `kill` (SIGTERM) stops the agent like Ctrl-C: without this the agent ran on as an
    # orphan in its own session and the record said `running` for ever
    previous = {s: signal.signal(s, _interrupt) for s in (signal.SIGTERM, signal.SIGHUP)}
    stderr = session_folder.log(folder, 'agent.stderr')
    with open(session_folder.log(folder, 'transcript.jsonl'), 'w') as transcript, open(stderr, 'w') as err:
        if chosen['name'] == 'agy':
            argv = argv + ['-p', prompt]
        proc = subprocess.Popen(argv, cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                                text=True, start_new_session=True)
        try:
            if chosen['name'] != 'agy':
                proc.stdin.write(prompt)
            proc.stdin.close()
            for raw in proc.stdout:
                transcript.write(raw)
                transcript.flush()
                try:
                    follower.event(json.loads(raw))
                except ValueError:
                    continue
            proc.wait()
            status = 'done' if proc.returncode == 0 else 'failed'
        except KeyboardInterrupt:
            out('\n  stopping the agent ...')
            _stop(proc)
            status = 'stopped'
        except BaseException as exc:
            _stop(proc)
            record.update(ended=now(), status='failed', error=str(exc) or type(exc).__name__)
            write_session(folder, record)
            raise
        finally:
            # A call runs in a process of its own (hicrun.detach), so one the agent left running outlives it. When the
            # run ends, however it ends, nobody reads such a call: it is stopped here, before the sandbox it runs in
            # is removed (a rerun of the same command reuses its finished jobs).
            from hicrun import detach
            left = detach.stop(sid, work)
            if left:
                record['stopped_calls'] = left
                out(f'  stopped the call(s) still running when the agent ended: {", ".join(left)}')
            if box is not None:
                import shutil
                shutil.rmtree(box, ignore_errors=True)
    for s, handler in previous.items():
        signal.signal(s, handler)
    answer = folder / 'answer.md'
    if follower.final and (not answer.is_file() or not answer.read_text().strip()):
        answer.write_text(follower.final.rstrip() + '\n')
    if status == 'done' and not (answer.is_file() and answer.read_text().strip()):
        status = 'failed'
    tail = stderr.read_text(errors='replace').strip().splitlines()[-5:] if stderr.is_file() else []
    if status == 'failed':     # what the Session page shows later: the exit and the agent's last lines on stderr
        record['error'] = ((f'the agent exited with {proc.returncode}' if proc.returncode
                            else 'the agent ended without an answer') + (': ' + ' / '.join(tail) if tail else ''))
    if status == 'failed' and not follower.hic_calls:      # it ended at its start: what the person does, if it says
        from hicrun.setup import start
        said = (stderr.read_text(errors='replace') if stderr.is_file() else '') + '\n'.join(
            session_folder.log(folder, 'transcript.jsonl').read_text(errors='replace').splitlines()[-20:])
        blocker = start.after_failure(chosen['name'], said, proc.returncode, profile)
        if blocker:
            record['needs_action'] = start.records([blocker])
            if follower.final and answer.is_file() and answer.read_text().strip() == follower.final.strip():
                answer.unlink()          # the agent's error result, written above as if it were the answer
            out('  needs action: ' + blocker.say(start.THEN_ASK if profile is None else start.THEN_RUN_AGAIN))
    record.update({'ended': now(), 'status': status, 'calls': session_folders(work, sid),
                   'usage': follower.usage, 'cost_usd': follower.cost, 'exit_code': proc.returncode,
                   'model': model or follower.model or ''})
    write_session(folder, record)
    record = session_folder.finish(work, sid, tidy_up=True, report=True, out=out)
    out(f'  {status}: {follower.hic_calls} hic command(s); {len(record["calls"])} call(s) in {runlog.path(work)}')
    if answer.is_file() and answer.read_text().strip():
        out('\n' + answer.read_text().rstrip() + '\n')
    elif status == 'failed':
        out('  the agent gave no answer' + (':\n    ' + '\n    '.join(tail) if tail else ''))
    out(f'See it: hic ui      Export it: hic export {sid} <folder>')
    out(f'Session folder: {folder} (its README says what is where)')
    return record


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def _stop(proc):
    for sig in (signal.SIGINT, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
            proc.wait(10)
            return
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            continue


def main(argv=None):
    p = argparse.ArgumentParser(prog='hic ask', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('question', nargs='?')
    p.add_argument('--agent', default='auto', help='auto (default), claude or codex')
    p.add_argument('--run-session', metavar='ID', help=argparse.SUPPRESS)      # hic serve starts a queued session
    p.add_argument('--data', nargs='+', default=[], metavar='DATA',
                   help='registered dataset names, or map files (path or condition=path); files become one dataset')
    p.add_argument('--model', help='the agent\'s model (its own names)')
    args = p.parse_args(argv)
    if args.run_session:
        from hicrun.serve import jobs
        record = jobs.run_queued(args.run_session)
        return {'done': 0, 'stopped': 130}.get(record['status'], 1)
    if not args.question:
        p.error('give the question')
    record = ask(args.question, args.agent, args.data, args.model)
    return {'done': 0, 'stopped': 130}.get(record['status'], 1)


if __name__ == '__main__':
    sys.exit(main())
