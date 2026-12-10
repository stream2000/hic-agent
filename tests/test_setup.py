"""Setting up and starting (hicrun.setup): the default config file, the skill made from USAGE.md and linked into the
agents' skills folders (and removed again exactly), the doctor's lines, the headless `hic ask` with fake agents (the
progress view, the session record), the demo's checks and the CLI dispatch. No real agent, engine or network."""
import hashlib
import json
import os
import stat
import sys
from pathlib import Path

import pytest
import yaml

from hicrun import catalog, cli, config
from hicrun.setup import agents, ask, defaults, demo, doctor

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
    config.config.cache_clear()
    catalog.images.cache_clear()       # an earlier test in this process read another asset set's images.yaml
    yield h
    config.config.cache_clear()
    catalog.images.cache_clear()


def fake_command(home, name, body='echo "{name} 1.0"'):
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
    assert head['name'] == 'hicagent' and len(head['description']) <= 1024
    for word in ('Hi-C', 'Micro-C', '.mcool', '.hic', 'compartments', 'TADs', 'loops'):
        assert word in head['description']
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


def test_the_skill_and_hic_ask_allow_only_the_analysis_commands():
    """hic python runs any code; hic ask starts an agent; clean, setup and export change or send files: they stay
    under the agent's normal prompt. The skill, the plugin and hic ask use one list."""
    for rules in (agents.CLAUDE_RULES, ask.CLAUDE_TOOLS):
        for command in ('hic', 'hic list', 'hic list compartment', 'hic describe x --detail', 'hic query q demo a=1',
                        'hic wait', 'hic history -n 5', 'hic guide', 'hic doctor', 'hic register d a.mcool'):
            assert _allowed(rules, command), command
        for command in ('hic python x.py', 'hic ask "Q?"', 'hic clean', 'hic setup agents --remove',
                        'hic export s1 out', 'hic pythonx', 'sort -o f x', 'sleep 60', 'cut -f1 x', 'column -t x'):
            assert not _allowed(rules, command), command
    assert agents.CLAUDE_RULES == [r for r in ask.CLAUDE_TOOLS if r.startswith('Bash(hic')]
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
    assert any('shared' in line for line in lines) and any('hic python' in line for line in lines)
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
    assert any('not hic' in line for line in lines) and agents.status() == {'claude': 'other'}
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
    (root / 'images.yaml').write_text(yaml.safe_dump({'img': {'local': local, 'sha256': '0' * 64, 'size': 10}}))
    return root


def test_doctor_reads_the_engine_module(monkeypatch):
    from hicrun import engine
    monkeypatch.setattr(engine, 'detect', lambda: {'engine': 'docker', 'version': '29', 'path': '/d', 'chosen_by': 'auto',
                                                   'others': {'apptainer': 'not on PATH'}})
    assert doctor.engine_info()['name'] == 'docker' and doctor.check_engine()[0] == 'ok'
    monkeypatch.setattr(engine, 'detect', lambda: {'engine': None, 'version': None, 'path': None, 'chosen_by': 'auto',
                                                   'others': {'apptainer': 'not on PATH', 'docker': 'no daemon'}})
    assert doctor.check_engine()[:3] == ('fail', 'Engine', 'apptainer: not on PATH; docker: no daemon')


def test_doctor_fails_without_an_engine_and_gives_the_fix(home, tmp_path, monkeypatch, capsys):
    defaults.write(given={'assets': str(_assets(tmp_path)), 'images': str(tmp_path / 'sif')})
    monkeypatch.setattr(doctor, 'engine_info', lambda: {'name': '', 'why': 'no Apptainer, Docker or Podman on PATH'})
    code = doctor.main([])
    out = capsys.readouterr().out
    assert code == 1 and '1 blocking: Engine' in out and 'install-unprivileged.sh' in out
    assert 'Images' in out and '0 of 1 present' in out and 'warn  Agents' in out


def test_doctor_walks_no_folder_unless_asked_for_disk_sizes(home, tmp_path, monkeypatch, capsys):
    from hicrun import clean
    defaults.write(given={'assets': str(_assets(tmp_path)), 'images': str(tmp_path / 'sif')})
    monkeypatch.setattr(clean, 'disk_size', lambda *a, **k: pytest.fail('doctor walked a folder'))
    monkeypatch.setattr(doctor, 'check_engine_disk', lambda: pytest.fail('doctor asked the engine for its disk use'))
    rows = {r[1]: r for r in doctor.checks()}
    assert 'Work files' not in rows and 'free' in rows['Work folder'][2]
    monkeypatch.setattr(clean, 'disk_size', lambda *a, **k: 3e9)
    monkeypatch.setattr(doctor, 'check_engine_disk', lambda: ('ok', 'Docker disk', 'Images 1GB', ''))
    doctor.main(['--disk'])
    out = capsys.readouterr().out
    assert 'Work files' in out and '3.0 GB on disk' in out and 'Docker disk' in out


def test_doctor_reads_each_agent_and_its_skill(home, tmp_path, monkeypatch):
    defaults.write(given={'assets': str(_assets(tmp_path)), 'images': str(tmp_path / 'sif')})
    (tmp_path / 'sif').mkdir()
    (tmp_path / 'sif' / 'a.sif').write_bytes(b'x' * 10)
    monkeypatch.setattr(doctor, 'engine_info', lambda: {'name': 'apptainer', 'version': '1.5', 'path': '/x'})
    fake_command(home, 'codex')
    rows = {r[1]: r for r in doctor.checks()}
    assert rows['Engine'][0] == rows['Images'][0] == 'ok' and rows['codex'][3] == 'hic setup agents'
    agents.install(out=lambda line: None)
    rows = {r[1]: r for r in doctor.checks()}
    assert rows['codex'][0] == 'warn' and rows['codex'][3] == 'codex login'
    (home / '.codex').mkdir()
    (home / '.codex' / 'auth.json').write_text('{}')
    assert {r[1]: r for r in doctor.checks()}['codex'][0] == 'ok'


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
if sys.argv[1:] == ['--version']:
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
if sys.argv[1:] == ['--version']:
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
    assert prompt.startswith('Do the compartments differ?') and 'scripts in scripts/, figures in figures/' in prompt
    assert len((folder / 'log' / 'transcript.jsonl').read_text().splitlines()) == 7 and saved['transcript'] == 'log/transcript.jsonl'
    argv = json.loads((folder / 'argv.json').read_text())
    assert argv[argv.index('--permission-mode') + 1] == 'acceptEdits' and 'Bash(hic query *)' in argv
    assert 'Bash(hic *)' not in argv and 'hic python' in prompt
    readme = (folder / 'README.md').read_text()
    assert readme.startswith('# Do the compartments differ?') and '| The answer | `answer.md` |' in readme
    shown = '\n'.join(lines)
    assert 'hic guide' in shown and 'hic query q demo' in shown and '-> 1. 01:02:03 query q: ok' in shown
    assert f'hic export {record["id"]}' in shown and f'Session folder: {folder} (its README says what is where)' in shown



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
    assert '| Script (writes tables/ma.tsv) | `scripts/ma_plot.py` |' in readme and '| Table | `own/extra.csv` |' in readme
    assert 'ma.png → figures/ma.png' in readme and '`query/q-1/`' in readme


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
    lines = []
    record = ask.ask('Q?', out=lines.append)
    assert record['status'] == 'done' and record['stopped_calls'] == ['left01']
    assert 'stopped the call(s) still running when the agent ended: left01' in '\n'.join(lines)
    pid = int((tmp_path / 'hic' / 'left.pid').read_text())
    from hicrun import runlog
    assert not runlog.alive(pid)                   # signalled and ended, not left computing with no reader


def test_ask_refuses_without_an_engine_and_codex_where_no_sandbox_starts(home, monkeypatch):
    """No engine: refused before the agent starts, with what to install. Codex on an Apptainer host runs only in the
    Apptainer sandbox; where none starts it is refused, with the reason and --agent claude. With Docker it runs in its
    own workspace sandbox."""
    from hicrun import sandbox
    defaults.write()
    fake_command(home, 'codex', CODEX_FAKE.replace('{', '{{').replace('}', '}}'))
    monkeypatch.setenv('OPENAI_API_KEY', 'x')
    sessions = home.parent / 'hic' / 'sessions'
    monkeypatch.setattr(ask, 'engine_name', lambda: '')
    with pytest.raises(SystemExit, match='no container engine.*install-unprivileged.sh'):
        ask.ask('Q?', out=lambda line: None)
    monkeypatch.setattr(ask, 'engine_name', lambda: 'apptainer')
    monkeypatch.setattr(sandbox, 'available', lambda: False)
    with pytest.raises(SystemExit, match='(?s)only in an Apptainer sandbox.*--agent claude.*own_code: host'):
        ask.ask('Q?', out=lambda line: None)
    assert not sessions.exists() or not any(sessions.iterdir())          # nothing started, no session left
    monkeypatch.setattr(ask, 'engine_name', lambda: 'docker')
    lines = []
    record = ask.ask('Q?', out=lines.append)
    folder = home.parent / 'hic' / 'sessions' / record['id']
    argv = json.loads((folder / 'argv.json').read_text())
    assert record['status'] == 'done' and (folder / 'answer.md').read_text() == 'codex says yes\n'
    assert argv[argv.index('--sandbox') + 1] == 'workspace-write' and 'sandbox_workspace_write.network_access=true' in argv
    assert 'no sandbox' not in lines[0] and record['access'].startswith(f'own code off ({ask.NO_SANDBOX}): Codex')
    assert record['usage'] == {'input_tokens': 3} and record['calls'] == []


def test_ask_picks_the_first_logged_in_agent_and_says_how_to_log_in(home):
    fake_command(home, 'claude')
    fake_command(home, 'codex')
    with pytest.raises(SystemExit, match='claude, then /login.*codex login'):
        ask.choose_agent()
    (home / '.codex').mkdir()
    (home / '.codex' / 'auth.json').write_text('{}')
    assert ask.choose_agent()[0]['name'] == 'codex'
    with pytest.raises(SystemExit, match='own chat'):
        ask.choose_agent('gemini')


def test_loose_files_become_one_dataset(home, tmp_path, monkeypatch):
    from hicrun import register
    defaults.write()
    a, b = tmp_path / 'ctrl.mcool', tmp_path / 'ko.mcool'
    a.write_bytes(b'')
    b.write_bytes(b'')
    seen = []
    monkeypatch.setattr(register, 'register', lambda *args: seen.append(args) or tmp_path / 'r.yaml')
    names, files = ask.resolve_data([str(a), f'KO={b}'], 'S1', out=lambda line: None)
    assert names == ['ask-S1'] and seen == [('ask-S1', [str(a), str(b)], None, {str(b): 'KO'})]
    with pytest.raises(SystemExit, match='not a registered dataset'):
        ask.resolve_data(['nothing_here'], 'S2', out=lambda line: None)


# ---- demo and the command line ----------------------------------------------------------------------------------------

def test_the_demo_checks_each_download_and_registers_the_pair(home, tmp_path, monkeypatch):
    defaults.write()
    src = tmp_path / 'src.mcool'
    src.write_bytes(b'hi-c' * 100)
    digest = hashlib.md5(src.read_bytes()).hexdigest()
    monkeypatch.setattr(demo, 'FILES', {'UT': ('UT', 'ut.mcool', src.as_uri(), digest, 400),
                                        'IAA': ('IAA', 'iaa.mcool', src.as_uri(), '0' * 32, 400)})
    from hicrun import fetch
    with pytest.raises(fetch.FetchError):             # a known failure: cli prints it as one line
        demo.fetch(out=lambda *a, **k: None)
    assert (home / '.hicagent' / 'demo' / 'ut.mcool').is_file() and not (home / '.hicagent' / 'demo' / 'iaa.mcool').exists()
    monkeypatch.setitem(demo.FILES, 'IAA', ('IAA', 'iaa.mcool', src.as_uri(), digest, 400))
    paths = demo.fetch(out=lambda *a, **k: None)
    from hicrun import register
    monkeypatch.setattr(register, 'inspect_map', lambda p: ('mcool', {'resolutions': {10000: {}, 100000: {}}}, {}))
    target = demo.register(paths, out=lambda line: None)
    record = yaml.safe_load(target.read_text())
    assert record['assembly'] == 'mm10' and record['defaults'] == {'reference_condition': 'UT'}
    assert record['samples']['UT']['files']['mcool']['resolutions'] == {10000: {}, 100000: {}}   # layers, as registered
    assert {s['condition'] for s in record['samples'].values()} == {'UT', 'IAA'}
    from hicrun import data
    assert set(data.dataset('demo_rad21').conditions) == {'UT', 'IAA'}


def test_guide_prints_usage_and_setup_commands_take_their_own_arguments(home, capsys):
    assert cli.main(['guide']) == 0
    assert capsys.readouterr().out == Path(agents.usage_path()).read_text()
    assert cli.setup_command(['setup', 'agents', '--remove']) == ('agents', ['--remove'])
    assert cli.setup_command(['setup', 'images', '--all']) is None          # hicrun.fetch's own (U1)
    assert cli.main(['setup', 'config']) == 0 and (home / '.hicagent' / 'config.yaml').is_file()


def test_sessions_that_reuse_one_call_folder_each_keep_their_own_run_log_line(tmp_path):
    """hic ask writes calls (folders) and runlog_from/to: a cached query reused by three sessions has one folder and
    three run log lines; each session shows its own line (hicrun.ui.history)."""
    from hicrun.ui.history import History
    work = tmp_path / 'work'
    (work / 'queries' / 'q-1').mkdir(parents=True)
    (work / 'queries' / 'q-1' / 'RESULT.md').write_text('# query q\n')
    res = work / 'queries' / 'q-1' / 'RESULT.md'
    (work / 'RUNLOG.md').write_text('# Run log\n\n' + ''.join(f'{n}. 10:0{n}:00 query q: ok — {res}\n' for n in (1, 2, 3)))
    for n in (1, 2, 3):
        folder = work / 'sessions' / f's{n}'
        folder.mkdir(parents=True)
        (folder / 'session.json').write_text(json.dumps({
            'id': f's{n}', 'question': 'Q', 'started': f'2026-12-08T10:0{n}:00+00:00',
            'ended': f'2026-12-08T10:0{n}:30+00:00', 'status': 'done', 'runlog_from': n + 2, 'runlog_to': n + 2,
            'calls': ['queries/q-1'], 'answer': 'answer.md'}))
    got = {s['id']: [c['number'] for c in s['items']] for s in History(work).sessions}
    assert got == {'s1': [1], 's2': [2], 's3': [3]}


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
    with pytest.raises(KeyError):
        catalog.list_groups('xyz')


def test_ask_stops_the_agent_on_sigterm(home):
    """The fake agent sends SIGTERM to hic ask once it has started and read its prompt (no timer: under load a timer
    fired before the handler was installed and ended pytest)."""
    import signal
    defaults.write()
    fake_command(home, 'claude', '#!/usr/bin/env python3\nimport os, signal, sys, time\n'
                 'if sys.argv[1:] == ["--version"]:\n    sys.exit(print("fake 1.0"))\n'
                 'sys.stdin.read()\nos.kill(os.getppid(), signal.SIGTERM)\ntime.sleep(30)\n')
    (home / '.claude').mkdir(exist_ok=True)
    (home / '.claude' / '.credentials.json').write_text('{}')
    record = ask.ask('Q?', out=lambda line: None)
    assert record['status'] == 'stopped' and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL


def test_demo_refuses_to_overwrite_an_edited_registration(home, tmp_path, monkeypatch):
    from hicrun import register

    defaults.write()
    monkeypatch.setattr(register, 'inspect_map', lambda p: ('mcool', {}, {}))
    paths = {'UT': tmp_path / 'ut.mcool'}
    target = demo.register(paths, out=lambda msg: None)
    changed = target.read_text().replace('species: Mus musculus', 'species: curated')
    target.write_text(changed)
    with pytest.raises(SystemExit, match='already registered'):
        demo.register(paths, out=lambda msg: None)
    assert target.read_text() == changed


def test_demo_migrates_only_the_exact_previous_format(home, tmp_path, monkeypatch):
    from hicrun import register

    defaults.write()
    monkeypatch.setattr(register, 'inspect_map', lambda p: ('mcool', {'resolutions': {10000: {}}, 'sha256': 'abc'}, {}))
    paths = {'UT': tmp_path / 'ut.mcool'}
    target = demo.register(paths, out=lambda msg: None)
    current = target.read_text()
    legacy = yaml.safe_load(current)
    legacy['samples']['UT']['files']['mcool'] = {
        'path': str(paths['UT']), 'url': demo.FILES['UT'][2], 'md5': demo.FILES['UT'][3],
        'sha256': 'abc', 'size': demo.FILES['UT'][4],
    }
    target.write_text('# Written by hic demo.\n' + yaml.safe_dump(legacy, sort_keys=False, width=110))
    demo.register(paths, out=lambda msg: None)
    assert target.read_text() == current


# ---- failure paths and the Docker setup (the macOS walkthrough of 12-08) ---------------------------------------------

def _docker(monkeypatch, path='/d'):
    from hicrun import engine
    monkeypatch.setattr(engine, 'detect', lambda: {'engine': 'docker', 'version': '29.1', 'path': path,
                                                   'chosen_by': 'auto', 'others': {}})


@pytest.mark.parametrize('driver, said', [
    ('overlayfs [["driver-type","io.containerd.snapshotter.v1"]]', 'containerd image store (handled'),
    ('overlay2 [["Backing Filesystem","extfs"]]', None)])
def test_doctor_names_the_containerd_image_store_as_handled(home, monkeypatch, driver, said):
    docker = fake_command(home, 'docker', f"echo '{driver}'")
    _docker(monkeypatch, str(docker))
    state, _, text, fix = doctor.check_engine()
    assert state == 'ok' and not fix and ((said in text) if said else 'containerd' not in text)


def test_doctor_warns_of_a_credential_helper_that_is_not_there(home, monkeypatch):
    _docker(monkeypatch)
    config_json = home / '.docker' / 'config.json'
    assert doctor.check_docker_config() is None                        # no Docker config: nothing to say
    config_json.parent.mkdir()
    config_json.write_text(json.dumps({'auths': {}, 'credsStore': 'desktop'}))
    state, label, text, fix = doctor.check_docker_config()
    assert state == 'warn' and 'docker-credential-desktop' in text and 'error getting credentials' in text
    assert f'cp {config_json} {config_json}.bak' in fix and '"credsStore"' in fix
    fake_command(home, 'docker-credential-desktop')
    assert doctor.check_docker_config() is None                        # the helper is there: fine
    from hicrun import engine
    monkeypatch.setattr(engine, 'detect', lambda: {'engine': 'apptainer', 'path': '/a', 'others': {}})
    assert doctor.check_docker_config() is None                        # Docker is not the engine


def test_a_known_failure_is_one_line_and_debug_shows_the_traceback(home, monkeypatch, capsys):
    from hicrun import fetch
    from hicrun.setup import demo as demo_module

    def fails(argv):
        raise fetch.FetchError('image hicagent-assets: the download failed. Retry with hic setup images hicagent-assets')
    monkeypatch.setattr(demo_module, 'main', fails)
    assert cli.main(['demo']) == 1
    err = capsys.readouterr().err
    assert err.splitlines()[0] == ('hic demo: image hicagent-assets: the download failed. Retry with hic setup images '
                                   'hicagent-assets') and 'Traceback' not in err and '--debug' in err
    with pytest.raises(fetch.FetchError):
        cli.main(['demo', '--debug'])
    monkeypatch.setenv(cli.DEBUG_ENV, '1')
    with pytest.raises(fetch.FetchError):
        cli.main(['demo'])


def test_debug_reaches_a_command_whose_own_handler_prints_one_line(home, capsys):
    from hicrun import fetch
    assert cli.main(['setup', 'images', 'no-such-image']) == 2
    err = capsys.readouterr().err
    assert "no image 'no-such-image'" in err and '--debug' in err and 'Traceback' not in err
    with pytest.raises(fetch.FetchError):
        cli.main(['setup', 'images', 'no-such-image', '--debug'])


def test_doctor_names_only_the_registry_whose_helper_is_missing(home, monkeypatch):
    _docker(monkeypatch)
    config_json = home / '.docker' / 'config.json'
    config_json.parent.mkdir()
    config_json.write_text(json.dumps({'credHelpers': {'gcr.io': 'gcloud', 'ghcr.io': 'here'}}))
    fake_command(home, 'docker-credential-here')
    state, _, text, fix = doctor.check_docker_config()
    assert state == 'warn' and 'docker-credential-gcloud' in text
    assert '"gcr.io" inside "credHelpers"' in fix and 'ghcr.io' not in fix


def test_a_demo_that_raises_is_failed_with_its_error_and_ctrl_c_stopped(home, tmp_path, monkeypatch):
    import hicrun
    from hicrun import fetch
    from hicrun.ui.history import History
    defaults.write(given={'work': str(tmp_path / 'work'), 'registry': str(tmp_path / 'registry')})
    monkeypatch.setattr(demo, 'fetch', lambda: {})
    monkeypatch.setattr(demo, 'register', lambda paths: None)
    for error, status in ((fetch.FetchError('the image is not ready'), 'failed'), (KeyboardInterrupt(), 'stopped')):
        def query(*a, **k):
            raise error
        monkeypatch.setattr(hicrun, 'query', query)
        before = {s['id'] for s in History(tmp_path / 'work').sessions} if (tmp_path / 'work').is_dir() else set()
        with pytest.raises(type(error)):
            demo.main([])
        newest, = [s for s in History(tmp_path / 'work').sessions if s['id'] not in before]
        assert newest['status'] == status
        assert newest.get('error') == ('the image is not ready' if status == 'failed' else None)


def test_a_running_session_whose_process_is_gone_reads_as_failed(tmp_path):
    import subprocess
    from hicrun.calls import history_text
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
    assert '(?, failed, 0 calls): "gone"' in history_text(work=tmp_path)


def test_the_next_steps_are_read_from_the_machine_not_asked(home, tmp_path, monkeypatch, capsys):
    import platform
    from hicrun import data
    monkeypatch.setattr(data, 'datasets', lambda: ['huvec'])
    for name in ('SSH_CONNECTION', 'SSH_CLIENT'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(platform, 'system', lambda: 'Linux')
    lines = doctor.start_lines()
    assert len(lines) == 1 and 'No coding agent here' in lines[0] and doctor.CLAUDE_INSTALL in lines[0]
    monkeypatch.setenv('SSH_CONNECTION', '10.0.0.9 5000 10.0.0.1 22')          # on a server, over ssh, no agent
    lines = doctor.start_lines()
    assert doctor.CLAUDE_INSTALL in lines[0] and 'Remote-SSH' in lines[0] and 'hic serve' in lines[1]
    fake_command(home, 'codex')
    fake_command(home, 'claude')
    agents.install(out=lambda line: None)
    lines = doctor.start_lines()
    assert len(lines) == 2 and 'linked into claude, codex' in lines[0] and 'run claude (or codex)' in lines[0]
    assert lines[1].startswith('Codex in its default sandbox: approve running hic outside the sandbox')
    monkeypatch.setattr(platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(data, 'datasets', lambda: [])
    lines = doctor.start_lines()
    assert 'On a Mac' in lines[2] and 'hic demo' in lines[3] and 'hic register' in lines[3]
    assert doctor.main(['--next']) == 0 and capsys.readouterr().out.splitlines() == [f'    {line}' for line in lines]


def _first_lines(monkeypatch, agent, engine, available, profile=None):
    """The `hic ask:` line and the `access:` line a run prints, for one agent, engine and profile."""
    from hicrun import sandbox
    monkeypatch.setattr(ask, 'engine_name', lambda: engine)
    monkeypatch.setattr(sandbox, 'available', lambda: available)
    box = Path(os.environ['HOME']) / 'box'
    box.mkdir(exist_ok=True)
    monkeypatch.setattr(ask, 'sandbox_command', lambda *a, **k: ([], dict(os.environ), box))
    lines = []
    try:
        ask.ask('Q?', agent, out=lines.append, profile=profile)
    except OSError:          # in a sandbox the agent's binary is /opt/agent/<agent>, not here: the lines are written
        pass
    return lines[0], next(l for l in lines if l.startswith('  access: '))


def test_the_first_lines_of_a_run_say_how_the_agent_runs(home, monkeypatch):
    defaults.write()
    _logged_in_claude(home)
    fake_command(home, 'codex', CODEX_FAKE.replace('{', '{{').replace('}', '}}'))
    monkeypatch.setenv('OPENAI_API_KEY', 'x')
    for agent in ('claude', 'codex'):            # the mode is said once, on the access line, with its true reason
        head, access = _first_lines(monkeypatch, agent, 'apptainer', True)
        assert head.startswith(f'hic ask: {agent} fake 1.0 (asked for; ') and 'sandbox' not in head
        assert access == f'  access: {ask.decide(agent, "apptainer").note}' and 'in an Apptainer sandbox' in access
        head, access = _first_lines(monkeypatch, agent, 'docker', True)
        assert 'sandbox' not in head and access.startswith(f'  access: own code off ({ask.NO_SANDBOX}): ')
    head, access = _first_lines(monkeypatch, 'claude', 'apptainer', True, {'name': 'p', 'harness': 'claude',
                                                                         'own_code': 'off', 'env': {}})
    assert 'sandbox' not in head and access.startswith('  access: own code off (own_code: off in the profile): ')
