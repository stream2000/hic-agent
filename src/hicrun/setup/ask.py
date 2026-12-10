"""`hic ask "<question>"`: answer a question with a coding agent on this machine (Claude Code or Codex), without
opening its chat.

  hic ask "Do the compartments of the two samples differ?" --data ctrl.mcool treated.mcool
  hic ask "..." --data mydataset --agent codex --model gpt-6.2

hic ask is a thin layer: it starts the agent once with the question and shows its hic calls; the agent does the
work with `hic` (no loop, retry or planning of hic ask's own).

The agent starts non-interactively in its own session folder, <work>/sessions/<id>/, with a short prompt: the question,
where the data are, and to use `hic` (run `hic guide` first). hic writes its results to the work folder as for any call
(HICRUN_WORK is set to it). The screen shows each `hic` call as it starts and the run log line when it ends, not the raw
transcript; Ctrl-C stops the agent and marks the session stopped. At the end the answer is printed, with the commands
that show the session (`hic ui`) and export it (`hic export`).

The session record, <work>/sessions/<id>/session.json (read by `hic ui` and `hic export`): id, question, agent,
agent_version, model, started, ended, status (running, done, failed, stopped), error (why it failed, when hic
caught it), pid and host (of the hic process that runs it: a `running` session whose process is gone reads as failed),
data, answer (answer.md), transcript
(transcript.jsonl), call_attribution (session_id), calls (the call folders,
relative to the work folder), command (the agent's argv; the prompt went on stdin and is prompt.md), access, usage,
cost_usd, exit_code.

What the agent may do: Claude Code edits in its session and work folders and runs hic's analysis commands
(agents.ANALYSIS_COMMANDS) and the reading commands ls, cat, head, tail, wc and grep; anything else, `hic python` and
scripts of its own included, is refused (no prompt is shown), and the prompt says so. Codex runs in its workspace-write sandbox with network and the hic
folders writable when the engine is Docker or Podman. Apptainer cannot start inside Codex's sandbox (no /dev/fuse
there), so with Apptainer Codex would need full access (danger-full-access, no approvals): hic ask refuses that unless
you opt in, once with --full-access or for good with `ask_full_access: true` in the config file; `--agent claude` needs
no such access. With no usable container engine hic ask refuses before the agent starts. The session's `access` says
which mode ran. The prompt tells the agent to write only in its session folder and never to change the input files."""
import argparse
import getpass
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from hicrun import config, runlog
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
    """(dataset names, [(label, path)]) for the --data items: registered dataset names are used as they are; map files
    (path, or condition=path) become one dataset, ask-<session id>, registered by hicrun.register (assembly and
    resolutions read from the files; a file without a condition gets its stem)."""
    from hicrun import data
    names, files = [], []
    registered = data.datasets() if items else {}
    for item in items:
        if item in registered:
            names.append(item)
            continue
        label, sep, path = item.partition('=')
        label, p = (label, Path(path).expanduser()) if sep else ('', Path(item).expanduser())
        if not p.is_file():
            raise SystemExit(f'hic ask: --data {item}: not a registered dataset ({", ".join(registered) or "none"}) '
                             'and not a file')
        files.append((label, str(p.resolve())))
    if files:
        from hicrun import register
        name = f'ask-{session_id}'
        target = register.register(name, [f for _, f in files], None, {f: label for label, f in files if label})
        out(f'  registered {len(files)} file(s) as dataset {name}: {target}')
        names.append(name)
    return names, files


# ---- the prompt and the agent's command -----------------------------------------------------------------------------

NO_OWN_CODE = f'''
In this run only hic's analysis commands ({", ".join(agent_setup.ANALYSIS_COMMANDS)}) and ls, cat, head, tail, wc and
grep run; `hic python`, other programs and scripts of your own are refused.'''


def prompt_text(question, datasets, files, work, folder, own_code=True):
    if datasets:
        listed = ', '.join(f'`{n}`' for n in datasets)
        where = f'The data: dataset {listed} (registered; `hic samples <dataset>` shows its samples and files).'
        if files:
            where += ' It holds the files the user gave: ' + ', '.join(p for _, p in files) + '.'
    else:
        where = 'No data were named: `hic datasets` lists the registered datasets.'
    return f'''{question}

{where}

Use the `hic` command (HiCAgent: verified Hi-C analyses) for the analysis. Run `hic guide` first and read it whole;
then find the analysis: `hic list` → `hic describe <name>` → `hic describe <name> --detail`, and run it with
`hic query`, `hic measure` or `hic compare`. Read each call's page (its RESULT.md, which the call prints when it ends)
whole too: do not cut it or a hic command's output with head, tail or grep, as its problems, choices and readings
are spread over the whole page. A call that outlasts your shell call: start it with your shell tool's
background mode and its longest timeout (not a trailing `&`, which is refused here), then `hic wait` (a line a minute;
run it again until the call ends).
hic writes its results and its run log to {work} (RUNLOG.md, PROBLEMS.md). Write any file of your own only in this
folder ({folder}); never change the input files.{"" if own_code else NO_OWN_CODE}

End with your answer to the question: the conclusion, the numbers it rests on (from the call pages, with the
problems the calls reported that touch it), and what the data cannot tell.
'''


def engine_name():
    from hicrun.setup import doctor
    return doctor.engine_info().get('name', '')


def check_access(agent, full_access=False):
    """The engine's name, after refusing (SystemExit, before anything starts) what hic ask does not do by default: a
    run with no container engine, and Codex with full access, which Apptainer needs (see the module text)."""
    eng = engine_name()
    if not eng:
        from hicrun.setup.doctor import APPTAINER_INSTALL
        raise SystemExit('hic ask: no container engine is usable (`hic doctor` says why), and every hic analysis runs '
                         f'in one. Install one: {APPTAINER_INSTALL}')
    if agent == 'codex' and eng not in ('docker', 'podman') and not (
            full_access or config.config().get('ask_full_access') is True):
        raise SystemExit(f'hic ask: Codex would need full access to run {eng}: {eng} cannot start inside Codex\'s '
                         'sandbox (no /dev/fuse there), so Codex would run with no sandbox and no approvals. Use '
                         '--agent claude (its tools are limited to hic\'s analysis commands), or accept it: '
                         'hic ask --full-access ..., or `ask_full_access: true` in the config file for every run.')
    return eng


def agent_command(agent, folder, work, model=None, eng=None):
    """(argv, access note) for the agent (check_access first). The prompt goes on stdin."""
    if agent == 'claude':
        argv = ['claude', '-p', '--output-format', 'stream-json', '--verbose', '--add-dir', str(work),
                '--permission-mode', 'acceptEdits', '--permission-prompts', 'none', '--allowedTools', *CLAUDE_TOOLS]
        note = 'acceptEdits in the session and work folders; hic\'s analysis commands and reading commands allowed'
        return argv + (['--model', model] if model else []), note
    if agent == 'agy':
        # experimental: the prompt is the -p argument; only the final result event is read (see Follower)
        argv = ['agy', '--output-format', 'stream-json', '--add-dir', str(work), '--mode', 'accept-edits', '--sandbox']
        return argv + (['--model', model] if model else []), 'accept-edits mode in a sandbox; hic calls under its own approval'
    folders = [work, config.images(), config.references()]
    argv = ['codex', 'exec', '--json', '--skip-git-repo-check', '--color', 'never', '-C', str(folder),
            '-o', str(folder / 'answer.md'), '-c', 'approval_policy="never"']
    eng = engine_name() if eng is None else eng
    if eng in ('docker', 'podman'):
        argv += ['--sandbox', 'workspace-write', '-c', 'sandbox_workspace_write.network_access=true']
        for f in folders:
            Path(f).mkdir(parents=True, exist_ok=True)
            argv += ['--add-dir', str(f)]
        note = f'workspace-write sandbox with network ({eng} runs the jobs)'
    else:
        argv += ['--sandbox', 'danger-full-access']
        note = f'danger-full-access, as asked: {eng} cannot start inside Codex\'s sandbox (no /dev/fuse there)'

    return argv + (['-m', model] if model else []) + ['-'], note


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
                    self.ended(item.get('id'), item.get('exit_code') == 0)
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


def ask(question, agent='auto', data_items=(), model=None, full_access=False, out=say, *, session=None, profile=None,
        via='cli'):
    """Run one question to its end and return the session record. `session` is the id of a session hic serve queued (its
    folder and spec exist; the run takes it over); `profile` is the {name, harness, model, env} it runs under (env is
    handed to the agent and never recorded); `via` says where the question came from (cli, web, mcp)."""
    work = config.work().expanduser().resolve()
    chosen, why = choose_agent(agent, allow_agy=profile is not None)
    eng = check_access(chosen['name'], full_access)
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
    out(f'  session {sid}: {folder}')
    datasets, files = resolve_data(list(data_items), sid, out=out)
    prompt = prompt_text(question, datasets, files, work, folder, own_code=chosen['name'] != 'claude')
    fixed = (prior.get('spec') or {}).get('parameters') or []
    if fixed:       # only a run with parameters fixed at submit says so; every other prompt is unchanged
        prompt += ('\nFixed for this run by the person who asked (hic applies them to every call that does not give '
                   'the parameter; do not change them): '
                   + '; '.join(f'{p["target"]}.{p["param"]}={p["value"]}' for p in fixed) + '.\n')
    (folder / 'prompt.md').write_text(prompt)
    argv, note = agent_command(chosen['name'], folder, work, model, eng)
    argv[0] = chosen['path']
    out(f'  access: {note}')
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
              'data': datasets + [p for _, p in files], 'answer': 'answer.md', 'transcript': 'transcript.jsonl',
              'call_attribution': 'session_id', 'calls': [], 'command': argv, 'access': note,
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
    follower = Follower(chosen['name'], work, first, sid, out=out)
    out('  working (Ctrl-C stops the agent); each hic call is shown as it starts:')
    status = 'failed'
    # a closed terminal (SIGHUP) or `kill` (SIGTERM) stops the agent like Ctrl-C: without this the agent ran on as an
    # orphan in its own session and the record said `running` for ever
    previous = {s: signal.signal(s, _interrupt) for s in (signal.SIGTERM, signal.SIGHUP)}
    with open(folder / 'transcript.jsonl', 'w') as transcript, open(folder / 'agent.stderr', 'w') as err:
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
    for s, handler in previous.items():
        signal.signal(s, handler)
    answer = folder / 'answer.md'
    if follower.final and (not answer.is_file() or not answer.read_text().strip()):
        answer.write_text(follower.final.rstrip() + '\n')
    if status == 'done' and not (answer.is_file() and answer.read_text().strip()):
        status = 'failed'
    stderr = folder / 'agent.stderr'
    tail = stderr.read_text(errors='replace').strip().splitlines()[-5:] if stderr.is_file() else []
    if status == 'failed':     # what the Session page shows later: the exit and the agent's last lines on stderr
        record['error'] = ((f'the agent exited with {proc.returncode}' if proc.returncode
                            else 'the agent ended without an answer') + (': ' + ' / '.join(tail) if tail else ''))
    record.update({'ended': now(), 'status': status, 'calls': session_folders(work, sid),
                   'usage': follower.usage, 'cost_usd': follower.cost, 'exit_code': proc.returncode,
                   'model': model or follower.model or ''})
    write_session(folder, record)
    _report(work, sid, folder, record, out)
    out(f'  {status}: {follower.hic_calls} hic command(s); {len(record["calls"])} call(s) in {runlog.path(work)}')
    if answer.is_file() and answer.read_text().strip():
        out('\n' + answer.read_text().rstrip() + '\n')
    elif status == 'failed':
        out('  the agent gave no answer' + (':\n    ' + '\n    '.join(tail) if tail else ''))
    out(f'See it: hic ui      Export it: hic export {sid} <folder>      Session: {folder}')
    return record


def _report(work, sid, folder, record, out):
    """An interactive session gets its report when it ends (hicrun.report); a failure to make it is recorded, and the
    run's result stands."""
    from hicrun import report
    if record.get('mode') != 'interactive':
        return
    try:
        record['report'] = str(report.build(work, sid).relative_to(folder))
    except Exception as exc:
        record['report_error'] = f'{type(exc).__name__}: {exc}'
        out(f'  no report: {record["report_error"]}')
    write_session(folder, record)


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
    p.add_argument('--full-access', action='store_true',
                   help='let Codex run with no sandbox and no approvals, which Apptainer needs (see above)')
    args = p.parse_args(argv)
    if args.run_session:
        from hicrun.serve import jobs
        record = jobs.run_queued(args.run_session)
        return {'done': 0, 'stopped': 130}.get(record['status'], 1)
    if not args.question:
        p.error('give the question')
    record = ask(args.question, args.agent, args.data, args.model, args.full_access)
    return {'done': 0, 'stopped': 130}.get(record['status'], 1)


if __name__ == '__main__':
    sys.exit(main())
