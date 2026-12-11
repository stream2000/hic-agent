"""The user's coding agents: which are on this machine, and the HiCAgent skill where each one reads skills.

  hic setup agents            find claude, codex, agy, gemini; link the skill where each reads skills
  hic setup agents --list     only list them (one line), as the installer's last screen does
  hic setup agents --remove   remove exactly what an earlier run made (~/.hicagent/installed-agents.json)

The skill is generated from src/hicrun/USAGE.md (skill_text): a short page that says when to use `hic`, the way in
(`hic list` -> `hic describe` -> `hic describe --detail`), the commands, and to run `hic guide` (the whole USAGE.md)
before the first call. It is written to ~/.hicagent/skill/hicagent/SKILL.md
(hic's own folder: rewritten on every run, so an upgrade updates every agent) and each agent's skills folder gets a
symbolic link `hicagent` to that folder. The same text is the skill of the plugin in the repository
(plugins/hicagent/, listed by .claude-plugin/marketplace.json and .agents/plugins/marketplace.json), so a plugin
marketplace add in Claude Code or Codex gives the same skill; `python -m hicrun.setup.agents --write-plugin` writes it.

Where each agent reads user-level skills (checked on the installed versions where they are on this machine; the
others from their documentation, see the line's REPORT):
  claude    $CLAUDE_CONFIG_DIR/skills/, else ~/.claude/skills/ (Claude Code does not read ~/.agents/skills)
  codex     ~/.agents/skills/ (Codex also reads $CODEX_HOME/skills, the older place; a symlinked folder is read)
  gemini    ~/.agents/skills/ (Gemini CLI, beside ~/.gemini/skills)
  agy       ~/.gemini/config/skills/ (Antigravity CLI, which replaced Gemini CLI for personal accounts)
One link in ~/.agents/skills serves codex and gemini (and other agents that read that folder, such as OpenCode).

Nothing is written over a file or folder this module did not make: a `hicagent` entry that is not hic's link is left
alone and reported. Your settings files are not edited: the skill itself lets Claude Code run hic's analysis commands
without asking (ANALYSIS_COMMANDS, as `allowed-tools` in its front matter, while the skill is in use), and for Codex
the same list is a rules file of its own, $CODEX_HOME/rules/hicagent.rules (codex_rules_text: allowed commands run
without asking and outside Codex's sandbox; its sandbox mode and approval policy are not changed); `hic python` (any
code), `hic ask`, `hic clean`, `hic setup` and `hic export` keep the agent's normal permission prompt."""
import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

from hicrun.setup import INSTALL_LINE, home, repo, run_text, usage_path

SKILL = 'hicagent'
RECORD = 'installed-agents.json'
# The hic subcommands an agent may run without a prompt: the skill's allowed-tools, the plugin's (the same text) and
# hic ask's Claude rules. The others stay under the agent's normal prompt: `hic python` runs any code, `hic ask` starts
# an agent, `hic clean`, `hic setup` and `hic export` delete, install or send files.
ANALYSIS_COMMANDS = ('list', 'describe', 'datasets', 'samples', 'query', 'measure', 'compare', 'ledger', 'problems',
                     'wait', 'history', 'methods', 'guide', 'doctor', 'register', 'session')
CLAUDE_RULES = ['Bash(hic)'] + [rule for c in ANALYSIS_COMMANDS for rule in (f'Bash(hic {c})', f'Bash(hic {c} *)')]
CODEX_RULES = 'hicagent.rules'


def codex_rules_text():
    """The Codex execpolicy rules file hic setup agents writes ($CODEX_HOME/rules/hicagent.rules): one prefix rule that
    allows `hic <command>` for each of ANALYSIS_COMMANDS, so Codex runs them without asking and outside its sandbox
    (they write the work folder ./hic and start containers); everything else, `hic python` included, keeps Codex's own
    approval and sandbox. A prefix rule matches a prefix, so a bare `hic` is not listed (it would allow every hic
    command)."""
    words = ', '.join(json.dumps(c) for c in ANALYSIS_COMMANDS)
    return (f'# Written by `hic setup agents` (HiCAgent); rewritten on every run, removed by `hic setup agents --remove`.\n'
            f'# hic\'s analysis commands run without a prompt; hic python, ask, clean, setup and export keep the prompt.\n'
            f'prefix_rule(\n    pattern=["hic", [{words}]],\n    decision="allow",\n'
            f'    justification="HiCAgent analysis commands: they write the work folder ./hic and start containers",\n'
            f'    match=[["hic", "samples", "demo"], ["hic", "query", "decay_slope", "demo"]],\n'
            f'    not_match=[["hic", "python", "script.py"], ["hic", "clean"]],\n)\n')


def codex_rules_path():
    return _codex_home() / 'rules' / CODEX_RULES


def _claude_home():
    return Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude')


def _codex_home():
    return Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')


def shared_skills():
    return Path.home() / '.agents' / 'skills'


def _env(*names):
    return 'API key in the environment' if any(os.environ.get(n) for n in names) else ''


def _said(argv):
    """(exit code, output) of an agent's own status command, asked with a short timeout (no model request), or None
    when it cannot be asked (an older CLI without it, a hang)."""
    import subprocess
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.returncode, done.stdout + done.stderr


def _claude_login(path='claude'):
    """How Claude Code is logged in, as it says itself (`claude auth status`: an expired login is not logged in), or
    ''. A key in the environment counts as it is."""
    if key := _env('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_OAUTH_TOKEN'):
        return key
    said = _said([path, 'auth', 'status'])
    try:
        status = json.loads(said[1]) if said else None
    except ValueError:
        status = None
    if isinstance(status, dict) and 'loggedIn' in status:
        return f'logged in ({status.get("authMethod") or "?"})' if status['loggedIn'] else ''
    return 'logged in' if (_claude_home() / '.credentials.json').is_file() else ''    # a CLI without auth status


def _codex_login(path='codex'):
    """How Codex reaches its model, as it says itself (`codex login status`), or ''. A model provider of its own in
    config.toml (a gateway) or a key in the environment counts as it is."""
    conf = _codex_home() / 'config.toml'
    if conf.is_file() and re.search(r'^\s*model_provider\s*=\s*"(?!openai")', conf.read_text(errors='replace'), re.M):
        return 'a model provider in config.toml'
    if key := _env('OPENAI_API_KEY', 'CODEX_API_KEY'):
        return key
    said = _said([path, 'login', 'status'])
    if said is None:
        return 'logged in' if (_codex_home() / 'auth.json').is_file() else ''
    return 'logged in' if said[0] == 0 else ''


def _gemini_login(path=None):
    if (Path.home() / '.gemini' / 'oauth_creds.json').is_file():
        return 'logged in'
    return _env('GEMINI_API_KEY', 'GOOGLE_API_KEY')


# name: (command, config home, skills folder, login check, how to log in)
AGENTS = {
    'claude': ('claude', _claude_home, lambda: _claude_home() / 'skills', _claude_login, 'claude auth login'),
    'codex': ('codex', _codex_home, shared_skills, _codex_login, 'codex login'),
    'agy': ('agy', lambda: Path.home() / '.gemini', lambda: Path.home() / '.gemini/config/skills', _gemini_login,
            'agy, then sign in'),
    'gemini': ('gemini', lambda: Path.home() / '.gemini', shared_skills, _gemini_login, 'gemini, then sign in'),
}


def detect():
    """[{name, path, version, home, logged_in (how, or ''), login_command, skills}] for each agent on PATH, in AGENTS
    order."""
    found = []
    for name, (command, cfg, skills, login, login_cmd) in AGENTS.items():
        path = shutil.which(command)
        if not path:
            continue
        version = run_text([path, '--version']).splitlines()
        found.append({'name': name, 'path': path, 'version': version[0] if version else '', 'home': str(cfg()),
                      'logged_in': login(path), 'login_command': login_cmd, 'skills': str(skills())})
    return found


# ---- the skill text -------------------------------------------------------------------------------------------------

DESCRIPTION = ('Verified Hi-C and Micro-C analyses through the `hic` command, on .mcool, .cool and .hic contact maps: '
               'A/B compartments and their change, TADs and boundaries (insulation), loops (dots, HiCCUPS), contact '
               'decay P(s), differential contacts, replicate reproducibility (SCC), comparing two samples or '
               'conditions. Each call runs a standard tool in a registered container image and prints a page with '
               'its problems and decisions. Use it for any question about Hi-C contact maps, before writing your own '
               'analysis code.')


def _section(text, heading):
    """The body of a `## heading` section of a Markdown text (to the next `## `), stripped."""
    m = re.search(rf'^## {re.escape(heading)}\n(.*?)(?=^## |\Z)', text, re.M | re.S)
    if not m:
        raise ValueError(f'USAGE.md has no "## {heading}" section: the skill is made from it')
    return m.group(1).strip()


def skill_text(usage=None):
    """The SKILL.md of the HiCAgent skill, made from USAGE.md: its title, its first paragraph, its Commands section,
    with what this skill adds (when to use it, `hic guide`, the user's own files, the install line)."""
    usage = usage if usage is not None else usage_path().read_text()
    title = re.search(r'^# (.+)$', usage, re.M).group(1).strip()
    intro = usage.split('\n\n', 2)[1].strip() if usage.startswith('# ') else ''
    # the evaluation sandbox's image folder is not where a user's images are
    intro = intro.replace(' in `/opt/images`', ' run in registered container images').rstrip(':') + '.'
    commands = _section(usage, 'Commands')
    return f'''---
name: {SKILL}
description: {json.dumps(DESCRIPTION)}
allowed-tools: {', '.join(CLAUDE_RULES)}
---

# {title}

{intro}

**Before your first `hic` call, run `hic guide` and read it whole**: how to find the analysis, how to read the page
every call prints (problems, choices, readings side by side, forks), the Python API. This skill is only its start.

The way in is always the same three steps: `hic list [keyword]` (the registered queries, measures and method notes)
-> `hic describe <name>` (what each answers and does not; choose) -> `hic describe <name> --detail` (parameters,
decisions, limits: read before calling). Prefer a registered query when one covers the question: its steps, decisions
and readings are the accumulated, checked way to do it, and a rerun reuses every job already computed.

## Record the conversation

So that the user finds this conversation in `hic ui` and can export it (`hic export`), with the question, every call
and your answer, two commands frame each question:
- before your first `hic` call for a question of the user's: `hic session start "<the question, word for word>"`; for
  a follow-up in the same conversation, `hic session ask "<the follow-up>"`;
- after you have answered: the answer as the person will read it (`hic session answer --help` says how) to
  `hic session answer`, on stdin (`hic session answer <<'EOF'`,
  the answer, `EOF`) or from a file (`--file <file>`).
The hic calls in between are the session's. `hic session` alone says which session is open.

## The user's data

- `hic datasets` lists the registered datasets; `hic samples <dataset>` their samples, conditions and files.
- Files the user names that are not registered (`.mcool`, `.cool`, `.hic`, on this machine or at public URLs):
  register them yourself first, `hic register <name> <file or URL> ...` (`hic register --help`), then use `<name>`.
  Give the files where they are (never copy them): files that share a name are named by their sample folders, and
  names that read `<condition>_rep<N>` give the condition and the replicate. Check what it prints against what the
  user said; `--condition <sample>=<label>` and `--replicate <sample>=<N>` set them otherwise. Add
  `--replicates biological` (or `technical`) only when the user or the data's record says which they are.
- Results, the run log (`RUNLOG.md`) and the problems page (`PROBLEMS.md`) go to the work folder `hic doctor` names.
  Report numbers from the call pages, with the problems that touch them. Read each page whole (the call prints its
  RESULT.md when it ends): not through head, tail or grep, as its problems, choices and readings are spread over it.

## Long calls

A call that runs jobs can take many minutes (a query's first run on large maps: 10 to 30). When your shell call has
a time limit, start the call in the background with your shell tool's own background mode and its longest timeout
(Claude Code: run_in_background with timeout 7200000; not a trailing `&`, which Claude Code stops to ask about), so the
call is not stopped at the default limit, and then run `hic wait`, with
your shell tool's longest timeout (Claude Code: 600000 ms): it prints a line when the step or the jobs done change
(a short line for a minute in which nothing moved) and, when the call ends, its run log line and the RESULT.md to read whole. A query or measure runs in a process of its
own: if your shell call or your session is stopped, the call goes on, and `hic wait <call id>` picks it up. If it says the call is still running,
run `hic wait` again. Do not poll job folders or loop on `sleep`. Coming back later: `hic history` lists the sessions
and calls; `hic ui` shows them all.

## Your own code

Keep to `hic` calls where one exists. While this skill is active, Claude Code runs only these hic commands without a
permission prompt (Codex too, through the rules file `hic setup agents` writes, outside its sandbox):
{", ".join(f"`hic {c}`" for c in ANALYSIS_COMMANDS)}. The others (`hic python`, `hic export`, `hic clean`,
`hic setup`, `hic ask`) ask the user first, as any other command does.
When you need code of your own (a figure, a table hic does not make), write the script in the user's project folder,
not in /tmp, so the user keeps it, and run it with the user's own Python environment. A script that does
`import hicrun` (the API: `hic describe --api`) runs with `hic python <script> [args]`: hic's own Python, which has
hicrun and PyYAML and need not have numpy or pandas. To write the methods of an analysis for a paper, start from
`hic methods [<session>|<number>]`: it is made from the ledger of that run (parameters, commits, images, the assets'
sources), not from memory.

## Commands

{commands}

If `hic` is not on PATH: `{INSTALL_LINE}`, then `hic doctor`.
'''


# ---- install and remove ---------------------------------------------------------------------------------------------

def own_skill():
    """hic's own copy of the skill folder, which the agents' links point to."""
    return home() / 'skill' / SKILL


def read_record():
    try:
        return json.loads((home() / RECORD).read_text())
    except (OSError, ValueError):
        return {'links': []}


def _write_record(record):
    home().mkdir(parents=True, exist_ok=True)
    (home() / RECORD).write_text(json.dumps(record, indent=2) + '\n')


def link_path(name):
    """Where agent `name` gets its link to the skill folder."""
    return AGENTS[name][2]() / SKILL


def _is_ours(link):
    return link.is_symlink() and Path(os.readlink(link)) == own_skill()


def write_skill():
    """Write ~/.hicagent/skill/hicagent/SKILL.md from USAGE.md; True when it changed."""
    target = own_skill() / 'SKILL.md'
    text = skill_text()
    if target.is_file() and target.read_text() == text:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    return True


def install(agents=None, out=print):
    """Write the skill and link it for each found agent (or the names given). Returns the record."""
    record = read_record()
    links = {it['path']: it for it in record.get('links', [])}
    changed = write_skill()
    names = agents or [a['name'] for a in detect()]
    for name in names:
        if name not in AGENTS:
            raise ValueError(f'unknown agent {name!r}: one of {", ".join(AGENTS)}')
        link = link_path(name)
        key = str(link)
        if _is_ours(link):
            entry = links.setdefault(key, {'path': key, 'target': str(own_skill()), 'agents': []})
            fresh = name not in entry['agents']
            entry['agents'] = sorted(set(entry['agents']) | {name})
            out(f'  {name:<9} skill {"linked (shared)" if fresh else ("updated" if changed else "up to date")}: {link}')
            continue
        if link.exists() or link.is_symlink():
            out(f'  {name:<9} {link} exists and is not hic\'s: left as it is')
            continue
        made = []
        for parent in reversed(link.parents):
            if not parent.exists():
                made.append(str(parent))
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(own_skill(), target_is_directory=True)
        links[key] = {'path': key, 'target': str(own_skill()), 'agents': [name], 'made_dirs': made,
                      'installed': datetime.now().astimezone().isoformat(timespec='seconds')}
        out(f'  {name:<9} skill linked: {link} -> {own_skill()}')
    record['links'] = list(links.values())
    record['skill'] = str(own_skill())
    if 'codex' in names:
        rules = codex_rules_path()
        if rules.is_file() and rules.read_text() != codex_rules_text() and str(rules) != record.get('codex_rules'):
            out(f'  codex     {rules} exists and is not hic\'s: left as it is')
        else:
            fresh = not rules.is_file()
            rules.parent.mkdir(parents=True, exist_ok=True)
            rules.write_text(codex_rules_text())
            record['codex_rules'] = str(rules)
            out(f'  codex     rules {"written" if fresh else "up to date"}: {rules}')
    _write_record(record)
    if 'claude' in names:
        out(f'  Claude Code runs hic\'s analysis commands without asking while the skill is in use '
            f'({", ".join(ANALYSIS_COMMANDS)}); hic python, ask, clean, setup and export ask you first.')
    if 'codex' in names and record.get('codex_rules'):
        out(f'  Codex runs the same commands without asking and outside its sandbox (its rules file); hic python, ask, '
            'clean, setup and export keep its approval and sandbox.')
    return record


def remove(out=print):
    """Remove every link the record lists (only while it is still hic's link), the folders made for it when empty,
    and hic's skill folder."""
    record = read_record()
    for it in record.get('links', []):
        link = Path(it['path'])
        if _is_ours(link):
            link.unlink()
            out(f'  removed {link}')
        elif link.exists() or link.is_symlink():
            out(f'  {link} is no longer hic\'s link: left as it is')
        for folder in sorted(it.get('made_dirs', []), key=len, reverse=True):
            p = Path(folder)
            if p.is_dir() and not any(p.iterdir()):
                p.rmdir()
    skill = own_skill() / 'SKILL.md'
    if skill.is_file():
        skill.unlink()
        if not any(own_skill().iterdir()):
            own_skill().rmdir()
    rules = Path(record.pop('codex_rules', '') or codex_rules_path())
    if rules.is_file() and rules.read_text() == codex_rules_text():
        rules.unlink()
        out(f'  removed {rules}')
    record['links'] = []
    _write_record(record)
    return record


def status():
    """{agent name: 'installed' | 'outdated' | 'other' | 'missing'} for each found agent: hic's link in its skills
    folder, and whether hic's copy of the skill is the current text."""
    current = (own_skill() / 'SKILL.md').is_file() and (own_skill() / 'SKILL.md').read_text() == skill_text()
    out = {}
    for a in detect():
        link = link_path(a['name'])
        if _is_ours(link):
            out[a['name']] = 'installed' if current else 'outdated'
        elif link.exists() or link.is_symlink():
            out[a['name']] = 'other'
        else:
            out[a['name']] = 'missing'
    return out


def codex_rules_state():
    """'installed' (hic's rules file, current), 'outdated' (hic's, an older text), 'other' (a file of that name hic did
    not write) or 'missing'."""
    rules = codex_rules_path()
    if not rules.is_file():
        return 'missing'
    if rules.read_text() == codex_rules_text():
        return 'installed'
    return 'outdated' if str(rules) == read_record().get('codex_rules') else 'other'


def plugin_skill():
    """The plugin's copy of the skill in the repository (the same text as skill_text())."""
    return repo() / 'plugins' / SKILL / 'skills' / SKILL / 'SKILL.md'


def main(argv=None):
    p = argparse.ArgumentParser(prog='hic setup agents', description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--remove', action='store_true', help='remove what an earlier run installed')
    p.add_argument('--list', action='store_true', help='only list the agents found, on one line')
    p.add_argument('--write-plugin', action='store_true', help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    if args.write_plugin:
        target = plugin_skill()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(skill_text())
        print(f'wrote {target}')
        return 0
    if args.remove:
        remove()
        return 0
    found = detect()
    if args.list:
        print(', '.join(f'{a["name"]} ({"logged in" if a["logged_in"] else "not logged in"})' for a in found))
        return 0
    if not found:
        print(f'  No coding agent found on PATH ({", ".join(AGENTS)}). Install one, then run `hic setup agents` '
              'again: `hic ask` and asking in the agent\'s own chat need one.')
        return 0
    for a in found:
        login = a['logged_in'] or f'not logged in (run: {a["login_command"]})'
        print(f'  {a["name"]:<9} {a["version"] or a["path"]}; {login}')
    install()
    return 0


if __name__ == '__main__':
    sys.exit(main())
