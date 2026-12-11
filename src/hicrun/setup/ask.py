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

What the agent may do (decide; the same rule for Claude Code and Codex): it runs as the person's own agent on this
machine does, with their files, PATH, tools, Python and network: Claude Code with its permission prompts skipped, Codex
with full access and no approvals. A hic serve profile can say `own_code: off`: Claude Code then edits in its session
and work folders and runs hic's analysis commands (agents.ANALYSIS_COMMANDS) and the reading commands ls, cat, head,
tail, wc and grep (anything else, `hic python` and scripts of its own included, is refused, and the prompt says so);
Codex runs in its own workspace sandbox with network and the hic folders writable, and hic's analysis commands outside
it (the allow rules hic setup agents writes), so jobs start under any engine; where its sandbox cannot start (no user
namespaces) it is refused. The first lines of the run say which mode ran, and the session's `access`
records it. When the run ends, however it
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
    map files (path, or condition=path) and folders of them become one dataset: the registered dataset of exactly these
    maps when there is one (conditions given again update it), else a new one named after their folder or common stem
    (register.readable_name), registered by hicrun.register (assembly and resolutions read from the files; a file
    without a condition gets its stem); any other file or folder (a sample sheet, a gene list, a folder of tables) is a
    side file, handed to the agent read-only and named in its prompt."""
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
        maps = register.expand([f for _, f in files], lambda line: out(f'  {line}'))
        labels = {f: label for label, f in files if label}
        name = register.registered_as(maps)
        if name and not labels:
            out(f'  these {len(maps)} map(s) are registered already as dataset {name}: using it')
        else:
            reused = bool(name)
            name = name or register.readable_name(maps, f'maps-{session_id}')
            target = register.register(name, maps, None, labels)
            out(f'  {"updated" if reused else "registered"} {len(maps)} map(s) as dataset {name}: {target}')
        names.append(name)
    return names, files, side


# ---- the prompt and the agent's command -----------------------------------------------------------------------------

NO_OWN_CODE = f'''
In this run only hic's analysis commands ({", ".join(agent_setup.ANALYSIS_COMMANDS)}) and ls, cat, head, tail, wc and
grep run; `hic python`, other programs and scripts of your own are refused.'''
def prompt_text(question, datasets, files, work, folder, own_code='', side=(), run='interactive', hand_over=False):
    """The agent's prompt; `own_code` is the paragraph of its access (Access.prompt); `side` the files the user gave
    that are not contact maps; `run` (RUNS) words its last line; `hand_over`: hic serve takes long waits over
    (serve_resume_on_wait), so the agent ends its turn when hic wait says so instead of running it again."""
    if datasets:
        listed = ', '.join(f'`{n}`' for n in datasets)
        where = f'The data: dataset {listed} (registered; `hic samples <dataset>` shows its samples and files).'
        if files:
            where += ' It holds the files the user gave: ' + ', '.join(p for _, p in files) + '.'
    else:
        where = 'No data were named: `hic datasets` lists the registered datasets.'
    if side:
        where += (' The user also gave these files, which are not contact maps: '
                  + ', '.join(side) + '.')
    return f'''{question}

{where}

Use the `hic` command (HiCAgent: verified Hi-C analyses) for the analysis. Run `hic guide` first and read it whole;
then find the analysis: `hic list` → `hic describe <name>` → `hic describe <name> --detail`, and run it with
`hic query`, `hic measure` or `hic compare`. Read each call's page (its RESULT.md, which the call prints when it ends)
whole too: do not cut it or a hic command's output with head, tail or grep, as its problems, choices and readings
are spread over the whole page. A call that outlasts your shell call: start it with your shell tool's
background mode and its longest timeout (not a trailing `&`, which is refused here), and start every other call the
question needs that does not depend on its result the same way, all at once; then run one `hic wait` for all of
them{WAITS[hand_over]}
hic writes its results and its run log to {work} (RUNLOG.md, PROBLEMS.md). Write files of your own only in this
folder ({folder}), each in its place: scripts in scripts/, figures in figures/, tables in tables/ (the folder's README.md,
which hic writes when the run ends, lists them); never change the input files.{
own_code}

{ENDS[run]}
'''


WAITS = {False: ' (a line when a call moves on; run it again until the calls end).',
         True: '. Here hic serve takes long waits over: start long work as `hic query`, `hic measure` or `hic compare` '
               'calls this way, not inside a script of your own, as only those run on while your turn is over. When '
               '`hic wait` says hic serve takes this wait over, that completes this step of the task. End your turn '
               'then, as it says; the task goes on in this conversation, which resumes with the calls\' results when '
               'they end.'}
RUNS = ('interactive', 'headless')       # how a question is run: the person comes back, or it runs to the end
FIGURES_LINE = '''
A person reads the answer: beside the library's figures, draw the figures that help a reader see the result (in
figures/) and show them in your answer.
'''
HEADLESS_LINE = '''
This run is headless: nobody answers until it ends. Where the guide says to ask the user and neither the question nor
the data settle it, take the reasonable default, write the assumption under "What it depends on" in your answer, and go
on without asking.
'''
ENDS = {'interactive': 'End with your answer to the question, written as `hic session answer --help` says (run it '
                       'once): the conclusion first,\nthe figure it rests on, what was done, what it depends on, each '
                       'number citing its call.',
        'headless': 'End with your answer to the question, written as `hic session answer --help` says for a headless '
                    'run (run it once):\nthe conclusion first, then how the analysis went step by step, then what it '
                    'depends on, each number citing its call.'}


def run_lines(run, replies):
    """What the prompt adds for how the question runs: interactive, the reader's figures and, where the person's reply
    can resume the run (hic serve), how to ask them; headless, no questions: defaults written down."""
    if run == 'headless':
        return HEADLESS_LINE
    return (ASK_LINE if replies else '') + FIGURES_LINE


def check_run(value):
    """'interactive' (the default) or 'headless'; anything else refused with both named."""
    value = str(value or 'interactive').strip().lower()
    if value not in RUNS:
        raise ValueError(f'run={value!r}: interactive (the person comes back; the agent may ask) or headless (it runs to '
                         'the end, no questions)')
    return value


def engine_name():
    from hicrun.setup import doctor
    return doctor.engine_info().get('name', '')


OWN_CODE = ('host', 'off')      # a profile's own_code, and the mode a run records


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
    """The Access of a headless run, one rule for Claude Code and Codex (the module text): 'host', the person's own
    agent, unless a profile says own_code: off. The run's first lines, `hic doctor` and hic serve read it."""
    from hicrun.setup import start
    if not eng:
        return Access('off', '', blocker=start.no_engine())
    if agent == 'agy':
        return Access('off', 'accept-edits mode in its own sandbox; hic calls under its own approval')
    if (profile or {}).get('own_code') != 'off':
        return Access('host', 'own code on, as your own agent on this machine; no permission prompts')
    if agent == 'claude':
        return Access('off', 'own code off (own_code: off in the profile): hic\'s analysis and reading commands only, '
                      'edits in the session and work folders', NO_OWN_CODE)
    from hicrun.setup.doctor import codex_sandbox_starts
    blocker = start.codex_without_sandbox(cli) if codex_sandbox_starts() is False else None
    return Access('off', 'own code off (own_code: off in the profile): Codex in its own workspace sandbox, with network '
                  'and the hic folders writable', blocker=blocker)


def agent_command(agent, binary, folder, work, model=None, mode='off', resume=None):
    """The agent's argv from its binary (the prompt on stdin; agy's as -p): the harnesses differ only here. On the host
    with no prompts or approvals; off, Claude Code's allowed tools or Codex's own sandbox. `resume`: the conversation to
    go on with (Claude Code's session id, Codex's thread id: `codex exec <its options> resume <id> -`)."""
    free = mode == 'host'
    binary = [binary]
    if agent == 'claude':
        argv = [*binary, '-p', '--output-format', 'stream-json', '--verbose'] + (
            ['--dangerously-skip-permissions'] if free else
            ['--add-dir', str(work), '--permission-mode', 'acceptEdits', '--permission-prompts', 'none',
             '--allowedTools', *CLAUDE_TOOLS])
        argv += ['--resume', resume] if resume else []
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
    return argv + (['-m', model] if model else []) + (['resume', resume] if resume else []) + ['-']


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
        self.conversation = None       # Claude Code's session id, Codex's thread id (to resume it)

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
            if kind == 'thread.started':
                self.conversation = ev.get('thread_id')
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
            self.conversation = ev.get('session_id')
        message = ev.get('message')     # a dict on assistant and user events; a plain string on some system events
        for block in (message.get('content') if isinstance(message, dict) else None) or []:
            if not isinstance(block, dict):
                continue
            if block.get('type') == 'tool_use' and block.get('name') == 'Bash':
                self.started(block.get('id'), (block.get('input') or {}).get('command', ''))
            elif block.get('type') == 'tool_result':     # `hic wait` exits 3 while the call still runs: not a failure
                key = block.get('tool_use_id')
                self.ended(key, not block.get('is_error') or 'hic wait' in self.open.get(key, ''))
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
        via='cli', run='interactive'):
    """Run one question to its end and return the session record. `session` is the id of a session hic serve queued (its
    folder and spec exist; the run takes it over); `profile` is the {name, harness, model, env} it runs under (env is
    handed to the agent and never recorded); `via` says where the question came from (cli, web, mcp); `run` is
    'interactive' (the person comes back: the agent may ask, and draws figures for a reader) or 'headless' (it runs to
    the end: no questions, assumptions written down, the analysis process first on the page). A queued session's spec
    says which. The library does the same either way; only the prompt and the page's layout differ (RUNS)."""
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
    from hicrun import calls, settings
    # the agent's conversation goes on: its wait handed over (serve_resume_on_wait), the person's reply to what it asked,
    # or a follow-up submitted to the session
    replied = prior.get('reply') if prior.get('status') == 'queued' else None
    follow_up = prior.get('status') == 'queued' and len(prior.get('turns') or []) > 1 and not replied
    resuming = prior.get('status') == 'paused' or follow_up or bool(replied)
    hand_over = profile is not None and chosen['name'] in HEADLESS and settings.get('serve_resume_on_wait')
    out(f'hic ask: {chosen["name"]} {chosen["version"]} ({why}; {chosen["logged_in"] or "login not found"})')
    out(f'  session {sid}: {folder} (its README says what is where when the run ends)')
    datasets, files, side = resolve_data(list(data_items), sid, out=out)
    run = check_run((prior.get('spec') or {}).get('run') or run)
    prompt = prompt_text(question, datasets, files, work, folder, access.prompt, side, run, hand_over=bool(hand_over))
    fixed = (prior.get('spec') or {}).get('parameters') or []
    cores = (prior.get('spec') or {}).get('cores')
    if replied:         # the same conversation, with the person's reply to the agent's question
        prompt = REPLY.format(reply=replied)
        out(f'  the person replied: resuming the agent\'s conversation {prior.get("agent_session")}')
    elif follow_up:     # the same conversation, with the person's next question
        prompt = FOLLOW_UP.format(question=prior['turns'][-1]['question'])
        out(f'  a follow-up: resuming the agent\'s conversation {prior.get("agent_session")}')
    elif resuming:      # the conversation goes on: the agent is told only that its calls ended, and where their pages are
        prompt = calls.woken_text(prior.get('waiting_on') or [], work, sid, prior.get('paused_at'))
        calls.waiting_file(sid, work).unlink(missing_ok=True)
        out(f'  resuming the agent\'s conversation {prior.get("agent_session")}: call(s) '
            + ', '.join(prior.get('waiting_on') or []) + ' ended')
    else:
        prompt += run_lines(run, replies=profile is not None)
    if cores and not resuming:       # a core budget given at submit: hic's calls take it from HICRUN_CORES; the agent's own code is told
        prompt += (f'\nCores: the person gave this question {cores} cores. hic\'s calls use them (HICRUN_CORES is set); '
                   f'give scripts of your own the same number (threads or processes).\n')
    if fixed and not resuming:       # only a run with parameters fixed at submit says so; every other prompt is unchanged
        prompt += ('\nFixed for this run by the person who asked (hic applies them to every call that does not give '
                   'the parameter; do not change them): '
                   + '; '.join(f'{p["target"]}.{p["param"]}={p["value"]}' for p in fixed) + '.\n')
    if resuming:
        with open(session_folder.log(folder, 'prompt.md'), 'a') as said:
            said.write(f'\n---- {"reply" if replied else "follow-up" if follow_up else "resumed"} {now()} ----\n{prompt}\n')
    else:
        session_folder.log(folder, 'prompt.md').write_text(prompt)
    conversation = prior.get('agent_session') if resuming else None
    argv = agent_command(chosen['name'], chosen['path'], folder, work, model, access.mode, conversation)
    out(f'  access: {access.note}')
    first = len(runlog_lines(work)) + 1
    begun = now()
    spec = prior.get('spec') or {
        'question': question, 'data': list(data_items), 'run': run,
        'profile': {'name': (profile or {}).get('name') or chosen['name'], 'harness': chosen['name'],
                    'model': model or ''},
        'assets': {'ref': 'default'}, 'parameters': [], 'submitted_by': getpass.getuser(), 'via': via}
    record = {'id': sid, 'question': question, 'agent': chosen['name'], 'agent_version': chosen['version'],
              'spec': spec, 'queued_at': prior.get('queued_at'),
              'model': model or '', 'started': now(), 'ended': None, 'status': 'running',
              'pid': os.getpid(), 'host': os.uname().nodename,
              'data': datasets + [p for _, p in files] + side, 'answer': 'answer.md', 'transcript': 'log/transcript.jsonl',
              'call_attribution': 'session_id', 'calls': [], 'command': argv, 'access': access.note, 'own_code': access.mode,
              'run': run,
              'usage': {}, 'cost_usd': None, 'exit_code': None}
    if resuming:        # one session, one record: its first start and each part's cost
        record.update(started=prior.get('started') or record['started'], parts=prior.get('parts') or [],
                      **{k: prior[k] for k in ('turns', 'exchanges') if prior.get(k)})
    write_session(folder, record)
    # Claude Code stops a shell call at 2 minutes unless the agent asks for more, a call it put in the background too
    # (12-10: an analysis started in the background without a timeout was stopped at the 10 minutes this default once
    # was, and run again): 2 hours by default and at most; `hic wait` returns within its own --max (9 minutes)
    env = {'BASH_DEFAULT_TIMEOUT_MS': '7200000', 'BASH_MAX_TIMEOUT_MS': '7200000', **os.environ,
           **((profile or {}).get('env') or {}),
           'HICRUN_WORK': str(work), runlog.SESSION_ENV: sid, 'HICRUN_PYTHON': sys.executable,
           'PATH': f'{repo() / "bin"}{os.pathsep}{os.environ.get("PATH", "")}'}
    version = spec.get('assets') or {}
    if version.get('ref') not in (None, 'default') and version.get('sha'):
        from hicrun.serve import assets as asset_versions
        env['HICRUN_ASSETS'] = str(asset_versions.snapshot(version['sha']))
    if cores:
        env['HICRUN_CORES'] = str(cores)
    if hand_over:
        env[calls.HAND_OVER_ENV] = '1'
    if fixed:
        env['HICRUN_JOB_PARAMS'] = json.dumps([{**p, 'by': spec.get('submitted_by') or getpass.getuser(),
                                                'at': (record.get('queued_at') or now())[:10]} for p in fixed])
    follower = Follower(chosen['name'], work, first, sid, out=out)
    out('  working (Ctrl-C stops the agent); each hic call is shown as it starts:')
    status, code, waiting, ended_turn = 'failed', None, [], False
    # a closed terminal (SIGHUP) or `kill` (SIGTERM) stops the agent like Ctrl-C: without this the agent ran on as an
    # orphan in its own session and the record said `running` for ever
    previous = {s: signal.signal(s, _interrupt) for s in (signal.SIGTERM, signal.SIGHUP)}
    stderr = session_folder.log(folder, 'agent.stderr')
    with open(session_folder.log(folder, 'transcript.jsonl'), 'a' if resuming else 'w') as transcript, \
            open(stderr, 'a' if resuming else 'w') as err:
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
                    event = json.loads(raw)
                except ValueError:
                    continue
                follower.event(event)
                # Claude Code -p stays alive while a shell call it put in the background runs (the call's follower):
                # once it has ended its turn by itself after handing its wait over, its process is ended here (its
                # conversation is saved; the calls go on). Nothing ends a turn the agent has not ended.
                if hand_over and event.get('type') == 'result' and not ended_turn and handed_over(sid, work):
                    ended_turn = True
                    try:
                        os.kill(proc.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
            proc.wait()
            code = proc.returncode
            waiting = handed_over(sid, work) if hand_over and (code == 0 or ended_turn) else []
            status = 'paused' if waiting else 'done' if code == 0 else 'failed'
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
            # run ends, however it ends, nobody reads such a call: it is stopped here (a rerun of the same command
            # reuses its finished jobs).
            from hicrun import detach
            left = detach.stop(sid, work) if status != 'paused' else []
            if left:
                record['stopped_calls'] = left
                out(f'  stopped the call(s) still running when the agent ended: {", ".join(left)}')
    for s, handler in previous.items():
        signal.signal(s, handler)
    record['cost_usd'] = follower.cost      # a resumed Claude Code reports the whole conversation's cost
    if profile is not None:         # hic serve's: the conversation a handed-over wait or a follow-up goes on with
        record['agent_session'] = follower.conversation or conversation
    if hand_over or resuming:       # a run in parts: each part's start, end, usage and cost so far
        record['parts'] = (record.get('parts') or []) + [{'started': begun, 'ended': now(), 'usage': follower.usage,
                                                          'cost_usd': follower.cost}]
    if status == 'paused':          # hic serve resumes it when the calls end (jobs.Queue)
        record.update(status='paused', waiting_on=waiting, paused_at=now(), pid=None, usage=follower.usage,
                      exit_code=code, calls=session_folders(work, sid), model=model or follower.model or '')
        write_session(folder, record)
        out(f'  paused: the agent handed its wait on call(s) {", ".join(waiting)} over; hic serve resumes it when '
            'they end')
        return record
    calls.waiting_file(sid, work).unlink(missing_ok=True)
    answer = folder / 'answer.md'
    final = follower.final.strip()
    if profile is not None and status == 'done' and final.startswith(ASK_PREFIX):   # it asks the person: it waits
        if record.get('turns'):         # Codex's -o wrote its question over answer.md: every answered turn again
            from hicrun.setup import session as chat
            chat._compose(folder, record)
        elif answer.is_file() and answer.read_text().strip() == final:
            answer.unlink()
        record.update(status='asking', asks=final[len(ASK_PREFIX):].strip(), asked_at=now(), pid=None,
                      usage=follower.usage, exit_code=code, calls=session_folders(work, sid),
                      model=model or follower.model or '')
        write_session(folder, record)
        out(f'  the agent asks the person: {record["asks"]}')
        return record
    turn = (record.get('turns') or [{}])[-1]
    if turn and not turn.get('answered') and follower.final.strip():    # a follow-up's answer: its own file, and
        (folder / turn['answer']).write_text(follower.final.rstrip() + '\n')  # answer.md has every turn, as in a chat
        turn['answered'] = now()
        from hicrun.setup import session as chat
        chat._compose(folder, record)
    elif follower.final and (not answer.is_file() or not answer.read_text().strip()):
        answer.write_text(follower.final.rstrip() + '\n')
    if status == 'done' and not (answer.is_file() and answer.read_text().strip()):
        status = 'failed'
    tail = stderr.read_text(errors='replace').strip().splitlines()[-5:] if stderr.is_file() else []
    if status == 'failed':     # what the Session page shows later: the exit and the agent's last lines on stderr
        record['error'] = ((f'the agent exited with {code}' if code
                            else 'the agent ended without an answer') + (': ' + ' / '.join(tail) if tail else ''))
    if status == 'failed' and not follower.hic_calls and not resuming:      # it ended at its start: what the person does, if it says
        from hicrun.setup import start
        said = (stderr.read_text(errors='replace') if stderr.is_file() else '') + '\n'.join(
            session_folder.log(folder, 'transcript.jsonl').read_text(errors='replace').splitlines()[-20:])
        blocker = start.after_failure(chosen['name'], said, code, profile)
        if blocker:
            record['needs_action'] = start.records([blocker])
            if follower.final and answer.is_file() and answer.read_text().strip() == follower.final.strip():
                answer.unlink()          # the agent's error result, written above as if it were the answer
            out('  needs action: ' + blocker.say(start.THEN_ASK if profile is None else start.THEN_RUN_AGAIN))
    record.update({'ended': now(), 'status': status, 'calls': session_folders(work, sid),
                   'usage': follower.usage, 'exit_code': code,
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


ASK_PREFIX = 'Question for you:'
ASK_LINE = f'''
Nobody watches this run while it works, but the person comes back and answers. Where the guide says to ask the user
(whether the replicates are biological or technical, the assembly, which samples to use) and neither the question nor
the data settle it, do not guess and do not work around it: end your turn with a message that starts with
`{ASK_PREFIX}` and asks it in one or two sentences. Their reply comes back in this conversation, and you go on from there.
'''
REPLY = '''The person's reply: {reply}

When it is a fact about the data the registry holds (the replicate kind, the genome, which samples pair), register it
first (`hic register <dataset> ...`), so later questions have it. Then go on with the question.'''
FOLLOW_UP = '''A follow-up from the person who asked: {question}

Answer it as before, with hic for the analysis, and end with your answer to it: the conclusion, the numbers it rests on,
and what the data cannot tell.'''


def handed_over(sid, work):
    """The calls hic serve waits on for session `sid` once its agent handed a wait over (hic wait wrote waiting.json):
    every call of the session that still runs in a process of its own, those started beside the hand-over included
    (12-11, Q40: Codex started a query in parallel with the hic wait that handed over); [] when nothing was handed over."""
    from hicrun import calls
    try:
        ids = json.loads(calls.waiting_file(sid, work).read_text())['calls']
    except (OSError, ValueError, KeyError, TypeError):
        return []
    running = {r['id'] for r in calls.records(work) if r.get('session_id') == sid and calls.state(r) == 'running'
               and calls.detached(r)}
    return sorted(running | {i for i in ids if (rec := calls.record(i, work)) and calls.state(rec) == 'running'})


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
    p.add_argument('--headless', action='store_true', help='run to the end with no questions: the agent takes the '
                   'reasonable default where it is unsure and writes it down; the page puts the analysis process first '
                   '(default: interactive, a person reads the answer)')
    args = p.parse_args(argv)
    if args.run_session:
        from hicrun.serve import jobs
        record = jobs.run_queued(args.run_session)
        return {'done': 0, 'stopped': 130}.get(record['status'], 1)
    if not args.question:
        p.error('give the question')
    record = ask(args.question, args.agent, args.data, args.model, run='headless' if args.headless else 'interactive')
    return {'done': 0, 'stopped': 130}.get(record['status'], 1)


if __name__ == '__main__':
    sys.exit(main())
