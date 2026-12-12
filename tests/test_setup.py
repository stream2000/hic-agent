"""Setting up and starting (hicrun.setup): the default config file, the skill made from USAGE.md and linked into the
agents' skills folders (and removed again exactly), the doctor's lines, the headless `hic ask` with fake agents (the
progress view, the session record) and the CLI dispatch. No real agent, engine or network."""
import hashlib
import json
import os
import stat
import sys
from pathlib import Path

import pytest
import yaml

from hicrun import catalog, cli, config
from hicrun.setup import agents, ask, defaults, doctor

REAL_WORK = config.work          # conftest points work() into tmp_path for each test; these tests read the config's


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A fresh home with no agent settings of the caller; PATH holds only a bin folder for fake commands (and python3
    for them), so an agent or engine installed on this machine (/usr/bin/codex, ...) is never detected."""
    h = tmp_path / 'home'
    (h / 'bin').mkdir(parents=True)
    (h / 'bin' / 'python3').symlink_to(sys.executable)
    monkeypatch.setenv('HOME', str(h))
    monkeypatch.setenv('PATH', str(h / 'bin'))
    for name in ('HICRUN_WORK', 'HICRUN_REGISTRY', 'HICRUN_IMAGES', 'HICRUN_ASSETS', 'HICRUN_REFERENCES', 'HICRUN_CONFIG',
                 'CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'GEMINI_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, 'user_config', lambda: h / '.hicagent' / 'config.yaml')
    monkeypatch.setattr(config, 'work', REAL_WORK)
    monkeypatch.chdir(tmp_path)        # the work folder is ./hic where a command runs (the config writes none)
    # Doctor reads the whole catalog. Its synthetic measures must not reach the next describe or UI build.
    caches = (config.config, catalog.images, catalog.measures, catalog.queries, catalog.methods)
    for cached in caches:
        cached.cache_clear()
    yield h
    for cached in caches:
        cached.cache_clear()


# A fake agent answers its login status as the real CLIs do (claude auth status: JSON; codex login status: the exit
# code), from its login file: the tests log it in by writing that file.
AGENT = """case "$1 $2" in
  "auth status") if [ -f "${{CLAUDE_CONFIG_DIR:-$HOME/.claude}}/.credentials.json" ]; then echo '{{"loggedIn": true}}'; else echo '{{"loggedIn": false}}'; exit 1; fi;;
  "login status") if [ -f "${{CODEX_HOME:-$HOME/.codex}}/auth.json" ]; then echo 'Logged in'; else echo 'Not logged in'; exit 1; fi;;
esac
echo "{name} 1.0"
"""


def fake_command(home, name, body=AGENT):
    path = home / 'bin' / name
    text = body.format(name=name)
    path.write_text(text if text.startswith('#!') else f'#!/bin/sh\n{text}\n')
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


# ---- config -----------------------------------------------------------------------------------------------------------

def test_the_user_config_is_read_when_hicrun_config_is_not_set(home, tmp_path, monkeypatch):
    path, written = defaults.write(given={'images': str(tmp_path / 'sif')})
    assert written and path == home / '.hicagent' / 'config.yaml'
    assert config.config_file() == str(path)
    # no work folder is written: each project keeps its results in ./hic where the command runs
    assert config.images() == tmp_path / 'sif' and config.work() == tmp_path / 'hic'
    assert (home / '.hicagent' / 'registry').is_dir() and not (home / '.hicagent' / 'work').exists()
    other = tmp_path / 'other.yaml'
    other.write_text('images: /elsewhere\n')
    monkeypatch.setenv('HICRUN_CONFIG', str(other))
    config.config.cache_clear()
    assert config.config_file() == str(other) and str(config.images()) == '/elsewhere'


def test_a_rerun_keeps_the_file_and_set_changes_only_its_keys(home):
    path, _ = defaults.write()
    path.write_text(path.read_text() + '# my note\ncores: 8\n')
    assert defaults.write() == (path, False)
    defaults.write(given={'cores': '4', 'engine': 'docker'})
    text = path.read_text()
    assert 'cores: 4' in text and 'cores: 8' not in text and 'engine: docker' in text and '# my note' in text


# ---- the skill --------------------------------------------------------------------------------------------------------

def test_the_skill_is_made_from_usage_and_the_plugin_holds_the_same_text():
    text = agents.skill_text()
    head = yaml.safe_load(text.split('---')[1])
    assert head['name'] == 'hicagent' and len(head['description']) <= 1024        # the agents' limit
    usage = Path(agents.usage_path()).read_text()
    commands = usage.split('## Commands\n', 1)[1].split('\n## ', 1)[0].strip()
    assert commands in text and 'hic guide' in text and '/opt/images' not in text
    assert agents.plugin_skill().read_text() == text, 'run: python -m hicrun.setup.agents --write-plugin'


def _allowed(rules, command):
    """Whether a Claude Code Bash rule in `rules` lets `command` run without a prompt: `Bash(x)` exactly, `Bash(x *)`
    the command x and x followed by arguments."""
    for rule in rules:
        if not (rule.startswith('Bash(') and rule.endswith(')')):
            continue
        body = rule[5:-1]
        prefix = body[:-2] if body.endswith(' *') else None
        if command == body or (prefix and (command == prefix or command.startswith(prefix + ' '))):
            return True
    return False


def test_the_skill_allows_only_the_analysis_commands():
    """hic python runs any code; hic ask starts an agent; clean, setup and export change or send files: they stay
    under the agent's normal prompt. The skill and the plugin use one list."""
    for rules in (agents.CLAUDE_RULES,):
        for command in ('hic', 'hic list', 'hic list compartment', 'hic describe x --detail', 'hic query q demo a=1',
                        'hic wait', 'hic history -n 5', 'hic guide', 'hic doctor', 'hic register d a.mcool'):
            assert _allowed(rules, command), command
        for command in ('hic python x.py', 'hic ask "Q?"', 'hic clean', 'hic setup agents --remove',
                        'hic export s1 out', 'hic pythonx', 'sort -o f x', 'sleep 60', 'cut -f1 x', 'column -t x'):
            assert not _allowed(rules, command), command
    head = yaml.safe_load(agents.skill_text().split('---')[1])
    assert [r.strip() for r in head['allowed-tools'].split(',')] == agents.CLAUDE_RULES


def test_the_skill_says_which_section_is_missing():
    with pytest.raises(ValueError, match='Commands'):
        agents.skill_text('# Title\n\nIntro.\n\n## Workflow\n\nx\n')


def test_the_marketplaces_name_the_plugin_folder():
    root = agents.repo()
    claude = json.loads((root / '.claude-plugin/marketplace.json').read_text())
    codex = json.loads((root / '.agents/plugins/marketplace.json').read_text())
    assert claude['plugins'][0]['source'] == codex['plugins'][0]['source']['path'] == './plugins/hicagent'
    for manifest in ('.claude-plugin/plugin.json', '.codex-plugin/plugin.json'):
        assert json.loads((root / 'plugins/hicagent' / manifest).read_text())['name'] == 'hicagent'


# ---- linking the skill into the agents --------------------------------------------------------------------------------

def test_links_for_each_agent_found_one_shared_and_removed_exactly(home):
    for name in ('claude', 'codex', 'gemini'):
        fake_command(home, name)
    (home / '.claude').mkdir()
    (home / '.claude' / '.credentials.json').write_text('{}')
    found = {a['name']: a for a in agents.detect()}
    assert set(found) == {'claude', 'codex', 'gemini'}
    assert found['claude']['logged_in'] and not found['codex']['logged_in'] and found['codex']['version'] == 'codex 1.0'
    lines = []
    agents.install(out=lines.append)
    own = home / '.hicagent' / 'skill' / 'hicagent'
    claude_link, shared = home / '.claude/skills/hicagent', home / '.agents/skills/hicagent'
    assert claude_link.is_symlink() and Path(os.readlink(claude_link)) == own
    assert shared.is_symlink() and (shared / 'SKILL.md').read_text() == agents.skill_text()
    record = agents.read_record()
    assert sorted(it['agents'] for it in record['links']) == [['claude'], ['codex', 'gemini']]
    assert agents.status() == {'claude': 'installed', 'codex': 'installed', 'gemini': 'installed'}
    (own / 'SKILL.md').write_text('old text')
    assert agents.status()['claude'] == 'outdated'
    agents.install(out=lines.append)                           # an upgrade writes the text again
    assert agents.status()['claude'] == 'installed'
    agents.remove(out=lines.append)
    assert not claude_link.exists() and not shared.exists() and not (home / '.agents').exists()
    assert (home / '.claude').is_dir() and not own.exists()   # .claude was there before: kept


def test_an_entry_of_the_same_name_that_is_not_hics_is_left_alone(home):
    fake_command(home, 'claude')
    theirs = home / '.claude' / 'skills' / 'hicagent'
    theirs.mkdir(parents=True)
    (theirs / 'SKILL.md').write_text('mine')
    lines = []
    agents.install(out=lines.append)
    assert (theirs / 'SKILL.md').read_text() == 'mine' and not theirs.is_symlink()
    assert agents.status() == {'claude': 'other'}
    agents.remove(out=lines.append)
    assert (theirs / 'SKILL.md').read_text() == 'mine'


def test_claude_config_dir_moves_claudes_skills_folder(home, tmp_path, monkeypatch):
    fake_command(home, 'claude')
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'cc'))
    agents.install(out=lambda line: None)
    assert (tmp_path / 'cc' / 'skills' / 'hicagent').is_symlink()


# ---- doctor -----------------------------------------------------------------------------------------------------------

def _assets(tmp_path, local='a.sif'):
    root = tmp_path / 'assets'
    (root / 'measures').mkdir(parents=True)
    (root / 'queries').mkdir()
    (root / 'measures' / 'm.yaml').write_text('name: m\n')
    (root / 'images.yaml').write_text(yaml.safe_dump({'img': {'local': local, 'sha256': hashlib.sha256(b'x' * 10).hexdigest(), 'size': 10}}))
    return root


def test_doctor_reads_the_engine_module(monkeypatch):
    from hicrun import engine
    monkeypatch.setattr(engine, 'detect', lambda: {'engine': 'docker', 'version': '29', 'path': '/d', 'chosen_by': 'auto',
                                                   'others': {'apptainer': 'not on PATH'}})
    assert doctor.engine_info()['name'] == 'docker' and doctor.check_engine()[0] == 'ok'
    monkeypatch.setattr(engine, 'detect', lambda: {'engine': None, 'version': None, 'path': None, 'chosen_by': 'auto',
                                                   'others': {'apptainer': 'not on PATH', 'docker': 'no daemon'}})
    assert doctor.check_engine()[0] == 'fail'


def test_doctor_fails_without_an_engine(home, tmp_path, monkeypatch, capsys):
    defaults.write(given={'assets': str(_assets(tmp_path)), 'images': str(tmp_path / 'sif')})
    monkeypatch.setattr(doctor, 'engine_info', lambda: {'name': '', 'why': 'no Apptainer, Docker or Podman on PATH'})
    assert doctor.main([]) == 1


def test_doctor_walks_no_folder_unless_asked_for_disk_sizes(home, tmp_path, monkeypatch, capsys):
    from hicrun import clean
    defaults.write(given={'assets': str(_assets(tmp_path)), 'images': str(tmp_path / 'sif')})
    monkeypatch.setattr(clean, 'disk_size', lambda *a, **k: pytest.fail('doctor walked a folder'))
    monkeypatch.setattr(doctor, 'check_engine_disk', lambda: pytest.fail('doctor asked the engine for its disk use'))
    rows = {r[1]: r for r in doctor.checks()}
    assert 'Work files' not in rows
    monkeypatch.setattr(clean, 'disk_size', lambda *a, **k: 3e9)
    monkeypatch.setattr(doctor, 'check_engine_disk', lambda: ('ok', 'Docker disk', 'Images 1GB', ''))
    doctor.main(['--disk'])
    out = capsys.readouterr().out
    assert 'Work files' in out and 'Docker disk' in out


def test_doctor_reads_each_agent_and_its_skill(home, tmp_path, monkeypatch):
    defaults.write(given={'assets': str(_assets(tmp_path)), 'images': str(tmp_path / 'sif')})
    (tmp_path / 'sif').mkdir()
    (tmp_path / 'sif' / 'a.sif').write_bytes(b'x' * 10)
    monkeypatch.setattr(doctor, 'engine_info', lambda: {'name': 'apptainer', 'version': '1.5', 'path': '/x'})
    fake_command(home, 'codex')
    rows = {r[1]: r for r in doctor.checks()}
    assert rows['Engine'][0] == rows['Images'][0] == 'ok' and rows['codex'][0] == 'warn'     # no skill linked
    agents.install(out=lambda line: None)
    assert {r[1]: r for r in doctor.checks()}['codex'][0] == 'warn'                          # not logged in
    (home / '.codex').mkdir(exist_ok=True)
    (home / '.codex' / 'auth.json').write_text('{}')
    row = {r[1]: r for r in doctor.checks()}['codex']
    assert row[0] == 'ok' and 'start it with full access so hic can run: codex --sandbox danger-full-access' in row[2]
    # the rules file an earlier version wrote is removed once; a file of that name hic did not write is left alone
    rules = home / '.codex' / 'rules' / 'hicagent.rules'
    rules.parent.mkdir(parents=True, exist_ok=True)
    rules.write_text('# Written by `hic setup agents` (HiCAgent); old\n')
    said = []
    agents.install(out=said.append)
    assert not rules.exists() and any('removed the Codex rules file' in line for line in said)
    rules.write_text('# mine\n')
    agents.install(out=lambda line: None)
    assert rules.read_text() == '# mine\n'


# ---- hic ask ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('command, call', [
    ('hic list compartment', 'hic list compartment'),
    ('/bin/bash -lc "hic describe compartment_comparison --detail | head -80"', 'hic describe compartment_comparison --detail'),
    ("cd /w && hic query compartment_comparison demo reference='UT' condition='IAA'", 'hic query compartment_comparison demo reference='),
    ('hic samples demo; hic list compartment', 'hic samples demo; hic list compartment'),
    ('ls -la', None),
    ('cat chic_notes.txt', None),
])
def test_the_hic_part_of_a_shell_command(command, call):
    got = ask.hic_call(command)
    assert (got is None) if call is None else got.startswith(call)


CLAUDE_FAKE = r'''#!/usr/bin/env python3
import json, os, sys
if '-p' not in sys.argv:            # --version, auth status: not a run
    sys.exit(print('fake 1.0'))
prompt = sys.stdin.read()
open(os.path.join(os.getcwd(), 'argv.json'), 'w').write(json.dumps(sys.argv[1:]))
emit = lambda e: print(json.dumps(e), flush=True)
emit({"type": "system", "subtype": "init", "model": "fake-model"})
emit({"type": "system", "subtype": "permission_denied", "message": "Permission for this tool use was denied."})
emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "hic guide | head"}}]}})
emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1"}]}})
emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "hic query q demo"}}]}})
work = os.environ["HICRUN_WORK"]
res = os.path.join(work, "query", "q-1", "RESULT.md")
os.makedirs(os.path.dirname(res), exist_ok=True)
open(res, "w").write("# query q\n")
with open(os.path.join(work, "RUNLOG.md"), "a") as f:
    f.write(f"1. 01:02:03 query q: ok — {res}\n")
with open(os.path.join(work, ".problems.json"), "w") as f:
    json.dump({"calls": [{"call": 1, "session_id": os.environ["HICRUN_SESSION_ID"], "result": res}]}, f)
emit({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2"}]}})
emit({"type": "result", "result": "The answer: " + prompt.splitlines()[0], "usage": {"output_tokens": 7}, "total_cost_usd": 0.01})
'''

CODEX_FAKE = r'''#!/usr/bin/env python3
import json, os, sys
if 'exec' not in sys.argv:          # --version, login status: not a run
    sys.exit(print('fake 1.0'))
prompt = sys.stdin.read()
argv = sys.argv[1:]
open(os.path.join(os.getcwd(), 'argv.json'), 'w').write(json.dumps(argv))
emit = lambda e: print(json.dumps(e), flush=True)
emit({"type": "item.started", "item": {"id": "c1", "type": "command_execution", "command": "/bin/bash -lc 'hic list'"}})
emit({"type": "item.completed", "item": {"id": "c1", "type": "command_execution", "command": "/bin/bash -lc 'hic list'", "exit_code": 0}})
emit({"type": "turn.completed", "usage": {"input_tokens": 3}})
open(argv[argv.index("-o") + 1], "w").write("codex says yes\n")
'''


def _logged_in_claude(home):
    fake_command(home, 'claude', CLAUDE_FAKE.replace('{', '{{').replace('}', '}}'))
    (home / '.claude').mkdir(exist_ok=True)
    (home / '.claude' / '.credentials.json').write_text('{}')


def test_ask_runs_claude_and_writes_the_session(home, tmp_path):
    defaults.write()
    _logged_in_claude(home)
    lines = []
    record = ask.ask('Do the compartments differ?', out=lines.append)
    work = tmp_path / 'hic'
    folder = work / 'sessions' / record['id']
    saved = json.loads((folder / 'session.json').read_text())
    assert saved == record and saved['status'] == 'done' and saved['agent'] == 'claude' and saved['model'] == 'fake-model'
    assert (folder / 'answer.md').read_text() == 'The answer: Do the compartments differ?\n'
    assert saved['call_attribution'] == 'session_id' and saved['calls'] == ['query/q-1']
    assert saved['cost_usd'] == 0.01 and saved['started'] <= saved['ended'] and saved['ended'][-6] in '+-'
    prompt = (folder / 'log' / 'prompt.md').read_text()          # the session folder's layout (session_folder)
    assert prompt.startswith('Do the compartments differ?') and (folder / 'README.md').is_file()
    assert len((folder / 'log' / 'transcript.jsonl').read_text().splitlines()) == 7 and saved['transcript'] == 'log/transcript.jsonl'
    argv = json.loads((folder / 'argv.json').read_text())
    assert '--dangerously-skip-permissions' in argv and saved['access'].startswith('full access')   # the person's own agent


WRITES_ITS_OWN = CLAUDE_FAKE.replace('emit({"type": "result"', '''for name, text in (("ma_plot.py", "open('ma.tsv')\\n"), ("ma.png", "png"), ("ma.tsv", "a\\tb\\n"),
                   ("figures/heat.png", "png"), ("scripts/util.R", "x <- 1\\n"), ("own/extra.csv", "a,b\\n")):
    os.makedirs(os.path.dirname(name) or ".", exist_ok=True)
    open(name, "w").write(text)
emit({"type": "result"''')


def test_what_the_agent_leaves_at_the_top_is_put_in_place_and_listed(home, tmp_path):
    defaults.write()
    _logged_in_claude(home)
    fake_command(home, 'claude', WRITES_ITS_OWN.replace('{', '{{').replace('}', '}}'))
    record = ask.ask('Is there an MA plot?', out=lambda *_: None)
    folder = tmp_path / 'hic' / 'sessions' / record['id']
    names = sorted(p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file())
    assert {'README.md', 'answer.md', 'scripts/ma_plot.py', 'scripts/util.R', 'figures/ma.png', 'figures/heat.png',
            'tables/ma.tsv', 'own/extra.csv', 'log/prompt.md', 'log/transcript.jsonl', 'log/agent.stderr',
            'session.json'} <= set(names) and not (folder / 'ma.png').exists()
    readme = (folder / 'README.md').read_text()
    assert all(name in readme for name in ('scripts/ma_plot.py', 'own/extra.csv', 'figures/ma.png', 'query/q-1/'))


LEAVES_A_CALL = r'''#!/usr/bin/env python3
import json, os, subprocess, sys
if sys.argv[1:] == ['--version']:
    sys.exit(print('fake 1.0'))
sys.stdin.read()
work = os.environ["HICRUN_WORK"]
call = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True,
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
os.makedirs(os.path.join(work, ".calls"), exist_ok=True)
json.dump({"id": "left01", "pid": call.pid, "host": os.uname().nodename, "kind": "query", "name": "q",
           "started": "2026-12-10T10:00:00+09:00", "state": "running", "session_id": os.environ["HICRUN_SESSION_ID"]},
          open(os.path.join(work, ".calls", "left01.json"), "w"))
open(os.path.join(work, "left.pid"), "w").write(str(call.pid))
print(json.dumps({"type": "result", "result": "An answer from what was there.", "total_cost_usd": 0.01}), flush=True)
'''


def test_a_call_the_agent_left_running_is_stopped_when_the_run_ends(home, tmp_path):
    """A call lives in a process of its own, so one the agent started and did not wait for outlives it; when the
    headless run ends normally (as with Ctrl-C), hic ask stops it before it removes the run's sandbox."""
    defaults.write()
    fake_command(home, 'claude', LEAVES_A_CALL.replace('{', '{{').replace('}', '}}'))
    (home / '.claude').mkdir(exist_ok=True)
    (home / '.claude' / '.credentials.json').write_text('{}')
    record = ask.ask('Q?', out=lambda line: None)
    assert record['status'] == 'done' and record['stopped_calls'] == ['left01']
    pid = int((tmp_path / 'hic' / 'left.pid').read_text())
    from hicrun import runlog
    assert not runlog.alive(pid)                   # signalled and ended, not left computing with no reader


def test_ask_refuses_without_an_engine_and_runs_codex_as_the_users_own_agent(home, monkeypatch):
    """No engine: refused before the agent starts, with what to install. Otherwise Codex runs as the person's own
    agent, with full access and no approvals, whatever the engine (12-11)."""
    defaults.write()
    fake_command(home, 'codex', CODEX_FAKE.replace('{', '{{').replace('}', '}}'))
    monkeypatch.setenv('OPENAI_API_KEY', 'x')
    sessions = home.parent / 'hic' / 'sessions'
    monkeypatch.setattr(ask, 'engine_name', lambda: '')
    with pytest.raises(SystemExit, match='No container engine is usable'):
        ask.ask('Q?', out=lambda line: None)
    assert not sessions.exists() or not any(sessions.iterdir())          # nothing started, no session left
    for engine in ('apptainer', 'docker'):
        monkeypatch.setattr(ask, 'engine_name', lambda: engine)
        record = ask.ask('Q?', out=lambda line: None)
        folder = home.parent / 'hic' / 'sessions' / record['id']
        argv = json.loads((folder / 'argv.json').read_text())
        assert record['status'] == 'done' and (folder / 'answer.md').read_text() == 'codex says yes\n'
        assert argv[argv.index('--sandbox') + 1] == 'danger-full-access' and 'approval_policy="never"' in argv
        assert record['usage'] == {'input_tokens': 3} and record['calls'] == [] and record['access'].startswith('full access')


def test_ask_picks_the_first_logged_in_agent_and_says_how_to_log_in(home):
    fake_command(home, 'claude')
    fake_command(home, 'codex')
    with pytest.raises(SystemExit):                                     # none logged in
        ask.choose_agent()
    (home / '.codex').mkdir()
    (home / '.codex' / 'auth.json').write_text('{}')
    assert ask.choose_agent()[0]['name'] == 'codex'
    with pytest.raises(SystemExit):
        ask.choose_agent('gemini')                                       # not a headless agent


def test_loose_files_become_one_dataset(home, tmp_path, monkeypatch):
    from hicrun import register
    defaults.write()
    a, b = tmp_path / 'ctrl.mcool', tmp_path / 'ko.mcool'
    a.write_bytes(b'')
    b.write_bytes(b'')
    seen = []
    monkeypatch.setattr(register, 'register', lambda *args: seen.append(args) or tmp_path / 'r.yaml')
    sheet, tables = tmp_path / 'samplelist.txt', tmp_path / 'deseq2'
    sheet.write_text('Rad21KD_1\tControl_1\n')
    tables.mkdir()
    maps = tmp_path / 'maps'
    maps.mkdir()
    (maps / 'wt.mcool').write_bytes(b'')
    names, files, side = ask.resolve_data([str(a), f'KO={b}', str(sheet), str(tables), str(maps)], 'S1',
                                          out=lambda line: None)
    # named after their folder (not the session), the folder's maps in place of the folder
    assert names == [tmp_path.name] and seen == [(tmp_path.name, [str(a), str(b), str(maps / 'wt.mcool')], None,
                                                  {str(b): 'KO'})]
    assert side == [str(sheet), str(tables)]               # not contact maps: handed to the agent, not registered
    prompt = ask.prompt_text('Q?', names, files, tmp_path, tmp_path, side)
    assert f'not contact maps: {sheet}, {tables}.' in prompt
    with pytest.raises(SystemExit, match='not a registered dataset'):
        ask.resolve_data(['nothing_here'], 'S2', out=lambda line: None)
    # the same maps registered already: that dataset, not read again
    seen.clear()
    monkeypatch.setattr(register, 'registered_as', lambda paths: 'rpe')
    assert ask.resolve_data([str(a), str(b)], 'S3', out=lambda line: None)[0] == ['rpe'] and seen == []


# ---- the command line ----------------------------------------------------------------------------------------------

def test_guide_prints_usage_and_setup_commands_take_their_own_arguments(home, capsys):
    assert cli.main(['guide']) == 0
    assert capsys.readouterr().out == Path(agents.usage_path()).read_text()
    assert cli.setup_command(['setup', 'agents', '--remove']) == ('agents', ['--remove'])
    assert cli.setup_command(['setup', 'images', '--all']) is None          # hicrun.fetch's own (U1)
    assert cli.main(['setup', 'config']) == 0 and (home / '.hicagent' / 'config.yaml').is_file()


def test_list_keyword_accepts_singular_and_prefix():
    from hicrun.catalog import resolve_keyword
    known = ['compartments', 'boundaries', 'loops', 'methods']
    assert resolve_keyword('compartments', known) == 'compartments'
    assert resolve_keyword('compartment', known) == 'compartments'
    assert resolve_keyword('Loop', known) == 'loops'
    with pytest.raises(KeyError):
        resolve_keyword('chromatin', known)


def test_list_takes_a_word_from_titles_and_names(monkeypatch):
    from hicrun import catalog
    monkeypatch.setattr(catalog, 'keywords', lambda: {'domains_and_boundaries': 'TADs and their boundaries',
                                                      'loops': 'Chromatin loops'})
    monkeypatch.setattr(catalog, 'queries', lambda: {})
    monkeypatch.setattr(catalog, 'methods', lambda: {})
    monkeypatch.setattr(catalog, 'measures', lambda: {
        'insulation_change': {'title': 'Insulation at fixed boundaries', 'keywords': ['domains_and_boundaries']},
        'loop_strength': {'title': 'Loop strength', 'keywords': ['loops']}})
    for word in ('TAD', 'boundary', 'boundaries'):
        assert [g[0] for g in catalog.list_groups(word)] == ['domains_and_boundaries']
    assert [e[0] for g in catalog.list_groups('insulation') for e in g[2]] == ['insulation_change']
    for part in ('boundar', 'BOUNDAR', 'tads'):                     # a part of a word, case aside
        assert [g[0] for g in catalog.list_groups(part)] == ['domains_and_boundaries']
    assert [e[0] for g in catalog.list_groups('insul') for e in g[2]] == ['insulation_change']
    assert [e[0] for g in catalog.list_groups('loop str') for e in g[2]] == ['loop_strength']
    with pytest.raises(KeyError):
        catalog.list_groups('xyz')


def test_ask_stops_the_agent_on_sigterm(home):
    """The fake agent sends SIGTERM to hic ask once it has started and read its prompt (no timer: under load a timer
    fired before the handler was installed and ended pytest)."""
    import signal
    defaults.write()
    fake_command(home, 'claude', '#!/usr/bin/env python3\nimport os, signal, sys, time\n'
                 'if "-p" not in sys.argv:\n    sys.exit(print("fake 1.0"))\n'      # --version, auth status
                 'sys.stdin.read()\nos.kill(os.getppid(), signal.SIGTERM)\ntime.sleep(30)\n')
    (home / '.claude').mkdir(exist_ok=True)
    (home / '.claude' / '.credentials.json').write_text('{}')
    record = ask.ask('Q?', out=lambda line: None)
    assert record['status'] == 'stopped' and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL


def _docker(monkeypatch, path='/d'):
    from hicrun import engine
    monkeypatch.setattr(engine, 'detect', lambda: {'engine': 'docker', 'version': '29.1', 'path': path,
                                                   'chosen_by': 'auto', 'others': {}})


def test_doctor_warns_of_a_credential_helper_that_is_not_there(home, monkeypatch):
    _docker(monkeypatch)
    config_json = home / '.docker' / 'config.json'
    assert doctor.check_docker_config() is None                        # no Docker config: nothing to say
    config_json.parent.mkdir()
    config_json.write_text(json.dumps({'auths': {}, 'credsStore': 'desktop'}))
    state, label, text, fix = doctor.check_docker_config()
    assert state == 'warn' and 'docker-credential-desktop' in text
    fake_command(home, 'docker-credential-desktop')
    assert doctor.check_docker_config() is None                        # the helper is there: fine
    config_json.write_text(json.dumps({'credHelpers': {'gcr.io': 'gcloud', 'ghcr.io': 'here'}}))
    fake_command(home, 'docker-credential-here')                       # per registry: only the missing one is named
    state, _, text, fix = doctor.check_docker_config()
    assert state == 'warn' and 'docker-credential-gcloud' in text and 'ghcr.io' not in fix
    from hicrun import engine
    monkeypatch.setattr(engine, 'detect', lambda: {'engine': 'apptainer', 'path': '/a', 'others': {}})
    assert doctor.check_docker_config() is None                        # Docker is not the engine


def test_a_known_failure_is_one_line_and_debug_shows_the_traceback(home, monkeypatch, capsys):
    from hicrun import fetch

    def fails(argv):
        raise fetch.FetchError('image hicagent-assets: the download failed. Retry with hic setup images hicagent-assets')
    monkeypatch.setattr(doctor, 'main', fails)
    assert cli.main(['doctor']) == 1
    err = capsys.readouterr().err
    assert 'the download failed' in err and 'Traceback' not in err
    with pytest.raises(fetch.FetchError):
        cli.main(['doctor', '--debug'])
    monkeypatch.setenv(cli.DEBUG_ENV, '1')
    with pytest.raises(fetch.FetchError):
        cli.main(['doctor'])
    # a command whose own handler prints the one line: --debug still reaches it
    monkeypatch.delenv(cli.DEBUG_ENV)
    assert cli.main(['setup', 'images', 'no-such-image']) == 2 and 'Traceback' not in capsys.readouterr().err
    with pytest.raises(fetch.FetchError):
        cli.main(['setup', 'images', 'no-such-image', '--debug'])


def test_a_running_session_whose_process_is_gone_reads_as_failed(tmp_path):
    import subprocess
    from hicrun.ui.history import History
    gone = subprocess.Popen(['true'])
    gone.wait()
    for sid, pid in (('alive', os.getpid()), ('gone', gone.pid)):
        folder = tmp_path / 'sessions' / sid
        folder.mkdir(parents=True)
        (folder / 'session.json').write_text(json.dumps({
            'id': sid, 'question': sid, 'started': '2026-12-08T10:00:00+00:00', 'status': 'running', 'pid': pid,
            'host': os.uname().nodename, 'call_attribution': 'session_id'}))
    states = {s['id']: s['status'] for s in History(tmp_path).sessions}
    assert states == {'alive': 'running', 'gone': 'failed'}


def test_the_next_steps_are_read_from_the_machine_not_asked(home, tmp_path, monkeypatch, capsys):
    import platform
    from hicrun import data
    monkeypatch.setattr(data, 'datasets', lambda: ['huvec'])
    for name in ('SSH_CONNECTION', 'SSH_CLIENT'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(platform, 'system', lambda: 'Linux')
    assert doctor.CLAUDE_INSTALL in doctor.start_lines()[0]                    # no agent here: how to get one
    assert 'hic serve' not in '\n'.join(doctor.start_lines())
    monkeypatch.setenv('SSH_CONNECTION', '10.0.0.9 5000 10.0.0.1 22')          # on a server, over ssh: serve it
    assert 'hic serve' in '\n'.join(doctor.start_lines())
    fake_command(home, 'codex')
    fake_command(home, 'claude')
    agents.install(out=lambda line: None)
    lines = doctor.start_lines()
    assert doctor.CLAUDE_INSTALL not in lines[0] and 'claude' in lines[0] and 'codex' in lines[0]
    lines = doctor.start_lines()                                               # Codex: one thing, full access
    assert len(lines) == 1 and lines[0].endswith('Start Codex with full access so hic can run: '
                                                 'codex --sandbox danger-full-access')
    assert doctor.main(['--next']) == 0 and capsys.readouterr().out.splitlines() == [f'    {line}' for line in lines]


def test_doctor_names_the_commit_of_a_tarball_install(tmp_path, monkeypatch):
    from hicrun.setup import doctor
    (tmp_path / 'pyproject.toml').write_text('[project]\nversion = "0.9.0"\n')
    (tmp_path / 'COMMIT').write_text('de3f54d7371234567890\n')               # the receipt the installer packs
    monkeypatch.setattr(doctor, 'repo', lambda: tmp_path)
    assert doctor.version() == 'hicrun 0.9.0 (de3f54d737)'


def test_hic_version_prints_the_doctors_first_line(capsys):
    from hicrun import cli
    for argv in (['--version'], ['version']):
        assert cli.main(argv) == 0 and capsys.readouterr().out.strip() == doctor.version()


def test_doctor_checks_each_registered_map_layer(home, tmp_path, monkeypatch):
    path = tmp_path / 'cohort.yaml'
    first, second = tmp_path / 'a.cool', tmp_path / 'b.cool'
    first.touch()
    layers = {1000: {'path': str(first)}, 5000: {'path': str(second)}}
    path.write_text(yaml.safe_dump({'samples': {'A': {'files': {'cool': {'resolutions': layers}}}}}))
    monkeypatch.setattr(config, 'registry_roots', lambda: [path])
    state, _, message, _ = doctor.check_registry()
    assert state == 'fail' and 'cohort' in message and str(second) in message
    second.touch()
    assert doctor.check_registry()[0] == 'ok'
