"""An agent's run starts here or says what the person does (hicrun.setup.start): the program a launcher script runs is
what the sandbox binds (npm's Codex), "logged in" is what the agent says, a profile that cannot start is refused at
submit with the reason and the fix, a run that ends at its start needs action, and the models offered come from the
agent and its configuration. The tests fake the agents; they start no sandbox."""
import http.server
import json
import shutil
import stat
import threading
from pathlib import Path

import pytest

from hicrun import config, sandbox
from hicrun.serve import jobs, mcp_http, profiles
from hicrun.setup import agents, start

TRUE = Path(shutil.which('true')).resolve()          # a program of this machine


def _script(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def test_a_launcher_script_is_followed_to_the_program_it_runs(tmp_path, monkeypatch):
    # npm's Codex: bin/codex.js execs the native program of its platform package (12-10: exit 127)
    package = tmp_path / 'lib' / 'node_modules' / '@openai' / 'codex'
    (package / 'package.json').parent.mkdir(parents=True)
    (package / 'package.json').write_text('{}')
    launcher = _script(package / 'bin' / 'codex.js', '#!/usr/bin/env node\n')
    native = package / 'node_modules' / '@openai' / 'codex-linux' / 'vendor' / 'triple' / 'bin' / 'codex'
    native.parent.mkdir(parents=True)
    shutil.copy2(TRUE, native)
    assert sandbox.launched(launcher, 'codex') == native
    binds, inside = sandbox.agent_launch('codex', launcher)
    assert binds == [(native.parent, sandbox.AGENT_DIR, 'ro')] and inside == ['/opt/agent/codex']
    binds, inside = sandbox.agent_launch('claude', TRUE)                # a program: bound as it is
    assert binds == [(TRUE, '/opt/agent/claude', 'ro')] and inside == ['/opt/agent/claude']
    plain = _script(tmp_path / 'stand-in' / 'agent', '')               # not a Node script: bound as it is too
    assert sandbox.agent_launch('claude', plain)[0] == [(plain, '/opt/agent/claude', 'ro')]
    shutil.rmtree(native.parent.parent.parent.parent)                   # no program beside it: node runs the script
    monkeypatch.setattr(sandbox.shutil, 'which', lambda name: str(TRUE) if name == 'node' else None)
    binds, inside = sandbox.agent_launch('codex', launcher)
    assert binds == [(TRUE, '/opt/agent/node', 'ro'), (package, str(package), 'ro')]
    assert inside == ['/opt/agent/node', str(launcher)]


def test_logged_in_is_what_the_agent_says(tmp_path, monkeypatch):
    # 12-10: the login file was there and `claude auth status` said loggedIn false
    home = tmp_path / 'home'
    (home / '.claude').mkdir(parents=True)
    (home / '.claude' / '.credentials.json').write_text('{}')
    monkeypatch.setenv('HOME', str(home))
    for name in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_OAUTH_TOKEN',
                 'OPENAI_API_KEY', 'CODEX_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    claude = _script(tmp_path / 'bin' / 'claude', '#!/bin/sh\n[ "$1 $2" = "auth status" ] && '
                     f'{{ cat {tmp_path}/said; exit 0; }}\necho "2.1 (Claude Code)"\n')
    (tmp_path / 'said').write_text('{"loggedIn": false}')
    assert agents._claude_login(str(claude)) == ''
    (tmp_path / 'said').write_text('{"loggedIn": true, "authMethod": "claude.ai"}')
    assert agents._claude_login(str(claude)) == 'logged in (claude.ai)'
    codex = _script(tmp_path / 'bin' / 'codex', '#!/bin/sh\n[ "$1 $2" = "login status" ] && { echo "Not logged in"; '
                    'exit 1; }\necho codex-cli 1\n')
    assert agents._codex_login(str(codex)) == ''


def _queue(work, monkeypatch, logged_in='yes'):
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(profiles, 'load', lambda: [{'name': 'Claude Code', 'harness': 'claude', 'model': '', 'env': {},
                                                    'note': ''}])
    monkeypatch.setattr(jobs.agent_setup, 'detect', lambda: [{'name': 'claude', 'logged_in': logged_in,
                                                              'login_command': 'x'}])
    from hicrun.setup import ask
    monkeypatch.setattr(ask, 'engine_name', lambda: 'apptainer')
    monkeypatch.setattr(sandbox, 'available', lambda: True)


def test_a_profile_that_cannot_start_is_refused_at_submit_with_the_reason_and_the_fix(tmp_path, monkeypatch):
    _queue(tmp_path, monkeypatch, logged_in='')
    with pytest.raises(jobs.Refused) as refused:
        jobs.submit('q', [], 'Claude Code')
    said = str(refused.value)
    assert said.startswith('Claude Code is not logged in on this server') and 'run claude auth login' in said
    assert said.endswith('then submit again.') and not (tmp_path / 'sessions').exists()        # no session made
    text, error = mcp_http.call('hic_submit', {'question': 'q'})
    assert error and text.startswith('Not submitted: Claude Code is not logged in') and text.endswith(start.RELAY)
    text, _ = mcp_http.call('hic_profiles', {})
    assert '- Claude Code (claude); unavailable: Claude Code is not logged in' in text


def test_the_start_check_starts_the_agent_once_and_names_the_failing_step(tmp_path, monkeypatch):
    _queue(tmp_path, monkeypatch)
    started = []
    monkeypatch.setattr(start, '_start_in_sandbox', lambda agent, env: started.append(agent) or 'apptainer: no fuse')
    found = start.check('claude', max_age=300)
    assert [b.kind for b in found] == ['start'] and 'does not start in the Apptainer sandbox (apptainer: no fuse)' in \
        found[0].reason
    assert start.check('claude', max_age=300) == found and started == ['claude']                # kept for a while
    assert start.check('claude', max_age=0) == found and started == ['claude', 'claude']
    from hicrun.setup import doctor               # hic doctor's Own code: not 'ok' when the agent does not start
    monkeypatch.setattr(doctor, 'engine_info', lambda: {'name': 'apptainer'})
    monkeypatch.setattr(start, '_CACHE', {})
    rows = doctor.check_own_code()
    assert ('warn', 'Own code') == rows[-1][:2] and rows[-1][2].startswith('headless Claude Code: Claude Code does not '
                                                                            'start in the Apptainer sandbox')
    assert rows[-1][3].endswith('then run hic doctor again')
    monkeypatch.setattr(start, '_start_in_sandbox', lambda agent, env: '')
    assert start.check('claude') == []


def test_a_run_that_ends_at_its_start_needs_action_on_its_page_and_over_mcp(tmp_path, monkeypatch):
    assert start.after_failure('claude', 'Failed to authenticate. API Error: 401', 1).kind == 'login'
    assert 'refused when the run started' in start.after_failure('claude', 'Failed to authenticate', 1).reason
    assert start.after_failure('codex', 'exec: /opt/agent/codex: not found', 127).kind == 'start'
    _queue(tmp_path, monkeypatch)
    sid = jobs.submit('What changes?', [], 'Claude Code')
    from hicrun.setup import ask

    def refused(*args, **kwargs):
        raise start.Blocked([start.logged_out('claude', refused=True)], start.THEN_RUN_AGAIN)
    monkeypatch.setattr(ask, 'ask', refused)
    record = jobs.run_queued(sid)
    assert record['status'] == 'failed' and record['needs_action'][0]['kind'] == 'login'
    text = mcp_http.job_text(sid)
    assert "Needs action: Claude Code's login on this server was refused" in text and text.count(start.RELAY) == 1
    from hicrun import ui
    from hicrun.ui import history
    site = tmp_path / 'site'
    site.mkdir()
    ui.build(history.History(tmp_path), site, datasets={}, catalog_groups=[], submit=True)
    page = (site / f'session-{sid}.html').read_text()
    assert 'needs action</span>' in page and 'then press Run again.' in page


def test_the_submit_page_shows_an_unavailable_profile_and_the_models_of_the_others(tmp_path, monkeypatch):
    _queue(tmp_path, monkeypatch)
    monkeypatch.setattr(profiles, 'load', lambda: [
        {'name': 'Claude Code', 'harness': 'claude', 'model': '', 'env': {}, 'note': ''},
        {'name': 'Codex', 'harness': 'codex', 'model': 'gpt-x', 'env': {}, 'note': ''}])
    monkeypatch.setattr(jobs, 'blockers', lambda p, max_age=300: [start.logged_out('claude')] if p['harness'] == 'claude'
                        else [])
    monkeypatch.setattr(start, 'models', lambda agent, profile, max_age=0: ['gpt-x', 'gpt-y'])
    from hicrun.serve import web
    from hicrun import ui
    from hicrun.ui import history
    pages = ui.Pages(history.History(tmp_path), tmp_path / 'site', submit=True)
    page = web.submit_page(pages)
    assert '<option value="Claude Code" data-model="" disabled>Claude Code — unavailable</option>' in page
    assert 'Claude Code is not logged in on this server' in page and 'then reload this page.' in page
    assert "gpt-x (the profile's default)</option>" in page and '<option value="gpt-y" data-profile="Codex">' in page
    assert 'gpt-y' not in page.split('id="model"')[0] and '>other…</option>' in page
    text, _ = mcp_http.call('hic_profiles', {})
    assert '- Codex (codex, gpt-x); ' in text and 'models: gpt-x, gpt-y' in text


def test_the_models_come_from_the_agent_and_its_configuration(tmp_path, monkeypatch):
    codex_home = tmp_path / 'codex-home'
    codex_home.mkdir()
    (codex_home / 'config.toml').write_text('model = "group/sol"\n')
    catalog = {'models': [{'slug': 'gpt-a', 'visibility': 'list'}, {'slug': 'hidden', 'visibility': 'hide'}]}
    _script(tmp_path / 'bin' / 'codex', f"#!/bin/sh\n[ \"$1 $2\" = \"debug models\" ] && echo '{json.dumps(catalog)}'\n")
    _script(tmp_path / 'bin' / 'claude', "#!/bin/sh\ncat <<'EOF'\nOptions:\n  --model <model>   Model for the current "
            "session. Use an alias for the latest\n                    model (e.g. 'fable', 'opus', or 'sonnet') or a "
            "model's full name.\n  -n, --name <name>  A name\nEOF\n")
    monkeypatch.setenv('PATH', f'{tmp_path / "bin"}:/usr/bin:/bin')
    monkeypatch.setenv('CODEX_HOME', str(codex_home))
    monkeypatch.setattr(start, '_MODELS', {})
    assert start.models('codex') == ['group/sol', 'gpt-a']                 # the config's model first; hidden left out
    assert start.models('claude', {'model': 'claude-x', 'env': {}}) == ['claude-x', 'fable', 'opus', 'sonnet']

    class Gateway(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({'data': [{'id': 'gw/one'}, {'id': 'gw/two'}]}).encode()
            self.send_response(200 if self.path == '/v1/models' else 404)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    server = http.server.HTTPServer(('127.0.0.1', 0), Gateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        env = {'ANTHROPIC_BASE_URL': f'http://127.0.0.1:{server.server_port}', 'ANTHROPIC_API_KEY': 'k'}
        assert start.models('claude', {'model': '', 'env': env}) == ['gw/one', 'gw/two']      # the gateway's own list
        env = {'ANTHROPIC_BASE_URL': 'http://127.0.0.1:9'}
        assert start.models('claude', {'model': 'm', 'env': env}) == ['m']          # no answer: the profile's own
    finally:
        server.shutdown()
